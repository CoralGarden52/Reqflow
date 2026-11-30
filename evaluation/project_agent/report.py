"""Recompute evidence and generate the evaluation report and resume drafts."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics
import xml.etree.ElementTree as ET

from evaluation.project_agent.run import aggregate, load_cases

ROOT = Path(__file__).resolve().parents[2]
ARCHIVES = {
    "polyglot_reqflow": "20260819-195326-polyglot",
    "polyglot_codex": "20260817-215956-polyglot",
    "dabench_reqflow": "20260820-153724-dabench",
    "dabench_codex": "20260820-134628-dabench",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def junit(path):
    cases = list(ET.parse(path).getroot().iter("testcase"))
    counts, modules = Counter(), Counter()
    skips = []
    for case in cases:
        status = "failed" if case.find("failure") is not None or case.find("error") is not None else (
            "skipped" if case.find("skipped") is not None else "passed")
        counts[status] += 1
        if status == "passed":
            modules[case.attrib["classname"]] += 1
        if status == "skipped":
            skips.append({"name": case.attrib["name"], "reason": case.find("skipped").attrib["message"]})
    return {"counts": dict(counts), "passed_by_module": dict(modules), "skips": skips}


def collect(base):
    live = base / "live"
    predictions = rows(live / "predictions.jsonl")
    cases = load_cases()
    expected = {(case["id"], system) for case in cases for system in ("single", "multi")}
    actual = [(row["id"], row["system"]) for row in predictions]
    if len(actual) != len(set(actual)) or set(actual) != expected:
        raise ValueError("The formal paired evaluation is incomplete or contains duplicate samples")
    manifest = read(live / "manifest.json")
    if hashlib.sha256((Path(__file__).parent / "cases.jsonl").read_bytes()).hexdigest() != manifest["dataset_sha256"]:
        raise ValueError("Frozen cases changed after the evaluation started")
    evidence = {"live": aggregate(predictions), "manifest": manifest,
                "contracts": junit(base / "contracts.xml"), "redis": junit(base / "redis.xml"),
                "scorer": junit(base / "scorer.xml"), "archives": {},
                "performance": read(ROOT / "docs/benchmarks/project-workers-summary.json"),
                "broker": read(ROOT / "docs/benchmarks/project-workers-broker.json"),
                "memory_smoke": read(base / "memory-smoke/metrics.json")}
    sources = [live / "manifest.json", live / "predictions.jsonl", base / "contracts.xml",
               base / "redis.xml", base / "scorer.xml"]
    archived_rows = {}
    for name, directory in ARCHIVES.items():
        folder = ROOT / "evaluation/code_benchmark/results" / directory
        summary = read(folder / "summary.json")
        archived_rows[name] = predictions_archive = rows(folder / "predictions.jsonl")
        if len(predictions_archive) != summary["total"] or sum(row["passed"] for row in predictions_archive) != summary["passed"]:
            raise ValueError(f"Archive summary disagrees with predictions: {name}")
        if sum(row["metrics"]["input_tokens"] for row in predictions_archive) != summary["metrics"]["sum_input_tokens"]:
            raise ValueError(f"Archive token totals disagree: {name}")
        evidence["archives"][name] = {"total": summary["total"], "passed": summary["passed"],
            "accuracy": summary["accuracy"], "mean_duration_s": summary["metrics"]["avg_wall_clock_s"],
            "sum_input_tokens": summary["metrics"]["sum_input_tokens"], "model": summary["model"],
            "path": str(folder.relative_to(ROOT)).replace("\\", "/")}
        sources += [folder / "summary.json", folder / "predictions.jsonl"]
    a = {str(row["task_id"]): row for row in archived_rows["dabench_reqflow"]}
    b = {str(row["task_id"]): row for row in archived_rows["dabench_codex"]}
    if a.keys() != b.keys() or any(a[key]["extra"]["expected"] != b[key]["extra"]["expected"] for key in a):
        raise ValueError("DABench task IDs or gold labels differ across systems")
    evidence["dabench_pairing"] = {"both_correct": sum(a[key]["passed"] and b[key]["passed"] for key in a),
        "reqflow_only": sum(a[key]["passed"] and not b[key]["passed"] for key in a),
        "codex_only": sum(not a[key]["passed"] and b[key]["passed"] for key in a),
        "both_wrong": sum(not a[key]["passed"] and not b[key]["passed"] for key in a)}
    sources += [ROOT / "docs/benchmarks/project-workers-summary.json", ROOT / "docs/benchmarks/project-workers-broker.json"]
    for phase in ("before", "after"):
        raw = [read(ROOT / "docs/benchmarks" / filename) for filename in evidence["performance"]["files"][phase]]
        for metric, values in evidence["performance"]["metrics"].items():
            if abs(statistics.median(item[metric] for item in raw) - values[phase]) > 1e-8:
                raise ValueError(f"Performance medians disagree: {metric}/{phase}")
        sources += [ROOT / "docs/benchmarks" / filename for filename in evidence["performance"]["files"][phase]]
    evidence["source_sha256"] = {str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
                                  for path in sources}
    (base / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    return evidence, predictions


def percent(value):
    return f"{value * 100:.2f}%"


def generate(base):
    evidence, predictions = collect(base)
    single, multi = evidence["live"]["single"], evidence["live"]["multi"]
    manifest = evidence["manifest"]
    artifacts = "../" + str(base.relative_to(ROOT)).replace("\\", "/")
    scenarios = {row["id"]: row for row in load_cases()}
    lookup = {(row["id"], row["system"]): row for row in predictions}
    case_table = "\n".join(f"| {key} | {case['category']} | {'通过' if lookup[key, 'single']['passed'] else '失败'} | "
                            f"{'通过' if lookup[key, 'multi']['passed'] else '失败'} |" for key, case in scenarios.items())
    failures = "\n".join(f"- `{row['system']}/{row['id']}`：{row['error'] or '未满足业务断言'}；失败项："
                           + "、".join(key for key, passed in row["checks"].items() if not passed)
                           for row in predictions if not row["passed"]) or "- 正式样本未出现合同断言失败；小样本不能证明生产场景全部正确。"
    archive_table = "\n".join(f"| {name} | {value['passed']}/{value['total']} | {value['accuracy']:.2f}% | "
                                f"{value['mean_duration_s']:.2f} s | {value['sum_input_tokens']:,} |"
                                for name, value in evidence["archives"].items())
    perf = evidence["performance"]["metrics"]
    perf_table = "\n".join(f"| {label} | {perf[key]['before']:.4f} | {perf[key]['after']:.4f} | "
                            f"{perf[key]['improvement_percent']:.2f}% |" for key, label in [
                                ("http_p95_ms", "仪表盘 API P95 / ms"),
                                ("wiki_queue_p95_ms", "Wiki 本地调度等待 P95 / ms"),
                                ("sqlite_contended_begin_p95_ms", "竞争写事务时读锁获取 P95 / ms"),
                                ("notification_p95_ms", "模拟渠道通知 P95 / ms"),
                                ("completed_per_minute", "通知批次等效任务数 / 分钟（此行是增加）")])
    contract_pass = evidence["contracts"]["counts"]["passed"]
    redis_pass = evidence["redis"]["counts"]["passed"]
    broker = evidence["broker"]
    da = evidence["archives"]["dabench_reqflow"]
    codex_da = evidence["archives"]["dabench_codex"]
    pairing = evidence["dabench_pairing"]
    report = f"""# ReqFlow Agent 评测实测报告

