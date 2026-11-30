# 单机多 Worker 改造与性能实测

- 日期：2026-11-29
- 项目：ReqFlow
- 对比基线：`04330f885ce2abf1a95e8209efe120075e697739`

## 1. 已实现的范围

按“先修读写事务和调度耦合 → 接 Redis 缓存与更新通知 → 接 RabbitMQ 并拆独立 Worker”的顺序完成代码改造。数据库 Inbox、Outbox、审批、项目状态、会话记忆与 Wiki 仍然是原有数据层；Redis 负责可重建的缓存和更新提醒，RabbitMQ 负责把持久任务交给独立进程处理。

本次在 Windows 本机启动了 Redis、RabbitMQ，并用隔离数据库跑通五个 Worker 进程和故障恢复。原业务 Gateway 未自动切换，原模型 Key、飞书配置和项目资料未修改。启用方法见第 6 节。

## 2. 修改前后的实测结果

### 2.1 相同负载的前后对比

下表使用同一台机器、同一脚本、同一数据规模；旧代码和新代码交替各运行三轮。每轮接口测试 400 次请求，并发 8，表中取三轮指标的中位数。

| 验收指标 | 修改前 | 修改后 | 改善 | 统计边界 |
| --- | ---: | ---: | --- | --- |
| 接口 P95 延迟 | 283.97 ms | 31.40 ms | 降低 88.94% | 5,030 条消息的项目仪表盘 API，ASGI 应用层 |
| 任务排队 P95 | 131.13 ms | 0.118 ms | 消除等待当前文档解析的调度阻塞 | 慢文档已经进入调度后，无关 Wiki 从调度开始到开始执行 |
| 读事务锁获取 P95 | 49.36 ms | 0.0079 ms | 读事务不再竞争写事务的预留锁 | 另一个连接固定持有写事务 40 ms，测量 `BEGIN` 返回时间 |
| 通知 P95 延迟 | 1,078.13 ms | 335.94 ms | 降低 68.84% | 24 个独立会话，从开始清理已入库 Outbox 到模拟渠道返回成功 |
| 每分钟等效完成通知任务数 | 1,274.81 | 4,171.19 | 提高 227.20%，约 3.27 倍 | `24 / 完整批次耗时 × 60`，不是持续一分钟的容量测试 |

这些数据证明读写分离、缓存和解耦调度的效果。该组测试运行本地调度模式，便于旧版与新版使用完全相同的入口；**不能把 0.118 ms 当成 RabbitMQ 的端到端排队延迟，也不能把 3.27 倍当成模型分析速度的提升。** RabbitMQ 的真实进程测试单独记录于下一节。

三轮原始值如下，没有挑选最好的一轮：

| 指标 | 修改前三轮 | 修改后三轮 |
| --- | --- | --- |
| 接口 P95 / ms | 316.92、253.22、283.97 | 31.40、35.23、28.69 |
| Wiki 调度等待 P95 / ms | 128.63、131.13、135.34 | 0.1181、0.1305、0.0855 |
| 竞争写事务下读锁获取 P95 / ms | 50.48、49.36、45.68 | 0.0070、0.0079、0.0081 |
| 通知 P95 / ms | 1,122.36、1,078.13、1,063.07 | 335.94、459.17、283.88 |
| 通知等效任务数 / 分钟 | 1,221.72、1,274.81、1,285.96 | 4,171.19、3,003.29、4,874.32 |

原始 JSON、汇总和复测命令位于 [benchmarks](benchmarks/README.md)。

### 2.2 真实 RabbitMQ 与五进程验收

`scripts/benchmark_project_broker.py` 使用真实 Redis、RabbitMQ、独立操作系统进程和临时数据库；测试中每个消费进程预取上限为 4，Dispatcher 每 250 ms 扫描一次。完成：

- Dispatcher 发现并发布数据库中的待处理任务。
- Governance Worker 完成 8 次分析。
- Documents Worker 实际解析 4 份 TXT 文档。
- Wiki Worker 完成对应摄入任务。
- Notifications Worker 完成分析回复与独立渠道通知。
- 强制终止一个已领取分析任务的进程，启动替代进程，等待租约到期后恢复原运行。

