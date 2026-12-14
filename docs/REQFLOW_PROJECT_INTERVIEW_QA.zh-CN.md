# ReqFlow 项目深挖面试 QA

基于 2026-12-14 当前工作区源码，包含尚未提交的实现。本文准备项目业务与技术追问，不包含 Benchmark 或评测成绩专题。参考[截图识别正文](feishu_questions_2026-12-14/截图识别正文.md)的深挖方式，以“具体机制、选型理由、并发与故障场景”组织回答。

每题给出可口述回答及源码入口。文中测试链接用于核对现有行为与边界，不表示本次运行了这些测试。已实现能力与下一步部署方案在回答中分别说明。

## 业务主线

```mermaid
flowchart LR
    A["群聊与项目快照"] --> B["requirement"]
    B --> C["dependency"]
    B --> D["risk"]
    C --> E["main 综合"]
    D --> E
    E --> F["候选校验与落库"]
    F --> G["人工逐项审批"]
    G --> H["正式项目状态"]
    U["用户显式发起修改"] --> X["授权目录内执行代码任务"]
    H -. "已确认约束" .-> X
```

## 阅读导航

| 专题 | 题号 | 复习重点 |
| --- | --- | --- |
| 项目定位与完整链路 | Q01–Q07 | 业务目标、完整场景、SDK 与项目域的边界 |
| 模型接入与 Gateway 会话 | Q08–Q13 | 模型适配、流式失败、账户与会话隔离 |
| 治理多 Agent 与结构化输出 | Q14–Q19 | 固定编排、角色隔离、长讨论、格式恢复 |
| 审批、事务与业务幂等 | Q20–Q25 | 快照、版本、逐项审批、原子提交与输入去重 |
| Agent 循环、工具与子任务 | Q26–Q36 | 停止条件、工具并行、HITL、沙箱与委派 |
| 上下文、会话恢复与长期记忆 | Q37–Q42 | 旧结果回收、换窗、候选记忆与历史召回 |
| 资料解析与 Wiki 增量维护 | Q43–Q49 | 摄入、恢复、增量整理、人工保护与旧写拒绝 |
| 混合检索、引用与代码证据 | Q50–Q59 | 默认检索、Embedding、BM25/RRF、来源与路径权限 |
| 持久任务、消息投递与恢复 | Q60–Q67 | RabbitMQ、租约、Outbox、重启与 SSE |
| 跨项目授权与进度通信 | Q68–Q69 | 双边授权、撤销、引用校验与乱序处理 |
| 项目执行、经验、Skill 与自修复 | Q70–Q76 | 执行授权、检查点、经验门禁、独立验证与发布 |
| 实时文档协作与权限 | Q77–Q82 | 版本冲突、Yjs 投影、持久化、ACL 与共享 |
| 数据库、缓存与部署取舍 | Q83–Q86 | SQLite 读写边界、缓存合并、撤权与横向扩展 |

## 1. 项目定位与完整链路

### Q01：用一分钟介绍 ReqFlow，你会怎么说？

**回答：** ReqFlow 面向研发团队，把站内群聊、飞书讨论、项目资料和代码上下文连接起来。成员明确触发整理后，系统分析需求、依赖和风险，形成有来源的候选提案；Owner 或 Manager 审批后，内容才进入正式项目状态。用户还可以单独发起代码修改任务，并查看执行过程。

我会把技术主线收敛到三点：模型如何通过工具持续工作，分析结果如何经过校验与审批生效，长任务如何保存状态并在中断后继续处理。Wiki、记忆、实时文档和项目视图都围绕这条业务链路服务。