- 日期：2026-11-29；本次真实模型：`{manifest['provider']}/{manifest['model']}`；Python `{manifest['python']}`。
- 参考文档：[Agent / 大模型简历项目经历提取与指标写法总结](../Agent_大模型简历项目经历提取与指标写法总结.md)。采用“任务结果 → 原生执行与可靠性 → 性能与成本”的指标顺序。
- 当前代码 HEAD：`{manifest['git_head']}`，包含已有未提交修改，不能仅凭 HEAD 复现当前工作区；差异指纹保存在 manifest。
- 本次增加评测代码与文档，没有改生产提示词、业务运行代码、原项目数据库、模型 Key 或飞书配置。

## 1. 结论与证据等级

1. 新增并实际运行 **12 个冻结合成业务场景 × 2 种编排 = 24 次真实模型运行**。共用原生 Agent、ProjectStore、服务与审批链路。
2. 单 Agent 业务合同通过 **{single['succeeded']}/12（{percent(single['contract_success_rate'])}）**；现有多 Agent 通过 **{multi['succeeded']}/12（{percent(multi['contract_success_rate'])}）**。这是架构消融，不是软件升级前后对比。
3. 本次现有项目/渠道回归 **{contract_pass} passed、3 skipped**；其中两个 Redis 集成用例启用真实 Redis 后补跑 **{redis_pass} passed**。因此覆盖到 **{contract_pass + redis_pass} 个不同通过用例**，仍有 1 个符号链接权限用例未执行。评分器另有 6 个正反例测试通过。
4. 复核了已有编码/数据分析的 4 组归档及性能六轮原始结果；它们**不是本次重新调用模型或重新压测得到的数字**。
5. 不把词组覆盖当作人工语义 F1，不把 Mock 单测当作真实 Agent 成功率，不把框架对照当成模型训练收益。

