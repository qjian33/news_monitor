"""预置监控话题 —— 采集脚本(collector.py)和面板(app.py)共用。

每个话题一套优化过的 X 搜索表达式，不用 cashtag（低配额档可能不可用），
公司名/币名代替，任何档位都稳。
"""

PRESETS = {
    "📈 美国股市": '("stock market" OR "US stocks" OR "S&P 500" OR Nasdaq OR "Dow Jones" OR "Wall Street" OR 美股)',
    "🇺🇸 特朗普": '(Trump OR "Donald Trump" OR MAGA OR 特朗普)',
    "🚀 马斯克": '("Elon Musk" OR Musk OR Tesla OR 马斯克)',
    "🌐 Web3": '(web3 OR "web 3" OR NFT OR DeFi OR DAO OR blockchain OR 区块链)',
    "🪙 币圈 / 加密货币": '(crypto OR cryptocurrency OR Bitcoin OR Ethereum OR altcoin OR 币圈 OR 加密货币)',
}
