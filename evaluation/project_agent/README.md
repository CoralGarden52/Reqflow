# 项目协作 Agent 评测

冻结的 12 个自建合成场景覆盖需求合并、独立事项、数字验收、最新事实、关键依赖、真实风险、只读回答、无变更和不可信消息。不是人工独立标注集，也不代表生产流量分布。

`cases.jsonl` 中的消息及请求进入真实生产 `ProjectStore → ProjectService → GovernanceRunner → Agent/SubagentRegistry → Outbox → 审批` 链路；预期事实及数量约束只由外部评测器读取，不进入模型上下文。

两个系统共用模型、业务消息、存储、审批和服务代码：

- `single`：复用生产 `GovernanceRunner.call`，只运行一个原生 main Agent，包括生产格式校验重试。
- `multi`：生产固定编排，需求分析后依赖和风险并行，再由 main 综合。

这是一组架构消融，不是旧版本与新版本的性能回归。每个场景的两种系统交替先后执行；默认允许两个场景并发。单 Agent 与多 Agent 的调用预算不同，时间和成本需与质量一起解读。

```powershell
# 只检查数据集，不调用模型
.venv/Scripts/python.exe evaluation/project_agent/run.py

# 使用现有 .env 模型配置；产生真实模型费用
.venv/Scripts/python.exe evaluation/project_agent/run.py --live --output evaluation/project_agent/results/my-run

# 先用一个场景验证接通
.venv/Scripts/python.exe evaluation/project_agent/run.py --live --case p01 --output evaluation/project_agent/results/smoke
```

模型每次输出上限固定为 4096 Token，其余沿用当前 Gateway 配置。评测在隔离目录写数据库、原生会话和记忆，不启动实际飞书连接，不发送外部消息，也不修改原业务数据库。记忆提取和会话持久化仍由生产服务执行，但本场景集不把它们当作长期召回质量评测。

## 判分边界

- `contract_success_rate`：所有事实、数量、类型、流程、回复和审批断言均满足的场景占比。是单轮业务合同通过率，不命名为无重试 Pass@1；原生 JSON 修复和重试保留。
- `fact_coverage`：满足预定义词组条件的事实数 / 预期事实数。词组匹配支持预先冻结的同义表达，是可审计的自动代理指标，不等于人工语义 Recall、Precision、F1 或 Faithfulness。
- 程序检查未审批不生效、必要角色完成、候选落盘、回复入群、内部编号隐藏、批准生效和重复审批后重开数据库状态不变。
- 耗时从触发消息入库计至服务执行完成（包括站内通知与原生记忆 flush），不包括后续人工批准。P95 使用 nearest-rank；12 个样本的 P95 即最大值，应同时查看均值、中位数和逐例值。
- 不检查浏览器渲染、真实飞书送达、真实断电、长期记忆质量或所有可能的无依据内容。审批和去重的自动断言不能替代语义质量判断。

原始结果为 `predictions.jsonl`，含每例断言和各角色输出；`manifest.json` 保存数据集/脚本 SHA256、代码版本、工作区差异指纹、环境与模型设置；`summary.json` 由逐例结果聚合。运行目录已存在结果时拒绝覆盖。

方法参考成熟开源实现的思路：Inspect AI 的 Dataset/Solver/Scorer 分层（https://github.com/UKGovernmentBEIS/inspect_ai），以及 τ-bench 用数据库终局状态而非口头声明判定业务完成的方式（https://github.com/sierra-research/tau-bench）。执行仍复用 ReqFlow 原生运行时和现有 pytest，无新增框架依赖。
