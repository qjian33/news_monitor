# X 舆情监控面板

监控 X（Twitter）上关于某关键词/品牌的推文舆情，接入 **X API v2**，用 Streamlit 呈现情感分析与可视化。没有配置 API Token 时自动进入**演示模式**（示例数据），一打开就能跑。

## 功能

- **两种数据源**：⚡实时 API（当下最近 7 天）／🗄️历史库（读 SQLite，看跨天/跨周）
- **预置话题**：美国股市 / 特朗普 / 马斯克 / Web3 / 币圈，一键切换 + 自定义
- **多语言情感分析**：英文 VADER、中文 SnowNLP，其它语言退回内置极性词典
- **核心指标**：提及量、净情感值、正/负面数、互动总量、潜在触达
- **定时采集入库**：`collector.py` 定期抓各话题存进 SQLite，突破 7 天窗口限制
- **负面告警**：采集时命中「负面 且 高互动/大V」自动写入告警表 + `alerts.log`（可选 webhook 外发）
- **可视化**：情感趋势堆叠面积图（粒度随跨度自适应）、分布环形图、热词 Top15、影响力作者榜
- **重点推文**：高互动 / 负面热帖 / 正面热帖 三个视图
- **导出**：一键下载 CSV（UTF-8-SIG，Excel 友好）

## 定时采集 + 告警

面板的「实时」模式只能看最近 7 天。要看长期趋势，用 `collector.py` 持续采集入库：

```bash
python3 collector.py --once            # 抓一轮就退出（配 cron 用）
python3 collector.py --interval 10     # 常驻，每 10 分钟抓一轮
python3 collector.py --once --topics 特朗普 马斯克   # 只抓指定话题
```

配 cron 每 10 分钟自动跑：

```cron
*/10 * * * * cd /path/to/x-sentiment-dashboard && /usr/bin/python3 collector.py --once >> collect.log 2>&1
```

采集脚本会把数据写进 `data.db`，面板切到 **🗄️ 历史库** 即可查询跨天/跨周数据。
负面告警阈值和 webhook 在 `.env` 里配（见 `.env.example`）：留空 `ALERT_WEBHOOK_URL` 则只记 `alerts.log`；填入钉钉/Slack 的 text webhook 才会外发。

> ⚠️ X API 免费/基础档每月读取额度有限，抓多了会返回 `402 credits depleted`。届时实时模式会提示，改用历史库看存量数据即可。

## 快速开始

```bash
cd x-sentiment-dashboard
pip install -r requirements.txt

# 接真实数据（可选）：复制并填入 Bearer Token
cp .env.example .env
#   然后编辑 .env，填 X_BEARER_TOKEN

streamlit run app.py
```

浏览器打开 http://localhost:8501

## 获取 X API Bearer Token

1. 到 <https://developer.x.com/> 申请开发者账号并创建 App
2. 在 App 的 **Keys and tokens** 里生成 **Bearer Token**
3. 填进 `.env` 的 `X_BEARER_TOKEN=`

> recent search 端点在免费/基础档有调用额度限制，页数抓多了会触发 429 限流，面板会自动重试并提示。

## 部署到 Streamlit Community Cloud

配置读取顺序：**环境变量/`.env`（本地）→ `st.secrets`（云端）**，所以云端不用 `.env`。

1. 把项目推到 GitHub（`.env` 已被 `.gitignore` 排除，**不会**上传，token 安全）。
2. 到 <https://share.streamlit.io> 连接仓库，主文件选 `app.py`。
3. 在 **App → Settings → Secrets** 里粘贴（参考 `.streamlit/secrets.toml.example`）：
   ```toml
   X_BEARER_TOKEN = "你的 Bearer Token"
   DEFAULT_QUERY = "Anthropic OR Claude"
   ```

⚠️ **两个部署限制，务必知道：**

- **定时采集不会在 Streamlit Cloud 上跑**。云端只运行这个 web app，`collector.py` 是独立的常驻/cron 进程，得放在你自己的机器或一台服务器上跑。
- **SQLite 数据是临时的**。Streamlit Cloud 无持久磁盘，每次重启/重部署 `data.db` 都清空。所以纯云端部署下「🗄️ 历史库」攒不下长期数据——实时模式可正常用；要真正用历史库/告警，需把 collector + 一个持久数据库（如托管 Postgres）放到有持久盘的主机上。

## 文件结构

| 文件 | 作用 |
|------|------|
| `app.py` | Streamlit 主程序与全部可视化 |
| `x_client.py` | X API v2 封装（翻页、字段展开、限流处理） |
| `sentiment.py` | 多语言情感分析，依赖缺失自动降级 |
| `topics.py` | 预置话题的搜索表达式（面板与采集脚本共用） |
| `db.py` | SQLite 存储层（存/取推文、告警去重、库概况） |
| `collector.py` | 定时采集脚本 + 负面告警 |
| `sample_data.py` | 演示模式的确定性示例数据（无真实用户信息） |

## 安全说明

- Token 从环境变量/`.env`（本地）或 `st.secrets`（云端）读取；`.env` 与 `secrets.toml` 均在 `.gitignore` 中，不会上传。
- 演示数据为程序生成，不含任何真实账号信息。
- 部署前确认 `git status` 里没有 `.env` / `secrets.toml` / `data.db`。
