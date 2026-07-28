"""定时采集脚本：抓取各话题推文 → 情感分析 → 存入 SQLite → 负面告警。

用法：
    python3 collector.py --once                # 抓一轮就退出（配 cron 用）
    python3 collector.py --interval 10         # 常驻，每 10 分钟抓一轮
    python3 collector.py --once --topics 币圈  # 只抓指定话题
    python3 collector.py --once --pages 5      # 每话题多翻几页

负面告警：命中「负面 且 (互动≥阈值 或 作者粉丝≥阈值)」的推文写入 alerts 表，
并追加到 alerts.log；若在 .env 里设了 ALERT_WEBHOOK_URL，会 POST 一条摘要。
阈值用环境变量 ALERT_MIN_ENGAGEMENT(默认50) / ALERT_MIN_FOLLOWERS(默认100000) 调。
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

import db
import sentiment
from topics import PRESETS
from x_client import XAPIError, XClient

load_dotenv()

ALERT_MIN_ENGAGEMENT = int(os.getenv("ALERT_MIN_ENGAGEMENT", "10"))
ALERT_MIN_FOLLOWERS = int(os.getenv("ALERT_MIN_FOLLOWERS", "100000"))
ALERT_WEBHOOK_URL = os.getenv("ALERT_WEBHOOK_URL", "").strip()
ALERT_LOG = os.path.join(os.path.dirname(__file__), "alerts.log")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def find_alerts(df, topic: str) -> list[dict]:
    """从一批推文里挑出需要告警的负面热帖。

    规则：负面 且 作者粉丝≥ALERT_MIN_FOLLOWERS 且 互动≥ALERT_MIN_ENGAGEMENT
    —— 即「大V 且已开始传播」，三个条件都满足才告警，滤掉零传播的误报。
    """
    if df.empty:
        return []
    hits = df[
        (df["sentiment"] == "负面")
        & (df["author_followers"] >= ALERT_MIN_FOLLOWERS)
        & (df["engagement"] >= ALERT_MIN_ENGAGEMENT)
    ]
    alerts = []
    for _, r in hits.iterrows():
        reason = [f"大V粉丝{int(r['author_followers'])}", f"互动{int(r['engagement'])}"]
        created = r["created_at"]
        alerts.append({
            "tweet_id": str(r["id"]), "topic": topic, "username": r.get("username", ""),
            "text": r.get("text", ""), "url": r.get("url", ""),
            "created_at": created.isoformat() if hasattr(created, "isoformat") else str(created),
            "engagement": int(r.get("engagement", 0)),
            "author_followers": int(r.get("author_followers", 0)),
            "sentiment_score": float(r.get("sentiment_score", 0.0)),
            "reason": "｜".join(reason),
        })
    return alerts


def dispatch_alerts(new_alerts: list[dict]) -> None:
    """把新告警落到本地日志，并（可选）推送到 webhook。"""
    if not new_alerts:
        return
    with open(ALERT_LOG, "a", encoding="utf-8") as f:
        for a in new_alerts:
            line = (f"{_now_iso()} 🔴[{a['topic']}] @{a['username']} "
                    f"({a['reason']}) {a['text'][:120].replace(chr(10), ' ')} {a['url']}")
            f.write(line + "\n")

    if ALERT_WEBHOOK_URL:
        # 用户在 .env 里主动配置了 webhook 才会外发（含钉钉/Slack 兼容的 text 格式）
        summary = "\n".join(
            f"🔴[{a['topic']}] @{a['username']}（{a['reason']}）\n{a['text'][:100]}\n{a['url']}"
            for a in new_alerts[:10]
        )
        payload = {"text": f"X 舆情负面告警（{len(new_alerts)} 条）\n\n{summary}",
                   "msgtype": "text", "content": {"text": summary}}
        try:
            requests.post(ALERT_WEBHOOK_URL, json=payload, timeout=15)
            _log(f"已推送 {len(new_alerts)} 条告警到 webhook")
        except Exception as e:  # noqa: BLE001
            _log(f"webhook 推送失败：{e}")


def collect_once(client: XClient, which: list[str], pages: int) -> None:
    now = _now_iso()
    total_new, total_alerts = 0, 0
    for name in which:
        query = PRESETS[name]
        try:
            df = client.search_recent(query, max_results=100, max_pages=pages, exclude_retweets=True)
        except XAPIError as e:
            _log(f"⚠️ [{name}] API 错误 {e.status_code}：{e.message}")
            if e.status_code == 429:
                _log("触发限流，本轮跳过剩余话题。")
                break
            continue

        df = sentiment.analyze_dataframe(df)
        new = db.upsert_tweets(df, name, now)
        alerts = find_alerts(df, name)
        new_alerts = db.insert_alerts(alerts, now)
        dispatch_alerts(new_alerts)
        total_new += new
        total_alerts += len(new_alerts)
        _log(f"[{name}] 抓取 {len(df)} 条，新增 {new} 条，新告警 {len(new_alerts)} 条")
        time.sleep(1)  # 话题间稍歇，缓解限流
    _log(f"本轮完成：新增 {total_new} 条推文，{total_alerts} 条告警。")


def main() -> None:
    ap = argparse.ArgumentParser(description="X 舆情定时采集")
    ap.add_argument("--once", action="store_true", help="抓一轮就退出（配 cron）")
    ap.add_argument("--interval", type=int, default=int(os.getenv("COLLECT_INTERVAL", "10")),
                    help="常驻模式的间隔分钟数（默认 10）")
    ap.add_argument("--topics", nargs="*", default=None,
                    help="只抓这些话题（用话题名，如 特朗普）；缺省抓全部")
    ap.add_argument("--pages", type=int, default=int(os.getenv("COLLECT_PAGES", "3")),
                    help="每话题翻页数（默认 3，越多越易限流）")
    args = ap.parse_args()

    token = os.getenv("X_BEARER_TOKEN", "").strip()
    if not token:
        raise SystemExit("缺少 X_BEARER_TOKEN，请先在 .env 配置。")

    # 支持按话题名模糊匹配（用户不必带 emoji）
    if args.topics:
        which = [k for k in PRESETS if any(t in k for t in args.topics)]
        if not which:
            raise SystemExit(f"没匹配到话题。可选：{list(PRESETS.keys())}")
    else:
        which = list(PRESETS.keys())

    client = XClient(token)
    db.init_db()
    _log(f"采集话题：{which}")

    if args.once:
        collect_once(client, which, args.pages)
        return

    _log(f"常驻模式，每 {args.interval} 分钟一轮。Ctrl+C 退出。")
    while True:
        collect_once(client, which, args.pages)
        time.sleep(args.interval * 60)


if __name__ == "__main__":
    main()
