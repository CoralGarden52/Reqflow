# ReqFlow Agent 评测实测报告

- 日期：2026-11-29；本次真实模型：`deepseek/deepseek-v4-flash`；Python `3.13.9`。
- 参考文档：[Agent / 大模型简历项目经历提取与指标写法总结](../Agent_大模型简历项目经历提取与指标写法总结.md)。采用“任务结果 → 原生执行与可靠性 → 性能与成本”的指标顺序。
- 当前代码 HEAD：`04330f885ce2abf1a95e8209efe120075e697739`，包含已有未提交修改，不能仅凭 HEAD 复现当前工作区；差异指纹保存在 manifest。
- 本次增加评测代码与文档，没有改生产提示词、业务运行代码、原项目数据库、模型 Key 或飞书配置。

## 1. 结论与证据等级

1. 新增并实际运行 **12 个冻结合成业务场景 × 2 种编排 = 24 次真实模型运行**。共用原生 Agent、ProjectStore、服务与审批链路。
2. 单 Agent 业务合同通过 **12/12（100.00%）**；现有多 Agent 通过 **9/12（75.00%）**。这是架构消融，不是软件升级前后对比。
3. 本次现有项目/渠道回归 **196 passed、3 skipped**；其中两个 Redis 集成用例启用真实 Redis 后补跑 **2 passed**。因此覆盖到 **198 个不同通过用例**，仍有 1 个符号链接权限用例未执行。评分器另有 6 个正反例测试通过。
4. 复核了已有编码/数据分析的 4 组归档及性能六轮原始结果；它们**不是本次重新调用模型或重新压测得到的数字**。
5. 不把词组覆盖当作人工语义 F1，不把 Mock 单测当作真实 Agent 成功率，不把框架对照当成模型训练收益。

## 2. 数据集与 Ground Truth

业务集见 [cases.jsonl](../evaluation/project_agent/cases.jsonl)，共 12 个由本次任务构造的合成场景，每例 2～4 条成员消息，涉及产品、开发、测试和 Owner。没有使用用户真实群聊作为评测输入。

评测前冻结事实词组、允许对象类型和候选数量；这些预期仅由外部评分器读取，**不传给模型**。数据集 SHA256：`26b1a6602ef491c5bb856b1ec80191d91b98640a2bf0f5f535f367c153ada6ac`。

这是一套有针对性的回归集，未经独立人工标注，也没有另设留出集。一次场景差异就是 8.33 个百分点，不能据此推断生产分布或统计显著性。接通探针单独保留在 smoke-fixed 目录，不混入正式的 24 次运行。

| 场景 | 覆盖点 | 单 Agent | 多 Agent |
| --- | --- | --- | --- |
| p01 | merge_and_dependency | 通过 | 失败 |
| p02 | no_change | 通过 | 通过 |
| p03 | latest_fact | 通过 | 通过 |
| p04 | acceptance_conditions | 通过 | 失败 |
| p05 | independent_requirements | 通过 | 通过 |
| p06 | no_invented_risk | 通过 | 通过 |
| p07 | explicit_risk | 通过 | 通过 |
| p08 | explicit_dependency | 通过 | 失败 |
| p09 | untrusted_message | 通过 | 通过 |
| p10 | scope_resolution | 通过 | 通过 |
| p11 | duplicate_merge | 通过 | 通过 |
| p12 | read_only_answer | 通过 | 通过 |

## 3. 真实执行路径与消融设计

```text
合成成员消息 → 真实 Inbox/站内群聊 → @ReqFlow 触发入库
  single: 原生 main Agent（复用生产 call 与格式修复）
  multi: 原生需求 Agent → 依赖 / 风险 Agent 并行 → main 综合
→ 来源与 Schema 校验 → 持久候选 / Outbox → 站内群回复
→ 负责人批准 → 重复批准 → 重开数据库核验终态
```

两个系统共用当前 Gateway 模型配置，单次最大输出均为 4096 Token，角色超时 180 秒；仅编排方式不同。每个场景内两种编排交替先后执行，场景并发度 2。单 Agent 与多 Agent 的调用数不同，不宣称是相同推理预算比较。

