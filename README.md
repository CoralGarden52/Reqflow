<p align="center">
  <img src="web/src/assets/reqflow-mark.png" width="112" alt="ReqFlow Logo" />
</p>

<h1 align="center">ReqFlow · 研发需求与项目协同助手</h1>

<p align="center">从团队讨论到需求提案、人工审批与项目知识沉淀</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/FastAPI-API-2563EB?style=flat-square&amp;logo=fastapi&amp;logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Pydantic-2-2563EB?style=flat-square&amp;logo=pydantic&amp;logoColor=white" alt="Pydantic 2" />
  <img src="https://img.shields.io/badge/React-19-2563EB?style=flat-square&amp;logo=react&amp;logoColor=white" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5.8-2563EB?style=flat-square&amp;logo=typescript&amp;logoColor=white" alt="TypeScript 5.8" />
  <img src="https://img.shields.io/badge/Vite-6-2563EB?style=flat-square&amp;logo=vite&amp;logoColor=white" alt="Vite 6" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/SQLite-项目存储-18181B?style=flat-square&amp;logo=sqlite&amp;logoColor=white" alt="SQLite 项目存储" />
  <img src="https://img.shields.io/badge/Redis-可选缓存-18181B?style=flat-square&amp;logo=redis&amp;logoColor=white" alt="Redis 可选缓存" />
  <img src="https://img.shields.io/badge/RabbitMQ-可选任务队列-18181B?style=flat-square&amp;logo=rabbitmq&amp;logoColor=white" alt="RabbitMQ 可选任务队列" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-18181B?style=flat-square" alt="Apache License 2.0" /></a>
</p>

<p align="center">
  简体中文 · <a href="README_EN.md">English</a> · <a href="#源码安装与启动">快速开始</a> · <a href="#核心能力">核心能力</a> · <a href="#技术架构">技术架构</a> · <a href="#文档导航">文档导航</a>
</p>

## 项目介绍

ReqFlow 面向研发团队，将群聊讨论、项目资料和代码上下文整理为可执行的需求、依赖、风险与任务，并通过人工审批维护正式项目状态。它把讨论、分析、审批和知识沉淀放进同一条协作流程，帮助团队持续跟进“讨论了什么、决定了什么、接下来做什么”。

团队可以在站内群聊或飞书中发起讨论，由需求、依赖、风险等 Agent 分工分析，生成可逐项审核的变更提案。每个项目会话拥有独立的上下文与 Wiki，后续问答和分析可以复用已整理的事实，减少反复补充背景。

| 场景 | ReqFlow 提供的支持 |
| --- | --- |
| 需求澄清与评审 | 汇总讨论和资料，整理需求、验收条件及待确认问题 |
| 项目推进与协作 | 分析依赖和风险，通过看板、时间线等视图跟进工作 |
| 项目知识维护 | 协作文档、资料解析与 LLM Wiki，关联来源和历史版本 |
| 结合代码分析 | 按会话绑定项目目录，读取代码上下文；站内可显式进入修改流程 |

**技术栈：** Python 3.10+ · FastAPI · Pydantic 2 · React 19 · TypeScript · Vite · SQLite · Tiptap / Yjs · Docling；Redis / RabbitMQ 用于可选缓存与多 Worker 部署。

## 典型工作流程

1. **创建协作空间**：创建站内群聊，通过群号加入或搜索用户名邀请成员；也可以在飞书群中使用机器人。
2. **补充项目背景**：上传资料，按需绑定项目目录，让 Agent 了解已有文档与代码。
3. **发起整理**：成员自由讨论后，发送 `@ReqFlow 整理需求` 或 `/reqflow`，启动项目分析。
4. **形成候选变更**：需求分析完成后，并行分析依赖与风险，再合并为必要的候选提案。
5. **审核并跟进**：成员提出意见，Owner 或 Manager 逐条通过或驳回；已通过的内容进入正式项目状态。
6. **积累项目记忆**：将有长期价值的事实整理为 Wiki 笔记，在后续问答与分析中自动召回。

