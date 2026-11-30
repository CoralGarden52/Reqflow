# Agent / 大模型开发简历：项目经历提取与指标写法总结

> 说明：本文件根据用户上传的 3 份 PDF 简历与 8 张简历截图整理。  
> 对截图中被遮挡或分辨率不足、无法可靠辨认的内容，以“[图片局部模糊/遮挡]”标记，不擅自补全。  
> 本文分为两部分：**项目经历原文整理** + **简历项目写作套路与指标优先级**。

---

# 一、项目经历文本提取

## 1. 零售电商多轮 Tool-Use Agent 后训练系统

**项目背景：** 基于 τ²-bench Retail 场景，以 Qwen2.5-3B-Instruct 为基座，构建覆盖数据清洗、LoRA SFT、vLLM + veRL GRPO、复合奖励及自动化评测的 Agent 后训练系统。

- **项目基座：** 自主搭建 agent harness，与 tau-bench orchestrator 环境适配，实现多轮对话上下文管理；与 veRL 训练框架适配，针对多轮工具交互中的 Token 前缀不一致问题，实现逐决策训练表示、跨决策 Advantage 共享，保证 Microbatch 切分下的 Loss 与梯度一致性；修正 veRL 框架与 vLLM 的 logprob 训练不一致问题。
- **数据处理：** 对 Areal SFT 数据集进行数据清洗，并修改 τ²-bench policy，引入多工具调用数据，隔离混合工具输出数据。按对话来源 9:1 划分 train/val；按业务类型等维度类别配额，等比例精简抽样得到代表性数据 5500 条。对于 Areal RL 数据集按类型和状态修改等情况分层，train/val/test 处理得到 448/30/85 任务。
- **评测构建：** 构建 85 条测试集，Evaluator 对比数据库终局状态记录任务通过 Pass@1 指标，额外统计正常结束率、Agent Error 等指标；对 Test 集生成 85 条冻结的 Rubric，LLM-as-Judge 五维度打分。分别对 Base、SFT、GRPO 结果进行评测对比，初步得到 Pass@1 分别为 2.3%、41.2%、42.3%。
- **Reward 设计：** 构建分段式复合型 Reward，解决 τ-bench 原生 R0 稀疏奖励问题，引入过程动作奖励 `R_action` 与结果数据库状态奖励 `R_state`，引入违反 policy 状态检测与错误调用惩罚。
- **算法改进与最终结果：** 针对 GRPO 全失败组过多、有效训练信号不够充分的问题，扩大 `R_state` 覆盖任务类型，回流 Badcase，定位首个出错动作，由教师模型接续，形成 198 条修正轨迹用于 SFT 迭代。引入 DAPO 动态组过滤，使用 Dr.GRPO 降低失败补偿奖励噪声；训练 300 steps 后最终在 85-test 集上 Pass@1 从 SFT 后的 **41.2% 提升至 52.9%**，正常结束率从 SFT 后的 **78.8% 提升至 84.7%**。

---

## 2. 电商智能客服与售后协同系统

**技术栈：** Python、LangGraph、LLM、RAG、FastAPI、MySQL、Redis、Human-in-the-loop

**项目背景：** 面向商品咨询、订单查询、物流跟踪和退换货等高频场景，解决知识检索、业务工具调用与人工审核之间的协同问题。

**主要职责：**
- 基于 LangGraph 设计多 Agent 工作流，拆分意图分流、商品顾问、订单处理、售后处理和风险审核角色，实现动态路由、Handoff 与共享 State。
- 负责商品及售后政策知识库的检索链路，完成文档切分、Embedding、向量召回与 Rerank，为商品推荐和售后判断提供依据。
- 封装订单、库存、物流和退款工具，将退款时限、订单状态等规则写入确定性流程，并加入跨 Agent 校验、人工审批与 Checkpoint 恢复机制。

**项目成果：**
- 实现从意图识别、知识检索、业务工具执行到结果校验和人工审批的完整处理闭环，并通过 FastAPI 对外提供服务接口。
- 系统覆盖商品咨询、订单查询、物流跟踪和退换货四类核心场景，使高风险操作具备可暂停、可确认和可恢复能力。

---

## 3. 智能运维故障诊断与处置系统

**技术栈：** Python、LangGraph、LLM、MCP、FastAPI、MongoDB、Docker、Human-in-the-loop

**项目背景：** 面向告警分析、日志查询、指标排查和工单处理场景，解决人工排障步骤分散、工具接口不统一以及高风险操作需要审核的问题。

**主要职责：**
- 使用 LangGraph 将排障过程拆分为事件分析、工具调用、结果推理和任务执行节点，通过 State 维护任务上下文与节点状态。
- 设计 Tool Calling 与 MCP 接入层，统一封装日志查询、指标分析和工单处理工具，并将执行结果结构化回传推理节点。
- 使用 MongoDB 保存告警事件、工具结果和执行记录，结合 Checkpoint 实现状态持久化，使用 FastAPI 提供任务创建、状态查询和结果返回接口。

**项目成果：**
- 完成从告警输入、工具排查、原因推理到处置执行的 Agent Harness，并通过 Docker 完成服务封装与环境隔离。
- 实现高风险动作执行前暂停并等待人工确认，确认后从原节点继续运行；异常中断后可恢复任务，执行过程可追踪。

---

## 4. ChatBI 企业级自然语言查数系统

**技术栈：** Dify 1.19、DeepSeek-V3、Qwen3.5-4B、bge-m3、MySQL、Docker

**项目描述：** 面向业务人员，打通“中文提问 → SQL 生成 → 口语化解读”全链路。三代工作流迭代，逐步把准确率与延迟从“能跑”拉到“可评测”。

- **双模型路由与数据边界：** SQL 生成走云端 DeepSeek-V3（入参仅表结构）；结果解读走本地 Qwen3.5-4B（承载客户姓名、金额等真实数据），业务数据不出内网，本地推理由单次查询 80s 耗时、启动期延迟退隐患。
- **三代工作流演进（7 → 9 → 16 节点）：** V1 用本地 4B，靠 8919 字符长 Prompt（全量表结构 + 11 条规则 + 9 示例）；V2 换云端 V3，表结构交给 RAG 检索，Prompt 压到 543 字符；V3 增加实体探测与 SQL 重写两条纠错回路。
- **评测体系与过拟合自省：** 初版 14 条用例 100% 通过，复查发现 6 条与 Prompt 示例高度重合，重设 10 条留出集后真实准确率约 70%；据此建立留出集 / 对抗集 / 常规集三级评测，ReAct 版 18 例通过 17 例，平均响应 14.6s。
- **两个隐蔽 Bug 定位：** Code 节点误信值为空的 JSON 字段，把所有数据的查询判断为空并错误触发纠错回路；修复后平均响应约 13.2s。两个 LLM 节点 `num_ctx` 不一致（14096 / 4096）导致存溢出到 CPU，统一为 4096 后 **65.6s → 19.1s（约 3.4×）**。
- **业务口径与容错：** 拆分“按时间 / 按商品分类 / 按客户”三种求和场景，隔离 `pay_amount` 与 `subtotal`，规避多表 JOIN；Python 节点实现 success / empty / error 三态校验与三层兜底。复盘 12 个错例，仅 2 例属模型能力问题，其余为上下文、规则遗漏、数据缺陷或配置错误。

---

## 5. 企业知识库 RAG 检索质量优化

**技术栈：** Dify 1.19、Ollama、bge-m3、pgvector、Python

- **问题定位：** 知识库出现“问某个技能检索不到”。导出全部 81 个分段后发现 PDF 转文本时句子被物理换行切断，碎片问题严重，把正确段落挤出 top-k。
- **方案设计：** 写规则化重建脚本（合并断句、识别章节标题、按语义区块重组），把 **81 个碎片重组为 18 个完整段落**（平均约 160 字），不引入额外模型；再以父子分段导入（18 父段 / 51 子段），子段负责匹配，父段负责生成。
- **评测与消融：** 自建 32 题测试集，Hit@6 由 **72.4% → 89.7%**，top_k=15 达 100%；Rerank 使 **MRR 0.52 → 0.77** 而 Hit@k 不变，据此判定剩余失败属召回缺失而非排序问题；纯关键词检索仅 9.4%。
- **配置冲突与性能基线：** Rerank 把分数区间由 0.4–0.6 压到 0.01–0.26，与原 0.5 阈值冲突导致检索全空；经 5 组配置对比，匹配命中率 48.3%，关闭阈值后升至 **93.1%**。检索 P95 54ms（rerank 536ms），端到端仅占 1.2%；据此把重心从检索转向推理，并将推理耗时由 **59s → 1.5s**。

---

## 6. 工业互联网数据应用创新项目（B-EP2）

**技术栈：** Python、Pandas、Matplotlib

