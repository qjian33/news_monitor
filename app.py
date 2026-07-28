"""X 舆情监控面板 — Streamlit 主程序。

运行:  streamlit run app.py
配置:  把 .env.example 复制为 .env，填入 X_BEARER_TOKEN
没有 token 时会自动用示例数据（演示模式）。
"""
from __future__ import annotations

import os
import re
from collections import Counter
from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

import db
import sample_data
import sentiment
from topics import PRESETS
from x_client import XAPIError, XClient

load_dotenv()

SENTIMENT_COLORS = {"正面": "#2E9E5B", "中性": "#9AA0A6", "负面": "#D64545"}

st.set_page_config(page_title="X 舆情监控面板", page_icon="📡", layout="wide")


def get_conf(key: str, default: str = "") -> str:
    """配置读取顺序：环境变量/.env（本地）→ st.secrets（Streamlit Cloud）。"""
    val = os.getenv(key)
    if val:
        return val.strip()
    try:
        return str(st.secrets[key]).strip()
    except Exception:
        return default


# ------------------------------------------------------------------ 数据获取
@st.cache_data(ttl=300, show_spinner=False)
def load_live(query: str, max_pages: int, lang: str | None, exclude_rt: bool, token: str):
    client = XClient(token)
    df = client.search_recent(
        query, max_results=100, max_pages=max_pages, lang=lang, exclude_retweets=exclude_rt
    )
    return sentiment.analyze_dataframe(df)


@st.cache_data(ttl=300, show_spinner=False)
def load_demo(query: str):
    df = sample_data.generate(query)
    return sentiment.analyze_dataframe(df)


@st.cache_data(ttl=60, show_spinner=False)
def load_history(topics: tuple, start_iso: str, end_iso: str):
    return db.fetch_tweets(topics=list(topics), start=start_iso, end=end_iso)


# ------------------------------------------------------------------ 词频
_STOP = set(
    """the a an and or of to in on for is are be with this that it you your at from as we our
    rt https http co amp t s m re ve ll i my me so just was were has have had not no都 了 的 是 我 你
    他 她 它 们 也 就 和 与 及 在 有 这 那 个 吗 呢 吧 啊 会 要 上 下 很 太 还 用""".split()
)


def top_terms(texts: list[str], n: int = 20) -> list[tuple[str, int]]:
    counter: Counter = Counter()
    for txt in texts:
        for tok in re.findall(r"[#@]?[\w一-鿿]+", txt.lower()):
            core = tok.lstrip("#@")
            if len(core) < 2 or core in _STOP or core.isdigit():
                continue
            counter[tok] += 1
    return counter.most_common(n)


# ------------------------------------------------------------------ 侧边栏
st.sidebar.title("📡 X 舆情监控")

token = get_conf("X_BEARER_TOKEN")
has_token = bool(token)

source = st.sidebar.radio(
    "数据源", ["⚡ 实时 API", "🗄️ 历史库 (SQLite)"], index=0,
    help="实时=直接调 X API 看当下；历史库=看采集脚本存下的跨天/跨周数据",
)
use_history = source.startswith("🗄️")

if not use_history:
    if has_token:
        st.sidebar.success("已连接 X API v2")
    else:
        st.sidebar.warning("未检测到 X_BEARER_TOKEN，当前为 **演示模式**（示例数据）。\n\n配置 `.env` 后即可接入真实数据。")

# 话题选项：预置 + 自定义
TOPICS = dict(PRESETS)
TOPICS["✏️ 自定义（下方输入）"] = None

query = None
scope_label = ""  # 标题里显示的监控对象描述

if use_history:
    # ---- 历史库模式：多选话题 + 时间范围 ----
    st.session_state.setdefault("_", None)
    info = db.stats()
    sel_topics = st.sidebar.multiselect(
        "话题（可多选）", list(PRESETS.keys()), default=list(PRESETS.keys()),
    )
    win = st.sidebar.selectbox("时间范围", ["最近 24 小时", "最近 3 天", "最近 7 天", "最近 30 天", "全部"], index=2)
    win_days = {"最近 24 小时": 1, "最近 3 天": 3, "最近 7 天": 7, "最近 30 天": 30, "全部": None}[win]
    lang_opt = "全部"
    scope_label = "、".join(t.split(" ", 1)[-1] for t in sel_topics) if sel_topics else "（未选话题）"