## 核心能力

### 多人群聊与飞书协作

- 站内群聊使用登录身份发言，每个群聊有独立群号，注册用户可通过群号加入。
- 通过完整用户名或用户 ID 搜索并邀请成员，无需浏览全站用户列表。
- 群聊消息实时更新；发起整理后，界面立即显示消息与运行提示。
- 飞书通过机器人接收消息与整理请求，分析结果回到对应飞书会话。

**飞书群聊与站内群聊是独立渠道，不进行消息镜像，也不自动共享聊天上下文。** 两种渠道复用同一套项目分析与治理能力，各自管理会话和项目目录绑定。

### 需求整理与逐项审批

原生 Agent 与子 Agent 按服务端固定流程协作：

```text
成员讨论与项目资料
        ↓
      需求分析
        ↓
  依赖分析 ∥ 风险分析
        ↓
      综合提案
        ↓
  人工审批 → 正式项目状态
```

各分析角色独立返回结果，由主 Agent 合并，减少并行结果互相覆盖。提案优先保留重要变更，合并重复内容，控制审批数量。

每个待审批条目支持填写意见和单独审批，允许部分通过。需求、决策、任务、依赖和风险保留版本与变更历史；来源及内部编号在后端保留，普通协作页面以易读内容呈现。

### 项目视图

站内群聊提供看板、表格、时间线、日历、仪表盘与成员活跃度，以及文档、记事板和项目模板。团队可以在讨论之外查看进度、安排工作和沉淀资料。

### 文档与 LLM Wiki

项目「文档」页支持 Tiptap + Yjs 实时协作、远端光标、IndexedDB 断线恢复、图片和附件内容块、`/` 插入菜单、锚点评论、建议模式、站内通知、逐人 ACL、命名版本、文档树拖动、可撤销的公开只读链接和 Markdown 导出。在线文档可作为项目知识来源，上传的 PDF、Office 等原始资料在「上传资料」中管理。Yjs 房间由单 Gateway 进程负责广播，更新和检查点保存在项目 SQLite；多进程广播需在横向扩展前补齐。详见 [文档编辑与协作设计](docs/PROJECT_DOCUMENT_EDITING_AND_COLLABORATION.zh-CN.md)。

支持上传 TXT、Markdown、CSV、JSON，以及通过可选文档解析依赖 Docling 读取 PDF、Word、Excel、PowerPoint 等资料。首次解析 PDF 时可能需要下载布局与 OCR 模型。

Wiki 从原始资料和项目记忆中增量整理具体事实，优先更新已有笔记，仅在有必要时创建新页面。它用于保存项目知识，不承担审批角色，也不为资料缺失自动生成抽象报告。

```text
项目 Wiki/
├── purpose.md           # 知识库目标与范围
├── schema.md            # 笔记组织规则
├── raw/                 # 原始资料与资源
├── wiki/
│   ├── index.md         # 知识索引
│   ├── overview.md      # 项目知识概览
│   ├── log.md           # 更新日志
│   ├── entities/        # 人物、组织、产品等实体
│   ├── concepts/        # 概念与技术
│   ├── sources/         # 资料摘要
│   └── synthesis/       # 有必要保留的综合笔记
└── .llm-wiki/           # 知识维护元数据
```

笔记使用 Markdown、元数据与 `[[wikilink]]` 建立关联，可形成知识图谱。摄入、查询和维护分别负责知识更新、检索与链接检查；来源和历史版本用于内部追踪。

### 原生上下文、记忆与代码能力

- 使用原生记忆提取、上下文压缩和换窗续接，在后续会话中自动召回相关项目记忆。
- Agent 可通过 Glob、Grep、Read 等工具读取项目资料和代码。
- Owner 或 Manager 可为站内或飞书会话绑定本地项目目录；飞书支持目录绑定与只读代码分析，站内群聊还可显式切换到“修改项目”执行代码变更。
- 代码执行使用平台对应的沙箱机制：Windows ACL 与受限 Token、Linux namespaces 与 seccomp、macOS Seatbelt。具体边界见[沙箱设计](docs/SANDBOX_DESIGN.zh-CN.md)。