- **指标定义与异常识别：** 梳理设备 OEE、能耗强度等运营指标并定义计算口径；用 Pandas 清洗设备运行与能耗数据，定位高能耗时段与异常设备，输出趋势 / 对比图与周期性报告支撑运维排查。
- 其余内容在截图中未完整展示。

---

## 7. RepoHarness —— 面向代码审查与缺陷修复的 Coding Agent Harness

**时间：** 2026.05—2026.08

**项目简介：** RepoHarness 源于日常阅读 GitHub 开源仓库中的 Issue 和 Pull Request 时对开发协作流程的观察。基于这些场景，从零设计并实现面向仓库的 Coding Agent Harness，将仓库探索、工具执行和反馈处理抽象为共用运行时，并针对不同任务设置交付条件，最终产出经过测试验证的修复补丁或审查报告。

**技术栈：** Python、Pydantic、Docker、Tool Calling、OpenAI / Anthropic SDK、JSONL

- **Agent Loop 与工具执行：** 基于 ReAct 范式实现 Agent 多轮执行循环，基于原生 Tool Calling，将 OpenAI 和 Anthropic 响应归一为 ModelResponse；由 ToolRegistry 完成 Pydantic 参数校验、工具分发与结果封装，以 ToolResult 统一执行结果及错误反馈，实现预算感知的任务收尾机制。
- **上下文会话管理：** 设计任务约束、版本代状态、历史压缩、结果归档 4 层上下文管理机制，基于可配置 Token 预算压缩旧工具正文，保护近期完整工具批次；尚未送达模型的结果及未解决错误，对大工具输出生成结构化预览。
- **工具权限与 Docker 沙箱：** Hook 实现模式工具授权，结合路径校验、敏感配置保护和编辑范围限制，将代码修改约束在独立工作副本；构建资源受限的 Docker 测试沙箱，支持 Agent 自主选择测试目标、超时终止与容器回收等。
- **Trace 追溯与故障处理：** 以运行 ID、模型请求轮次和工具调用 ID 关联执行链路，保存 JSONL 事件与逐轮会话快照；关联 Token 用量、请求耗时和重试过程，实现 API 错误分类、指数退避、截断响应有限恢复及校验失败反馈修正。
- **评测设计与效果验证：** 筛选开源仓库中的真实 Issue 与 PR，自建包含 **12 个缺陷修复 fix 任务、8 个代码审查 review 任务**的评测集。Fix 解决 **12/12** 个任务，FAIL_TO_PASS 通过 **15/15**，PASS_TO_PASS 通过 **505/505**；Review 采用 LLM-as-a-Judge 评判，测得 **Precision 73.53%**。

---

## 8. RetroGraph —— 基于 LangGraph 的 Agentic RAG 电商智能客服系统

**时间：** 2026.08—2026.11

**项目简介：** 针对传统 RAG 在复杂问题处理中存在的检索策略固定、证据不完整等问题，基于 LangGraph 构建 Agentic RAG 智能检索系统，实现自主检索决策，以电商售后为应用场景，集成政策问答、产品指南检索、订单查询等功能。

**技术栈：** Python、LangChain、LangGraph、RAG、Milvus、FastAPI、Vue 3

- **Agent 编排与业务路由：** 设计基于 LLM 动态检索的请求路由，解析意图识别，分流至直接回答、单项检索、多项检索、澄清、拒答、工具调用 6 类路径，在 60 道标注意图用例上独立评测，路由准确率 **98.33%**。
- **混合检索与上下文构建：** 设计并实现 Hybrid Retrieval，自建 **200 篇有关售后政策和使用说明的文档**，使用三级父子分块切片策略，BGE-M3 稠密向量与 BM25 稀疏向量双路召回，利用 Docker 部署的 Milvus 向量数据库进行存储，并通过 RRF 融合、父子分块合并和 Reranker 精排组织证据。
- **复杂检索证据补全：** 基于 LangGraph 扩展多政策问题处理流程，对于路由判断的复杂检索问题，利用 LLM 拆分为最多 5 个相关要点，逐项检查要点覆盖情况。针对缺失要点执行最多 2 轮补充检索，对仍缺乏依据的结论提示不确定性。
- **业务工具与多轮记忆：** 接入 SQLite 演示业务库，封装订单、商品、库存及退款进度等 8 类只读查询工具。采用近期对话、历史摘要和结构化事实组织模型上下文，保留完整会话归档，处理订单切换及用户信息更正。
- **检索评测与效果验证：** 搭建检索、生成和端到端三层评测，自建人工标注评测集。检索侧在 **170 道评测集**上对比 Dense/Hybrid/Hybrid+Rerank，Recall@5 由 **84.31% 提升至 88.73%**，MRR@5 由 **76.27% 提升至 82.37%**；生成侧在 **180 道评测集**上进行同模型对照，加入检索证据后，LLM 裁判通过率由 **25.66% 提升至 80%**；端到端侧在 **74 道评测集**上路由正确率 **83.78%**，路由正确后的任务通过率 **82.26%**，端到端通过率 **68.92%**。

---

## 9. DeerFlow：Long-Horizon Agent Harness 架构升级

**项目简介：** 开源 Long-Horizon Agent Harness 项目，能够研究、编码与创作，内置 AIOSandbox 沙箱化执行环境、可插拔 Skill 体系、跨会话长期记忆、动态 Sub-agent 调度与系统性 Context Engineering，可处理多层级 long-horizon 任务。

**职责：** 作为项目 owner / 核心作者之一，主导 1.0 到 2.0 的架构升级与迭代。

### 1.0：Multi-Agent + ReAct 风格 Agent

`Coordinator（意图识别） → Planner → Research Team（Researcher / Coder 支持 MCP 动态扩展外部工具） → Reporter（汇总上下文生成最终报告）`

Prompt 由 OpenAI Meta Prompt 生成。

### 2.0：Agent Teams Harness + Middleware Chain + Skill System + Context Engineering

- **Agent Teams Harness：** 相比 1.0 节点固定流水线，2.0 改为单一 Lead Agent 统一决策；`system_prompt` 动态写入当前启用的 Skill 列表、跨会话持久化记忆，Sub-agent 并发规则组装；Lead Agent 通过 `task` 工具触发 SubagentExecutor 新起独立 Agent 实例；调度与执行双线程池分离，最多 3 并发 / 单任务超时 900s；Sub-agent 继承父线程目录与复用父沙箱，每步实时推流至前端，完成后压缩摘要回传 Lead Agent。
- **Middleware Chain：** 1.0 上下文压缩 / 沙箱 / 记忆逻辑散落各处；2.0 抽成 **11 层有序流水线**，新增或修改能力只动对应层。Agent 推理代码零改动。链路包含：`ThreadData → Uploads → Sandbox → DanglingToolCall → Summarization → Todo → Title → Memory → ViewImage → SubagentLimit → Clarification`。
- **Skill System：** 每个 Skill 是一个目录，包含 `SKILL.md`；`system_prompt` 只注入索引，Agent 按需 `read_file` 渐进加载，避免全量注入 token 爆炸；支持自定义 Skill，`custom/` 下新增目录即可扩展。
- **Context Engineering：**
  - Write：中间结果写入文件系统，索引 / 规则等轮注入 `system_prompt`；
  - Select：按 token 预算从 `memory.json` 裁剪注入记忆，Skill 按需读全文；
  - Compress：超限调用 LLM 压缩历史 + 异步提炼结构化记忆；
  - Isolate：Sub-agent 仅见任务描述，结果摘要回传，并通过 `thread_id` 隔离。

---

## 10. AgentScaling for SFT & RL：多模型轨迹合成与训练基础设施

**方向：** MultiModel Relay + Multi-Scaffold Diverse Trajectory Synthesis Pipeline

**背景与目标：**
- 单一模型轨迹风格单一，易过拟合。借鉴 “Mix Diverse GPTs”，引入多种 scaffold 提供风格不同的轨迹、artifacts 生成任务上混合训练已验证有显著收益；目标是规模化合成覆盖多 scaffold 的高质量多样化轨迹。
- 针对 Claude Opus 4.6 连续失败 3 次以上的难题，用接力和定位策略提升通过率，降低重复推理成本。

**职责：** 项目 owner，完全负责从 0 到 1 设计并落地系统架构与技术链路（CLI：`relay run → export`）。

