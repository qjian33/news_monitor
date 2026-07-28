"""无 Bearer Token 时的演示数据，让面板离线也能完整跑起来。

数据是确定性生成的（固定 seed），不含任何真实用户信息。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pandas as pd

_POS = [
    "Just tried {q} and it's honestly amazing, huge productivity boost!",
    "{q} keeps getting better, loving the new update ❤️",
    "Shoutout to {q}, best tool I've used this year. Highly recommend.",
    "用了 {q} 一周，真的很好用，效率翻倍了 👍",
    "{q} 的体验太棒了，客服响应也很快，满意！",
]
_NEG = [
    "{q} crashed again during a demo. So disappointed, this is unusable.",
    "Why is {q} so slow lately? Thinking of switching, this sucks.",
    "Got charged twice by {q} and support is ignoring me. Scam?",
    "{q} 最近太卡了，各种 bug，很失望，准备退款",
    "{q} 的新版本简直是灾难，越更新越难用，垃圾",
]
_NEU = [
    "Anyone comparing {q} vs the alternatives? Curious about pricing.",
    "New blog post about {q} just dropped, worth a read.",
    "{q} announced a new feature today. Details in the thread.",
    "有人用过 {q} 吗？想了解一下定价和功能",
    "关于 {q} 的最新公告已经发布，感兴趣的可以看看",
]

_LANGS_FOR = {0: "en", 1: "en", 2: "en", 3: "zh", 4: "zh"}


def generate(query: str = "Claude", n: int = 180) -> pd.DataFrame:
    rng = random.Random(42)
    q = query.split(" OR ")[0].strip().lstrip("#@") or "Claude"
    now = datetime.now(timezone.utc)

    rows = []
    for i in range(n):
        bucket = rng.random()
        if bucket < 0.45:
            templates, tone = _POS, 1
        elif bucket < 0.75:
            templates, tone = _NEU, 0
        else:
            templates, tone = _NEG, -1

        idx = rng.randrange(len(templates))
        text = templates[idx].format(q=q)
        lang = _LANGS_FOR[idx]

        # 时间分布在最近 7 天，正面/负面各有一个小高峰
        hours_ago = rng.triangular(0, 168, 40 if tone >= 0 else 90)
        created = now - timedelta(hours=hours_ago)

        base_eng = rng.randint(0, 50)
        if tone < 0:
            base_eng *= 3  # 负面往往传播更快
        likes = base_eng + rng.randint(0, 30)
        retweets = int(base_eng * rng.uniform(0.1, 0.6))
        replies = int(base_eng * rng.uniform(0.05, 0.4))
        quotes = int(base_eng * rng.uniform(0.0, 0.2))
        followers = rng.randint(50, 200000)

        uname = f"user_{rng.randint(1000, 9999)}"
        tid = str(1500000000000000000 + i)
        rows.append(
            {
                "id": tid,
                "text": text,
                "created_at": created,
                "lang": lang,
                "author_id": str(rng.randint(1, 10**9)),
                "username": uname,
                "author_name": uname.replace("_", " ").title(),
                "author_verified": rng.random() < 0.1,
                "author_followers": followers,
                "retweets": retweets,
                "replies": replies,
                "likes": likes,
                "quotes": quotes,
                "impressions": (likes + retweets) * rng.randint(20, 80),
                "possibly_sensitive": False,
                "url": f"https://x.com/{uname}/status/{tid}",
            }
        )

    df = pd.DataFrame(rows)
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
    df["engagement"] = df[["retweets", "replies", "likes", "quotes"]].sum(axis=1)
    return df
