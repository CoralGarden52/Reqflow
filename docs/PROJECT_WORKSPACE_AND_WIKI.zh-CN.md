# 站内项目工作区与 LLM Wiki

Wiki 已升级为分类知识、增量摄入、图谱、问答和维护组成的长期知识库。当前目录结构与机制见 [项目 LLM Wiki 与知识图谱](PROJECT_LLM_WIKI.zh-CN.md)；下方的旧目录说明已由该文档替代。

每个站内项目群现在有「项目看板、仪表盘、文档、Wiki、记事板、项目模板」入口。它们沿用现有项目成员、SQLite、事件和 SSE；飞书渠道保持独立，不同步站内群的文档、任务或 Wiki。

## 使用

1. 打开 `http://127.0.0.1:8881/projects`，进入一个站内群，邀请已有 ReqFlow 用户。
2. 在「项目看板」创建任务，设置负责人、状态、优先级、开始与截止日期。看板、表格、时间线和日历共用同一条任务；支持拖动状态、日历改期、搜索与负责人筛选。
3. 「导入已审批任务」从本项目正式状态中显式导入，重复导入不重复创建。手工任务编辑不会替代需求审批。
4. 在「文档」一次选择多份文件。上传完成先显示等待解析，后台提取成功后可读取、全文搜索、浏览文件和下载原件；失败有具体原因和重试入口。
5. 文档解析、记事变更、原生讨论整理或正式审批完成会排队更新 Wiki。同一批待解析文档完成后再开始编译，避免对每份上传反复整理。
6. 「Wiki」可查看来源、原生文件工具调用和历史版本，也可新建或编辑页面。`[[topic_key]]` 可跳转到本项目已有主题页面。人工编辑过的页面由成员维护，自动整理保留其内容。来源删除或版本变化会标记待更新。
7. 在群聊发送 `@ReqFlow 根据项目文档说明需求`。服务器先用原生 Agent 检索当前项目资料，再执行既有「需求 → 依赖与风险并行 → 综合提案」流程。资料检索记录与分析结果保留在整理轨迹中。
8. 「记事板」支持编辑、颜色和置顶；「项目模板」可应用产品研发、专题调研、项目交付模板。负责人或管理员也可保存本项目任务与记事结构，应用时生成新记录，不复制成员、日期和完成状态。

## Agent 协作编辑

进入站内项目的「项目看板」，点击「Agent 协作」，用自然语言说明要新增、调整或删除的任务。支持任务说明、状态、优先级、负责人和开始/截止日期；状态驱动看板，排期驱动时间线与日历，表格展示相同任务。

- **生成草案**：默认只保存变更建议，展示逐项修改前后内容。负责人或管理员点击「批准写入」后，才会更新任务；也可驳回。普通成员可提交草案，不能审批。
- **按指令直接写入**：当前项目有效成员可明确授权执行本次指令，沿用手工任务编辑权限。授权由服务端读取用户请求，模型只能提出结构化变更，不能批准或自行授权。
- **写入保护**：草案持久保存，审批绑定固定快照；写入时重新检查成员、负责人及任务版本。任务已经变化时返回冲突，需重新生成；整批变更同事务提交或回滚，重复请求和重复批准不会重复写入。

例如：「新增接口联调任务，2026-12-02 开始、2026-12-04 截止，优先级高」；或「将接口联调改为进行中」。同名任务或指令信息不足时，Agent 应返回需要补充的信息。一次最多提出 20 项变更，使用网关当前配置的模型。

接口：`GET/POST /api/projects/{project_id}/work-plans`、`POST /api/projects/{project_id}/work-plans/{plan_id}/review`。创建请求包含 `instruction`、`idempotency_key` 和默认关闭的 `apply`；审批提交 `decision` 与预览的 `snapshot_hash`。四个视图沿用现有任务事件和 SSE 更新。

## 按分析任务一键排期

站内群聊的成功分析回复下方，以及「整理记录」中的成功分析卡片，均提供「按分析任务排期」按钮。点击即授权 Agent 将本次分析支持的工作写入协作任务，不需要再次审批任务草案。按钮只安排工作，不会批准需求提案或改变正式需求状态。

排期复用网关配置的模型：读取本次分析、逐项审批结果、已有任务和有效成员，生成任务、来源引用、依赖、负责人及预估工作日；日期由服务端计算。写入同一份任务数据后，看板、表格、时间线、日历、仪表盘及项目进度快照同步更新。

- **工作日与依赖**：从浏览器本地日期、IANA 时区开始，按周一至周五安排，跳过周末；后置任务在依赖完成后的工作日开始。目前不包含法定节假日与调休规则。
- **人员负载**：避开同一负责人已有任务的占用区间，不同成员可并行；不能确定负责人时保持未分配，按单条待分配队列保守排期。工期为 Agent 估计，不代表实际完成承诺。
- **保留人工编辑**：优先复用同名唯一任务，不重复创建；保留已有标题、描述、状态、优先级、负责人及人工日期。已完成任务与已有完整排期的任务不重排；只有部分日期时补齐缺失字段，无法满足依赖、工期或占用约束时明确返回冲突。
- **来源与权限**：只接受当前项目已成功的分析；整份驳回或过期的分析不能排期，逐项驳回与删除事项不进入可引用来源。成员和任务编号由服务端校验，一次最多安排 20 项。
- **一致性与去重**：模型运行期间若分析、成员或任务变化，拒绝旧计划并提示重试；整批任务与进度快照同事务提交。不同成员或并发请求对同一分析重复点击，只采纳一份已写入计划；没有可执行任务时不制造工作。

