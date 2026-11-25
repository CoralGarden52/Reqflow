# Waku 源码调研与 Reqflow 原生能力接入建议

> 调研日期：2026-11-25。本文是代码调研与后续设计建议，不代表相关运行能力已在 Reqflow 中交付。
>
> 本轮只新增本文并在 PRD 中增加入口，没有移植 Waku 运行代码，没有改变飞书触发、审批或沙箱策略。

## 1. 是否真实在线学习了

本轮同时阅读了本地 `D:\github\waku-agent` 和 Reqflow 的实际代码，并在线核对了 Waku 官方仓库：

- 上游：`https://github.com/ShenSeanChen/waku-agent.git`。
- 本地 HEAD：`ed699bd535bce72c24fce6ebf5df5f2e76d63187`。
- 通过 `git ls-remote origin HEAD refs/heads/main` 得到的远端 HEAD、main 与本地 HEAD 相同。
- 另从 GitHub raw 下载这个固定提交的 `waku/graph/engine.py`，统一换行后与本地文件内容一致。

这说明本轮进行了在线版本核实和源码阅读；不表示模型权重发生更新，也不表示后台会持续跟踪上游。将结论保存在项目文档里，后续实现时才能继续复用和核验。

阅读范围包括：`docs/status.md`、`docs/architecture.md`、图执行设计、`graph/engine.py`、`graph/nodes.py`、triage 工作流、always-on 的事件/运行/审批/发件箱/分发实现，以及记忆检索、记忆筛选、归纳与相应测试代码。没有把整仓所有功能视为已经验收。

## 2. 核心判断

最有价值的借鉴是：**让已有 Agent 在持久事件、明确流程和有来源的记忆之上工作。** Reqflow 已经有子 Agent、跨会话消息、Workflow、记忆召回和定时任务，无需再引入一套多 Agent runtime。

Waku 的 Graph 是执行结构：函数、单次模型调用和完整 Agent loop 可以成为节点。它不等于跨会话通信系统，也不是持久化分布式任务调度器。

当前 Reqflow 的项目治理路径仍然是 `GovernanceRunner` 调用四种无工具模型角色。需求分析之后并行分析依赖和风险，再交给主角色汇总；它尚未接入原生 `SubagentRegistry` 和 peers。基础能力存在与项目业务已接线需要分别看待。

## 3. 可以借鉴的十项机制

优先级表示建议实现顺序，不表示本轮已经实现。