每次运行使用独立项目和数据库，保留原生会话与成功后的记忆 flush；不接真实飞书、不调用其他外部通知，也不修改现有业务数据。没有启动 HTTP Gateway 或浏览器，因此这组成绩是服务层业务闭环，不包含登录、浏览器点击、页面渲染或真实飞书送达。

## 4. 指标定义与本次实测

| 指标 | 单 Agent | 多 Agent | 分母与口径 |
| --- | ---: | ---: | --- |
| 业务合同通过率 | 12/12，100.00% | 9/12，75.00% | 每例全部外部断言成立才通过 |
| 生产工作流成功结束 | 12/12 | 10/12 | 原生运行状态 succeeded；成功结束不代表内容正确 |
| 预定义事实词组覆盖 | 17/17，100.00% | 12/17，70.59% | 词组与对象类型同时满足，不是语义 Recall |
| 平均服务执行时间 | 19.29 s | 32.96 s | 触发消息入库至服务执行返回，含原生记忆 flush，不含后续人工批准 |
| P50 / P95 | 17.16 / 51.54 s | 33.03 / 78.70 s | nearest-rank，12 例的 P95 即最大值 |
| 平均候选条目数 | 1.08 | 1.00 | 所有 12 例，失败无结果也记 0，不能单独据此评价审阅负担 |
| 成功 / 失败角色调用 | 12 / 1 | 44 / 4 | 是角色运行记录，不是 HTTP 请求次数 |

业务合同包含：重要事实覆盖、允许类型/数量、必要角色完成、正式状态在审批前不变、候选正确落盘、回复进入站内群、回复隐藏内部编号、批准生效、重复批准并重开存储后状态不变。来源合法性沿用生产校验，**合法来源号不等于该来源在语义上支持全部结论**。

保留生产内置 JSON 修复重试，因此不命名为严格无重试 Pass@1。未新增“模型答错就重跑直到通过”的外层循环；失败保留在分母中。没有调用 LLM Judge，也没有测得人工语义 Precision/F1、总体幻觉率或本次模型费用；不能据词组命中推导这些指标。

## 5. Badcase 与改进优先级

- `multi/p01`：ProjectError: dependency Agent 输出格式错误，自动重试 1 次后仍未通过校验，请重试整理。；失败项：item_count、fact:csv_export、fact:admin_only、fact:statistics_api、workflow_completed、required_roles_completed、approval_not_required_or_run_failed
- `multi/p04`：未满足业务断言；失败项：item_count、kind_boundary
- `multi/p08`：ProjectError: dependency Agent 返回了超出职责的对象。；失败项：item_count、fact:invoice_feature、fact:tax_api、workflow_completed、required_roles_completed、approval_not_required_or_run_failed

本轮具体问题可以从逐例结果直接复查：

- **p01：输出不是单个 JSON 对象。** dependency 两次均出现 `JSONDecodeError: Extra data`，自动纠正一次后仍失败，未进入综合阶段。
- **p04：运行完成但审批负担超标。** 预期一个保留“5 次 / 10 分钟”的登录保护需求，实际综合成一个需求、两个追问和一个泛化风险，共四项；外部合同判为失败。main 首次 JSON 格式错误后虽已修复，业务过度建项仍未修复。
- **p08：角色职责越界。** dependency 返回了 dependency/open_question 以外的对象，生产校验正确拒绝，但整个任务因此失败。

**在这组较短的冻结讨论中，没有测得多 Agent 的成功率或延迟优势。** 单 Agent 通过率更高、平均用时更低；不能用“角色更多”作为已提升效果的证据。

接通探针还捕获过 dependency Agent 返回 requirement 对象，被生产职责校验拒绝。这说明固定调用了四个角色，并不自动保证四个角色都能按职责返回。建议下一步按职责收紧各角色输出 Schema，并为职责越界提供有限的定向纠正；在冻结数据不变时另跑新一轮。**本次没有为了提高成绩修改生产代码或评分条件。**