**实现依据：** [README 的业务流程](../README.md#L9)、[ProjectService](../reqflow/projects/service.py#L17)、[项目业务存储](../reqflow/projects/store.py#L113)。

### Q02：拿一个具体需求说明，从讨论到代码修改经历了什么？

**回答：** 假设成员讨论“只有管理员可以导出需求 CSV，导出中要包含来源”。普通讨论先保存为消息；明确触发整理后，系统从本次讨论和正式状态构造分析上下文。需求角色识别功能与权限要求，依赖、风险角色补充执行约束，综合角色形成候选变更。

负责人审批后，需求才生效。此时系统完成的是业务确认。真正修改导出接口和前端按钮，需要另外进入“修改项目”执行流程，使用绑定的代码目录，并根据本次授权调用文件、终端等工具。面试时我会分别说明“需求获批”“代码发生变化”“测试通过”，用对应记录证明每个结果。

**实现依据：** [消息与治理入口](../reqflow/projects/service.py#L199)、[逐项审批](../reqflow/projects/approvals.py)、[项目执行](../reqflow/projects/execution.py)。

### Q03：为什么研发协同需要 Agent？普通 CRUD 和聊天机器人不够吗？

**回答：** 成员讨论通常不是完整表单，而是逐步补充约束、撤回旧要求、引入依赖。模型适合把这些自然语言整理成结构化候选，也适合读取项目资料和代码辅助判断。CRUD 仍然负责可确定的部分，例如成员身份、对象归属、版本、事务和审批记录。

项目把两种能力放在明确边界上：模型提出分析，程序校验并管理流程，负责人决定正式变更。对于代码任务，Agent 还需要根据工具结果继续推理，因此有模型与工具的运行循环。固定治理编排和可使用工具的 Agent 运行时，在系统里承担不同职责。

**实现依据：** [治理编排](../reqflow/projects/governance.py)、[正式状态写入](../reqflow/projects/store.py#L624)、[Agent 运行内核](../reqflow/agent/base.py)。

### Q04：项目真正困难的地方是什么？

**回答：** 第一是把模型输出接到真实业务状态。JSON 格式正确，还要检查引用、对象归属、权限和版本；负责人批准时，系统必须确认批准的仍是原来的内容。第二是处理持续任务：上下文增长、Worker 中断、重复输入、通知失败，都不能只靠重新发一次 Prompt 解决。

所以我的讲述会围绕具体失败场景展开：旧提案覆盖新状态，用版本检查处理；旧 Worker 恢复后写入，用租约身份校验处理；工具输出撑满窗口，用预算、外置、回收和换窗处理。每项设计都有触发条件和代码入口，便于继续深挖。

**实现依据：** [审批存储](../reqflow/projects/approvals.py)、[事务与租约检查](../reqflow/projects/store.py#L173)、[上下文运行配置](../reqflow/agent/config.py)。

### Q05：为什么既有通用 SDK，又有项目协同产品？

**回答：** SDK 提供模型适配、工具调用、子 Agent、会话、上下文和记忆；项目协同产品提供需求、任务、审批、资料和执行等业务规则。把业务规则全部写进通用 Agent，会使其他入口难以复用；把工具循环散落在业务接口里，又会重复处理取消、事件和权限。

目前 CLI、Gateway 与项目业务复用底层能力。业务层通过 ProjectService、GovernanceRunner 和专门的 Store 组织数据，原生 Agent 负责模型与工具执行。这个分层也方便分别测试模型运行契约和项目状态契约。

**实现依据：** [Agent](../reqflow/agent/base.py)、[Gateway AgentService](../reqflow/gateway/services/agent_service.py#L257)、[ProjectService](../reqflow/projects/service.py#L17)。

### Q06：开源组件复用了什么？项目自身的工作体现在哪里？

**回答：** 我会明确说明 FastAPI、Pydantic、SQLite、Redis、RabbitMQ 和 Yjs 等都是复用的成熟组件，README 也保留了框架参考与致谢。项目自身的工程内容主要体现在组件之间的业务约束：固定角色编排、候选校验、逐项审批、任务租约、知识来源管理，以及上下文与执行能力的接入。

介绍个人贡献时，应对照自己实际完成的提交、测试和设计取舍展开，选一条能够从入口讲到数据终态的链路。依赖数量、代码总行数和开源组件本身，都不能直接当作个人创新或个人工作量。

**实现依据：** [依赖与可选扩展](../pyproject.toml#L31)、[项目致谢](../README.md)、[业务治理实现](../reqflow/projects/governance.py)。

### Q07：正式项目状态、聊天历史、记忆、Wiki 和 Skill 有什么区别？

**回答：** 正式状态是经审批认可的需求、决策、任务、依赖和风险；聊天与 Inbox 保存输入及讨论经过。记忆面向跨轮次复用背景，Wiki 面向资料与事实的整理检索，Skill 面向可重复执行的方法。它们的更新方式和权威性不同。

例如，Wiki 里出现“计划支持 CSV 导出”不能代替正式需求审批，记忆也不能直接修改需求表。工程上我会先看问题在问“现在正式认可什么”，还是“过去讨论过什么”“资料里写了什么”，再选择读取入口。

**实现依据：** [正式状态读取](../reqflow/projects/store.py#L487)、[项目 Inbox](../reqflow/projects/store.py#L473)、[Wiki 知识](../reqflow/projects/wiki_knowledge.py)、[经验与 Skill](../reqflow/experience/skill_upgrade.py)。


## 2. 模型接入与 Gateway 会话

### Q08：为什么做模型适配层？换模型只是改名称吗？

**回答：** 模型名称只是配置的一部分。工厂还处理 provider、base URL、凭证、上下文窗口、输出上限和协议参数；模型统一对外提供 response 与流式 response 等接口，业务角色不直接操作各家响应格式。

当前工厂会检查 wire_api 与 reasoning 参数的组合，例如 Responses 路径有独立参数契约。工具调用、多模态、流式事件、usage 字段也需要相应适配和测试，因此更换模型后应验证一条实际工具链路，而不是只看普通文本请求能否返回。

**实现依据：** [create_model](../reqflow/gateway/services/model_factory.py#L16)、[协议参数检查](../reqflow/gateway/services/model_factory.py#L63)、[Model 抽象](../reqflow/model/base.py#L299)。

### Q09：模型流式请求失败了，能直接重试吗？

**回答：** 当前通用流式重试包装器只在尚未向调用方产出任何 chunk 时，才允许对可重试错误做有限次重试，并使用指数退避和抖动。只要已经产出过 chunk，异常就向上传递，避免从头请求造成内容重复或工具参数重复。

这个包装器的 max_retries 默认是 0，是否启用及错误分类由接入方配置。它解决的是模型流的一个边界，不负责把已经执行的外部工具操作回滚，也不意味着所有网络故障都自动重新执行整项任务。

**实现依据：** [stream_with_retry](../reqflow/model/stream_retry.py#L93)，重点看 `first_chunk_seen`、`max_retries` 与异常分支。

### Q10：两个用户传同一个 session_id，会不会共用 Agent？

**回答：** Gateway 的 Agent 缓存和会话锁使用 `(owner, session_id)` 作为键，取缓存时还检查 Agent 的 user_id。浏览器传来的 session_id 不能单独作为租户隔离依据，因为不同账户可能构造相同值。

同一账户的同一会话还通过 asyncio 锁阻止并行运行同一个 Agent 实例。普通 chat 发现已有运行会报冲突；渠道入口则通过每会话消息队列串行消费。这个锁是当前进程内的保护，水平部署时仍需要共享运行所有权或会话路由方案。

**实现依据：** [_get_agent 与 owner 校验](../reqflow/gateway/services/agent_service.py#L592)、[_get_session_lock](../reqflow/gateway/services/agent_service.py#L623)、[chat 冲突处理](../reqflow/gateway/services/agent_service.py#L869)、[渠道队列](../reqflow/gateway/main.py#L692)。

### Q11：浏览器刷新或 SSE 断开，会把模型任务取消吗？

**回答：** 普通聊天的流式输出通过 LiveTurn 把后台运行与订阅连接分开。断开订阅不会自动取消后台协程，重新连接可以按序号重放仍在缓冲区内的事件；显式取消走单独入口。慢订阅者不会无限堆积队列，服务端会断开它。

这里要和持久 Worker 区分：LiveTurn 的运行注册表与回放缓冲在内存中，有容量和生命周期限制。刷新后可重连不等于 Gateway 进程崩溃后仍能恢复同一条实时流；持久会话日志、业务任务恢复属于另外的机制。

**实现依据：** [_spawn_live](../reqflow/gateway/routes/chat.py#L133)、[LiveTurn](../reqflow/gateway/services/live_turn.py#L52)、[事件重放](../reqflow/gateway/services/live_turn.py#L117)。

### Q12：账户密码和会话凭证怎样保存？登录限流做到哪一层？

**回答：** 密码使用随机盐与 scrypt 派生后保存，校验采用恒定时间比较；登录会签发随机会话 token，服务端记录摘要，浏览器持有 HttpOnly、SameSite=Lax 的会话 Cookie。会话有效期为七天，临近到期时续期。

登录失败按账户在当前进程内累计，使用有上限的指数退避，不存在的账户同样计入。这样能限制单进程暴力尝试，但计数重启会清空，也不是跨实例、按 IP 共享的风控系统。对外部署还要结合 HTTPS、共享限流和账户文件存储方式评估。

**实现依据：** [密码散列](../reqflow/gateway/accounts.py#L264)、[失败节流](../reqflow/gateway/accounts.py#L569)、[会话签发与摘要](../reqflow/gateway/accounts.py#L602)、[Cookie 属性](../reqflow/gateway/auth.py#L238)。

### Q13：用户已经登录，为什么业务接口还需要权限检查？怎样处理 CSRF？

**回答：** 登录解决“是谁”，项目成员与角色校验解决“能访问哪个项目、能做什么”。当前项目管理操作要求 active 成员且角色为 owner 或 manager；仅知道 project_id 并不能取得权限。业务方法仍需检查身份，不能只靠前端隐藏按钮。

Cookie 会自动随浏览器请求发送，因此写请求还受到 CSRF 边界约束：会话请求通常要求 JSON，multipart 上传使用额外客户端头，再结合 SameSite 和 CORS。机器 token 显式随请求提交，处理路径与浏览器会话不同。正式提案审批与工具操作授权也分别检查。

**实现依据：** [require_member](../reqflow/projects/store.py#L216)、[_csrf_ok](../reqflow/gateway/auth.py#L186)、[token_middleware](../reqflow/gateway/auth.py#L292)、[鉴权测试](../tests/gateway/test_gateway_auth.py)。


## 3. 治理多 Agent 与结构化输出

### Q14：你做的是真正多 Agent，还是把四个提示词串起来？

**回答：** 实现调用原生 Agent 与 SubagentRegistry，但拓扑由服务端固定：先 requirement，再把需求分析交给 dependency、risk 并行执行，最后 main 综合。子 Agent 禁止再派生，依赖和风险只允许本职责或待确认项。它具有独立角色、原生运行记录和汇总屏障，但不是模型自主规划的开放式团队。例如 dependency 先结束，main 仍要等 risk；也不会因模型输出“再找十个专家”就扩张执行图。

**实现依据：** [governance.py:L92](../reqflow/projects/governance.py#L92) GovernanceAgent.analyze、[governance.py:L201](../reqflow/projects/governance.py#L201) GovernanceRunner.analyze。测试：[test_project_durability.py:L410](../tests/gateway/test_project_durability.py#L410) test_parallel_roles_have_isolated_context_and_main_waits_for_both。

### Q15：角色隔离到底隔离了什么？

**回答：** 每次角色调用深拷贝输入，dependency/risk 也分别拿独立副本，避免一个分支修改 state 或需求摘要污染另一分支；子 Agent 禁止继承父工作区、知识和上下文。不过它们不是独立操作系统进程。ProjectAgentRuntime 仍按项目、角色建立原生会话，开启历史与记忆召回，main 才登记待提交记忆。因此可以承诺本次输入对象隔离，不能声称角色绝无历史、共享文件资源或底层运行时关联。

**实现依据：** [governance.py:L150](../reqflow/projects/governance.py#L150) GovernanceRunner.call、[governance.py:L238](../reqflow/projects/governance.py#L238) GovernanceRunner.analyze；[agent_runtime.py:L34](../reqflow/projects/agent_runtime.py#L34) ProjectAgentRuntime.create。测试：[test_project_durability.py:L410](../tests/gateway/test_project_durability.py#L410) test_parallel_roles_have_isolated_context_and_main_waits_for_both。

### Q16：长讨论如何分段，会不会漏掉后面的消息？

**回答：** begin_run 取上次摘要游标之后、当前 cutoff 以内的完整消息；整理期间新到消息留给下一次。Runner 按消息序列化后的字符数约 12000 分批，不拆单条消息，每批做完整角色分析，再两两归并结构化摘要。这个阈值不是 token 数，也不是单条消息硬上限，超长单条仍能单独成批。近期历史只取 50 条、待审提案最多 20 份，所以“本次新增消息不截断”不等于无限历史全量进入模型。

**实现依据：** [store.py:L639](../reqflow/projects/store.py#L639) ProjectStore.begin_run；[governance.py:L201](../reqflow/projects/governance.py#L201) GovernanceRunner.analyze。测试：[test_project_governance.py:L529](../tests/gateway/test_project_governance.py#L529) test_messages_during_run_wait_for_next_cutoff、[test_project_governance.py:L724](../tests/gateway/test_project_governance.py#L724) test_long_discussion_is_chunked_and_merged_without_losing_messages。

### Q17：有 JSON Schema，是不是就能保证模型输出可信？

**回答：** Schema 负责字段、类型、枚举和操作约束：创建不能自带 target_ref，更新删除必须有目标，删除不能带 after，候选最多六项。save_result 再检查来源属于当前授权快照、目标存在且同类型、一个目标不重复修改、依赖端点属于本项目正式对象。例如结构正确却引用另一项目消息仍会失败。但来源 ID 合法不代表结论被原文支持，这套程序校验不能替代语义判断，也没有独立 Critic 证明每个业务结论为真。

**实现依据：** [models.py:L13](../reqflow/projects/models.py#L13) Contract、[models.py:L106](../reqflow/projects/models.py#L106) ChangeItem、[models.py:L116](../reqflow/projects/models.py#L116) validate_operation、[models.py:L128](../reqflow/projects/models.py#L128) Proposal；[store.py:L731](../reqflow/projects/store.py#L731) ProjectStore.save_result。测试：[test_project_governance.py:L585](../tests/gateway/test_project_governance.py#L585) test_agent_cannot_forge_source_or_write_files、[test_project_governance.py:L414](../tests/gateway/test_project_governance.py#L414) test_partial_draft_cannot_bypass_source_validation。

### Q18：模型返回半截 JSON 或错字段，怎样恢复？

**回答：** 解析器先提取 JSON，必要时只保留截断前完整字段，逐项执行 Pydantic 校验，坏候选被隔离；无 JSON 但有可读正文时可作为摘要保留。它不会补造来源、目标或业务字段。格式错误最多纠正一次，两次共用角色 timeout 加五秒的截止时间，默认配置 timeout 为 180 秒。例如一个风险缺来源、另一个有效，能保留有效风险和错误轨迹；持续有格式问题但仍有可用内容时保存 partial 草稿，不当成可审批结果。

**实现依据：** [model_output.py:L33](../reqflow/projects/model_output.py#L33) _governance_data、[model_output.py:L67](../reqflow/projects/model_output.py#L67) governance_output；[governance.py:L145](../reqflow/projects/governance.py#L145) GovernanceRunner.__init__、[governance.py:L150](../reqflow/projects/governance.py#L150) call。测试：[test_project_output_recovery.py:L60](../tests/gateway/test_project_output_recovery.py#L60) test_truncated_json_keeps_complete_fields_but_not_incomplete_source_ids；[test_project_governance.py:L343](../tests/gateway/test_project_governance.py#L343) test_malformed_item_does_not_discard_other_valid_items、[test_project_governance.py:L472](../tests/gateway/test_project_governance.py#L472) test_role_correction_shares_the_initial_time_budget。

### Q19：一个角色失败，会不会把其他角色的结果一起丢掉？

**回答：** 角色不可用、超时及格式异常可降级，可用角色继续汇总；main 不可用时程序合并已校验分析，全无可用结果则失败。有最终结果且存在 warning 时保存 partial，不建待审批案、不推进摘要游标、不广播共享进度。权限撤销、存储错误、普通 RuntimeError 不会统一吞成 partial。例如 risk 抛 403，整次失败；provider 直接抛 RuntimeError 也失败，不能承诺所有异常都自动修复。

**实现依据：** [governance.py:L150](../reqflow/projects/governance.py#L150) GovernanceRunner.call、[governance.py:L194](../reqflow/projects/governance.py#L194) available_call、[governance.py:L201](../reqflow/projects/governance.py#L201) analyze；[store.py:L802](../reqflow/projects/store.py#L802) ProjectStore._save_partial_result。测试：[test_project_governance.py:L307](../tests/gateway/test_project_governance.py#L307) test_single_role_outage_retains_draft_and_retry_completes、[test_project_governance.py:L367](../tests/gateway/test_project_governance.py#L367) test_permission_error_cannot_be_treated_as_a_partial_result、[test_project_governance.py:L176](../tests/gateway/test_project_governance.py#L176) test_failed_model_keeps_inbox_and_cursor_retryable。


## 4. 审批、事务与业务幂等

### Q20：为什么审批同时检查 snapshot_hash 和 state_version？

**回答：** snapshot_hash 把审核者确认的序列化快照与数据库正文绑定，服务端既比对传入哈希，也重新计算 SHA-256，避免审核旧内容或被改动的提案；base_version 则判断分析依据的正式状态是否仍有效。两者防的不是同一件事。例如 A、B 都基于版本零，A 获批后版本变一，B 即使哈希完全正确也必须失效重整。哈希不是签名，也不是权限凭证；它本身不能证明内容语义正确或抵御能同步篡改正文与哈希的数据库操作者。

**实现依据：** [store.py:L47](../reqflow/projects/store.py#L47) encode、[store.py:L575](../reqflow/projects/store.py#L575) ProjectStore.review、[store.py:L731](../reqflow/projects/store.py#L731) save_result。测试：[test_project_governance.py:L569](../tests/gateway/test_project_governance.py#L569) test_only_project_manager_can_approve_and_stale_proposals_rejected；[test_project_item_approvals.py:L102](../tests/gateway/test_project_item_approvals.py#L102) test_item_review_rejects_wrong_snapshots_indices_projects_and_stale_state。

### Q21：逐项审批后，为什么不让剩下的条目全部过期？

**回答：** 同一提案保留原始快照，不重写剩余条目；合法当前版本等于 base_version 加该提案已批准项数。每批准一项版本加一，驳回不加，其他待审提案变 stale。更新删除还会检查目标当前内容等于 before，依赖端点仍存在。例如第一项批准、第二项驳回，只落第一项，整体成为 partially_applied；已逐项审批的提案禁止再整批审批。相同项同决定重复提交幂等，改判则返回冲突。

**实现依据：** [approvals.py:L70](../reqflow/projects/approvals.py#L70) ApprovalStore._check_item_state、[approvals.py:L81](../reqflow/projects/approvals.py#L81) review_item；[store.py:L575](../reqflow/projects/store.py#L575) ProjectStore.review。测试：[test_project_item_approvals.py:L49](../tests/gateway/test_project_item_approvals.py#L49) test_independent_decisions_apply_only_approved_items、[test_project_item_approvals.py:L66](../tests/gateway/test_project_item_approvals.py#L66) test_parallel_same_item_is_idempotent_and_bulk_review_cannot_reapply。

### Q22：审批通过后状态仍是 open，算不算审批没有同步？

**回答：** 不算。正式 state_objects 只由审批落库，content.status 表示业务实施或问题处理状态。批准登记一个待解决问题，并不意味着问题已经解决；需求批准后也可能尚未实施。

审批事实应从同一快照的 approval_state 和待审提案统计判断，不能拿 open、pending 等业务字符串反推审批状态。例如旧记忆写“需求未批”，而当前正式表已有该需求，回答应以当前正式状态为准；文档说明和跨项目成员汇报也不能直接升级成审批事实。

**实现依据：** [approvals.py:L24](../reqflow/projects/approvals.py#L24) ApprovalStore._approval_state；[governance.py:L28](../reqflow/projects/governance.py#L28) RULES；[store.py:L669](../reqflow/projects/store.py#L669) ProjectStore.begin_run。测试：[test_project_approval_context.py:L37](../tests/gateway/test_project_approval_context.py#L37) test_bulk_approval_is_authoritative_even_with_pending_business_status、[test_project_approval_context.py:L88](../tests/gateway/test_project_approval_context.py#L88) test_approval_counts_are_project_scoped_and_do_not_trust_analysis_memory。提示词表达回答规则，不能据此保证模型永远不混淆二者。

### Q23：两个请求同时审批，靠 asyncio.Lock 就够了吗？

**回答：** 不够。进程内项目锁只约束本实例任务；数据库连接对写操作执行 BEGIN IMMEDIATE，在同一个 SQLite 数据库上串行写事务，审批检查、正式对象更新、历史与版本递增一起提交。逐项审批表还有联合主键，使重复审核不能多落一次。例如两个线程同时批准同一项，后者读到已审核记录直接返回，版本和历史只增加一次。WAL 允许读事务并行，但数据库仍是单写者，这不是横向多节点数据库架构。

**实现依据：** [store.py:L116](../reqflow/projects/store.py#L116) ProjectStore.__init__、[store.py:L173](../reqflow/projects/store.py#L173) connection；[service.py:L325](../reqflow/projects/service.py#L325) ProjectService._execute；[approvals.py:L81](../reqflow/projects/approvals.py#L81) ApprovalStore.review_item。测试：[test_project_item_approvals.py:L66](../tests/gateway/test_project_item_approvals.py#L66) test_parallel_same_item_is_idempotent_and_bulk_review_cannot_reapply；[test_project_worker_performance.py:L15](../tests/gateway/test_project_worker_performance.py#L15) test_project_reader_proceeds_while_another_connection_holds_write_lock。

### Q24：分析结果保存成功，但回复任务没写进去怎么办？

**回答：** save_result 在同一 SQLite 事务写提案、摘要游标、运行状态、事件和 Outbox；队列写入出错会整体回滚。例如测试把回复入队函数替换为磁盘错误，重开数据库后 run 仍是 running，提案、摘要和 Outbox 都不存在。不过原生 Agent 会话文件、Redis、RabbitMQ、飞书发送不在此事务内，所以只能说本地数据库记录原子提交，不能说整个外部链路是分布式事务。

**实现依据：** [store.py:L173](../reqflow/projects/store.py#L173) ProjectStore.connection、[store.py:L731](../reqflow/projects/store.py#L731) save_result；[journal.py:L107](../reqflow/projects/journal.py#L107) JournalStore._queue_delivery。测试：[test_project_durability.py:L76](../tests/gateway/test_project_durability.py#L76) test_result_and_reply_roll_back_together。

### Q25：Inbox 幂等和业务幂等有什么不同？

**回答：** 飞书 Inbox 以应用、群会话、平台消息 ID 去重，重复推送不再创建 run；Web 整理使用项目与 web:幂等键查已有运行。原生群聊额外把账号拼入消息键，并检查重试的正文和触发类型一致，同键换内容返回 409。例如请求已提交但客户端超时，重发同键会取原记录；用户换键重新问同一句则是新请求。这不是按语义或文本内容全局去重，无法承诺不同平台 ID 的相同业务事件只分析一次。

**实现依据：** [store.py:L424](../reqflow/projects/store.py#L424) ProjectStore.ingest、[store.py:L460](../reqflow/projects/store.py#L460) enqueue；[chat.py:L66](../reqflow/projects/chat.py#L66) ChatStore.post_chat。测试：[test_project_durability.py:L54](../tests/gateway/test_project_durability.py#L54) test_events_follow_inbox_and_native_results_without_duplicate_requests；[test_project_native_chat.py:L32](../tests/gateway/test_project_native_chat.py#L32) test_native_messages_are_durable_idempotent_and_not_automatically_analyzed。


## 5. Agent 循环、工具与子任务

### Q26：Agent 到底怎样运行，为什么不是调用一次模型就结束？

**回答：** ReqFlow 把循环控制放在 Runner。模型先收到系统提示、历史和工具定义；返回工具调用时，Runner 解析、执行，再把结果追加到同一上下文，继续请求模型。没有工具调用且有正常回复时才结束，工具也能设置 stop_after_tool_call 主动结束。

主 Agent 默认没有固定轮数上限，具体业务可以设置预算。一次 run 里会发生多次模型推理，所以回合数不能等同于用户发消息次数；同一个 Agent 实例也不能并发复用，当前实现只警告共享状态风险，没有内置互斥锁。

**实现依据：** [loop.py:L469](../reqflow/runner/loop.py#L469)（LoopMixin._handle_tool_calls_in_runner）、[loop.py:L299](../reqflow/runner/loop.py#L299)（_loop_post_response）、[loop.py:L634](../reqflow/runner/loop.py#L634)（_run_impl 内 _run_core 并发警告）；[loop_state.py:L25](../reqflow/model/loop_state.py#L25)（LoopState 默认 max_turns=None）。测试：[test_agentic_loop.py:L25](../tests/agent/test_agentic_loop.py#L25)（test_tool_results_present）、[test_agentic_loop.py:L32](../tests/agent/test_agentic_loop.py#L32)（test_no_tool_calls）。

### Q27：怎样避免 Agent 无限循环？空回复和输出截断怎么办？

**回答：** 循环每轮检查连续全失败的工具批次、最大轮数和费用预算。默认连续五个全失败批次就停止；其中一批有工具成功会清零计数。max_turns 和费用预算都需要调用方配置，达到限制通过 break_reason 返回，不能把停止解释为任务成功。

模型以 length 结束时最多恢复三次；已有正文就续写，纯推理耗尽预算时尝试提高输出上限或要求采取下一步。空响应最多重试两次，仍为空则标记 empty_response。这里是有限恢复，不能宣称任何失败都能自动修好。

**实现依据：** [loop.py:L147](../reqflow/runner/loop.py#L147)（_check_death_spiral）、[loop.py:L265](../reqflow/runner/loop.py#L265)（_loop_safety_checks）、[loop.py:L299](../reqflow/runner/loop.py#L299)（_loop_post_response）；[loop_state.py:L30](../reqflow/model/loop_state.py#L30)（恢复默认值）。测试：[test_agentic_loop.py:L62](../tests/agent/test_agentic_loop.py#L62)、[test_agentic_loop.py:L72](../tests/agent/test_agentic_loop.py#L72)、[test_agentic_loop.py:L82](../tests/agent/test_agentic_loop.py#L82)；tests/runner/test_empty_response.py、tests/runner/test_output_truncated.py。

### Q28：工具并行是不是把所有工具一起 gather？怎样保证写后读顺序？

**回答：** 执行器按模型给出的次序切分：连续的 concurrency_safe 调用组成并行段，其他调用逐个串行，前一段完成才执行下一段。因此 apply_patch 后面的 read_file 会看到修改后的内容。结果最终仍按原调用顺序整理。

execute 默认串行，只有调用显式传 parallel_safe=True 才能加入相邻并行段，这个判断依赖调用者声明，不会证明命令确实独立。Shell 异常会取消同批后续的不安全调用；用户拒绝审批则只形成该工具的拒绝结果，不连带终止兄弟调用。

**实现依据：** [base.py:L1033](../reqflow/model/base.py#L1033)、[base.py:L1267](../reqflow/model/base.py#L1267)（Model.run_function_calls）；[base.py:L480](../reqflow/tools/base.py#L480)（FunctionCall.is_concurrency_safe）；[execute_tool.py:L612](../reqflow/tools/builtin/execute_tool.py#L612)（BuiltinExecuteTool.execute）。测试：[test_tool_concurrency_flags.py:L149](../tests/tools/test_tool_concurrency_flags.py#L149)、[test_tool_concurrency_flags.py:L167](../tests/tools/test_tool_concurrency_flags.py#L167)、[test_tool_concurrency_flags.py:L178](../tests/tools/test_tool_concurrency_flags.py#L178)；[test_approvals.py:L693](../tests/agent/test_approvals.py#L693)。

### Q29：SDK 默认安全吗？CLI 和 Web 的权限默认是否相同？

**回答：** SDK 的 Agent、DeepAgent 默认 permission_mode='allow-all'，DeepAgent 默认 sandbox='off'；基础 Agent 的 approve 默认 None，执行器遇到 None 会跳过审批。只把 permission_mode 改成 ask，不能当成已经提供了交互审批界面。

产品入口要单独说明：CLI 未配置时也是 allow-all，并接入交互或非交互审批适配器；Web 会话默认 auto，接入会话审批回调，OS 沙箱仍从配置读取且默认 off。不能把 Web 的默认模式泛化成整个 SDK 的安全保证。

**实现依据：** [config.py:L108](../reqflow/agent/config.py#L108)（ToolConfig.permission_mode）；[deep.py:L145](../reqflow/agent/deep.py#L145)（DeepAgent.__init__）；[base.py:L305](../reqflow/agent/base.py#L305)（approve 默认）；[base.py:L1177](../reqflow/model/base.py#L1177)（_denied_by_user）；[runtime.py:L977](../reqflow/cli/runtime.py#L977)、[runtime.py:L1213](../reqflow/cli/runtime.py#L1213)（create_agent）；[agent_service.py:L665](../reqflow/gateway/services/agent_service.py#L665)、[agent_service.py:L714](../reqflow/gateway/services/agent_service.py#L714)（AgentService._make_session_approve）。

### Q30：HITL 是怎样暂停和恢复的？没人能够审批时会怎样？

**回答：** 审批发生在工具实际执行之前。ask 会询问文件写入、非只读命令和网络操作；auto 放行普通命令、网络和工作区内写入，但敏感路径、越界写入、危险命令及沙箱提权仍要询问。工具定义始终可见，权限控制不靠隐藏工具。

待审批调用通过 Future 挂起，允许后继续，拒绝转成工具错误供模型调整。等待人工不占工具默认 120 秒超时。需要人工批准的调用如果没有可用 Registry，就直接拒绝；符合自动放行规则的调用仍照常执行。Web 的 IM、cron、非流式调用没有 LiveTurn 时，也遵循这个边界。

**实现依据：** [approvals.py:L452](../reqflow/agent/approvals.py#L452)（classify）、[approvals.py:L665](../reqflow/agent/approvals.py#L665)（make_approve）、[approvals.py:L130](../reqflow/agent/approvals.py#L130)（ApprovalRegistry.wait）；[base.py:L1169](../reqflow/model/base.py#L1169)（_denied_by_user）；[agent_service.py:L714](../reqflow/gateway/services/agent_service.py#L714)（_make_session_approve）。测试：[test_approvals.py:L331](../tests/agent/test_approvals.py#L331)、[test_approvals.py:L693](../tests/agent/test_approvals.py#L693)、[test_approvals.py:L734](../tests/agent/test_approvals.py#L734)。

### Q31：OS 沙箱与权限模式是什么关系？能否保证完全隔离？

**回答：** 两者是独立配置。显式启用 read-only 或 workspace-write 后，execute 通过原生沙箱运行，Git 元数据只读、临时目录私有、网络默认关闭并包含回环地址。allow-all 不会自动关闭已选择的沙箱；escalate=True 在 ask、auto 下仍需人工确认。

后端分别使用 macOS Seatbelt、Linux namespace/seccomp、Windows 限制令牌和 ACL。缺少后端能力会拒绝启动，不能偷偷退回宿主机。Windows 共享 ACL 仍有边界，敏感路径防护也是启动快照，因此适合说原生命令约束，不能说等价于多租户虚拟机。

**实现依据：** [config.py:L352](../reqflow/agent/config.py#L352)（SandboxConfig）；[os_sandbox.py:L1](../reqflow/tools/os_sandbox.py#L1)、[os_sandbox.py:L52](../reqflow/tools/os_sandbox.py#L52)（unsupported_reason）、[os_sandbox.py:L271](../reqflow/tools/os_sandbox.py#L271)（wrap_command）、[os_sandbox.py:L283](../reqflow/tools/os_sandbox.py#L283)（sandbox_environment）；[approvals.py:L469](../reqflow/agent/approvals.py#L469)（classify 提权分支）。测试：[test_os_sandbox.py:L230](../tests/tools/test_os_sandbox.py#L230)、[test_os_sandbox.py:L391](../tests/tools/test_os_sandbox.py#L391)；[test_native_sandbox.py:L215](../tests/tools/test_native_sandbox.py#L215)、[test_native_sandbox.py:L250](../tests/tools/test_native_sandbox.py#L250)、[test_native_sandbox.py:L267](../tests/tools/test_native_sandbox.py#L267)。

### Q32：用户中途补充要求时，steer 会不会打断正在执行的工具？

**回答：** steer 把新指导放入受锁保护的队列，在工具批次之间作为下一次推理的输入消费；它不会强行中断正在执行的工具。调用返回 True 表示运行窗口已接收；有效指导返回 False 时，入口应转成下一轮消息。空文本且无图片也会返回 False。

最容易遗漏的是最终推理期间的竞态：新指导可能已经接收，但来不及进入当前模型。ReqFlow 在结束窗口时保留它，调用方要使用 pop_undelivered_steer 重新排队。SDK 使用者如果不接这个接口，不能宣称每条指导都在当前任务中即时执行。

**实现依据：** [base.py:L1034](../reqflow/agent/base.py#L1034)（Agent.steer）、[base.py:L1115](../reqflow/agent/base.py#L1115)（_begin_steer_window）、[base.py:L1132](../reqflow/agent/base.py#L1132)（_end_steer_window）、[base.py:L1147](../reqflow/agent/base.py#L1147)（pop_undelivered_steer）；reqflow/runner/steer.py（Runner 消费路径）。测试：tests/agent/test_steer.py。

### Q33：task 子 Agent 怎样隔离权限、模型和上下文？

**回答：** 子 Agent 克隆模型及工具绑定，过滤 allowed_tools、denied_tools 和默认禁用工具，继承父审批回调及 sandbox_config。内置 explore、code、research 都走辅助模型、只读工具和只读命令策略，不负责实现修改；默认不继承知识库与工作区，code 才默认继承上下文。

普通配置默认最多一百轮、一千八百秒，内置 explore、code 是二百轮，research 一百五十轮。task 工具每个实例最多三个同时执行，超出排队；spawn_batch 默认也限制三个，嵌套最大深度二且必须显式放行。直接调用注册表的 spawn 不能当成全局并发限流。

**实现依据：** [runtime.py:L48](../reqflow/subagents/runtime.py#L48)（SubagentConfig）、[runtime.py:L168](../reqflow/subagents/runtime.py#L168)（限制）、[runtime.py:L368](../reqflow/subagents/runtime.py#L368)（_select_child_tools）、[runtime.py:L771](../reqflow/subagents/runtime.py#L771)、[runtime.py:L832](../reqflow/subagents/runtime.py#L832)（spawn）、[runtime.py:L1127](../reqflow/subagents/runtime.py#L1127)（spawn_batch）；[builtin_task_tool.py:L88](../reqflow/tools/builtin_task_tool.py#L88)（_free_slot）；[explore.md:L1](../reqflow/subagents/bundled/explore.md#L1)、[code.md:L1](../reqflow/subagents/bundled/code.md#L1)、[research.md:L1](../reqflow/subagents/bundled/research.md#L1)。测试：[test_subagent.py:L167](../tests/agent/test_subagent.py#L167)、[test_subagent.py:L782](../tests/agent/test_subagent.py#L782)、[test_subagent.py:L832](../tests/agent/test_subagent.py#L832)、[test_subagent.py:L1064](../tests/agent/test_subagent.py#L1064)。

### Q34：子 Agent 超时后是不是只能重跑？只读是否绝对不能写？

**回答：** 超时和达到轮数、工具预算都会返回独立 status，并保留已经输出的正文、已完成工具摘要、run_id 和 partial 标记。父 Agent 可以先利用部分结果，必要时通过 resume_from_run_id 把旧输出和工具摘要拼入新任务，增加预算继续，而不是每次从零调查。

这种续接是有界交接，不恢复旧进程的全部内部状态，注册表也只在当前应用生命周期保存运行记录。只读 shell 策略会拒绝显式写命令，但允许测试和 linter，执行的项目代码仍可能写文件；真正的文件约束要依赖另外启用的 OS 沙箱。

**实现依据：** [runtime.py:L69](../reqflow/subagents/runtime.py#L69)（execute_policy 边界）、[runtime.py:L160](../reqflow/subagents/runtime.py#L160)（注册表生命周期）、[runtime.py:L749](../reqflow/subagents/runtime.py#L749)（spawn 恢复拼接）、[runtime.py:L893](../reqflow/subagents/runtime.py#L893)（超时）、[runtime.py:L1049](../reqflow/subagents/runtime.py#L1049)（预算停止）；[builtin_task_tool.py:L248](../reqflow/tools/builtin_task_tool.py#L248)（部分结果封装）。测试：[test_subagent.py:L386](../tests/agent/test_subagent.py#L386)、[test_subagent.py:L427](../tests/agent/test_subagent.py#L427)、[test_subagent.py:L458](../tests/agent/test_subagent.py#L458)、[test_subagent.py:L602](../tests/agent/test_subagent.py#L602)。

### Q35：delegate 与 task 有什么差别？后台进程能否无限派生？

**回答：** delegate 启动独立 ReqFlow CLI 进程，立即返回可等待的进程句柄；它有自己的上下文、模型和工具，只收到自包含任务文本，无法看到父对话或向用户提问。工具只有配置了后台进程注册表才注入，默认最多三个运行中委派，已委派进程不会继续获得 delegate。

启动时读取当前权限模式，只允许使用会话主模型或辅助模型，凭据经环境传递。当前 argv 没有把父 sandbox 参数显式传过去，因此只能宣称继承权限档位，不能宣称继承父 OS 沙箱或文件隔离；同目录写任务需要另外分配 checkout。

**实现依据：** [delegate_tool.py:L44](../reqflow/tools/builtin/delegate_tool.py#L44)（MAX_DEPTH）、[delegate_tool.py:L82](../reqflow/tools/builtin/delegate_tool.py#L82)（并发限制）、[delegate_tool.py:L211](../reqflow/tools/builtin/delegate_tool.py#L211)（BuiltinDelegateTool.delegate）、[delegate_tool.py:L277](../reqflow/tools/builtin/delegate_tool.py#L277)（argv）；[deep.py:L283](../reqflow/agent/deep.py#L283)、[deep.py:L297](../reqflow/agent/deep.py#L297)（工具注入条件）。测试：[test_delegate_tool.py:L134](../tests/tools/test_delegate_tool.py#L134)、[test_delegate_tool.py:L141](../tests/tools/test_delegate_tool.py#L141)、[test_delegate_tool.py:L282](../tests/tools/test_delegate_tool.py#L282)、[test_delegate_tool.py:L490](../tests/tools/test_delegate_tool.py#L490)、[test_delegate_tool.py:L513](../tests/tools/test_delegate_tool.py#L513)。

### Q36：Worktree 能解决哪些并发冲突？是否自动完成合并？

**回答：** Worktree 为任务提供独立工作目录、分支和索引，默认放在仓库内 .reqflow/worktrees，分支前缀 wt/；同名健康 checkout 会复用，失效注册或被普通目录占位会拒绝。它避免多任务直接覆盖同一工作区，但共享 Git 仓库，并不等同于虚拟机。

默认会把忽略的 .env 建成符号链接，所以工作树不是秘密隔离边界；自修复会显式 link=[]。删除拒绝未提交修改，未合并分支保留；合并依赖 Git 自己的锁和冲突处理，不会保证所有并行改动都能无冲突自动集成。

**实现依据：** [worktrees.py:L53](../reqflow/peers/worktrees.py#L53)（默认）、[worktrees.py:L583](../reqflow/peers/worktrees.py#L583)（remove）、[worktrees.py:L627](../reqflow/peers/worktrees.py#L627)（link_ignored）、[worktrees.py:L683](../reqflow/peers/worktrees.py#L683)（ensure）、[worktrees.py:L801](../reqflow/peers/worktrees.py#L801)（merge_back）；[repository.py:L30](../reqflow/selfrepair/repository.py#L30)（candidate_for）。测试：[test_worktrees.py:L117](../tests/peers/test_worktrees.py#L117)、[test_worktrees.py:L141](../tests/peers/test_worktrees.py#L141)、[test_worktrees.py:L156](../tests/peers/test_worktrees.py#L156)；[test_pipeline.py:L94](../tests/selfrepair/test_pipeline.py#L94)。


## 6. 上下文、会话恢复与长期记忆

### Q37：会话恢复是把完整历史重新塞回模型吗？日志有什么限制？

**回答：** SessionLog 采用追加 JSONL，每条消息有 uuid 和 parent_uuid，压缩边界把父节点置空。恢复时优先回放最后有效边界后的消息；记录了模型、目录等 lineage，消费模型或上下文分支变化时可以绕过失效投影，回到规范轨迹。

这保存的是会话过程，不能等同于任意工具副作用的事务恢复。日志写入失败目前只告警，不向上抛错，也没有在这里提供每条记录 fsync 的保证。因此可以说支持恢复和追溯，不能宣称断电后每一步都绝不丢失。

**实现依据：** [session_log.py:L353](../reqflow/memory/session_log.py#L353)（SessionLog）、[session_log.py:L477](../reqflow/memory/session_log.py#L477)（append）、[session_log.py:L503](../reqflow/memory/session_log.py#L503)（append_compact_boundary）、[session_log.py:L983](../reqflow/memory/session_log.py#L983)（load）、[session_log.py:L2107](../reqflow/memory/session_log.py#L2107)（_append）。测试：[test_session_log.py:L473](../tests/memory/test_session_log.py#L473)（test_compact_boundary_breaks_chain）、[test_session_log.py:L501](../tests/memory/test_session_log.py#L501)（test_resume_from_compact_boundary）。

### Q38：第一层上下文压缩删什么，如何避免删掉模型还没读到的结果？

**回答：** 第一层在工作窗口占用约 80% 时触发，按旧到新淘汰工具结果，目标降到约 50%；同时可缩短旧工具参数里的长字符串。它不额外调用模型，给淘汰结果留下工具名、参数或持久化句柄，后续可以按需找回。

当前仍活跃的工具调用轮次会受到保护，包括发起调用的 assistant、参数及刚产生的结果，避免模型尚未消费就被丢弃。这里的 80% 可通过环境配置覆盖；窗口未知时不淘汰，也不能保证仅靠淘汰就一定装得下整个请求。

**实现依据：** [evict.py:L70](../reqflow/compression/evict.py#L70)（阈值）、[evict.py:L105](../reqflow/compression/evict.py#L105)（目标）、[evict.py:L210](../reqflow/compression/evict.py#L210)（live_tool_round_start）、[evict.py:L373](../reqflow/compression/evict.py#L373)（evict_tool_results）、[evict.py:L551](../reqflow/compression/evict.py#L551)（evict_context）；[compress.py:L83](../reqflow/runner/compress.py#L83)（_maybe_compress_messages）。测试：[test_compression.py:L60](../tests/compression/test_compression.py#L60)、[test_compression.py:L66](../tests/compression/test_compression.py#L66)、[test_compression.py:L82](../tests/compression/test_compression.py#L82)；[test_live_tool_round.py:L79](../tests/compression/test_live_tool_round.py#L79)、[test_live_tool_round.py:L90](../tests/compression/test_live_tool_round.py#L90)、[test_live_tool_round.py:L137](../tests/compression/test_live_tool_round.py#L137)。

### Q39：到 95% 后怎样换窗？会话笔记失败会不会阻塞任务？

**回答：** 换窗阈值是 min(compact_token_limit, 模型硬窗口的 95%)，未设置 cap 就按 95%。常规路径先让当前模型写会话笔记，随后保留 system 和末尾待处理用户轮次，把笔记及被移除片段的本地摘要放进新窗口，并记录压缩边界。

笔记生成最多等待 120 秒，失败或空响应保留旧文件，改由本地 dropped_span 摘要接续；请求已经过长等路径会跳过这次模型笔记。因此换窗不是无限上下文，也不是每次都保证生成完整语义摘要，重要细节仍需日志检索补证。

**实现依据：** [manager.py:L71](../reqflow/compression/manager.py#L71)（auto_compact_threshold）、[manager.py:L162](../reqflow/compression/manager.py#L162)（CompressionManager.auto_compact）；[new_window.py:L110](../reqflow/compression/new_window.py#L110)（start_new_context_window）；[notes_author.py:L28](../reqflow/compression/notes_author.py#L28)、[notes_author.py:L91](../reqflow/compression/notes_author.py#L91)（author_session_notes）。测试：[test_new_window.py:L94](../tests/compression/test_new_window.py#L94)、[test_new_window.py:L124](../tests/compression/test_new_window.py#L124)；[test_notes_author.py:L83](../tests/compression/test_notes_author.py#L83)、[test_notes_author.py:L160](../tests/compression/test_notes_author.py#L160)。

### Q40：长期记忆每轮都全量加载吗？选择失败时怎么办？

**回答：** 系统提示只加载会话开始时的 MEMORY.md 索引快照，默认最多 60 行、4000 字节，正文留在主题文件。开启 recall_memories 后，每个用户轮次用辅助模型从实时索引选取相关项，默认最多五条，放到用户消息的 memory_recall 区块。

选择调用默认超时五秒，失败就跳过本次召回，连续三次失败后在本会话熔断；合法的空选择会重置失败计数。当前窗口已出现的文件不会重复注入，换窗移除后可再召回。记忆按用户组织，来源项目只是 provenance，不会自动限制跨项目召回。

**实现依据：** [workspace.py:L597](../reqflow/workspace.py#L597)、[workspace.py:L733](../reqflow/workspace.py#L733)（get_memory_index_prompt）；[recall.py:L163](../reqflow/memory/recall.py#L163)（select_memories）、[recall.py:L197](../reqflow/memory/recall.py#L197)（RecallBreaker）、[recall.py:L228](../reqflow/memory/recall.py#L228)（build_memory_recall）；[config.py:L124](../reqflow/agent/config.py#L124)（WorkspaceMemoryConfig）。测试：[test_memory_recall.py:L167](../tests/memory/test_memory_recall.py#L167)、[test_memory_recall.py:L210](../tests/memory/test_memory_recall.py#L210)、[test_memory_recall.py:L245](../tests/memory/test_memory_recall.py#L245)、[test_memory_recall.py:L372](../tests/memory/test_memory_recall.py#L372)。

### Q41：自动抽取会不会把模型猜测永久写成事实？

**回答：** DeepAgent 默认开启自动抽取，每十轮或压缩前刷新，周期调用还有六十秒冷却，通常在独立后台事件循环执行，单次最多六十秒。批次中已经调用 save_memory 时跳过额外模型抽取；短于二百字符的内容也不值得启动抽取。

抽取写入使用 source='auto_extract'，Workspace 将其放进 memory_candidates，不更新正式记忆索引。只有 verified、manual、user_confirmed 这些来源进入规范目录。这个门禁基于传入的来源标签，不会自动证明内容真实；候选是否被召回还要显式启用相应配置。

**实现依据：** [deep.py:L343](../reqflow/agent/deep.py#L343)（默认 WorkspaceMemoryConfig）；[hooks.py:L429](../reqflow/agent/hooks.py#L429)（MemoryExtractHooks._dispatch_flush）、[hooks.py:L450](../reqflow/agent/hooks.py#L450)（_flush_with_timeout）、[hooks.py:L505](../reqflow/agent/hooks.py#L505)（_flush）、[hooks.py:L677](../reqflow/agent/hooks.py#L677)（_extract_and_save）；[workspace.py:L917](../reqflow/workspace.py#L917)、[workspace.py:L922](../reqflow/workspace.py#L922)（write_memory_entry）。测试：[test_evidence_gate.py:L35](../tests/guardrails/test_evidence_gate.py#L35)、[test_evidence_gate.py:L63](../tests/guardrails/test_evidence_gate.py#L63)。

### Q42：跨会话召回与长期事实记忆有什么区别？

**回答：** 会话召回回答以前做到了哪里。首轮加载当前项目最多三个未完成事项及最近两个会话的用户请求，每轮再按区分度较高的词找相关历史，整个注入区块限制二千字符。仍留在当前上下文的 marker 会去重，避免每轮重复提醒。

正常检索读取本地跨会话索引，不是每轮向量化或调用模型；首轮可能在超时内补处理旧会话遗留的意图批次。意图追踪本身默认每八轮一次辅助调用，DeepAgent 开启、基础配置关闭。索引坏了则跳过召回，不能说所有历史事实都一定可找回。

**实现依据：** [session_recall.py:L43](../reqflow/memory/session_recall.py#L43)（限制）、[session_recall.py:L134](../reqflow/memory/session_recall.py#L134)（select_related）、[session_recall.py:L177](../reqflow/memory/session_recall.py#L177)（render_session_recall）、[session_recall.py:L221](../reqflow/memory/session_recall.py#L221)（build_session_recall）、[session_recall.py:L262](../reqflow/memory/session_recall.py#L262)（session_recall_safe）；[config.py:L145](../reqflow/agent/config.py#L145)（会话召回与意图默认）；[deep.py:L355](../reqflow/agent/deep.py#L355)。测试：[test_session_recall.py:L178](../tests/memory/test_session_recall.py#L178)。


## 7. 资料解析与 Wiki 增量维护

### Q43：从上传一份资料到知识可用，完整链路是什么？

**回答：** 上传先校验格式与文件名，用项目内 SHA-256 去重，把原件移入项目目录，并在 SQLite 登记为 pending。解析任务领取后改为 processing，提取正文成功才变成 ready，同时排入 Wiki 整理任务；失败则保存错误，允许显式重试。

Wiki 再把原始资料和项目记录整理为带来源的事实笔记。原文、笔记、问答是不同产物，上传成功不等于解析完成，更不等于知识已经被正式审批。

**实现依据：** [library.py:L67](../reqflow/projects/library.py#L67)（LibraryStore.register_document）、[library.py:L144](../reqflow/projects/library.py#L144)（claim_document）、[library.py:L153](../reqflow/projects/library.py#L153)（finish_document）；[library_worker.py:L64](../reqflow/projects/library_worker.py#L64)（ProjectLibraryWorker.parse）；[test_project_library.py:L49](../tests/gateway/test_project_library.py#L49)（test_document_ingestion_native_glob_grep_read_and_projection_recovery）。

### Q44：PDF、Office 和文本资料怎样解析，当前有什么限制？

**回答：** 文本优先按 UTF-8 BOM 解码，再尝试 GB18030；JSON 校验后格式化成代码块。PDF、DOCX、XLSX、PPTX 和 HTML 复用项目已有的 Docling 转换器，输出统一正文，避免每种格式自己实现一套解析器。

Office 包超过五千项或解压后超过一百 MB 会拒绝，正文上限二百万字符。扫描件的识别依赖底层 Docling 转换器及其环境；上传入口没有单独的图像 OCR 调度，未提取到文字时明确报错并建议先 OCR，解析器失败也向上报错。

**实现依据：** [document_parser.py:L10](../reqflow/projects/document_parser.py#L10)（_CONVERTERS）、[document_parser.py:L20](../reqflow/projects/document_parser.py#L20)（extract_document）；[library.py:L12](../reqflow/projects/library.py#L12)（MAX_TEXT）；[test_project_document_parser.py:L10](../tests/gateway/test_project_document_parser.py#L10)（test_document_parser_preserves_docling_markdown）、[test_project_document_parser.py:L27](../tests/gateway/test_project_document_parser.py#L27)（test_document_parser_propagates_docling_failure）。

### Q45：解析或知识整理中途重启，是否必须重新上传？

**回答：** 不需要重新上传。原件在项目目录中，任务状态和提取正文由 SQLite 保存；解析失败可以显式重试。恢复逻辑会把 processing 文档恢复为 pending，把运行中的问答重新排队，并将中断的 Wiki 作业记为 interrupted 后新排整理任务。

这里的恢复是基于已持久化原件和任务状态重做相关阶段，不是每个解析器内部都有细粒度断点。没有源码证据支持“所有步骤都从上次 Token 精确续跑”。

**实现依据：** [library.py:L108](../reqflow/projects/library.py#L108)（document_path）、[library.py:L114](../reqflow/projects/library.py#L114)（retry_document）；[wiki.py:L262](../reqflow/projects/wiki.py#L262)（WikiStore.recover_library）；[test_project_library.py:L134](../tests/gateway/test_project_library.py#L134)（test_restart_recovers_jobs_and_reuses_original_discussion_memory）。

### Q46：Markdown 知识库是不是项目的主数据库？

**回答：** 不是。SQLite 保存资料正文、Wiki 页面、版本、关系、作业与问答，Markdown Vault 是可以从数据库重建的投影。导出时写原始提取文本、分类知识页、问答、索引和图谱，并通过临时文件加原子替换避免半文件。

这样保留可浏览和可供文件工具检索的目录，也不把文件系统当跨记录事务数据库。直接改导出的 Markdown 不等于修改业务记录；需要持久生效的编辑仍应走项目接口。

**实现依据：** [library.py:L41](../reqflow/projects/library.py#L41)（atomic_text）、[library.py:L198](../reqflow/projects/library.py#L198)（export_library）；[wiki_vault.py:L27](../reqflow/projects/wiki_vault.py#L27)（export_vault）、[wiki_vault.py:L17](../reqflow/projects/wiki_vault.py#L17)（render_page）；[test_project_wiki_knowledge.py:L74](../tests/gateway/test_project_wiki_knowledge.py#L74)（test_vault_has_typed_pages_yaml_raw_inputs_query_assets_and_rebuildable_indexes）。

### Q47：增量知识整理怎样判断哪些资料发生了变化？

**回答：** 领取 Wiki 作业时，为每个来源计算摘要，摘要包含来源内容以及知识用途、规则和编译策略。与成功作业保存的 source cache 比较，得到 changed_paths 和 removed_paths；普通增量作业没有变化时直接返回，知识检查和规则迁移作业仍可继续处理。

增量粒度是来源文件或记录，不是正文每个句子的差分。编译仍可以按需检索旧资料和旧页面，规则变化也会影响摘要，让原有来源重新进入整理范围。

**实现依据：** [wiki.py:L12](../reqflow/projects/wiki.py#L12)（fingerprint）、[wiki.py:L158](../reqflow/projects/wiki.py#L158)（claim_wiki_job，尤其第172–182行）、[wiki.py:L240](../reqflow/projects/wiki.py#L240)（finish_wiki_job 更新缓存）；[wiki_compiler.py:L45](../reqflow/projects/wiki_compiler.py#L45)（WikiCompiler.compile）；[test_project_wiki_knowledge.py:L44](../tests/gateway/test_project_wiki_knowledge.py#L44)（test_new_evidence_updates_same_nodes_and_preserves_conflict_across_restart）。

### Q48：为什么 Wiki 整理分分析与编辑两阶段，怎样保护人工笔记？

**回答：** 第一阶段读本次变动，输出确实需要更新的主题和人工修改建议；没有需要新增或更新的主题就结束。第二阶段依据分析结果更新相关事实笔记与关系，要求复用同一主题标识，保留原始来源，避免每次消息都生成一份报告。

人工页以及作业期间版本已变化的页面不会被自动覆盖，而是产生 manual_update 建议；成员删除的主题也不能自动恢复。这些保护有服务端检查，但内容归并质量仍依赖模型。

**实现依据：** [wiki_compiler.py:L76](../reqflow/projects/wiki_compiler.py#L76)（validate_analysis）、[wiki_compiler.py:L89](../reqflow/projects/wiki_compiler.py#L89)（validate_compilation）、[wiki_compiler.py:L101](../reqflow/projects/wiki_compiler.py#L101)（WikiCompiler._run 两阶段调用）；[wiki.py:L216](../reqflow/projects/wiki.py#L216)（finish_wiki_job 页面保护）；[test_project_wiki_knowledge.py:L99](../tests/gateway/test_project_wiki_knowledge.py#L99)（test_graph_lint_and_manual_protection_survive_new_sources_and_deletion）。

### Q49：Wiki 整理运行期间资料改变了，旧结果还能提交吗？

**回答：** 提交前会重新比较原始来源指纹、知识规则版本，以及运行前页面是否仍处于有效集合。资料或规则变了，旧作业记为 superseded，并重新排队；写入前还会检查来源、重复主题与关系端点，防止无效结果污染现有知识。

页面单独被编辑时，会按版本转成修改建议。要区分普通 Wiki 问答：它保存的是领取时的来源快照，目前没有同样的最新指纹提交栅栏，不能笼统承诺所有知识输出都这样防旧写。

**实现依据：** [wiki.py:L188](../reqflow/projects/wiki.py#L188)（finish_wiki_job，尤其第194–244行）；[wiki_knowledge.py:L162](../reqflow/projects/wiki_knowledge.py#L162)（finish_wiki_query）；[test_project_library.py:L118](../tests/gateway/test_project_library.py#L118)（test_wiki_compilation_rejects_fabricated_refs_and_discards_outdated_snapshot）；[test_project_wiki_knowledge.py:L140](../tests/gateway/test_project_wiki_knowledge.py#L140)（test_rules_change_discards_running_snapshot_and_rebuilds_source_cache）。


## 8. 混合检索、引用与代码证据

### Q50：生产 Wiki 查询具体使用什么检索方式？

**回答：** 完整配置 Embedding 后，生产 Wiki 使用 BM25、向量余弦与 RRF 混合检索。ranked_sources 直接导入公用 HybridIndex，用本次 query.sources 建索引、嵌入并搜索。

没有 Embedding 配置时，生产默认走标题加权词频与图谱扩展，不能称为 BM25 混合检索。当前向量搜索是 NumPy 精确计算，没有在这条生产链路使用 Qdrant 或近似向量索引。

**实现依据：** [wiki_retrieval.py:L14](../reqflow/projects/wiki_retrieval.py#L14)（ranked_sources）；[wiki_query.py:L69](../reqflow/projects/wiki_query.py#L69)（WikiQueryRunner.answer）、[wiki_query.py:L26](../reqflow/projects/wiki_query.py#L26)（retrieve_sources）；[hybrid.py:L80](../reqflow/retrieval/hybrid.py#L80)（HybridIndex.search）；[test_wiki_hybrid_retrieval.py:L23](../tests/gateway/test_wiki_hybrid_retrieval.py#L23)（test_runner_uses_real_hybrid_path_and_preserves_body_read_validation）。

### Q51：为什么按 Token 切块，中文和引用位置怎样处理？

**回答：** 检索器使用 cl100k_base，默认三百八十四 Token 窗口、六十四 Token 重叠，避免以固定字符数近似模型长度。解码偏移用于保留原文字符区间，每块再拼上标题；块标识由来源、起点和正文的 SHA-256 生成，内容变化会改变身份。

英文词保留下划线与连字符，中文使用相邻双字切分。它没有按标题、段落或句法进行结构切块，因此长表格和跨块语义仍可能被切断，重叠只是缓解。

**实现依据：** [hybrid.py:L12](../reqflow/retrieval/hybrid.py#L12)（tokenize）、[hybrid.py:L29](../reqflow/retrieval/hybrid.py#L29)（chunk_sources）；[test_hybrid_retrieval.py:L35](../tests/knowledge/test_hybrid_retrieval.py#L35)（test_overlapping_chunks_preserve_unicode_offsets_and_change_identity）。

### Q52：BM25 与向量召回在源码中分别怎么算？

**回答：** 词法侧复用 rank_bm25 的 BM25Okapi，根据切词结果打分，只保留分数大于零的候选。语义侧先校验向量维度、有限值和非零范数并归一化，再计算所有块向量与查询向量的点积，这时等价于余弦相似度。

两路默认各取前一百候选，最终按融合顺序选择来源。当前是项目快照内的全量矩阵检索，没有 ANN 和重排模型；随着数据规模增大，索引构建、全量计算和排序开销也会增长。

**实现依据：** [hybrid.py:L65](../reqflow/retrieval/hybrid.py#L65)（HybridIndex.__init__）、[hybrid.py:L80](../reqflow/retrieval/hybrid.py#L80)（search，尤其第90–112行）；[embeddings.py:L15](../reqflow/retrieval/embeddings.py#L15)（normalized）；[test_hybrid_retrieval.py:L91](../tests/knowledge/test_hybrid_retrieval.py#L91)（test_semantic_retrieval_and_document_deduplication）。

### Q53：为什么用 RRF 融合，两路分数是否直接相加？

**回答：** 没有直接相加 BM25 和余弦分数。当前使用倒数排名融合，每个候选在每一路贡献 1 除以六十加排名，再累计两路贡献，避免原始分数尺度不同。单路重复编号只计一票，同分时采用稳定的编号顺序。

融合先发生在块级，输出时再按来源 ref 去重，因此长文不会仅靠多个命中块占满结果。它也不是把同文档所有块的分数求和，默认最终保留十个来源。

**实现依据：** [hybrid.py:L54](../reqflow/retrieval/hybrid.py#L54)（rrf）、[hybrid.py:L115](../reqflow/retrieval/hybrid.py#L115)（HybridIndex.search 融合与来源去重）；[wiki_retrieval.py:L20](../reqflow/projects/wiki_retrieval.py#L20)（ranked_sources）；[test_hybrid_retrieval.py:L28](../tests/knowledge/test_hybrid_retrieval.py#L28)（test_rrf_sums_independent_ranks_without_duplicate_votes）、[test_hybrid_retrieval.py:L91](../tests/knowledge/test_hybrid_retrieval.py#L91)（test_semantic_retrieval_and_document_deduplication）。

### Q54：Embedding 服务怎样配置，是否绑定某一个模型？

**回答：** 生产读取独立的地址、密钥、模型名和维度四项配置，通过 OpenAI 兼容接口接入。四项全无时明确关闭向量检索，部分缺失则报错；服务端还会检查批量响应索引是否缺漏、重复，并按索引恢复原始输入顺序。

因此不能把类的默认模型当成固定生产模型。dimensions 参数仅对 text-embedding-3 系列主动发送，其他兼容服务需要自身输出符合配置的维度，否则校验失败。

**实现依据：** [embeddings.py:L81](../reqflow/retrieval/embeddings.py#L81)（configured_embeddings）；[openai.py:L49](../reqflow/embedding/openai.py#L49)（OpenAIEmbedding._response）、[openai.py:L80](../reqflow/embedding/openai.py#L80)（get_embeddings）；[test_hybrid_retrieval.py:L46](../tests/knowledge/test_hybrid_retrieval.py#L46)（test_batched_api_response_is_ordered_and_indices_are_validated）、[test_hybrid_retrieval.py:L85](../tests/knowledge/test_hybrid_retrieval.py#L85)（test_unconfigured_and_partially_configured_embedding_are_distinct）。

### Q55：Embedding 缓存怎样复用，又怎样失效？

**回答：** 缓存按模型地址、模型名、维度与编码形式组成命名空间，再和完整块文本一起取哈希。重复文本只调用一次，默认每批三十二条、最多四个线程，完成一批即提交 SQLite，后续批失败后重试可以复用已完成部分。

内容、模型或地址变化会自然产生新键，密钥轮换不触发重算。缓存只保存哈希和浮点向量，不保存原文；它没有主动清理旧向量的生命周期策略，也不是候选文档数据库。

**实现依据：** [embeddings.py:L26](../reqflow/retrieval/embeddings.py#L26)（CachedEmbeddings.__init__）、[embeddings.py:L34](../reqflow/retrieval/embeddings.py#L34)（_key）、[embeddings.py:L44](../reqflow/retrieval/embeddings.py#L44)（vectors）、[embeddings.py:L81](../reqflow/retrieval/embeddings.py#L81)（configured_embeddings）；[test_hybrid_retrieval.py:L59](../tests/knowledge/test_hybrid_retrieval.py#L59)（test_cache_reuses_identical_text_and_invalidates_content_and_model）、[test_hybrid_retrieval.py:L75](../tests/knowledge/test_hybrid_retrieval.py#L75)（test_invalid_api_vectors_are_rejected_without_caching）。

### Q56：资料被删除后，向量缓存是否还会把它找出来？

**回答：** 新查询每次依据捕获的项目来源清单重建 HybridIndex，缓存只给这些输入文本提供向量，不能自己补回被删来源。删除原件也会标记引用它的 Wiki 为 stale；因此测试能验证旧原始 ref 不会由向量缓存重新出现。

但这不等于彻底遗忘：stale Wiki 仍可能作为知识源，历史问答也继续保存；已经领取的问答使用旧快照，没有逐源实时撤销栅栏。准确口径是候选与项目隔离，不能承诺全链路立即抹除旧内容。

**实现依据：** [wiki_retrieval.py:L14](../reqflow/projects/wiki_retrieval.py#L14)（ranked_sources）；[library.py:L124](../reqflow/projects/library.py#L124)（delete_document）、[library.py:L204](../reqflow/projects/library.py#L204)（_knowledge_sources）；[wiki_knowledge.py:L143](../reqflow/projects/wiki_knowledge.py#L143)（claim_wiki_query）、[wiki_knowledge.py:L162](../reqflow/projects/wiki_knowledge.py#L162)（finish_wiki_query）；[test_hybrid_retrieval.py:L104](../tests/knowledge/test_hybrid_retrieval.py#L104)（test_cached_deleted_or_other_project_sources_cannot_reappear）。

### Q57：混合检索命中之后，为什么还要图谱扩展和文件工具？

**回答：** 检索结果只作为种子，系统继续沿 Wiki 双向链接及显式关系找相邻页面，再把页面引用的原始来源加入阅读范围。模型先读索引，再按需搜索和分页读取正文，这样可以由概括笔记回到证据，而不是把相似块直接当最终答案。

默认预算九万按字符计，每份来源最多计两万预算，但选中的文件保留全文供分页读取；它不是严格 Token 上限。图谱只是已有页面关系的一层扩展，没有无限递归搜索。

**实现依据：** [wiki_query.py:L26](../reqflow/projects/wiki_query.py#L26)（retrieve_sources，尤其第36–60行）、[wiki_query.py:L69](../reqflow/projects/wiki_query.py#L69)（WikiQueryRunner.answer）；[test_wiki_hybrid_retrieval.py:L12](../tests/gateway/test_wiki_hybrid_retrieval.py#L12)（test_ranked_seeds_keep_graph_evidence_but_not_unrelated_sources）。

### Q58：怎样避免模型伪造引用，已经做到逐结论证据校验了吗？

**回答：** 服务端要求先实际读取 index，再校验 source_refs 属于当前清单，且相应文件已通过 read_file 读取；陌生编号、只搜索未读正文、无效结构会触发一次修正，重复失败就报错。问答保存引用标题、路径和来源开头的摘要，方便追溯。

这属于来源归属与读取行为校验，不是逐结论语义蕴含。任意有效分页读取会登记路径，不能证明全文读完；引用摘要也是原文前一千二百字符，不保证恰好是支撑该句的命中片段。

**实现依据：** [wiki_agent.py:L34](../reqflow/projects/wiki_agent.py#L34)（run_knowledge_agent）、[wiki_agent.py:L67](../reqflow/projects/wiki_agent.py#L67)（validate_evidence）；[library_tools.py:L22](../reqflow/projects/library_tools.py#L22)（ProjectLibraryTools.read_file）；[wiki_knowledge.py:L162](../reqflow/projects/wiki_knowledge.py#L162)（finish_wiki_query）；[knowledge_reader.py:L93](../reqflow/projects/knowledge_reader.py#L93)（_read_evidence）。

### Q59：让 Agent 阅读绑定代码仓库，会不会读到别的项目或密钥？

**回答：** 绑定仓库工具只暴露列文件、读文件和搜索，并对真实解析后的路径检查根目录边界，拦截越界、符号链接逃逸、环境文件、密钥扩展名及依赖缓存。每次 I/O 前后重查当前绑定和项目资格，代码引用则由实际读取结果生成哈希编号。

历史 code 编号不能直接沿用，当前要重新读。这里只提供只读证据，并未给知识助手命令或写入工具；但它是具体路径规则防护，不应包装成能够识别所有任意命名秘密的通用 DLP。

**实现依据：** [workspace_reader.py:L12](../reqflow/projects/workspace_reader.py#L12)（ProjectWorkspaceTools）、[workspace_reader.py:L22](../reqflow/projects/workspace_reader.py#L22)（_path）、[workspace_reader.py:L49](../reqflow/projects/workspace_reader.py#L49)（read_project_file）；[knowledge_reader.py:L93](../reqflow/projects/knowledge_reader.py#L93)（_read_evidence）；[test_project_workspace_reader.py:L154](../tests/gateway/test_project_workspace_reader.py#L154)（test_workspace_reads_reject_secrets_outside_paths_and_rebinding）、[test_project_workspace_reader.py:L196](../tests/gateway/test_project_workspace_reader.py#L196)（test_member_revocation_stops_bound_code_reads）。


## 9. 持久任务、消息投递与恢复

### Q60：为什么 RabbitMQ 消息只放 job_id？发布确认如何避免丢任务？

**回答：** SQLite worker_jobs 保存来源、generation、状态和租约，MQ 只传 job_id，领取时重查业务状态。发布开启 confirms、mandatory、持久消息与持久队列；确认后才记 published，超过三十秒仍可重发。例如 MQ 已收消息、进程在记 published 前崩溃，会重复发布，通过数据库 claim 去重。这刻意接受至少一次派发，没有把数据库提交与 MQ 发布包进分布式事务。

**实现依据：** [broker.py:L15](../reqflow/projects/broker.py#L15) RabbitBroker.open、[broker.py:L29](../reqflow/projects/broker.py#L29) publish；[jobs.py:L39](../reqflow/projects/jobs.py#L39) WorkerJobs.generation、[jobs.py:L83](../reqflow/projects/jobs.py#L83) publishable、[jobs.py:L100](../reqflow/projects/jobs.py#L100) claim；[worker.py:L26](../reqflow/projects/worker.py#L26) ProjectWorker.dispatch_once。测试：[test_project_broker_workers.py:L21](../tests/gateway/test_project_broker_workers.py#L21) test_duplicate_messages_cannot_claim_an_active_job。

### Q61：消费失败到底 ACK、Reject 还是重入队？

**回答：** 正常完成及重复任务直接 ACK；非法且无可识别 job 的消息 Reject、不重入队。业务异常先记数据库：未耗尽则记录下次可用时间后 ACK，由 dispatcher 重发；尝试达五次且失败才标 dead 并 Reject 到死信队列。取消时不确认，由 MQ 重投配合租约回收。不是每次失败立即 requeue。例如模型异常已被 service 记成 run.failed 后返回，worker 可能直接 ACK，不触发这五次自动重试。

**实现依据：** [worker.py:L66](../reqflow/projects/worker.py#L66) ProjectWorker.process；[jobs.py:L145](../reqflow/projects/jobs.py#L145) WorkerJobs.finish；[service.py:L325](../reqflow/projects/service.py#L325) ProjectService._execute。测试：[test_project_broker_workers.py:L137](../tests/gateway/test_project_broker_workers.py#L137) test_dead_job_exposes_failure_and_explicit_retry_can_republish。ACK 分支由实现确认，现有该文件没有真实 RabbitMQ 崩溃注入端到端用例。

### Q62：租约过期后，旧 Worker 为什么不能继续提交？

**回答：** claim 分配随机 owner 和租期，默认九十秒，每三分之一租期续约。Worker 把 job_id、owner 放入 ContextVar，每次进入写事务都验证所有者、running 状态和未过期；回收后旧 owner 写入被拒绝。例如旧模型调用慢，新 Worker 已接管，旧调用回来存结果会触发 stale write。它只保护经过该连接的数据库写，不是外部系统通用 fencing，不能撤回已发送请求或已发生文件副作用。

**实现依据：** [jobs.py:L100](../reqflow/projects/jobs.py#L100) WorkerJobs.claim、[jobs.py:L134](../reqflow/projects/jobs.py#L134) renew、[jobs.py:L194](../reqflow/projects/jobs.py#L194) recover_expired；[store.py:L173](../reqflow/projects/store.py#L173) ProjectStore.connection；[worker.py:L33](../reqflow/projects/worker.py#L33) ProjectWorker.renew、[worker.py:L39](../reqflow/projects/worker.py#L39) execute。测试：[test_project_broker_workers.py:L47](../tests/gateway/test_project_broker_workers.py#L47) test_only_expired_jobs_recover_and_stale_owner_cannot_write。

### Q63：所谓同项目单写者，是不是所有项目工作都串行？

**回答：** 不是。外部作业按资源分锁：governance、wiki、query 共用 project:项目ID，notification 单独用 notification:项目ID，document 不拿该逻辑资源锁；治理和通知还检查较早待处理来源以保持项目内顺序。

代码执行另有项目锁、目录锁，外部模式再申请项目资源租约。例如某项目的文档解析慢，不必阻塞别的项目通知。但所有 SQLite 写事务仍串行，且内存目录锁不能被描述成跨进程、跨主机的全局目录锁。

**实现依据：** [jobs.py:L96](../reqflow/projects/jobs.py#L96) WorkerJobs.resource、[jobs.py:L100](../reqflow/projects/jobs.py#L100) claim、[jobs.py:L229](../reqflow/projects/jobs.py#L229) project_resource；[service.py:L287](../reqflow/projects/service.py#L287) ProjectService._execute_project。测试：[test_project_broker_workers.py:L70](../tests/gateway/test_project_broker_workers.py#L70) test_same_project_has_one_native_worker_and_busy_job_is_not_delayed_by_publish_confirm；[test_project_workspace.py:L177](../tests/gateway/test_project_workspace.py#L177) test_shared_directory_executions_are_serial_and_failure_reaches_group。

### Q64：Outbox 能保证飞书回复 exactly once 吗？

**回答：** 不能。Outbox 唯一幂等键防重复记录，领取生成九十秒 lease_token，完成时只接受当前 token；失败按十、六十、六百、三千六百秒退避，总计最多五次尝试。飞书发送超时上限三十秒。但平台已收到回复、进程在本地确认前崩溃时，重发仍可能产生两条消息。原生群聊可用 outbox_id 派生唯一消息键实现本地去重，飞书外部副作用不能因此获得 exactly once。每轮自动投递最多五次，耗尽后停止自动重试；通用投递重试限 Owner/Manager，成功或 partial 且符合群聊触发条件的结果回复允许有效项目成员走重发入口重排。

**实现依据：** [journal.py:L32](../reqflow/projects/journal.py#L32) BACKOFF、[journal.py:L151](../reqflow/projects/journal.py#L151) JournalStore.claim_delivery、[journal.py:L175](../reqflow/projects/journal.py#L175) finish_delivery、[journal.py:L41](../reqflow/projects/journal.py#L41) retry_delivery；[service.py:L130](../reqflow/projects/service.py#L130) ProjectService.send_delivery、[service.py:L352](../reqflow/projects/service.py#L352)（resend）、[journal.py:L65](../reqflow/projects/journal.py#L65)（requeue_run_reply）；[chat.py:L134](../reqflow/projects/chat.py#L134) ChatStore.deliver_chat。测试：[test_project_durability.py:L93](../tests/gateway/test_project_durability.py#L93) test_reply_retries_after_restart_with_backoff_and_exclusive_lease；[test_project_native_chat.py:L212](../tests/gateway/test_project_native_chat.py#L212) test_native_outbox_recovers_after_chat_commit_before_delivery_ack。

### Q65：重启后是接着上次 Agent 的中间步骤继续吗？

**回答：** 治理分析只读，可把 running run 改回 queued，旧调用记失败，重新 begin_run；不是恢复采样位置或任意工具调用。外部 worker 模式下网关不会直接重置运行中的治理任务，只由 dispatcher 回收过期租约。改代码则区别对待：普通 running execution 重启后失败并提示文件可能已改，只有明确安全的 checkpoint 才允许有限续跑。例如终端写文件到一半崩溃，不能盲目重放整条命令。

**实现依据：** [store.py:L526](../reqflow/projects/store.py#L526) ProjectStore.recover；[service.py:L46](../reqflow/projects/service.py#L46) ProjectService.start；[jobs.py:L194](../reqflow/projects/jobs.py#L194) WorkerJobs.recover_expired；[workspace.py:L173](../reqflow/projects/workspace.py#L173) WorkspaceStore.recover_executions。测试：[test_project_broker_workers.py:L88](../tests/gateway/test_project_broker_workers.py#L88) test_external_gateway_does_not_reset_or_execute_active_analysis；[test_project_workspace.py:L73](../tests/gateway/test_project_workspace.py#L73) test_start_rechecks_role_and_recovery_never_replays_running_writes。

### Q66：旧运行重试，如何避免把新摘要覆盖回去？

**回答：** run 的 cutoff 不随重试增加。begin_run 发现当前讨论 memory 的 cursor 已超过旧 cutoff，就不用这份未来摘要，按旧范围重新取消息；保存摘要时又用 UPSERT 条件要求新 cursor 不小于已有 cursor。

例如旧请求处理到第一条后失败，新请求已汇总到第二条，再重试旧请求仍只能分析第一条，不能把摘要游标从二退回一。它限制的是讨论摘要的单调推进，并不保证旧分析候选与当前正式状态没有冲突，审批仍需版本校验。

**实现依据：** [store.py:L558](../reqflow/projects/store.py#L558) ProjectStore.retry、[store.py:L639](../reqflow/projects/store.py#L639) begin_run、[store.py:L781](../reqflow/projects/store.py#L781) save_result。测试：[test_project_governance.py:L740](../tests/gateway/test_project_governance.py#L740) test_retry_of_old_run_cannot_overwrite_newer_discussion_memory。

### Q67：SSE 断线后怎么补进度，会不会推送整个聊天？

**回答：** SSE 只发项目事件与聊天的最大游标，不携带聊天正文；客户端再按自己的游标拉取。服务端接受 Last-Event-ID，当前游标相同就不重复发更新，默认十五秒心跳也会重新查库，因此别的进程写入或一次唤醒丢失仍能被发现。提交后才触发本地唤醒，每轮检查成员权限，撤销后发 access_revoked 并结束。例如断网期间产生十条事件，重连得到最新游标，具体补多少记录由分页接口完成，不能把 SSE 说成可靠事件逐条投递队列。

**实现依据：** [updates.py:L41](../reqflow/projects/updates.py#L41) project_update_stream；[chat.py:L24](../reqflow/projects/chat.py#L24) ChatStore.update_cursor；[projects.py:L236](../reqflow/gateway/routes/projects.py#L236) project_live_updates。测试：[test_project_live_updates.py:L37](../tests/gateway/test_project_live_updates.py#L37) test_only_committed_writes_wake_listeners、[test_project_live_updates.py:L84](../tests/gateway/test_project_live_updates.py#L84) test_resume_and_heartbeat_recover_external_writes_without_replaying_old_cursor、[test_project_live_updates.py:L109](../tests/gateway/test_project_live_updates.py#L109) test_member_removal_closes_stream_without_pushing_new_content。


## 10. 跨项目授权与进度通信

### Q68：跨项目共享如何授权，撤销后已经排队的消息怎么办？

**回答：** 一方 Owner/Manager 发申请，必须由另一项目 Owner/Manager 接受，申请方不能自批；两项目还必须处于相同且非 archived 的渠道。撤销事务同时取消未完成 Outbox 和排队中的进度问答，读取 feed 与分析上下文也只认 active 连接。

例如批准共享后又撤销，旧信封稍后到达，接收端重查连接后拒收，不再进入模型上下文。但不能声称已被用户读到的内容能被远程抹除，也不能把这套本机共享数据库方案说成任意跨组织联邦协议。

**实现依据：** [communication.py:L33](../reqflow/projects/communication.py#L33) CommunicationStore._same_channel、[communication.py:L38](../reqflow/projects/communication.py#L38) request_connection、[communication.py:L70](../reqflow/projects/communication.py#L70) review_connection、[communication.py:L93](../reqflow/projects/communication.py#L93) revoke_connection、[communication.py:L218](../reqflow/projects/communication.py#L218) accept_peer_progress。测试：[test_project_durability.py:L112](../tests/gateway/test_project_durability.py#L112) test_bilateral_consent_and_native_peers_deliver_both_projects、[test_project_durability.py:L169](../tests/gateway/test_project_durability.py#L169) test_revocation_cancels_pending_delivery_and_hides_received_feed。

### Q69：Peer 消息丢失、伪造或乱序到达时怎样处理？

**回答：** PeerSession 邮箱只传协议、outbox_id、来源项目等引用，接收方从同一数据库核对真实 Outbox、连接、项目和预期 peer_id，再原子写 receipt 与确认；receipt 联合唯一键去重。未确认三十秒后可重试，分析上下文按来源发布顺序取最新。例如旧邮件最后送达不会倒退上下文，对方 object_id 也不能成为本项目依赖端点。这是本地引用核验，不等于网络加密认证或跨库原子通信。

**实现依据：** [transport.py:L13](../reqflow/projects/transport.py#L13) ProjectPeerTransport.peer_id、[transport.py:L29](../reqflow/projects/transport.py#L29) send、[transport.py:L38](../reqflow/projects/transport.py#L38) receive；[communication.py:L198](../reqflow/projects/communication.py#L198) CommunicationStore._context_progress、[communication.py:L218](../reqflow/projects/communication.py#L218) accept_peer_progress；[journal.py:L175](../reqflow/projects/journal.py#L175) JournalStore.finish_delivery。测试：[test_project_durability.py:L142](../tests/gateway/test_project_durability.py#L142) test_lost_peer_mail_is_retried_and_receipt_is_idempotent、[test_project_durability.py:L186](../tests/gateway/test_project_durability.py#L186) test_spoofed_peer_and_wrong_project_cannot_acknowledge_progress、[test_project_durability.py:L205](../tests/gateway/test_project_durability.py#L205) test_old_delivery_arriving_last_cannot_replace_newer_project_context、[test_project_durability.py:L228](../tests/gateway/test_project_durability.py#L228) test_remote_progress_is_evidence_but_remote_objects_are_not_local_endpoints。


## 11. 项目执行、经验、Skill 与自修复

### Q70：工作计划 Agent 审批，和需求审批、改代码有什么区别？

**回答：** 这是三条授权路径。治理审批更新正式对象；ProjectWorkAgent 只生成 work_items 草稿，服务端保存原值和哈希，默认待审，只有请求显式 apply 或管理者批准才落库；代码执行必须原生群聊明确 mode=execute，并由 Owner/Manager 绑定目录后发起。例如模型宣称“用户已授权”不会使服务器写入；任务版本已变会让整份计划回滚。批准需求本身不会自动执行终端或修改代码。

**实现依据：** [work_agent.py:L34](../reqflow/projects/work_agent.py#L34) ProjectWorkAgent、[work_agent.py:L46](../reqflow/projects/work_agent.py#L46) _generate；[work_plans.py:L169](../reqflow/projects/work_plans.py#L169) WorkPlanStore.save_work_plan、[work_plans.py:L219](../reqflow/projects/work_plans.py#L219) _commit_work_plan；[chat.py:L66](../reqflow/projects/chat.py#L66) ChatStore.post_chat；[workspace.py:L84](../reqflow/projects/workspace.py#L84) WorkspaceStore._execution_workspace。测试：[test_project_work_agent.py:L76](../tests/gateway/test_project_work_agent.py#L76) test_stale_approval_rolls_back_entire_batch、[test_project_work_agent.py:L120](../tests/gateway/test_project_work_agent.py#L120) test_model_cannot_authorize_its_own_writes；[test_project_workspace.py:L56](../tests/gateway/test_project_workspace.py#L56) test_execution_is_durable_and_idempotent_without_a_governance_run。

### Q71：Checkpoint 能不能把任意中途工具调用无缝恢复？

**回答：** 不能。这里保存的是逻辑步骤、in_flight、安全标记和修复关联，恢复仍要 Agent 先核对当前文件状态。只有 resume_safe 的记录才可恢复，修复后默认最多一次，并重新检查成员权限、目录和网络授权；新 attempt_token 拒绝旧执行提交或继续调用受保护工具。例如 execute 命令已经开始但未确认完成，测试要求禁止自动重放；有潜在写副作用也不能恢复。执行器默认九百秒、最多五十轮，超限是显式失败，不是无限自治续跑。

**实现依据：** [execution_checkpoints.py:L17](../reqflow/projects/execution_checkpoints.py#L17) ExecutionCheckpoints._assert_execution_attempt、[execution_checkpoints.py:L54](../reqflow/projects/execution_checkpoints.py#L54) resume_repaired_executions；[workspace.py:L114](../reqflow/projects/workspace.py#L114) WorkspaceStore.begin_execution、[workspace.py:L173](../reqflow/projects/workspace.py#L173) recover_executions；[execution.py:L27](../reqflow/projects/execution.py#L27) ProjectExecutor.__init__、[execution.py:L38](../reqflow/projects/execution.py#L38) execute。测试：[test_checkpoints.py:L76](../tests/selfrepair/test_checkpoints.py#L76) test_potential_writes_prevent_automatic_resume、[test_checkpoints.py:L85](../tests/selfrepair/test_checkpoints.py#L85) test_permission_revocation_prevents_resume、[test_checkpoints.py:L95](../tests/selfrepair/test_checkpoints.py#L95) test_recovery_requeues_only_readonly_inflight_steps、[test_checkpoints.py:L109](../tests/selfrepair/test_checkpoints.py#L109) test_crash_with_write_inflight_is_never_replayed、[test_checkpoints.py:L140](../tests/selfrepair/test_checkpoints.py#L140) test_old_attempt_cannot_overwrite_checkpoint_or_execute_tools。

### Q72：经验捕获是否意味着每个错误都会变成下一轮指令？

**回答：** DeepAgent 目前默认捕获工具错误和用户纠正，成功模式捕获关闭；基础 ExperienceConfig 三类捕获都关闭。工具错误采用确定性记录；工具恢复事件还要求开启成功捕获，DeepAgent 默认不会积累这类恢复证据。用户纠正结合对话和工具证据批量交给辅助模型审阅，默认十轮、六十秒冷却、置信阈值 0.8。

捕获和注入有明确区别：工具错误、成功序列保存在磁盘供技能演化使用，提示词检索排除它们及 cold 卡片，主要注入纠正卡。相关性、时间和频率参与排序，默认最多五条；这属于持久化行为经验，不是训练模型权重。

**实现依据：** [deep.py:L361](../reqflow/agent/deep.py#L361)（实际默认）；[config.py:L252](../reqflow/agent/config.py#L252)（ExperienceConfig）；[hooks.py:L931](../reqflow/agent/hooks.py#L931)（ExperienceCaptureHooks.on_tool_end）、[hooks.py:L1079](../reqflow/agent/hooks.py#L1079)（工具恢复证据门禁）、[hooks.py:L1327](../reqflow/agent/hooks.py#L1327)（_should_flush_judge）、[hooks.py:L1393](../reqflow/agent/hooks.py#L1393)（_flush_judge）；[compiled_store.py:L262](../reqflow/experience/compiled_store.py#L262)（get_relevant）。测试：[test_contextual_review.py:L289](../tests/experience/test_contextual_review.py#L289)、[test_contextual_review.py:L314](../tests/experience/test_contextual_review.py#L314)、[test_contextual_review.py:L340](../tests/experience/test_contextual_review.py#L340)。

### Q73：Skill 演化是否默认开启？怎样避免把反复失败固化成技能？

**回答：** Skill 升级需要显式配置，DeepAgent 默认 skill_upgrade=None。启用后默认要求 hot 卡片重复三次，还要求对应工具的成功恢复或同一纠正规则的确认事件；不是任意其他工具成功就能解锁。工具错误类升级还需开启成功模式捕获以积累恢复证据，单独开启 skill_upgrade 不会自动满足这个条件。模型生成候选 SKILL.md，经过格式校验和可扩展 admission gate，才安装为工作区影子技能。

运行时记录使用 episode，默认每五次做保留、提升、修订或回滚判断；连续失败两次先走可扩展处理，否则确定性回滚并禁用文件。它改变的是外部方法文档，不能声称模型在线训练、自我提升一定有效，额外研究 gate 也不是默认内置能力。

**实现依据：** [config.py:L311](../reqflow/agent/config.py#L311)（SkillUpgradeConfig）、[deep.py:L378](../reqflow/agent/deep.py#L378)；[skill_upgrade.py:L107](../reqflow/experience/skill_upgrade.py#L107)（maybe_spawn_skill）、[skill_upgrade.py:L285](../reqflow/experience/skill_upgrade.py#L285)（maybe_update_skill_state）、[skill_upgrade.py:L516](../reqflow/experience/skill_upgrade.py#L516)（get_candidate_cards）、[skill_upgrade.py:L647](../reqflow/experience/skill_upgrade.py#L647)（_index_events）。测试：[test_skill_upgrade.py:L354](../tests/skills/test_skill_upgrade.py#L354)、[test_skill_upgrade.py:L798](../tests/skills/test_skill_upgrade.py#L798)、[test_skill_upgrade.py:L828](../tests/skills/test_skill_upgrade.py#L828)、[test_skill_upgrade.py:L862](../tests/skills/test_skill_upgrade.py#L862)、[test_skill_upgrade.py:L2052](../tests/skills/test_skill_upgrade.py#L2052)。

### Q74：源码自修复怎样触发？会不会把网络抖动当成代码缺陷？

**回答：** 自修复显式 opt-in，必须提供策略和外部验证脚本。工具错误按工具、schema、版本、源码哈希及归一化错误形成指纹，event_key 去重；默认至少出现两次，运行源码可复现且工具登记了 suite，才从 observed 进入 queued，当前任务随后取消并保存检查点。

错误分类会标 transient、arguments、implementation，但 capture 入队没有按这个类别排除网络错误；最终靠基线复现必须触发断言失败来阻挡不适合的修复。策略默认最多尝试两次、改五个文件、补丁六万四千字节，不能说所有运行异常都会自动修。

**实现依据：** [config.py:L12](../reqflow/selfrepair/config.py#L12)（configured_policy）；[models.py:L22](../reqflow/selfrepair/models.py#L22)（RepairPolicy）；[store.py:L59](../reqflow/selfrepair/store.py#L59)（classify）、[store.py:L109](../reqflow/selfrepair/store.py#L109)（RepairStore.capture）；[hooks.py:L58](../reqflow/selfrepair/hooks.py#L58)（SelfRepairHooks.on_tool_end）；[verifier.py:L24](../reqflow/selfrepair/verifier.py#L24)（reproduce）。测试：[test_pipeline.py:L35](../tests/selfrepair/test_pipeline.py#L35)、[test_pipeline.py:L70](../tests/selfrepair/test_pipeline.py#L70)、[test_pipeline.py:L144](../tests/selfrepair/test_pipeline.py#L144)、[test_pipeline.py:L159](../tests/selfrepair/test_pipeline.py#L159)。

### Q75：自修复补丁是谁写的，怎样证明没有顺手改掉验证标准？

**回答：** 修复作者运行在干净固定版本的独立进程，没有工具和发布句柄，只输出包含精确 before/after 的 Proposal。可信应用器只允许策略内已追踪 Python 文件，禁止越界链接，旧文本必须恰好匹配一次；候选 worktree 不链接 .env，生成与应用是两个步骤。

验证先证明旧版复现断言失败，再在新进程、只读源码和断网沙箱中执行复现、回归、工具回放、任务回放及健康检查。脚本必须在候选仓库外，补丁和脚本哈希被绑定；候选或测试发生变化就失效。

**实现依据：** [worker.py:L9](../reqflow/selfrepair/worker.py#L9)（propose）；[pipeline.py:L57](../reqflow/selfrepair/pipeline.py#L57)（_author）、[pipeline.py:L90](../reqflow/selfrepair/pipeline.py#L90)（once）；[repository.py:L89](../reqflow/selfrepair/repository.py#L89)（apply_proposal）；[models.py:L53](../reqflow/selfrepair/models.py#L53)（paths_are_explicit）；[verifier.py:L24](../reqflow/selfrepair/verifier.py#L24)、[verifier.py:L39](../reqflow/selfrepair/verifier.py#L39)、[verifier.py:L58](../reqflow/selfrepair/verifier.py#L58)；[process.py:L24](../reqflow/selfrepair/process.py#L24)（ProbeProcess.check）。测试：[test_pipeline.py:L105](../tests/selfrepair/test_pipeline.py#L105)、[test_pipeline.py:L167](../tests/selfrepair/test_pipeline.py#L167)、[test_pipeline.py:L183](../tests/selfrepair/test_pipeline.py#L183)、[test_pipeline.py:L306](../tests/selfrepair/test_pipeline.py#L306)、[test_pipeline.py:L330](../tests/selfrepair/test_pipeline.py#L330)。

### Q76：验证通过是否立刻热更新？发布、并发与原任务恢复有什么边界？

**回答：** 不会在当前进程热替换模块。Supervisor 再校验证据，把候选复制到受管发布 checkout，提交并启动新版本健康检查，最后用短事务比较并切换 release。默认 automatic_paths 为空，需要审核；自动发布还限于允许路径内、有界正数默认参数变化，敏感源码和函数逻辑改动都需显式批准。

修复租约默认一千八百秒，三分之一周期续租，过期 owner 不能提交；旧基线不能覆盖新 release，健康失败可回滚。原任务默认只续一次，且只能自动重放 read_file、glob、grep；只要可能启动过写副作用就禁止自动续跑，因此不是任意业务的 exactly-once 恢复。

**实现依据：** [supervisor.py:L53](../reqflow/selfrepair/supervisor.py#L53)（publish）、[supervisor.py:L121](../reqflow/selfrepair/supervisor.py#L121)（resume）、[supervisor.py:L136](../reqflow/selfrepair/supervisor.py#L136)（rollback）、[supervisor.py:L156](../reqflow/selfrepair/supervisor.py#L156)（tick）；[repository.py:L47](../reqflow/selfrepair/repository.py#L47)（requires_review）、[repository.py:L54](../reqflow/selfrepair/repository.py#L54)（parameter_only）；[store.py:L151](../reqflow/selfrepair/store.py#L151)（claim）、[store.py:L163](../reqflow/selfrepair/store.py#L163)（renew）、[store.py:L170](../reqflow/selfrepair/store.py#L170)（finish）；[hooks.py:L49](../reqflow/selfrepair/hooks.py#L49)（on_tool_start）；[models.py:L34](../reqflow/selfrepair/models.py#L34)。测试：[test_pipeline.py:L80](../tests/selfrepair/test_pipeline.py#L80)、[test_pipeline.py:L112](../tests/selfrepair/test_pipeline.py#L112)、[test_pipeline.py:L208](../tests/selfrepair/test_pipeline.py#L208)、[test_pipeline.py:L231](../tests/selfrepair/test_pipeline.py#L231)、[test_pipeline.py:L251](../tests/selfrepair/test_pipeline.py#L251)、[test_pipeline.py:L271](../tests/selfrepair/test_pipeline.py#L271)；[test_checkpoints.py:L60](../tests/selfrepair/test_checkpoints.py#L60)、[test_checkpoints.py:L76](../tests/selfrepair/test_checkpoints.py#L76)、[test_checkpoints.py:L109](../tests/selfrepair/test_checkpoints.py#L109)、[test_checkpoints.py:L140](../tests/selfrepair/test_checkpoints.py#L140)。


## 12. 实时文档协作与权限

### Q77：普通在线文档怎样防止两个人同时保存互相覆盖？

**回答：** 普通保存携带读取时的 version，事务内检查当前版本，不一致返回四〇九，要求查看新版本后处理。内容变化才递增版本并保存修订，恢复历史也写成一个新版本，不直接篡改旧记录；标题和默认访问权限也做版本校验。

正文更新会让引用旧文档版本的 Wiki 过期，但不会立即启动模型或改变正式状态。启用实时协作后，旧整篇正文保存和旧恢复接口拒绝写入，避免与 CRDT 同时维护两套正文权威。

**实现依据：** [document_pages.py:L50](../reqflow/projects/document_pages.py#L50)（_check_document_version）、[document_pages.py:L113](../reqflow/projects/document_pages.py#L113)（update_document_page）、[document_pages.py:L185](../reqflow/projects/document_pages.py#L185)（restore_document_page）、[document_pages.py:L72](../reqflow/projects/document_pages.py#L72)（_invalidate_document_source）；[test_project_document_pages.py:L40](../tests/gateway/test_project_document_pages.py#L40)（test_edits_conflict_without_overwriting_and_restore_creates_new_history）、[test_project_document_pages.py:L123](../tests/gateway/test_project_document_pages.py#L123)（test_saving_invalidates_knowledge_citations_without_starting_model_work）、[test_project_document_pages.py:L140](../tests/gateway/test_project_document_pages.py#L140)（test_simultaneous_writers_cannot_both_commit_the_same_base_version）。

### Q78：Y.Doc 和 Markdown 各自负责什么，投影冲突怎样处理？

**回答：** Tiptap 和 Yjs 负责实时正文，Markdown 是供展示、版本和知识读取使用的数据库投影。客户端空闲约七百毫秒后提交 Markdown、CRDT 增量和状态向量；服务端应用增量后比较状态向量，不一致返回四〇九，客户端稍后重试。

状态向量按客户端编号和时钟解码比较，不依赖字节排列顺序。这个校验说明协作状态已对齐，但服务端没有自行从 Y.Doc 生成 Markdown，因此不能声称已经证明任意客户端提交的正文与 CRDT 内容语义一致。

**实现依据：** [useYjsDocument.ts:L160](../web/src/projects/useYjsDocument.ts#L160)（projectContent）、[useYjsDocument.ts:L168](../web/src/projects/useYjsDocument.ts#L168)（投影 flush）；[document_collaboration.py:L240](../reqflow/gateway/document_collaboration.py#L240)（DocumentCollaborationService.project）、[document_collaboration.py:L266](../reqflow/gateway/document_collaboration.py#L266)（_decode_state_vector）；[document_pages.py:L138](../reqflow/projects/document_pages.py#L138)（project_document_page）；[test_project_document_collaboration.py:L165](../tests/gateway/test_project_document_collaboration.py#L165)（test_yjs_projection_accepts_yjs_state_vector_order）。

### Q79：Yjs 实时文档关掉浏览器或 Gateway 重启会丢吗？

**回答：** 编辑者浏览器用按账户、项目和文档隔离的 IndexedDB 保留本地 Y.Doc；服务端用 SQLiteYStore 保存更新并配置检查点。房间清理前写完整状态，再次创建房间会重放持久更新，已有测试覆盖关闭服务后重新恢复正文。

当前源码把协作存储放在主数据库旁的独立 document-collaboration.sqlite3，而非直接写主业务库，避免迁移版本冲突。没有实测证据支持断电任意时刻零丢失，也不能只备份主业务库就认为协作状态已完整备份。

**实现依据：** [useYjsDocument.ts:L90](../web/src/projects/useYjsDocument.ts#L90)（connect）；[document_collaboration.py:L18](../reqflow/gateway/document_collaboration.py#L18)（ProjectYStore）、[document_collaboration.py:L54](../reqflow/gateway/document_collaboration.py#L54)（ProjectYRooms.get_room）、[document_collaboration.py:L72](../reqflow/gateway/document_collaboration.py#L72)（delete_room）、[document_collaboration.py:L164](../reqflow/gateway/document_collaboration.py#L164)（DocumentCollaborationService.__init__）；[test_project_document_collaboration.py:L105](../tests/gateway/test_project_document_collaboration.py#L105)（test_yjs_updates_survive_room_cleanup_and_gateway_restart）、[test_project_document_collaboration.py:L135](../tests/gateway/test_project_document_collaboration.py#L135)（test_yjs_storage_does_not_change_project_database_schema_version）。

### Q80：文档 ACL 与撤权怎样生效，离线操作还能偷偷回放吗？

**回答：** 权限按项目资格、作者或管理员、逐人 ACL、默认权限计算，区分编辑、建议、评论和只读。非编辑者不加载本地写入队列，不能初始化正文或提交文档更新；已在线编辑者撤权后，在下一条入站消息或十秒空闲检查时关闭连接。

ACL 当前限制写作与评审能力，没有“禁止项目成员阅读”的私密文档模式，知识源也按项目收集。评论和建议元数据由业务表保存；建议接受状态本身不代表服务器已经替换正文，还需编辑器产生实际修改。

**实现依据：** [document_pages.py:L42](../reqflow/projects/document_pages.py#L42)（_document_capabilities）、[document_pages.py:L54](../reqflow/projects/document_pages.py#L54)（_document_permission）；[document_collaboration_store.py:L54](../reqflow/projects/document_collaboration_store.py#L54)（set_document_acl）、[document_collaboration_store.py:L194](../reqflow/projects/document_collaboration_store.py#L194)（resolve_document_suggestion）；[document_collaboration.py:L109](../reqflow/gateway/document_collaboration.py#L109)（ProjectDocumentChannel.__anext__）、[document_collaboration.py:L214](../reqflow/gateway/document_collaboration.py#L214)（initialize）；[useYjsDocument.ts:L92](../web/src/projects/useYjsDocument.ts#L92)（connect）；[test_project_document_collaboration.py:L207](../tests/gateway/test_project_document_collaboration.py#L207)、[test_project_document_collaboration.py:L248](../tests/gateway/test_project_document_collaboration.py#L248)、[test_project_document_collaboration.py:L283](../tests/gateway/test_project_document_collaboration.py#L283)（只读与撤权用例）。

### Q81：公开链接如何做到只读、可撤销，又会暴露哪些内容？

**回答：** 拥有文档管理权限的成员创建三十二字节随机令牌，数据库只保存令牌哈希，并绑定单篇文档。匿名接口只返回当前标题、正文和该文档附件；读取时检查撤销、过期和归档状态，附件查询也必须落在这个令牌对应的文档范围内。

撤销会使该文档现有链接失效，不能靠链接获取项目的其他文档或编辑权限。表结构支持过期时间，但当前创建接口没有期限输入；已经被别人下载的内容也不会因撤链自动消失。

**实现依据：** [document_collaboration_store.py:L73](../reqflow/projects/document_collaboration_store.py#L73)（create_document_public_link）、[document_collaboration_store.py:L84](../reqflow/projects/document_collaboration_store.py#L84)（revoke_document_public_links）、[document_collaboration_store.py:L100](../reqflow/projects/document_collaboration_store.py#L100)（public_document）、[document_collaboration_store.py:L142](../reqflow/projects/document_collaboration_store.py#L142)（public_document_attachment）；[document_collaboration.py:L217](../reqflow/gateway/routes/document_collaboration.py#L217)（public_document）；[test_project_document_collaboration.py:L75](../tests/gateway/test_project_document_collaboration.py#L75)（test_public_links_are_read_only_revocable_and_scoped_to_one_document）。

### Q82：既然用了 Yjs 和 SQLite，能直接部署多个 Gateway 吗？

**回答：** 当前不能据此承诺多 Gateway 实时协作。房间、客户端集合、初始化锁和广播都在单进程内存，SQLite 解决持久化，并不会替不同进程传播实时更新。两个进程服务同一文档时，可能各有不同的内存状态。

现阶段应由单 Gateway 拥有协作房间；横向扩展需要补齐房间归属、跨进程消息或共享协作服务，并专门验证恢复与一致性。后台 Worker 能跨进程执行分析任务，不等于实时文档广播也已分布式化。

**实现依据：** [document_collaboration.py:L47](../reqflow/gateway/document_collaboration.py#L47)（ProjectYRooms.__init__）、[document_collaboration.py:L54](../reqflow/gateway/document_collaboration.py#L54)（get_room）、[document_collaboration.py:L164](../reqflow/gateway/document_collaboration.py#L164)（DocumentCollaborationService.__init__）、[document_collaboration.py:L214](../reqflow/gateway/document_collaboration.py#L214)（initialize）；[PROJECT_DOCUMENT_EDITING_AND_COLLABORATION.zh-CN.md:L182](PROJECT_DOCUMENT_EDITING_AND_COLLABORATION.zh-CN.md#L182)（明确说明多 Gateway 未实现跨进程广播、房间租约或共享实时消息总线）。


## 13. 数据库、缓存与部署取舍

### Q83：SQLite 为什么还能支撑这个项目？并发写怎么办？

**回答：** 当前部署重点是本机及单机多 Worker，SQLite 便于安装、备份和事务内维护项目状态。数据库开启 WAL，明确的查询使用 query_only 与 BEGIN，写操作使用 BEGIN IMMEDIATE。只读查询不再无差别竞争写事务预留锁。

WAL 并没有让多个写事务同时提交，写入仍需串行协调。代码还将较重的同步查询移出 asyncio 事件循环。进一步扩到多机时，需要一起考虑数据库、文件资料、会话运行所有权和实时房间，不能只增加 Gateway 进程数量。

**实现依据：** [数据库初始化与 WAL](../reqflow/projects/store.py#L116)、[读写事务](../reqflow/projects/store.py#L173)、[线程化项目查询](../reqflow/gateway/routes/projects.py#L47)。

### Q84：Redis 缓存为什么只接重查询？怎样避免缓存击穿？

**回答：** 当前主要缓存较重的仪表盘类查询。轻量查询直接读数据库，避免额外 Redis 往返。缓存键包含数据库 namespace、持久 revision、方法名和参数，参数中包含项目及调用账户，TTL 是 30 秒。

同一 Gateway 进程中，相同版本与参数的并发冷请求共用一个计算任务，其他请求等待该任务，而不是重复计算。它是进程内的请求合并；多个 Gateway 之间没有分布式 single-flight 锁。Redis 不可用时回源数据库，缓存读错误后五秒内暂停重试缓存。

**实现依据：** [cached_read](../reqflow/projects/service.py#L80)、[版本化缓存与降级](../reqflow/projects/infrastructure.py#L77)、[并发冷缓存测试](../tests/gateway/test_project_worker_performance.py#L103)。

### Q85：缓存命中会不会绕过刚刚发生的成员撤权？

**回答：** 经 ProjectStore 写事务提交的变更，会在同一事务内递增持久 revision。成员撤权提交后，新读取使用新 revision 对应的键，不会再命中撤权前那份缓存；回源方法仍检查当前成员资格。缓存键也包含用户身份，防止账户间复用结果。

这个承诺有明确时序：它针对提交后取得新版本的读取。不能据此宣称已经开始的请求、进行中的模型任务或所有旧衍生内容瞬间撤销；这些需要各自的再次授权或版本校验。直接绕过 Store 改数据库，也不能默认享受同样的版本失效机制。

**实现依据：** [事务内递增 revision](../reqflow/projects/store.py#L173)、[cache_stamp](../reqflow/projects/store.py#L210)、[缓存键构造](../reqflow/projects/infrastructure.py#L85)。

### Q86：如果要部署到多台机器，最先需要改什么？

**回答：** 我会先处理共享状态与执行所有权：用适合多机访问的事务数据库代替本地 SQLite 共享假设，统一资料与工作区存储，明确任务的幂等键、领取权和结果提交检查。随后处理 Gateway 会话路由与 Agent 运行锁，以及 Yjs 房间的跨进程广播。

现有 Redis 与 RabbitMQ 有助于缓存、通知和任务派发，但普通 Agent 的会话缓存、锁与 LiveTurn 仍在进程内，文档房间也有单 Gateway 边界。因此多机部署是下一阶段设计，当前更准确的定位是本地产品和单机多 Worker。

**实现依据：** [ProjectStore](../reqflow/projects/store.py#L116)、[会话锁](../reqflow/gateway/services/agent_service.py#L623)、[实时文档网关](../reqflow/gateway/document_collaboration.py)、[Worker 部署说明](SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)。