最终结果保存在 [project-workers-broker.json](benchmarks/project-workers-broker.json)。此场景采用模拟的整轮分析与 Wiki 编译 40 ms、渠道发送 25 ms，不调用真实模型或发送真实飞书消息。它验证进程隔离、消息派发、数据库状态推进和崩溃恢复；与上一节负载不同，不混算提升比例。

| 项目 | 最终复测结果 |
| --- | ---: |
| 成功分析 / 真实 TXT 解析 / Wiki 摄入 / 通知 | 8 / 4 / 12 / 32 |
| 上述 56 项任务完整批次耗时 | 5.60 s |
| 派发记录建立到领取 P95 | 3,879.67 ms |
| 飞书 Outbox 入库到模拟送达 P95 | 4,557.75 ms |
| 混合任务批次等效吞吐 | 599.60 项/分钟 |
| 分析进程被强制终止后恢复成功 | 6.80 s |
| 恢复任务领取次数 / 运行记录数 / 结果 Outbox 数 | 2 / 1 / 1 |

排队时间从 `project_worker_jobs.created_at` 计至 `started_at`，不含任务被发现前的等待。测试确认分析已经进入 `running` 后才终止进程，恢复后同一任务重新领取一次，只有一份运行记录和一条结果 Outbox。故障探针单独将这次模拟分析设为 500 ms，避免进程来不及终止任务就已经完成。

本轮混合任务下通知 P95 为 4.56 秒，不能拿微基准的 335.94 ms 替代。RabbitMQ 阶段验证的是独立消费与可靠恢复；本次没有得到真实业务混合吞吐的前后提升比例。实际延迟仍受任务批量、领取互斥、数据库写入与机器调度影响，不能假定拆进程后所有耗时都会下降。

测试租约为 6 秒，生产默认租约为 90 秒。恢复耗时包含等候租约、进程启动、重新领取和模拟分析；此前一轮测得 22.62 秒，保留于 `project-workers-broker-retest1.json`。因此恢复不是固定 6 秒，生产环境也不能据此承诺约 6 秒恢复。

## 3. 怎么修改的

### 3.1 先修读写事务和调度耦合

原 `ProjectStore.connection()` 无论读取还是写入都执行 `BEGIN IMMEDIATE`。读取项目、消息、Wiki、仪表盘时也要争用写事务资源；同步读取还会阻塞 Gateway 的 asyncio 事件循环。

现在：

- 数据库启用 WAL。写入继续通过 `BEGIN IMMEDIATE` 保持已有事务语义。
- 新增 `read_connection()`，执行 `PRAGMA query_only=ON` 和 `BEGIN`，把明确的查询改成只读事务。
- 项目列表、详情、仪表盘和 SSE 游标查询移入线程执行，避免同步 SQLite 操作占用事件循环。
- 本地文档解析作为独立任务执行，不再在资料调度循环内直接等待解析完成。不同项目的 Wiki 可以继续领取；同项目仍需等待自己的文档就绪。
- 本地 Outbox 每批并发处理最多 8 个不同项目，避免一个慢渠道阻塞所有项目；同项目不在同一批次并行发送。

主要修改：[store.py](../reqflow/projects/store.py)、[library_worker.py](../reqflow/projects/library_worker.py)、[service.py](../reqflow/projects/service.py)、[updates.py](../reqflow/projects/updates.py)。其他 `projects` 查询模块只调整确定为只读的方法，业务写入仍走原事务。

### 3.2 再接 Redis 缓存与更新通知

只缓存较重的仪表盘读取。轻量项目列表和详情仍直接读取数据库，避免为便宜查询增加 Redis 往返。