- **多 scaffold 统一适配：** 统一 Agent 接口接入 10+ scaffold（Codex / Claude Code / Cline 等），新增 scaffold 实现统一 `run / get_answer` 接口即可接入。
- **relay run 执行引擎：** 同一 Docker 容器内多 LLM 顺序接力，共享代码现场。切换策略分三阶段交接：规则压缩历史为约 12k 结构化文本 → LLM 以 gold patch 为隐藏目标生成 RFC（复盘）+ Plan A/B/C → 裁剪对话为首条任务描述 + handoff 消息作为下一模型输入；可选每轮 Test-in-Loop 提取 patch 评测，通过则提前退出，失败则注入失败报告给下一模型。续跑时从 checkpoint 恢复仓库 patch 与对话，从上一模型继续。针对反复失败阶段，通过 SWE-Replay 论文共提失败策略：维护历史轨迹 Archive，从关键中间步骤分叉，多 scaffold 轨迹执行场景重试，避免全量重跑。
- **Benchmark 指标：** SWE-Bench 系列难题通过率较全量重跑提升 **250%+**，单任务推理成本（API 与时长）降低约 **30%+**，scaffold 混合轨迹覆盖 10+ 种风格。
- **上下文压缩 + Checkpoint 续跑：** 超 180k token 触发 Micro Compact，超 250k token 触发 LLM 兜底；每轮 checkpoint，中断后可从上次模型续跑。

---

## 11. Agent Tracer Evaluation for SFT & RL

**方向：** Trajectory Diagnosis + Rubric Eval and Wash Pipeline

**背景与目标：**
- 多模型 MultiSWEBench 完成率接近，但 Agentic 能力（规划 / 工具链效率 / 错误恢复 / patch 质量）参差不齐；目标是用 Rubric 评判标准逐 check 打分，筛选高质量轨迹片段用于 SFT / RL 训练。

**职责：** 项目 owner，完全负责从 0 到 1 设计并落地系统架构与技术链路（CLI：`evaluate run → wash → export`）。

- **LLM-as-Judge 评估引擎：** 按 check 类型分组 batch，减少 API 调用；规则类 check 零 LLM 直接判断；失败时回退逐条补全；支持多模型投票；遇 429 自动退避重试，并发数与请求频率双重限流。
- **Failure Onset 定位：** Agent 失败根因往往定位在相关代码证据但无法正确解释并转化为行动（Evidence-to-Action Gap）；通过将 Rubric check 逐步骤打分定位到具体轮次，自动识别 failure onset（首次出现错误决策的步骤），过滤 onset 后的级联失败片段，只保留 onset 前的高质量决策轨迹用于训练。
- **轨迹压缩：** 逐轮按内容类型差异化截断；超 180k token 触发 micro-compact，超 250k token 触发 LLM 总结兜底，保留首条 USER 消息与失败报告。
- **增量续跑 + wash / export：** 自动增量补全未完成 check；按 CSR / ISR / Score / Effective Action Ratio（有效工具调用占比）多维 Top-K 筛选 + 早期质量评估，导出 pkl 格式。
- **Benchmark 指标：** Agentic Rubric 模型区分度 **35%**；Failure Onset 定位后高质量决策片段占比提升，用于 SFT / RL 的轨迹通过率与 patch 质量显著优于未筛选基线。

---

## 12. SWE 等系列 Benchmark 评测服务化改造

**方向：** 接入字节云 AIPaaS 容器平台

- 将分散的本地评测接入 AIPaaS 云容器统一入口：`spec 配置 → CreateSession 申请隔离容器 → 还原仓库 / Agent 现场 → 复现 → diff 送测 → 异步轮询 → 返回结构化结果`，供企业服务按需调用。

---

## 13. 声明式 Agent 编排框架

**实习方向：** AI 应用后端工程

- 针对多场景 Agent 重复编码、工具组装繁琐的痛点，基于 **Google ADK + Spring AI** 自研 YAML 声明式装配底座；设计策略树解析与 Spring 动态 Bean 注册机制，实现模型、提示词、工具与插件的生命周期管理与热插拔。
- 新业务 Agent 接入周期由 **3–5 天压缩至约 4 小时**，底层支撑课件生成、交互答疑等 **6 个核心 Agent 实例**。

---

## 14. 高可靠长链路生成管线

- 负责分钟级多阶段课件生成管线：`大纲生成 → slide / quiz / interactive 动态路由 → 动作与 TTS 补全`。
- 针对 LLM 长耗时调用易超时与故障重试浪费，基于 **PostgreSQL 设计场景级 Checkpoint 状态流转与断点续跑机制**，结合 CAS 版本认证、租约续期与 Fencing Token 防并发脑裂，实现崩溃实例秒级自动接管且历史节点 0 重复调用。
- 生成成功率达 **99.4%**，规避约 **35% 冗余 Token 浪费**。

---

## 15. 基于 GraphRAG 的前置补学链路

- 针对传统向量 RAG 在知识层级推导上“只知相似、不知因果”的缺陷，基于 LangGraph 构建图谱抽取流水线，集成 Schema 强校验、失败 Chunk 定向重试与 HITL 人机协同审核。
- 累计入库实体 **3000+**、关系 **1.5 万+**。
- 通过 Neo4j Cypher 多跳拓扑检索精准溯源前置薄弱知识点，路径推荐准确率提升 **18.5%**，幻觉率下降 **32%**。

---

## 16. 多 Agent 竞品分析系统

**项目简介：** 构建由 Discovery、Collector、Analyst、Writer、QA 五类 Agent 协同的自动化竞品分析系统，通过结构化协议完成情报采集、推导演绎与报告生成，引入 QA 反馈闭环驱动局部返工。

**技术栈：** Python、LangGraph、Pydantic、SSE、Langfuse、Playwright

- **多 Agent 状态机编排与自愈路由：** 基于 LangGraph 构建 5 节点协作工作流，将 QA 质检反馈精准路由至对应 Agent；返工时按字段级缺陷传递修复指令，支持增量补全并设计最大迭代轮次与熔断策略，杜绝死循环。
- **Claim 级证据链与防幻觉约束：** 构建 Claim 级事实溯源链，强制分析结论绑定原始网页证据索引与 URL，基于 Pydantic Schema 强类型约束输出竞品档案，核心结论溯源可达 **100%**。
- **多级深交采集与增量证据池：** 实现 `Firecrawl → 异步 HTTP → Playwright` 无头浏览器三级自动降级采集；返工时保留历史 Claims 并自动去重，批量抓取性能提升 **40%**。
- **全链路可观测与 Benchmark 评测：** 基于 SSE 实现执行日志与思考过程流式推送，接入 Langfuse 全链路追踪 Token 用量与耗时；构建覆盖 **6 个竞品、24 个标准任务、84 组配对实验**的评测框架，消融实验验证闭环审核使有依据结论率提升 **28 个百分点**，局部增量重做降低 **30% 冗余 Token**。

---

## 17. ElsePage —— Reading Agent & Personal Knowledge System

**技术栈：** Swift / iOS / Agent Runtime  
**性质：** 独立开发

面向传统阅读器难以沉淀长期思考、通用 Chatbot 缺少真实阅读上下文的问题，独立开发 local-first Reading Agent，将书籍原文、阅读位置、批注、历史 Reflection 与长期 Memory 组织为可检索、可追溯、可持续演化的 Agent Context，形成 `Read → Reflect → Discuss → Remember → Reconnect` 产品闭环；工程包含 **13 个模块、356 个自动化测试全绿**。

- **Context Engineering：** 针对固定 Prompt 难以判断本轮需要哪些 Context，而让 LLM 自由调用 Retrieval 又难以控制数据范围和成本的问题，引入 `Semantic Planning → Validation → Policy Compilation → Context Assembly Pipeline`。LLM 负责 Intent / Query / Scope 等语义决策，Deterministic Layer 统一裁决数据可用性、Retrieval Strategy、Context Budget 与 Response Policy，并提供规则化 Fallback，使上下文路由具备可测试、可审计、失败可降级的工程边界。
- **Hybrid RAG：** 针对整本 EPUB 无法直接放入 Context Window、普通 Top-K 又可能召回未读章节的问题，从零实现 `Parent/Child Chunking → BM25 + Vector Retrieval → RRF Fusion → Cross-encoder Rerank → Small-to-Big Expansion`；以小粒度 Child Chunk 提升 Retrieval Precision，Parent Chunk 补充生成上下文，并在 Lexical / Semantic / Expansion 多阶段强制 read-so-far Boundary，实现跨章节语义召回的同时从 Retrieval Layer 阻断剧透内容。
- **Long-term Memory：** 针对用户的反思、疑问与观点长期散落，普通 Conversation Memory 又容易退化为不可解释的摘要的问题，设计 Thought / Question / Memory 三类长期记忆，并为其建立 Evidence、Relation 与 Revision；每次反思后由 LLM 提出更新建议，再经过规则校验后写入，并保留观点演化的历史版本，使 Agent 的长期记忆具备证据来源、修订能力与持续演化能力。
- **Agent 可靠性与可观测性：** 针对移动端模型调用可能出现超时、取消、输出截断、Provider 异常和重试重复等问题，自研有界 Agent Runtime，通过调用次数、执行时间、输出长度三重预算及幂等机制控制模型调用；同时固化 Evidence → Generation → Citation → Local Validation 可追踪链路，并记录 Context Routing、检索、预算、Fallback 与长期记忆更新等关键过程，使 Agent 行为可恢复、可追踪、可定位问题。

