# 单机 Worker 基准数据

正式对比只使用以下六份文件，其他 JSON 是调优过程的探索记录：

| 阶段 | 三轮结果 |
| --- | --- |
| 修改前 | `project-workers-before-final-1.json`、`project-workers-before-final-2.json`、`project-workers-before-final-3.json` |
| 修改后 | `project-workers-after-final-1.json`、`project-workers-after-final-2.json`、`project-workers-after-final-3.json` |

汇总：`project-workers-summary.json`。单独的五进程集成验收：`project-workers-broker.json`。负载边界、环境和指标解释见[完整报告](../SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)。

## 重跑相同负载

在仓库根目录执行；先启动 `docker-compose.workers.yml` 中的服务。以下变量只作用于当前 PowerShell 及其子进程：

```powershell
$env:REQFLOW_REDIS_URL='redis://127.0.0.1:56380/2'
# 同负载微基准使用本地调度，避免本地 flush 被外部 Worker 模式停用。
Remove-Item Env:REQFLOW_RABBITMQ_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe scripts/benchmark_project_workers.py --phase after --dataset activity --requests 400 --output docs/benchmarks/retest-after.json
```

测旧代码时，在另一个 PowerShell 中指定一份基线 checkout，运行当前仓库同一个脚本：

```powershell
git worktree add --detach ..\Reqflow-workers-baseline 04330f885ce2abf1a95e8209efe120075e697739
$env:REQFLOW_BENCHMARK_SOURCE=(Resolve-Path ..\Reqflow-workers-baseline).Path
Remove-Item Env:REQFLOW_RABBITMQ_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe scripts/benchmark_project_workers.py --phase before --dataset activity --requests 400 --output docs/benchmarks/retest-before.json
```

新旧轮次交替，每种重复三次；不用只选最好的一轮。接口用每轮 400 个样本的 P95，其余探针样本数见 JSON，汇总取三轮指标中位数。

## 重跑五进程和故障恢复

```powershell
Remove-Item Env:REQFLOW_BENCHMARK_SOURCE -ErrorAction SilentlyContinue
$env:REQFLOW_REDIS_URL='redis://127.0.0.1:56380/2'
$env:REQFLOW_RABBITMQ_URL='amqp://reqflow:reqflow-local@127.0.0.1:5673/'
.\.venv\Scripts\python.exe scripts/benchmark_project_broker.py --output docs/benchmarks/retest-broker.json
```

脚本创建隔离目录、数据库和队列，结束后只清理自己创建的进程与队列。分析及渠道调用使用明确的模拟实现；文档 TXT 经过真实解析。不调用真实模型，不向飞书发消息。五进程数据与微基准负载不同，不直接计算前后提升比例。