- 缓存键包含数据库命名空间、持久版本、方法与参数，参数包含当前用户与项目。
- 每次经 `ProjectStore` 实际写入，在同一事务内递增持久版本；提交后新读取使用新版本缓存键。撤销成员权限不会继续命中撤销前版本。
- 缓存 TTL 为 30 秒。相同版本、同一用户的并发冷请求只计算一次，避免多个请求同时重算仪表盘。
- Redis 超时或不可用时回源数据库；缓存读失败后五秒内暂停重试缓存。
- 不同进程提交后，通过 Redis Pub/Sub 唤醒 Gateway 的 SSE。广播只包含进程来源标识，不带聊天正文；浏览器仍通过原有带权限检查的接口拉取数据。
- Pub/Sub 丢消息、断线或暂时未订阅时，保留 SSE 心跳检查数据库游标的恢复机制，默认最长一个 15 秒心跳周期后再次检查。

实现：[infrastructure.py](../reqflow/projects/infrastructure.py)、[updates.py](../reqflow/projects/updates.py)、[service.py](../reqflow/projects/service.py)。

调优中曾出现冷缓存重复计算使 P95 变差的情况。最终通过“只缓存重查询 + 同版本并发请求合并”解决；探索数据保留在 `docs/benchmarks/`，不计入正式六轮结果。

### 3.3 最后接 RabbitMQ，并拆独立 Worker

```text
飞书 / 站内群聊
        |
     Gateway ────────────── Redis Pub/Sub ──> SSE ──> 浏览器刷新数据
        |                        ^
        v                        | 提交后的更新提醒
  SQLite Inbox / runs / 文档 / Wiki / Outbox
        |                        ^
        v                        | 处理结果、租约与状态
   Dispatcher ──> RabbitMQ ──> 四类独立 Worker
                                ├─ documents：文档解析
                                ├─ wiki：知识摄入与查询
                                ├─ governance：需求分析与提案
                                └─ notifications：渠道通知
```

数据库新增两张运行表：

| 表 | 用途 |
| --- | --- |
| `project_worker_jobs` | 记录来源任务、发布状态、领取人、租约、重试、开始与完成时间 |
| `project_worker_locks` | 同一项目原生 Agent 与通知的跨进程互斥 |

数据库 Inbox/Outbox 继续保留，RabbitMQ 消息只携带 `job_id`。Dispatcher 从数据库发现待办记录，确认 RabbitMQ 接收后更新发布状态；即使消息发布和数据库标记之间发生崩溃，也可重新派发并由数据库领取规则处理重复消息。

- 四类持久队列，每类单独死信队列；使用 publisher confirms、mandatory publish 和手动消费确认。
- Worker 领取必须经过数据库事务，重复消息不能同时领取同一任务。
- 待办发现先排除已派发记录，再限制每批 100 条，避免一个项目前 100 条积压遮住其他项目的新任务。
- 同一项目的分析、Wiki 摄入与查询通过持久租约锁串行；不同项目可以并行。文档解析允许独立执行。
- Worker 心跳续租，Dispatcher 只恢复过期租约，不重置其他进程正在执行的工作。
- 业务写事务检查领取人及有效租约，旧 Worker 租约失效后不能继续写入项目结果。
- 保留原生 `ProjectService._execute` 与资料处理逻辑，继续执行现有 Agent、子 Agent、会话续接和记忆流程，不另写一套模型调用。
- 业务错误保留在原任务与事件记录中；渠道通知继续沿用 Outbox 的退避与人工重试。
- 通知 Worker 只初始化飞书 HTTP 发送能力，Gateway 独占飞书接收 WebSocket。`can_send` 与接收连接状态分开判断。

主要代码：[jobs.py](../reqflow/projects/jobs.py)、[broker.py](../reqflow/projects/broker.py)、[worker.py](../reqflow/projects/worker.py)。

## 4. 验收负载和边界

### 环境

| 项目 | 实测配置 |
| --- | --- |
| 操作系统 | Windows 11，build 26200 |
| CPU | Intel Core i7-14700KF |
| Python / SQLite | 3.13.9 / 3.51.0 |
| Redis 服务 / Python 客户端 | 7.4.2 / 7.4.1 |
| RabbitMQ / aio-pika | 4.4.1 / 9.6.2 |
| Docker Engine | 29.3.0 |
| Docker 资源 | 28 CPU，约 7.64 GiB 内存 |

应用进程运行在 Windows，只有 Redis 和 RabbitMQ 在容器中。这样保留 Windows 绑定目录、文件权限和沙箱的原生语义。