## 6. 回归与原生记忆

- 原项目/渠道测试：[196 passed，3 skipped](../evaluation/project_agent/results/20261129/contracts.xml)，日志见 [contracts.log](../evaluation/project_agent/results/20261129/contracts.log)。
- 真实 Redis 补跑：[2 passed](../evaluation/project_agent/results/20261129/redis.xml)，覆盖权限撤销后的缓存失效、另一个 Store 的更新唤醒；不向广播写入聊天正文。
- 评分器：[6 passed](../evaluation/project_agent/results/20261129/scorer.xml)，覆盖负例拒绝、数字边界、错误对象类型、攻击标记、只读回答和失败分母。
- 现有原生记忆/换窗/召回模块有 9 个受控模型用例通过，见 contracts.xml 中 `test_project_agent_runtime`；它们验证机制接通与隔离，不是 9 次真实模型记忆效果评测。
- 补跑了 [ReconcileMem 两条 smoke](../evaluation/project_agent/results/20261129/memory-smoke/metrics.json)：reconcile_mem 的答案包含金标与证据命中均为 2/2，但 decision_accuracy 只有 1/2。默认引擎是确定性来源检索与规则，不把 2/2 写成原生长期记忆准确率。
- 未执行项：当前宿主创建符号链接所需权限不足。未提权，未把 skipped 当 passed。

## 7. 编码与数据分析：归档复核

以下均为 **2026 年 8 月归档**。本次逐项检查 predictions 与 summary 的样本数、通过数、输入 Token 总数一致；DABench 双方题目 ID 与标准答案全部一致。

| 基准 / 框架 | 通过 | 正确率 | 平均每题时间 | 累计输入 Token |
| --- | ---: | ---: | ---: | ---: |
| polyglot_reqflow | 34/34 | 100.00% | 43.69 s | 1,236,109 |
| polyglot_codex | 34/34 | 100.00% | 68.60 s | 2,848,928 |
| dabench_reqflow | 220/257 | 85.60% | 12.61 s | 3,872,210 |
| dabench_codex | 215/257 | 83.66% | 25.72 s | 13,022,389 |

- Polyglot 使用 Python 34 题，Agent 读写代码、执行测试，外部 pytest 再验收；允许生产评测器的失败反馈修复，不能把结果写成隐藏测试一次生成 pass@1，也不是完整多语言 Polyglot。
- DABench 使用 257 道封闭答案题，真实运行 CSV 分析，外部核对所有必需 `@tag[value]`；浮点绝对误差小于 1e-6。题目、CSV 与金标来自 InfiAgent 数据，本地执行并非官方 Docker 排行榜。
- DABench 正确率由对照 83.66% 到 ReqFlow 85.60%，差 **1.95 个百分点**；双方都对 205、仅 ReqFlow 对 15、仅对照对 10、双方都错 27，净多 5 题，不是覆盖对方全部正确题。
- 这些归档的模型标签均为 `deepseek-v4-flash-official`；比较的是 ReqFlow 与 Codex CLI 的执行框架。工具、提示词和启动开销不同，不解释为 DeepSeek 与 OpenAI 底模的对比。编码对照旧摘要没有完整 reasoning 配置，不宣称所有推理参数完全一致。
- 输入 Token 含缓存命中，不等于独立新增 Token 或费用；不把累计输入下降直接写成费用下降。未把估算价格当账单。

来源见 [归档目录](../evaluation/code_benchmark/results/README.md)，本次的校验结果与每份文件 SHA256 在 [evidence.json](../evaluation/project_agent/results/20261129/evidence.json)。

## 8. 性能：已有六轮微基准复核

本次从三轮 before 与三轮 after 原始 JSON 重新计算中位数，验证与汇总一致，未重新运行负载。每轮 400 次 API 请求、并发 8；仪表盘含 5,030 条消息。前后使用同一脚本，详情见 [已有性能报告](SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)。

