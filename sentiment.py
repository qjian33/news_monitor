"""多语言情感分析。

英文用 VADER（社交媒体调优），中文用 SnowNLP，其它语言退回一个
小型极性词典。任何依赖缺失都能优雅降级，保证面板不崩。
"""
from __future__ import annotations

import re
from typing import Optional

import pandas as pd

# ---- 可选依赖，按需降级 -------------------------------------------------
try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

    _vader = SentimentIntensityAnalyzer()
except Exception:  # pragma: no cover
    _vader = None

try:
    from snownlp import SnowNLP

    _has_snownlp = True
except Exception:  # pragma: no cover
    _has_snownlp = False

# ---- 兜底词典（无第三方库时用）-----------------------------------------
_POS_WORDS = {
    "good", "great", "love", "excellent", "amazing", "awesome", "best", "happy",
    "nice", "wonderful", "fantastic", "cool", "thanks", "recommend", "perfect",
    "好", "棒", "赞", "喜欢", "满意", "优秀", "推荐", "厉害", "给力", "爱了",
}
_NEG_WORDS = {
    "bad", "terrible", "hate", "awful", "worst", "poor", "broken", "bug", "sad",
    "disappointed", "sucks", "angry", "scam", "useless", "slow", "crash", "fail",
    "差", "烂", "讨厌", "垃圾", "失望", "难用", "坑", "退款", "投诉", "崩",
}

_CJK_RE = re.compile(r"[一-鿿]")


def _lexicon_score(text: str) -> float:
    tokens = re.findall(r"[\w一-鿿]+", text.lower())
    joined = " ".join(tokens)
    pos = sum(1 for w in _POS_WORDS if w in joined)
    neg = sum(1 for w in _NEG_WORDS if w in joined)
    total = pos + neg
    if total == 0:
        return 0.0
    return (pos - neg) / total


def score_text(text: str, lang: Optional[str] = None) -> float:
    """返回 [-1, 1] 的情感极性分。>0.05 正面，<-0.05 负面，其余中性。"""
    if not text or not text.strip():
        return 0.0

    is_chinese = (lang == "zh") or bool(_CJK_RE.search(text))

    if is_chinese and _has_snownlp:
        try:
            # SnowNLP 返回 0-1 概率，映射到 -1..1
            return float(SnowNLP(text).sentiments) * 2 - 1
        except Exception:
            pass

    if not is_chinese and _vader is not None:
        return float(_vader.polarity_scores(text)["compound"])

    return _lexicon_score(text)


def label(score: float) -> str:
    if score > 0.05:
        return "正面"
    if score < -0.05:
        return "负面"
    return "中性"


def analyze_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """给 DataFrame 加 sentiment_score / sentiment 两列。"""
    if df.empty:
        df["sentiment_score"] = []
        df["sentiment"] = []
        return df
    df = df.copy()
    df["sentiment_score"] = df.apply(
        lambda r: score_text(r.get("text", ""), r.get("lang")), axis=1
    )
    df["sentiment"] = df["sentiment_score"].apply(label)
    return df


def engine_status() -> dict:
    """给面板显示当前用了哪些分析引擎。"""
    return {
        "英文 (VADER)": _vader is not None,
        "中文 (SnowNLP)": _has_snownlp,
        "兜底词典": True,
    }