| 优先级 | Waku 概念与实际位置 | Reqflow 已有基础 | 在 Reqflow 中怎么用 |
|---|---|---|---|
| P0 | 事件先落盘：`alwayson/events.py` 的唯一来源 ID、claim、状态与启动恢复 | `projects/store.py` 已有 Inbox 唯一消息键、runs、cutoff 与项目级分析锁 | 保留现有 Inbox；将显式整理、审批结果、子任务结果、定时触发统一为项目事件。普通飞书消息仍只入库，不能因引入事件机制而自动调用模型 |
| P0 | 图结构与显式路由：`graph/engine.py`、`graph/workflows/triage.py`，依赖满足后执行，分支汇合后继续 | `orchestration/workflow.py` 的 async Workflow；治理流程已有 `asyncio.gather` | 在原有异步编排上表达“需求→依赖/风险并行→综合”，把需要证据的节点交给原生子 Agent；是否需要额外专项分析由代码验证后的结构化字段决定 |
| P0 | 节点按复杂度分级：`graph/nodes.py` 的 `tool_node`、`llm_node`、`agent_node` | 现有无工具治理角色和可用工具的原生子 Agent 两种基础均存在 | 身份、来源校验用函数；纯文本归纳用单次模型；代码依赖调查等需要多步工具操作的工作才派子 Agent。无需每个步骤都运行完整 Agent |
| P0 | 并行输出冲突检测、有限循环：`GraphStateCollision`、`Node.max_visits`、`max_steps` | 子 Agent 已有深度/并发限制；项目提案有结构化校验 | 子任务分别写 `requirement_analysis`、`dependency_analysis`、`risk_analysis`；汇总节点统一合并，不让并行 Agent 直接改正式项目状态。补充项目级总任务数、时间、费用与重试预算，不能只依赖某一次 spawn 的并发限制 |
| P0 | 审批时挂起工作、收到事件后继续：`alwayson/runs.py`、`approvals.py` 保存待批调用与参数 hash | `ProjectStore.review()` 已校验成员角色、快照 hash 和版本，并事务应用正式状态 | 保留现有审批入口；审批后产生可恢复的执行任务。执行前再次校验版本、目录、操作范围和授权，不将 Waku 的个人 owner 审批模型直接套给多人项目 |
| P0 | 发件箱与失败重试：`alwayson/outbox.py`、`dispatcher.py` 的幂等键、退避、dead 状态 | `ProjectService._reply()` 当前直接发送，再记录发送结果；已有手动 resend | 将群回复、审批提醒和任务通知先写项目 Outbox，再异步发送；避免“分析成功但进程退出导致通知丢失”。Reqflow 应让业务结果与待发送记录在同一事务提交，这是接入建议，不能当成 Waku 已提供的端到端事务保证 |
| P1 | 语义、情节、过程三类记忆：`memory/semantic/`、`episodic/`、`procedural/` | `WorkingMemory`、Workspace 记忆/候选、`memory/recall.py`、项目 discussion_memory 和正式状态/history | 按业务权威性适配：已审批需求/依赖/风险是正式事实；消息与运行/审批历史是可追溯事件；经验证的分析步骤作为技能。讨论摘要和候选记忆不得冒充已审批事实，也不能跨项目召回其他项目资料 |
| P1 | 检索门、候选筛选与批量归纳：`retrieval_gate.py`、`slot_gate.py`、`consolidation.py` | 原生召回已有模型筛选和失败熔断；项目已按游标增量整理并分批保留完整消息来源 | 优先检索当前项目和对象相关证据，保留消息 ID、提出人、时间、状态和覆盖范围；只处理新增讨论。门控失败只影响检索质量或延迟，不能放开权限/审批；不能照搬 Waku 默认放行候选记忆的策略来写正式状态 |
| P1 | 定时器也是事件，等待事项可以查询/取消：`alwayson/timers.py`、`waiting.py` | `reqflow/cron/` 已有 jobs、scheduler 与运行协议 | 复用原生 cron，增加 project_id、任务 ID、时区和稳定触发键。到期风险复核、依赖跟进和审批提醒生成事件，不直接修改状态；提醒范围与频率由项目策略控制 |
| P1 | 实际拓扑和统一 trace 驱动可视化，确定性 eval 与模型质量 eval 分层 | `Graph.describe()`、节点事件、`ops/tracing.py`、`ops/release_gate.py` 是 Waku 参考；Reqflow 已有 agent_calls、运行 trace 和原生子 Agent 事件 | 关联项目 run、节点、原生子 Agent run 和跨会话任务 ID，显示真实任务树、等待原因与费用。确定性测试负责来源/权限/幂等/恢复；抽取和归纳质量另做标注样例评估，避免把“模型说得好”当业务正确 |

## 4. 与 Reqflow 子 Agent、跨会话通信如何结合

### 4.1 推荐的运行关系

```text
飞书多人消息
  → 现有 Project Inbox（原文、成员、时间、消息 ID，去重）
  → 成员显式 @Reqflow 或 /reqflow
  → Project Run（固定消息 cutoff、正式状态版本）
  → 原生 Workflow / 项目治理编排
      → 需求领域 Agent
          → 必要时派发专项证据 Worker
      → 依赖领域 Agent ─┐
          → 专项 Worker │ 并行，使用各自结果槽
      → 风险领域 Agent ─┘
          → 专项 Worker
      → 主 Agent 校验来源、冲突与不确定性
  → ChangeSet + 待审批状态
  → Owner / Manager 审批
  → 正式状态事务更新 + 后续任务/通知入队
  → 如有获批实施任务，在限定目录与沙箱中执行
  → 结果、差异与证据回传，必要时发起新提案
```

这是建议接入关系；当前四角色模型分析已经存在，领域 Agent 的工具化和上述后续实施链路尚未按此图接通。

### 4.2 子 Agent 直接复用，补齐业务适配

- 使用原生 `SubagentRegistry.spawn()` / `BuiltinTaskTool`，复用模型隔离、工具筛选、超时、运行事件和用量记录。
- 领域 Agent 如需继续派发，显式启用 `can_spawn_subagents` 并允许 `task`；叶子 Worker 禁止再派发。遵守当前最大深度 2，并额外控制整个项目运行的总预算。
- 当前内置 `code`、`explore`、`research` 是只读配置；需要写文件的实施 Worker 应另行定义和授权。
- 子 Agent 的结果只是分析材料；不能调用项目正式状态审批或把其输出当审批结果。
- 提供按项目限定的只读证据接口。不要将全局个人工具或所有项目文件直接交给治理 Agent。
- 子 Agent 的进程内 registry 不能替代持久任务表。记录 `project_run_id`、`parent_task_id`、`native_run_id`、输入摘要/版本、尝试次数、状态与结果引用；重启恢复由项目任务层负责。

### 4.3 跨会话通信作为输送通道

原生 peers 的 `queue`/`steer` 可以让其他会话参与专项调查，但“消息排队成功”不代表目标已读取、开始或完成工作。并非所有 idle 会话都会主动唤醒，子 Agent 也不会自动成为 peer。