else:
    # ---- 实时模式：单话题 + 搜索表达式 ----
    topic = st.sidebar.selectbox("监控话题", list(TOPICS.keys()), index=0)
    preset = TOPICS[topic]
    default_query = get_conf("DEFAULT_QUERY", "Anthropic OR Claude")
    custom_query = st.sidebar.text_input(
        "搜索表达式", value=preset if preset is not None else default_query,
        disabled=preset is not None,
        help="选“自定义”后可编辑。支持 X 操作符：OR、-排除、#话题、from:用户、\"精确短语\"",
    )
    query = preset if preset is not None else custom_query
    lang_opt = st.sidebar.selectbox("语言过滤", ["全部", "英文 (en)", "中文 (zh)", "日文 (ja)"], index=0)
    lang_map = {"全部": None, "英文 (en)": "en", "中文 (zh)": "zh", "日文 (ja)": "ja"}
    lang = lang_map[lang_opt]
    exclude_rt = st.sidebar.checkbox("排除转推", value=True)
    max_pages = st.sidebar.slider("抓取页数（每页≤100条）", 1, 10, 3, disabled=not has_token,
                                  help="页数越多覆盖越广，但更易触发速率限制")
    scope_label = query

refresh = st.sidebar.button("🔄 刷新数据", use_container_width=True)
if refresh:
    st.cache_data.clear()

with st.sidebar.expander("情感分析引擎状态"):
    for name, ok in sentiment.engine_status().items():
        st.write(f"{'✅' if ok else '⚪'} {name}")

st.sidebar.caption("实时模式仅覆盖最近 7 天；历史库可看更长跨度（需 collector.py 持续采集）。")


# ------------------------------------------------------------------ 拉取数据
try:
    if use_history:
        end = datetime.now(timezone.utc)
        start_iso = (end - pd.Timedelta(days=win_days)).isoformat() if win_days else None
        df = load_history(tuple(sel_topics), start_iso or "", end.isoformat())
        source_name = "本地历史库"
    elif has_token:
        df = load_live(query, max_pages, lang, exclude_rt, token)
        source_name = "真实 X API"
    else:
        df = load_demo(query)
        source_name = "演示数据"
except XAPIError as e:
    st.error(f"X API 调用失败：{e.message}（状态码 {e.status_code}）")
    if e.status_code == 401:
        st.info("Bearer Token 无效或过期，请检查 `.env`。")
    elif e.status_code == 429:
        st.info("触发速率限制，稍后再试或减少抓取页数。")
    elif e.status_code == 402:
        st.info("本月 API 读取额度已用尽。可在左侧「数据源」切到 **🗄️ 历史库**，看已采集的存量数据。")
    st.stop()
except Exception as e:  # noqa: BLE001
    st.error(f"发生错误：{e}")
    st.stop()

st.title("X 舆情监控面板")
st.caption(f"监控对象：**{scope_label}** · 数据源：{source_name} · "
           f"更新于 {datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')}")

if df.empty:
    if use_history:
        _s = db.stats()
        st.warning(
            f"历史库暂无匹配数据（当前库共 {_s['total']} 条）。\n\n"
            "先运行采集脚本攒数据：`python3 collector.py --once`，"
            "或常驻 `python3 collector.py --interval 10`。"
        )
    else:
        st.warning("没有匹配的推文。换个关键词，或放宽语言/转推过滤试试。")
    st.stop()


# ------------------------------------------------------------------ KPI 行
total = len(df)
pos = int((df["sentiment"] == "正面").sum())
neg = int((df["sentiment"] == "负面").sum())
neu = total - pos - neg
net = (pos - neg) / total * 100
total_eng = int(df["engagement"].sum())
reach = int(df["author_followers"].sum())

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("提及总量", f"{total:,}")
c2.metric("净情感值", f"{net:+.0f}%", help="(正面-负面)/总量，越高越正向")
c3.metric("正面 / 负面", f"{pos} / {neg}")
c4.metric("互动总量", f"{total_eng:,}", help="点赞+转推+回复+引用")
c5.metric("潜在触达", f"{reach:,}", help="发帖作者粉丝数之和")

