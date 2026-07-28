"""本地 SQLite 存储层。

采集脚本往里写、面板从里读。表结构按话题+时间建索引，支持跨天/跨周查询。
推文按 id 去重，重复出现时更新互动指标（点赞/转推会随时间增长）。
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterable, Optional

import pandas as pd

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "data.db"))

_TWEET_COLS = [
    "id", "topic", "text", "created_at", "lang", "author_id", "username",
    "author_name", "author_verified", "author_followers", "retweets", "replies",
    "likes", "quotes", "impressions", "engagement", "sentiment_score",
    "sentiment", "url",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tweets (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    text TEXT,
    created_at TEXT,
    lang TEXT,
    author_id TEXT,
    username TEXT,
    author_name TEXT,
    author_verified INTEGER,
    author_followers INTEGER,
    retweets INTEGER,
    replies INTEGER,
    likes INTEGER,
    quotes INTEGER,
    impressions INTEGER,
    engagement INTEGER,
    sentiment_score REAL,
    sentiment TEXT,
    url TEXT,
    first_seen TEXT,
    last_seen TEXT
);
CREATE INDEX IF NOT EXISTS idx_tweets_topic_time ON tweets(topic, created_at);

CREATE TABLE IF NOT EXISTS alerts (
    tweet_id TEXT PRIMARY KEY,
    topic TEXT,
    username TEXT,
    text TEXT,
    url TEXT,
    created_at TEXT,
    engagement INTEGER,
    author_followers INTEGER,
    sentiment_score REAL,
    reason TEXT,
    alerted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_time ON alerts(alerted_at);
"""


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def upsert_tweets(df: pd.DataFrame, topic: str, now_iso: str) -> int:
    """插入/更新一批推文，返回新写入（首次出现）的条数。"""
    if df.empty:
        return 0
    init_db()
    new_count = 0
    with get_conn() as conn:
        for _, r in df.iterrows():
            created = r["created_at"]
            created_s = created.isoformat() if hasattr(created, "isoformat") else str(created)
            cur = conn.execute(
                """
                INSERT INTO tweets
                    (id, topic, text, created_at, lang, author_id, username, author_name,
                     author_verified, author_followers, retweets, replies, likes, quotes,
                     impressions, engagement, sentiment_score, sentiment, url, first_seen, last_seen)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    retweets=excluded.retweets, replies=excluded.replies, likes=excluded.likes,
                    quotes=excluded.quotes, impressions=excluded.impressions,
                    engagement=excluded.engagement, sentiment_score=excluded.sentiment_score,
                    sentiment=excluded.sentiment, author_followers=excluded.author_followers,
                    last_seen=excluded.last_seen
                """,
                (
                    str(r["id"]), topic, r.get("text", ""), created_s, r.get("lang"),
                    str(r.get("author_id", "")), r.get("username", ""), r.get("author_name", ""),
                    int(bool(r.get("author_verified", False))), int(r.get("author_followers", 0)),
                    int(r.get("retweets", 0)), int(r.get("replies", 0)), int(r.get("likes", 0)),
                    int(r.get("quotes", 0)), int(r.get("impressions", 0)), int(r.get("engagement", 0)),
                    float(r.get("sentiment_score", 0.0)), r.get("sentiment", "中性"),
                    r.get("url", ""), now_iso, now_iso,
                ),
            )
            # rowcount==1 且是全新行时 lastrowid 变化；用 changes() 不可靠，改判 first_seen
            if cur.rowcount == 1:
                # ON CONFLICT UPDATE 也会 rowcount=1，需再判是否首次
                row = conn.execute(
                    "SELECT first_seen, last_seen FROM tweets WHERE id=?", (str(r["id"]),)
                ).fetchone()
                if row and row["first_seen"] == row["last_seen"] == now_iso:
                    new_count += 1
    return new_count


def fetch_tweets(
    topics: Optional[Iterable[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> pd.DataFrame:
    """按话题和时间范围（ISO 字符串，UTC）读取推文，返回面板可直接用的 DataFrame。"""
    init_db()
    clauses, params = [], []
    if topics:
        topics = list(topics)
        clauses.append(f"topic IN ({','.join('?' * len(topics))})")
        params.extend(topics)
    if start:
        clauses.append("created_at >= ?")
        params.append(start)
    if end:
        clauses.append("created_at <= ?")
        params.append(end)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT {','.join(_TWEET_COLS)} FROM tweets {where} ORDER BY created_at DESC"
    with get_conn() as conn:
        df = pd.read_sql_query(sql, conn, params=params)
    if not df.empty:
        df["created_at"] = pd.to_datetime(df["created_at"], utc=True, errors="coerce")
        df["author_verified"] = df["author_verified"].astype(bool)
    return df


def insert_alerts(rows: list[dict], now_iso: str) -> list[dict]:
    """写入告警（按 tweet_id 去重），返回本次真正新增的告警。"""
    if not rows:
        return []
    init_db()
    new = []
    with get_conn() as conn:
        for a in rows:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO alerts
                    (tweet_id, topic, username, text, url, created_at, engagement,
                     author_followers, sentiment_score, reason, alerted_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    a["tweet_id"], a["topic"], a["username"], a["text"], a["url"],
                    a["created_at"], a["engagement"], a["author_followers"],
                    a["sentiment_score"], a["reason"], now_iso,
                ),
            )
            if cur.rowcount == 1:
                new.append(a)
    return new


def fetch_alerts(topics: Optional[Iterable[str]] = None, limit: int = 50) -> pd.DataFrame:
    init_db()
    clauses, params = [], []
    if topics:
        topics = list(topics)
        clauses.append(f"topic IN ({','.join('?' * len(topics))})")
        params.extend(topics)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM alerts {where} ORDER BY alerted_at DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def stats() -> dict:
    """给面板显示库的概况：总量、各话题条数、时间跨度。"""
    init_db()
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) c FROM tweets").fetchone()["c"]
        rng = conn.execute(
            "SELECT MIN(created_at) lo, MAX(created_at) hi FROM tweets"
        ).fetchone()
        by_topic = conn.execute(
            "SELECT topic, COUNT(*) c FROM tweets GROUP BY topic ORDER BY c DESC"
        ).fetchall()
        n_alerts = conn.execute("SELECT COUNT(*) c FROM alerts").fetchone()["c"]
    return {
        "total": total,
        "range": (rng["lo"], rng["hi"]) if rng else (None, None),
        "by_topic": {r["topic"]: r["c"] for r in by_topic},
        "alerts": n_alerts,
    }