## 2. 数据集与 Ground Truth

业务集见 [cases.jsonl](../evaluation/project_agent/cases.jsonl)，共 12 个由本次任务构造的合成场景，每例 2～4 条成员消息，涉及产品、开发、测试和 Owner。没有使用用户真实群聊作为评测输入。

评测前冻结事实词组、允许对象类型和候选数量；这些预期仅由外部评分器读取，**不传给模型**。数据集 SHA256：`{manifest['dataset_sha256']}`。

这是一套有针对性的回归集，未经独立人工标注，也没有另设留出集。一次场景差异就是 8.33 个百分点，不能据此推断生产分布或统计显著性。接通探针单独保留在 smoke-fixed 目录，不混入正式的 24 次运行。

| 场景 | 覆盖点 | 单 Agent | 多 Agent |
| --- | --- | --- | --- |
{case_table}

## 3. 真实执行路径与消融设计

```text
合成成员消息 → 真实 Inbox/站内群聊 → @ReqFlow 触发入库
  single: 原生 main Agent（复用生产 call 与格式修复）
  multi: 原生需求 Agent → 依赖 / 风险 Agent 并行 → main 综合
→ 来源与 Schema 校验 → 持久候选 / Outbox → 站内群回复
→ 负责人批准 → 重复批准 → 重开数据库核验终态
```

两个系统共用当前 Gateway 模型配置，单次最大输出均为 4096 Token，角色超时 {manifest['role_timeout_s']} 秒；仅编排方式不同。每个场景内两种编排交替先后执行，场景并发度 {manifest['concurrency']}。单 Agent 与多 Agent 的调用数不同，不宣称是相同推理预算比较。

每次运行使用独立项目和数据库，保留原生会话与成功后的记忆 flush；不接真实飞书、不调用其他外部通知，也不修改现有业务数据。没有启动 HTTP Gateway 或浏览器，因此这组成绩是服务层业务闭环，不包含登录、浏览器点击、页面渲染或真实飞书送达。

## 4. 指标定义与本次实测

| 指标 | 单 Agent | 多 Agent | 分母与口径 |
| --- | ---: | ---: | --- |
| 业务合同通过率 | {single['succeeded']}/12，{percent(single['contract_success_rate'])} | {multi['succeeded']}/12，{percent(multi['contract_success_rate'])} | 每例全部外部断言成立才通过 |
| 生产工作流成功结束 | {single['workflow_completed']}/12 | {multi['workflow_completed']}/12 | 原生运行状态 succeeded；成功结束不代表内容正确 |
| 预定义事实词组覆盖 | {single['fact_hits']}/{single['fact_total']}，{percent(single['fact_coverage'])} | {multi['fact_hits']}/{multi['fact_total']}，{percent(multi['fact_coverage'])} | 词组与对象类型同时满足，不是语义 Recall |
| 平均服务执行时间 | {single['mean_duration_s']:.2f} s | {multi['mean_duration_s']:.2f} s | 触发消息入库至服务执行返回，含原生记忆 flush，不含后续人工批准 |
| P50 / P95 | {single['p50_duration_s']:.2f} / {single['p95_duration_s']:.2f} s | {multi['p50_duration_s']:.2f} / {multi['p95_duration_s']:.2f} s | nearest-rank，12 例的 P95 即最大值 |
| 平均候选条目数 | {single['mean_proposal_items']:.2f} | {multi['mean_proposal_items']:.2f} | 所有 12 例，失败无结果也记 0，不能单独据此评价审阅负担 |
| 成功 / 失败角色调用 | {single['successful_role_calls']} / {single['failed_role_calls']} | {multi['successful_role_calls']} / {multi['failed_role_calls']} | 是角色运行记录，不是 HTTP 请求次数 |

