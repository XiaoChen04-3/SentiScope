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
| sentiscope/analysis/ | 情绪识别、行为与价格预期标注、原文证据校验、SQLite 幂等缓存 |
| sentiscope/providers/ | OpenCode 与 Tushare 接口 |
| sentiscope/reporting/ | 日统计、CSV 导出、HTML 模板、样式与交互脚本，生成时内联 |
| sentiscope/research/ | 可选的主题聚类、时间窗口与历史报告校验，日常流程不加载 |
| tests/、examples/ | 离线测试与模拟输入 |

独立命令使用 python -m 加模块名。sentiscope.collection.feed 可单独读取主帖，sentiscope.collection.replies 支持雪球或股吧楼内回复。sentiscope.research.workflow 首次编码需下载 BGE 模型，sentiscope.research.verify 用于校验研究快照。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover
~~~

## 逐日指标与同条发言关联

默认分析和离线复跑均生成以下文件。全期按发言等权，逐日按北京时间发布日归组。没有可计分样本时输出空值。

| 文件 | 内容 |
|---|---|
| daily_signals.csv | 每标的、每天一行，包含情绪、预期、当前交易、交集条数和同日行情 |
| joint.csv | 日期、情绪、价格预期、行为、行为时间的联合计数。保留历史、条件、计划和待处理行 |
| summary.csv | 全期与逐日汇总，分全部、列表和楼内三种口径 |

净情绪 S 沿用原定义，分母为 scored。净预期 E 为涨减跌除以涨、跌、平的合计 E_n。净交易倾向 B 为买入和加仓减去卖出和减仓的净数，除以当前四种操作的合计 B_n。持有和观望另计。行为按发言归日，无法据此确认成交时间或金额。

sent_price、sent_trade、price_trade 分别统计情绪与预期、情绪与当前交易、预期与当前交易。仅当一条发言同时有两个明确方向时计入。积极、涨、买入或加仓为正方向，消极、跌、卖出或减仓为负方向。triple 要求三项都有方向。后缀 _n、_same、_diff 分别表示交集、完全同向和存在分歧的条数。三项交集也计入各对，不能相加。关联表展示同条共现，不推断因果或跨日预测。模型在同一次标注中产生三种标签，可能存在共同偏差。

在 HTML 选择日期、维度与格子可定位对应原文。日线按发布日期并排展示，周末和缺失日不填值。采集首尾日通常不完整，不宜把小样本极值解释成稳定趋势。

## 模型服务和讨论

在仓库根目录运行。先查询服务实际返回的模型，再保存非密钥配置。默认模型为 deepseek-v4.1-flash。OpenCode Go 的示例如下。

~~~powershell
.\.venv\Scripts\python.exe -m sentiscope.providers.settings --base-url https://opencode.ai/zen/go/v1
.\.venv\Scripts\python.exe -m sentiscope.providers.settings --base-url https://opencode.ai/zen/go/v1 --model deepseek-v4.1-flash --save
~~~

可替换成兼容 GET /models 和 POST /chat/completions、支持 JSON 输出的服务根地址，包含所需的 /v1。远程地址要求 HTTPS。配置保存到用户目录 .sentiscope/provider.json，仅含 baseUrl、model、keyEnv。默认隐藏输入或读取 SENTISCOPE_API_KEY。自定义密钥环境变量名用 --key-env。临时覆盖可用 SENTISCOPE_BASE_URL、SENTISCOPE_MODEL、SENTISCOPE_KEY_ENV。更换服务时使用该服务专属密钥。显式指定的模型不可用时不会替换。在线主流程先校验服务，再启动采集。

名称优先沿用同代码存档或采集到的雪球页面标题，在线可查腾讯行情和东方财富，最后从同代码雪球标签解析。未命中保留代码。支持带交易所前缀的沪深北证券和雪球板块。交易所 ETF 可查名称，不承诺场外基金或 ETF 日线覆盖。板块行情参照单独配置，不从证券名称推断。

主流程默认先生成统计，再对一个样本持续性问题做单次分析。--discussion off 可仅生成统计。对于已有目录，建议单独执行以下命令，不会重抓或重新标注。将 $run 换成包含 messages.jsonl、labels.jsonl、summary.csv 的目录。

~~~powershell
$run = 'runs/BK0088_20261215_135310_788233'
.\.venv\Scripts\python.exe -m sentiscope.discussion $run --mode debate
.\.venv\Scripts\python.exe -m sentiscope.discussion $run --mode debate --offline
~~~

- single 仅 A。independent 在触发时执行 A、盲审 B 与 J。debate 再增加 B 质询、A 答复。默认每次最多 6 次逻辑调用，--budget 可调整。网络重试另计。--model-a、--model-b、--model-j 可以指定同一服务中的不同角色模型。
- --question 传入一条待核主张，--dependency authors 表示依赖作者键，--dependency cause 表示依赖尚未接入的外部事实。--conflict E1 E2 用于研究员已核对同对象同期限的相反原文，需先查看同一快照的 ID。--threshold 默认 0.5。--cutoff 使用带时区时间，例如 2026-12-15T14:00:00+08:00。--previous 可记录上次裁决标识。
- discussion/快照摘要/主张摘要 下查看 snapshot.json、turns.jsonl、runs.jsonl 和 HTML，只有通过裁判校验才产生 verdicts.jsonl。时序报告页脚提供最近一次回顾的入口。历史回放单独打开。离线同参数只读已有效的阶段并重新渲染，不请求服务。统计输入、模型、提示或上游发生变化会使相应缓存失效。
- 发言按层抽取至多 64 条，每层最多一条，统计用全部合格记录。只向角色提供脱敏节选与统计，作者标识、雪球原链接及消息 ID 留在本地。模型费用以服务账单为准。历史回放按现有标签重算，不代表历史时刻已经运行过模型。

实现见 [讨论调度](sentiscope/discussion.py)、[证据快照](sentiscope/analysis/snapshot.py) 和 [复核页](sentiscope/reporting/discussion.py)。