接口：`POST /api/projects/{project_id}/governance-runs/{run_id}/schedule`。

```json
{"start_date":"2026-12-02","timezone":"Asia/Shanghai"}
```

调用链：`ProjectAnalysisSchedule → schedule_analysis → ProjectWorkAgent.schedule → build_work_schedule → WorkPlanStore.save_work_plan`。模型仅生成结构化计划，服务端检查来源、依赖环、成员、任务版本及日期约束，再以用户本次点击的授权直接提交；写入后发布 `analysis_scheduled` 进度快照和既有项目更新事件。

实现文件：`web/src/projects/ProjectAnalysisSchedule.tsx`、`reqflow/projects/work_scheduling.py`、`reqflow/projects/work_agent.py`、`reqflow/projects/work_plans.py`；行为回归位于 `tests/gateway/test_analysis_scheduling.py`。

本次验证：新增排期行为用例 23 项，连同协作编辑、项目治理、进度查询、故障恢复和渠道隔离的相关后端回归共 135 项通过；前端 43 项测试、TypeScript 检查和生产构建通过。独立 Playwright 在 1440×1000 和 390×844 下，验证了点击写入、四视图与仪表盘同步、刷新后重复点击不重复建项、控制台无错误及手机端无横向溢出。联调使用真实 Agent 与模型 SDK 调用本地受控模型接口，仅验证执行链路，不代表真实模型的排期质量评测。

## 绑定目录后的群聊问答

在群聊右侧绑定项目目录后，可直接在「讨论整理」发送 `@ReqFlow 阅读绑定项目，说明已经实现了哪些功能，并给出代码依据`。也可以先发问题，再单独发送 `@ReqFlow`。服务器将绑定目录和相邻讨论传给只读检索 Agent，先查看目录、README 和适用的 AGENTS.md，再按需定位、分页阅读相关源码。目录浏览和文件读取复用原生文件工具，单文件搜索可通过 `grep_project` 完成。

实际读取过的文件以带内容摘要指纹的来源记录保存到本次整理轨迹中，再提供给需求、依赖、风险和综合角色。正式状态为空只表示没有已登记或已审批对象，不能据此认定仓库没有实现功能；源码实现、需求审批和实际运行验证分别陈述。仓库内容只在提问时按需读取，不会因为绑定目录就完整导入 Wiki。

群成员可只读查询本群绑定目录。读取前后重新核对成员权限和目录绑定，路径不能越出绑定根目录，环境文件、密钥和依赖缓存被排除。「修改项目」仍由负责人或管理员显式发起，使用原有执行队列、写工具和沙箱。

「仪表盘」统计近 30 个 UTC 自然日的成员群消息、任务/记事/文档/Wiki/模板操作，显示任务状态、完成、逾期、资料数量和成员最近活跃时间。活跃度是实际协作记录，不代表在线状态。

## 文档格式与安装

支持 PDF、TXT、Markdown、CSV、JSON、HTML、DOCX、XLSX、PPTX。TXT 等文本格式支持 UTF-8、UTF-8 BOM 和 GB18030；JSON 校验后转为可读文本。Office 和 PDF 复用现有 Markdown 转换器中的 Docling 后端，HTML 使用已有 HTML 转换器。安装 `documents` 可选依赖后即可使用；PDF 的布局与 OCR 模型按 Docling 默认流程加载，首次使用可能需要下载模型。

在项目 Python 环境安装：

```powershell
cd D:\github\Reqflow
.\.venv\Scripts\python.exe -m pip install -e ".[gateway,documents]"
```

当前运行环境已安装文档解析依赖。默认单文件上限沿用服务端上传限制（50 MB），解析正文上限为 200 万字符；超限明确失败，不静默截断。Office 解压内容另有限额。文件名仅用于展示，实际文件路径由服务端生成。

PDF 的 OCR 能力沿用 Docling 默认管线；独立图片上传尚未接入。旧 `.doc/.xls/.ppt` 请先另存为 `.docx/.xlsx/.pptx`。XLSX 作为资料提取文本，不在服务端执行宏或重新计算公式。

## 复用的原生能力