---

## 18. PR 研发风险治理：自进化多智能体代码审查 Harness 系统

**时间：** 2026.03—2026.07  
**角色：** 核心开发

**技术栈：** Python、Harness、Agent Runtime、Multi-Agent、Redis Streams、PostgreSQL、SQLite、Docker、Prometheus

**项目简介：** 针对研发流程中 Pull Request 提交环节的风险管控与安全修复场景，搭建可自进化的 Multi-Agent 代码审查 Harness 系统，端到端完成代码风险识别、证据核验、安全缺陷修复、结果校验与自动化评估，依靠反馈闭环驱动 Prompt 与 Skill 能力受控迭代演进。

- **高可用 Runtime Harness 与全链路 Trace：** 统一托管任务状态，基于 ReAct 范式自研有界 Agent 执行循环；容错调度层面实现 Checkpoint、指数退避重试、死信队列、断点续跑以及步数 / 时间双预算管控；可观测侧记录 Agent 交互信息与状态流转，生成完整链路 Trace，支持链路回放、评测复现与细粒度失败归因。
- **反馈驱动自进化与端到端评测：** 将误报、漏报案例转为结构化反馈，自动聚类失败轨迹，迭代 Prompt / Skill 候选版本，支持版本去重与回滚；构建含 **100 条受控 PR Diff** 的 Evaluation Harness 基准集，按仓库划分 Validation / Holdout 数据集，通过提升 + 非退化门禁自动上线。迭代后多智能体风险检测 F1 由 **81.9% 提升至 91.3%**，高风险召回率从 **84.2% 提升至 94.7%**，干净 PR 准确率达 **91.7%**。
- **上下文压缩与 Memory 管理：** 按风险优先级对超大 Diff 自适应压缩，在 Token 预算内动态组织工具描述、历史观察与 Critic 反馈；搭建“工作-情景-语义”三层记忆体系，打通长短记忆，支持租户 / 仓库隔离检索、任务归档与过期清理。

---

## 19. DeepSearch Agents：多智能体深度研究系统

**时间：** 2026.02—2026.03  
**性质：** 独立开发

**技术栈：** Python、DeepAgents、LangGraph、LangChain、FastAPI、WebSocket、Tavily、RAGFlow、MySQL、React

**项目简介：** 面向复杂行业研究任务，独立开发对话式多智能体系统，支持任务规划、专家 Agent 协作、公开网络与企业数据检索、用户附件分析，以及 Markdown / PDF 研究报告生成。

- **多智能体编排：** 设计“1 个主 Agent + 3 个专家 Agent”架构，由主 Agent 规划任务并汇总结果，专家 Agent 分别负责网络搜索、数据库查询和私有知识库问答；通过提示词配置与工具权限划分明确协作边界。
- **多源检索与报告交付：** 封装 **9 个工具**，接入 Tavily、MySQL 和 RAGFlow；支持数据库表发现、数据预览与 SQL 查询，以及 PDF、Word、Excel 附件解析，打通资料获取、内容整理和报告生成链路。
- **会话管理与实时反馈：** 结合 LangGraph 检查点、`thread_id` 和 ContextVar 管理会话状态及独立工作目录；通过 FastAPI 异步任务与 WebSocket 向前端推送工具调用、子 Agent 分派、执行结果和异常事件。

---

## 20. 基于大模型的组合优化问题建模与求解系统

**时间：** 2025.11—2026.06  
**角色：** 核心开发者

**项目简介：** 针对组合优化建模依赖专家、通用大模型易遗漏约束且生成代码难以直接执行的问题，构建“五元素建模—代码生成—执行反馈修正”流程，实现自然语言问题到可执行求解代码的转换。

- 构建问题建模与代码生成双任务数据，基于 Qwen2.5-7B 使用 QLoRA、DeepSpeed 完成 SFT，建立自然语言描述到结构化模型及 Pymoo 求解代码的生成基线。
- 将专家校验结果转化为高、低质量二元反馈，开展 KTO 偏好优化，减少约束遗漏、变量定义错误及代码不可执行等问题。
- 设计 Auto-Testing 闭环，解析运行日志与结果校验信息，按错误类型回退至建模或代码生成阶段，形成“执行测试—错误归因—阶段回退—迭代修正”链路。
- **项目成果：** 测试集代码可执行率由 **75% 提升至 95%**；在可执行样本中，满足约束且目标值校验正确的比例由 **50% 提升至 97%**。

---

## 21. 车间生产异常咨询与调度辅助系统

**时间：** 2026.02—2026.05  
**角色：** 核心开发者

**项目简介：** 针对车间异常咨询响应慢、知识分散及处置过程难追溯的问题，构建多 Agent 调度辅助系统，实现异常分析、证据检索、处置建议、报告落库与安全告警闭环。

- 设计 Agent Harness，统一封装输入脱敏、意图路由、Agent 调用、RAG 检索、工具规划、报告生成与运行 Trace，支持按 Trace 排查路由、检索、规划和工具执行阶段的失败原因。
- 设计 Coordinator、Understanding、Safety、Context、Response 五类 Agent，基于共享黑板维护结构化任务状态；通过分层记忆、历史摘要压缩与消息窗口截断控制上下文长度并保留关键生产信息。
- 构建设备故障、插单、延期和安全等 8 类知识文档，采用 Chroma 向量检索与 BM25 双路召回，经合并去重后使用本地 Reranker 重排；通过 Skill Registry 动态加载业务 Skill，并将报告、台账、工单和告警能力接入为 MCP Tools，由 Coordinator 根据任务状态规划调用。
- 建设一键工程验证 Harness，覆盖安全风险识别、Agent 路由、标准 Skill、RAG、API 与 Tool Queue 六类链路，统一执行测试并保存失败阶段、输入输出与工具调用轨迹。
- **项目成果：** 在包含 50 条人工标注查询的 RAG 评测集上，**Recall@4 = 100%、MRR = 0.8667**；在 100 条意图评测集上，**高风险召回率 93%、总体准确率 96%**，并实现异常报告落库与安全告警联动。

---

## 22. ROV 任务规划与过程监管 Agent

**实习项目：** 大模型应用开发

**项目简介：** 面向水下 ROV 任务规划与过程监管，针对任务书解析偏差、异常诊断依赖专家及大模型输出缺少执行前校验的问题，构建离线评测、诊断 Skill 与可校验工作流链路。

- 参与构建覆盖意图路由、Tool Calling、参数抽取、工作流规划及对抗输入的测试集，搭建批量推理、JSON Schema 校验、错误归因与轨迹回放链路。
- 抽象 ROV 异常诊断 Skill，串联状态读取、判据分析、证据核验、知识检索与干预提案，并通过工具白名单和人工确认约束高风险调用。
- 构建 ROV Capability Registry，统一描述工具能力、I/O Schema 与参数约束；由 Planner 生成 WorkflowSpec，经确定性 Validator 校验后交由 WorkflowEngine 执行。
- **项目成果：** 参与构建包含 **1500 条样本**的离线评测集，意图路由 **Macro-F1 = 0.92**、Tool 选择准确率 **93%**、Skill 路由准确率 **96%**；WorkflowSpec 经 Validator 反馈修复后的综合通过率 **95%**。

---

## 23. 智能 NPC 语音生成与评测

**方向：** AI 算法实习 / 音频方向

**项目简介：** 面向 NPC 语音情感与韵律可控性不足、人工评测成本高及模型迭代周期长问题，搭建“数据构建—SFT 训练—GRPO 优化—多模态评测”闭环，实现情感类别、情感强度与词级重音的细粒度控制，评测支撑内部语音模型选型与效果迭代。

### 细粒度情感可控 LLM-TTS
- 完成 ESD、Expresso 约 **2.2 万条**情感语音的数据清洗与强度标注；基于 VAD 情感空间计算样本到中性情感中心的距离，将连续情感强度离散为三级控制 Token；冻结 BiCodec 并微调 Spark-TTS 的 LLM 模块，实现情感类别与情感强度的联合控制。
- 融合 Emotion2Vec 分类置信度与 VAD 欧氏距离，构建情感类别奖励和全局情感强度奖励；结合 NeMo Forced Aligner 获得词级时间边界，基于词级 F0 与能量变化设计局部重音奖励；基于 **1000 条重音标注文本**开展 GRPO 训练。
- **成果：** 客观与主观情感识别准确率分别达 **88%、89%**，较 SFT 基线提升 **7%、13%**；重音识别准确率 **75%**，弱-中、中-强及弱-强情感强度辨识率分别达 **71%、65%、72%**，MOS 自然度分数保持 **4.94**。

