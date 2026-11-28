# 跨项目通信、原生治理与持久投递

实现日期：2026-11-25。工作目录：`D:\github\Reqflow`。

2026-11-26 更新：已增加 [ReqFlow 独立站内群](NATIVE_GROUP_CHAT.zh-CN.md)。两个渠道复用持久化与治理实现，但不共享消息、记忆、提案或正式状态；整理与通知仅回各自群。跨项目连接仅允许同渠道双方授权。数据库为 v4，旧跨渠道连接已撤销，旧混合会话只读归档。

## 1. 已实现的闭环

```text
飞书多人成员消息
  → 原 Inbox 去重落库，保留成员和消息来源
  → 成员显式整理 / Web 整理请求 + project_events
  → Project Run（固定 cutoff、项目正式版本、已接收的跨项目进度）
      → 原生 requirement Agent
      → 原生 dependency Agent ─┐ 独立上下文、独立 JSON 输出
        原生 risk Agent ──────┘ 并行，等待两者结束
      → 原生 main Agent 综合
  → 同事务：结果 + ChangeSet + 讨论记忆 + 完成事件 + 回复 Outbox + 进度快照
  → Owner/Manager 审批
  → 同事务：审批 + 正式状态/历史 + 审批事件 + 通知 Outbox + 新进度快照

项目 A 管理员申请 → 项目 B 管理员接受 → 双向进度连接
  → project_peer Outbox → 原生 PeerSession 文件邮箱（仅进度引用）
  → 接收方验证并持久化回执/事件 → 源 Outbox 标 sent
  → 双方 Web 可查看，后续显式治理可读取
```

**沿用现有业务数据层**：Inbox、成员身份、ChangeSet 快照/hash、正式对象归属、版本校验和审批都仍由 `ProjectStore` 负责。原有个人助手跨会话通信继续存在；新项目通信通过单独协议、稳定项目 peer ID 和服务端授权接收来复用其传输能力。

## 2. 主要代码

| 位置 | 职责 |
|---|---|
| `reqflow/projects/store.py` | 来源、运行、结构化候选、版本、审批、迁移与恢复 |
| `reqflow/projects/journal.py` | 项目事件、Outbox、租约、退避、重投 |
| `reqflow/projects/communication.py` | 双方授权、不可变进度、接收回执、治理上下文 |
| `reqflow/projects/transport.py` | 复用原生 `PeerSession`，交换进度记录引用 |
| `reqflow/projects/governance.py` | 固定角色编排，调用原生 Agent/Registry，隔离并合并结果 |
| `reqflow/projects/service.py` | 运行调度、关闭恢复、Outbox 后台发送 |
| `reqflow/subagents/runtime.py` | 单次 spawn 配置覆盖、原生 ID 事件、继承执行权限和沙箱 |
| `reqflow/agent/config.py`、`base.py` | 可关闭自动会话搜索注入，保证无工具治理隔离 |
| `reqflow/gateway/routes/projects.py` | 沿用认证账户与项目角色的 API |
| `web/src/projects/ProjectCommunication.tsx` | 连接、进度、Outbox、重试、事件 UI |

## 3. 事件先落盘

Inbox 的每条记录必须有所属渠道、内部来源路由及消息 ID。内部路由用于定位该渠道自身的会话，不是将两个渠道的群关联。审批结果或子任务结果不是飞书原始消息，所以没有伪装成 Inbox 行；新增同库 `project_events`，引用原消息和业务运行。这复用了原 Inbox 的来源体系与 SQLite 事务边界。

- 消息入库与 `message_received` 同事务，平台重复消息不会重复发起治理。
- 创建治理运行与 `governance_requested` 同事务，执行后进入 processing，完成/失败更新对应状态。
- 每个角色执行前写 `subtask_started`；完成或失败写独立结果事件，并保存完整 `agent_calls` 输入、输出、耗时与原生 agent/run ID。
- 审批、正式状态和 `review_completed` 同事务；重复批准不会重复修改正式状态。
- 事件有项目内幂等键、全库递增 seq，可按项目和游标追踪。它是审计和恢复依据，当前不是一个任意事件执行器，也不提供通用事件重放命令。

## 4. 原生 Agent 与结果隔离

每个必要角色通过真实 `SubagentRegistry.spawn()` 创建原生 `Agent`。配置是单次 `config_override`，不会注册或覆盖用户的全局子 Agent 定义。模型沿用 Gateway 的当前提供商配置。