- `ProjectStore`：成员鉴权、项目隔离、乐观版本、来源、审批和正式状态继续由既有数据层管理。
- `ProjectUpdates` / SSE：任务、文档解析、Wiki 和活跃统计变更提交后自动刷新当前项目视图。
- `Agent` 与 `BuiltinFileTool`：Wiki 编译和群内资料问答复用 `glob`、`grep`、`read_file`，仅暴露这三个只读工具。没有终端、写文件、网络、跨会话搜索或审批工具。
- `SubagentRegistry`：既有治理角色的派发和依赖/风险并行继续保留；检索摘要提供给这些角色，不让并行角色直接覆盖 Wiki。
- `discussion_memory`：复用现有治理流程提取的项目讨论摘要及消息来源，导出为 `raw/sources/memory-discussion.extracted.md`。它是未经审批的分析记忆；`raw/sources/approved-state.extracted.md` 单独保存已审批事实。
- 持久化队列：文档和 Wiki 任务先写 SQLite；启动时恢复中断解析和编译。失败记录可见，更新 Wiki 可再次排队。通知仍使用原有 Outbox。

资料问答和编译使用本次资料快照，不把全部正文塞进系统提示词。Agent 先读目录索引，再检索和分页读取相关正文。服务端拒绝引用未实际读取的文件；这只验证实际发生过读取，不声称模型已完整理解或读完长文档。现有文件工具的长行限制由 Markdown 投影分行处理，原件和数据库正文保留原文。

资料问答现可通过 `.env` 的 `EMBEDDING_*` 配置启用 BM25 与向量双路召回、RRF 融合，再进行图谱/来源扩展；索引仅使用当前项目授权快照。公开数据集实测、配置及指标口径见 [混合检索与评测](../evaluation/rag/README.md)。

资料问答会持久化检索摘要和引用，再由主 Agent 合并提案；知识本身不是审批。编译期间资料变化时旧结果不应用，重新排队；人工编辑和版本竞争不会被后台结果覆盖。

## 存储与权限

项目数据库升级为 schema 7，旧成员、消息、审批及执行记录保留。当前目录见 [项目 LLM Wiki 与知识图谱](PROJECT_LLM_WIKI.zh-CN.md)，以下是升级前的目录，供迁移核对：

```text
~/.reqflow/projects/
  governance.sqlite3
  libraries/<project_id>/
    originals/<document_id>.<extension>
    content/
      index.md
      log.md
      sources/<document_id>.md
      memory/discussion.md
      memory/approved-state.md
      notes/<note_id>.md
      wiki/<page_id>.md
```

SQLite 是元数据、提取文本、Wiki 页面及历史的真源；`content` 是可重建的文件投影，原件单独保留。索引不会把其他项目的资料汇总进来。Agent 每次使用独立临时快照，完成后清理。

所有 API 都检查当前项目成员和渠道。文件工具通过解析后的绝对路径限制范围，拒绝路径穿越、目录覆盖和指向项目外的符号链接/联接。退出项目的账号不能继续读取。文档删除限上传者或项目管理者；项目模板管理限负责人或管理员。

新模块入口：`reqflow/gateway/routes/project_collaboration.py`。文档解析、Wiki、协作数据分别在 `reqflow/projects/document_parser.py`、`wiki*.py`、`collaboration*.py`；前端入口为 `web/src/projects/ProjectSuite.tsx`。

## 开源选型

| 项目 | 借鉴或接入内容 | 使用方式与许可 |
| --- | --- | --- |
| [Docling](https://github.com/docling-project/docling) | PDF、Office 转为供模型读取的 Markdown | 复用现有格式转换器，MIT |
| [dnd-kit](https://github.com/clauderic/dnd-kit) | 看板拖动及键盘交互 | React 依赖，MIT |
| [TanStack Table](https://github.com/TanStack/table) | 共用任务数据的可排序表格 | React 依赖，MIT |
| [FullCalendar](https://github.com/fullcalendar/fullcalendar) | 中文月/周视图、任务日期拖动和调整 | Standard 插件依赖，MIT；没有使用付费 Scheduler |
| [Karpathy LLM Wiki 概念](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) / [参考实现](https://github.com/Astro-Han/karpathy-llm-wiki) | 原件、页面、索引、日志、来源和持续编译 | 参考管理思路；参考实现标注 MIT，未复制实现代码 |
| [OpenViking](https://github.com/volcengine/OpenViking) | 文件式上下文、目录索引、分层读取和会话记忆归档 | 仅参考设计，未引入其代码或运行服务；其当前 README 标注 AGPLv3 |

本次直接接入成熟解析和视图库，知识管理继续使用 ReqFlow 已有存储、Agent、记忆与事件机制，没有额外启动向量数据库或另一套 Agent 框架。

## 验证

后端覆盖任务版本冲突、日期与负责人校验、成员/渠道隔离、模板幂等、上传限制与下载权限、原生文件工具越界、真实 PDF/Office 转换、Wiki 来源与人工保护、旧快照丢弃和重启恢复。

原生 Agent 工具回路用受控模型响应验证实际 `glob/grep/read_file` 调用和严格输出校验；浏览器验收使用独立账户和数据库，不向真实群添加演示数据或发送飞书消息。大模型对任意资料的摘要质量仍取决于实际模型与输入。

另使用当前配置的真实 DeepSeek 模型，在独立临时项目中读取一份验收说明，实际完成 `read_file → glob → read_file → grep` 工具检索并生成 3 个带来源的页面。此验证不写入日常项目。
