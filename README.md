# SentiScope

从雪球讨论中提取投资情绪，逐日对照行情，并在离线报告中追溯每条判断的证据。

## 使用

在仓库根目录打开 PowerShell。首次安装主流程所需依赖。

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-stock-feed.txt
~~~

双击 **run_stock_feed.cmd**，输入单个股票或板块代码，例如 SH601166 或 BK0088。在 Edge 中登录雪球。程序遍历可见列表和回复，生成 runs 下的独立目录，成功后用默认浏览器打开 index.html。命令行不带 --open 时只写文件并打印路径。原有 pipeline.py 仍可使用。

~~~powershell
.\.venv\Scripts\python.exe -m sentiscope BK0088 --open
~~~

**在线流程会产生模型费用。** 遵守数据源条款和使用授权。缺少缓存时，规则脱敏后的发言及相关上下文会发送到 OpenCode，Tushare 接收标的和日期。按提示隐藏输入密钥，或预先设置 OPENCODE_API_KEY、TUSHARE_TOKEN。可选 EFUNDS_AUTHOR_KEY 用于生成作者代号。不要将密钥、浏览器会话、原文或运行目录提交到 Git。

### 离线试用与恢复

~~~powershell
.\.venv\Scripts\python.exe -m sentiscope BK0088 --input examples/demo.jsonl --offline --open
~~~

示例包含两条模拟发言。没有模型缓存时显示待处理，不会调用外部服务。对已有运行目录使用 --resume 加目录路径。有 messages.jsonl 时复用本地消息，--offline 时仅查询本地标签与行情。复跑覆盖该目录中的派生报表，保留原始采集日志。缓存位于 .work 和 market_daily。

## 阅读报告

- **逐日情绪与行情**。点日期查看当天原文，点图例查看该类发言。发言按北京时间归日，日变化不跨缺失日期。中证白酒 399997.SZ 是 BK0088 的行情参照。
- **原文与证据**。右侧抽屉支持日期、情绪、交易行为和原文或 ID 联合过滤。按 Esc 返回。HTML 内含全部原文，分享前请核对授权。查看报告只需 HTML，下载链接需要同目录 CSV。
- **方法**。净情绪 S =（积极 − 消极）÷（积极 + 消极 + 中性）。混合计入可识别态度，不进入分母。未明确表达不视作中性。投资情绪、行为和价格预期分别判断。当前买卖仅为自述候选，不代表实际成交。
- **输出**。summary.csv 提供全期、逐日、列表和楼内口径，actions.csv 记录行为及时间，audit.csv 提供原文证据。messages.jsonl 与 labels.jsonl 保留原始 ID。

## 工程结构

| 位置 | 责任 |
|---|---|
| sentiscope/cli.py | 参数、任务编排和报告启动 |
| sentiscope/collection/ | 雪球会话、列表、楼内回复、断点和文件写入 |
| sentiscope/messages.py | 消息读写、标准化及脱敏 |
| sentiscope/analysis/ | 情绪识别、行为复核、SQLite 幂等缓存 |
| sentiscope/providers/ | OpenCode 与 Tushare 接口 |
| sentiscope/reporting/ | 日统计、CSV 导出、HTML 模板、样式与交互脚本，生成时内联 |
| sentiscope/research/ | 可选的主题聚类、时间窗口与历史报告校验，日常流程不加载 |
| tests/、examples/ | 离线测试与模拟输入 |

独立命令使用 python -m 加模块名。sentiscope.collection.feed 可单独读取主帖，sentiscope.collection.replies 支持雪球或股吧楼内回复。sentiscope.research.workflow 首次编码需下载 BGE 模型，sentiscope.research.verify 用于校验研究快照。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover
~~~
