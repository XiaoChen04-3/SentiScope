# SentiScope

[![Python](https://img.shields.io/badge/Python-3.11%20~%203.12-blue.svg)](#安装)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Edge-0078D6.svg)](#桌面工作台)
[![Report](https://img.shields.io/badge/Report-Offline%20HTML-335DE5.svg)](#离线报告)

从雪球讨论中提取投资情绪、价格预期与自述交易行为，对齐 A 股日线与交易日历，输出可追溯原文证据的单文件离线研究报告。

统一文档区中的 [项目介绍与设计思想（图文版）](../docs/21-SentiScope-项目介绍与设计思想.html)、[Markdown 版](../docs/21-SentiScope-项目介绍与设计思想.md) 与 [九表数据库设计：全新重建](../docs/SentiScope_九表数据库设计_全新重建.html)。

## 核心特性

- **定向采集与断点续传**：调用本机 Edge 持久化会话采集雪球主帖与可选楼内回复，支持 `report.json` 断点恢复与作者匿名代号（`EFUNDS_AUTHOR_KEY`）。
- **三维独立标注与引文校验**：脱敏后独立识别**投资情绪**、**本人交易行为**与**价格预期**，非空判断须附带本人正文逐字引文，并通过 SQLite 幂等缓存复用于离线重算。
- **交易日历窗口与行情对齐**：按北京时间左闭右开切分交易周期、盘前/盘中、半日与小时窗口，对接 Tushare 日线、交易日历、市场/行业基准及复权因子。
- **确定性事件与受约束复核**：自动检测情绪与行情共现/背离等规则事件，支持 `--study-cutoff` 冻结时点（`asof`）、双盲 A/B 研究复核及独立后续观察收益账本。
- **单文件离线报告与桌面端**：样式、SVG 图表与数据全部内联至 `index.html`，双击即可查看；提供 Windows 本地桌面工作台。

## 安装

需要 Python `3.11 ~ 3.12`，在仓库根目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[collection]"
```

可选依赖组：`desktop`（Windows 本地桌面工作台）、`research`（可选 BGE/ONNX 主题聚类）。

## 快速开始

### 1. 离线试用（无需密钥与网络）

```powershell
.\.venv\Scripts\python.exe -m sentiscope BK0088 --input examples/demo.jsonl --offline --open
```

### 2. 配置模型服务

支持兼容 `GET /models` 与 `POST /chat/completions` 的服务（远程地址需 HTTPS，默认模型 `deepseek-v4.1-flash`）：

```powershell
.\.venv\Scripts\python.exe -m sentiscope.providers.settings --base-url https://opencode.ai/zen/go/v1
.\.venv\Scripts\python.exe -m sentiscope.providers.settings --base-url https://opencode.ai/zen/go/v1 --model deepseek-v4.1-flash --save
```

常用环境变量（也可在运行时隐藏输入）：`SENTISCOPE_API_KEY`（兼容 `OPENCODE_API_KEY`）、`TUSHARE_TOKEN`（拉取行情与日历）、`EFUNDS_AUTHOR_KEY`（可选作者代号盐值）。

### 3. 在线采集与研究

支持沪深北代码（`SH601318`、`SZ000001`、`SH510300`）、雪球板块（`BK0088`）或雪球 `/S/...` 链接：

```powershell
.\.venv\Scripts\python.exe -m sentiscope BK0088 --open
```

也可双击 [run_stock_feed.cmd](run_stock_feed.cmd) 启动；已有运行目录可使用 `--resume <目录>`、`--offline`、`--study-cutoff <ISO时间>` 复算（生成新目录，不覆盖原数据）。

### 4. 桌面工作台

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
.\.venv\Scripts\python.exe -m sentiscope.desktop
```

## 离线报告

`index.html` 可离线打开（CSV 下载需同目录文件），包含四个视图与右侧原文抽屉：

- **研究概览**：汇总 `S`（净情绪）、`E`（净预期）、`B`（净交易倾向）与样本覆盖，收盘折线与讨论柱图联动，支持切换研究时序粒度与翻阅市场研究发现。
- **窗口明细 / 作者对照 / 证据核查**：逐窗口核对数值、比较作者降权敏感性（`S_sqrt` / `S_combined`），以及按全部/列表/楼内口径检查共现结构。
- **右侧原文抽屉**：点击图表或事件定位原始发言，支持日期、情绪、预期、行为、关联与原文/ID 过滤，`Esc` 返回。

## 进阶子命令

- 离线重渲染历史报告（支持 `--combine` 多标的汇总）：`python -m sentiscope.reporting.rebuild --source <目录> --out <新目录>`
- 样本持续性讨论裁决（`single` / `independent` / `debate`）：`python -m sentiscope.discussion <运行目录> --mode debate`
- 独立跟踪 `asof` 事件后续观察收益（`T+1/5/10/20`）：`python -m sentiscope.analysis.outcomes --study <study目录> --market <行情json> --ledger <账本jsonl> --observed-at <时间>`
- 脱敏历史审计 fixture 重放：`python -m sentiscope.analysis.study_replay --symbol <代码> --audit <audit.csv> --bars <bars.jsonl> --out <目录> --offline`

## 项目结构

| 路径 | 说明 |
| --- | --- |
| `sentiscope/cli.py` | CLI 入口与主流程编排 |
| `sentiscope/desktop.py` / `workbench.py` | Windows 桌面工作台、DPAPI 配置与 Edge 悬浮按钮 |
| `sentiscope/collection/` | 雪球会话、列表、楼内回复与断点写入 |
| `sentiscope/providers/` | OpenAI 兼容模型服务、Tushare 行情与标的名称解析 |
| `sentiscope/analysis/` | 三维标注、交易窗口、事件检测、双盲研究、作者对照与后续收益 |
| `sentiscope/discussion.py` | 样本持续性多角色讨论与裁决 |
| `sentiscope/reporting/` | CSV 导出、单文件 HTML 报告渲染与离线重渲染 |
| `sentiscope/research/` | 可选的 BGE/ONNX 主题聚类与历史校验 |
| `tests/` / `examples/` | 离线单元测试与模拟输入 |

## 数据存储

[`sentiscope/schema.sql`](sentiscope/schema.sql) 是 SQLite 主库的唯一结构定义，包含标的、评论、标注、交易日历、日线、运行、日研、全期研判和研究证据九张业务表。数据库从空库初始化，不迁移旧版表结构。首次使用新版本前，删除旧版 `.db`、`.sqlite` 和对应的 `-wal`、`-shm` 文件，再重新采集或导入。

工作区级评论与当前标注保存在 `.work/sentiment.db`，行情数据缓存在 `market_daily/market_cache.db`。采集运行目录保留按列表生成的九表数据库快照、`report.json`、`messages.jsonl` 和标注结果。报告数据与研究展示表保存在运行目录 `.sentiscope/` 下的可重建 JSON/JSONL 文件中。分页状态、报告明细和 Agent 阶段缓存不再额外建数据库表。

## 测试与声明

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

如需运行本机 Edge 交互回归，先设置 `$env:SENTISCOPE_BROWSER_TEST = "1"` 再执行 `tests.test_browser`。

- **隐私与仓库约束**：切勿将 API 密钥、浏览器会话、原始讨论或 `runs/` 目录提交至 Git。
- **研究边界**：自述行为不代表真实成交，观察收益未计成本与滑点，所有输出仅供研究复核，不构成投资建议。