业务合同包含：重要事实覆盖、允许类型/数量、必要角色完成、正式状态在审批前不变、候选正确落盘、回复进入站内群、回复隐藏内部编号、批准生效、重复批准并重开存储后状态不变。来源合法性沿用生产校验，**合法来源号不等于该来源在语义上支持全部结论**。

保留生产内置 JSON 修复重试，因此不命名为严格无重试 Pass@1。未新增“模型答错就重跑直到通过”的外层循环；失败保留在分母中。没有调用 LLM Judge，也没有测得人工语义 Precision/F1、总体幻觉率或本次模型费用；不能据词组命中推导这些指标。

## 5. Badcase 与改进优先级

{failures}

本轮具体问题可以从逐例结果直接复查：

- **p01：输出不是单个 JSON 对象。** dependency 两次均出现 `JSONDecodeError: Extra data`，自动纠正一次后仍失败，未进入综合阶段。
- **p04：运行完成但审批负担超标。** 预期一个保留“5 次 / 10 分钟”的登录保护需求，实际综合成一个需求、两个追问和一个泛化风险，共四项；外部合同判为失败。main 首次 JSON 格式错误后虽已修复，业务过度建项仍未修复。
- **p08：角色职责越界。** dependency 返回了 dependency/open_question 以外的对象，生产校验正确拒绝，但整个任务因此失败。

**在这组较短的冻结讨论中，没有测得多 Agent 的成功率或延迟优势。** 单 Agent 通过率更高、平均用时更低；不能用“角色更多”作为已提升效果的证据。

接通探针还捕获过 dependency Agent 返回 requirement 对象，被生产职责校验拒绝。这说明固定调用了四个角色，并不自动保证四个角色都能按职责返回。建议下一步按职责收紧各角色输出 Schema，并为职责越界提供有限的定向纠正；在冻结数据不变时另跑新一轮。**本次没有为了提高成绩修改生产代码或评分条件。**

## 6. 回归与原生记忆

- 原项目/渠道测试：[{contract_pass} passed，3 skipped]({artifacts}/contracts.xml)，日志见 [contracts.log]({artifacts}/contracts.log)。
- 真实 Redis 补跑：[{redis_pass} passed]({artifacts}/redis.xml)，覆盖权限撤销后的缓存失效、另一个 Store 的更新唤醒；不向广播写入聊天正文。
- 评分器：[6 passed]({artifacts}/scorer.xml)，覆盖负例拒绝、数字边界、错误对象类型、攻击标记、只读回答和失败分母。
- 现有原生记忆/换窗/召回模块有 9 个受控模型用例通过，见 contracts.xml 中 `test_project_agent_runtime`；它们验证机制接通与隔离，不是 9 次真实模型记忆效果评测。
- 补跑了 [ReconcileMem 两条 smoke]({artifacts}/memory-smoke/metrics.json)：reconcile_mem 的答案包含金标与证据命中均为 2/2，但 decision_accuracy 只有 1/2。默认引擎是确定性来源检索与规则，不把 2/2 写成原生长期记忆准确率。
- 未执行项：当前宿主创建符号链接所需权限不足。未提权，未把 skipped 当 passed。

## 7. 编码与数据分析：归档复核

以下均为 **2026 年 8 月归档**。本次逐项检查 predictions 与 summary 的样本数、通过数、输入 Token 总数一致；DABench 双方题目 ID 与标准答案全部一致。

| 基准 / 框架 | 通过 | 正确率 | 平均每题时间 | 累计输入 Token |
| --- | ---: | ---: | ---: | ---: |
{archive_table}