### 统计方法

- 接口：使用真实 FastAPI 路由与 HTTPX ASGI Transport，不含浏览器渲染、TCP、反向代理和公网网络。
- 仪表盘：一个项目有 5,030 条 Inbox 消息，8 并发、400 次请求；另一个 SQLite 连接每轮持有写事务 8 ms，再间隔 8 ms。
- 该竞争连接执行不改变业务内容的字段更新，负载期间项目快照固定，适合重复查询缓存；不是持续新增消息导致缓存频繁失效的负载。高频变更项目需要用自己的写入率复测。
- P95：每轮使用排序后的 `ceil(n × 0.95)` 位置，再对三轮 P95 取中位数；并非把三轮样本混在一起计算。
- 排队探针：8 次独立样本，模拟文档解析耗时 120 ms，观察无关 Wiki 是否仍要等这个解析完成。
- 锁探针：8 次独立样本，竞争写连接固定持锁 40 ms；只测事务开始锁获取，不把线程池排队与全部 SQL 执行时间混称为数据库锁等待。
- 通知：24 个不同飞书会话，每次发送模拟等待 25 ms；批次吞吐折算成每分钟任务数。
- 所有测试使用临时项目、隔离文件和模拟身份，不接入用户现有项目。`source_tree_sha256` 是 `reqflow/projects/*.py` 内容指纹；新代码未提交时仍用它区分相同 Git HEAD 下的实现。

## 5. 验证结果与保留的限制

自动化回归覆盖：只读查询不等写锁、慢文档不阻塞无关 Wiki、慢渠道不阻塞其他项目、冷缓存请求合并、重复消息领取、跨项目积压调度、过期租约恢复与旧写入拒绝、同项目串行、Wiki 就绪依赖、失败任务重试、最后一次通知租约到期、Redis 权限失效、跨进程更新提醒，以及无 WebSocket 的飞书 HTTP 发送。

最终针对全部 `test_project_*.py`、飞书连接/发送、渠道指南和 `TestChannelManager` 的回归：**208 passed，1 skipped**。跳过项是当前 Windows 权限无法创建符号链接的隔离测试；Redis 两项集成测试使用真实 Redis 运行并通过。

扩大执行 `test_gateway_unit.py` 全部测试时，另有一个原有失败：`TestGatewayStartupLogPath::test_home_path_uses_tilde`，Windows 输出反斜杠而断言要求正斜杠。已在未修改的基线工作树单独运行同一测试，确认同样失败；按本次范围保留原代码。

新增文件及其余受检修改文件 Ruff 通过；渠道基类与管理器存在 22 项原有格式/旧类型注解诊断，与基线逐项比较后新增诊断为 0，没有为本任务顺手重排旧文件。

复测相关回归：

```powershell
$env:REQFLOW_TEST_REDIS_URL='redis://127.0.0.1:56380/1'
$env:REQFLOW_LOG_LEVEL='CRITICAL'
$projectTests=Get-ChildItem tests/gateway -Filter 'test_project_*.py' | Select-Object -ExpandProperty FullName
.\.venv\Scripts\python.exe -m pytest @projectTests tests/gateway/test_feishu_connection_retry.py tests/gateway/test_channel_guides.py tests/gateway/test_gateway_unit.py::TestChannelManager -q -o log_cli=false --tb=short
```

需要区分的边界：

- Redis 的更新提醒不保证持久交付，恢复依据是数据库游标。
- RabbitMQ 的发布确认、Worker 处理完成和飞书实际送达是不同状态。外部平台已经收到消息但确认丢失时，重试仍可能重复通知；本次未宣称外部发送 exactly-once。
- SQLite 仍然只有一个写入者。此次减少不必要的锁竞争，没有把 SQLite 变成多写入数据库；大量写入时应继续测真实写事务时长。
- 当前版本号按整个项目数据库递增，缓存失效偏保守；只有仪表盘使用 Redis 缓存。
- 项目代码执行仍在 Gateway 中运行，并接入同一项目租约锁。本次拆分的是文档、Wiki、需求分析、渠道通知四类任务。
- 本次没有进行真实大模型的吞吐/费用验收，也没有更改原模型上下文、提示词或沙箱策略。

