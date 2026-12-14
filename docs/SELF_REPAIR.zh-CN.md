# ReqFlow 源码自修复与版本化执行

源码修复由独立维护控制面完成。项目 Agent 只采集故障、保存检查点并暂停；修复模型只产生候选编辑；外部 Supervisor 负责验收后的版本发布。不会在执行中的 Python 进程内重载函数，也不会把候选补丁合入主分支。

阅读顺序：先看整体架构，再沿“故障采集 → 持久调度 → 隔离修改 → 独立验收 → 版本发布 → 检查点续跑”查阅实现。

- [一、整体架构](#一整体架构谁发现谁修改谁决定生效)
- [二、错误采集与去重](#二把运行错误转成修复任务)
- [三、持久状态与中断恢复](#三持久状态与中断恢复)
- [四、Worktree 与补丁生成](#四在独立-worktree-中生成最小补丁)
- [五、独立验收](#五独立验收如何证明补丁真的修好了)
- [六、审批、发布与回滚](#六审批发布与回滚)
- [七、检查点续跑](#七原任务如何暂停和续跑)
- [八、完整例子](#八一个可复现的完整例子)
- [九、配置与运行](#九配置与运行)
- [十、主机要求、验证与排查](#十主机要求验证与排查)
- [十一、Agent 双路径自进化与模拟评测](#十一agent-双路径自进化简历表述与模拟评测)

## 已实现的链路

```text
工具失败 Hook
  → 脱敏、分类、按运行版本和 Schema 去重
  → 至少两个不同事件键的同类失败 + 已注册的外部验收合同
  → 旧版本独立进程复现 AssertionError
  → 稳定版本 Repair Worker 提出原因假设和精确文本补丁
  → selfrepair-<故障编号>-<尝试次数> Worktree
  → 复现通过、回归通过、工具回放、任务回放、健康检查
  → 绑定 base_sha + patch_hash + source_hash + 测试集版本/内容哈希
  → 参数默认值的小范围修复按策略发布，其余等待维护者审批
  → 发布分支提交 + 独立发布 Worktree + 新进程健康检查
  → 原子切换版本记录，新任务启动新进程
  → 安全检查点续跑，异常可切回上一个版本
```

- **故障记录**：独立 SQLite 保存工具名、脱敏参数、异常、Schema、运行 Git SHA、源码指纹和逻辑检查点。重复投递不会重复计数。单次超时不会启动源码修改；重复超时也必须由可信复现合同证明存在缺陷。
- **版本准确性**：实际运行代码存在未提交修改时只记录故障，不自动修复。所有 Worktree 显式传 `link=[]`，不继承主目录默认链接的 `.env`。
- **独立修复**：Repair Worker 是稳定源码启动的新进程，没有文件或终端工具，也没有发布接口。它仅输出 `hypothesis + edits`；可信补丁应用器检查路径、唯一匹配、文件数量、补丁大小及链接逃逸，再写候选目录。
- **独立验收**：测试脚本必须位于源仓库之外，由操作者维护；候选不能靠修改仓库内的测试改变本次验收。启动失败、缺依赖、超时不算“成功复现”。测试前后均核对源码与测试指纹，修改补丁或合同后原报告失效。
- **进程与沙箱**：验证使用指定 Python 环境的 `-I -B` 新进程，单独临时目录、环境变量和状态目录，检查 `reqflow.__file__` 及已加载子模块的路径。候选、验收脚本和共享 Git 元数据均不可写；验证网络关闭，超时/取消回收进程。项目任务继续使用已有 OS 工具沙箱。
- **发布边界**：自动发布除了路径白名单，还要求 AST 差异仅涉及有界正数参数默认值，例如 `timeout` 和输出长度。函数体、Schema、权限、沙箱或审批修改均需人工审批；测试合同和外部运行中的 Verifier 不会被候选替换。
- **故障恢复**：修复任务使用领取租约、心跳和失效提交拒绝。发布先创建专用提交和发布目录，再比较并切换数据库版本记录；发布中断可重新尝试，不会破坏原候选的验证证明。旧进程继续使用旧目录，新任务使用新目录。
- **任务续跑**：按工具调用保存已完成步骤、在途步骤、原始目标和修复编号，恢复后重新核对成员权限与目录绑定。只有全部已启动步骤均为 `read_file/glob/grep` 等已知只读调用时才自动续跑；开始过写文件、命令、子任务或通知的任务保留人工检查。每次执行使用新的 attempt token，旧进程不能写入新检查点、提交旧结果或继续调用工具。

## 一、整体架构：谁发现、谁修改、谁决定生效

实现分为业务执行面、修复控制面和版本化执行进程。入口是项目的“修改项目”执行链路，不是给所有 Agent 自动授予修改框架源码的权限。

```mermaid
flowchart TD
    A[ProjectService 接收项目执行请求] --> B[ProjectExecutor]
    B --> C[ReleaseExecutor 读取 active release]
    C --> D[task_runner 新进程加载指定版本]
    D --> E[SelfRepairHooks 记录工具调用与检查点]
    E --> F[(项目数据库：任务与检查点)]
    E --> G[(维护数据库：故障与修复状态)]
    G --> H[Supervisor 独立维护进程]
    H --> I[Verifier：旧版复现]
    I --> J[稳定版本 Repair Worker：原因假设与候选编辑]
    J --> K[可信补丁应用器写入候选 Worktree]
    K --> L[Verifier：复现、回归、回放与导入检查]
    L --> M{自动发布策略 / 人工审批}
    M --> N[独立发布目录与新进程检查]
    N --> O[(原子切换 active / previous)]
    O --> C
    N --> P[安全检查点重新入队]
    P --> A
```

| 组件 | 职责 | 主要代码 |
| --- | --- | --- |
| `ProjectExecutor` | 开关、版本路由、注册故障 Hook 和执行令牌检查 | [execution.py](../reqflow/projects/execution.py) |
| `SelfRepairHooks` | 工具失败采集、脱敏、检查点、请求暂停 | [hooks.py](../reqflow/selfrepair/hooks.py) |
| `RepairStore` | 故障去重、修复状态、租约、审计和发布指针 | [store.py](../reqflow/selfrepair/store.py) |
| `RepairPipeline` | 领取任务、旧版复现、候选生成和验证 | [pipeline.py](../reqflow/selfrepair/pipeline.py) |
| `Repair Worker` | 用稳定代码运行模型，只返回结构化编辑 | [worker.py](../reqflow/selfrepair/worker.py) |
| 补丁应用器 | Worktree、路径约束、精确替换、补丁指纹、自动准入判断 | [repository.py](../reqflow/selfrepair/repository.py) |
| `Verifier` | 外部合同、基线与候选对比、验证证明及过期检查 | [verifier.py](../reqflow/selfrepair/verifier.py) |
| 验证进程 | OS 沙箱、指定源码导入、独立环境和进程回收 | [process.py](../reqflow/selfrepair/process.py)、[probe_runner.py](../reqflow/selfrepair/probe_runner.py) |
| `Supervisor` | 发布、审批、原子切换、回滚及恢复任务 | [supervisor.py](../reqflow/selfrepair/supervisor.py) |
| 版本任务进程 | 为每个任务加载 active 版本，返回完成或等待修复状态 | [executor.py](../reqflow/selfrepair/executor.py)、[task_runner.py](../reqflow/selfrepair/task_runner.py) |
| 检查点存储 | 暂停、重新入队、权限复查和旧执行隔离 | [execution_checkpoints.py](../reqflow/projects/execution_checkpoints.py) |
| 项目调度 | 捕获 `RepairPending`，调度重新入队的执行 | [service.py](../reqflow/projects/service.py)、[workspace.py](../reqflow/projects/workspace.py) |

这条修复流水线使用独立 SQLite 和外部维护进程调度；没有为自修复额外接入 RabbitMQ。业务项目已有的消息派发机制仍负责自己的任务。

### 1.1 Supervisor 是另一个 ReqFlow 智能体吗

不是。Supervisor 是 ReqFlow 实现的确定性维护程序，不是通过 Prompt 扮演主管的大模型 Agent。它会编排修复流水线，但自身不使用 LLM 判断代码是否正确或决定是否发布。

| 角色 | 是否使用模型 | 实际负责什么 |
| --- | --- | --- |
| 修复作者 `source-repair-author` | 是，默认通过现有 `configured_model()` 创建模型 | 使用稳定版本的 ReqFlow Agent，读取故障证据和限定源码，返回原因假设与候选编辑 |
| 独立 `Verifier` | 内置流程不使用 LLM 判分 | 执行操作者维护的复现、回归与回放脚本，检查导入来源及验证证明 |
| `Supervisor` | 自身不使用 LLM 作发布决策 | 核对证明、AST/路径策略与人工批准状态，创建维护提交、检查新进程、切换版本或回滚 |

因此，ReqFlow 确实复用了自己的 Agent 能力来分析和修复 ReqFlow 源码，但不是由生成补丁的同一个 Agent 自行宣布修复成功。作者是独立实例并运行稳定源码；其输出必须通过外部测试验收，超出自动采纳范围的改动还需人工批准。这里的“独立”指角色、执行进程和验收证据隔离，不要求修复作者必须使用另一家模型。

源码自进化当前也没有额外的 LLM Code Review Agent。前文 Skill 路径中的 LLM Judge 不应被理解为已经接入源码发布流程；若描述简历，可写为“由稳定版本修复 Agent 生成候选补丁，经独立测试验收与策略控制发布”。

## 二、把运行错误转成修复任务

### 2.1 在哪里接入

`ProjectExecutor.execute()` 在启用策略后先转交 `ReleaseExecutor`，由后者创建版本化任务进程。任务进程内部使用 `route_releases=False` 执行，避免不断创建子进程。

真正执行项目任务时，会创建 `SelfRepairHooks` 并传入 `agent.run(..., hooks=repair_hooks)`，同时注册 `input_guardrail()`。工具开始和结束分别进入 `on_tool_start()`、`on_tool_end()`。

`on_tool_end(..., is_error=True)` 采集的是工具错误结果及其文本，不是一个能捕获所有进程故障的全局异常拦截器。进程崩溃、验证基础设施异常另由执行器或控制面处理。

### 2.2 保存哪些证据

| 字段 | 来源与用途 |
| --- | --- |
| `tool`、`args`、`error` | 工具名称、脱敏参数和错误文本 |
| `schema` | 从运行中的 `agent.model.functions` 读取实际工具定义；缺失时保留明确的空参数定义 |
| `category` | `transient`、`arguments` 或 `implementation`，用于归类 |
| `base_sha` | 当前进程实际导入的 ReqFlow 源码目录的 Git HEAD |
| `source_hash` | Git 已跟踪的 `reqflow/` 文件内容指纹 |
| `reproducible_version` | `reqflow/` 下是否存在 Git 检测到的未提交变化 |
| `checkpoint` | 原任务目标、近期完成调用、在途调用及是否可安全恢复 |
| `has_suite` | 策略是否为该工具注册了独立验收合同 |

参数、错误、工具结果和审计事件使用递归脱敏；敏感 Schema 默认值也会脱敏，同时保留字段名称和类型，便于判断参数适配问题。

`source_identity()` 的检查范围是运行目录中的 `reqflow/` 源码。它不会把仓库中任意一份 Markdown 的未提交编辑都当成运行源码变化；初始化时仍应确认所需依赖和配置与该提交匹配。

### 2.3 两层去重和触发条件

第一层按事件键去重，防止同一个工具失败被重复投递后增加次数：

```text
event_key = execution_id : agent.run_id : agent.agent_id : tool_call_id
```

第二层把不同调用的同类故障聚合为一个修复任务：

```text
fingerprint = SHA256(
    tool + schema + base_sha + source_hash + normalized_error
)
```

其中 `normalized_error` 会归一化错误中的数字和十六进制地址，减少请求编号、耗时等动态文本带来的重复任务。调用参数保存在证据中，但不参与这一层指纹。

只有同时满足以下条件，`RepairStore.capture()` 才将状态从 `observed` 改为 `queued`：

1. 同一指纹的不同事件数量达到 `min_occurrences`，默认 2，配置也不能低于 2。
2. 运行源码可定位到可复现版本。
3. 工具已在 `policy.suites` 注册验收脚本。

这里的“两次”是两个不同事件，不要求来自两个不同业务任务。`transient` 分类也不直接证明源码有错：反复超时仍然必须通过下一阶段的旧版复现。

当关联修复进入排队、修复中或待发布状态，Hook 保存 `repair_id` 并取消当前 Agent；`ProjectExecutor` 将这次受控取消转成 `RepairPending`，`ProjectService` 随后把业务执行置为 `awaiting_repair`。

## 三、持久状态与中断恢复

### 3.1 两份数据库分别保存什么

维护状态放在仓库外的 `<state_dir>/repairs.sqlite3`：

| 表 | 保存内容 |
| --- | --- |
| `repairs` | 指纹、状态、累计故障次数、修复尝试次数、租约持有人、候选路径、验证证明和错误 |
| `observations` | 唯一事件键到修复编号的映射，保证同一事件幂等 |
| `events` | 追加式的故障、验证、发布、拒绝和回滚事件 |
| `control` | 名为 `release` 的当前发布记录，包含源码路径、Git SHA、源码指纹及上一版本 |

项目数据库继续保存 `project_executions`，另增加 `project_execution_checkpoints`；两份数据库通过 `repair_id` 和 `execution_id` 关联，不依赖内存里的任务对象恢复状态。

### 3.2 修复状态机

```text
observed → queued → repairing → verified → published → rolled_back
                         │         │
                         │         └→ pending_review → published
                         │                    └→ rejected
                         └→ failed

repairing --租约过期--> queued --再次领取--> repairing
verified / pending_review --active 基线已变化--> rejected
queued --领取次数达到上限--> failed
```

`verified` 仅表示候选通过独立验收，尚未代表运行版本已切换。`pending_review` 表示验收通过但不满足自动发布策略。

### 3.3 租约和失效提交拒绝

`RepairStore.connection()` 使用 SQLite `BEGIN IMMEDIATE` 事务。`claim()` 在一个事务中回收过期租约、检查次数并领取最早的待处理任务，分配随机 `owner`，写入 `lease_until` 并增加 `attempts`。

`RepairPipeline.lease()` 每隔 `lease_seconds / 3` 续租。续租或提交时都要求：修复仍处于 `repairing`、持有人匹配且租约尚未过期。心跳失效会取消当前流水线；旧 Worker 即使稍后完成，也不能提交结果。

当前 `max_attempts` 约束的是任务领取次数，主要服务于进程中断后的重新领取。一次模型提案或验证明确失败会进入 `failed`，不会默认在同一任务内无限生成补丁、反复尝试直到通过。

## 四、在独立 Worktree 中生成最小补丁

### 4.1 各类目录的用途

所有目录复用 [peers/worktrees.py](../reqflow/peers/worktrees.py) 的 `ensure()`，都显式指定 `base=<SHA>, link=[]`。

| Worktree 名称 | 用途 |
| --- | --- |
| `selfrepair-stable-<SHA前16位>` | 初始化时的稳定任务版本 |
| `selfrepair-base-<repair_id>` | 复现故障的原始版本 |
| `selfrepair-author-<SHA前16位>` | 执行修复模型的稳定控制面代码 |
| `selfrepair-<repair_id>-<attempts>` | 模型补丁写入、被验证的候选目录 |
| `selfrepair-publish-<repair_id>` | 复制已验证补丁并创建维护提交 |
| `selfrepair-release-<repair_id>` | 从维护提交创建的正式执行目录 |

实际分支保留现有 `wt/` 前缀。目录默认位于 `.reqflow/worktrees/`，可沿用已有 `worktree.root` 配置。

`candidate_for()` 校验候选 HEAD 等于故障证据的 `base_sha`，并要求目录干净。修复不会以“目前主分支最新代码”代替“产生错误时的运行代码”。

### 4.2 为什么修复 Worker 能绕开坏掉的工具

`RepairPipeline._author()` 从稳定控制面版本创建作者进程。输入仅包含脱敏故障证据和 `allowed_paths` 中的 Python 源码；源码上下文超过 256 KB 时要求缩小范围。

作者进程不调用文件编辑、终端或发布工具：

```python
model.tools, model.functions, model.run_tools = [], {}, False
```

模型只返回经过 `Proposal` 严格校验的 JSON，例如：

```json
{
  "hypothesis": "已确认的默认超时约定与函数默认参数不一致",
  "edits": [
    {
      "path": "reqflow/tool.py",
      "before": "def tool(timeout=1):",
      "after": "def tool(timeout=3):"
    }
  ]
}
```

这个例子来自测试仓库，用来说明协议，不是声称当前真实工具存在该缺陷。模型没有拿到发布对象，真正的文件写入由稳定控制面的 `apply_proposal()` 完成，因此可以修复候选版本的工具适配层，而不再次调用那条有故障的编辑工具。若稳定控制面自身的模型调用也不可用，本轮会记录失败。

### 4.3 补丁应用规则

补丁只能修改 Git 已跟踪、位于 `reqflow/` 且匹配 `allowed_paths` 的现有 `.py` 文件：

1. 拒绝绝对路径、`..`、反斜杠路径和指向候选目录外的符号链接。
2. 每条 `before` 必须恰好匹配一次，避免模糊替换到错误位置。
3. 限制涉及文件数和补丁字节数，默认最多 5 个文件、64,000 字节补丁。
4. 保留原文件 LF/CRLF 换行风格，保证验证与发布所核对的源码字节一致。
5. `snapshot()` 再次检查实际 diff，拒绝无修改、额外未跟踪文件、删除文件和策略外修改。

仓库内测试及外部验收脚本不在允许写入范围。Worktree 只负责目录、分支隔离，候选代码运行时的文件和网络边界由验证进程的 OS 沙箱落实。

## 五、独立验收：如何证明补丁真的修好了

### 5.1 先让旧版失败，再让新版通过

`Verifier.reproduce()` 在原始 `base_sha` 的独立目录运行 `suite.reproducer`。只有脚本实际执行并得到 `AssertionError`，才表示复现了合同违约。

| 旧版检查结果 | 处理 |
| --- | --- |
| `assertion_failed` | 允许进入候选生成 |
| `passed` | 旧版已经满足该合同，不调用修复作者 |
| `error`、启动失败、超时、缺依赖 | 基础设施或合同执行异常，不当成“已复现” |

候选生成后，`Verifier.verify()` 按以下顺序逐项检查，任意一项不通过即停止：

```text
reproducer → 每个 regression → tool_replay → task_replay → health
```

前三类业务检查都由操作者的外部脚本定义。`tool_replay` 与 `task_replay` 不会自动从错误文本推导出正确验收逻辑，也不会直接重放任意原始写命令；必须为具体工具准备可安全执行的夹具。

内置 `health` 当前验证的是 ReqFlow 包可以在新进程中导入，并检查导入来源，不等同于网关、数据库或外部服务的完整健康检查。需要的业务探活应写进外部合同。

### 5.2 如何避免测到主目录或可编辑安装

`ProbeProcess.check()` 使用策略指定的 Python，运行可信的 `probe_runner.py`：

```text
<policy.python> -I -B probe_runner.py <source_root> <script> <evidence.json> <report.json>
```

- `-I` 使用 Python 隔离模式，bootstrap 再显式将本轮 `source_root` 放到导入路径首位。
- `-B` 禁止生成字节码缓存，验证无需写候选源码目录。
- 检查 `reqflow.__file__` 以及已加载的 `reqflow.*` 模块都来自本轮目录；即使基线断言失败也检查来源。
- 独立 HOME、缓存、临时目录和项目状态目录，环境变量使用既有沙箱白名单。
- 在导入候选前禁用验证进程内的 dotenv 自动加载，防止嵌套 Worktree 向上发现主仓库 `.env`。
- 复用 OS 沙箱关闭网络、限制写入；候选源码、验收脚本及需要保护的路径只读。能力不足时拒绝启动。
- 超时或取消时回收所拥有的进程树；Windows 额外处理虚拟环境启动器派生的 Python 子进程。

作者进程需要调用模型，版本任务进程需要使用业务配置；上述独立 HOME、无网络验证环境指的是 `ProbeProcess`，不能把它理解为所有进程共用一份无网络配置。项目任务的工具执行继续受 `ProjectExecutor` 的项目 OS 沙箱限制。

### 5.3 为什么验证报告不能拿来套在另一份补丁上

成功证明包含：

```text
base_sha       原始故障版本
patch_hash     Git 二进制 diff 的 SHA256
source_hash    候选中全部已跟踪 reqflow/ 源码内容的指纹
paths          本次变更路径
suite_version  操作者指定的合同版本
suite_hash     合同配置与注册脚本内容的指纹
baseline       旧版失败报告
checks         候选各阶段报告
hypothesis     修复作者提出的原因假设
```

验证前后核对候选和合同指纹，发布前 `assert_fresh()` 再核对一次。更改候选 HEAD、补丁、源码或已注册脚本，会使旧报告失效。`suite_hash` 覆盖注册脚本本身和配置，不会递归锁定脚本导入的所有第三方依赖，因此维护环境仍需固定依赖版本。

## 六、审批、发布与回滚

### 6.1 自动发布的实际范围

`automatic_paths` 只是必要条件，不能仅凭“这个文件允许自动修”就自动采纳整个文件的任何修改。

`requires_review()` 还会用 AST 对比原版与候选，自动采纳范围限定为下列参数的有界正数默认值变化：

| 参数 | 自动准入上界 |
| --- | --- |
| `timeout`、`max_foreground_timeout` | 1800 |
| `max_output_length`、`max_result_size_chars` | 1,000,000 |

参数原值和新值都要满足相应数字条件，函数其他语义结构必须保持一致。函数体、Schema、权限、沙箱、审批等变化进入 `pending_review`；自修复、配置、项目及安全相关路径也被单独要求审批。路径根本不在 `allowed_paths` 的补丁会更早被拒绝，不能靠审批绕过写入策略。

人工 `approve` 也会重新检查验证证明、当前 active 版本和发布结果，不能跳过验收直接上线。

### 6.2 修改自身代码和让代码生效分两步

发布由 `Supervisor.publish()` 完成：

1. 校验候选证明仍有效，并确认 active 的 Git SHA 仍等于候选原始 `base_sha`；基线变化则拒绝旧补丁，要求重新复现和验证。
2. 在 `selfrepair-publish-*` 目录应用已经验证的补丁，核对 diff 和源码指纹，仅在维护分支创建提交。
3. 从该提交创建 `selfrepair-release-*` 目录，核对源码字节指纹与验证对象相同。
4. 启动新进程运行导入检查，之后再次检查源码和原证明。
5. 在一个 SQLite 事务中比较 active 是否仍等于发布开始时的版本，然后同时更新发布指针、修复状态和审计事件。
6. 记录 `previous`，对符合条件的等待任务执行恢复。

第 5 步的“比较后切换”防止两个 Supervisor 同时发布时覆盖彼此。用单独发布目录提交，是为了让“已提交但尚未切换时进程崩溃”的重试仍能使用原候选证明。

新任务每次由 `ReleaseExecutor` 读取 active，然后启动 `task_runner.py` 新进程加载新版本；已经运行的进程继续使用自己的旧目录。控制面本身保持稳定，不在本轮被替换，不使用 `importlib.reload()` 热替换执行中的函数，也不自动合并主分支。

### 6.3 什么时候回滚

- 发布前新版本检查失败：active 尚未切换，旧版继续接收任务。
- 常驻 `supervise` 检查发现 active 源码变化或导入检查失败，且存在上一版本：检查上一版本后切回。
- 版本任务子进程异常退出或没有生成协议报告：存在上一版本时触发受版本编号约束的回滚。
- 操作者执行 `rollback`：重新检查上一版本，并原子切换发布指针。

普通业务任务返回失败不必然代表版本坏了，当前不会因为任意一次业务错误就回滚。现有记录保留一个直接可回退的 `previous`；回滚只改变后续执行使用的代码版本，不自动撤销业务文件、通知或数据库副作用。

## 七、原任务如何暂停和续跑

### 7.1 逻辑检查点保存的内容

`SelfRepairHooks.checkpoint()` 保存原请求、最近 200 个完成调用、当前在途调用、运行版本、关联修复编号和恢复安全标记；每个完成调用的结果文本保留脱敏后的最多 4,000 个字符。

工具开始前就落盘 `in_flight`，结束后移除并追加到 `completed`。这样即使进程在工具执行中崩溃，也能知道某个步骤已经可能开始，避免仅凭“没有成功结果”就重复执行有副作用的操作。

业务执行状态变化为：

```text
queued → running → awaiting_repair
                     │
                     ├─ 发布成功 + 可恢复 + 权限仍有效 → queued → running
                     ├─ 修复失败 / 拒绝 / 回滚 → failed
                     └─ 不满足自动恢复条件 → 保留等待，人工检查
```

### 7.2 哪些任务可以自动恢复

`resume_tools` 默认且仅允许从 `read_file`、`glob`、`grep` 中选择。只要某个其他工具开始执行，`unsafe` 就置为真，即使它之后返回错误，也不会自动重置。

恢复前 `resume_repaired_executions()` 同时检查：

1. 任务仍为 `awaiting_repair`，关联的是本次修复。
2. 检查点标记为可恢复，恢复次数未超过 `resume_attempts`。
3. 发起者仍拥有项目执行权限。
4. 项目绑定目录与网络策略仍与原请求一致。

通过后写入新版本 SHA、增加恢复计数并重新入队；`ProjectService` 的恢复轮询发现任务后调用原执行入口。`ReleaseExecutor` 核对 active SHA 与检查点要求的版本一致，防止续跑时意外使用另一个版本。

新 Agent 收到原请求和逻辑检查点，并被要求核对现状、继续未完成任务。这是应用层上下文恢复，不是恢复 Python 调用栈、逐指令断点或确定性的步骤跳过；模型仍可能重读资料，所以自动恢复范围限定为只读。

### 7.3 如何阻止旧进程继续写结果

`begin_execution()` 每次领取生成新的 `attempt_token`。工具输入 guardrail、检查点更新、运行关联和结果提交都校验这个令牌。新一次执行开始后，旧实例不能覆盖新检查点或提交旧结果；guardrail 也会拒绝其后续工具调用。已经开始的外部副作用不会因令牌更新而自动撤销。

服务重启时，`recover_executions()` 会保留已有 `repair_id` 的等待关系；没有修复编号但具备安全只读检查点的中断任务可有限重排。其他中断任务仍以失败结束，提示检查可能已产生的文件修改。

失败、拒绝或已回滚的修复由 Supervisor 对账后结束关联等待任务，并沿用项目通知机制保留失败原因。无法安全自动恢复但补丁已发布的任务仍需人工检查，不会伪装成已完成。

## 八、一个可复现的完整例子

以下流程对应 [test_pipeline.py](../tests/selfrepair/test_pipeline.py) 和 [conftest.py](../tests/selfrepair/conftest.py) 的临时测试仓库，不会修改真实主分支：

1. 原版 `reqflow/tool.py` 定义 `tool(timeout=1)`；操作者事先确认合同要求默认值为 3，并要求 `tool(timeout=7)` 仍返回 7。
2. 两个不同工具调用产生同类故障，形成同一修复编号，相关任务暂停等待。
3. 基线进程执行 `assert tool() == 3`，得到 `AssertionError`，确认不是一次网络波动。
4. 作者提出将 `timeout=1` 改为 `timeout=3`；补丁应用器只修改候选目录。
5. 候选进程通过默认值复现合同、显式参数回归、工具与任务回放以及导入检查。
6. 若路径匹配 `automatic_paths`，该有界数字默认值修改可自动发布；否则等待 `approve`。
7. Supervisor 发布维护提交并切换 active；新任务在新进程导入候选版本。
8. 符合只读恢复条件的原任务重新入队；若已开始过写文件或命令执行，则保留人工检查。

“默认值为 3”必须来自已经确认的产品约定或回归合同，不能仅由修复模型自己提出，再由同一个模型宣布通过。

## 九、配置与运行

功能默认关闭。先把要运行的源码版本提交到自己的版本库，再配置维护进程；不应为了启用该功能而自动提交当前目录内其他尚未检查的改动。

建立仓库外的维护目录，例如 `D:/reqflow-maintenance`，其中存放策略与操作者控制的合同脚本。`python` 必须指向已安装 ReqFlow 运行和测试依赖的独立 Python 环境；每次检查使用该环境的新进程，不会临时安装依赖。`project_database` 必须与网关当前使用的项目数据库完全一致。

策略文件结构：

```json
{
  "repository": "D:/github/Reqflow",
  "state_dir": "D:/reqflow-maintenance/state",
  "python": "D:/github/Reqflow/.venv/Scripts/python.exe",
  "project_database": "D:/reqflow-data/projects.sqlite3",
  "allowed_paths": ["reqflow/tools/builtin/execute_tool.py"],
  "automatic_paths": ["reqflow/tools/builtin/execute_tool.py"],
  "min_occurrences": 2,
  "max_attempts": 2,
  "lease_seconds": 1800,
  "resume_attempts": 1,
  "resume_tools": ["read_file", "glob", "grep"],
  "suites": {
    "execute": {
      "version": "execute-contract-v1",
      "reproducer": "D:/reqflow-maintenance/contracts/reproduce.py",
      "regressions": ["D:/reqflow-maintenance/contracts/regression.py"],
      "tool_replay": "D:/reqflow-maintenance/contracts/tool_replay.py",
      "task_replay": "D:/reqflow-maintenance/contracts/task_replay.py",
      "replay": "read_only",
      "timeout": 180
    }
  }
}
```

合同不是模型自行声称的预期答案。每个脚本实现 `check(evidence)`，通过实际断言后返回 `True`。`AssertionError` 才代表合同不满足；其他异常代表检查基础设施异常。先注册已确认的工具/业务合同；未注册的错误只归档，不能自动发布猜测性修复。

例如，复现合同可检查指定工具的默认值是否符合已经确定的超时约定，而回归合同检查显式传参、Schema、目录权限与异常传播。当前版本已经符合约定时，旧版复现会通过，因此该事件会被拒绝进入修复。真实故障可能应调整已有配置而非改源码，应在合同中表达正确语义。

若要复用 pytest，外部脚本可封装：

```python
def check(evidence):
    import pytest

    code = pytest.main([
        "D:/reqflow-maintenance/contracts/test_execute_contract.py",
        "-q", "-p", "no:cacheprovider", "-o", "addopts=",
    ])
    if code not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        raise RuntimeError(f"pytest did not complete normally: {code}")
    assert code == pytest.ExitCode.OK, "execute contract failed"
    return True
```

`tool_replay` 与 `task_replay` 必须在隔离数据上复现原始场景。`replay` 明确声明脚本仅只读，或副作用有外部幂等保护；该声明不会把任意原始写命令变成可安全重放。脱敏后无法还原的敏感参数需要由合同自身提供测试夹具，不会把原密钥交给候选。

在现有 `config.yaml` 的 `settings` 区启用：

```yaml
settings:
  self_repair:
    enabled: true
    policy_file: D:/reqflow-maintenance/policy.json
```

维护入口：

```powershell
# 首次创建稳定版本目录并检查子进程
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json init

# 常驻独立控制面；启用上述配置后重启项目网关
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json supervise

# 单轮处理、查看证据、人工批准或拒绝、回滚
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json once
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json list
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json show <repair_id>
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json approve <repair_id>
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json reject <repair_id>
.\.venv\Scripts\python.exe -m reqflow.selfrepair --policy D:/reqflow-maintenance/policy.json rollback
```

工作树分支均保留 `wt/` 前缀。发布只在维护分支创建提交；主目录、主分支和运行中的旧 Worker 不会被覆盖。已失败或被拒绝的修复会终止等待它的任务并保留错误，不无限挂起。

## 十、主机要求、验证与排查

### 10.1 主机条件

Linux 需要已有的 bubblewrap/libseccomp，macOS 使用 Seatbelt，Windows 使用受限 Token/ACL，并需 WFP 权限执行无网络验证。缺少这些能力时验证拒绝启动，不降级成宿主机裸执行。当前 Windows 主机实测缺少 WFP 过滤器权限，需要提供具备相应权限的既有 broker/运行账户后才能启用完整的生产验证。

`tests/selfrepair` 覆盖临时真实 Git 仓库、独立 Python 进程、旧版失败/新版通过、回归阻断、报告过期、审批、发布、回滚、租约、权限撤销、检查点和旧执行隔离。确定性修复作者用于验证控制面，不将其冒充为真实模型修复成功率；原生沙箱另有文件写入拒绝和缺失 WFP 时拒绝执行的检查。

### 10.2 如何复核实现

在 ReqFlow 仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/selfrepair -q --tb=short -o addopts= -o log_cli=false
```

| 测试文件 | 关键验收点 |
| --- | --- |
| [test_pipeline.py](../tests/selfrepair/test_pipeline.py) | 脱敏、去重、租约、版本固定、不链接 `.env`、路径拒绝、AST 准入 |
| 同上 | 旧版失败/新版通过、旧版已通过时不调用作者、导入异常不算复现、回归阻断 |
| 同上 | 补丁/合同变化使证明失效、发布中断恢复、active 基线变化拒绝旧补丁、人工审批、回滚 |
| 同上 | dotenv 禁用、模块来源混用拒绝、原生沙箱文件写入拒绝及缺少网络隔离权限时拒绝执行 |
| [test_checkpoints.py](../tests/selfrepair/test_checkpoints.py) | 暂停与恢复、只读约束、权限撤销、重启恢复、旧令牌隔离、失败通知 |
| [test_release_executor.py](../tests/selfrepair/test_release_executor.py) | 真实新 Python 进程加载选定版本，执行只读工具，连续失败后返回等待修复状态 |

实现阶段已执行的自修复测试结果为 **37 passed**。这些测试使用临时真实 Git 仓库；部分控制面测试通过 `process_transport` 仅替换 OS 沙箱命令包装，仍创建真实 Python 子进程；内核沙箱另有独立检查。模型输出采用确定性作者或 Provider 替身，验证的是流程和约束，尚未测量真实模型自动修复的成功率。

### 10.3 常见状态怎么排查

| 现象 | 先检查什么 |
| --- | --- |
| 故障一直停留在 `observed` | 不同事件数是否达到阈值，工具名是否注册 suite，运行 `reqflow/` 源码是否有未提交变化 |
| 复现阶段直接 `failed` | 外部合同是否真的在旧版产生断言失败；缺依赖、导入失败和超时不能当成缺陷复现 |
| 验证进程无法启动 | Python 路径、运行依赖、OS 沙箱能力和 Windows WFP 权限 |
| 候选通过但停在 `pending_review` | 是否不在自动路径、改动了函数体或触及需要审批的路径；执行 `show` 查看证据，再决定 `approve` 或 `reject` |
| 发布提示证明已过期 | 候选、合同或基线是否变化；需要重新生成有效证明，不能继续使用旧报告 |
| 发布成功但原任务仍等待 | 是否开始过非只读工具、恢复次数是否用尽、成员权限/目录/网络策略是否变化 |
| 任务已重新入队但没有执行 | 项目网关是否已按配置重启，恢复轮询是否运行，策略绑定的项目数据库是否正确 |
| 修复被拒绝但任务尚未结束 | 常驻 Supervisor 是否仍在运行；失败任务由 `tick()` 对账并结束等待 |

本文件的配置路径是部署示例；策略文件和可信业务合同需要由维护者准备。文档编辑本身不会启动 Supervisor、创建真实发布提交或启用生产自修复。

## 十一、Agent 双路径自进化：简历表述与模拟评测

以下数字为模拟指标，100 例数据集是建议构建的评测口径，与前文已执行的 37 项工程测试分开记录。

### 11.1 两条自进化路径的统一表述

**Agent 自进化：** 构建“经验驱动 Skill 演化、故障驱动源码改进”的双路径自进化机制：

1. **Skill 自进化：** 基于用户纠正、工具失败与成功恢复轨迹提取候选经验，经证据校验与 LLM Judge 评估生成候选 Skill，通过 Shadow 试运行、周期性效果评估、版本晋升及失败回滚，将执行经验持续沉淀为可复用能力。
2. **Git Worktree 源码自进化：** 将可复现工具故障转化为源码修复任务，在独立 Worktree 中从运行版本生成最小补丁，通过独立 Verifier 完成“旧版失败、新版通过”的对照验收、回归测试与任务回放，由 Supervisor 受控发布新版本，结合安全检查点续跑与异常回滚，持续改进框架实现。

Skill 路径更新经验与操作方法，Git Worktree 路径更新 ReqFlow 源码和任务运行版本；两条路径均通过证据、验证与版本回退控制采纳。下文保留源码自进化路径的数据集设计及模拟结果：自建 100 例工具故障注入集，有效修复率 **86.0%（86/100，模拟值）**。

### 11.2 测什么数据集

建议针对 ReqFlow 工具适配层建立固定版本的故障注入集：每个样例在独立仓库中注入一个缺陷，提供能触发工具失败的输入，并由操作者预先编写复现、相关回归、工具回放与任务回放合同。

| 样例类型 | 模拟样例数 | 典型缺陷 |
| --- | --- | --- |
| 默认值与超时边界 | 40 | 默认超时过短、输出预算与既定合同不一致 |
| 参数及 Schema 适配 | 30 | 参数名称映射错误、可选字段处理错误、类型转换不符合工具合同 |
| 结果解析与截断边界 | 20 | 结构化结果解析失败、截断位置破坏输出结构 |
| 异常与错误结果转换 | 10 | 工具异常映射错误、失败结果处理不符合既定合同 |
| 合计 | **100** | 每例都要求在基线版本得到确定性复现 |

每个样例固定 `case_id`、`base_sha`、故障输入、允许修改路径、合同版本及参考预期，防止运行中改变标准。模型能够读取故障证据和允许的源码；参考预期和评测脚本由独立验证侧维护。

参数/Schema 适配及异常处理可能涉及函数体变化，验收通过后仍须按现有审批策略处理。下述有效修复率统计候选是否真正修复问题，不把“生成补丁”“获得人工批准”和“成功发布”混为一个指标。

### 11.3 模拟结果与计算方法

为比较口径清晰，每例只允许一次模型提案，不通过验证的补丁按失败计入；不使用 `max_attempts` 冒充自动多轮修补能力。

| 指标 | 模拟结果 | 计算口径 |
| --- | --- | --- |
| 有效修复率 | **86.0%（86/100）** | 在旧版确定性失败的前提下，候选通过复现、全部相关回归、工具回放、任务回放和导入检查的比例 |
| 未通过验收 | **14/100** | 未生成合法补丁、未修复原故障、引入回归或回放失败，均保留在分母中 |

该口径衡量的是“候选补丁经独立验收后确实有效”的比例；生产发布率、真实任务续跑成功率和线上故障率应作为独立指标统计。

### 11.4 这 100 例具体可以是什么故障

这里应注入的是“合法调用暴露出的框架缺陷”：文件确实存在、参数符合工具声明，但适配代码仍然失败。以下是建议的故障模板与样例分配，不表示当前 ReqFlow 已存在这些问题。

| 模板 | 类别 | 建议样例数 | 人为注入的缺陷 | 触发输入与故障表现 | 正确修复应满足 |
| --- | --- | --- | --- | --- | --- |
| T01 | 默认值与超时 | 12 | 将默认执行超时改为不符合合同的过小值 | 未指定超时的本地夹具命令被提前终止，返回超时错误 | 恢复约定默认值；显式短超时仍然有效 |
| T02 | 默认值与超时 | 10 | 将秒错误地换算成毫秒后传给等待函数 | `timeout=2` 实际只等 0.002 秒，合法短任务超时 | 使用正确单位，同时保留真实超时终止能力 |
| T03 | 默认值与超时 | 10 | 无条件用默认值覆盖调用者传入的超时 | 用户给出足够超时仍被旧默认值提前终止 | 显式参数优先，省略参数时使用约定默认值 |
| T04 | 默认值与输出边界 | 8 | 错设工具内部流读取上限，并破坏长行分段处理 | `grep` 匹配合法长文本行，读取结果时出现 `LimitOverrunError` | 有界分段读取；保持输出上限，不靠无限放大缓冲区通过 |
| P01 | 参数与 Schema | 10 | Schema 声明 `file_path`，适配层却向底层函数传 `path` | 合法 `read_file(file_path=...)` 报 `unexpected keyword argument 'path'` | 正确映射参数，保持对外 Schema 与底层签名一致 |
| P02 | 参数与 Schema | 10 | 将可选 `timeout=None` 直接送入 `int()` | 省略可选超时后出现 `TypeError` | 在合同允许空值时正确取默认值；非法类型仍应拒绝 |
| P03 | 参数与 Schema | 10 | 忽略工具接收到的工作目录，使用了错误根目录 | 文件存在于绑定项目，`read_file` 却报 `FileNotFoundError` | 以已授权目录正确解析相对路径，不扩大目录访问范围 |
| R01 | 结果解析与截断 | 10 | 将分块收到的 UTF-8 字节逐块严格解码 | 中文工具输出在多字节字符中间分块，产生 `UnicodeDecodeError` | 正确处理跨块字符，同时保留大小限制 |
| R02 | 结果解析与截断 | 10 | 大输出外置后，把回读路径拼到错误目录 | `execute` 返回外置路径，随后 `read_file` 回读时报文件不存在 | 返回真实、受授权的回读入口；小输出路径不受影响 |
| E01 | 异常与错误转换 | 5 | 将搜索工具约定的“无匹配”退出码误判为执行异常 | 在有效目录搜索不存在的字符串，被报告为工具失败 | 按该工具合同返回空结果；非法正则等真正错误仍失败 |
| E02 | 异常与错误转换 | 5 | 错误适配器假设 `stderr` 永远为字节串 | 模拟后端返回 `stderr=None` 时调用 `.decode()`，产生 `AttributeError` | 按既定后端合同处理无错误输出，保留真正失败的退出码与原因 |
| 合计 | 40 + 30 + 20 + 10 | **100** | 每例仅注入一个已知缺陷 | 基线必须能确定性复现 | 候选同时满足复现和回归合同 |

同一模板可使用不同文本编码、中文/含空格路径、边界长度、同步/异步适配器等夹具构造多个变体。应同时报告“100 个故障场景、11 类模板”，不能把更换输入得到的 100 个变体写成 100 个独立根因。超时场景优先用可控等待器和虚拟时钟验证单位及优先级，另保留少量真实子进程回放，减少机器负载导致的抖动。

当前 `execute` 和文件类工具的代码入口分别是 [execute_tool.py](../reqflow/tools/builtin/execute_tool.py) 与 [file_tool.py](../reqflow/tools/builtin/file_tool.py)。扩展故障注入时，修改的是临时基线仓库中的适配代码，不能把故障注入到日常开发目录。

### 11.5 一条样例的元数据示范

下面是建议的评测样例描述，不是当前 `RepairPolicy` 的新增字段或已经实现的数据集加载接口：

```json
{
  "case_id": "P01-001",
  "template": "schema_argument_mapping",
  "tool": "read_file",
  "base_sha": "<包含注入缺陷的临时仓库提交SHA>",
  "input": {"file_path": "sample.txt"},
  "fixture_files": {"sample.txt": "VALUE = 42\n"},
  "mutation": "适配层将底层参数 file_path 错写为 path",
  "expected_failure": "TypeError: unexpected keyword argument 'path'",
  "allowed_paths": ["reqflow/repair_demo.py"],
  "suite_version": "mapping-contract-v1",
  "expected_behavior": "返回 sample.txt 的完整正文",
  "regression_requirements": ["空文件", "中文文件名", "不存在文件仍报错"],
  "proposal_budget": 1
}
```

其中 `expected_behavior` 与回归合同属于验证侧元数据，不直接作为额外答案交给修复作者；作者读取运行故障和允许修改的源码。`allowed_paths` 与 suite 需要映射到每例实际使用的策略，默认只允许修改执行工具的策略不会自动允许修改此演示文件。

### 11.6 以参数映射错误演示“旧版失败、新版通过”

在临时测试仓库的 `reqflow/repair_demo.py` 中放入下面的最小缺陷适配器。它仅用于演示，不是当前内置 `read_file` 的实现：

```python
from pathlib import Path


def _read_text(file_path):
    return Path(file_path).read_text(encoding="utf-8")


def read_file(file_path):
    return _read_text(path=file_path)  # 注入的参数映射缺陷
```

合法输入是一个已经创建的文本文件路径，但该调用仍会抛出 `TypeError`。候选补丁应把最后一行改为 `return _read_text(file_path=file_path)`。

仓库外的复现脚本可以写成：

```python
from pathlib import Path
from tempfile import TemporaryDirectory


def check(evidence):
    from reqflow.repair_demo import read_file

    with TemporaryDirectory() as directory:
        sample = Path(directory) / "sample.txt"
        sample.write_text("VALUE = 42\n", encoding="utf-8")
        try:
            actual = read_file(str(sample))
        except TypeError as exc:
            if "unexpected keyword argument 'path'" not in str(exc):
                raise
            raise AssertionError("合法 file_path 未被正确映射") from exc
        assert actual == "VALUE = 42\n", "返回正文不符合文件内容"
    return True
```

这里专门将预期的参数映射异常转成断言失败：当前 Verifier 要求旧版得到 `assertion_failed`，不能把任意 `TypeError` 都当作成功复现。其他异常继续向外传播，避免将测试夹具本身出错算成工具缺陷。

验证流程是：旧版在该脚本上断言失败 → Worktree 中生成参数修复 → 新版同一脚本通过 → 空文件、中文文件名、缺失文件等独立回归通过 → 安全工具/任务回放通过，最后才计作有效修复。完整的 Hook 路径还需把该适配器注册为工具、制造两个不同事件键的失败，并注册对应 suite；上述片段本身只演示适配器与复现合同。

### 11.7 哪些错误不该归入源码修复成功率

用户真的传错参数、文件确实不存在、网络偶发超时、外部服务限流，以及符合策略的越权拒绝，都不能仅凭报错就认定框架有缺陷。它们可以作为“应拒绝修复”的独立负例集；不能把取消校验、忽略错误或放宽权限当成修复成功。

另需区分“工具明确报错”和“返回成功但结果错误”：现有 Hook 只会从 `is_error=True` 的结束事件采集故障。后者可以放入 Verifier 回归，但要从运行中主动触发自修复，还需独立质量检查将合同违约明确上报。上表 R02 以随后回读真实失败作为触发事件，不把返回路径错误却尚未回读的情况冒充为已捕获故障。