- 固定执行需求分析，随后依赖和风险并行，最后综合。任一必要角色失败，当前治理失败，不用半份输出写正式结果。
- 并行分支各自深拷贝上下文；结果分别保存在 `requirement`、`dependency`、`risk` 槽，只有主 Agent 合并。
- 每个输出通过 `Proposal` 严格校验；依赖/风险角色不能返回超出职责的候选类型。
- 每个角色禁工具、禁再次派发、禁继承 workspace/knowledge/父会话材料。额外关闭原生默认 `search_session` 注入；`tools=[]` 不再因此意外得到跨会话搜索能力。
- 完整上下文放在 task 正文，避免原生 handoff 的短上下文摘要截断业务证据。
- 每个角色默认最多 3 turns、180 秒；完整消息分批分析，长讨论只分层合并结构化摘要。超大上下文明确失败，不静默丢失来源。
- `SubagentRegistry` 继承父 Agent 的审批/沙箱配置。治理自身无工具，不因使用原生执行框架获得本机命令或文件能力。

本轮保留现有项目运行生命周期，没有额外套一层 `Workflow`。原生 Workflow 仍可用于未来更多流程；这里不把内存中的 Workflow 等同于持久节点 checkpoint。`ProjectStore` 是业务恢复与审批的事实来源。

## 5. 跨项目共享规则

1. A 与 B 必须属于同一渠道且未归档；跨渠道申请服务端返回 409。A 项目 Owner/Manager 提交 B 的项目 ID；仅 B 项目的 Owner/Manager 能接受或拒绝。A 不能自行接受自己的申请。
2. 接受后自动生成双方初始进度；后续分析完成、审批批准/驳回会发布新进度。成员也可显式提交报告，幂等键防重复提交。
3. 进度包含来源项目、正式状态版本、对象类型计数、最多 200 个已审批对象摘要。数量统计覆盖全部对象，截断有明确标记。
4. 最近分析标记 `analysis_only`，成员报告标记 `unapproved_member_report`，不能冒充已审批事实。原始 Inbox、完整角色输入、个人会话历史不自动共享。
5. 邮箱只传 protocol、Outbox ID、来源项目、attempt；接收端从同库读取真正不可变快照，校验 sender、目标项目与 active 连接，再写回执。
6. 治理上下文每个来源项目取最新已收到的**发布顺序**快照；旧消息重试晚到，不覆盖最新证据。跨项目来源使用真实 `progress_...` 引用。
7. 对方正式对象只能作为证据；不能将对方 object_id 当成本项目依赖端点，也不能由 A 审批或修改 B。
8. 任一方管理员可撤销；取消未完成投递，停止共享，当前进度 feed 和新治理上下文隐藏该连接。历史审计、既有运行证据和此前已获批的对象不会被追溯删除。
9. 收到进度只更新接收记录，不自动调用模型、不自动修改正式状态。当前群通知包括整理回复、审批提醒和审批结果；不自动向另一个飞书群转发所有进度。

当前范围为**同一 Gateway、同一项目 SQLite 数据库**。不要求项目有本地代码目录；不包含跨机器/跨租户传输、远程认证或分布式调度。

## 6. Outbox 与恢复语义

`project_outbox` 保存固定接收方、正文、幂等键、状态、尝试次数、下次时间、租约、错误和发送时间。飞书整理回复指向原触发消息，Web 发起的飞书整理与审批通知回该飞书来源群；站内回复仅写该站内群。目标渠道必须与项目固定渠道相同。发送前校验当前飞书应用身份，防止切换 App 后把旧消息误投至新应用。

- 后台 worker 每秒处理，单批最多 50 条；SQLite `BEGIN IMMEDIATE` 独占领取，租约 90 秒，单次平台发送超时 30 秒。
- 失败退避为 10 秒、60 秒、600 秒、3600 秒，自动最多尝试 5 次。最终租约或接收确认超时也进入 dead，不会永远卡在 sending。
- 普通平台返回成功后标 sent；peer 的 queued 仅表示进入原生邮箱，接收回执与事件持久化后，事务中更新源 Outbox 为 sent。
- 独占租约和 token 检查防止旧 worker 误确认新尝试。重复接收进度只产生一次回执和业务接收事件。
- Owner/Manager 可重试 dead 消息；已撤销项目连接不能通过重试恢复共享。
- 分析重试会取消已失效的待发失败提示；旧失败提示正在发送时，重试会等旧任务释放锁后执行，不会遗留 queued 任务。已重试的旧失败通知不能在分析成功后手动重新发送。
- 服务重启将 running 的只读治理重新排队，旧 running 子调用记录失败事件。随后按原 cutoff 重新完整分析；失败分析不推进讨论游标。
- SQLite v1 → v2 保留 Inbox、运行、提案、审批、正式状态与历史，补充原生 ID 列和新表。旧成功运行的未确认群回复补入 Outbox；旧排队请求补事件锚点，不伪造历史调用结果。

