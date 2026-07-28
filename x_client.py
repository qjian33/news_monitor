"""X (Twitter) API v2 封装。

只依赖 requests，负责调用 recent search 端点、翻页、字段展开、
速率限制处理，并把返回的 JSON 规整成一个扁平的 DataFrame。
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

import pandas as pd
import requests

SEARCH_URL = "https://api.x.com/2/tweets/search/recent"

# 一次请求要回来的字段
TWEET_FIELDS = "created_at,lang,public_metrics,author_id,conversation_id,possibly_sensitive"
USER_FIELDS = "username,name,verified,public_metrics,profile_image_url"
EXPANSIONS = "author_id"


class XAPIError(Exception):
    """X API 返回非 2xx 时抛出，携带状态码与信息。"""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(f"[{status_code}] {message}")


class XClient:
    def __init__(self, bearer_token: str):
        if not bearer_token:
            raise ValueError("需要 X API Bearer Token")
        self._token = bearer_token
        self._session = requests.Session()
        self._session.headers.update(
            {"Authorization": f"Bearer {bearer_token}", "User-Agent": "x-sentiment-dashboard/1.0"}
        )

    def search_recent(
        self,
        query: str,
        max_results: int = 100,
        max_pages: int = 5,
        lang: Optional[str] = None,
        exclude_retweets: bool = True,
    ) -> pd.DataFrame:
        """搜索最近 7 天的推文（recent search 端点的固有窗口）。

        query        搜索表达式，支持 X 的操作符（OR、-、#、from: 等）
        max_results  每页条数（10-100）
        max_pages    最多翻多少页
        lang         语言过滤（如 en、zh），拼进 query
        exclude_retweets  是否排除转推
        """
        full_query = query.strip()
        if exclude_retweets and "-is:retweet" not in full_query:
            full_query = f"({full_query}) -is:retweet"
        if lang:
            full_query = f"{full_query} lang:{lang}"

        params = {
            "query": full_query,
            "max_results": max(10, min(100, max_results)),
            "tweet.fields": TWEET_FIELDS,
            "user.fields": USER_FIELDS,
            "expansions": EXPANSIONS,
        }

        tweets: list[dict] = []
        users: dict[str, dict] = {}
        next_token: Optional[str] = None

        for _ in range(max_pages):
            if next_token:
                params["next_token"] = next_token
            elif "next_token" in params:
                del params["next_token"]

            payload = self._get(params)
            data = payload.get("data", [])
            tweets.extend(data)

            for u in payload.get("includes", {}).get("users", []):
                users[u["id"]] = u

            next_token = payload.get("meta", {}).get("next_token")
            if not next_token or not data:
                break

        return _to_dataframe(tweets, users)

    def _get(self, params: dict, retries: int = 3) -> dict:
        for attempt in range(retries):
            resp = self._session.get(SEARCH_URL, params=params, timeout=30)

            if resp.status_code == 200:
                return resp.json()

            # 速率限制：读 reset 头，等待后重试
            if resp.status_code == 429 and attempt < retries - 1:
                reset = resp.headers.get("x-rate-limit-reset")
                wait = 5
                if reset:
                    wait = max(1, int(reset) - int(time.time())) + 1
                time.sleep(min(wait, 60))
                continue

            try:
                detail = resp.json()
                msg = detail.get("detail") or detail.get("title") or resp.text
            except Exception:
                msg = resp.text
            raise XAPIError(resp.status_code, str(msg))

        raise XAPIError(429, "多次重试后仍被限流")


def _to_dataframe(tweets: list[dict], users: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for t in tweets:
        author = users.get(t.get("author_id"), {})
        metrics = t.get("public_metrics", {})
        author_metrics = author.get("public_metrics", {})
        rows.append(
            {
                "id": t.get("id"),
                "text": t.get("text", ""),
                "created_at": t.get("created_at"),
                "lang": t.get("lang"),
                "author_id": t.get("author_id"),
                "username": author.get("username", ""),
                "author_name": author.get("name", ""),
                "author_verified": author.get("verified", False),
                "author_followers": author_metrics.get("followers_count", 0),
                "retweets": metrics.get("retweet_count", 0),
                "replies": metrics.get("reply_count", 0),
                "likes": metrics.get("like_count", 0),
                "quotes": metrics.get("quote_count", 0),
                "impressions": metrics.get("impression_count", 0),
                "possibly_sensitive": t.get("possibly_sensitive", False),
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["created_at"] = pd.to_datetime(df["created_at"], utc=True, errors="coerce")
    # 互动总量 = 点赞+转推+回复+引用
    df["engagement"] = df[["retweets", "replies", "likes", "quotes"]].sum(axis=1)
    df["url"] = df.apply(
        lambda r: f"https://x.com/{r['username']}/status/{r['id']}" if r["username"] else "", axis=1
    )
    return df