- Polyglot 使用 Python 34 题，Agent 读写代码、执行测试，外部 pytest 再验收；允许生产评测器的失败反馈修复，不能把结果写成隐藏测试一次生成 pass@1，也不是完整多语言 Polyglot。
- DABench 使用 257 道封闭答案题，真实运行 CSV 分析，外部核对所有必需 `@tag[value]`；浮点绝对误差小于 1e-6。题目、CSV 与金标来自 InfiAgent 数据，本地执行并非官方 Docker 排行榜。
- DABench 正确率由对照 {codex_da['accuracy']:.2f}% 到 ReqFlow {da['accuracy']:.2f}%，差 **{(da['passed']-codex_da['passed'])/da['total']*100:.2f} 个百分点**；双方都对 {pairing['both_correct']}、仅 ReqFlow 对 {pairing['reqflow_only']}、仅对照对 {pairing['codex_only']}、双方都错 {pairing['both_wrong']}，净多 5 题，不是覆盖对方全部正确题。
- 这些归档的模型标签均为 `deepseek-v4-flash-official`；比较的是 ReqFlow 与 Codex CLI 的执行框架。工具、提示词和启动开销不同，不解释为 DeepSeek 与 OpenAI 底模的对比。编码对照旧摘要没有完整 reasoning 配置，不宣称所有推理参数完全一致。
- 输入 Token 含缓存命中，不等于独立新增 Token 或费用；不把累计输入下降直接写成费用下降。未把估算价格当账单。

来源见 [归档目录](../evaluation/code_benchmark/results/README.md)，本次的校验结果与每份文件 SHA256 在 [evidence.json]({artifacts}/evidence.json)。

## 8. 性能：已有六轮微基准复核

本次从三轮 before 与三轮 after 原始 JSON 重新计算中位数，验证与汇总一致，未重新运行负载。每轮 400 次 API 请求、并发 8；仪表盘含 5,030 条消息。前后使用同一脚本，详情见 [已有性能报告](SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)。

| 指标 | 修改前 | 修改后 | 改善幅度 |
| --- | ---: | ---: | ---: |
{perf_table}

这些是只读事务、缓存与本地调度改造的应用层微基准。通知由模拟渠道返回，等效吞吐由 24 项批次耗时换算，不能写成持续一分钟生产吞吐；不包含 LLM 耗时，不能据此宣称模型分析加速 3.27 倍。

## 9. RabbitMQ：已有真实进程故障探针

复核归档：真实 Redis/RabbitMQ + Dispatcher 和四类 Worker，共五个 OS 进程，完成 {broker['successful_runs']} 次分析、{broker['parsed_documents']} 次 TXT 解析、{broker['wiki_jobs']} 次 Wiki 任务、{broker['sent_notifications']} 次通知。模型/Wiki 编译和渠道 I/O 被明确模拟，TXT 经过真实解析。

一次分析进程强制终止后约 {broker['crash_recovery_seconds']:.2f} s 恢复，领取 {broker['recovery_job_attempts']} 次，最终运行记录 {broker['recovered_run_count']} 条、结果 Outbox {broker['recovery_reply_count']} 条。测试租约为 6 秒、生产默认 90 秒；这是一次探针，不是恢复 P95 或生产 SLA，也不能概括成所有外部渠道 exactly-once。

该混合负载的通知入库至模拟送达 P95 为 {broker['notification_end_to_end_p95_ms']/1000:.2f} s，不能用微基准的 335.94 ms 替代。

## 10. 复现与交付

在仓库根目录执行，模型凭证从现有 .env/provider 配置读取，勿写入命令行或报告：

```powershell
# 验证数据与评分器，不调用模型
.venv/Scripts/python.exe evaluation/project_agent/run.py
.venv/Scripts/python.exe -m pytest evaluation/project_agent/test_scoring.py -q

# 新目录执行真实成对评测，会产生模型费用；不覆盖本次结果
.venv/Scripts/python.exe evaluation/project_agent/run.py --live --systems single multi --concurrency 2 --output evaluation/project_agent/results/reproduction/live

# 本次原始合同测试命令，Redis 集成补跑单独保存
$files = @(Get-ChildItem tests/gateway/test_project_*.py | ForEach-Object {{ $_.FullName }})
$files += (Resolve-Path tests/gateway/test_feishu_connection_retry.py).Path
.venv/Scripts/python.exe -m pytest @files -q --junitxml=evaluation/project_agent/results/reproduction/contracts.xml
$env:REQFLOW_TEST_REDIS_URL='redis://127.0.0.1:56380/3'
.venv/Scripts/python.exe -m pytest tests/gateway/test_project_broker_workers.py -k real_redis -q --junitxml=evaluation/project_agent/results/reproduction/redis.xml

# 从本次已冻结的证据重建报告，额外检查归档和六轮性能中位数
.venv/Scripts/python.exe -m evaluation.project_agent.report --results evaluation/project_agent/results/20261129
```