### 多模态语音自动评测
- 从 0 到 1 搭建基于 Audio/Omni LLM 的 Model-as-Judge 评测框架，对语音情感表现、韵律节奏、语气助词等维度进行可解释量化打分。
- 针对 Score 模型打分波动问题，构建 AB2/AB3 对标测试体系，引入多模型横向对比与交叉验证策略。
- 设计融合评分准则、CoT 推理步骤与 Few-shot 样本的评测 Prompt，构建人工评分对照集并开展显著性检验。
- **成果：** 自动评测与人工评分的 **Spearman 相关系数 0.85**，已初步应用于内部语音生成模型阶段性选型与效果对比。

---

## 24. 端侧 VLM 去 Norm 轻量化优化

**项目简介：** 针对端侧 VLM 归一化计算冗余、推理延迟高的问题，优化去 Norm 轻量化方案，参与 Qwen3-VL-2B 端侧轻量化迭代，在精度基本无损的前提下优化端侧推理性能。

- 设计基于矩匹配的仿射替身替换 Norm 层，逐层校准初始化，平稳替代原有归一化层。
- 结合激活分布统计与可视化方法优化剪枝选层，同等层数下 MMBench **en +10.89%、cn +6.79%**。
- 基于 DeepSpeed ZeRO-2 框架实现师生 Logits 蒸馏，修复去 Norm 结构改动带来的性能损耗。
- 模型收敛后融合冗余归一化参数至邻接线性层，精简推理链路、降低端侧开销。
- **项目成果：** TTFT 下降 **41.29%**、生成吞吐提升 **19.14%**，MMBench 精度基本持平。

---

## 25. STAR：基于相似度感知泰勒辅助复用的 DiT-TTS 加速算法

**角色：** 第一作者  
**时间：** 2025.10—2026.01

**项目简介：** 针对 DiT-TTS 迭代生成计算开销高、静态缓存难以适应不同去噪阶段特征变化的问题，提出无需训练、即插即用的相似度感知泰勒辅助复用框架 STAR。

**技术栈：** Efficient TTS、Cache Reuse、Taylor Expansion

- 构建三阶段自适应计算策略：通过分析多数据集推理轨迹，揭示语音去噪三阶段变化规律，分别采用完整精确计算、泰勒级数展开结合有限差分预测及静态缓存，在保证生成质量的同时降低计算开销。
- 采用 WER / SIM / UTMOS / RTF 指标完成对比实验，验证算法加速与保性能优势，并完成跨模型泛化验证。
- **项目成果：** 在 F5-TTS、MegaTTS 3 上实现约 **2 倍推理加速**且性能无显著损失。

---

## 26. 安全监测智能体系统

**项目简介：** 面向建筑结构安全监测与工地安全场景，构建多模态风险评估 Agent 系统，结合 RAG 知识库生成每日安全评估报告，并对异常 / 潜在风险自动触发告警闭环。

- **意图识别与路由层：** 设计三级意图分类器（闲聊 / 咨询 / 报告生成），基于小样本微调与规则 + 模型混合策略，实现请求精准分流。构建 **200 条评测集**，意图识别准确率 **94%**，报告生成场景路由成功率 **100%**。
- **RAG 知识库与检索增强：** 构建建筑监测领域知识库（规范文档、历史报告、专家经验），实现混合检索（向量 + 关键词）与重排序，检索 **Hit Rate = 0.92、MRR = 0.87**。
- **Agent 编排报告生成：** 拆解 Prompt Chain，将后端算法输出的分析报告自动拆解为监测对象特征、数据波动分析、关联因素、风险预判等子任务，并独立调用 RAG 检索相关规范 / 历史案例，生成结构化每日报告，报告生成耗时控制在 **8 秒内**。
- **风险识别与告警闭环：** 阈值 + 模型异常评分判定风险等级，异步任务队列推送告警并落库，告警延迟 **<3 秒**，高风险召回率 **95%**。

---

## 27. Tao Agent 智能科研与编码平台

**时间：** 2026.07—2026.09

基于 Pi Agent 架构理念进行产品化扩展，打造面向科研阅读、代码分析与实验复现的本地优先智能体平台。系统集成多模型流式调用、工具执行、会话持久化、跨平台沙箱、科研知识检索和跨会话长期记忆。

- **Agent Runtime 与模型适配：** 设计 Python 异步 Agent 双层循环，统一文本、思考过程、工具参数、工具结果及 Token Usage 等流式事件。针对兼容 Provider 缺失 finish_reason、工具参数分片及流中断等问题设计完整性判定与恢复机制。
- **长任务可靠性治理：** 为 Agent 增加全局 inactivity watchdog，为 Bash 工具实现模型可配置动态超时、周期性心跳和增量输出；统一处理超时、取消与进程树回收。单次尝试完成 **10 类本地编码 / 终端任务，Pass@1 10/10**，2 次工具失败均自动恢复；30 次 timeout/cancel 进程树压力测试中 **孤儿进程为 0，清理延迟 P95 = 0.58s**。
- **跨平台工具安全体系：** 建立三级逐调用沙箱策略和统一 CommandExecutor；Windows 使用受限 Token 与 ACL capability，Linux 接入 bubblewrap / Landlock，macOS 适配 Seatbelt，并实现路径穿越、符号链接逃逸、敏感文件访问、危险命令和工具审批防护，同时持久化脱敏审计与 Sandbox Trace。
- **会话与 Prompt 控制面：** 将系统提示词拆分为稳定能力区、项目指令、工具权限和动态 Memory / RAG 区，在科研模式切换时同步更新现有 Agent 的工具集合、权限与运行配置，兼顾 Prompt Cache 命中和运行时一致性，DeepSeek 长任务缓存命中达 **99%**。
- **证据优先科研记忆系统：** 设计科研资产、证据快照、实验记录和审计事件分层模型；接入 LLM Extractor 自动提取论文、代码仓库、实验结论与开放问题，通过严格 JSON Schema、证据白名单、置信度阈值、去重及提示词注入防护限制错误写入。

---

## 28. 心理健康多 Agent 平台

**时间：** 2026.04—2026.06

面向心理场景开发的多 Agent 智能体平台，支持意图路由、心理知识检索、风险识别与高风险预警闭环。系统基于自研事件驱动多 Agent Runtime 实现，并通过 Agent Runtime Harness 统一处理输入脱敏、Agent 调用、工具后处理、报告落库与 Run Trace。

- **Agent Runtime Harness：** 将 Agent Runtime、数据库落库和工具后处理解耦，统一处理 Agent 调用、报告生成、运行 Trace 保存、消息持久化和工具计划生成。
- **多 Agent 协作：** 基于协作黑板事件驱动机制，通过维护任务板，多 Agent 按能力认领任务并发布 Artifact，经 SafetyAgent 审查后采纳。
- **工程验证 Harness：** 覆盖 Risk Safety、Agent Routing、RAG、API、Tool Queue 六类核心链路；RAG 评测 **HitRate = 0.9667、MRR = 0.9083**；100 条意图评测集，高风险召回率 **93%、准确率 96%**。
- **上下文管理与异步队列：** 设计分层记忆（Redis 优先、MySQL 回填）与窗口裁剪 / 摘要压缩；封装 Excel 写入、预警发送等 MCP 工具，异步队列支持幂等、限流、失败重试与死信。

---