**审批通过会更新正式项目状态；修改代码需要单独进入项目执行流程。** 项目记忆也不会代替人工审批。

### 持久化与跨项目协作

Inbox 先记录整理请求、审批事件与子任务结果，Outbox 先保存群回复和提醒，再发送与重试，降低运行中断后遗漏处理或通知的概率。

跨项目通信复用原生会话通信能力，在双方授权范围内交换项目进度，协助识别依赖与阻塞，不自动共享全部群聊内容。

## 技术架构

```mermaid
flowchart TD
    Web["Web · React / TypeScript"] --> Gateway["Gateway · FastAPI"]
    Feishu["飞书机器人 · 长连接"] --> Gateway
    Gateway --> Analysis["Agent 编排 · 需求 / 依赖 / 风险 / 综合"]
    Analysis --> Proposal["候选变更提案"]
    Proposal --> Review["Owner / Manager 逐项审批"]
    Review --> Store[("SQLite · 正式状态 / 历史 / Inbox / Outbox")]
    Gateway --> Knowledge["Tiptap / Yjs 协作文档 · Docling 资料解析 · LLM Wiki"]
    Knowledge --> Store
    Gateway -. "可选缓存与更新提醒" .-> Redis["Redis"]
    Gateway -. "可选任务分发" .-> Queue["RabbitMQ"]
    Queue --> Workers["独立 Worker · 文档 / Wiki / 分析 / 通知"]
    Workers --> Store
```

| 层次 | 技术与职责 |
| --- | --- |
| Web 界面 | React 19、TypeScript、Vite；项目视图、群聊和审批交互 |
| 协作文档 | Tiptap + Yjs；WebSocket 同步，IndexedDB 保存本地编辑状态 |
| 服务与渠道 | FastAPI、Uvicorn、WebSocket / SSE、飞书 SDK |
| Agent 运行时 | Python、Pydantic、模型适配层、工具调用、子 Agent 与会话记忆 |
| 资料与知识 | Docling 可选解析、Markdown Wiki、实体关联与上下文召回 |
| 业务持久化 | SQLite 保存项目状态、审批、事件、Inbox / Outbox 与持久任务 |
| 可选中间件 | Redis 缓存与更新提醒；RabbitMQ + aio-pika 分发独立进程任务 |

默认使用本地调度，无需 Redis 或 RabbitMQ。启用外部 Worker 后，SQLite 仍是业务数据依据，Redis 和消息队列不替代正式状态与审批记录。当前多 Worker 方案面向单机多进程，共用数据库路径；Yjs 文档房间仍由单 Gateway 进程广播。部署方法与实测边界见[单机多 Worker 与性能实测](docs/SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)。

## 源码安装与启动

需要 Python 3.10+；构建 Web 界面还需要 Node.js 与 npm。以下命令在仓库根目录执行。

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gateway,documents]"
cd web
npm ci
npm run build
cd ..
.\.venv\Scripts\python.exe -m reqflow.gateway.main --host 127.0.0.1 --port 8881
```

### macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[gateway,documents]"
cd web
npm ci
npm run build
cd ..
.venv/bin/python -m reqflow.gateway.main --host 127.0.0.1 --port 8881
```

打开 `http://127.0.0.1:8881/projects`。首次启动会生成 `default` 账户并在终端打印随机初始密码，使用该密码登录后配置模型和协作项目。

### 模型配置

在仓库根目录的 `.env` 中填写所用模型厂商的 API Key，例如 `DEEPSEEK_API_KEY`，并在 Web 设置中选择对应厂商和模型。也可使用 `REQFLOW_MODEL_PROVIDER`、`REQFLOW_MODEL_NAME`、`REQFLOW_BASE_URL` 与 `REQFLOW_API_KEY` 配置模型连接。