# 负面预警
neg_rate = neg / total
if neg_rate > 0.35:
    st.error(f"⚠️ 负面情绪偏高（{neg_rate:.0%}），建议关注下方负面热帖。")
elif neg_rate > 0.2:
    st.warning(f"负面占比 {neg_rate:.0%}，处于需留意区间。")

# 负面告警（由 collector.py 采集时写入，命中「负面 且 高互动/大V」）
alerts_df = db.fetch_alerts(topics=list(sel_topics) if use_history else None, limit=30)
if not alerts_df.empty:
    with st.expander(f"🔔 负面告警（{len(alerts_df)} 条，采集脚本自动捕捉）", expanded=neg_rate > 0.35):
        for _, a in alerts_df.head(15).iterrows():
            st.markdown(
                f"🔴 **[{a['topic']}]** @{a['username']} · `{a['reason']}` · "
                f"粉丝 {int(a['author_followers']):,}"
            )
            st.write(a["text"])
            if a["url"]:
                st.caption(f"{a['url']} · 告警于 {str(a['alerted_at'])[:16]}")
            st.markdown("---")

st.divider()


# ------------------------------------------------------------------ 图表行 1
col_left, col_right = st.columns([3, 2])

with col_left:
    ts = df.set_index("created_at").sort_index()
    # 按实际时间跨度自适应粒度：高热话题可能几秒内就有几百条，
    # 冷话题可能横跨数天，固定小时/天会让趋势要么挤成一根、要么太稀。
    span_sec = (ts.index.max() - ts.index.min()).total_seconds()
    if span_sec > 72 * 3600:
        freq, gran = "1D", "按天"
    elif span_sec > 12 * 3600:
        freq, gran = "1h", "按小时"
    elif span_sec > 3600:
        freq, gran = "15min", "按 15 分钟"
    elif span_sec > 600:
        freq, gran = "1min", "按分钟"
    else:
        freq, gran = "10s", "按 10 秒"
    st.subheader(f"情感趋势（{gran}）")
    grouped = (
        ts.groupby([pd.Grouper(freq=freq), "sentiment"]).size().unstack(fill_value=0)
    )
    for lbl in ["正面", "中性", "负面"]:
        if lbl not in grouped.columns:
            grouped[lbl] = 0
    fig = go.Figure()
    for lbl in ["正面", "中性", "负面"]:
        fig.add_trace(go.Scatter(
            x=grouped.index, y=grouped[lbl], name=lbl, mode="lines",
            stackgroup="one", line=dict(width=0.5, color=SENTIMENT_COLORS[lbl]),
        ))
    fig.update_layout(height=340, margin=dict(l=0, r=0, t=10, b=0),
                      legend=dict(orientation="h", y=1.1), hovermode="x unified")
    st.plotly_chart(fig, use_container_width=True)
    lo = ts.index.min().tz_convert(None).strftime("%m-%d %H:%M")
    hi = ts.index.max().tz_convert(None).strftime("%m-%d %H:%M")
    span_min = span_sec / 60
    span_txt = f"{span_min:.0f} 分钟" if span_min < 120 else f"{span_sec/3600:.1f} 小时"
    st.caption(f"覆盖窗口（UTC）：{lo} → {hi}，共约 {span_txt}。"
               + ("　热度高，样本集中在极短时间内。" if span_min < 30 else ""))

with col_right:
    st.subheader("情感分布")
    dist = df["sentiment"].value_counts()
    fig2 = px.pie(values=dist.values, names=dist.index, hole=0.55,
                  color=dist.index, color_discrete_map=SENTIMENT_COLORS)
    fig2.update_layout(height=340, margin=dict(l=0, r=0, t=10, b=0),
                       legend=dict(orientation="h", y=-0.1))
    fig2.update_traces(textinfo="percent+label")
    st.plotly_chart(fig2, use_container_width=True)


