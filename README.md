# SentiScope

Collect Chinese investor discussions, trace sentiment back to individual messages, and compare daily trends with market data.

面向 A 股个股与板块的投资者讨论研究工具。以一个标的为单位采集雪球主帖和楼内回复，分别记录投资情绪、作者自述行为和价格预期。生成的 HTML 可离线打开，CSV 可用于核对证据。

## 快速试用

在 Windows PowerShell 中进入仓库根目录，使用 Python 3.11 创建虚拟环境。以下示例只安装主流程依赖，使用两条虚构发言，无需登录或 API 密钥。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-stock-feed.txt
.\.venv\Scripts\python.exe pipeline.py BK0088 --input examples/demo.jsonl --offline
```

打开新建的 `runs/BK0088_*/index.html`。首次离线运行没有模型缓存，两条发言应显示为“待处理”。可以检查 `audit.csv` 中的原文、`summary.csv` 中的覆盖率和 `actions.csv` 中的行为统计。

## 采集与分析

在线采集需要 Microsoft Edge 和可用的雪球账号。请遵守数据源条款、访问限制及数据使用授权。先用一页主帖验证登录与采集。

```powershell
.\.venv\Scripts\python.exe stock_feed.py BK0088 --pages 1
```

**完整流程会遍历可见列表与回复，可能耗时并产生 API 费用。** 未加 `--offline` 时，缺少标签的发言及相关上下文会经脱敏后发送给 OpenCode，行情请求会向 Tushare 提交标的和日期。请先确认有权处理这些内容。按提示输入密钥，或配置环境变量 `OPENCODE_API_KEY` 和 `TUSHARE_TOKEN`。

```powershell
.\.venv\Scripts\python.exe pipeline.py BK0088
```

使用 `--resume` 加上已有运行目录可从断点继续。已有 `messages.jsonl` 时会直接复用本地消息。加上 `--offline` 可仅使用本地标签和行情。缓存位于 `.work/` 和 `market_daily/`，报告和缓存可能含发言原文，请妥善保管。双击 `run_stock_feed.cmd` 会用系统的 `py -3.11` 启动完整流程，需在该解释器中安装依赖。

## 其他工具

| 入口 | 用途 |
| --- | --- |
| `stock_feed.py` | 限定雪球主帖的页数或日期，输出到 `stock_feed_data/` |
| `reply_api.py` | 单独采集雪球或东方财富股吧的楼内回复 |
| `research.py` | v2 研究流程，按目标分析立场、聚类主题、聚合时间窗口，首次编码时下载 BGE 模型 |
| `verify_research.py` | 检查 v2 报告目录中的文件哈希与统计口径 |

各入口可用 `--help` 查看参数。运行研究流程和完整测试前，安装两组依赖。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover
```

## 如何解释结果

v3 净情绪为（积极数 − 消极数）除以积极、中性、消极三类的总数。分母为零时没有得分。混合态度计入可识别数量，单独列示。请结合覆盖率、采集停止原因和逐条证据解读结果。BK0088 使用中证白酒指数 399997.SZ 作为行情代理。讨论样本无法代表全部投资者，也无法单独证明情绪可预测收益。