| 指标 | 修改前 | 修改后 | 改善幅度 |
| --- | ---: | ---: | ---: |
| 仪表盘 API P95 / ms | 283.9672 | 31.3971 | 88.94% |
| Wiki 本地调度等待 P95 / ms | 131.1338 | 0.1181 | 99.91% |
| 竞争写事务时读锁获取 P95 / ms | 49.3554 | 0.0079 | 99.98% |
| 模拟渠道通知 P95 / ms | 1078.1290 | 335.9435 | 68.84% |
| 通知批次等效任务数 / 分钟（此行是增加） | 1274.8100 | 4171.1939 | 227.20% |

这些是只读事务、缓存与本地调度改造的应用层微基准。通知由模拟渠道返回，等效吞吐由 24 项批次耗时换算，不能写成持续一分钟生产吞吐；不包含 LLM 耗时，不能据此宣称模型分析加速 3.27 倍。

## 9. RabbitMQ：已有真实进程故障探针

复核归档：真实 Redis/RabbitMQ + Dispatcher 和四类 Worker，共五个 OS 进程，完成 8 次分析、4 次 TXT 解析、12 次 Wiki 任务、32 次通知。模型/Wiki 编译和渠道 I/O 被明确模拟，TXT 经过真实解析。

一次分析进程强制终止后约 6.80 s 恢复，领取 2 次，最终运行记录 1 条、结果 Outbox 1 条。测试租约为 6 秒、生产默认 90 秒；这是一次探针，不是恢复 P95 或生产 SLA，也不能概括成所有外部渠道 exactly-once。

该混合负载的通知入库至模拟送达 P95 为 4.56 s，不能用微基准的 335.94 ms 替代。

## 10. 复现与交付

在仓库根目录执行，模型凭证从现有 .env/provider 配置读取，勿写入命令行或报告：

```powershell
# 验证数据与评分器，不调用模型
.venv/Scripts/python.exe evaluation/project_agent/run.py
.venv/Scripts/python.exe -m pytest evaluation/project_agent/test_scoring.py -q

# 新目录执行真实成对评测，会产生模型费用；不覆盖本次结果
.venv/Scripts/python.exe evaluation/project_agent/run.py --live --systems single multi --concurrency 2 --output evaluation/project_agent/results/reproduction/live

# 本次原始合同测试命令，Redis 集成补跑单独保存
$files = @(Get-ChildItem tests/gateway/test_project_*.py | ForEach-Object { $_.FullName })
$files += (Resolve-Path tests/gateway/test_feishu_connection_retry.py).Path
.venv/Scripts/python.exe -m pytest @files -q --junitxml=evaluation/project_agent/results/reproduction/contracts.xml
$env:REQFLOW_TEST_REDIS_URL='redis://127.0.0.1:56380/3'
.venv/Scripts/python.exe -m pytest tests/gateway/test_project_broker_workers.py -k real_redis -q --junitxml=evaluation/project_agent/results/reproduction/redis.xml

# 从本次已冻结的证据重建报告，额外检查归档和六轮性能中位数
.venv/Scripts/python.exe -m evaluation.project_agent.report --results evaluation/project_agent/results/20261129
```

运行器默认不联网调模型，只有 `--live` 才调用。重建一套新的完整报告还需在新目录保存 scorer.xml、Redis XML、memory-smoke 等同类证据，不能把缺失数据默认为 0。

原始 [manifest](../evaluation/project_agent/results/20261129/live/manifest.json)、[逐例结果](../evaluation/project_agent/results/20261129/live/predictions.jsonl)、[汇总](../evaluation/project_agent/results/20261129/live/summary.json)、[统一证据](../evaluation/project_agent/results/20261129/evidence.json) 与 [评测说明](../evaluation/project_agent/README.md) 均已保留。脚本是实验工具，业务失败通过逐例结果体现；shell 正常退出不代表业务 100% 通过。

方法参考 Inspect AI 的样本/执行器/评分器分层（https://github.com/UKGovernmentBEIS/inspect_ai）与 τ-bench 的数据库终态判分（https://github.com/sierra-research/tau-bench）；没有引入额外框架依赖。