# ------------------------------------------------------------------ 图表行 2
col_a, col_b = st.columns(2)

with col_a:
    st.subheader("热词 / 话题 Top 15")
    terms = top_terms(df["text"].tolist(), n=15)
    if terms:
        tdf = pd.DataFrame(terms, columns=["词", "次数"]).iloc[::-1]
        figt = px.bar(tdf, x="次数", y="词", orientation="h")
        figt.update_traces(marker_color="#4C8BF5")
        figt.update_layout(height=380, margin=dict(l=0, r=0, t=10, b=0))
        st.plotly_chart(figt, use_container_width=True)
    else:
        st.info("暂无足够词频数据。")

with col_b:
    st.subheader("最具影响力作者 Top 10")
    authors = (
        df.groupby(["username", "author_name"])
        .agg(提及数=("id", "count"), 互动=("engagement", "sum"),
             粉丝=("author_followers", "max"),
             情感均值=("sentiment_score", "mean"))
        .reset_index()
        .sort_values("互动", ascending=False)
        .head(10)
    )
    authors["情感"] = authors["情感均值"].apply(sentiment.label)
    st.dataframe(
        authors[["username", "提及数", "互动", "粉丝", "情感"]],
        use_container_width=True, hide_index=True,
        column_config={
            "username": "账号", "粉丝": st.column_config.NumberColumn(format="%d"),
            "互动": st.column_config.NumberColumn(format="%d"),
        },
    )


st.divider()


# ------------------------------------------------------------------ 热帖
st.subheader("重点推文")

# 入选门槛：粉丝量 和 互动量 都要达到，才算「重点」
fc1, fc2, _ = st.columns([1, 1, 2])
min_followers = fc1.number_input("最低粉丝量", min_value=0, value=1000, step=500,
                                 help="低于此粉丝量的推文不进入重点推文")
min_engagement = fc2.number_input("最低互动量", min_value=0, value=10, step=5,
                                  help="互动=点赞+转推+回复+引用，低于此值不入选")

qualified = df[(df["author_followers"] >= min_followers) & (df["engagement"] >= min_engagement)]
st.caption(f"符合门槛（粉丝≥{min_followers:,} 且 互动≥{min_engagement}）的推文：{len(qualified)} / {len(df)} 条")

tab_hot, tab_neg, tab_pos = st.tabs(["🔥 高互动", "😠 负面热帖", "😊 正面热帖"])


def render_tweets(subset: pd.DataFrame):
    if subset.empty:
        st.info("没有同时满足粉丝量和互动量门槛的推文。可调低上方门槛试试。")
        return
    for _, r in subset.iterrows():
        badge = SENTIMENT_COLORS[r["sentiment"]]
        st.markdown(
            f"<span style='color:{badge};font-weight:600'>●</span> "
            f"**@{r['username']}** · 👍{r['likes']} 🔁{r['retweets']} 💬{r['replies']} "
            f"· 粉丝 {r['author_followers']:,}",
            unsafe_allow_html=True,
        )
        st.write(r["text"])
        if r["url"]:
            st.caption(r["url"])
        st.markdown("---")


with tab_hot:
    render_tweets(qualified.sort_values("engagement", ascending=False).head(8))
with tab_neg:
    render_tweets(qualified[qualified["sentiment"] == "负面"].sort_values("engagement", ascending=False).head(8))
with tab_pos:
    render_tweets(qualified[qualified["sentiment"] == "正面"].sort_values("engagement", ascending=False).head(8))


# ------------------------------------------------------------------ 原始数据 + 导出
with st.expander("查看 / 导出原始数据"):
    show_cols = ["created_at", "username", "text", "lang", "sentiment",
                 "sentiment_score", "likes", "retweets", "replies", "author_followers", "url"]
    st.dataframe(df[show_cols].sort_values("created_at", ascending=False),
                 use_container_width=True, hide_index=True)
    st.download_button(
        "⬇️ 下载 CSV", df[show_cols].to_csv(index=False).encode("utf-8-sig"),
        file_name=f"x_sentiment_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
        mime="text/csv",
    )