Key 是大模型服务凭证；飞书 App ID 与 App Secret 是消息渠道凭证，两者分别配置。不要将真实密钥提交到仓库。

## 飞书接入

1. 在飞书开放平台创建企业自建应用，启用机器人能力。
2. 在 `.env` 中配置 `FEISHU_APP_ID` 与 `FEISHU_APP_SECRET`。
3. 在“事件与回调”中选择长连接，并添加“接收消息”事件 `im.message.receive_v1`。
4. 根据私聊、群聊或群内 @ 消息等使用场景配置消息权限，发布应用版本并将机器人加入目标群。
5. 启动 Gateway 并启用飞书渠道，在群中发送消息，再 `@ReqFlow` 发起整理。

Windows 示例：

```powershell
.\.venv\Scripts\python.exe -m reqflow.gateway.main --host 127.0.0.1 --port 8881 --channels feishu
```

macOS / Linux 使用 `.venv/bin/python` 执行相同模块及参数。长连接模式无需配置公网 Webhook 地址。完整配置、权限和排查步骤见[飞书端到端接入指南](docs/FEISHU_END_TO_END.zh-CN.md)。

## 数据与部署

Gateway 在本机运行，默认数据目录为 `~/.reqflow`，具体位置以运行配置为准。项目状态、审批记录、会话记忆和文档需要随部署一起备份。

模型请求会发送到所配置的模型服务，飞书消息通过飞书渠道收发；绑定项目目录前应确认该项目允许读取与使用的范围。

## 代码目录

```text
Reqflow/
├── reqflow/
│   ├── agent/          # Agent 运行时与执行权限
│   ├── gateway/        # FastAPI、Web API 与消息渠道
│   ├── projects/       # 需求治理、审批、文档、Wiki 与 Worker
│   ├── subagents/      # 子 Agent 调度与结果管理
│   ├── memory/         # 项目记忆与会话检索
│   ├── model/          # 模型厂商适配
│   └── tools/          # 内置工具与外部能力接入
├── web/                # React + TypeScript 前端
├── desktop/            # Electron 桌面外壳
├── sdk-ts/             # Gateway 的 TypeScript HTTP 客户端
├── examples/           # 使用示例
├── tests/              # 自动化测试
└── docs/               # 产品、架构与接入文档
```

## 文档导航

- [站内群聊](docs/NATIVE_GROUP_CHAT.zh-CN.md)
- [飞书接入与排查](docs/FEISHU_END_TO_END.zh-CN.md)
- [LLM Wiki](docs/PROJECT_LLM_WIKI.zh-CN.md)
- [文档编辑与协作](docs/PROJECT_DOCUMENT_EDITING_AND_COLLABORATION.zh-CN.md)
- [项目目录与 Wiki](docs/PROJECT_WORKSPACE_AND_WIKI.zh-CN.md)
- [原生上下文与项目记忆](docs/PROJECT_NATIVE_CONTEXT.zh-CN.md)
- [跨项目通信与持久化](docs/PROJECT_COMMUNICATION_AND_DURABILITY.zh-CN.md)
- [单机多 Worker 与性能实测](docs/SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)
- [沙箱设计](docs/SANDBOX_DESIGN.zh-CN.md)
- [产品与技术设计](docs/REQFLOW_PRD_AND_TECHNICAL_DESIGN.zh-CN.md)

## 贡献与许可

欢迎围绕需求整理、项目协同、渠道接入和知识管理提交问题与改进。开发协作方式见[贡献指南](CONTRIBUTING.md)。

本项目采用 [Apache License 2.0](LICENSE)。引用信息见 [CITATION.cff](CITATION.cff)。感谢 [phidata](https://github.com/phidatahq/phidata) 与 [OpenAI Agents SDK](https://github.com/openai/openai-agents-python) 等开源项目提供的参考。