建议在现有 peers 之上增加项目任务协议，而不是重写 peers：

1. 只向项目允许的会话派发任务；发送前校验成员、项目与目标绑定。
2. 持久化 `task_id`、`correlation_id`、项目 ID、资料引用、到期时间和幂等键。
3. 分别记录派发、接收确认、执行、结果和失败；未接收/超时可重试，不能把 queued 直接标为完成。
4. 结果先回到任务层和主 Agent，经来源/项目/版本校验后成为候选分析材料。

### 4.4 沙箱与审批继承必须单独验证

保留已确定的 Windows ACL + 受限 Token 方案，以及 Linux/macOS 各自的系统隔离实现。Waku 的节点工具范围设计只能补充任务最小权限，不能替代操作系统沙箱。

Reqflow 当前原生子 Agent 构建没有显式完整继承父级 `approve` / `sandbox_config`；独立进程 delegate 也不能假设继承父级沙箱和网络配置。接入可执行 Worker 前必须明确传递并测试这些约束。领域角色的派发权限不等于文件写入授权。

## 5. “实时学习”在产品里应该具体指什么

需要分开三个时间点：

| 行为 | 当前情况 | 建议约束 |
|---|---|---|
| 实时接收讨论 | 已有飞书消息入 Inbox；实际部署受平台订阅权限与连接状态影响 | 保留全量可收到的消息、去重和身份来源；不承诺平台未投递的消息也能收到 |
| 实时显示和按需理解讨论 | 已有显式整理与候选提案；完整原生任务树尚需接线 | 普通消息可刷新列表；只有显式触发或获准的项目定时任务才调模型，不默认每条群聊都做推理 |
| 形成可供后续使用的项目知识 | 已有讨论摘要和审批后的正式状态 | 摘要是非权威上下文；模型抽取是候选；只有授权审批后的变更才成为正式需求、依赖、风险等事实 |

例如成员甲提出“首版支持导出”，成员乙说“客户验收需要 CSV”，成员丙说“导出依赖权限接口”：整理应把三条来源关联为候选需求、验收条件和依赖，并标明未确认事项。后续成员把时间或格式改掉时，应提出变更及冲突，不能静默覆盖之前已审批的事实。

因此，这里的学习是“持续积累可追溯的项目材料，并在审批规则下更新知识”，不涉及在线训练模型权重。

## 6. 不应照搬或夸大的地方

- Waku 的 `run_graph()` 在进程内执行，并行使用 `ThreadPoolExecutor`；Reqflow 是 async-first，应借鉴依赖、汇合和事件协议，不直接复制同步线程引擎。
- Waku 的 Graph 没有因此具备跨进程节点 checkpoint/resume；它的事件启动恢复主要是重放，不能叫作恰好一次执行。Reqflow 也需要区分会话持久化、任务持久化与执行断点。
- Waku Outbox 的唯一幂等键防止重复建行，但平台已收到消息、数据库尚未标记发送时仍存在重复窗口。不能承诺群消息恰好送达一次；需要结合平台支持的幂等能力设计。
- `docs/agent-graphs-design.md` 中的 content workflow、通用 human node 等设想，不能当成当前 `nodes.py` 已实现的能力。
- Waku 的部分 Slack/GitHub/审批路径在其状态文档中仍注明只有模拟验证，Windows 没有 CI；这不是 Reqflow 三平台沙箱或真实飞书联调的验收证据。
- `docs/status.md` 与其他文档可能存在历史表述不一致；机制判断以固定提交的生产代码为准，验收范围以明确记录为准，不由 README 的目标描述推导。
- 若后续实际复用代码，应按具体文件核对许可；`hosted/` 与核心目录的许可不同，图示也有单独的许可说明。本文只总结机制，没有复制上游引擎或图示。

## 7. 建议实施与验收顺序

1. **可靠交付**：在现有项目库上补 Outbox，业务结果与发送记录原子提交；验证进程重启、失败退避、手动重发及重复回调不重复建任务。
2. **原生 Agent 接线**：保持现有 Proposal 契约，将确需工具的领域调查接入原生子 Agent；验证成员来源、只读工具、项目隔离、取消与总预算。
3. **持久任务和审批继续执行**：把跨会话 ACK/结果、审批事件和实施 Worker 接到同一任务状态机；对有副作用步骤验证重试和幂等，不能重放未经批准的操作。
4. **项目记忆与定时跟进**：复用原生 recall/cron，补项目作用域、来源和时区；验证未审批内容不会成为正式事实。
5. **实时任务树与质量评估**：用实际拓扑和事件展示进度，补恢复/路由/来源等确定性测试，再评估模型抽取质量。

本轮是只读代码调研与文档沉淀，没有运行 Waku 全量 eval，也没有进行真实飞书租户联调或宣称新增运行能力已通过验收。