## 6. 安装、切换与回退

以下命令在 `D:\github\Reqflow` 执行。只有设置 RabbitMQ URL 才启用外部 Worker 模式；不设置时继续使用已优化的本地调度。Redis 可独立启用。

### 6.1 安装与启动中间件

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[gateway,documents,workers]"
docker compose -p reqflow-workers -f docker-compose.workers.yml up -d --wait
```

Compose 仅把端口发布到本机：Redis `56380`，RabbitMQ `5673`，管理界面 `15673`。镜像通过摘要固定，数据使用命名卷持久保存。

在现有 `.env` 中增加：

```dotenv
REQFLOW_REDIS_URL=redis://127.0.0.1:56380/0
REQFLOW_RABBITMQ_URL=amqp://reqflow:reqflow-local@127.0.0.1:5673/
```

`reqflow-local` 是本地 Compose 示例密码；修改密码时同时修改 `REQFLOW_RABBITMQ_PASSWORD` 和 AMQP URL，并处理 RabbitMQ 已有数据卷中的用户密码。所有进程必须使用相同的数据库路径与当前用户权限：默认是 `REQFLOW_PROJECTS_DIR/governance.sqlite3`，未设置时为 `~/.reqflow/projects/governance.sqlite3`。

### 6.2 首次切换

先停止旧 Gateway 与旧 Worker，避免本地调度与 RabbitMQ 调度同时消费。

```powershell
# 首次切换或确有旧进程遗留 running/processing 任务时，先执行一次迁移恢复。
# --status 输出状态后退出，不会启动消费者。
.\.venv\Scripts\python.exe -m reqflow.projects.worker --kind dispatcher --recover-legacy --status

# 终端一：启动 Dispatcher 和四类处理进程
.\.venv\Scripts\python.exe -m reqflow.projects.worker --kind all

# 终端二：启动 Gateway，只接收请求、消息和实时推送
.\.venv\Scripts\python.exe -m reqflow.gateway.main --host 127.0.0.1 --port 8881
```

后续正常启动不再加 `--recover-legacy`，也不能把它与 `--kind all` 合用；旧任务恢复必须在启动整组处理进程前单独完成。也可以分别启动 `--kind dispatcher`、`documents`、`wiki`、`governance`、`notifications`；`--concurrency` 控制每个处理进程的未确认任务上限，通知默认 8，其他默认 2。生产默认租约 90 秒，每 30 秒续租。

`--kind all` 管理五个子进程；其中一个退出时整组停止，错误会向外抛出，便于进程管理器重启。没有在 Gateway 内偷偷再启一套 Worker。

### 6.3 查看状态

```powershell
.\.venv\Scripts\python.exe -m reqflow.projects.worker --kind dispatcher --status
docker compose -p reqflow-workers -f docker-compose.workers.yml ps
```

CLI 按类型和状态返回持久任务数量及平均排队时间。P95 等验收指标使用后附基准脚本，而不是把平均数当作 P95。

### 6.4 回退

1. 停止 Gateway 和全部外部 Worker。
2. 移除 `REQFLOW_RABBITMQ_URL`，保留数据库、Inbox/Outbox 和新表。Redis URL 可按需保留。
3. 重新启动 Gateway，恢复本地调度及原有任务恢复机制。
4. 需要停中间件时执行 `docker compose -p reqflow-workers -f docker-compose.workers.yml down`；不要加 `-v` 删除数据卷。

## 7. 参考实现与文档

实现复用成熟客户端，没有自行实现 AMQP 或 Redis 协议：

- [aio-pika：异步 RabbitMQ 客户端与 robust connection](https://github.com/mosquito/aio-pika)
- [redis-py：Redis 官方 Python 客户端](https://github.com/redis/redis-py)
- [RabbitMQ：发布确认与消费者确认](https://www.rabbitmq.com/docs/confirms)
- [Redis：Pub/Sub 的交付语义](https://redis.io/docs/latest/develop/pubsub/)
- [SQLite：WAL 与读写并发](https://www.sqlite.org/wal.html)
