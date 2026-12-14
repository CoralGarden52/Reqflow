# ReqFlow 上下文复盘与 Skill 自进化

用户纠正由模型结合任务和执行证据判定，不再通过 `remember`、`never`、`下次请先` 或负面词语直接生成经验。引用、示例和日志中的相同文字，也必须经过复盘才能进入经验库。

## 参考 Hermes 的部分

本次参考本地 `D:/github/hermes-agent/agent/background_review.py` 中的 `_SKILL_REVIEW_PROMPT`、`build_cache_parity_fork()` 和 `_run_review_fork()`：独立复盘对话与工具证据，提炼任务类别级的方法，避免把一次失败、临时环境问题或未验证的尝试固化为 Skill。

ReqFlow 保留自己的经验卡和 Skill 生命周期，没有移植 Hermes 的完整 Agent fork 或任意技能编辑工具。默认后台复盘使用独立模型副本；复盘输入通过独立的 system/user 消息传入，不改写主会话历史。

## 实际链路

```text
on_agent_start：保存前轮用户任务和助手回答
  → on_tool_end：采集本轮有序工具参数、结果与错误标记
  → on_agent_end：附加当前反馈、本轮回答，按用户和会话缓冲
  → 边界触发 LLM 复盘：是否纠正、是否可复用、证据和置信度
  → 分类事件写入 events.jsonl
  → 满足置信度和持久化条件的纠正生成经验卡
  → 经验去重、生命周期管理、筛选候选
  → LLM 根据候选及相关证据判断是否生成 SKILL.md
  → Shadow / Draft → 使用记录 → 检查点评估 → 晋升、修改或回滚
```

### 为什么在开始时保存前轮上下文

Runner 在调用 `on_agent_end` 前已将当前用户消息和助手回答追加到工作记忆。结束时再取最后一条助手消息，会将本轮修正后的回答当成用户正在纠正的前轮回答。

因此 Hook 在 `on_agent_start` 保存前轮任务与回答，结束时将它们与当前反馈、本轮执行结果配对；即使工作记忆已追加消息，也不会改变复盘依据。

### 模型判断与确定性约束各负责什么

- **模型负责语义判断**：用户是否在纠正、是否为跨任务可复用的方法、工具证据是否支持该解释。间接反馈也可被识别；出现纠正词语不自动代表纠正。
- **代码负责持久化约束**：校验批量结果结构和轮次索引，使用既有置信度门槛、持久化目标与经验去重机制；不合法响应或模型失败不会退回关键词识别。
- **工具事件仍然确定性采集**：工具错误与成功轨迹是执行事实，继续通过原有采集开关记录。移除的是用固定短语替代语义判断的纠正识别分支。
- **Skill 生成仍受证据约束**：重复次数只用于筛选候选，不强迫安装。模型可返回 `ignore`；已有同类技能优先复用。生成结果继续经过现有格式校验及配置的生命周期准入检查。

复盘工具证据最多保留最近 20 次调用，单条参数和结果分别限制为 600、1,000 字符，并使用现有脱敏函数处理后再传给复盘模型。本轮回答限制为 1,600 字符。这个摘要是复盘材料，不替代完整会话日志。

## 触发与配置

`DeepAgent` 默认开启工具错误和用户纠正采集；`ExperienceConfig` 作为 SDK 配置时各采集开关默认关闭，需要调用方显式开启。

默认纠正复盘策略仍为：

| 配置 | 默认值 | 含义 |
| --- | --- | --- |
| `judge_every_n_turns` | `10` | 累积有前轮回答的反馈后批量复盘 |
| `judge_min_seconds_between` | `60` | 按用户限制复盘频率 |
| `judge_background` | `True` | 后台使用独立模型副本 |
| `judge_timeout` | `60.0` | 单次复盘超时，单位秒 |
| `feedback_confidence_threshold` | `0.8` | 持久化纠正的置信度门槛 |
| `skill_upgrade` | `None` | 默认不自动生成或安装 Skill |

压缩前的 `on_pre_compact()` 和退出前的 `agent.flush_pending()` 会处理本会话的缓冲，并等待已派发的后台复盘。单纯出现“记住”不会绕过批量策略立即写卡。

需要每轮同步复盘并显式开启 Shadow Skill 时，可将以下配置传给现有 `DeepAgent(..., experience_config=config)`：

```python
from reqflow.agent.config import ExperienceConfig, SkillUpgradeConfig

config = ExperienceConfig(
    capture_tool_errors=True,
    capture_user_corrections=True,
    capture_success_patterns=True,
    judge_every_n_turns=1,
    judge_min_seconds_between=0,
    judge_background=False,
    skill_upgrade=SkillUpgradeConfig(mode="shadow"),
)
```

同步复盘会增加本轮等待时间，适合需要立即观察经验和 Skill 反馈的场景。后台批量复盘的纠正写入可能晚于本轮 LearningReport 和 Skill 检查；确认异步写入应检查经验事件及经验卡，不能把当前报告中的零计数当作最终结果。

## 代码入口

| 位置 | 职责 |
| --- | --- |
| [agent/hooks.py](../reqflow/agent/hooks.py) · `ExperienceCaptureHooks` | 上下文快照、工具证据、批量复盘、分类持久化和 Skill 生命周期衔接 |
| [memory/batch_judge.md](../reqflow/prompts/memory/md/batch_judge.md) | 基于上下文和执行证据的批量复盘指令 |
| [memory/feedback_classify.md](../reqflow/prompts/memory/md/feedback_classify.md) | 单条反馈分类入口使用的语义复盘指令 |
| [experience/compiler.py](../reqflow/experience/compiler.py) | 已判定经验的结构化编译和去重标识 |
| [experience/skill_spawn.md](../reqflow/prompts/experience/md/skill_spawn.md) | 依据证据生成可复用技能，允许忽略候选 |
| [experience/skill_upgrade.py](../reqflow/experience/skill_upgrade.py) | Skill 候选、生成、使用记录、晋升与回滚 |

## 验证

[test_contextual_review.py](../tests/experience/test_contextual_review.py) 使用模拟模型和真实临时 Workspace 验证：引用不直接入库、间接纠正入库、前轮快照、工具证据顺序与脱敏、输入大小限制、低置信度和错误响应、会话隔离、批量触发、压缩前处理、后台模型隔离，以及经验继续进入 Skill 候选。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/experience tests/skills tests/agent/test_hooks.py tests/agent/test_hooks_extended.py tests/agent/test_auxiliary_router.py -q --tb=short -o addopts= -o log_cli=false
```

自动化测试验证控制流程与落盘结果；真实模型对纠正识别和技能质量的效果，需要使用固定对话集单独评估，本次没有生成新的质量指标。

本次新增 22 个上下文复盘测试用例。4 个引用/单条分类用例已在修改前的 Hook 上复现失败，修改后通过。相关回归共 372 项通过；当前 Windows 主机创建符号链接返回 `WinError 1314`，因此最终回归排除了 `test_skill_installer.py` 中依赖该权限的 2 项既有用例。