全球买导购智能体 Agent / 全网搜搜 Agent / 无界 Agent / xxx 用 AI 想想 | Agent 核心架构设计 | 202X.0X - 至今
设计面向全球购物场景的对话式智能体，解决"多平台比价难+找商品难+长链路效率低"三大问题，日均用户数8w。
多 Agent 架构：选型 Supervisor-Workers 架构并按读写属性切分子 Agent，解决单 Agent 上下文爆炸问题；复杂任务 RT 降低 65%上下文压缩：设计边界压缩策略，解决长对话 token 爆炸与 Prompt Cache 命中率下降的矛盾；10+轮对话 token 消耗降低 30%Harness 工程：针对 Agent 生产环境中决策不稳定/工具失控/单次返回灌爆上下文，构建LoopDetector 滑动窗口注入收敛提示、工具熔断，并注入提示词，由主loop自愈而非崩溃，任务完成率从71%提升至 89%
长期记忆：构建记忆检索+删除机制，解决用户偏好无法跨会话持久化、历史记忆无限膨胀问题，实现偏好/黑名单/历史选择的跨会话复用，命中率72%
向量召回架构：搭建 Embedding 语义 + bm25 全文混合检索，Top-100 商品召回相关率较基线提升 22%（跨语言场景下提升 35%）可观测性体系：针对多工具+长链路执行过程排查困难的问题，接入LangFuse 全链路Trace，按工具维度归因Token 消耗与 RT，实现跨线程瓶颈定位，badcase 排查时间从 30min 缩短至 5min
AGUI 事件协议：定义6 种事件类型+WebSocket 按 shopping_session_id 路由推送，解决用户等待焦虑问题，降低用户重复提交率至 0%
[可选]落地自进化体系：通过失败归因、Skill自动修复与模型迭代优化，将任务成功率从 95%]提升至 99%，Skill故障平均修复耗时降低 20%
[可选] SFT&RL 大模型训练与评测：落地 RaR 三档 Rubric + LLM-as-Judge 自动打分，SFT 阶段对高分轨迹做 Loss Mask，高分轨迹自动入 SFT 训练集+ Agentic RL（GSPO 组内归一化 advantage），格式遵循率提升至 98%+/工具调用成功率 90%+，评测分从基座 Qwen3-35b-a3b 62 升至 88
[可选] 模型服务 GPU 部署与推理优化：针对 Reranker cross-encoder 推理延迟敏感问题，落地 FP16 量化 + 批处理+ GPU 单卡部署方案，解决 CPU 推理 Top-100 精排 P99 > 500ms 的瓶颈，优化后 P99 < 50ms，GPU 利用率从 < 20% 提升至 78%



游戏版本分析智能体 MetaForge | Agent 全链路开发 | 202X.0X - 至今
设计并实现面向游戏版本迭代的对话式 Meta 分析 Agent 系统，解决"版本 Patch Notes 解读 + 配队推荐 + 资源分配规划"三层核心分析问题，并通过 SFT + Agentic RL 技术训练模型，评测分超越同尺寸闭源模型。
• 多 Agent 架构：选型 Supervisor-Workers（SubAgent as Tool）架构并按分析维度切分子 Agent（版本 Meta 分析/配队推荐/资源规划），解决单 Agent 上下文爆炸与写权限过宽问题；
上下文压缩：设计边界压缩策略（早期对话摘要化 +近期对话保留），解决长对话 token 爆炸与 Prompt Cache 命中率下降的矛盾；10+ 轮多版本对比对话 token 不超 30k tokens，Prompt Cache 命中率稳定 80%
长期记忆 Store：构建关键词抽取机制，解决玩家偏好无法跨会话持久化、版本Meta 过期与历史记忆无限膨胀问题，实现角色偏好/资源预算/禁选名单的跨会话复用，命中率72%
向量召回架构：搭建玩家需求/角色配队独立编码，将用户自然语言匹配到游戏实体，解决传统BM25 匹配不准问题；并基于
OpenSearch 实现语义 + 全文+ 标量混合加权检索，Top-100 角色召回相关率较单塔基线提升 22%（跨版本场景下提升 35%）
Harness 工程：针对 Agent 生产环境中决策不稳定/工具失控/单次返回灌爆上下文，构建循环上限+分级超时与按工具熔断+单工具结果截断+ Token 预算中间件四道护栏，熔断时返回error让模型如实告知而非编造，由主 Agent 自愈而非崩溃，任务完成率从 71% 提升至 89%
可观测性体系：针对 9 工具+ 长链路执行过程排查困难的问题，接入 LangFuse 全链路 Trace，按工具维度归因 Token 消耗与 RT，实现跨线程瓶颈定位，badcase 排查时间从 30min 缩短至 5min
Docker 评测环境可复现与多服务编排： Docker Compose 锁定 FastAPl / OpenSearch / Redis / Reranker GPU 全栈运行环境+multi-stage build 隔离 dev/prod 的 Agent 运行参数，解决评测分跨环境不可复现问题，环境搭建时间从 4h 缩短至 15min
AGUI 事件协议与 WebSocket 实时推送：定义 6 种事件类型 + WebSocket 按 gaming_session_id 路由推送，实时展示版本 Meta 分析进度、配队推荐与资源分配方案，解决玩家等待焦虑问题，降低用户重复提交率至0%

品牌出海调研智能体 BrandScout |Agent 全链路开发 |202X.0X - 至今
设计并实现面向 DTC 品牌出海场景的对话式调研 Agent 系统，解决"多国竞品格局分析 + 文化合规校验+ 定价带测算"三层核心调研问题，并通过 SFT + Agentic RL 技术训练模型，评测分超越同尺寸闭源模型。
多 Agent 架构：选型 Supervisor-Workers（SubAgent as Tool）架构并按调研维度切分子 Agent（竞品分析/文化禁忌/合规审查），解决单 Agent上下文爆炸与写权限过宽问题；
上下文压缩：设计边界压缩策略（早期对话摘要化+近期对话保留），解决长对话 token 爆炸与 Prompt Cache 命中率下降的矛盾；10+ 轮跨国对比对话 token 不超 30k tokens，Prompt Cache 命中率稳定 80%
长期记忆 Store：构建关键词抽取+软衰减机制，解决品牌定位偏好无法跨会话持久化、历史调研数据无限膨胀问题，实现品牌画像/目标市场/历史调研结论的跨会话复用，命中率72%
向量召回架构：搭建调研问题/竞品市场独立编码，将用户自然语言匹配到品牌实体，解决传统BM25 匹配不准问题；并基于OpenSearch 实现混合加权检索，Top-100 竞品召回相关率较单塔基线提升 22%（跨文化场景下提升 35%）
Harness 工程：针对 Agent 生产环境中决策不稳定/工具失控/单次返回灌爆上下文，构建循环上限+分级超时与按工具熔断+单工具结果截断+ Token 预算中间件四道护栏，熔断时返回error让模型如实告知而非编造，由主 Agent 自愈而非崩溃，任务完成率从 71% 提升至 89%
可观测性体系：针对 9 工具+ 长链路执行过程排查困难的问题，接入 LangFuse 全链路Trace，按工具维度归因 Token 消耗与 RT，实现跨线程瓶颈定位，badcase 排查时间从 30min 缩短至 5min
Docker 评测环境可复现与多服务编排： Docker Compose 锁定 FastAPl / OpenSearch / Redis / Reranker GPU 全栈运行环境+multi-stage build 隔离 dev/prod 的 Agent 运行参数，解决评测分跨环境不可复现问题，环境搭建时间从 4h 缩短至 15min
AGUI 事件协议与WebSocket 实时推送：定义 6 种事件类型 + WebSocket 按 brand session id 路由推送，实时展示各国调研进度、竞品格局与合规风险提示，解决创始人等待焦虑问题，降低用户重复提交率至0%

商业选址 Agent SiteX | Agent 核心架构设计与全链路开发| 202X.0X - 至今
设计并实现面向连锁门店选址场景的对话式Agent 系统，解决"商圈客流分析+竞品门店排查+租金预算匹配"三层核心选址问题，并通过SFT + Agentic RL 技术训练模型，评测分超越同尺寸闭源模型。
• 多 Agent 架构：选型 Supervisor-Workers（SubAgent as Tool） 架构并按选址维度切分子 Agent（商圈分析/客流预测/竞品排查），解决单 Agent上下文爆炸与写权限过宽问题；
上下文压缩：设计边界压缩策略（早期对话摘要化+近期对话保留），解决长对话 token 爆炸与 Prompt Cache 命中率下降的矛盾；10+ 轮多商圈对比对话 token 不超 30k tokens，Prompt Cache 命中率稳定 80%
长期记忆 Store：构建关键词抽取+软衰减机制，解决门店选址偏好无法跨会话持久化、历史POI数据无限膨胀问题，实现客群画像/租金预算/现有门店位置的跨会话复用，命中率72%
向量召回架构：搭建选址条件/商圈独立编码，将用户自然语言匹配到地理实体，解决传统 BM25匹配不准问题；并基于OpenSearch实现混合加权检索，Top-100 选址方案召回相关率较单塔基线提升 22%（跨城市场景下提升 35%）
Harness 工程：针对 Agent 生产环境中决策不稳定/工具失控/单次返回灌爆上下文，构建循环上限+分级超时与按工具熔断+单工具结果截断+ Token 预算中间件四道护栏，熔断时返回error让模型如实告知而非编造，由主 Agent 自愈而非崩溃，任务完成率从 71% 提升至 89%
可观测性体系：针对 9 工具+ 长链路执行过程排查困难的问题，接入 LangFuse 全链路Trace，按工具维度归因 Token 消耗与 RT，实现跨线程瓶颈定位，badcase 排查时间从 30min 缩短至 5min
Docker 评测环境可复现与多服务编排： Docker Compose 锁定 FastAPl / OpenSearch / Redis / Reranker GPU 全栈运行环境+multi-stage build 隔离 dev/prod 的 Agent 运行参数，解决评测分跨环境不可复现问题，环境搭建时间从 4h 缩短至 15min
AGUI 事件协议与WebSocket 实时推送：定义 6 种事件类型 + WebSocket 按 site session id 路由推送，实时展示商圈分析进度、客流预测与竞品分布热力图，解决老板等待焦虑问题，降低用户重复提交率至0%

