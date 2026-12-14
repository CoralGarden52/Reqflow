# ReqFlow 简历项目：源码详解与关键代码

> 整理日期：2026-12-08。对应简历项目周期：2026-09—2026-11。
>
> 阅读基线：当前 `D:\github\Reqflow` 工作区，HEAD 为 `0df66ac295a9602ed19136b07440f2825bfb08a5`，存在既有未提交修改及未跟踪模块。下文行号、行为和代码节选对应本次读取的工作区，不代表仅检出该提交即可复现全部能力。
>
> 配套文档：[Agent 评测设计与参考代码](REQFLOW_AGENT_EVALUATION_DESIGN.zh-CN.md)。评测篇新增的是文档内方案和参考实现，未将其描述为既有实测。

## 阅读导航

1. [简历表述与实现边界](#1-简历表述与实现边界)
2. [整体链路与技术栈](#2-整体链路与技术栈)
3. [多 Agent 编排与 HITL](#3-多-agent-编排与-hitl)
4. [Harness、权限、沙箱与 Worktree](#4-harness权限沙箱与-worktree)
5. [上下文工程](#5-上下文工程)
6. [项目记忆与 LLM Wiki](#6-项目记忆与-llm-wiki)
7. [异步任务与可靠执行](#7-异步任务与可靠执行)
8. [Skill 演化与源码修复](#8-skill-演化与源码修复)
9. [Trace、Badcase 与评测入口](#9-tracebadcase-与评测入口)
10. [数字核验与简历表达](#10-数字核验与简历表达)
11. [源码与测试索引](#11-源码与测试索引)
12. [面试串讲顺序与现场代码展示](#12-面试串讲顺序与现场代码展示)

正文按“机制解释 → 业务例子 → 可直接口述的回答 → 追问”组织。下文的登录锁定需求是贯穿各章节的**讲解示例**，用于说明代码如何工作，不是新增的实测记录。口述稿中的个人职责应以本人实际贡献为准；技术行为以本次工作区为依据。

## 1. 简历表述与实现边界

这个项目的核心是：把讨论、候选变更、人工决策和开发执行连接起来，并用服务端状态机约束模型建议的生效范围。它既包含 Agent 运行框架，也包含建立在框架上的项目治理产品。

| 简历内容 | 当前代码对应 | 准确理解 |
| --- | --- | --- |
| 分阶段多 Agent | `projects/governance.py`、`subagents/runtime.py` | 服务端固定执行顺序；不是模型自由选择所有角色和依赖 |
| 角色上下文、工具授权、Schema | `GovernanceAgent.analyze`、`_select_child_tools`、`model_output.py` | 输入隔离、工具过滤、解析后职责校验共同起作用；向 Prompt 放 Schema 本身不构成强约束 |
| 单一提交者 | `ProjectService._execute`、`ProjectStore.save_result` | 角色返回分析，服务层统一保存候选；正常情况下 main 综合，降级时可合并有效结果；正式状态仍需审批 |
| HITL | `approvals.py`、`store.py` | 人工审批业务提案；与终端工具是否需要人工授权是两套机制 |
| Agent Runtime / MCP | `runner/`、`agent/`、`tools/mcp_tool.py` | Runner 驱动循环，Model 适配协议，工具进入统一 Function 调用体系；项目治理入口并不自动开放所有 MCP 工具 |
| 跨平台 OS Sandbox | `tools/os_sandbox.py`、`sandbox_posix.py`、`sandbox_windows.py` | 有不同操作系统的实现；某个平台的测试通过不能代替另两个平台的原生验证 |
| Git Worktree | `peers/worktrees.py`、`selfrepair/repository.py` | 已有独立工作树能力，源码修复明确使用；普通 `ProjectExecutor.execute` 直接使用绑定目录，不能说所有开发任务都会自动创建 Worktree |
| Session Log 与窗口解耦 | `memory/session_log.py`、`compression/` | 全量日志保留，当前模型窗口可回收、外置与换窗；不是删掉历史文件 |
| 长期记忆 | `projects/agent_runtime.py`、`workspace.py`、`memory/recall.py` | 自动提取可以进入候选区，相关性召回不等于审批生效 |
| LLM Wiki | `projects/wiki*.py` | Markdown 正文、主题键、来源和版本存数据库，并可投影为文件；不是只有一个 Markdown 目录 |
| RabbitMQ 可靠任务 | `projects/broker.py`、`worker.py`、`jobs.py` | 消息至少一次投递思路，数据库租约与幂等约束业务写入；不宣称外部渠道 exactly-once |
| Skill 自进化 | `experience/skill_upgrade.py` | 经验→shadow→运行反馈→晋升/修订/禁用；默认 shadow 不是独立环境 A/B 实验 |
| 源码改进闭环 | `selfrepair/` | 显式启用、受策略限制的候选补丁与发布流程；Supervisor 是控制组件，不等于人类审核员 |
| 评测收益 | `evaluation/` 与原始结果 | 已有部分归档；100 条业务提升、52K→31.2K 仍需独立证据，评测方法见配套篇 |

**关于“独立开发 / 自研”**：代码只能解释机制，不能单独证明个人贡献。`pyproject.toml`、文件头及 `CITATION.cff` 保留了已有作者和引用信息，README 也注明开源参考。面试时应区分复用的 SDK/运行时、自己扩展的产品模块以及本人设计或实现的部分；不要把“存在于自己的仓库”解释成“全部从零原创”。

### 1.1 先把业务问题说具体

**本节面试详细表述**

> 项目的起点是讨论和正式记录之间容易断层。产品在群里提限制，开发补实现条件，测试补验收，信息散在多条消息里；即使整理过一次，后续修订也未必同步到任务和代码。
>
> 所以系统保留原始消息，让 Agent 生成有来源的候选，再由人批准进入正式状态。开发执行使用单独入口和执行记录。我希望每个结论都能回到原始讨论，每个生效决定都能找到审批，每次代码操作都能看到验证结果，这决定了后面的状态机和持久化设计。

可以用一个实际工作中常见的情境解释项目动机：产品在群里提出“登录连续失败 5 次后锁定 10 分钟”，开发追问是否按账号累计，测试补充锁定前后的验收行为，随后产品又调整限制。传统做法需要有人把这些消息重新整理到需求平台，再把决定转交给开发；后续讨论变化时，需求记录、任务和代码可能不同步。

ReqFlow 要连接的是这几个环节之间的交接：原始讨论成为可追溯输入，Agent 给出结构化候选，人决定哪些候选生效，正式状态再为开发执行提供依据。因此项目的核心产物不只是一个聊天回答，而是一条可以追问“依据是什么、谁批准的、执行到哪里、验证了什么”的记录链。

这里最关键的设计判断是：**模型可以提出建议，正式状态的变更条件必须由服务端掌握。** 即使模型在回复里写“已确认”“已经批准”，也只有通过对应身份、候选快照和版本检查的服务端操作，才能改变正式需求。这样才能把不确定的模型输出接入有确定状态的协作产品。

### 1.2 面试开场：约 45 秒

> ReqFlow 面向研发群聊里讨论分散、需求变化与开发执行脱节的问题。我把流程分成两条：第一条是需求治理，Agent 从讨论中提取需求、依赖和风险，形成有来源的候选，由项目负责人逐项审批；第二条是显式代码执行，用户授权修改项目后，Agent 才进入绑定目录修改文件并运行验证。
>
> 技术重点有三个：多 Agent 如何分工但不互相越权，长任务如何控制上下文和执行成本，以及进程失败后如何恢复而不重复提交。对应地，系统使用固定阶段编排与服务端审批、可回收的模型工作窗口，以及数据库任务表、消息队列和租约。面试时我会结合这三条链路讲实现和取舍。

## 2. 整体链路与技术栈

### 2.1 两条业务链路

**本节面试详细表述**

> 系统分为需求治理和代码执行两条链路。治理处理的是“讨论意味着什么、哪些事项需要确认”，产物是候选提案和审批后的正式状态；执行处理的是“这次允许修改哪个项目、需要完成什么”，产物是文件改动、工具记录和验证结果。
>
> 例如批准登录锁定需求，只说明团队接受了这个需求，不代表已经改代码。用户明确请求修改项目后，才创建 execution 并进入目录和沙箱。这样可以分别判断需求有没有确认、代码有没有执行、结果有没有验收，也避免群聊里一句建议直接触发终端操作。

```mermaid
flowchart TD
    A[站内群聊或飞书消息] --> B[Inbox 持久化与去重]
    B --> C{请求类型}
    C -->|整理或只读问题| D[GovernanceRunner]
    D --> E[需求分析]
    E --> F[依赖与风险并行]
    F --> G[main 综合与校验]
    G --> H[服务端保存候选和 Outbox]
    H --> I[Owner 或 Manager 逐项审批]
    I --> J[正式状态与版本]
    C -->|站内显式修改项目| K[ProjectExecutor]
    K --> L[绑定目录与 OS 沙箱]
    L --> M[文件修改与命令验证]
    M --> N[执行记录与结果回复]
    J --> O[Wiki 和进度更新]
    H --> P[SSE 游标通知]
    N --> P
```

“需求获批”不等于“已经写完代码”；“执行请求已完成”也不自动把需求标记为已验收。两条链路使用不同授权入口、状态记录和成功定义。

### 2.2 技术栈分别解决什么问题

**本节面试详细表述**

> 技术栈按职责选择。Python 运行模型和工具编排，FastAPI 提供项目接口与更新流，Pydantic 校验请求和模型输出。SQLite 保存需求、审批、任务和租约，因为这些状态需要事务和重启恢复。
>
> Redis 缩短重复读取并唤醒其他进程，RabbitMQ 分发耗时任务，二者都不替代数据库事实。React 和 TypeScript 负责群聊与协作视图，SSE 提醒客户端拉取变化。Tool Calling 是模型请求能力的接口，MCP 是外部工具接入方式，HITL 则是由服务端执行的人工决策边界，各自解决不同问题。

| 技术 | 本项目用途 | 阅读入口 |
| --- | --- | --- |
| Python / FastAPI | Agent 编排、服务接口、流式更新 | `reqflow/gateway/main.py`、`gateway/routes/projects.py` |
| Pydantic | 请求、提案、候选项和修复策略的结构合同 | `projects/models.py`、`selfrepair/models.py` |
| SQLite | 正式状态、审批、Inbox/Outbox、任务及租约事实源 | `projects/store.py`、`jobs.py` |
| Redis | 30 秒读缓存与跨进程唤醒 | `projects/infrastructure.py` |
| RabbitMQ / aio-pika | 文档、Wiki、治理和通知的异步分发 | `projects/broker.py`、`worker.py` |
| React / TypeScript | 群聊、审批、任务视图、Trace 页面 | `web/src/projects/`、`web/src/pages/TracesPage.tsx` |
| SSE | 发送更新游标，客户端再拉取授权范围内的数据 | `projects/updates.py` |
| Tool Calling | 模型提出结构化工具请求，框架授权后执行 | `runner/loop.py`、`model/` |
| MCP | 将外部工具接入已有 Tool / Function 体系 | `tools/mcp_tool.py` |
| HITL | 逐项批准候选业务变更，以及独立的工具授权 | `projects/approvals.py`、`agent/approvals.py` |

### 2.3 消息接入和幂等

**本节面试详细表述**

> 消息接入先解决身份、归属和重复处理。站内发送进入 `post_chat` 后，先确认用户是当前项目成员、渠道可用；如果选择修改项目，还会先检查执行权限和绑定目录。随后才识别这条消息只是普通讨论，还是触发治理或代码执行。
>
> 幂等键使用项目范围内的账号与客户端发送标识。同一个用户因为网络超时重发同一条消息，服务端会找到已有 Inbox 记录，返回原消息和关联 run 或 execution，不再新建一次业务操作。不同用户即使用了相同客户端键，也不会被直接当成同一发送者。
>
> 同一个键不能无限复用。如果正文或触发类型与第一次不同，就返回 409，让客户端以新的发送标识提交。这能区分“同一请求重试”和“拿旧标识发送了新请求”。新消息会持久化到 Inbox、聊天记录与项目事件，飞书等渠道另以外部消息身份去重。
>
> 这里保证的是重复输入不轻易放大成重复业务运行。渠道收到回调、数据库接受消息、Agent 执行完成、机器人回复送达，是四个不同阶段；最后的回复还要靠 Outbox 和发送状态处理，不能因为接入已去重就宣称端到端只发生一次。

**追问：为什么不按正文去重？**

> 相同正文可能是不同成员的正常意见，也可能是用户隔天重新提出相同要求。正文不能代表请求身份；显式幂等键才表示这几次网络提交属于同一个逻辑请求。正文在这里用于检查同键内容是否冲突。

站内 `ChatStore.post_chat` 先验证成员与渠道，再用 `account_id + idempotency_key` 识别重放。相同键但不同正文或触发类型会返回冲突。`mode="discuss"` 触发治理，`mode="execute"` 触发项目执行，而且后者先检查管理权限与绑定目录。

<!-- source-excerpt path=reqflow/projects/chat.py start=66 end=88 sha256=26c0e12b4458cc32d874430bd2dd29807df62c6d563032d4da53f546b674267d -->

**现有源码节选**：[reqflow/projects/chat.py:L66–L88](../reqflow/projects/chat.py#L66)

```python
    def post_chat(self, project_id, account_id, content, idempotency_key, mention_agent=False, mode="discuss"):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_channel(db, project_id, "reqflow")
            if mode not in ("discuss", "execute"):
                raise ProjectError("不支持的群聊操作。")
            if mode == "execute":
                self._execution_workspace(db, project_id, account_id)
            external_id = account_id + ":" + idempotency_key
            trigger = "mention" if mention_agent or MENTION.search(content) else (
                "command" if COMMAND.match(content) else "")
            if mode == "execute":
                trigger = "execute"
            previous = db.execute("""SELECT * FROM inbox WHERE project_id=? AND source_channel='reqflow'
                AND external_message_id=?""", (project_id, external_id)).fetchone()
            if previous:
                if previous["content"] != content or previous["trigger_kind"] != trigger:
                    raise ProjectError("此发送标识已用于另一条消息，请重新发送。", 409)
                run = db.execute("SELECT * FROM runs WHERE project_id=? AND trigger_key=?",
                                 (project_id, "im:" + previous["message_id"])).fetchone()
                return {"message": self._record_inbox_chat(db, previous["message_id"]),
                        "duplicate": True, "run": dict(run) if run else None,
                        "execution": dict(execution) if (execution := db.execute(
```

随后消息进入 `inbox`、站内消息表和项目事件，必要时创建 `runs` 或 `project_executions`。`inbox` 的外部消息唯一约束用于避免飞书等渠道的重复入库。飞书适配入口在 [feishu.py](../reqflow/gateway/channels/feishu.py)，项目映射和业务接入在 [service.py](../reqflow/projects/service.py) 与 [groups.py](../reqflow/projects/groups.py)。不要把渠道收到消息、数据库接受消息和机器人成功回复混为同一时刻。

### 2.4 看板、时间线和日历

**本节面试详细表述**

> 这部分围绕同一份 WorkItem 做多种投影。任务保存标题、描述、状态、优先级、负责人、开始日期、截止日期和版本。看板按状态分列，表格展示字段，时间线把任务日期裁剪到当前月份，日历把任务映射成全天事件。切换视图只改变看数据的方式。
>
> 看板使用 dnd-kit，拖动结束后读取任务和目标列，只有状态实际变化才提交更新。日历使用 FullCalendar，拖动和调整跨度会换算成新的开始、截止日期，仍调用同一个任务更新入口。服务端返回的任务会替换前端对应项，所以几个视图共用一份更新后的数据。
>
> 并发编辑靠版本检查处理。前端更新时带当前任务 version，后端先检查成员身份和负责人是否属于有效成员，再比较版本；别人已经修改过就返回 409。保存成功才推进版本，避免后提交的旧表单把别人的修改覆盖掉。日历拖动保存失败还会调用 revert，把界面还原。
>
> 日期有一个容易出错的地方：业务的截止日期包含当天，FullCalendar 的全天事件 end 是排他结束，所以展示时加一天，拖动保存时再减一天。没有排期的任务单独展示，跨月任务在时间线中裁剪，不能因为没有日期就让任务消失。
>
> 多人同步依赖持久记录和增量刷新。SSE 发送事件与聊天游标，客户端发现 revision 变化后重新获取授权范围内的数据。审批与协作任务也有明确边界，页面提供导入已审批任务入口，不能认为任意需求批准后看板就自动代表代码已完成。

**展示代码时的对应位置**

- [ProjectWorkViews.tsx](../web/src/projects/ProjectWorkViews.tsx)：`draftOf / update / saved` 串联任务版本、请求和本地数据替换；`onDragEnd / eventDrop / eventResize` 是三个交互入口。
- [project-planning.mjs](../web/src/lib/project-planning.mjs)：`calendarRange / droppedDates` 处理日期包含关系，`timelineRange` 处理跨月投影。
- [collaboration.py](../reqflow/projects/collaboration.py)：`_save_work_item` 校验负责人、比较版本并持久化；更新冲突返回 409。

**追问：用了现成组件，这部分工程工作体现在哪？**

> 组件解决拖拽和日期渲染，业务仍要统一任务模型、处理日期语义、接入后端版本控制、在保存失败时恢复视图，并让多个页面响应同一份数据变化。这些接线决定用户看到的状态是否与数据库一致。

[ProjectWorkViews.tsx](../web/src/projects/ProjectWorkViews.tsx) 的 `views` 映射包含 board/table/timeline/calendar；拖拽使用 `@dnd-kit/core`，日历使用 FullCalendar，日期投影位于 `web/src/lib/project-planning.mjs`。它们展示同一组任务数据，不应维护四份相互独立的任务状态。后端 [CollaborationStore](../reqflow/projects/collaboration.py) 负责成员校验、任务版本及持久化。

SSE 不是传输完整群聊的消息队列：它发送 `event_seq:chat_seq` 游标，前端按游标增量获取内容；断连后根据持久记录追赶。

<!-- source-excerpt path=reqflow/projects/updates.py start=41 end=61 sha256=f97f4a8a9c4b9ca0db564cb9a276ca171e354edab7a8067506f21af82e547911 -->

**现有源码节选**：[reqflow/projects/updates.py:L41–L61](../reqflow/projects/updates.py#L41)

```python
async def project_update_stream(request, store, project_id, account_id, after="", heartbeat=15):
    """Send invalidations, not chat contents; clients fetch with their own cursors."""
    with store.updates.listen() as changed:
        yield "retry: 2000\n\n"
        previous = after
        while not await request.is_disconnected():
            changed.clear()
            try:
                cursor = await asyncio.to_thread(store.update_cursor, project_id, account_id)
            except ProjectError:
                yield 'event: access_revoked\ndata: {}\n\n'
                return
            current = f"{cursor['event_seq']}:{cursor['chat_seq']}"
            if current != previous:
                previous = current
                yield f"id: {current}\nevent: project.updated\ndata: {json.dumps(cursor)}\n\n"
            try:
                await asyncio.wait_for(changed.wait(), timeout=heartbeat)
            except asyncio.TimeoutError:
                # Also discovers writes from another process/store after a missed wakeup.
                yield ": keepalive\n\n"
```

### 2.5 用同一条需求串起前后端

**本节面试详细表述**

> 以登录连续失败 5 次锁定 10 分钟为例，系统先保存产品和测试的发言，整理请求再触发治理。角色分析之后只产生带来源的候选，项目负责人批准后正式需求才变化；前端依据持久事件刷新相关内容。
>
> 如果下一步需要开发，用户再显式提交修改请求，创建 execution，Agent 才去读代码、修改和验证。整条链路里，我会分别展示原消息、候选快照、审批结果、正式状态和工具记录，这样能证明每一步发生了什么，而不是只展示一段最终回复。

以下以“登录失败 5 次后锁定 10 分钟”为例，说明每一步真实改变了什么。为了便于讲解，假定这次只整理出一条需求候选；并不是每次运行都必须生成需求、风险、依赖各一条。

| 步骤 | 输入与处理 | 持久化结果或可见行为 |
| --- | --- | --- |
| 讨论进入系统 | 产品和测试从站内群聊或映射的飞书群发言 | 保存原消息、发言人和来源标识，重投消息可以去重 |
| 用户触发整理 | 明确请求整理本次讨论，接入层检查身份和项目 | 创建治理 run；此时正式需求仍未改变 |
| 分角色分析 | requirement 提取主体和限制，dependency/risk 检查有证据的补充信息 | 各角色留下独立输入、输出及调用状态 |
| 综合并校验 | main 汇总，服务端验证候选类型、对象及来源 | 候选保存为 change set，与正式状态分开 |
| 人工审批 | Owner 或 Manager 查看同一快照并批准这一项 | 审批事务把该项写入正式对象，推进项目版本 |
| 展示协作进度 | 页面收到更新提示，再按游标拉取数据 | 群聊、审批和任务视图显示各自关联的持久记录 |
| 显式请求开发 | 用户选择修改项目并给出执行要求 | 创建独立 execution，进入绑定目录与沙箱 |
| 执行并验证 | Agent 阅读相关实现、修改文件、运行适用检查 | 保存执行与工具记录，回复实际完成及验证情况 |

需求对象和协作任务不是天然一一对应。任务看板展示的是协作任务；一条需求是否进一步拆成任务、任务是否完成、代码是否通过验收，要看对应操作和状态。不能仅因为需求获批，就把看板任务和代码实现同时视为完成。

### 2.6 面试口述：如何描述整体架构

> 可以把系统理解成接入、业务服务、Agent Runtime 和持久化四部分。站内群聊与飞书负责输入输出，业务服务掌握项目身份、治理 run、候选、审批和执行状态，Runtime 负责模型与工具循环，SQLite 保存可恢复的业务事实。Redis 用于缓存与唤醒，RabbitMQ 用于把耗时工作交给后台 Worker。
>
> 比如产品说登录失败 5 次锁定 10 分钟，Agent 先把它整理成待审批需求，服务端不会因为模型说“确认了”就应用。负责人批准后它才进入正式状态；之后用户显式要求改代码，才启动另一个执行流程。前端的群聊、看板、时间线和日历围绕这些持久数据协作，SSE 负责提示有更新，断线后用游标继续拉取。

**追问：为什么用 SSE，消息断了怎么办？**

> 当前主要需求是服务端通知浏览器刷新项目变化，SSE 足够表达这个方向的数据流。关键是事件和聊天记录已经持久化，连接只是提醒通道。客户端恢复连接后依据 event/chat 游标补拉，不能把“连接上推过一次”当作消息已经可靠交付。

## 3. 多 Agent 编排与 HITL

### 3.1 为什么按阶段编排

**本节面试详细表述**

> 编排顺序来自业务依赖：先弄清需求主体，依赖分析和风险分析才能围绕同一对象展开；这两个阶段没有必要互相等待，可以并行；最后 main 去重和综合。顺序固定在服务端，模型不需要再猜应该调用哪些角色。
>
> 长讨论按完整消息分批，当前边界是 12,000 个序列化字符，不是 Token 数。每批分析后逐对归并，避免最后又把全部原文放回一个请求。阶段缺失会记录警告并形成 partial，能展示已有分析，但不能生成可审批变更。这样并行带来的可用性和业务完整成功不会混在一起。

需求分析先澄清“讨论在要求什么”，依赖与风险在此基础上并行，再由 main 合并成可独立审批的事项。这样服务端控制依赖关系，避免模型同时安排互相依赖的角色。

`analyze` 按完整消息分批，累计序列化长度超过 12,000 **字符**时开始下一批，不会把一条发言拆断。这个值不是 Token Budget。各批先独立分析，多批结果再两两归并，避免最后一次调用重新塞入全部长讨论。

<!-- source-excerpt path=reqflow/projects/governance.py start=235 end=256 sha256=29baa9b117584154b9c0d0a95b0fb9b372726b5bae37183bfaca1d7e6856b83a -->

**现有源码节选**：[reqflow/projects/governance.py:L235–L256](../reqflow/projects/governance.py#L235)

```python
        for index, messages in enumerate(batches):
            part = {k: v for k, v in context.items() if k != "messages"}
            part.update(messages=messages, batch=index + 1, batch_count=len(batches))
            requirements = await self.available_call(run_id, "requirement", part, warnings)
            other_context = {**part, "requirement_analysis": requirements}
            # gather(return_exceptions=True) waits for both traces before finalizing a failed run.
            other = await asyncio.gather(
                self.available_call(run_id, "dependency", copy.deepcopy(other_context), warnings),
                self.available_call(run_id, "risk", copy.deepcopy(other_context), warnings), return_exceptions=True,
            )
            for result in other:
                if isinstance(result, BaseException):
                    raise result
            analyses = {"requirement": requirements, "dependency": other[0], "risk": other[1]}
            available = [value for value in analyses.values() if value is not None]
            if not available:
                warnings.append(f"第 {index + 1} 批讨论未完成分析，原始消息已保留供重试。")
                continue
            main_context = {**part, "analyses": [analyses],
                            "unavailable_analyses": [role for role, value in analyses.items() if value is None]}
            summary = await self.available_call(run_id, "main", main_context, warnings)
            summaries.append(summary if summary is not None else combine_analyses(available, warnings))
```

本段中的 `available_call` 可以保留其他可用角色结果；它不是“任意失败都算成功”。当前实现把缺失分析记录进 `analysis_warnings`，`save_result` 进而写 `partial` 结果，**不生成可审批 change set、不推进项目讨论记忆**。应把“有部分内容可展示”和“业务任务完整成功”分开统计。

<!-- source-excerpt path=reqflow/projects/store.py start=672 end=689 sha256=a6c7df659c2bd2708c19dc50c1ecb0984f9017260d6d334b73591816da0cd7cf -->

**现有源码节选**：[reqflow/projects/store.py:L672–L689](../reqflow/projects/store.py#L672)

```python
    def _save_partial_result(self, run_id, context, proposal, items):
        result = {**proposal.model_dump(), "items": items,
                  "warnings": list(dict.fromkeys(context["analysis_warnings"])),
                  "change_set_id": None, "change_set_status": None}
        with self.connection() as db:
            run = db.execute("SELECT * FROM runs WHERE run_id=? AND status='running'", (run_id,)).fetchone()
            if run is None:
                raise ProjectError("运行状态已改变。", 409)
            db.execute("""UPDATE runs SET status='partial',result=?,context=?,finished_at=?,
                delivery_status=CASE WHEN trigger_key LIKE 'im:%' THEN 'pending' ELSE NULL END WHERE run_id=?""",
                       (encode(result), encode(context), time.time(), run_id))
            db.execute("UPDATE project_events SET status='processed' WHERE run_id=? AND kind='governance_requested' AND status='processing'", (run_id,))
            self._event(db, context["project_id"], "run_partial", f"partial:{run_id}:{run['attempt']}", result, run_id)
            from .presentation import render_result
            self._queue_run_reply(db, run, render_result(context, proposal, result), f"partial:{run['attempt']}")
        # Partial analysis must not advance memory, publish shared progress or
        # create an approvable change set before the missing analysis is retried.
        return result
```

### 3.2 子 Agent 隔离了什么

**本节面试详细表述**

> 子 Agent 隔离的不只是提示词。治理配置关闭父上下文、Workspace 和知识的隐式继承，再由项目 Runtime 显式装配当前项目、当前角色需要的内容。这样父 Agent 偶然读到的材料和工具能力不会直接传给每个角色。
>
> 工具默认允许列表为空，大上下文时才按需开放只读快照工具；工具实例和模型可变状态也要克隆，避免绑定方法仍共享父实例内部状态。子 Agent 沿用父级审批回调和沙箱约束，委派不会提升权限。这里主要是上下文与能力隔离，并不意味着每个角色都运行在独立容器里。

父 Agent 只作为派发入口，真正执行由 `SubagentRegistry.spawn` 创建的子 Agent 完成。治理配置禁止继续派生，并关闭父上下文、Workspace 和知识的隐式继承；项目 Runtime 随后显式装配属于当前项目与角色的会话及记忆。

<!-- source-excerpt path=reqflow/projects/governance.py start=107 end=133 sha256=d346a673303c6c4c97a040eb652cc52969a971393d491b6c12fe2643609e1fdc -->

**现有源码节选**：[reqflow/projects/governance.py:L107–L133](../reqflow/projects/governance.py#L107)

```python
        schema = Proposal.model_json_schema()
        if self.role in ("dependency", "risk"):
            schema["$defs"]["ChangeItem"]["properties"]["kind"]["enum"] = [self.role, "open_question"]
        system = RULES + encode(schema) + "\n你的职责：" + ROLES[self.role]
        parent = Agent(name=f"project_{context['project_id']}_{self.role}", model=model,
                       instructions="服务端固定编排项目治理角色。", tools=tools,
                       enable_session_log=False, user_id=context["project_id"],
                       tool_config=ToolConfig(include_session_search=False),
                       prompt_config=PromptConfig(add_datetime_to_instructions=False))
        if self.on_created is not None:
            parent._event_callback = lambda event: self.on_created(event) if event.get("type") == "subagent.created" else None
        config = SubagentConfig(type=f"project_{self.role}", name=self.role, description=ROLES[self.role],
            system_prompt=system, allowed_tools=["read_governance_context"] if tools else [],
            max_turns=30 if tools else 3, model_tier="main", timeout=self.timeout,
            can_spawn_subagents=False, inherit_context=False, inherit_workspace=False, inherit_knowledge=False)

        def create_child(**kwargs):
            # The task belongs in the user turn; freezing it into the system
            # prompt duplicates evidence and prevents useful window rollover.
            kwargs["instructions"] = system
            return self.runtime.create(context["project_id"], self.role, scope=self.scope,
                                       remember=self.role == "main", reuse=not tools, **kwargs)

        response = await SubagentRegistry().spawn(parent, task=task, agent_type=config.type,
            config_override=config, model_override=model,
            child_factory=create_child if self.runtime is not None else None,
            recall_query=context["request"])
```

这里有三个容易被追问的细节：

- `allowed_tools=[]` 表示没有继承工具，不是“默认开放”。当上下文较大时，只允许 `read_governance_context`，它读取已准备好的只读快照。
- `inherit_workspace=False` 不是没有项目上下文，而是不隐式继承父 Workspace；`child_factory` 可以显式配置项目级 Runtime。
- `response_format={"type":"json_object"}` 只要求 JSON 形态；角色 enum 真正由后续解析校验落实，不能说提供商一定执行了完整 JSON Schema。

工具隔离也不只是复制 Python 列表。工具方法可能绑定了父实例内部状态，子 Agent 需要克隆实例并重新筛选 Function：

<!-- source-excerpt path=reqflow/subagents/runtime.py start=381 end=388 sha256=a8704e4c458069cd688d842617e802ed548c0944cc72ba62be0a5bff00827205 -->

**现有源码节选**：[reqflow/subagents/runtime.py:L381–L388](../reqflow/subagents/runtime.py#L381)

```python
        for tool in parent_tools:
            candidate_names = self._tool_names(tool)
            allowed_names = [
                name
                for name in candidate_names
                if name not in blocked_tools
                and (config.allowed_tools is None or name in config.allowed_tools)
                and (config.denied_tools is None or name not in config.denied_tools)
```

<!-- source-excerpt path=reqflow/subagents/runtime.py start=394 end=415 sha256=cafe3cb5dc879c7b3e61366e935a3ef177c90385756a06cb048e65808cc5cf50 -->

**现有源码节选**：[reqflow/subagents/runtime.py:L394–L415](../reqflow/subagents/runtime.py#L394)

```python
            if isinstance(tool, Tool):
                # Critical isolation step:
                # ``tool.functions[name].entrypoint`` may be a bound method on
                # the parent's tool instance (e.g. ``parent_todo_tool.write_todos``).
                # Reusing those Function objects on a freshly-constructed Tool
                # would still mutate the parent agent's state.
                #
                # ``tool.clone()`` is the canonical way to obtain an instance
                # whose ``Function.entrypoint`` callables are rebound to the
                # cloned tool. For stateless tools that return ``self``, we
                # copy the Tool wrapper so filtering does not alter the
                # parent's ``functions`` dict.
                cloned = tool.clone()
                if cloned is tool:
                    cloned = Tool(name=tool.name, description=tool.description)
                    cloned.functions = OrderedDict(tool.functions)
                cloned.functions = OrderedDict(
                    (name, self._apply_execute_policy(cloned.functions[name], config))
                    for name in allowed_names
                    if name in cloned.functions
                )
                child_tools.append(cloned)
```

模型也通过 `_clone_parent_model` 隔离可变工具与运行状态。子 Agent 继承父级的审批回调和沙箱配置，因此委派不会自动升级权限。

### 3.3 Schema、职责和来源是三种不同校验

**本节面试详细表述**

> 我把输出校验拆成结构、职责和业务引用三层。Pydantic 检查字段与枚举，角色规则限制 dependency 只能提出依赖或待确认问题、risk 只能提出风险或待确认问题，Store 再确认来源属于本次输入、目标对象存在且类型正确。
>
> 例如风险角色给出一条 requirement，JSON 再完整也属于职责越界；引用了不存在的消息，则属于来源错误。可修复格式问题最多再试一次，并携带具体校验错误，不能无限重试。三层都过了仍不等于语义正确，数字写错或引用不支持结论，还需要独立事实与语义验收。

1. **结构校验**：`ChangeItem.model_validate` 检查 kind、operation、target_ref、after 等字段；before 由服务端保存候选时补入，不由模型决定。
2. **职责校验**：dependency 只允许 dependency/open_question，risk 只允许 risk/open_question；不把越界项改名后偷偷接受。
3. **来源与对象校验**：`ProjectStore.save_result` 再检查来源属于当前允许清单、更新目标真实存在且同类型、依赖端点属于正式对象。

<!-- source-excerpt path=reqflow/projects/model_output.py start=92 end=115 sha256=7971657b41cad391172fa2865c1d11de2fd1688aa8d2ef86fa2b1c8c92d61bad -->

**现有源码节选**：[reqflow/projects/model_output.py:L92–L115](../reqflow/projects/model_output.py#L92)

```python
            item = ChangeItem.model_validate(raw)
        except ValidationError as exc:
            detail = exc.errors(include_input=False, include_url=False, include_context=False)
            errors.append(f"第 {index + 1} 项格式无效：{detail}")
            continue
        if role in ("dependency", "risk") and item.kind not in (role, "open_question"):
            errors.append(f"第 {index + 1} 项超出职责，只允许 {role} 或 open_question。")
        elif len(items) == 6:
            errors.append("候选超过 6 项，请合并后重新输出。")
        else:
            items.append(item)
    uncertainties = _governance_uncertainties(data, errors)
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        errors.append("摘要字段缺失或格式无效，已使用保留候选的原文说明或待确认问题。")
        summary = "\n\n".join(item.reason for item in items) if items else "\n\n".join(uncertainties)
    summary = summary.strip()
    if not summary:
        raise GovernanceOutputError("没有可用摘要、候选或待确认问题。\n" + "\n".join(errors)[:2500])
    if len(summary) > 12000:
        errors.append("摘要超过 12000 字，已保留上限内的原文。")
    proposal = Proposal(summary=summary[:12000], items=items, uncertainties=uncertainties)
    if errors:
        raise GovernanceOutputError("\n".join(errors)[:3000], partial=proposal)
```

<!-- source-excerpt path=reqflow/projects/store.py start=613 end=631 sha256=aacc95e6b17af5b14145a7287cb0685ed26378d4270a623a6e96a37155b05fb0 -->

**现有源码节选**：[reqflow/projects/store.py:L613–L631](../reqflow/projects/store.py#L613)

```python
        for change in proposal.items:
            item = change.model_dump()
            if not set(item["source_refs"]) <= allowed_sources:
                raise ProjectError("Agent 引用了不在本次上下文中的消息。")
            target = known.get(item["target_ref"])
            if item["operation"] != "create" and (not target or target["kind"] != item["kind"]):
                raise ProjectError("Agent 引用了不存在或不属于本项目的对象。")
            if item["target_ref"] and item["target_ref"] in touched:
                raise ProjectError("同一提案对同一对象包含重复操作。")
            touched.add(item["target_ref"])
            item["before"] = target["content"] if target else None
            if item["after"]:
                for endpoint in ("from_ref", "to_ref"):
                    ref = item["after"].get(endpoint)
                    if ref and ref not in known:
                        raise ProjectError("依赖端点没有对应的正式对象；未知端点必须标记为待确认。")
            items.append(item)
        if context.get("analysis_warnings"):
            return self._save_partial_result(run_id, context, proposal, items)
```

`GovernanceRunner.call` 对可修复的格式问题最多尝试两次，第二次携带 `output_correction`；超时或不可用不被无限重试。当前还会保留已通过校验的局部结果。**来源 ID 合法，只证明来源存在；结论是否受来源支持，还需要语义评测。**

### 3.4 “单一提交者”应该如何解释

**本节面试详细表述**

> 单一提交者指服务端只有统一的结果保存入口，多个角色只返回分析，不分别落正式状态。`ProjectService._execute` 先开始 run，再调用治理，最后由 `save_result` 持久化候选与回复。正常情况下 main 综合，但存在降级合并，因此不能把它简单理解成只有 main 会产生内容。
>
> 这样把并行分析和业务写入分开，避免两个角色各自创建重复对象或覆盖对方结果。进程内锁可以串行同项目运行，跨 Worker 还要靠数据库资源锁与租约。候选保存之后仍需人工审批，所以统一保存入口和正式生效入口也要分清。

并行角色没有直接写正式状态的业务工具。`ProjectService._execute` 顺序完成 `begin_run → analyze → save_result`，由服务端保存唯一的运行结果和候选快照。正常路径 main 负责综合；当综合不可用时可由 `combine_analyses` 汇集有效输出并标记部分完成，因此单一写入入口比“永远只有 main 会产生输出”更准确。

<!-- source-excerpt path=reqflow/projects/service.py start=293 end=318 sha256=c95c268dd16dc1c4b4de8e531c21f68e07fd660a9da859ed3dec3fe0fbdca67d -->

**现有源码节选**：[reqflow/projects/service.py:L293–L318](../reqflow/projects/service.py#L293)

```python
    async def _execute(self, run):
        lock = self._locks.setdefault(run["project_id"], asyncio.Lock())
        async with lock:
            try:
                context = self.store.begin_run(run["run_id"])
                if context is None:
                    return
                proposal = await self.runner.analyze(run["run_id"], context)
                result = self.store.save_result(run["run_id"], context, proposal)
            except asyncio.CancelledError:
                await self.store.agent_runtime.discard(run["run_id"])
                self.store.interrupt_run(run["run_id"])
                raise
            except Exception as exc:
                await self.store.agent_runtime.discard(run["run_id"])
                logger.exception("Project governance failed for %s", run["run_id"])
                self.store.fail_run(run["run_id"], f"{type(exc).__name__}: {exc}")
                if not self._closing:
                    await self.flush_outbox()
                return
            if not self._closing:
                await self.flush_outbox()
            if result.get("warnings"):
                await self.store.agent_runtime.discard(run["run_id"])
            else:
                await self.store.agent_runtime.commit(run["project_id"], run["run_id"])
```

进程内项目锁用于同项目串行化；启用外部 Worker 后，还需要数据库资源锁与租约约束跨进程写入，不能仅靠 `asyncio.Lock` 解决多进程冲突。

### 3.5 审批如何变成服务端不变量

**本节面试详细表述**

> 审批边界在服务端事务里。候选保存在 change_sets，正式对象在 state_objects。批准时先验证管理身份、候选快照哈希和既有审批，再比较项目版本；更新或删除还会核对目标当前内容与服务端保存的 before。
>
> 例如版本 10 的提案有两项，批准第一项后版本为 11，第二项用“基础版本加本提案已批准数”仍能继续；其他变更把版本推进后就拒绝旧候选。重复批准返回已有结果，相反决定被拒绝。只有通过这些检查，才应用对象、推进版本并记录通知，所以前端隐藏按钮或模型说“已经批准”都绕不过这条路径。

候选写入 `change_sets`，正式对象写入 `state_objects`。`review_item` 先校验 Owner/Manager、不可变快照哈希和已有审批，再比较 `base_version + 已批准条数` 与当前项目版本。

<!-- source-excerpt path=reqflow/projects/approvals.py start=81 end=105 sha256=2cfb0c3ed539400c43d5a7b5290f507a376108ce35ef540f5de1efb841b68173 -->

**现有源码节选**：[reqflow/projects/approvals.py:L81–L105](../reqflow/projects/approvals.py#L81)

```python
    def review_item(self, project_id, account_id, change_set_id, index, decision, snapshot_hash, comment):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            row, item, total = self._review_item_snapshot(db, project_id, change_set_id, index, snapshot_hash)
            old = db.execute("SELECT decision FROM project_item_reviews WHERE change_set_id=? AND item_index=?", (change_set_id, index)).fetchone()
            if old:
                if old["decision"] != decision:
                    raise ProjectError("此条目已审批，不能重复改变结论。", 409)
                return {"status": row["status"], "decision": decision}
            approved = db.execute("SELECT count(*) FROM project_item_reviews WHERE change_set_id=? AND decision='approve'", (change_set_id,)).fetchone()[0]
            version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if row["status"] != "pending_review" or version != row["base_version"] + approved:
                raise ProjectError("项目状态已改变，请重新整理讨论。", 409)
            now = time.time()
            if decision == "approve":
                self._check_item_state(db, project_id, item)
                self._apply_item(db, project_id, change_set_id, item, version + 1, member["member_id"], now)
                db.execute("UPDATE projects SET state_version=state_version+1 WHERE project_id=?", (project_id,))
                db.execute("UPDATE change_sets SET status='stale' WHERE project_id=? AND status='pending_review' AND change_set_id<>?", (project_id, change_set_id))
                self._queue_wiki(db, project_id, "state_approved")
            db.execute("INSERT INTO project_item_reviews VALUES(?,?,?,?,?,?,?)",
                       (change_set_id, index, member["member_id"], decision, comment, snapshot_hash, now))
            decisions = [r[0] for r in db.execute("SELECT decision FROM project_item_reviews WHERE change_set_id=?", (change_set_id,))]
            status = "pending_review" if len(decisions) < total else "applied" if all(d == "approve" for d in decisions) else "rejected" if all(d == "reject" for d in decisions) else "partially_applied"
            db.execute("UPDATE change_sets SET status=? WHERE change_set_id=?", (status, change_set_id))
```

批准时才应用对象、递增版本、使其他旧候选过期，并在同一事务中记录审批及通知。重复批准同一条返回已有结论，试图改成相反结论被拒绝。更新/删除前还要核对目标当前内容与 `before`，依赖端点也要重新检查。

例如提案包含 A、B 两条，基础版本为 10：批准 A 后版本 11，B 仍可继续审批，因为 `10 + 1 = 11`；如果其他正式变更把版本推进到 12，B 不能覆盖旧状态。

### 3.6 具体例子：角色、输出和生效分别发生在哪里

**本节面试详细表述**

> 登录示例里，requirement 应把失败次数与锁定时长保留为一个完整行为。dependency 只有在讨论提供明确前置关系时才提依赖，risk 也不必为了凑角色而生成通用风险。main 合并分析后，Store 再校验并保存候选。
>
> 这里三个边界很清楚：角色负责理解，服务端负责检查和保存，人负责决定生效。若风险阶段没有完成，已有分析可以保留供用户查看，但不会因此把一个不完整 run 当作可审批提案。这比让每个角色都能直接“帮用户改需求”更容易定位与验证。

假设当前讨论只有“登录连续失败 5 次后锁定 10 分钟”和测试提出的验收要求。requirement 角色首先要形成一个自洽需求：登录、失败次数、锁定时长属于同一个行为合同，不能拆成三个缺少上下文的条目。原消息 ID 跟随候选返回，便于之后检查来源。

dependency 角色再判断这条讨论有没有提供明确前置条件。如果没有已存在的正式对象可以作为依赖端点，它就不应凭常识捏造“必须先完成风控平台”。risk 角色也不应该为了体现分工而固定生成“存在技术风险”；有具体依据才提风险，没有就返回空 items 或在允许的位置保留待确认信息。角色有不同职责，不意味着每个角色都必须产生业务对象。

main 收到的是原始业务上下文及已完成的角色分析，负责合并重复项、保留分歧、形成最终提案。到这里仍只有建议。`save_result` 在服务端继续检查来源、更新目标及对象类型，保存不可变候选快照；`review_item` 才拥有把候选应用到正式状态的路径。

这也解释了为什么需要三层约束。提示词能说明“你是风险分析员”，工具裁剪让它没有直接写正式状态的能力，输出校验再拒绝它返回 requirement 的越界项。单靠提示词只能表达期望，不能承担权限边界。

### 3.7 面试口述：约 90 秒

> 多 Agent 的设计重点是把依赖关系和写入边界固定下来。治理流程先做需求分析，因为依赖和风险都需要先知道讨论的主体；随后两者并行，再交给 main 汇总。这个顺序由服务端决定，模型负责阶段内分析。
>
> 每个角色使用独立上下文和工具集合。治理角色默认没有写文件、执行命令或批准需求的工具；上下文较大时只开放读取本次治理快照的只读工具。输出要过三层检查：Pydantic 验证结构，角色规则验证职责，Store 验证来源和业务对象。比如 risk 角色返回 requirement，不能换个名字后接受，要作为越界输出处理。
>
> 并行角色只返回分析，候选统一由服务层保存。正式状态还要经过人逐项审批，服务端核对身份、快照哈希和项目版本。这样职责冲突、并发写入和人工决策分别有明确的控制位置。角色失败时可以展示已得到的部分分析，但会标为 partial，不生成可审批候选，也不推进讨论记忆。

### 3.8 高频追问与具体回答

**问：为什么不让一个 Agent 一次完成所有分析？**

> 单 Agent 是必须保留的基线，短而明确的讨论可能更适合它。拆角色的价值是把每一类输入、职责和失败位置显式化，也允许依赖与风险并行；代价是调用更多、综合时可能丢信息。当前 12 条归档里 single 12/12、multi 9/12，所以现有证据不能证明多 Agent 总是更好。是否保留拆分，要结合失败类型、延迟和预算继续评测。

**问：单一提交者是不是只让 main 写数据库？**

> 更准确地说，模型角色都不直接写正式状态，服务层统一保存候选。main 是正常综合路径，失败时还有带警告的合并降级。单一写入入口减少多个角色各自落库导致的冲突，但跨进程并发仍需要数据库锁和租约；正式业务变更还要走审批事务。

**问：逐项审批为什么不能只检查最初的 base_version？**

> 同一个提案里的每次批准都会推进版本。假设基础版本 10，有 A、B 两项，批准 A 后变成 11，B 应该仍能批准，所以检查的是基础版本加本提案已经批准的数量。若其他提案把版本推进到 12，B 就需要重新整理，不能拿旧上下文覆盖新状态。更新与删除还要比较服务端保存的 before。

**问：模型返回合法 JSON，为什么还需要业务校验？**

> JSON 只说明能够解析。字段符合 Schema 也不代表来源存在、对象类型正确或结论受到证据支持。前几项由程序检查，最后一项需要语义评测。比如“5 次”写成“15 次”，仍然可能是结构合法、来源 ID 也合法的错误需求。

## 4. Harness、权限、沙箱与 Worktree

### 4.1 Runtime 各层职责

**本节面试详细表述**

> Runtime 把模型响应变成可持续执行的循环。Agent 装配工具、上下文和策略，Runner 驱动每一轮模型请求，Model 适配具体提供商协议；模型提出工具调用后，框架执行并回填结果，再进入下一轮，直到得到最终回答或达到停止条件。
>
> 事件、工具调用与预算在共同入口处理，所以业务模块不需要各写一套循环。轮数限制无休止对话，工具上限限制调用量，超时限制墙钟时间，可选费用预算限制消耗。业务治理仍由 GovernanceRunner 决定阶段，不能把底层运行循环和多角色工作流混成同一层。

```text
Agent：身份、会话、模型、工具、记忆配置
  Runner：轮次、重试、压缩、持久化、流式输出、停止条件
    Model：一次协议请求及响应适配
      FunctionCall：工具名、参数、调用 ID
        授权 / Guardrail / Sandbox → 真实工具执行 → 工具结果
```

Runner 通过 Mixins 拆分职责；`Model` 不是业务多阶段编排器。工具调用的事件、观测和执行也在共同入口封装。

<!-- source-excerpt path=reqflow/runner/core.py start=31 end=47 sha256=3b316d1f558c0cd9ea7905904716935724f2e4a39dab96cf42f328595aa548b3 -->

**现有源码节选**：[reqflow/runner/core.py:L31–L47](../reqflow/runner/core.py#L31)

```python
from reqflow.runner.compress import CompressMixin
from reqflow.runner.loop import LoopMixin
from reqflow.runner.persist import PersistMixin
from reqflow.runner.retry_fallback import RetryMixin
from reqflow.runner.steer import SteerMixin
from reqflow.runner.stream import StreamMixin


class Runner(CompressMixin, RetryMixin, PersistMixin, SteerMixin, StreamMixin, LoopMixin):
    """Independent execution engine for Agent.

    All core methods are async. Synchronous wrappers (run_sync, run_stream_sync)
    delegate to the async implementations via `run_sync()`.

    The agentic loop (tool call → LLM → tool call → ...) is driven here,
    NOT in the Model layer. Model.response()/response_stream() do a single
    LLM call + tool execution; Runner loops until no more tool calls remain.
```

<!-- source-excerpt path=reqflow/runner/loop.py start=453 end=459 sha256=d9de738c27218692c395f058d4e251da6f51d620c3184adac02a6cbc4673d460 -->

**现有源码节选**：[reqflow/runner/loop.py:L453–L459](../reqflow/runner/loop.py#L453)

```python
        try:
            async for tool_response in model.run_function_calls(
                function_calls=function_calls,
                function_call_results=function_call_results,
                tool_role=tool_role,
                tool_event_callback=_emit_tool_event,
            ):
```

执行预算包括 max_turns、tool_call_limit、run_timeout 和可选成本预算。它们分别限制循环次数、工具调用数、墙钟时间和费用；只设置其中一个不能替代其他预算。`runner/loop.py::_loop_safety_checks` 还检查无进展循环，`run/config.py::RunConfig` 定义运行级配置。

### 4.2 MCP 为什么不需要另造一套执行循环

**本节面试详细表述**

> MCP 的作用是接入外部工具。`McpTool` 管理连接和生命周期，把 Server 提供的工具转换成框架能识别的工具定义与调用函数。模型看到 Schema 后发起调用，结果仍回到已有 Runner 循环，因此调用记录和运行预算能够沿用。
>
> 接入协议不代表获得权限。项目治理角色只拿允许列表中的工具，普通项目执行也关闭自动加载 MCP。要使用某个外部工具，还需要显式配置和授权，并按该工具实际执行位置核对边界。不能因为本地终端有沙箱，就推导远程 MCP Server 也处在同一个 OS 隔离中。

[McpTool](../reqflow/tools/mcp_tool.py) 管理 MCP 连接与生命周期，把 Server 工具转换为框架工具。模型看到工具 Schema，调用结果回到同一循环。MCP 扩大工具来源，但权限、预算和运行记录仍应走框架路径。

项目治理的 `allowed_tools` 不包含任意 MCP 工具；普通项目执行示例也设 `auto_load_mcp=False`。因此“Runtime 支持 MCP”不等于“所有角色会自动连接全部 MCP Server”。

### 4.3 工具审批与业务审批分开

**本节面试详细表述**

> 工具审批回答“这次文件操作或命令是否获准”，业务审批回答“这项需求是否成为正式状态”。比如负责人批准登录锁定需求，Agent 仍没有因此获得任意终端权限；用户同意运行测试，也不会把某条未确认需求自动批准。
>
> 两套机制分别放在工具权限模块和项目审批模块。治理角色通常没有 Shell 能力，所以无需靠弹窗来阻止它执行命令；执行角色再按实际 permission_mode、工具集合和沙箱配置处理操作。OS 沙箱限制真实访问范围，工具审批的通过不会把这个边界解除。

`agent/permissions.py` 定义 `ask / auto / allow-all`。工具授权回答“这次文件写入或命令是否允许执行”；`projects/approvals.py` 回答“这条候选需求是否进入正式状态”。治理角色通常无需 Shell 工具审批，因为它根本没有 Shell 能力。

沙箱是另一个维度：权限回调批准工具不意味着可以越过 OS 沙箱。需要结合实际 `permission_mode`、`SandboxConfig` 和工具过滤看运行权限。

### 4.4 普通项目执行如何约束目录

**本节面试详细表述**

> 代码执行先验证入口和环境。用户必须显式选择修改项目并具备管理权限，项目要绑定可执行目录；`ProjectExecutor` 随后检查当前主机能否启动原生沙箱，不支持就拒绝这条普通执行路径。
>
> 执行 Agent 使用绑定目录作为 work_dir 和可写根，网络由项目配置决定，工具中关闭无关检索能力，并设置 50 轮和默认 900 秒预算。请求里带历史讨论、正式状态和本次要求，最终保存工具与验证结果。当前普通路径不会自动创建 Worktree，因此目录约束和并行工作树隔离需要分别说明。

`ProjectExecutor` 先检查当前主机可否启用原生沙箱，不支持则拒绝执行。写入根设为绑定项目目录，网络权限来自项目绑定，禁用 Web 检索等无关工具，并设置 50 轮与默认 900 秒预算。

<!-- source-excerpt path=reqflow/projects/execution.py start=43 end=64 sha256=da612ad39037e474d5799ef4336100930f8ed98ff22b6b4522376e8d1c20043f -->

**现有源码节选**：[reqflow/projects/execution.py:L43–L64](../reqflow/projects/execution.py#L43)

```python
        reason = unsupported_reason()
        if reason:
            raise ProjectError("当前主机无法启用项目沙箱：" + reason)
        path = context["workspace_path"]
        sandbox = SandboxConfig(enabled=True, writable_dirs=[path], os_sandbox=True,
                                network_access=bool(context["network_access"]), filesystem_mode="workspace-write")
        tools = get_builtin_tools(work_dir=path, sandbox_config=sandbox,
                                  include_web_search=False, include_fetch_url=False,
                                  include_vision=False, include_skills=True)
        model = self.model_factory()
        model.tools = []
        model.functions = {}
        model.run_tools = True
        agent = self.store.agent_runtime.create(context["project_id"], "execution",
                      scope=context["execution_id"], remember=True,
                      name="项目开发助手", model=model, tools=tools, work_dir=path,
                      sandbox_config=sandbox, instructions=INSTRUCTIONS,
                      user_id=context["project_id"], enable_session_log=False,
                      tool_config=ToolConfig(permission_mode="auto", auto_load_mcp=False,
                                             include_session_search=False),
                      prompt_config=PromptConfig(add_datetime_to_instructions=False))
        agent._max_turns = 50
```

用户显式选择“修改项目”才会进入这里。批准一条需求不会直接启动终端；历史讨论和自动召回也不会额外授予执行权限。

### 4.5 OS Sandbox 的跨平台实现

**本节面试详细表述**

> 沙箱把访问边界下沉到操作系统。Linux 使用 bubblewrap 的挂载和 namespace 隔离，并叠加 seccomp、no_new_privs 与能力移除；macOS 生成 Seatbelt 策略；Windows 使用独立 Broker、受限 Token、ACL 和 Job Object 等机制。
>
> 上层表达的是哪些目录可写、网络是否开放，底层按操作系统落实。以 Linux 为例，默认只读根再开放项目可写目录，比只检查命令中有没有危险字符串更接近实际文件访问边界。Broker 启动失败不能退回宿主无沙箱执行。跨平台实现还需要各平台原生验证，不能用一台机器的测试结论覆盖所有平台。

| 平台 | 主要机制 | 对应源码 |
| --- | --- | --- |
| Linux | bubblewrap 文件系统/namespace 隔离，叠加 seccomp、no_new_privs 和能力移除 | `os_sandbox._bwrap_argv`、`sandbox_posix.run` |
| macOS | Seatbelt `sandbox-exec` 策略和私有 scratch 路径 | `os_sandbox.seatbelt_profile`、`_seatbelt_argv` |
| Windows | 独立 Broker、Restricted Token、ACL、Job Object；另有网络策略模块 | `sandbox_windows.py`、`sandbox_windows_network.py` |

Linux 的关键点不是“只加一个 seccomp 黑名单”，还包括只读挂载默认根、显式重新开放可写目录、禁用网络 namespace 与移除 capabilities：

<!-- source-excerpt path=reqflow/tools/os_sandbox.py start=242 end=259 sha256=454e4690fc77869b5d952737c31214976603fa8c3c03923d3c781c2f0cd7f28c -->

**现有源码节选**：[reqflow/tools/os_sandbox.py:L242–L259](../reqflow/tools/os_sandbox.py#L242)

```python
def _bwrap_argv(command: str, policy: SandboxPolicy) -> list[str]:
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for root in policy.writable_roots if policy.filesystem_mode == "workspace-write" else ():
        argv.extend(["--bind", root, root])
    # A bind needs an existing source, so a missing hooks dir stays creatable here.
    for path in policy.read_only_paths:
        if os.path.exists(path):
            argv.extend(["--ro-bind", path, path])
    for hidden in _existing_blocked_paths(policy):
        if os.path.isdir(hidden):
            argv.extend(["--tmpfs", hidden])
        elif os.path.exists(hidden):
            argv.extend(["--ro-bind", "/dev/null", hidden])
    if not policy.network_access:
        argv.append("--unshare-net")
    argv.extend(["--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
                 "--cap-drop", "ALL", "--new-session", "--die-with-parent", "--", "/bin/sh", "-c", command])
    return argv
```

Broker 以 `python -I` 独立启动，失败不重新退回宿主无沙箱运行。可写路径隔离和命令危险程度判断是两种措施；后者不能代替前者。

### 4.6 Worktree 解决的冲突范围

**本节面试详细表述**

> 两个 Agent 在同一个 checkout 工作，会共享文件内容和 Git index，任务 A 的修改可能干扰任务 B 的读取和测试。Worktree 为每个任务准备独立目录、分支与 index，让它们分别生成和验证候选；管理器通过 git-common-dir 找到主仓库，避免在子工作树里继续嵌套创建。
>
> 它减少执行期的覆盖和 index.lock 争抢，但 Git 对象库仍共享，最终修改同一行也仍会冲突。当前通用工具提供显式入口，源码修复流程已经接入，普通项目执行没有自动调用。因此准确表述是提供 Worktree 隔离能力，并在已接入流程使用。

`ensure` 为任务创建独立工作目录与 `wt/<task>` 分支；`main_root` 用 `--git-common-dir` 定位主仓库，避免在子工作树里继续嵌套创建。各工作树使用各自 index，降低共享 checkout 下的文件覆盖与 index.lock 争抢。

<!-- source-excerpt path=reqflow/peers/worktrees.py start=734 end=749 sha256=a1574216d8d73164748b5d693494b9d085a051c9c7c0689057a96802efaa7637 -->

**现有源码节选**：[reqflow/peers/worktrees.py:L734–L749](../reqflow/peers/worktrees.py#L734)

```python
    _self_ignore(parent, main_root(cwd))

    base_ref = base or default_base(cwd)
    if _git(["rev-parse", "--verify", "--quiet", branch], cwd, check=False).strip():
        # The branch outlived its worktree (someone pruned the directory).
        # Check it out again rather than refusing or renaming.
        _git(["worktree", "add", path, branch], cwd)
    else:
        _git(["worktree", "add", "-b", branch, path, base_ref], cwd)

    linked = link_ignored(main_root(cwd), path, link)
    created = find(cwd, name)
    if created is None:
        raise WorktreeError(f"git created {path} but does not list it as a worktree")
    _invalidate_nested(cwd)
    return Worktree(**{**created.__dict__, "linked": tuple(linked)})
```

共享 Git 对象库仍有共享资源，两个任务最终修改相同行也仍可能合并冲突。Worktree 提供执行隔离，不证明业务合并一定无冲突。

**接线范围**：通用工具 [worktree_tool.py](../reqflow/tools/worktree_tool.py) 提供显式使用入口；[selfrepair/repository.py](../reqflow/selfrepair/repository.py) 与 Verifier 明确使用 Worktree。普通 `ProjectExecutor` 的上述代码没有调用 `ensure`，因此简历宜表述“提供基于 Worktree 的隔离执行能力”，不要扩大为“所有项目代码任务默认独立工作树”。修复流程传入 `link=[]`，不会沿用通用工作树可配置的忽略文件链接。

### 4.7 一次工具调用实际上经过哪些控制

**本节面试详细表述**

> 一次工具调用要经过能力暴露、请求解析、权限判断、真实执行和结果回填。模型能看到工具，不代表请求一定被批准；请求获准，也不代表子进程能越过沙箱；操作在允许范围内，也仍会消耗轮次、次数和时间预算。
>
> 例如运行登录测试，先确认执行 Agent 有终端工具，再按权限策略处理命令，由沙箱限制目录和网络，最后把退出结果写入 Trace 并反馈给模型。MCP 工具接入统一接口，但远端执行边界需要另行核对。每一层都要对应具体代码和记录，不能只在提示词里写“请安全执行”。

可以用“修改登录模块并运行测试”拆开解释 Runtime。模型先基于当前消息和工具 Schema 返回一个工具调用请求，例如读取文件或运行测试命令；框架解析调用名称和参数，找到对应 Function，再经过配置的授权和执行路径。工具返回结果后，框架记录事件并把结果送回模型，下一轮才决定继续修改、继续验证还是结束。

这条循环中有四类不同问题：**工具集合**决定模型能请求什么；**权限策略**决定请求是否获准；**OS 沙箱**限制获准进程实际能访问什么；**执行预算**限制它能持续多久、调用多少次。它们分别作用，不能用其中一项替代另外三项。例如命令已获准，也仍受沙箱可写目录限制；目录没有越界，也不代表允许无限重试测试。

MCP 接入时只改变工具来源。适配器把外部工具转换成统一的框架工具之后，调用仍然返回同一运行循环。项目治理入口有自己的允许列表，普通执行配置也关闭自动加载 MCP，因此外部 Server 声明了某个工具，不会使所有子 Agent 自动获得该能力。

Worktree 解决的是另一类问题：如果任务 A 和任务 B 都在同一个 checkout 修改登录模块，它们可能直接覆盖文件，Git 操作也会争用同一 index。工作树把目录、分支和 index 分开，使两个候选可以独立产生和验证。最终合并若修改了同一段业务逻辑，仍需处理合并冲突。

### 4.8 面试口述：约 90 秒

> Harness 是让 Agent 持续运行且可控制的执行环境。模型适配层处理协议与响应，Runner 驱动“模型请求、工具执行、结果回填”的循环，Agent 负责装配工具、上下文和策略。Tool Calling 和 MCP 最后都进入这个共同入口，因此预算和事件记录能够统一处理。
>
> 约束上我区分工具授权和系统隔离。前者决定这次工具能不能执行，后者通过操作系统限制进程的文件和网络访问。普通项目执行会先检查本机沙箱能力，写入范围限定在绑定目录，再按项目配置决定网络，设置轮次与超时。治理角色则根本不开放终端能力。
>
> 对并行代码任务，仓库提供 Worktree 能力，源码修复流程已经使用独立工作树生成和验证补丁。普通项目执行当前直接使用绑定目录，所以不能把它说成所有任务默认隔离工作树。这里的取舍是把实际接入位置讲清楚：有能力、有接线、经过验证，是三个不同层次。

### 4.9 高频追问与具体回答

**问：为什么有沙箱还要工具审批？**

> 沙箱约束操作范围，审批表达执行意图。一个命令即使只影响项目目录，也可能删除用户尚未提交的代码，因此“在边界内”不等于“应该执行”。反过来，用户批准运行命令，也不能让子进程因此读写项目外目录。两套机制分别解决授权与实际访问边界。

**问：跨平台沙箱为什么不能用一套命令过滤实现？**

> 命令字符串无法覆盖进程通过脚本、子进程或库调用访问系统的所有方式，所以访问边界放在操作系统层。Linux、macOS、Windows 使用的原生机制不同；上层通过统一配置表达可写目录和网络策略，底层分别实现。验证也要在各自操作系统完成，不能拿 Windows 测试推导 Linux 已验证。

**问：Worktree 能彻底解决 Git 冲突吗？**

> 它主要减少执行阶段共享目录、共享 index 的干扰，不消除最终代码合并的语义冲突。Git 对象库仍共享，工作树创建管理也需要正确处理共享资源。真正发布前仍要比较基线、审核 diff 并运行回归。

**问：运行预算为什么不只放一个超时？**

> 超时限制墙钟时间，但模型可以在很短时间内重复调用工具；工具调用上限又不能限制一个长时间不返回的命令。因此轮数、工具次数、时间和可选费用预算分别约束不同消耗。达到预算要明确结束并记录原因，不能用一个看似正常的最终回答掩盖执行没有完成。

## 5. 上下文工程

### 5.1 Session Log 是记录，工作窗口是投影

**本节面试详细表述**

> Session Log 保存完整交互历史，包括消息身份、父子关系、会话和工具元数据；模型工作窗口只保留本轮推理需要的内容。分开后，可以缩短当前请求而不丢失原始证据，也可以沿消息标识重新定位过去读过的文件和工具结果。
>
> 换窗时追加 compact_boundary，恢复默认从最近边界重建工作窗口，历史检索仍能访问边界以前的记录。边界标记不是删除旧日志。这样持久化负责可追溯，窗口策略负责容量控制，两种目标不会因为一次压缩被迫一起取舍。

`SessionLog.append` 写入 UUID、parent_uuid、会话 ID、正文与工具元数据，形成可重放轨迹。换窗只修改模型即将看到的消息集合，原始日志仍可按来源定位。

<!-- source-excerpt path=reqflow/memory/session_log.py start=485 end=501 sha256=5936d26c88f3ae922a38bf592da5151c60c7ca96c1df856b2e09fe611cd03ae6 -->

**现有源码节选**：[reqflow/memory/session_log.py:L485–L501](../reqflow/memory/session_log.py#L485)

```python
        entry_uuid = str(uuid4())
        entry = {
            "type": role,
            "uuid": entry_uuid,
            "parent_uuid": self._last_uuid,
            "session_id": self.session_id,
            "cwd": self._cwd,
            "timestamp": iso_timestamp(),
            "version": self._version,
            "git_branch": self._git_branch,
            "content": content,
            **meta,
        }
        self._append(entry)
        self._last_uuid = entry_uuid
        self._index_user_row(entry)
        return entry_uuid
```

换窗会追加 `compact_boundary`，其中 `parent_uuid=None` 表示新的回放边界，不是把旧 JSONL 文件删除。恢复默认从最近边界重建工作窗口，历史搜索仍可以读取边界前的记录。

### 5.2 三类减载分别处理不同问题

**本节面试详细表述**

> 三类减载分别处理单条过大、历史累积和整体接近窗口上限。大输出外置先保存全文，让模型拿有界内容与定位信息；旧结果回收缩短已经用过的工具输出，保护当前工具回合；自动换窗重建当前消息集合，用续接信息保持任务进度。
>
> 前两类主要按规则执行，笔记生成可能额外调用模型。结果不可恢复时不能标成“全文已保存”，回收后也需要能通过日志或存储标识找回。例如大型测试日志可以移出窗口，但具体失败和未完成动作必须保留，不能只让输入更短却失去继续调试的依据。

| 机制 | 处理对象 | 是否必须调用模型 | 如何找回 |
| --- | --- | --- | --- |
| 大输出外置 | 单条工具结果或单批结果过大 | 否 | 持久化文件和工具结果标识 |
| 旧结果回收 | 较早工具轮次的长输出 | 否 | `search_session` / tool_call_id |
| 自动换窗 | 整个工作窗口接近预算 | 换窗本身否；续接笔记可调用模型 | 会话笔记、保留尾部与历史检索 |

`tool_result_storage.py::_maybe_persist_result_inner` 先区分文本/图片/二进制，按可恢复能力决定外置或缩短；不可恢复时不能谎称全文已保存。`evict_tool_results` 保护当前工具轮次，还会保留已经有 `<persisted-output>` 的有界指针。

<!-- source-excerpt path=reqflow/compression/evict.py start=403 end=418 sha256=696825e77738792c7027898a86b29d369cb40257dd75d963e12e83825642cb0e -->

**现有源码节选**：[reqflow/compression/evict.py:L403–L418](../reqflow/compression/evict.py#L403)

```python
    cutoff = live_tool_round_start(messages)
    calls = _call_index(messages)
    saved = 0
    evicted = 0
    for msg, block in _evictable_results(messages, cutoff):
        text = _result_text(msg, block)
        if text is None or text.startswith(_EVICTED_PREFIX):
            continue
        if "<persisted-output>" in text:
            # Already bounded by the tool-result budget, and the path it carries
            # is the only handle on output too large to re-read into context.
            continue
        name, args = _resolve_call(msg, block, calls)
        placeholder = _placeholder(
            name, args, _result_call_id(msg, block) if recoverable else None,
        )
```

### 5.3 Token Budget 与换窗阈值

**本节面试详细表述**

> 工作预算同时受用户 compact cap 和模型上下文容量约束。当前触发阈值取 compact cap 与模型窗口 95% 的较小值，没有设置 cap 才单用后者。因此模型 128K、cap 60K 时，是到 60K 附近触发，不是再对 60K 乘 95%。
>
> 接近预算时可以先提醒并回收内容，必要时更新续接笔记、建立新窗口。静态 system 尽量保持稳定，动态提醒放到消息里；但换窗改变了历史前缀，仍可能影响缓存。验证既要检查阈值与工具配对，也要用实际 usage 统计笔记等额外开销。

工作预算为 `min(compact_token_limit, provider context_window)`；自动换窗触发阈值为 `min(compact_token_limit, 0.95 × provider context_window)`，未设置 cap 时用后者。不是“所有情况下到预算的 95% 就切换”。

<!-- source-excerpt path=reqflow/compression/manager.py start=71 end=87 sha256=d184a77044ba50989df9f576246b4f690dcf1f7d6173f52931bc6a6c7eb65967 -->

**现有源码节选**：[reqflow/compression/manager.py:L71–L87](../reqflow/compression/manager.py#L71)

```python
def auto_compact_threshold(
    context_window: int,
    compact_token_limit: Optional[int] = None,
) -> int:
    """Layer 2 trigger: min(compact_token_limit or ∞, int(window × 0.95)).

    A user cap is an absolute working budget (Codex-style 300k on a 1M
    model), not 95% of that budget. Unset → 95% of the window.
    A cap above the window is ignored; the ratio still leaves headroom.
    """
    if context_window <= 0:
        return 0
    ratio = int(context_window * AUTO_COMPACT_THRESHOLD_RATIO)
    cap = parse_compact_token_limit(compact_token_limit)
    if cap is None:
        return ratio
    return min(cap, ratio)
```

剩余容量降至工作窗口的 25% 时，可发送一次提醒；准确说法是“已使用约 75%”，不是“还剩 75%”。提醒放入用户消息，不动态改写 System Prompt。

新窗口保留原有 system 消息与最后一个用户回合，把续接信息放进用户消息，再替换当前工作消息集合：

<!-- source-excerpt path=reqflow/compression/new_window.py start=120 end=147 sha256=f0407f0d18bf7db338300a78ff594fd52f5742dd08e8827fcca040aced9758ee -->

**现有源码节选**：[reqflow/compression/new_window.py:L120–L147](../reqflow/compression/new_window.py#L120)

```python
    """Rewrite ``messages`` in place into the new window. Returns the tail kept."""
    preserved_system = [m for m in messages if m.role == "system"]
    preserved_tail: List[Message] = []
    if keep_trailing_turn:
        tail_start = trailing_user_turn_start(messages)
        preserved_tail = [m for m in messages[tail_start:] if m.role != "system"]

    preamble = _preamble(
        window_id,
        tokens_left,
        notes_path,
        continuation=not keep_trailing_turn,
        notes_text=notes_text,
        dropped_span=dropped_span,
    )

    rebuilt = list(preserved_system)
    if preserved_tail and preserved_tail[0].role == "user":
        first = preserved_tail[0]
        content = first.content if isinstance(first.content, str) else str(first.content or "")
        first.content = f"{preamble}\n\n{content}"
        rebuilt.extend(preserved_tail)
    else:
        rebuilt.append(Message(role="user", content=preamble))
        rebuilt.extend(preserved_tail)

    messages.clear()
    messages.extend(rebuilt)
```

这保持静态前缀稳定，但换窗本身会改变历史前缀，不能保证原先所有缓存都持续命中。`CompressionManager.auto_compact` 在可行时先由模型更新续接笔记；源码中“No LLM summary”指不再把长历史概括成旧式摘要轮次，**不意味着整个换窗流程零模型成本**。

### 5.4 续接笔记应保存什么

**本节面试详细表述**

> 续接笔记应该像交接单，记录任务目标、不能违反的约束、已完成和待完成步骤、关键文件、证据位置及当前失败。登录示例要保留失败 5 次锁定 10 分钟、已经修改的文件、还没通过的测试，而不是把整段聊天和日志重新抄一遍。
>
> 大结果全文放可检索存储，笔记只保留定位和继续工作的必要信息。换窗后检查 Agent 能否沿正确进度继续、找回早期依据、保留关键限制。笔记写得流畅没有意义，最终状态和测试行为符合原始要求才说明续接有效。

目标、不可违反的约束、已完成与未完成步骤、关键文件和来源、决策依据、工具结果位置。长输出全文应保存在可检索介质中，而不是全部抄入笔记。换窗验收需要检查：任务能继续、工具调用配对有效、关键约束没丢、能找回被回收信息、日志仍可重放。

`search_session` 在 [session_search.py](../reqflow/memory/session_search.py)，索引与回忆在 `session_index.py`、`session_recall.py`。机制存在不证明 40% 成本收益；测量方案见配套评测篇。

### 5.5 具体例子：读过大量代码后，如何继续完成任务

**本节面试详细表述**

> 假设修改登录功能时读了很多文件，又得到大段测试日志，我会先区分负担来源。大日志外置，早期已经用过的工具结果回收；当整体仍接近预算，再把目标、进度和来源写入续接笔记，建立新窗口。
>
> 新窗口不需要重复携带每一行日志，但要知道登录次数和时长限制、改过哪些文件、下一步验证什么。之后若需要堆栈细节，再回到外置结果或会话日志读取。这个例子展示的是“减少反复携带的内容，同时保留任务可继续所需的信息”，成本收益仍要在完整任务上测量。

假设 Agent 为修改登录行为，先读取多个源码文件，再运行测试得到一大段失败日志。这里有三种不同的负担：单次日志太大、已经用过的工具结果持续占据窗口、整个多轮对话接近模型容量。若一开始就把所有历史压成一段摘要，会把可以机械移出的冗余和必须保留的业务决策混在一起。

第一步是处理大输出。日志可恢复时，框架把全文持久化，只把有界内容和定位信息放进当前窗口。之后若需要某个报错的完整堆栈，可以读取外置结果，而不必让每一轮模型请求都携带整份日志。

第二步是回收旧工具结果。已经完成的早期源码读取、过时的测试输出可以从工作窗口缩短或移走，原始内容仍在会话日志中。当前工具回合需要受到保护，已有的短持久化指针也没有必要反复处理。这里主要是确定性规则，不需要为每一条旧结果再调用一次模型总结。

第三步才是整体换窗。以**示意配置**为例，模型窗口为 128K、compact cap 为 60K，触发阈值按现有公式是 60K，而不是 60K 的 95%。换窗前可更新续接笔记，记录“目标仍为失败 5 次锁定 10 分钟、已修改哪些文件、哪个测试失败、下一步验证什么”，再建立新工作窗口。

原始 Session Log 负责保留完整经历，新窗口负责让模型继续当前任务，两者的职责分开。验收时既要检查新窗口更小，也要检查它仍知道正确限制、没有把工具请求和结果配坏、能按来源找回被移出的内容。仅看到消息长度下降，不足以证明上下文工程有效。

### 5.6 面试口述：约 90 秒

> 上下文工程的核心是把历史记录和当前推理材料分开。Session Log 保留完整轨迹，模型每次看到的是一个受预算限制的工作窗口。这样回收窗口内容时不会把可追溯记录一起删掉。
>
> 具体分三层处理：单条工具结果过大就外置全文并保留定位信息；较早的长工具结果通过规则回收；整个窗口接近阈值时再换窗，用续接笔记保存目标、约束、进度和关键来源。像测试日志这种大块内容没必要反复传给模型，但“失败 5 次锁定 10 分钟”这种约束必须跨窗口保留。
>
> 换窗也有成本，笔记生成可能需要额外模型调用，历史检索也会增加工具开销。所以评测不能只比压缩后的消息长度，还要把子 Agent、笔记、格式修复等调用计入任务总量，并确认任务质量没有下降。当前仓库能说明这些机制，40% 的量化收益还需要请求级 usage 和成对任务结果验证。

### 5.7 高频追问与具体回答

**问：回收、外置、总结到底有什么区别？**

> 外置是把一个大结果移到可重新读取的存储；回收是减少旧结果在当前窗口的占用；总结则让模型生成新的语义表示。前两者可以保留原文且主要依赖规则，后者会产生额外 Token 和信息取舍。系统按问题类型使用它们，不要求每轮都做全量总结。

**问：压缩会不会破坏 Prompt Cache？**

> 改变历史前缀可能影响缓存命中，所以平时尽量保持 system 和工具定义稳定，不为每条动态提醒重建系统提示。换窗本身会改变历史集合，不能保证旧缓存继续命中。实验要分别记录总输入、缓存输入和实际费用，判断载荷减少后是否真的更划算。

**问：怎样证明换窗没有遗忘重要信息？**

> 在任务中预埋可验收约束，换窗后继续要求使用这些约束完成工作。例如既要保留锁定次数与时长，也要保留已修改文件、未通过测试和来源位置。最终用业务状态或测试结果验收，再查看是否能够找回早期证据；模型声称“记得”不能单独算通过。

## 6. 项目记忆与 LLM Wiki

### 6.1 项目与角色的持久边界

**本节面试详细表述**

> 记忆先按项目隔离。Runtime 在数据库旁创建项目专属 agent-context 目录，用 project_id 作为 Workspace 的 user_id，角色作为 session_id。这样不同项目不会因为使用同一个模型或服务进程，就共享项目记忆；同项目角色也有各自会话。
>
> 自动提取由 remember 控制，主综合或执行等有提交职责的角色才登记待提交记忆。只读角色可以召回背景，但不因此获得写知识的权限。提取有轮次与时间间隔，召回限制条数，防止每轮全量历史重新进入上下文。会话隔离、是否召回和是否提交，是三个独立设置。

`ProjectAgentRuntime` 在数据库旁创建 `agent-context/<project_id>`；project_id 同时作为 Workspace 的 user_id，角色作为 session_id。不同项目隔离，角色会话分离，同项目中的主综合或执行角色可以提交记忆。

<!-- source-excerpt path=reqflow/projects/agent_runtime.py start=44 end=59 sha256=d4b0832918cc06fcfe742866a35cfc0fa13a4da1ef4caf149f501ebf349c5b04 -->

**现有源码节选**：[reqflow/projects/agent_runtime.py:L44–L59](../reqflow/projects/agent_runtime.py#L44)

```python
        root = self.root / project_id
        workspace = Workspace(root, user_id=project_id)
        workspace.initialize()
        tools = self.tool_config(kwargs.pop("tool_config", None))
        kwargs.update(
            workspace=workspace, user_id=project_id, session_id=role,
            session_base_dir=str(root / "sessions"), enable_session_log=True,
            enable_long_term_memory=True, add_history_to_context=True,
            num_history_turns=None, tool_config=tools,
            long_term_memory_config=WorkspaceMemoryConfig(
                auto_archive=True, auto_extract_memory=remember,
                extract_every_n_turns=10, extract_min_seconds_between=60,
                recall_memories=True, recall_memory_candidates=True,
                recall_sessions=True, track_intents=remember,
                max_memory_entries=5,
            ),
```

自动提取频率配置为每 10 轮、至少间隔 60 秒；工作流结束时还可能 flush。召回上限为 5 条，并支持历史会话与有证据的候选记忆。`remember=False` 的只读角色仍可召回，不代表它有权提交长期知识。

### 6.2 自动候选不能伪装成已确认事实

**本节面试详细表述**

> 自动提取有可能把推断当事实，所以 Workspace 按来源区分正式 memory 和 memory_candidates。人工、确认或验证来源可以进入正式记忆，其他自动内容先进入候选区。项目 Runtime 可以召回有 evidence_refs 的候选，但会加“未确认的项目记忆”标签。
>
> 候选不是完全不可见，而是不能冒充已确认事实。比如记忆提到“可能要改锁定时长”，它能帮助后续澄清，却不能覆盖数据库当前批准的 10 分钟。是否正式生效要查 state 和 approval_state，不能从某段旧摘要或 Wiki 的措辞反推审批结论。

Workspace 把 `verified/manual/user_confirmed` 写入正式 memory，其他来源写入 `memory_candidates`。

<!-- source-excerpt path=reqflow/workspace.py start=976 end=985 sha256=4243f968cf65ecfc195c74a804b15317eface9479deb8ae8dba42b6a411880db -->

**现有源码节选**：[reqflow/workspace.py:L976–L985](../reqflow/workspace.py#L976)

```python
        is_trusted = source in self._MEMORY_TRUSTED_SOURCES
        if is_trusted:
            target_dir = self._get_user_memory_dir()
        else:
            target_dir = self._get_user_memory_candidates_dir()
        target_dir.mkdir(parents=True, exist_ok=True)

        safe_title = re.sub(r"[^\w\-]", "_", title.lower())[:50].strip("_")
        filename = f"{memory_type}_{safe_title}.md"
        filepath = target_dir / filename
```

项目 Runtime 显式开启候选召回，但 [build_memory_recall](../reqflow/memory/recall.py) 只加入有 evidence_refs 的候选，并使用“未确认的项目记忆”标签。**隔离是存储与可信等级隔离，不是绝对不让模型看到候选。**

治理规则明确以当前 `state` 和 `approval_state` 为审批事实依据；旧 Wiki、记忆或历史摘要不能推翻当前数据库，也不能作为执行授权。

### 6.3 成功后提交，失败后丢弃

**本节面试详细表述**

> 记忆提交跟工作流结果关联。服务层先把业务结果和回复 Outbox 持久化，再对登记的 Agent flush 待处理记忆；取消、失败或 partial 则丢弃本次待提交内容，避免把不完整分析沉淀为后续依据。同项目提交使用锁串行处理，减少并发 flush 相互覆盖。
>
> 例如风险阶段超时导致治理 partial，用户可以看到已有分析，但不会同时推进项目讨论记忆。这里控制的是提交时机和待提交对象生命周期，没有一个跨数据库与所有 Markdown 文件的原子事务，所以不能将其描述为任意后台记忆写入都可完全回滚。

业务结果和 Outbox 持久化后，服务层才提交待处理原生记忆；取消、失败或 partial 会丢弃。`commit` 对同一项目串行 flush，降低不同工作流覆盖记忆文件的风险。

<!-- source-excerpt path=reqflow/projects/agent_runtime.py start=81 end=99 sha256=23b62060cf02a7ef598cbc2ca6f57e6859ffbe774997a46968ffd89171da6946 -->

**现有源码节选**：[reqflow/projects/agent_runtime.py:L81–L99](../reqflow/projects/agent_runtime.py#L81)

```python
    async def commit(self, project_id, scope):
        """Flush only successful workflows, after their result and reply are durable."""
        agents = self._pending.pop(scope, {})
        self._release(scope)
        if not agents:
            return

        try:
            lock = self._memory_locks.setdefault(project_id, asyncio.Lock())
            async with lock:
                for agent in agents.values():
                    await agent.flush_pending()
        finally:
            await self._close_auxiliary(scope)

    async def discard(self, scope):
        self._pending.pop(scope, None)
        self._release(scope)
        await self._close_auxiliary(scope)
```

这里不是 SQLite 事务包住所有 Markdown 写入的分布式事务，也不能概括成“任何后台记忆写入都可原子回滚”。能够明确证明的是当前服务对 pending agents 的成功提交与失败清理规则。

### 6.4 Wiki 是有来源和版本的项目知识

**本节面试详细表述**

> Wiki 用主题组织可复用知识，正文是 Markdown，数据库另外保存 topic_key、来源、维护类型、版本与关联。主题键用于稳定识别同一个主题，Wikilink 提供页面内链接，语义边还要保存关系类型和依据，这样页面可以更新和追溯。
>
> 增量摄入先比较来源指纹，找出 changed_paths，再让分析阶段读取变动资料、决定更新哪些主题，编写阶段生成页面。工具记录实际读过的路径，提交前验证来源和读取证据。读过文件只说明过程发生了，是否正确理解仍要通过引用支持度和答案正确性评测。

| 数据 | 用途 |
| --- | --- |
| `topic_key` | 主题身份，避免同义标题重复建页 |
| Markdown content | 可阅读、可编辑的知识正文 |
| `source_refs` | 连接消息、资料、正式状态等原始依据 |
| `origin` / `version` | 区分人工与自动页面，检查并发编辑 |
| `[[topic_key|标题]]` | 页面内可读关联 |
| `project_wiki_relations` | 有类型、有来源的语义边 |
| fingerprint / changed_paths | 判断哪些来源需要增量摄入 |

`WikiCompiler` 先判断变化，再把 sources/pages/规则投影到临时目录。先分析具体事实与待更新主题，再编写页面。资料工具记录 `read_paths`；服务端验证模型确实读取了变动文件和引用文件。

<!-- source-excerpt path=reqflow/projects/wiki_compiler.py start=76 end=83 sha256=d93c7fd50241334d28e30e50eb46225d2e8ce6b6b05f501c981cf8889f765ac7 -->

**现有源码节选**：[reqflow/projects/wiki_compiler.py:L76–L83](../reqflow/projects/wiki_compiler.py#L76)

```python
        def validate_analysis(result):
            validate_evidence(result.source_refs + [ref for review in result.reviews for ref in review.source_refs], job["sources"], tools)
            if any(path not in tools.read_paths for path in job["snapshot"]["changed_paths"]):
                from .models import ProjectError
                raise ProjectError("知识分析未实际读取本次变动资料。")
            if any(review.kind != "manual_update" for review in result.reviews):
                from .models import ProjectError
                raise ProjectError("Wiki 只记录事实，不生成知识缺口或冲突审核事项。")
```

<!-- source-excerpt path=reqflow/projects/wiki_agent.py start=67 end=74 sha256=3fc5f5d255dd05985d4619f1613dbcfcb59062ee5f3d45c3cb7317a45212da2d -->

**现有源码节选**：[reqflow/projects/wiki_agent.py:L67–L74](../reqflow/projects/wiki_agent.py#L67)

```python
def validate_evidence(refs, sources, tools):
    paths = {s["ref"]: s["path"] for s in sources}
    unknown = set(refs) - paths.keys()
    if unknown:
        raise ProjectError("来源标识无效：" + ", ".join(sorted(unknown)) + "。source_refs 只能填写以下 ref：" + ", ".join(paths))
    unread = {paths[ref] for ref in refs if paths[ref] not in tools.read_paths}
    if unread:
        raise ProjectError("知识分析未实际读取引用的资料：" + ", ".join(sorted(unread)))
```

读取证据的硬校验能防止“引用不存在的文档”或“没读文件就交付”，不能自动判定语义蕴含。知识问答还需要检索命中、引用支持度和答案正确性评测。

### 6.5 防止自动知识覆盖人工页面

**本节面试详细表述**

> Wiki 编译可能持续一段时间，期间资料和人工页面都会变化，所以开始时保存来源指纹、设置版本和页面版本，提交时重新检查。来源过期会使当前结果失效并重新排队；人工维护页或生成期间被编辑的页面，则转成 manual_update 建议。
>
> 例如模型基于页面版本 3 生成结果，用户已经保存版本 4，就不能拿旧结果覆盖新正文。用户删除的主题也不能被编译自动恢复。这些检查让自动整理与人工维护可以并存，模型提出更新，人仍然能保留对人工知识的控制。

提交时重新核对资料指纹、设置版本和页面版本。人工页面，或模型执行期间被改过的页面，转为 `manual_update` 建议，不直接覆盖；已删除页面不能擅自恢复。

<!-- source-excerpt path=reqflow/projects/wiki.py start=212 end=225 sha256=42a7f9802b9fefde6f95c189be3d5781612a7bd876fe9d6787f088d99c524b63 -->

**现有源码节选**：[reqflow/projects/wiki.py:L212–L225](../reqflow/projects/wiki.py#L212)

```python
                for page in result.pages:
                    if page.key in keys or not set(page.source_refs) <= allowed:
                        raise ProjectError("Wiki 输出包含重复主题或无效来源，原有页面未改变。")
                    keys.add(page.key)
                    old = db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND topic_key=?", (project_id, page.key)).fetchone()
                    if old and old["archived"]:
                        raise ProjectError("已删除的笔记不能由知识整理自动恢复。")
                    if old and (old["origin"] == "manual" or snapshot["page_versions"].get(old["page_id"]) != old["version"]):
                        from .collaboration_models import WikiReview
                        self._add_wiki_review(db, project_id, WikiReview(kind="manual_update", title="请复核「" + old["title"] + "」的新资料",
                            detail=page.content[:4000], page_keys=[page.key], source_refs=page.source_refs))
                        continue
                    self._write_page(db, project_id, page.title, page.content, page.source_refs, "agent", page.key,
                                     old=old, page_type=page.page_type, tags=page.tags)
```

[wiki_graph.py](../reqflow/projects/wiki_graph.py) 把 Wikilink、语义边和引用边转换成图，并检测断链与过期来源。共享来源只是关联检索信号，不能直接当成业务依赖。增量检索入口还包括 `wiki_query.py`、`wiki_knowledge.py` 和当前工作区的 `wiki_retrieval.py`。

### 6.6 四类信息如何配合，而不互相冒充

**本节面试详细表述**

> 我会先区分信息作用。日志回答过去发生了什么，记忆提示以后可能有用的背景，Wiki 组织按主题可阅读的知识，正式状态与审批记录回答现在什么已经生效。它们可以相互引用，但没有相同的权限等级。
>
> 比如 Wiki 是旧的 10 分钟，讨论提出改 15 分钟，尚未审批时只能作为新候选；批准后正式状态是 15 分钟，旧记忆又不能推翻它。发生不一致时要回到当前状态和原始来源核对，而不是按哪一段文本最近被模型召回就采用哪一段。

| 信息载体 | 适合保存什么 | 在登录锁定示例中的作用 |
| --- | --- | --- |
| Session Log | 某次交互的原始过程和工具结果 | 找回谁提出了 5 次、谁补充了验收、当时跑过什么测试 |
| 长期记忆与候选 | 跨会话可复用的项目背景、经验或偏好，并保留可信等级 | 提醒该项目过去讨论过登录限制；候选必须带未确认标签与证据 |
| LLM Wiki | 按主题整理、可引用和更新的项目知识 | 把登录限制、变化及原始依据集中到同一个主题，避免每次翻整段群聊 |
| 正式状态与审批记录 | 当前生效的需求、对象关系及人的决策 | 判断当前批准的到底是哪一版锁定策略，以及由谁批准 |

假设旧 Wiki 写着“锁定 10 分钟”，最新讨论提出“改成 15 分钟”，但尚未批准。治理时应把 15 分钟整理成候选，不能因为它更新就把正式状态直接改掉；执行时也不能用未确认记忆把当前生效限制替换掉。相反，如果数据库已经批准新限制，旧 Wiki 和历史摘要不能作为继续执行旧限制的理由。

Wiki 更新还面临另一种竞争：编译开始时读取了页面版本 3，模型生成过程中用户把页面改成版本 4。提交时必须重新比较版本，自动结果转成人工更新建议，不能覆盖用户刚写入的内容。资料本身变化则会使本次快照过期并重新排队。这些检查解决的是知识维护的并发一致性。

来源记录解决“这句话从哪里来”，语义评测解决“来源是否真的支持这句话”。例如确实读取了登录文档，却在 Wiki 写入未经讨论的验证码要求，来源 ID 可能合法，结论仍不成立。这也是为什么知识系统要分别测来源合法性、引用支持和最终答案正确性。

### 6.7 面试口述：约 90 秒

> 跨会话知识我分成原始日志、长期记忆和主题 Wiki，正式业务状态仍由数据库掌握。原始日志保留发生过什么，记忆提供以后值得想起的信息，Wiki 把项目资料整理成可阅读的主题与关联。
>
> 记忆以项目为边界，角色有各自会话。自动提取结果先按来源进入正式记忆或候选区；有证据的候选可以召回，但必须明确标记未确认，不能变成审批事实。工作流成功持久化后才提交待处理记忆，失败和 partial 则丢弃对应待提交内容。
>
> Wiki 在 Markdown 正文之外保存主题键、来源、版本和关联。摄入时根据资料指纹找变化，要求模型实际读取变动资料，提交时再检查来源和页面版本。人工维护页或并发修改页转成建议，不直接覆盖。这样处理的是知识复用和更新一致性，不能仅凭图谱有边、检索有命中就宣称答案正确。

### 6.8 高频追问与具体回答

**问：长期记忆和 Wiki 都能存信息，为什么分开？**

> 它们的使用方式不同。记忆通常以少量相关片段进入后续任务，适合背景和经验；Wiki 需要围绕主题长期维护正文、来源和页面关系，也允许人工编辑。把所有过程都写进 Wiki 会造成页面膨胀，把完整项目资料全塞进记忆又难以维护和核对。

**问：候选隔离为什么还允许召回？**

> 隔离的是存储位置和可信等级。未确认线索对后续澄清有价值，所以项目 Runtime 可以召回带 evidence_refs 的候选，并明确标为未确认。是否已经获批仍查正式状态；被召回和被授权是两回事。

**问：成功后提交记忆，是不是数据库和文件完全原子？**

> 当前能保证的是服务层控制待提交 Agent 的 flush 时机，同项目串行提交，失败时清理待提交状态。它没有用一个分布式事务把 SQLite 和所有 Markdown 写入捆在一起，因此不能把它描述成跨介质全原子回滚。

## 7. 异步任务与可靠执行

### 7.1 SQLite、Redis、RabbitMQ 各自承担什么

**本节面试详细表述**

> SQLite 负责可恢复事实，包括业务输入、任务状态、尝试次数、领取身份和结果；RabbitMQ 负责把 job_id 分发给对应 Worker；Redis 负责短 TTL 缓存和跨进程唤醒。这样队列重投或 Redis 通知丢失时，都还能回到数据库确认应该做什么。
>
> 例如 Wiki 任务不会把完整正文和最终状态只放在 MQ 消息里，Worker 领取后从数据库加载输入，再保存结果。当前部署假设是单机多个进程共享本地 SQLite，它支持这类解耦，但不能据此声称已经完成多主机高可用部署。

```text
SQLite：任务是什么、谁持有租约、当前状态、审批和结果是否已提交
RabbitMQ：告诉 Worker 有 job_id 可以领取
Redis：提示其他进程数据变了，并缓存可重复读取的短期结果
```

当前架构明确面向单机多进程、共享本地 SQLite 文件。把 Worker 拆成进程不等于已经具备任意多主机分布式数据库部署能力。

### 7.2 读缓存与 Pub/Sub 为什么不能承担事实源

**本节面试详细表述**

> 读缓存用数据库 namespace、revision、方法和参数摘要构造键，TTL 为 30 秒。业务事务产生改动后推进 revision，让后续读取切换到新版本键，减少继续使用旧内容。权限仍由对应身份校验路径决定，不能因为缓存命中就默认用户有权读取。
>
> Pub/Sub 只用于唤醒其他进程，接收后重新读数据库游标。Redis 不可用可以回到数据库，SSE 也会在后续检查中追赶变化。可靠性来自数据持久化和可重读，缓存提升效率，通知降低等待，二者都不能作为唯一记录。

缓存键由数据库 namespace、revision、方法及参数摘要组成，TTL 30 秒。事务提交有改动时递增 revision，旧键自然不再被使用。权限检查路径也需要确认，不能拿缓存正文代替实时授权。Redis 订阅只广播来源标记，读者被唤醒后检查数据库游标。

<!-- source-excerpt path=reqflow/projects/infrastructure.py start=85 end=103 sha256=cbd0a756cef070842f75fd326d2bfbc7fa5f630cfdc7cf1a7b0eabe110572265 -->

**现有源码节选**：[reqflow/projects/infrastructure.py:L85–L103](../reqflow/projects/infrastructure.py#L85)

```python
        namespace, revision = stamp
        digest = hashlib.sha256(json.dumps([method.__name__, args], sort_keys=True).encode()).hexdigest()
        key = f"reqflow:cache:{namespace}:{revision}:{digest}"
        try:
            value = self.cache.get(key)
        except RedisError:
            self.cache_retry_at = time.monotonic() + 5
            logger.warning("Project Redis cache unavailable; reading the database")
            return method(*args)
        if value is not None:
            self.hits += 1
            return json.loads(value)
        self.misses += 1
        result = method(*args)
        try:
            self.cache.set(key, json.dumps(result, ensure_ascii=False), ex=30)
        except RedisError:
            logger.warning("Project Redis cache write unavailable")
        return result
```

Redis 不可用时边界层回到数据库读取；Pub/Sub 丢通知时，SSE 心跳后重新读取游标。可靠性来自持久记录和重读，不是 Redis Pub/Sub 保证了消息不丢。

### 7.3 确认发布与持久队列

**本节面试详细表述**

> 发布端同时配置 Publisher Confirm、mandatory 路由检查和持久化 exchange、queue、message。Confirm 用来判断 Broker 是否接受发布，mandatory 帮助识别没有路由到队列的情况，持久化配置服务于 Broker 重启后的消息保留；这些都不表示业务已经成功执行。
>
> 消息正文只带 job_id，Worker 仍需到任务表领取并读取输入。如果 Broker 已确认而 Dispatcher 尚未记录 published 就退出，之后可能重复发布，所以消费端不能假定每个 job_id 只到一次。死信链路用于保留无法继续处理的消息，还需要结合任务表的失败原因定位。

RabbitMQ 开启 Publisher Confirm、mandatory 路由检查、持久 exchange/queue/message，并为队列配置死信交换机。消息只带 job_id，正文、状态和可重试信息在 SQLite。

<!-- source-excerpt path=reqflow/projects/broker.py start=18 end=35 sha256=6bb7fa7ce4e2f9ddfba2b4dd72e2216c672221331b0d679259974f9acb085956 -->

**现有源码节选**：[reqflow/projects/broker.py:L18–L35](../reqflow/projects/broker.py#L18)

```python
        self.connection = await aio_pika.connect_robust(self.url, timeout=5, heartbeat=30)
        self.channel = await self.connection.channel(publisher_confirms=True, on_return_raises=True)
        await self.channel.set_qos(prefetch_count=self.prefetch)
        dead = await self.channel.declare_exchange(f"reqflow.{self.namespace}.dead", aio_pika.ExchangeType.DIRECT, durable=True)
        for category in sorted(set(QUEUES.values())):
            name = f"reqflow.{self.namespace}.{category}"
            self.queues[category] = await self.channel.declare_queue(name, durable=True,
                arguments={"x-dead-letter-exchange": dead.name})
            dead_queue = await self.channel.declare_queue(name + ".dead", durable=True)
            await dead_queue.bind(dead, routing_key=name)

    async def publish(self, job):
        import aio_pika

        await self.channel.default_exchange.publish(aio_pika.Message(
            body=json.dumps({"job_id": job["job_id"]}).encode(), message_id=job["job_id"],
            content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=self.queues[QUEUES[job["kind"]]].name, mandatory=True, timeout=5)
```

Worker 类别为 documents/wiki/governance/notifications，query 复用 wiki 类别；Dispatcher 独立扫描和发布。Publisher Confirm 证明 Broker 接受本次发布，不代表消费者已经执行成功。

### 7.4 为什么“先执行落库，再 ACK”仍然会重复

**本节面试详细表述**

> 先保存业务结果再 ACK 可以减少确认后丢失未完成工作的风险，但二者不是同一事务。Worker 已经写好结果、还没 ACK 就死亡，Broker 仍会重新投递。因此必须重新检查任务是否可以领取，业务写入也需要唯一标识和幂等约束。
>
> 可重试失败会在数据库保存下次执行时间，ACK 这次投递，再由 Dispatcher 到期发布；不是每次错误都立即 requeue。达到失败上限时才 reject 且不 requeue，进入死信。评测要专门在结果落库与 ACK 之间终止进程，检查是否出现重复正式提交。

Worker 成功执行业务、标记任务完成后才手动 ACK。如果完成落库后、ACK 前进程死亡，消息仍可能再次到达。因此 claim、唯一键与幂等提交不可省略。

<!-- source-excerpt path=reqflow/projects/worker.py start=73 end=87 sha256=a0072ca1da0ac80c8a0b0ba149aa8f7802c2a793e662e901cb6de37e8c3f7b24 -->

**现有源码节选**：[reqflow/projects/worker.py:L73–L87](../reqflow/projects/worker.py#L73)

```python
            payload = json.loads(message.body)
            if not isinstance(payload, dict) or set(payload) != {"job_id"} or not isinstance(payload["job_id"], str):
                raise ValueError("Invalid worker message")
            job = await asyncio.to_thread(self.jobs.claim, payload["job_id"], self.kinds)
            if job is None:
                await message.ack()
                return
            business = asyncio.create_task(self.execute(job))
            heartbeat = asyncio.create_task(self.renew(job))
            done, _ = await asyncio.wait({business, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                await heartbeat
            await business
            await asyncio.to_thread(self.jobs.finish, job)
            await message.ack()
```

可重试失败通常把下一次执行时间保存在数据库，ACK 当前消息后由 Dispatcher 到期重发；达到任务失败上限则 reject 且不 requeue，进入死信链路。不是每次失败都立即在 MQ 上 requeue。

### 7.5 Lease / Heartbeat / Fencing 的分工

**本节面试详细表述**

> Lease 表示 Worker 在一段时间内拥有任务，Heartbeat 让健康 Worker 延长这段时间，写入时的 owner 检查则阻止已失去任务的旧进程提交。当前领取会生成随机 owner，默认租约 90 秒，心跳按租约的三分之一间隔续约，Dispatcher 只回收过期任务。
>
> A 暂停到租约过期后，B 可以接管；A 后来恢复，即使模型计算成功，事务也会拒绝它的旧身份。这里不能只依赖心跳协程被取消，因为暂停进程未必及时响应。fencing 描述的是旧持有者拒写效果，随机 owner 不是单调递增序号。

- claim 分配随机 owner、记录 lease_until，并获取项目资源锁。
- Worker 每租约时长的 1/3 续约，默认租约 90 秒。
- Dispatcher 只回收已过期租约，不重置仍活跃任务。
- 写事务检查 ContextVar 中的 job_id/owner 或 resource/owner；旧 Worker 即使恢复运行也不能继续提交。

<!-- source-excerpt path=reqflow/projects/store.py start=177 end=186 sha256=e0b937c1cda0972af960209d8b8c76aafcf0c3f6bc938a7ce06943a13b3940bc -->

**现有源码节选**：[reqflow/projects/store.py:L177–L186](../reqflow/projects/store.py#L177)

```python
            lease = CURRENT_LEASE.get()
            if lease is not None and not readonly:
                if lease[0].startswith("resource:"):
                    active = db.execute("SELECT 1 FROM project_worker_locks WHERE resource=? AND owner=? AND lease_until>?",
                                        (lease[0].removeprefix("resource:"), lease[1], time.time())).fetchone()
                else:
                    active = db.execute("""SELECT 1 FROM project_worker_jobs WHERE job_id=? AND owner=?
                        AND status='running' AND lease_until>?""", (*lease, time.time())).fetchone()
                if active is None:
                    raise ProjectError("Worker lease expired; stale write refused", 409)
```

<!-- source-excerpt path=reqflow/projects/jobs.py start=194 end=204 sha256=d26531b5ca12c7df1a29988798eb49663aa0687dfd913f29f156c88c71a664b2 -->

**现有源码节选**：[reqflow/projects/jobs.py:L194–L204](../reqflow/projects/jobs.py#L194)

```python
    def recover_expired(self):
        now = time.time()
        with self.store.connection() as db:
            expired = list(db.execute("SELECT * FROM project_worker_jobs WHERE status='running' AND lease_until<=?", (now,)))
            for job in expired:
                self.reset_source(db, job)
                db.execute("""UPDATE project_worker_jobs SET status='pending',owner=NULL,lease_until=NULL,
                    published_at=NULL,available_at=?,error='Worker lease expired' WHERE job_id=?""", (now, job["job_id"]))
                db.execute("DELETE FROM project_worker_locks WHERE owner=?", (job["owner"],))
            db.execute("DELETE FROM project_worker_locks WHERE lease_until<=?", (now,))
        return len(expired)
```

这类旧 owner 拒写比“心跳线程还在跑”更接近可靠性的关键。外部通知已经发送但尚未保存成功时仍有重复窗口；若要保证渠道侧幂等，需要渠道接受相同幂等键或提供可核对的投递标识。

### 7.6 Inbox / Outbox 连接业务事务与外部副作用

**本节面试详细表述**

> Inbox 把接收到的逻辑消息保存下来并去重，Outbox 把待发回复保存为持久记录。`save_result` 在业务事务中保存结果、候选、事件和回复 Outbox，再由独立发送阶段处理渠道，这样结果已落库而发送进程失败时仍然有记录可重试。
>
> Outbox 的幂等键防止本地重复创建同一条待发通知，但外部发送和本地标记成功仍不是一个事务。若渠道已收到而本地记录失败，重试可能重复送达；需要渠道接受幂等键或提供投递核对能力，才能进一步收窄这个窗口。

`save_result` 在事务中保存运行结果、候选、事件和回复 Outbox；发送由另一阶段完成。Outbox 使用 idempotency_key 去重。这样业务已落库但通知进程失败时，仍有记录可重试，不会依赖内存里的“待发送字符串”。

### 7.7 把一次长任务按时间展开

**本节面试详细表述**

> 用一次 Wiki 编译看流程：任务先持久化，Dispatcher 发布 job_id，Worker 领取得到 owner 和租约，执行时并行续约，生成结果落库并完成任务后 ACK。输入、执行权和结果都能从数据库重新确认。
>
> 若发布后崩溃或 ACK 前崩溃，会出现重复投递，靠领取和幂等处理；若执行中长期暂停，会发生租约过期和新 Worker 接管，靠写事务拒绝旧 owner。这三个故障窗口要分别验证，不能用一次“重启后看起来完成了”概括全部可靠性。

可以用 Wiki 编译任务解释三种存储的分工。业务侧先留下可恢复的任务事实，Dispatcher 根据数据库扫描并发布只含 job_id 的消息。Worker 收到后重新到数据库领取任务，拿到 owner 和租约，再加载真正的输入。模型生成页面时定期续约，业务结果保存成功、任务完成后，才手动 ACK 当前消息。

这里有两个看起来相似、处理方法不同的失败窗口。第一，Broker 已确认消息但数据库尚未标记 published 时 Dispatcher 死亡，之后可能再次发布；第二，Worker 已保存结果但 ACK 前死亡，Broker 可能再次投递。两种情况都要求消费者根据数据库状态领取，并约束业务重复提交。Publisher Confirm 和 Manual ACK 本身都不提供“恰好执行一次”。

再看旧 Worker 恢复的问题。以下时间线是**机制示例**，租约按默认 90 秒说明，不是恢复耗时实测：

| 时刻 | 事件 | 为什么不会被旧进程继续覆盖 |
| --- | --- | --- |
| t=0 | Worker A 领取任务，owner=A1，租约到 t=90 | A 的业务写入携带当前领取身份 |
| t=20 | A 暂停，尚未进行下一次续约 | 任务不会因为进程还存在就永久占用 |
| t>90 | Dispatcher 回收过期任务，Worker B 以 owner=B1 接管 | 新的领取身份与 A 不同，业务从可恢复状态继续 |
| t=95 | A 恢复，试图提交先前生成的内容 | 事务检查 owner 与有效租约，A1 无法作为当前持有者写入 |

心跳主要减少健康任务被误回收；真正阻止旧执行者覆盖新结果的是写入时的身份与租约检查。这里的 fencing 是旧 owner 拒写的效果，不能把随机 owner 直接说成单调递增的 fencing token。

Outbox 则处理另一个边界：结果已经持久化，通知尚未送达。通知记录与业务结果一起保存后，发送进程可以重试。若外部渠道已收到消息、但本地没来得及记录成功，仍可能再次发送；最终渠道去重依赖对方是否支持幂等标识。

### 7.8 面试口述：约 90 秒

> 长任务不能只放在接口进程的内存协程里，所以我把文档解析、Wiki、治理和通知拆成 Worker。SQLite 保存输入、状态和恢复信息，RabbitMQ 负责分发 job_id，Redis 负责短缓存与通知唤醒。数据库是事实源，消息丢失或重复都围绕它恢复。
>
> 可靠执行主要处理三个窗口：发布可能重复，消费可能重投，旧 Worker 可能恢复。前两类通过领取状态、业务幂等和结果持久化处理；第三类通过租约、心跳和事务里的 owner 检查处理。Worker 成功保存结果并完成任务后才 ACK，失败的重试时间在数据库保存，由 Dispatcher 到期再发布；达到上限才进入死信处理。
>
> 这套设计明确面向单机多进程共享 SQLite。它提供的是任务可恢复和受约束的重复执行，不把外部通知包装成全链路 exactly-once。验证时要在具体窗口杀进程，观察是否丢任务、重复提交或发生旧 owner 写入。

### 7.9 高频追问与具体回答

**问：RabbitMQ 已经可靠，为什么还保存 Task Table？**

> 队列知道消息是否被接收和确认，但业务还需要知道输入是什么、尝试了几次、下一次何时执行、当前谁持有、结果是否已保存。任务表让业务状态独立于某次投递，Dispatcher 也能扫描未发布或过期任务进行恢复。

**问：只用 Redis 锁加过期时间可以吗？**

> 过期时间能释放失联持有者，但旧进程恢复后如果不重新检查身份，仍会继续写。本项目把领取身份放进写事务校验，使是否仍拥有任务成为提交条件。Redis Pub/Sub 只负责唤醒，丢一次广播后仍能从数据库游标追赶。

**问：为什么失败后 ACK，而不是一直 requeue？**

> 可重试失败已经把状态和下次执行时间写回数据库，再由 Dispatcher 到期投递，可以避免同一条消息立即反复消费。达到失败上限才 reject 且不重新入队，进入死信链路。重试策略的事实保留在任务表中，便于排查和控制。

**问：以后扩到多台机器，SQLite 会不会成为限制？**

> 当前假设是多个进程访问同一台机器上的本地数据库。多主机部署需要重新设计数据库访问、存储共享和并发领取机制，不能只把 Worker 容器复制到别的机器。任务状态机和租约思路可以延续，但存储与事务实现需要按新部署方式验证。

## 8. Skill 演化与源码修复

### 8.1 两条路径改变的是不同对象

**本节面试详细表述**

> 自进化分成知识变化和程序变化。Skill 演化从纠正、失败与恢复中提炼可复用流程，改变后续任务读取的指导；源码修复生成补丁并切换受管运行版本，改变实际执行的程序。两条路径都没有训练更新模型权重。
>
> 因为风险不同，验收也不同。Skill 要看未见任务中能否减少同类错误，失败时禁用或修订；源码要先复现基线错误，再验证候选、回归和发布内容。不能拿生成了一份 SKILL.md 的事实，证明源码已经改进，也不能把模型自评作为两条路径的成功依据。

```text
Skill 路径：用户纠正 / 工具失败与恢复 → 经验卡 → Judge → SKILL.md
            → shadow → episode 反馈 → 晋升 / 修订 / 禁用

源码路径：受支持工具的可复现故障 → 修复任务 → 独立 Worktree
          → 作者 Agent 给出补丁 → 独立 Verifier → Supervisor 发布
          → 健康检查或任务失败触发受控回滚
```

前者改变后续任务读取的流程知识，后者改变一个受策略管理的运行版本。两者都不是训练更新模型权重。

### 8.2 经验如何变成 Skill

**本节面试详细表述**

> 经验链路先保留原始事件，再提炼可检索卡片。Compiler 区分工具错误、成功模式和用户纠正，SkillEvolutionManager 选择有恢复依据的相关经验，让 Judge 判断是否值得生成试用 Skill；通过内容验证后写成 SKILL.md 并登记 shadow 元数据。
>
> 后续 episode 记录成功、失败和连续失败，检查点可以晋升、修订、继续观察或禁用。比如错误目录导致测试失败、读取说明后找到正确命令，这里可提炼的是确认环境的步骤，而不是把一次有效命令无条件用于所有项目。经验的适用条件和来源要跟随保留。

[ExperienceCompiler](../reqflow/experience/compiler.py) 区分工具错误、成功模式和用户纠正；[ExperienceEventStore](../reqflow/experience/event_store.py) 留原始事件，[CompiledExperienceStore](../reqflow/experience/compiled_store.py) 管理卡片与检索。`SkillEvolutionManager.maybe_spawn_skill` 先筛相关恢复证据，再让模型判断是否 `install_shadow` 并生成 SKILL.md，验证内容后落盘。

<!-- source-excerpt path=reqflow/experience/skill_upgrade.py start=264 end=280 sha256=f33d659d6e939afd8a4150f5fa9af43d2d9d83d7148b1c8f884de7a3ce555a92 -->

**现有源码节选**：[reqflow/experience/skill_upgrade.py:L264–L280](../reqflow/experience/skill_upgrade.py#L264)

```python
        skill_dir.mkdir(parents=True, exist_ok=True)
        await async_write_text(skill_dir / "SKILL.md", skill_md)
        meta = {
            "skill_name": slug,
            "status": "shadow",
            "source_experience": source,
            "generated_at": date.today().isoformat(),
            "version": 1,
            "total_episodes": 0,
            "success_count": 0,
            "failure_count": 0,
            "consecutive_failures": 0,
            "gotchas_hit_count": 0,
            "new_gotchas_seen": 0,
            "last_judged_at": None,
        }
        self.write_meta(skill_dir / "meta.json", meta)
```

shadow 元数据记录累计 episode、成功、失败和连续失败。检查点 Judge 可返回 promote/revise/rollback/keep_shadow；连续失败达到阈值时有确定性的禁用路径。

<!-- source-excerpt path=reqflow/experience/skill_upgrade.py start=324 end=339 sha256=1cc87c4cc8097970d509d500d7f1291bff0fc7241c76c24e8fd074dbbad7ce9f -->

**现有源码节选**：[reqflow/experience/skill_upgrade.py:L324–L339](../reqflow/experience/skill_upgrade.py#L324)

```python
        if consecutive_failures >= rollback_consecutive_failures:
            outcome = await hooks.on_failure_threshold(skill_dir, meta, model)
            if outcome is not None:
                # Any non-None return means the hook fully handled the
                # transition (repair / discard / keep_shadow). Don't fall
                # through to default rollback.
                return outcome
            # Default deterministic rollback path.
            meta["status"] = "rolled_back"
            self.write_meta(meta_path, meta)
            self._disable_skill_md(skill_dir)
            logger.info(
                f"Auto-rolled back skill {meta.get('skill_name')} "
                f"after {consecutive_failures} consecutive failures"
            )
            return "rollback"
```

### 8.3 Shadow 验证的实际边界

**本节面试详细表述**

> 当前 shadow 是试用生命周期：生成 Skill 后观察实际 episode 和反馈，再决定下一步。默认生命周期 hook 的准入和晋升 gate 是 no-op，所以它还不能等同于独立环境、冻结任务集上的 A/B 验证；要获得那种证据，需要额外接入评测。
>
> 修订会记录版本，rollback 通常将生成 Skill 标成 rolled_back 并禁用，阻止继续使用。恢复任意旧文件内容还需要真实历史快照。面试时我会说明已实现的是试用、反馈和失败控制，泛化收益要用生成集与未见集分离的实验测量。

默认 [NoopSkillLifecycleHooks](../reqflow/experience/skill_lifecycle_hooks.py) 的准入与晋升 gate 直接返回 True；可以注入外部验证，但不能因为存在 hook 就宣称默认运行了独立任务集回放或多裁判评审。这里的 shadow 首先是试用状态与运行证据观察。

修订会递增版本，rollback 通常是标记 rolled_back 并禁用生成 Skill。它不自动证明“恢复到任意指定旧版本文件”；需要历史快照/版本仓库才能做字节级还原。简历可说“支持版本记录与失败禁用/回退控制”，具体恢复能力按实际接入说明。

### 8.4 源码修复必须先证明基线失败

**本节面试详细表述**

> 修复流程先要证明问题存在。策略显式启用后，固定仓库、基线和可信复现器，要求基线以 assertion_failed 结束；导入失败、测试没启动或本来就通过，都不能算复现成功。这样避免生成一个看起来合理的补丁，再反过来声称修复了故障。
>
> 候选在独立 Worktree 生成，Verifier 检查复现器、外部回归与回放，并核对源码和套件身份。测试应作为独立验收约束，不能被补丁随意改写。验证范围决定能证明多少，只有复现器过了而回归失败，仍不算可发布修复。

`self_repair.enabled` 默认不启用，需明确配置 policy_file。策略列出允许的仓库、文件和工具验证套件。`RepairPipeline.once` 先在指定基线复现，再建候选工作树、校验补丁并运行 Verifier。

<!-- source-excerpt path=reqflow/selfrepair/pipeline.py start=90 end=109 sha256=a5c3767517a6d7e04a35486eb6231e70c2ed948c1242bda7599c9654ed89dec5 -->

**现有源码节选**：[reqflow/selfrepair/pipeline.py:L90–L109](../reqflow/selfrepair/pipeline.py#L90)

```python
    async def once(self):
        job = self.store.claim(self.policy.lease_seconds, self.policy.max_attempts)
        if job is None:
            return None
        root = None
        try:
            async with self.lease(job):
                baseline = await self.verifier.reproduce(job)
                root = await asyncio.to_thread(candidate_for, self.policy, job)
                proposal = Proposal.model_validate(await self.author(root, job))
                await asyncio.to_thread(apply_proposal, root, proposal, self.policy)
                proof = await self.verifier.verify(job, root, baseline)
                proof["hypothesis"] = proposal.hypothesis
                self.store.finish(job["id"], job["owner"], "verified", candidate=str(root), proof=proof)
        except asyncio.CancelledError:
            # Leave an interrupted lease for recovery; never submit under a lost token.
            raise
        except Exception as exc:
            self.store.finish(job["id"], job["owner"], "failed", candidate=str(root) if root else None,
                              error=f"{type(exc).__name__}: {exc}")
```

Verifier 要求基线结果是 assertion_failed；导入错误、测试未启动或原本就通过都不算成功复现。候选必须通过复现脚本、回归、工具重放、任务重放和健康检查，并校验源码及测试套件在验证期间没有变化。

<!-- source-excerpt path=reqflow/selfrepair/verifier.py start=39 end=56 sha256=5bfdbf0059a024fd6f7b15d23ba811c58cfb4acdffc8d50a682b3d64846fc348 -->

**现有源码节选**：[reqflow/selfrepair/verifier.py:L39–L56](../reqflow/selfrepair/verifier.py#L39)

```python
    async def verify(self, job, root, baseline):
        evidence = job["evidence"]
        suite = self.policy.suites[evidence["tool"]]
        if baseline["suite_hash"] != self.suite_hash(evidence["tool"]):
            raise RepairError("verification suite changed after baseline")
        before = snapshot(root, self.policy)
        reports = []
        probes = [("reproducer", suite.reproducer), *[("regression", path) for path in suite.regressions],
                  ("tool_replay", suite.tool_replay), ("task_replay", suite.task_replay), ("health", "health")]
        for stage, path in probes:
            result = await self.process.check(root, path, evidence, suite.timeout)
            reports.append({"stage": stage, "script": str(path), **result})
            if result["status"] != "passed":
                raise RepairError(stage + " did not pass: " + str(result))
        if before != snapshot(root, self.policy) or baseline["suite_hash"] != self.suite_hash(evidence["tool"]):
            raise RepairError("candidate or verification suite changed during validation")
        return {"base_sha": evidence["base_sha"], **before, "suite_version": suite.version,
                "suite_hash": baseline["suite_hash"], "baseline": baseline["result"], "checks": reports}
```

这种设计降低“改掉测试来证明修好”或“测的补丁和发布的补丁不是同一份”的风险。真正的业务正确性仍取决于独立套件的覆盖，而不是 Verifier 这个名字。

### 8.5 Supervisor 如何发布与回滚

**本节面试详细表述**

> Verifier 证明一个具体候选通过了指定检查，Supervisor 再决定它现在能不能发布。发布前要确认 proof 仍对应候选、活动基线没有变化、准备发布的字节与验证源码一致，再做健康检查和受管 release 切换，避免验过的内容与实际运行内容不一致。
>
> 策略要求人审的路径会进入 pending_review，明确批准后继续；Supervisor 本身是程序控制组件，不等于每次都有人参与。回滚针对受管版本，发布也只指本地运行版本管理，不意味着自动 GitHub 合并或远程上线。

Supervisor 检查 proof 仍对应当前候选、活动基线未改变、发布目录字节与验证源一致、健康检查通过，最后以短事务切换受管 release。触及需要审核的路径时转 pending_review，明确 approved 后才继续。

<!-- source-excerpt path=reqflow/selfrepair/supervisor.py start=53 end=69 sha256=abff7b87dc5978e310160be4d9708476dfc2b889796f5c0ff4d8b7dd4212debb -->

**现有源码节选**：[reqflow/selfrepair/supervisor.py:L53–L69](../reqflow/selfrepair/supervisor.py#L53)

```python
    async def publish(self, repair_id, *, approved=False):
        job = self.store.get(repair_id)
        if job["status"] == "published":
            return self.active()
        if job["status"] not in ("verified", "pending_review"):
            raise RepairError("repair is not independently verified")
        root = self.verifier.assert_fresh(job)
        if requires_review(job["proof"]["paths"], self.policy, root, job["proof"]["base_sha"]) and not approved:
            if job["status"] == "verified":
                self.store.transition(repair_id, "verified", "pending_review")
            return None
        previous = self.active()
        self.assert_release(previous)
        if previous["base_sha"] != job["proof"]["base_sha"]:
            self.store.transition(repair_id, job["status"], "rejected", "active base changed; new reproduction is required")
            self.fail_waiting(self.store.get(repair_id))
            raise RepairError("active base changed; rebase and reverify this repair")
```

**审核的准确主体**：Verifier 是独立验证组件，Supervisor 是发布控制组件，策略可要求人工批准；不能把所有自动 publish 都说成人审。此处发布指切换本地受管运行版本，不等于自动向 GitHub 推送、合并主分支或上线远程生产环境。

### 8.6 用两个例子区分“学会经验”和“修改程序”

**本节面试详细表述**

> 测试命令跑错目录后恢复成功，可以提炼成 Skill，提醒后续先检查项目约定；这个过程只改变指导知识。若遇到真正程序缺陷，则要登记故障、固定基线、先让可信复现器失败，再生成补丁并通过独立回归，这才进入源码修复。
>
> 两个例子都需要原始证据，但提交边界不同。Skill 重点防止把偶然成功当通用经验，源码重点防止假复现、修改测试和发布漂移。举例时会明确它们是流程示意，不把一个假设故障包装成项目里发生过的真实事故。

**经验路径的讲解示例**：Agent 在错误目录运行测试导致失败，随后读取项目说明、确认执行环境和正确命令，重试后成功。这条轨迹中可复用的是“运行前如何确定项目约定、识别目录错误并恢复”的步骤。经验编译保留原始错误和恢复依据，Judge 再判断是否足以形成 Skill；生成内容进入 shadow 观察后续 episode，而不是把某一次碰巧成功的命令直接当成通用规则。

下一次任务读取该 Skill，改变的是模型可参考的流程知识。它没有改模型权重，也没有直接改 Runtime 源码。如果后续反馈连续失败，可以禁用生成 Skill；若要证明它真的泛化到新任务，还需要把用于生成经验的任务与评测任务分开。

**源码路径的讲解示例**：假设登记一个“重复审批导致版本多次增加”的故障。这个例子仅用于说明验证流程，不是在宣称当前代码存在该问题。修复系统首先需要可信复现器在指定基线上以断言失败，才能进入候选生成。随后在独立工作树产出补丁，运行复现器与外部回归，确保补丁没有靠改坏测试通过。

Verifier 产出的证据还要绑定代码与测试身份。Supervisor 发布时重新检查候选与活动基线，避免验证 A 补丁却发布 B 补丁。触发策略的人审条件时等待批准，再切换本地受管版本；健康检查和回滚处理发布后的退化。源码路径比 Skill 路径需要更强约束，因为它改变了以后实际运行的程序。

### 8.7 面试口述：约 90 秒

> 自进化分两条路径。第一条把纠正、工具失败和恢复过程提炼为经验，再生成可复用 Skill。它先进入 shadow，记录后续任务里的成功和失败，由检查点决定晋升、修订、保留观察或禁用。这里改变的是流程知识，默认 shadow 不等于已经运行了独立 A/B 验证。
>
> 第二条才是改源码。它要求故障可复现，先证明指定基线确实以断言失败，再在独立 Worktree 生成候选。Verifier 检查复现、回归和回放，并绑定源码与测试证据；Supervisor 根据策略审核并发布受管版本，必要时等待人工批准。
>
> 两条路径的成功标准也不同。Skill 要看未见任务的收益和退化；源码修复要看错误是否修复、其他行为是否保留、发布内容是否就是验证内容，以及坏版本能否回滚。模型认为“经验很好”或“补丁已经修好”，都只是候选判断。

### 8.8 高频追问与具体回答

**问：系统会不会自己把自己改坏？**

> 源码修复默认不启用，要指定允许的仓库、路径和验证套件。候选在独立工作树生成，可信测试与发布控制在候选之外。它仍然依赖验证集覆盖，所以要公开通过的验证范围；不能因为存在 Verifier 就认为任意修改都安全。

**问：LLM Judge 同意晋升，算不算 Skill 有效？**

> 只能算一次决策。有效性要用冻结版本在未见任务上对照，观察通过率、失败类型和成本。当前默认生命周期 gate 是 no-op，不能把预留扩展点说成已经接入独立评测；这部分评测方案写在配套文档中。

**问：回滚具体回滚什么？**

> Skill 路径通常是禁用生成项并记录版本状态；源码路径是受管 release 的切换。两者不能混称为任意历史状态恢复，也不意味着自动撤销已经发出的外部通知或任意用户数据变更。

## 9. Trace、Badcase 与评测入口

### 9.1 ID 链应如何串联

**本节面试详细表述**

> ID 链从业务任务往下连接。项目 run 表示一次治理运行，角色 call 记录某阶段输入输出，再通过 link_native_call 关联原生 agent_id 和 run_id，工具事件用 tool_call_id 定位具体请求及结果。业务 run 和原生 run 不能当成同一个字段。
>
> 审批保存在审批表和项目事件，后台恢复还要关联 job_id、owner 和租约。Trace 的价值是能从一条失败需求跳到相关角色与工具，而不是把所有日志拼成一个大文本。排查时分别核对每层状态，避免把通知未送达当成模型没生成结果。

```text
project_id
  业务 run_id（runs）或 execution_id（project_executions）
    call_id（某角色一次分析尝试）
      agent_id + native_run_id（原生运行）
        parent_run_id（父子运行关系）
          tool_call_id（一次工具调用）
  change_set_id + snapshot_hash + item_index（审批对象）
  outbox_id / worker job_id（异步执行和投递）
```

业务 run_id 和原生 run_id 不是一个字段的两种名字。`start_call` 先建立角色记录，`link_native_call` 将子 Agent 的原生标识关联回来；工具事件通过 native_run_id 和 tool_call_id 定位。

<!-- source-excerpt path=reqflow/run/events.py start=68 end=83 sha256=54d0d628d57d05954d6b76858a79d4baca0d6418a3b907d5824db57afeed62df -->

**现有源码节选**：[reqflow/run/events.py:L68–L83](../reqflow/run/events.py#L68)

```python
    run_id: str
    event_type: RunEventType
    timestamp: float = field(default_factory=time)
    agent_id: Optional[str] = None
    parent_run_id: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.event_type.value,
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "parent_run_id": self.parent_run_id,
            "timestamp": self.timestamp,
            **self.payload,
        }
```

工具完成事件包含 ok、duration_seconds、脱敏错误，执行入口把事件保存到项目执行记录。审批状态主要存在业务表和项目事件中，不能假设每条 RunEventRecord 都自带完整审批字段。

### 9.2 Badcase 定位顺序

**本节面试详细表述**

> Badcase 先看业务合同有没有完成，再找最早出现偏差的阶段。比如没有候选，可能是正常无变更、角色输出被拒绝、运行 partial、快照过期，或者前端没有刷新，不能直接归结成模型幻觉。
>
> 我会先看 run 终态与正式状态，再沿角色调用比较输入输出；工具问题检查参数、权限和退出结果，恢复问题检查 owner、lease、attempt 和 Outbox。确认主因后做最小重放，用同一失败条件验证修改。这样修的是造成偏差的环节，而不是只润色最终回答。

1. 先看业务终态：succeeded、partial、failed 以及正式状态是否符合预期。
2. 找最早失败的合同：格式、职责、来源、事实、权限、审批或执行验证。
3. 沿 call_id / native_run_id 找模型输入与角色输出。
4. 若涉及工具，检查 tool_call_id 的参数、授权、耗时与退出结果。
5. 若涉及恢复，检查 job_id、owner、lease_until、attempt 与 Outbox。

例如“最终没有候选”可能是模型判断无变更、职责校验失败导致 partial、来源验证拒绝、快照过期，或结果已保存但前端未追上游标，不能一概叫“模型幻觉”。

### 9.3 仓库已有评测与新增设计的关系

**本节面试详细表述**

> 仓库已有业务治理、编码、数据分析和部分 Skill 研究评测，但各自覆盖面不同。12 条治理场景验证特定服务合同，公开 Benchmark 检查代码与 CSV 答案，它们不能直接证明所有简历数字。
>
> 历史 SingleAgentRunner 与当前 call 接口存在 warnings 参数漂移，逐项审批版本规则也需要对齐，所以旧命令不能无检查重跑。本次补充的是适配当前接口的文档内参考实现和评测方案，已有归档继续保留。接口跑通、离线合同通过、真实模型质量提升，要分开报告。

已有 `evaluation/project_agent/run.py` 是 12 条冻结场景的服务层合同评测，`code_benchmark` 覆盖编码及 CSV 分析，`evaluation/vag` 有 Skill 研究实验。它们不能自动补齐简历中所有指标。

历史业务脚本中 `SingleAgentRunner` 调用 `self.call(run_id, "main", context)`，而当前生产接口多了 warnings 参数；当前逐项审批又会按批准项数递增版本。直接用历史命令重跑前，必须重新对齐接口和判分。配套评测篇给出按当前接口编写的参考片段，不修改既有脚本、不覆盖归档。

### 9.4 具体排障：同样是“生成的需求不对”，如何定位

**本节面试详细表述**

> 如果需求把 5 次写成 15 次，先确认持久候选确实错误，再比较原消息、requirement 输出、main 输出和正式对象。requirement 正确而 main 错，说明综合阶段引入偏差；候选正确而批准后错误，就应查应用逻辑和版本。
>
> 如果只是页面一直处理中，则先查数据库终态，再看事件游标、任务租约和回复交付。这两个案例说明排障需要完整状态链。Schema 通过只能排除部分结构错误，不能代替数字事实和业务终态验收。

假设外部验收发现需求把“失败 5 次”写成“失败 15 次”。排查从 case 与业务 run 开始，先确认最终保存的候选确实错误，而不是前端显示了旧结果。再沿角色调用找到 requirement 的输入与输出，判断数字是输入时已经丢失、角色初次生成错误，还是 main 综合时改错。

如果 requirement 的结果正确、main 的结果错误，问题在综合阶段；如果模型输出正确但落库内容不同，就要检查解析和保存路径；如果候选正确但审批后状态不同，就检查快照、应用逻辑和版本。来源 ID 合法和 Pydantic 通过都不能排除这类语义错误，因此要保留角色级原始输出。

另一个例子是“页面一直显示处理中”。先查 run/job 是否真的运行中：数据库已经成功，可能是更新游标未追赶；任务仍在 running，再看租约和心跳；任务已 partial，就看缺失角色与警告；Outbox 待发送则是交付问题。这样可以把模型质量、业务状态、任务恢复和展示问题分开。

### 9.5 面试口述：约 60 秒

> Trace 的目标是让一个业务失败能追到具体模型或工具行为。项目 run 表示一次治理或执行，角色调用关联原生 Agent 与 run，工具再用 tool_call_id 定位。审批、租约和通知保留在业务记录里，通过标识关联，而不是假设一条运行事件包含所有信息。
>
> 排查时先看最终业务合同，再向前找最早出现偏差的位置。比如 5 次变成 15 次，要比较原消息、requirement 输出、main 输出、持久候选和审批结果，才能确定哪一步改错。然后用固定样本回放对应阶段，验证修复影响的是这个错误类型，而不是只让某条最终回复看起来更好。

## 10. 数字核验与简历表达

### 10.1 哪些数字目前能追到原始产物

**本节面试详细表述**

> 目前能复核的是历史 Python Polyglot 和 DABench 归档。Python 子集为双方 34/34，数据分析为 220/257 对 215/257。时间与输入下降分别从两套逐例记录汇总，所以 36%—51%、56%—70% 是两类任务范围，不是置信区间。
>
> 100 条业务 65% 到 84%、输入 52K 到 31.2K 没有找到相应冻结数据和 usage 证据。旧归档时间标识又早于简历项目周期，编码对照配置不完整，这些需要说明或重新评测。统计时用真实样本数、同口径总量和原始产物，不能靠已有机制反推收益。

| 简历数字 | 核对结果 | 使用方式 |
| --- | --- | --- |
| 100 条场景，65.0%→84.0% | 未找到对应 100 条数据、成对逐例结果及两版基线；另有文案称 200 条 | 作为待验证目标；补充数据与实验后再写成实测 |
| 平均输入 52K→31.2K | 找到机制和解释文案，未定位这组数的请求级 usage 与对照轨迹 | 先明确每请求/每任务口径，再按评测篇采集 |
| Coding 双方 100% | 归档支持 Python Polyglot 34/34 对 34/34 | 明确 Python 子集和允许修复预算，不说全部 Coding Benchmark |
| 数据分析 85.6% vs 83.7% | 归档支持 DABench 220/257 对 215/257 | 精确差值约 1.95 个百分点，净多 5 题 |
| 耗时降低 36%—51% | 由两组归档的墙钟统计约得 36.3%、51.0% | 是两类任务对照范围，不是置信区间 |
| 输入降低 56%—70% | 总输入为 1,236,109 vs 2,848,928；3,872,210 vs 13,022,389 | 约 56.6%、70.3%；含缓存输入，不直接等于费用降低 |

归档入口：[results/README.md](../evaluation/code_benchmark/results/README.md)。四份 summary 与 predictions 对应运行目录为 `20260819-195326-polyglot`、`20260817-215956-polyglot`、`20260820-153724-dabench`、`20260820-134628-dabench`。

这些归档标识为 2026 年 8 月，早于简历 2026-09—2026-11 的项目周期；文件名本身不独立证明实际执行时间，但简历应解释其与项目开发周期的关系，或在本项目冻结版本重新评测。

模型标签相同并不证明所有配置相同：编码对照旧摘要缺少完整 reasoning 配置。Codex 归档里的 `api_calls` 还可能来自 CLI turn.completed 次数，与 ReqFlow 真实模型请求数不是同一口径，不能用来证明 HTTP 调用减少。

### 10.2 必须保留的不利证据

**本节面试详细表述**

> 已有 12 条业务场景里 single 是 12/12、multi 是 9/12，这说明当前这组样本上多 Agent 没有优于单 Agent。它是架构消融结果，不能改称旧版到新版提升，也不能因为与简历预期不符就删除。
>
> 下一步应该查看那三条失败发生在角色拆分、综合、格式校验还是超时，再固定版本做针对性比较。样本只有 12 条，也不能反过来断言所有任务单 Agent 都更好。面试时保留结果并解释如何继续验证，比只说多角色一定更专业更可信。

2026-11-29 的业务结果 [live/summary.json](../evaluation/project_agent/results/20261129/live/summary.json) 是 **12 条冻结场景的 single 12/12、multi 9/12**。它是不同编排的消融，不是“旧版 65% 到新版 84%”。不能把当前新增约束倒推为当时已经获得的提升，也不能将这组结果删除后只保留简历目标。

### 10.3 面试中可以怎样解释项目

如果面试官问“这些数字具体怎么得到”，可以使用下面这段回答，而不是把简历上的几个百分比连读一遍：

> 我会把数据分成已有归档和需要补做的实验。已有编码归档是 Python Polyglot 的 34 题子集，双方都是 34/34，所以只说明在该子集和尝试预算下通过全部测试。数据分析归档是 DABench，ReqFlow 为 220/257，Codex CLI 为 215/257，净多 5 题，差约 1.95 个百分点。
>
> 时间与输入下降来自各自逐题记录的汇总：编码平均耗时约 43.69 秒对 68.60 秒，输入总量约 124 万对 285 万；数据分析平均约 12.61 秒对 25.72 秒，输入约 387 万对 1302 万。因此简历中的区间对应两类任务，不是置信区间，总输入也不直接等于费用。
>
> 这批是历史归档，我没有在本次文档整理中重新跑模型。旧编码对照的完整推理配置不齐，所以不能把所有差异直接归因为某个机制。100 条业务从 65% 到 84%、平均输入从 52K 到 31.2K，目前也没有找到足够原始记录；我已经把如何冻结样本、采集 usage、做成对比较写成评测方案，补齐后才能作为新的实测结论。

如需保留量化提升，必须补充冻结数据集、基线版本、配置、逐例输出与统计。具体方案与参考代码见 [评测设计篇](REQFLOW_AGENT_EVALUATION_DESIGN.zh-CN.md)。

### 10.4 面试官问“最难的地方”，如何给出有内容的回答

建议选一条能现场展开代码的主线，不要把“多 Agent、RAG、MCP、记忆”重新列一遍。以下是一段围绕状态一致性的表述：

> 难点在于，模型输出、人的决策和后台执行的完成时间不同，不能把它们当成一个同步动作。例如模型生成提案后，项目可能已经被别人修改；Worker 超时后，旧进程也可能恢复。所以设计里有三个提交边界：候选保存时检查来源与对象，人工批准时重新检查快照和版本，后台写入时再检查 owner 与租约。
>
> 这几个检查解决的不是同一个问题。候选校验避免把无效建议交给用户，审批版本避免旧决定覆盖新状态，租约校验避免失去执行权的进程继续提交。代价是冲突时要让用户重新整理、让任务重试，系统不会为了“看起来总能成功”而静默接受旧结果。

这段回答可以直接接到 `save_result`、`review_item` 与 `ProjectStore.connection` 的具体检查，也能解释为什么 Prompt 无法替代状态机。若个人主要贡献在上下文或 Wiki，应改选对应章节，展示自己真正能解释和验证的部分。

## 11. 源码与测试索引

下表是阅读和回归入口，不表示本次运行了这些测试，也不把受控模型用例算作真实 Agent 成功率。

| 模块 | 实现入口 | 现有测试入口及应验证的不变量 |
| --- | --- | --- |
| 多 Agent | [governance.py](../reqflow/projects/governance.py)、[runtime.py](../reqflow/subagents/runtime.py) | [test_project_governance.py](../tests/gateway/test_project_governance.py)、[test_subagent.py](../tests/agent/test_subagent.py)：顺序、职责、工具和会话隔离 |
| 逐项审批 | [approvals.py](../reqflow/projects/approvals.py) | [test_project_item_approvals.py](../tests/gateway/test_project_item_approvals.py)：未审批不生效、部分批准、重复/并发审批、版本冲突 |
| 项目上下文 | [agent_runtime.py](../reqflow/projects/agent_runtime.py) | [test_project_agent_runtime.py](../tests/gateway/test_project_agent_runtime.py)：项目隔离、重启召回、失败不 flush、换窗续接 |
| 压缩 | [compression/](../reqflow/compression) | [test_token_budget.py](../tests/compression/test_token_budget.py)、[test_new_window.py](../tests/compression/test_new_window.py)、[test_live_tool_round.py](../tests/compression/test_live_tool_round.py)：预算、尾部保留、工具配对 |
| OS Sandbox | [os_sandbox.py](../reqflow/tools/os_sandbox.py) | [test_native_sandbox.py](../tests/tools/test_native_sandbox.py)：原生文件/网络边界与进程树 |
| Worktree | [worktrees.py](../reqflow/peers/worktrees.py) | [test_worktrees.py](../tests/peers/test_worktrees.py)：路径、分支与受管目录隔离 |
| Wiki | [wiki_compiler.py](../reqflow/projects/wiki_compiler.py)、[wiki.py](../reqflow/projects/wiki.py) | [test_project_wiki_knowledge.py](../tests/gateway/test_project_wiki_knowledge.py)、[test_project_wiki_fact_notes.py](../tests/gateway/test_project_wiki_fact_notes.py)：来源、增量与人工页保护 |
| Worker | [jobs.py](../reqflow/projects/jobs.py)、[worker.py](../reqflow/projects/worker.py) | [test_project_broker_workers.py](../tests/gateway/test_project_broker_workers.py)：重复领取、过期回收、旧租约拒写与 Redis 集成 |
| Skill | [skill_upgrade.py](../reqflow/experience/skill_upgrade.py) | [test_skill_upgrade.py](../tests/skills/test_skill_upgrade.py)：准入、episode、晋升和禁用 |
| 源码修复 | [selfrepair/](../reqflow/selfrepair) | [test_pipeline.py](../tests/selfrepair/test_pipeline.py)、[test_release_executor.py](../tests/selfrepair/test_release_executor.py)：基线红、候选绿、证据失效、受控发布/回滚 |
| 外部 Benchmark | [code_benchmark/](../evaluation/code_benchmark) | [test_dabench.py](../evaluation/code_benchmark/tests/test_dabench.py)、[test_coding_agent.py](../evaluation/code_benchmark/tests/test_coding_agent.py)：判分正反例、工具白名单与任务合同 |

### 本次整理的验证范围

**本节面试详细表述**

> 本次整理验证了源码节选与当前文件的一致性，并把评测参考模块提取出来做离线检查，覆盖评分器和真实 Store、Service 的受控合同。它证明文档描述与接口能够对应，不产生新的真实模型成功率。
>
> 我会明确区分源码核验、离线机制检查和真实环境实验。飞书送达、RabbitMQ 故障恢复、各系统原生沙箱与模型 Benchmark 需要各自运行证据，本次没有用文档检查替代这些实验。

源码节选从所标文件按行提取；评测篇参考代码单独做离线校验。没有重新运行真实模型 Benchmark、真实飞书、RabbitMQ 故障实验或跨平台沙箱验证，也未改动生产代码和既有报告。

## 12. 面试串讲顺序与现场代码展示

### 12.1 一段可连续讲的项目介绍：约 3 分钟

> ReqFlow 解决的是研发讨论到需求决策，再到开发执行之间的信息断层。比如群里讨论登录限制，产品给出次数和时长，测试补充验收，后面又有修改，如果只让 Agent 回一段总结，团队仍然不知道哪些已批准、哪些待确认、代码有没有实现。所以系统围绕原始消息、候选变更、人工审批、正式状态和执行记录组织流程。
>
> 治理和执行分成两条链路。治理先做需求分析，再并行做依赖与风险，最后 main 综合。服务端掌握阶段顺序，子 Agent 有独立上下文和受限工具。输出除了验证 JSON 结构，还验证角色职责、合法来源和业务对象。候选统一由服务层持久化，角色不会各自修改正式状态。
>
> 人工审批不是只在前端放一个确认按钮。批准时后端检查管理身份、候选快照哈希和项目版本。多条候选按项批准，同一条重复请求不会重复应用，旧版本冲突会被拒绝。这样模型负责分析，人决定生效，程序执行约束。
>
> 显式代码执行复用 Runtime 的模型与工具循环。工具授权、OS 沙箱和执行预算分别限制能力、访问范围与持续消耗。仓库还提供 Worktree 隔离，源码修复流程在独立工作树生成候选并验证，普通执行当前直接使用绑定目录。
>
> 长任务有两类处理。上下文方面，完整 Session Log 与工作窗口分离，大输出外置、旧结果回收，接近预算时用续接笔记换窗。后台执行方面，SQLite 保存任务事实，RabbitMQ 分发，Worker 用租约和心跳续持有权，写事务拒绝旧 owner，避免进程恢复后覆盖新结果。
>
> 跨会话知识分成有可信等级的记忆和有来源、版本的 Wiki；自进化分成 Skill 经验积累与受控源码修复。验证时我把程序合同、模型任务质量和运行成本分开看，能用数据库终态和测试检查的就不用模型自评。真实收益以冻结任务、原始轨迹和成对统计为依据，已有结果与待补实验分别说明。

### 12.2 面试官要求看代码时，按问题选入口

**本节面试详细表述**

> 我会根据问题选一条完整但短的调用链。问多 Agent 就展示编排、角色校验和结果保存；问审批就展示身份、快照、版本和应用；问恢复就展示领取、心跳、完成 ACK 与事务旧 owner 检查。
>
> 每段先说明业务问题，再解释关键条件为什么存在，最后展示对应测试或评测断言。比如版本检查就用两人同时修改的例子，ACK 就用落库后崩溃的例子。这样面试官能把代码分支和实际行为对应起来，也能判断本人理解到哪一层。

每次先给业务问题，再展示一小段关键分支，最后说明如何验证。无需从顶层文件一路滚到最后。

| 面试官关心什么 | 建议展示顺序 | 展示时应该说清的一句话 |
| --- | --- | --- |
| 多 Agent 是否只是套壳 | [governance.py](../reqflow/projects/governance.py) → [model_output.py](../reqflow/projects/model_output.py) → [service.py](../reqflow/projects/service.py) | 阶段顺序、角色输出校验和统一保存位置分别由哪些代码承担 |
| 人工审批如何防绕过 | [approvals.py](../reqflow/projects/approvals.py) 的 `review_item` 与 `_check_item_state` | 身份、快照、版本与 before 在事务内共同决定是否应用 |
| 长任务为什么不容易忘 | [manager.py](../reqflow/compression/manager.py) → [evict.py](../reqflow/compression/evict.py) → [new_window.py](../reqflow/compression/new_window.py) | 预算决定何时处理，回收减少冗余，笔记和日志支持续接与找回 |
| 任务崩溃后怎么恢复 | [worker.py](../reqflow/projects/worker.py) → [jobs.py](../reqflow/projects/jobs.py) → [store.py](../reqflow/projects/store.py) | 先持久化再 ACK 仍可能重投，旧 owner 拒写才补上恢复后的提交边界 |
| 自动知识会不会覆盖人 | [wiki.py](../reqflow/projects/wiki.py) 的 `finish_wiki_job` | 提交时重查快照和页面版本，人工页与并发改动转更新建议 |
| 源码自改怎么证明有效 | [verifier.py](../reqflow/selfrepair/verifier.py) → [supervisor.py](../reqflow/selfrepair/supervisor.py) | 基线断言失败、候选回归通过、发布证据绑定是连续但不同的检查 |
| 指标是否可信 | [配套评测篇](REQFLOW_AGENT_EVALUATION_DESIGN.zh-CN.md) 的业务合同、配对统计与 usage 汇总 | 展示 case、最终状态和逐例记录，再解释总分如何重算 |

### 12.3 结束技术讲解时如何收束

> 这个项目的技术主线是把模型分析接入确定的业务边界：输入可以来自多人讨论，输出必须可校验；候选可以由 Agent 生成，生效由人决定；后台任务可以重试，提交必须检查当前身份。后续优化会围绕失败样本和固定评测集开展，而不是继续堆角色或工具数量。