**可靠性边界**：模型分析可能因崩溃重新执行、再次产生费用；不承诺模型恰好执行一次。平台已发送但进程尚未保存成功时，重试仍可能重复通知；Outbox 减少丢失窗口，不承诺飞书端恰好一次。SQLite 应放本机可靠存储，备份需包含完整项目数据库。

## 7. API 与页面

所有路径位于 `/api/projects/{project_id}`，沿用现有账户认证/CSRF；普通成员可查看事件、进度、Outbox，也可发布成员报告，连接管理与 dead 重试要求 Owner/Manager。

| 方法 | 路径后缀 | 用途 |
|---|---|---|
| GET | `/events?after=0&limit=100` | 按 seq 升序追踪事件，含 next_cursor/has_more |
| GET | `/events?latest=true` | 页面查看近期事件；完整追踪应使用升序游标接口 |
| GET | `/outbox` | 最近 100 条投递状态与错误 |
| POST | `/outbox/{outbox_id}/retry` | 重新排队 dead 消息 |
| GET / POST | `/connections` | 查看连接 / `{target_project_id}` 申请 |
| POST | `/connections/{connection_id}/review` | `{decision: "accept" \| "reject"}` |
| DELETE | `/connections/{connection_id}` | 撤销共享 |
| GET | `/progress?after=0` | 当前本项目快照及最近 50 条接收进度；不是完整历史导出 |
| POST | `/progress` | `{summary, idempotency_key}` 发布成员报告 |

Web 入口：项目 → **跨项目通信**。支持申请、接受、拒绝、撤销、报告、查看已审批对象和未审批分析、Outbox 状态、耗尽后重投、持久事件。每 4 秒刷新，离开该 tab 后停止其轮询。治理运行页显示原生子 Agent 身份与结构化轨迹。

## 8. 历史本地验证与部署验收

本轮使用隔离临时目录、真实 SQLite、原生 Agent/Registry、原生 PeerSession 和项目 API，模型及飞书发送采用 stub。真实平台凭据未读取，生产认证未关闭。

- 后端专项 **107 passed**：`test_project_governance.py`、`test_project_durability.py`、`test_subagent.py`、`test_subagent_loader.py`、`test_windows_liveness.py`。覆盖多人成员、固定角色、权限、来源、事务回滚、重启、迁移、乱序、独占租约、重试耗尽、管理员重投、撤销、通知发送中重试与真实本机邮箱。相关项目模块 Ruff 检查和 Python 编译检查通过。
- 前端：`npm run build` 成功，现有 `npm test` 24 项通过。
- 浏览器：Browser plugin 不可用，使用 Playwright；在本机临时 HTTP 服务实际操作“申请 → 对方接受 → 成员报告 → 四角色治理 → 审批 → 对方收到 v1 已审批对象 → 撤销”。桌面 1440×1050 核对页面、交互、无横向溢出、截图和控制台。
- 扩大 peers/Gateway 回归：198 passed、6 failed、4 errors。4 项为 Windows 下 POSIX 权限/路径断言差异，2 项为未改动的 worktree 操作在已删除工作目录触发 WinError 267；4 个 teardown error 为构造个人助手后临时 `session_index.db` 文件占用。未将其报告为全仓全绿，也未把跳过用例算通过。
- Windows 原生 peers 存活探测改为进程句柄查询，避免 `os.kill(pid, 0)` 在 Windows 发出控制事件，附真实 Windows 回归用例。

部署后仍需：真实飞书普通群消息权限、多成员身份映射、真实模型结构化输出、飞书暂时断线后恢复投递验收。当前结果证明本地机制闭环，不等于真实租户端到端已验收；本轮未扩展企微、远程跨实例通信、节点 checkpoint、定时复核或文件补丁执行。

## 9. v4 渠道隔离修正

删除飞书与站内群的手动关联、消息和分析镜像。按 `projects.channel` 限制读写、SSE、投递与跨项目进度。历史混合上下文归档，原始消息按渠道迁移且保留 ID，旧的混合记忆、正式对象与提案不进入任一新会话。迁移事务中取消未完成混合运行、通知和跨渠道连接，原审批与分析轨迹留作只读审计。详细步骤和专项测试见 [渠道隔离与迁移](NATIVE_GROUP_CHAT.zh-CN.md)。