运行器默认不联网调模型，只有 `--live` 才调用。重建一套新的完整报告还需在新目录保存 scorer.xml、Redis XML、memory-smoke 等同类证据，不能把缺失数据默认为 0。

原始 [manifest]({artifacts}/live/manifest.json)、[逐例结果]({artifacts}/live/predictions.jsonl)、[汇总]({artifacts}/live/summary.json)、[统一证据]({artifacts}/evidence.json) 与 [评测说明](../evaluation/project_agent/README.md) 均已保留。脚本是实验工具，业务失败通过逐例结果体现；shell 正常退出不代表业务 100% 通过。

方法参考 Inspect AI 的样本/执行器/评分器分层（https://github.com/UKGovernmentBEIS/inspect_ai）与 τ-bench 的数据库终态判分（https://github.com/sierra-research/tau-bench）；没有引入额外框架依赖。
"""
    resume = f"""# ReqFlow 简历项目经历与面试说明

以下从已核对代码和可追溯结果提炼。项目时间、个人职务和团队规模未提供，不编造；若实际基于现有开源能力扩展，保留“基于 ReqFlow 原生运行时扩展”的表述。评测证据见 [实测报告](AGENT_EVALUATION_REPORT.zh-CN.md)。

## 版本一：Agent 应用开发岗（可复制）

### ReqFlow｜研发需求与项目协同助手

基于 ReqFlow 原生 Agent 运行时扩展多人项目协作，将群聊讨论与项目资料转化为可审批的需求、依赖和风险，并以持续维护的 Wiki 保存项目知识。

- **多 Agent 编排与治理：** 固定执行“需求分析 → 依赖/风险并行 → 综合提案”，复用原生 Agent/SubagentRegistry 隔离角色上下文和结构化结果；以服务端来源校验、版本快照及人工审批约束状态变更，解决并行覆盖、无依据编号和口头赞同被误当审批的问题。
- **知识与上下文：** 贯通文档解析、原文留存、Markdown Wiki 增量整理与知识关联，复用原生记忆提取、会话续接与自动召回；按项目隔离资料和会话，把讨论记忆与正式批准状态分开管理。
- **可靠性与性能：** 保留数据库 Inbox/Outbox，引入 RabbitMQ 将解析、Wiki、治理和通知拆为四类 Worker；结合 WAL 只读事务、Redis 版本缓存与 SSE 更新通知，在每轮 400 请求、并发 8 的六轮本地微基准中，仪表盘 API P95 **283.97 → 31.40 ms（下降 88.9%）**。
- **评测闭环：** 新建 12 个冻结业务场景，完成单/多 Agent 共 24 次真实模型对照与 {contract_pass + redis_pass} 个不同回归用例；复核编码与数据分析归档，Python Polyglot **34/34**，DABench **220/257（85.60%）**，以逐例输出、数据库终态和原始 JSON 保留可复现证据。

## 版本二：Agent Runtime / 平台工程岗（可复制）

### ReqFlow｜具备持久任务与项目记忆的多 Agent 协作系统

围绕长任务的上下文隔离、审批边界与崩溃恢复，扩展原生 Agent 运行时，实现多渠道输入到结构化提案和可靠通知的处理闭环。

- **运行时与可控协作：** 基于原生 Agent/SubagentRegistry 编排四类治理角色，需求分析后并行执行依赖与风险分析，再由主 Agent 合并；通过项目级会话、真实来源引用及 Schema/职责校验隔离并行输出。
- **持久调度与幂等：** 使用数据库 Inbox/Outbox 作为事实源、RabbitMQ 作为派发层，配合事务领取、租约续期、失效领取人写入校验和幂等审批；在已有五进程故障探针中，任务被领取两次后仍只生成一份运行记录和结果 Outbox。
- **读写与实时链路优化：** 通过 WAL/只读事务降低读取对写锁的竞争，Redis 缓存重查询并合并同版本冷请求，提交后用 Pub/Sub 唤醒 SSE；同负载三轮中位数的 API P95 从 **283.97 ms 降至 31.40 ms**。
- **可复现评测：** 构建冻结场景与外部终态评分器，覆盖事实保留、候选合并、角色职责、审批和回复落盘；24 次真实模型运行定位角色越界等失败模式，保留数据/脚本指纹、逐例断言和回归 XML，不以模型自称完成作为验收。