# 二、这些优秀简历写项目的共同套路

## 1. 最核心公式

一个强项目条目，通常不是：

> 使用 LangGraph + RAG + MCP，实现了多 Agent 系统。

而是：

> **业务痛点 / 技术问题 → 你设计的关键机制 → 如何评测 → 指标提升多少。**

可以记成：

```text
Problem → Design → Evaluation → Result
```

或者更适合简历的一行公式：

```text
动作动词 + 技术机制 + 解决的具体问题 + 可复现指标
```

例如：

```text
针对 GRPO 全失败组过多的问题，引入 DAPO 动态组过滤与 Dr.GRPO，
在 85 个冻结测试任务上将 Pass@1 从 41.2% 提升至 52.9%。
```

比：

```text
使用 GRPO、DAPO 训练 Agent。
```

强很多。

---

# 三、项目在简历里建议固定成 4 层

## 第一层：项目名 = 场景 + 核心技术亮点

推荐：

```text
RepoHarness —— 面向代码审查与缺陷修复的 Coding Agent Harness
零售电商多轮 Tool-Use Agent 后训练系统
企业知识库 RAG 检索质量优化
多 Agent 竞品分析系统
```

不要只写：

```text
智能体项目
RAG 项目
大模型项目
```

项目名本身就应该告诉面试官：

1. 做什么场景；
2. 最核心技术是什么；
3. 难点在哪一层。

---

## 第二层：一句话项目简介 = 场景 + 痛点 + 总方案

推荐模板：

```text
针对【业务场景】中【明确问题】，构建【系统/框架】，
通过【核心机制 A + B + C】实现【最终目标】。
```

例如：

```text
针对复杂 Tool-Use Agent 在多轮工具交互中成功率低、训练奖励稀疏的问题，
构建 SFT + GRPO 后训练与自动评测闭环，通过轨迹修正、复合奖励与动态组过滤提升端到端任务完成率。
```

注意：项目简介不要塞一堆框架名。

---

## 第三层：2～4 条技术职责 = 每条只讲一个技术难点

最推荐的顺序：

```text
1. Agent Runtime / Harness / 架构
2. Tool / RAG / Memory / Context / Safety 中最难的一层
3. Evaluation / Benchmark / Debug / Optimization
4. 最终结果
```

每条都采用：

```text
问题 → 方法 → 为什么这样设计 → 结果
```

不要写成组件清单：

```text
用了 LangGraph、Redis、MySQL、FastAPI、Docker、MCP……
```

框架名是“证据”，不是“成果”。

---

## 第四层：最后必须落到 Evaluation

强项目几乎都有一条独立的“评测 / 成果”。

推荐：

```text
在 N 条冻结测试集上，对比 Base / SFT / GRPO，
Pass@1 由 41.2% 提升至 52.9%，正常结束率由 78.8% 提升至 84.7%。
```

或者：

```text
在 170 条人工标注检索集上，Recall@5 由 84.31% 提升至 88.73%，
MRR@5 由 76.27% 提升至 82.37%。
```

**没有评测集大小的百分比，可信度会明显下降。**

---

# 四、Agent / 大模型开发岗最值得突出的指标

## S 级：端到端任务指标 —— 最重要

这是最接近“Agent 到底有没有把事做成”的指标。

优先写：

- `Pass@1`
- Task Success Rate
- End-to-End Success Rate
- Workflow Validation Pass Rate
- 正确完成率
- 代码可执行率
- Patch 测试通过率
- 报告任务通过率
- LLM-as-a-Judge 任务通过率

示例：

```text
85-test Pass@1：41.2% → 52.9%
代码可执行率：75% → 95%
Validator 综合通过率：95%
端到端任务通过率：68.92%
Fix：12/12；FAIL_TO_PASS：15/15；PASS_TO_PASS：505/505
```

### 为什么最值钱？

因为它直接回答面试官：

> “你这个系统最终有没有把任务完成？”

如果只能保留一个指标，优先保留这一类。

---

# 五、Agent 项目第二重要：Tool-Use / Routing 指标

Tool Agent 不应该只测“最终回答”。

建议测：

- Tool Selection Accuracy
- Tool Argument Accuracy
- Tool Call Success Rate
- Skill Routing Accuracy
- Intent Routing Accuracy / Macro-F1
- Workflow Planning Accuracy
- Agent Error Rate
- Normal Termination Rate
- Retry Recovery Rate
- Invalid Tool Call Rate

示例：

```text
意图路由 Macro-F1：0.92
Tool 选择准确率：93%
Skill 路由准确率：96%
路由准确率：98.33%
正常结束率：78.8% → 84.7%
```

特别适合：

```text
Tool Calling Agent
Coding Agent
数据分析 Agent
企业工作流 Agent
多 Agent Router
```

---

# 六、RAG 项目最应该突出什么

RAG 最常见的问题是只写：

```text
使用向量数据库 + Embedding + Rerank。
```

这基本没有区分度。

应该至少写两层。

## 1. Retrieval 层

优先指标：

```text
Recall@K
HitRate@K
MRR@K
nDCG@K
Precision@K
```

例如：

```text
Recall@5：84.31% → 88.73%
MRR@5：76.27% → 82.37%
Hit@6：72.4% → 89.7%
MRR：0.52 → 0.77
```

## 2. Generation / End-to-End 层

优先指标：

```text
Answer Accuracy
Faithfulness
Groundedness
Citation Accuracy
LLM-as-a-Judge Pass Rate
人工评分
```

最好的写法是：

```text
检索指标 + 生成指标 + 端到端指标
```

例如 RetroGraph：

```text
Retrieval：
Recall@5 84.31% → 88.73%
MRR@5 76.27% → 82.37%

Generation：
LLM Judge Pass Rate 25.66% → 80%

End-to-End：
68.92%
```

这种写法非常完整。

---

# 七、Harness / Agent Runtime 项目最应该突出什么

Harness 类项目不要重点写：

```text
支持 Tool Calling
支持上下文
支持 MCP
支持 Docker
```

因为这些属于“应该有”。

真正有区分度的是：

## 可靠性

```text
工具失败恢复率
Timeout Recovery
Checkpoint Resume Success Rate
Orphan Process Count
Crash Recovery
正常结束率
Agent Error Rate
```

优秀例子：

```text
10/10 本地任务 Pass@1
2 次工具失败均自动恢复
30 次 timeout/cancel 压测孤儿进程 = 0
进程清理延迟 P95 = 0.58s
```

## 安全性

```text
Path Traversal 阻断率
危险命令拦截率
敏感文件访问拦截
Sandbox Escape 测试
高风险 Tool Recall
HITL 拦截率
```

## 可观测性

可以写：

```text
Trace 覆盖多少阶段
Failure 分类准确率
Failure Onset 定位率
Replay 成功率
```

不要只写“接入 Langfuse”。

---

# 八、Agent 后训练 / RL 项目最值得写什么

后训练项目应该形成完整链：

```text
数据 → SFT → RL → Reward → Evaluation → Badcase 回流
```

重点指标：

## 1. 最终 benchmark

```text
Pass@1
Success Rate
Task Completion
Benchmark Score
```

## 2. Base → SFT → RL 的变化

这是非常强的表达：

```text
Base：2.3%
SFT：41.2%
GRPO 初版：42.3%
最终：52.9%
```

面试官可以直接看到每阶段是否有效。

## 3. 训练稳定性

可写：

```text
全 0 reward group 比例
有效 group 比例
Reward variance
KL
Entropy
平均 rollout 长度
Tool error rate
正常终止率
```

## 4. 数据规模不是核心结果

```text
5500 条 SFT
448 条 RL
198 条修正轨迹
```

这些属于“训练规模”。

一定要搭配：

```text
→ 最终 Pass@1 提升多少
```

否则只是“做过数据”。

---

# 九、性能指标：有价值，但通常排在正确性后面

适合写：

```text
P50 / P95 Latency
TTFT
Tokens / Task
Cost / Task
Throughput
SQL Query Count
API Calls
GPU Memory
Cache Hit Rate
```

优秀例子：

```text
65.6s → 19.1s（3.4×）
59s → 1.5s
TTFT ↓41.29%
吞吐 ↑19.14%
冗余 Token ↓30%
新 Agent 接入 3–5 天 → 4 小时
```

推荐顺序：

```text
先证明“做对”
再证明“做快”
最后证明“做便宜”
```

即：

```text
Correctness > Reliability > Latency > Cost
```

---

# 十、指标优先级总表

| 优先级 | 类型 | 推荐指标 | 简历价值 |
|---|---|---|---|
| S | 端到端任务 | Pass@1、Task Success、E2E Success | 直接证明 Agent 能完成任务 |
| S | 核心业务质量 | Accuracy、F1、Recall、正确完成率 | 直接对应业务目标 |
| A | Tool Use | Tool Selection、Argument Accuracy、Tool Success | Tool Agent 核心能力 |
| A | Routing | Intent Accuracy、Macro-F1、Skill Routing | 多 Agent / Router 核心 |
| A | RAG | Recall@K、MRR、HitRate、nDCG | 检索质量核心 |
| A | Reliability | Recovery Rate、Agent Error、Normal Termination、Resume | Harness 核心 |
| A | Safety | 高风险 Recall、拦截率、误报率 | 企业 Agent 很加分 |
| B | Efficiency | P95、TTFT、Throughput、Token / Cost | 工程优化能力 |
| B | Scalability | 并发量、任务规模、文档规模、Tool 数 | 证明系统规模 |
| C | 技术栈数量 | LangGraph、Redis、Docker、MCP…… | 只能作为支撑，不应当作为结果 |

---

# 十一、数字应该怎么写才最有说服力

## 最强写法：Before → After

```text
Pass@1：41.2% → 52.9%
MRR：0.52 → 0.77
F1：81.9% → 91.3%
TTFT：下降 41.29%
```

---

## 第二强：指标 + Benchmark 大小

```text
在 200 条评测集上，意图识别 Accuracy = 94%
在 170 条人工标注集上，Recall@5 = 88.73%
在 85 个冻结任务上，Pass@1 = 52.9%
```

---

## 第三强：极端 / 可靠性指标

```text
30 次 timeout/cancel 压测，孤儿进程 = 0
505/505 回归测试通过
高风险召回率 = 95%
```

这类指标特别适合 Harness / Agent Runtime。

---

## 较弱：只有规模

```text
处理 1.8 万篇文档
构建 5500 条数据
接入 9 个工具
支持 6 个 Agent
```

规模不是没用，但应该写成：

```text
构建 5500 条训练数据 → Pass@1 41.2% → 52.9%
```

而不是停在“5500 条”。

---

# 十二、不要只报相对提升，最好同时报绝对值

不推荐：

```text
准确率提升 50%
```

因为：

```text
20% → 30%
90% → 95%
```

相对提升的意义完全不同。

推荐：

```text
Recall@5 从 61.2% 提升至 86.9%，+25.7 个百分点
```

简历中优先写“百分点（pp）”，比“提升 xx%”更清楚。

---

# 十三、所有百分比都最好能回答 4 个问题

面试官一定可能追问：

```text
1. 测试集从哪里来？
2. 一共多少条？
3. Ground Truth 怎么来的？
4. 指标怎么算？
```

所以数字最好满足：

```text
Dataset + N + Metric Definition + Result
```

例如：

```text
在 85 条冻结 τ²-bench Retail 测试任务上，
以数据库终局状态是否满足任务目标作为 Pass@1 判据，
SFT 41.2%，优化后 52.9%。
```

这比：

```text
成功率提升到 52.9%
```

可信度高很多。

---

# 十四、Agent 简历项目的推荐 Bullet 模板

## 模板 A：架构

```text
Agent Runtime / Harness：
针对【原系统问题】，设计【架构 / Runtime】，
通过【状态管理 / 调度 / Checkpoint / Trace】实现【能力】，
并在【N 条任务】上达到【指标】。
```

## 模板 B：Tool Use

```text
Tool Calling：
构建【Tool Registry / Schema / Validator】，
统一【参数验证 / 权限 / 调用 / 错误回灌】，
Tool Selection Accuracy 达 XX%，错误调用率下降 XX%。
```

## 模板 C：RAG

```text
RAG：
采用【Hybrid Retrieval + Rerank + Parent-Child】，
在 N 条人工标注 Query 上 Recall@K 从 A 提升至 B，
MRR 从 C 提升至 D。
```

## 模板 D：上下文工程

```text
Context Engineering：
基于 Token Budget 实现【裁剪 / Summary / Recent Tail / Memory Retrieval】，
长任务平均上下文 Token 降低 XX%，
同时任务通过率保持 XX% / 提升 XX%。
```

## 模板 E：可靠性

```text
Reliability：
实现 timeout / retry / checkpoint / process cleanup，
在 N 次故障注入测试中恢复率 XX%，
孤儿进程 0，P95 清理延迟 XX ms。
```

## 模板 F：Agent Evaluation

```text
Evaluation Harness：
构建 N 条冻结测试集，覆盖【Routing / Tool / RAG / Safety / E2E】，
统计 Pass@1、Tool Accuracy、Agent Error 等指标，
最终端到端成功率从 A 提升至 B。
```

---

# 十五、一份项目最好不要塞超过 5 组主指标

简历不是实验论文。

每个项目建议只保留：

```text
1 个最终结果指标
+
1～2 个关键模块指标
+
1 个性能 / 稳定性指标
```

例如 Agent 项目：

```text
Pass@1：52.9%
Tool Accuracy：93%
Normal Termination：84.7%
```

已经足够。

如果同时出现：

```text
Accuracy
Precision
Recall
F1
HitRate
MRR
nDCG
Latency
Token
Cost
Throughput
```

反而看不出重点。

---

# 十六、针对 Agent / 大模型应用开发岗，最推荐的指标组合

## Tool-Use Agent

```text
Pass@1
Tool Selection Accuracy
Tool Argument Accuracy
Normal Termination Rate
Agent Error Rate
```

## RAG Agent

```text
Recall@K
MRR
Answer Pass Rate
Citation / Groundedness
E2E Success
```

## Multi-Agent

```text
Routing Accuracy
Subtask Success Rate
Final Task Success
Retry / Recovery Rate
Token / Latency
```

## Coding Agent

```text
Resolved Rate / Pass@1
FAIL_TO_PASS
PASS_TO_PASS
Tool Success
Timeout Recovery
Cost / Task
```

## Agent Harness / Runtime

```text
Task Success
Agent Error
Timeout Recovery
Checkpoint Resume
Orphan Process
P95 Latency
```

## Agent RL / Post-Training

```text
Base / SFT / RL Pass@1
Normal Termination
Reward-positive Group Ratio
Tool Error
Rollout Cost / Length
```

## Safety Agent

```text
Risk Recall
False Positive Rate
High-Risk Recall
Unsafe Tool Block Rate
HITL Trigger Precision
```

---

# 十七、最推荐的项目描述结构

最终一份简历里，一个项目控制在：

```text
项目名 + 一句话简介
3～4 个 Bullet
```

示例：

### 企业 Tool-Use Agent 后训练系统

> 面向多轮业务工具调用场景，构建 SFT + GRPO 后训练、复合奖励与自动化评测闭环，提高 Agent 端到端任务完成率与稳定性。

- **Agent Harness：** 对接 τ²-bench 环境与 veRL/vLLM，统一多轮消息、Tool Call、数据库终局状态与 rollout trace，解决多轮 Token 前缀及 logprob 对齐问题。
- **Reward & Training：** 设计动作级 + 终局状态复合奖励，结合 Badcase 回流、修正轨迹 SFT、DAPO 动态组过滤与 Dr.GRPO 提升有效训练信号。
- **Evaluation：** 构建 85 条冻结测试任务，统计 Pass@1、Normal Termination、Agent Error，并以冻结 Rubric 进行 LLM-as-a-Judge 辅助分析。
- **Result：** Pass@1 **41.2% → 52.9%**，正常结束率 **78.8% → 84.7%**。

这基本就是当前 Agent 简历最值得模仿的表达方式：

```text
系统能力
→ 真正技术难点
→ Evaluation
→ 数字结果
```

---

# 十八、最后总结：项目简历真正要突出什么

如果是 Agent / 大模型应用开发岗位，推荐优先级：

```text
1. 最终任务成功率 / Pass@1
2. Evaluation Harness 和测试集设计
3. Tool Calling / Routing / RAG 的模块指标
4. Failure Recovery / Checkpoint / Safety 等可靠性
5. Context / Memory / Harness 的工程设计
6. Latency / Token / Cost
7. 技术栈
```

也就是说：

> **不要把“我用了什么技术”放在最中心，而要把“我解决了什么失败模式，并且通过什么评测证明它真的改善了”放在最中心。**

一条高质量项目经历，应该让面试官在 10 秒内看到：

```text
这是一个什么系统？
你真正负责了什么？
最难的问题是什么？
你怎么证明它有效？
提升了多少？
```

如果这 5 个问题都能从 3～4 个 Bullet 中直接找到答案，这个项目描述通常就已经比较强了。