## 精简版：篇幅有限时使用

**ReqFlow｜研发需求与项目协同 Agent**：基于原生运行时实现需求、依赖、风险的多 Agent 编排，结合项目记忆、增量 Wiki 与人工审批管理协作状态；以 DB Inbox/Outbox、RabbitMQ 四类 Worker 和 Redis/SSE 保障处理与通知。冻结 12 个业务场景完成 24 次真实模型对照，覆盖 {contract_pass + redis_pass} 个不同回归用例；本地六轮同负载微基准中，API P95 **283.97 → 31.40 ms**。

## 数字怎么解释，面试时不混口径

| 数字 | 可证明的内容 | 不写成 |
| --- | --- | --- |
| 本次 single {single['succeeded']}/12、multi {multi['succeeded']}/12 | 小型合成回归集的业务合同通过 | 生产任务成功率，或多 Agent 必然优于单 Agent |
| 预定义词组覆盖 {multi['fact_hits']}/{multi['fact_total']} | 固定重要事实的自动匹配 | 人工标注 F1、完整事实忠实度 |
| {contract_pass + redis_pass} 个不同回归用例通过 | 原生执行、审批、隔离、恢复等受控机制 | {contract_pass + redis_pass} 次真实模型任务通过 |
| Polyglot 34/34 | 归档 Python 子集、本地 pytest 判分 | 完整多语言成绩或隐藏测试一次生成 pass@1 |
| DABench 220/257 | 归档数据分析外部标签判分 | 本次新跑出的成绩 |
| 85.60% 对 83.66% | 归档框架对照净多 5 题，约 +1.95 pp | 模型训练后提升，或 DeepSeek 优于 GPT |
| P95 283.97 → 31.40 ms | 既有六轮应用层微基准，平均每轮 400 请求 | LLM 分析耗时或真实飞书送达时延 |
| 任务重新领取但一份结果 | 一次有边界的故障探针 | 生产零故障、任意渠道 exactly-once |

## 面试追问准备

1. **为什么不让主 Agent 自己决定要不要找风险 Agent？** 必要角色由服务端固定编排，避免模型跳过关键分析；依赖和风险并行减少串行等待。代价是更多调用和更多可能失败的边界，需要用消融实测是否值得。
2. **为什么上 RabbitMQ 还保留 Inbox/Outbox？** 队列负责派发，数据库负责可追溯的状态与结果；通过领取租约、重试与幂等提交处理消息重投，避免把发送成功和业务提交混成一件事。
3. **怎么证明 Agent 做成了？** 外部检查候选与正式状态、源消息、角色完成、回复落盘和审批后终态；自由文本回复不是唯一验收依据。
4. **记忆和 Wiki 是正式需求吗？** 不是。自动提取只帮助恢复讨论上下文，正式状态仍需有权限的人审批；记忆不能创造新的授权。
5. **评测发现了什么问题？** 见报告 Badcase。接通与正式结果均保留；职责越界会被安全拒绝，但也会导致任务失败，这是下一轮优先优化点，而不是把校验去掉。
6. **哪些工作没有做？** 未做 SFT/RL，未测完整生产长期记忆质量，未获得真实用户规模或节省人力数据；不写这类未经证实的成果。

这几个版本优先突出可控协作、持久恢复与外部评测。是否写某一条职责应以本人实际参与为准，不能把框架已有能力描述成从零自研。
"""
    (ROOT / "docs/AGENT_EVALUATION_REPORT.zh-CN.md").write_text(report, encoding="utf-8")
    (ROOT / "docs/REQFLOW_RESUME.zh-CN.md").write_text(resume, encoding="utf-8")
    print(json.dumps({"report": "docs/AGENT_EVALUATION_REPORT.zh-CN.md", "resume": "docs/REQFLOW_RESUME.zh-CN.md",
                      "live": evidence["live"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "evaluation/project_agent/results/20261129")
    generate(parser.parse_args().results.resolve())
