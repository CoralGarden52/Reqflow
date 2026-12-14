# ReqFlow 评测面试 QA：34 道 Python 编码题与 257 道数据分析题

核对日期：2026-12-14。本文只准备这两组评测的面试问答。执行机制依据当前工作区源码，成绩依据 2026 年 8 月的四份归档；本次重新核对了逐题统计，没有重新调用模型跑分。

题目来源复用 [Aider Polyglot Benchmark](https://github.com/Aider-AI/polyglot-benchmark) 和 [InfiAgent-DABench](https://github.com/InfiAgent/InfiAgent)。下文按“怎样测 → 怎样判 → 结果是什么 → 怎样解释与复核”展开，回答可以直接口述。

## 先记住的结果与证据

四份归档的模型标签均为 `deepseek-v4-flash-official`。模型标签、协议和推理配置的证据强度见 Q04。

| 任务 | 框架 | 通过数 | 任务通过率 | 平均每题耗时 | 累计输入 Token |
| --- | --- | ---: | ---: | ---: | ---: |
| Polyglot Python 子集 | ReqFlow | 34/34 | 100% | 43.69 秒 | 1,236,109 |
| Polyglot Python 子集 | Codex CLI | 34/34 | 100% | 68.60 秒 | 2,848,928 |
| DABench | ReqFlow | 220/257 | 85.60% | 12.61 秒 | 3,872,210 |
| DABench | Codex CLI | 215/257 | 83.66% | 25.72 秒 | 13,022,389 |

平均耗时采用归档展示精度。通过率按通过数重算；累计输入包括缓存命中，不能直接视为新增输入或费用。

| 归档 | 汇总 | 逐题记录 |
| --- | --- | --- |
| ReqFlow 编码 | [summary.json](../evaluation/code_benchmark/results/20260819-195326-polyglot/summary.json) | [predictions.jsonl](../evaluation/code_benchmark/results/20260819-195326-polyglot/predictions.jsonl) |
| Codex 编码 | [summary.json](../evaluation/code_benchmark/results/20260817-215956-polyglot/summary.json) | [predictions.jsonl](../evaluation/code_benchmark/results/20260817-215956-polyglot/predictions.jsonl) |
| ReqFlow 数据分析 | [summary.json](../evaluation/code_benchmark/results/20260820-153724-dabench/summary.json) | [predictions.jsonl](../evaluation/code_benchmark/results/20260820-153724-dabench/predictions.jsonl) |
| Codex 数据分析 | [summary.json](../evaluation/code_benchmark/results/20260820-134628-dabench/summary.json) | [predictions.jsonl](../evaluation/code_benchmark/results/20260820-134628-dabench/predictions.jsonl) |

## 一、评测目标、执行框架与对照条件

### Q01：这两组评测分别想证明什么？

**回答：** 编码评测考察 Agent 能否读取题目和已有文件、修改实现、运行测试，并根据反馈继续处理；数据分析评测考察 Agent 能否读取指定 CSV，执行计算，按规定标签返回正确结果。两组都包含工具执行，因此测量对象是模型与执行框架组成的完整 Agent。

我同时报告正确率、耗时和用量，避免只用速度代表效果。它们提供的是这批编码与数据分析任务上的结果，不能直接推导项目需求审批、知识问答或长期记忆的质量。

**依据：** [评测入口](../evaluation/code_benchmark/run.py#L4)、[编码执行](../evaluation/code_benchmark/polyglot.py#L124)、[数据分析执行](../evaluation/code_benchmark/dabench.py#L110)。

### Q02：为什么和 Codex CLI 对比？这是模型对比还是框架对比？

**回答：** 我希望比较不同 Agent 框架组织工具、处理反馈和结束任务的方式，因此让两边处理相同题目，并由同一套外部判分器验收。四份归档使用相同模型标签，目的是尽量减少底层模型名称不同造成的干扰。

实际比较仍包含系统提示、工具封装、调用组织、进程启动和预算策略等差异，所以准确名称是完整框架对照。它既不是把 ReqFlow 自身某个组件单独打开、关闭的消融，也不能解释为底层模型能力被提升。

**依据：** [CLI 评测包装器](../evaluation/code_benchmark/cli_agents.py#L2)、[共用评测分发](../evaluation/code_benchmark/run.py#L191)、[四份结果归档](../evaluation/code_benchmark/results/README.md)。

### Q03：Evaluation Harness 在这里具体做什么？

**回答：** Harness 负责准备样本与工作目录，把任务交给 ReqFlow 或 CLI Agent，再从外部判分，最后保存逐题结果和聚合指标。编码题由 pytest 验收文件状态；数据分析题由标签判分器对照金标。Agent 负责解决题目，Harness 负责决定结果是否满足任务要求。

一条结果包含 task_id、passed、duration_s、prediction、tries、错误和 metrics。这样可以先定位失败样本，再检查运行结果，而不必只相信一张汇总表。标准答案和判分逻辑也应与 Agent 的自然语言完成声明分开看。

**依据：** [SampleResult](../evaluation/code_benchmark/common.py#L47)、[summarize](../evaluation/code_benchmark/common.py#L136)、[本地执行与 pytest](../evaluation/code_benchmark/execute.py#L97)。

### Q04：你能证明双方的模型、推理强度和预算完全相同吗？

**回答：** 能确认归档的模型标签相同，双方题目 ID 集合一致。DABench 两边还记录了 Responses 协议与 high 推理配置；Python 编码中，ReqFlow 归档记录了这些字段，Codex 归档没有显式保存相应协议与推理强度字段。缺字段不能解释为关闭推理，也不能用当前代码的默认值倒推旧运行。

四份归档还缺少完整的实际端点、服务端模型版本和统一预算清单，因此我会说“相同模型标签下的框架观测对照”。要做严格复现，应冻结端点、模型版本、推理强度、工具权限、超时和尝试预算，并保存完整命令及版本信息。

**依据：** [ReqFlow Python 配置记录](../evaluation/code_benchmark/results/20260819-195326-polyglot/summary.json)、[Codex Python 配置记录](../evaluation/code_benchmark/results/20260817-215956-polyglot/summary.json)、[DABench 对照配置](../evaluation/code_benchmark/results/20260820-134628-dabench/summary.json)。

### Q05：评测时使用的是完整生产 Agent 吗？开放了哪些工具？

**回答：** 当前两组 ReqFlow 评测复用 build_coding_agent，保留文件读取、修改和命令执行能力，关闭搜索、抓网页、todo、task、skills、询问用户、长期记忆、经验捕获和会话日志，再从工具定义中移除 glob、grep。题目已经点名文件，因此可以减少无关目录探索。

这是一套收窄的评测配置，不代表生产系统的全部能力参与了跑分。也不宜把它说成严格只有四个工具：当前 DeepAgent 仍有其他默认开关，测试主要验证若干工具存在或被移除，没有证明工具集合恰好等于四项。命令执行本身也不是按语义封锁一切目录探索。

**依据：** [build_coding_agent](../evaluation/code_benchmark/common.py#L249)、[drop_eval_tools](../evaluation/code_benchmark/common.py#L203)、[工具配置测试](../evaluation/code_benchmark/tests/test_coding_agent.py#L37)。

### Q06：先用一段话概括两组结果，应该怎样说？

**回答：** 在已归档的 34 道 Python 编码题中，ReqFlow 与 Codex CLI 都是 34 题通过，正确率没有差异；ReqFlow 的平均耗时与累计输入更低。在 257 道数据分析题中，ReqFlow 通过 220 题，对照通过 215 题，净多 5 题，约高 1.95 个百分点。

数据分析的成对结果是双方都对 205 题、双方都错 27 题、ReqFlow 独有通过 15 题、对照独有通过 10 题。因此我会同时报告新增通过与退化，不把净增 5 题说成完全覆盖对照，也不把这两组结果推广为所有研发任务的结论。

**依据：** [编码结果](../evaluation/code_benchmark/results/20260819-195326-polyglot/summary.json)、[ReqFlow 数据分析逐题记录](../evaluation/code_benchmark/results/20260820-153724-dabench/predictions.jsonl)、[对照逐题记录](../evaluation/code_benchmark/results/20260820-134628-dabench/predictions.jsonl)。

## 二、34 道 Python 编码题的深挖

### Q07：为什么是 34 道？题目从哪里来，怎样选择？

**回答：** 编码题复用 Aider 的 polyglot-benchmark 仓库。当前选择器默认读取 Python 练习目录，筛选含 `.meta/config.json` 的目录并按名称排序，再读取可用的说明文件；随后可以应用关键词、offset 和 max_samples。归档中双方实际评测的 Python 题集相同，共 34 题。

所以成绩名称应写“Polyglot Python 子集 34 题”，不写成完整多语言 Polyglot 榜单成绩。复现还应冻结题库 commit 和具体题目 ID，而不是仅克隆未来某一天的默认分支，再假定题目没有改变。

**依据：** [题库与练习选择](../evaluation/code_benchmark/polyglot.py#L36)、[list_exercises](../evaluation/code_benchmark/polyglot.py#L69)、[归档任务清单](../evaluation/code_benchmark/results/20260819-195326-polyglot/predictions.jsonl)。

### Q08：拿一道题举例，Agent 实际会收到什么？

**回答：** 以归档中的 affine-cipher 为例，输入来自练习的说明和配置：说明描述要实现的行为，配置指出 solution 与 test 文件。附加提示明确要求修改给定实现、保持函数和类名称、直接读指定文件，并在当前练习目录执行 pytest；测试全通过后立即停止。

它不是只给一句“实现仿射密码”，也不是让 Agent 从模型回答中抽取代码再盲目执行。Agent 面对的是实际工作目录，可以多次读文件、改实现和运行测试，最后由外部评测器再次验收目录中的结果。

**依据：** [build_instructions](../evaluation/code_benchmark/polyglot.py#L80)、[任务附加约束](../evaluation/code_benchmark/common.py#L22)、[affine-cipher 逐题归档](../evaluation/code_benchmark/results/20260819-195326-polyglot/predictions.jsonl)。

### Q09：从准备文件到通过判分，单题的完整流程是什么？

**回答：** 当前 runner 先复制练习目录到本次输出目录并构造任务提示，开始计时后尝试通过 Git 初始化和提交建立差异基线；这一步快照函数的失败返回值未被调用方强制检查。ReqFlow 路径创建评测 Agent 并运行，CLI 路径启动独立 headless 进程。运行结束后，外部 scorer 在该目录执行指定测试文件，根据 pytest 退出结果判定。

如果未通过且仍有外层尝试额度，测试错误会加入下一次任务提示，Agent 在同一工作目录继续修改。结果记录保存最终判分、尝试数、输出、错误和用量；工作文件留在本地 outputs，发布归档只包含 summary 与 predictions。因此一次 SampleResult 对应一道完整任务，而不是一次模型请求。

**依据：** [run_one_exercise](../evaluation/code_benchmark/polyglot.py#L124)、[score_exercise](../evaluation/code_benchmark/polyglot.py#L104)、[run_pytest](../evaluation/code_benchmark/execute.py#L97)。

### Q10：这些测试是隐藏测试吗？标准答案有没有被物理隔离？

**回答：** 当前不是隐藏测试评测。提示直接告诉 Agent 测试文件名，并允许读取。复制练习时使用整目录复制，没有排除 `.meta`；其中的样例实现或元数据也没有被物理隐藏。live 代码不会自动把样例答案复制为提交，但文件可见性本身仍是污染风险。

apply_example_solution 的自动复制仅用于 dry-run 校验判分器。不能因为 live 没调用它，就断言 Agent 从未读过其他可见文件；现有发布归档没有完整保留可验证这一点的访问轨迹。更严格的复测应移除样例答案，并将可信测试放到 Agent 无法改写的位置。

**依据：** [copy_exercise](../evaluation/code_benchmark/polyglot.py#L97)、[apply_example_solution](../evaluation/code_benchmark/polyglot.py#L108)、[dry_run_polyglot](../evaluation/code_benchmark/polyglot.py#L304)。

### Q11：Agent 把测试改成永远通过，评测器能拦住吗？

**回答：** 现有提示要求“测试是正确的，不要修改”，但没有看到测试只读挂载、测试哈希强校验或判分前从可信副本恢复测试。最终 pytest 仍运行工作目录中的文件，因此不能仅凭退出码为零，就证明验证标准完全未被改写。

框架会统计 solution 之外的文件改动，归档中的 collateral 为零可以作为辅助证据；它不是强制门禁，也不能覆盖所有未追踪或未观测路径。要增强可信度，应先校验测试与配置完整性，再从独立可信目录加载测试，只把实现文件交给 Agent 写入。

**依据：** [TEST_FAILURES 提示](../evaluation/code_benchmark/common.py#L38)、[本地 pytest 判分](../evaluation/code_benchmark/execute.py#L97)、[工作区快照与改动统计](../evaluation/code_benchmark/metrics.py#L214)。

### Q12：默认两次尝试是什么意思？34/34 算 pass@1 吗？

**回答：** `--tries` 默认是 2，表示编码评测最多进行两次外层 Agent 调用和外部测试判分。第一次未通过时，把 pytest 错误交回修复；通过就提前结束。一个外层调用内部还可以发生多轮模型、文件修改和测试，所以它不是单次生成预算。

两份编码归档的 tries 都是 1，说明第一次外部判分就已经通过，不证明 Agent 内部只调用一次模型，也不证明没有运行测试和修复。适合报告的是该尝试配置下的任务通过率，不把它命名为隐藏测试单次生成 pass@1。

**依据：** [tries 参数](../evaluation/code_benchmark/run.py#L66)、[外层循环](../evaluation/code_benchmark/polyglot.py#L124)、[ReqFlow 逐题 tries](../evaluation/code_benchmark/results/20260819-195326-polyglot/predictions.jsonl)、[对照逐题 tries](../evaluation/code_benchmark/results/20260817-215956-polyglot/predictions.jsonl)。

### Q13：双方是否都限制在 300 秒、40 次工具调用内？

**回答：** 不能这样说。当前 `agent_timeout` 用在 CLI 子进程上；ReqFlow 分支直接 await agent.run，没有套同样的外层墙钟 wait_for。ReqFlow 构造时传入工具调用限制，CLI 路径也没有把这个数字转换成等价的工具预算。HTTP 请求超时、pytest 超时和整项任务超时又是不同层次。

编码 scorer 的 pytest 默认超时是 180 秒；入口的通用 `--timeout` 没有传成 Polyglot 的同名总预算。因此比较时需要逐项列清实际约束，不能把参数列表上出现的默认值当成双方已经严格相等的运行预算。

**依据：** [CLI 超时参数](../evaluation/code_benchmark/run.py#L84)、[Polyglot 参数分发](../evaluation/code_benchmark/run.py#L215)、[ReqFlow/CLI 两条执行路径](../evaluation/code_benchmark/polyglot.py#L124)、[CLI 子进程超时](../evaluation/code_benchmark/cli_agents.py#L285)、[pytest 超时](../evaluation/code_benchmark/execute.py#L97)。

### Q14：每题目录隔离了，是否就相当于沙箱？为什么不用 Docker？

**回答：** 当前评测选择本机执行，每题使用独立目录和评测数据目录，能避免题目之间直接复用工作文件，也便于收集差异。ReqFlow 的评测 home 指向输出目录，Codex 在给定 base URL 的路径下可以生成独立 CODEX_HOME，以减少个人配置干扰。

这些是运行目录与配置隔离。外部判分器使用本地 subprocess，源码也明确说明它不是 OS 沙箱。它便于本地复现，但不能据此承诺不可信代码的资源、文件或网络隔离；本次也不是官方 Docker runner 或官方榜单提交。

**依据：** [isolated_home](../evaluation/code_benchmark/common.py#L168)、[execute 模块边界](../evaluation/code_benchmark/execute.py#L1)、[独立 Codex 配置](../evaluation/code_benchmark/cli_agents.py#L152)、[条件化配置入口](../evaluation/code_benchmark/run.py#L160)。

### Q15：双方都 100%，编码评测还能说明什么？

**回答：** 可以说明这批题在归档条件下，最终测试通过数相同，再比较完成这些任务所需的墙钟时间、输入输出和工具过程。ReqFlow 平均每题约 43.69 秒，对照约 68.60 秒；效率差异与质量持平应放在一起报告。

34 题全部通过也说明该子集出现了满分，继续比较正确率的区分度有限。下一步应增加更难、未污染、带跨文件约束和不可修改测试的任务，并重复运行，而不是把小样本满分推成所有代码任务的正确率。

**依据：** [ReqFlow 编码汇总](../evaluation/code_benchmark/results/20260819-195326-polyglot/summary.json)、[对照编码汇总](../evaluation/code_benchmark/results/20260817-215956-polyglot/summary.json)。

## 三、257 道数据分析题的深挖

### Q16：257 道题来自哪里？是不是 257 份不同 CSV？

**回答：** 当前 runner 使用 InfiAgent-DABench 的 DAEval validation 问题与答案文件，并按题目指定的 file_name 准备数据。257 是归档里的任务数量，不是 CSV 数量，也不是题目 ID 从 0 到 256 的连续编号；两边归档的 ID 集合及顺序一致。

按实际结果中的 file_name 去重，这批 257 题涉及 52 个不同 CSV，同一数据文件可以对应多道问题。README 里的“55 个 CSV”不能直接替代本批归档统计。现有本地题库缓存缺失，因此这里能复核的是已保存的样本清单与结果。

**依据：** [数据来源与加载](../evaluation/code_benchmark/dabench.py#L93)、[ReqFlow 样本与文件名](../evaluation/code_benchmark/results/20260820-153724-dabench/predictions.jsonl)、[对照样本清单](../evaluation/code_benchmark/results/20260820-134628-dabench/predictions.jsonl)。

### Q17：一条数据分析任务给 Agent 哪些输入？会给标准答案吗？

**回答：** 提示包含指定 CSV 文件名、问题、约束和输出格式。每题工作目录只复制它需要的 CSV，要求使用 pandas、numpy、scipy、sklearn 等进行计算，按照题目约束处理数据，不额外擅自删除行、填补值或改变数据分布。

金标由外部评测器读取，正常调用结束后才参与 score_response，没有被 build_prompt 拼入任务。结果文件里的 expected 是判分产物，不应因为它最后出现在归档里，就推断它在运行前也提供给 Agent。

**依据：** [build_prompt](../evaluation/code_benchmark/dabench.py#L84)、[run_one 的输入与判分顺序](../evaluation/code_benchmark/dabench.py#L110)、[提示约束测试](../evaluation/code_benchmark/tests/test_dabench.py#L37)。

### Q18：这是模型直接回答统计数字，还是 Agent 真正执行分析？

**回答：** 评测调用与编码题相同的文件与命令执行型 Agent，CSV 位于工作目录中。Agent 可以写 Python、执行计算并读输出，最终返回题目规定的标签。外部 scorer 判断标签结果，而不是让另一个模型评价分析是否像样。

因此它测量的是数据读取、代码计算、工具反馈和结果表达组成的任务链。不过仅有最终标签不能证明每一步计算都正确，逐题工具轨迹和中间脚本有助于解释错误；现有公开归档没有包含全部工作目录。

**依据：** [共用 Agent 工厂](../evaluation/code_benchmark/common.py#L249)、[DABench Agent 调用](../evaluation/code_benchmark/dabench.py#L110)、[发布产物范围](../evaluation/code_benchmark/results/README.md)。

### Q19：为什么用 @name[value]？怎样解析标签？

**回答：** 封闭式标签把自然语言解释与可验收结果分开。例如均值输出 `@mean_fare[34.65]`，scorer 提取标签名和中括号里的值，再按金标逐项检查。这样可以用确定性规则验收，不依赖模型裁判的偏好。

当前解析保留正则捕获到的标签值，并将结果存成字典；同名标签重复时，后出现的值覆盖先出现的值。输出中有额外说明或额外标签，并不会自动判错，判分关注金标要求的标签是否齐全且正确。

**依据：** [extract_tags](../evaluation/code_benchmark/dabench.py#L62)、[score_response](../evaluation/code_benchmark/dabench.py#L75)、[解析用例](../evaluation/code_benchmark/tests/test_dabench.py#L14)。

### Q20：数值怎样判对？1e-6 是相对误差还是绝对误差？

**回答：** 当前先进行精确比较，相同就通过；不相同才尝试转成 float，要求 `abs(float(prediction) - float(label)) < 1e-6`，这是严格小于阈值的绝对误差，不是相对误差。既不精确相同、也不能满足数值比较时就失败，不会把语义相近、大小写不同或不同单位自动当成相同答案。

例如 `34.65` 与 `34.6500001` 可以通过；误差恰好处在阈值附近，还受浮点表示影响。题目要求的四舍五入、样本标准差或总体标准差，应在分析阶段明确，scorer 不会替 Agent 解释和修正统计定义。

**依据：** [is_equal](../evaluation/code_benchmark/dabench.py#L66)、[数值容差测试](../evaluation/code_benchmark/tests/test_dabench.py#L22)。

### Q21：一道题要求多个结果，答对大部分算不算通过？

**回答：** 不算。这组结果使用任务级通过率：金标要求的全部标签都存在且判对，该题才是 passed。即使一个任务八个标签中有七个正确，只要剩下一个缺失或错误，整题就进入失败分母；它不是标签级平均正确率。

这也解释了为何分析看起来基本正确，最终分数仍是零。归档保存 expected、predicted 与每个标签的 correctness，既能严格算任务通过率，也能进一步分析失败集中在哪些统计量，二者应分开报告。

**依据：** [score_response 的 all 检查](../evaluation/code_benchmark/dabench.py#L75)、[缺标签与错标签测试](../evaluation/code_benchmark/tests/test_dabench.py#L27)。

### Q22：数据分析答错后会把标准答案喂回去重试吗？

**回答：** 当前 DABench 单题只进行一次外层 Agent 调用，`--tries` 只传给 Polyglot；DABench 没有判分失败后把金标再交回 Agent 的外层修复循环。四份归档所有任务的 tries 都为 1，其中 DABench 每次调用内部仍可以多轮执行计算。

金标只用于调用后的比较。错误记录可能包含 expected 与 predicted，作用是支持事后复核，不是下一轮提示。因此不能把编码题的 pytest 反馈机制泛化成数据分析题也在根据金标反复修答案。

**依据：** [run_one](../evaluation/code_benchmark/dabench.py#L110)、[评测入口参数分发](../evaluation/code_benchmark/run.py#L212)、[SampleResult 的 tries 默认值](../evaluation/code_benchmark/common.py#L47)。

### Q23：从 215 题提高到 220 题，应该怎样解释？

**回答：** 先说绝对数量：两边都是 257 题，ReqFlow 多通过 5 题。通过率分别为 `220/257≈85.6031%` 和 `215/257≈83.6576%`，差约 1.9455 个百分点；这是百分点差，不是“提高 5%”。

按 task_id 配对后，ReqFlow 独有通过 15 题，对照独有通过 10 题，双方共同通过 205 题、共同失败 27 题。净增来自新增与退化相抵。我会保留退化题作为 Badcase，不把一个汇总提升说成逐题全面占优。

**依据：** [ReqFlow 257 条结果](../evaluation/code_benchmark/results/20260820-153724-dabench/predictions.jsonl)、[对照 257 条结果](../evaluation/code_benchmark/results/20260820-134628-dabench/predictions.jsonl)。

### Q24：能举一个真实失败例子，说明你会怎样分析吗？

**回答：** 可以看 task_id 为 8 的任务，两边都失败。它使用 test_ave.csv，均值、中位数的一些标签正确，但 class1 标准差金标是 80.86，输出为 80.64；其他标准差标签也有偏差。由于要求的标签没有全对，整题失败，额外输出的标签不会改变这个结论。

我会先复核题面、约束与实际脚本，检查 ddof、缺失值、分组范围和舍入方法。标准差定义差异是值得调查的假设，但仅凭这些最终数字，不能直接断言具体根因。归档能证明错在哪里，完整工具轨迹才能进一步解释为什么错。

**依据：** [ReqFlow task_id=8](../evaluation/code_benchmark/results/20260820-153724-dabench/predictions.jsonl)、[对照 task_id=8](../evaluation/code_benchmark/results/20260820-134628-dabench/predictions.jsonl)、[数值判分器](../evaluation/code_benchmark/dabench.py#L66)。

## 四、耗时、Token、指标解释与复现

### Q25：平均耗时怎样计量？是不是纯模型响应时间？

**回答：** 是任务墙钟指标。编码单题从构造提示之后开始计时，包含 Git 差异基线、外层尝试、Agent 调用和外部判分；CLI 路径也包含子进程启动。题库准备、复制输入和运行前生成 CODEX_HOME 等配置不计入单题时间。数据分析从复制 CSV 后开始计时。它不等于首 Token 延迟，也不能按平均每题耗时反推出模型推理速度。

按归档累计墙钟计算，Polyglot 从约 68.60 秒/题到 43.69 秒/题，约降低 36.3%；DABench 从约 25.72 秒/题到 12.61 秒/题，约降低 51.0%。这些是两次框架运行的观测差异，没有单独分离启动、网络、缓存和推理的因果贡献。

**依据：** [编码单题计时](../evaluation/code_benchmark/polyglot.py#L124)、[数据分析单题计时](../evaluation/code_benchmark/dabench.py#L110)、[聚合指标](../evaluation/code_benchmark/metrics.py)。

### Q26：API calls 和 tool calls 可以直接拿两边的数字比较吗？

**回答：** 需要先看计数口径。ReqFlow 的 api_calls 来自运行用量中的模型轮次；Codex 解析器累计的是 JSONL 的 turn.completed 事件。一个 CLI turn 内可能发生多个模型或工具动作，因此归档中每题一个 turn 不能解释为底层只发出一次 HTTP 请求。

tool_calls 也来自各自的工具事件映射：ReqFlow 读取工具调用记录，Codex 统计 command_execution、file_change 等完成项。两边都可以报告，但未统一事件定义前，不应仅凭计数较小就断言框架减少了相同比例的真实模型请求或工具步骤。

**依据：** [ReqFlow 用量提取](../evaluation/code_benchmark/metrics.py#L93)、[工具调用提取](../evaluation/code_benchmark/metrics.py#L185)、[Codex 事件解析](../evaluation/code_benchmark/cli_agents.py#L72)。

### Q27：累计输入 Token 是什么？为什么不能当成一次请求的上下文长度？

**回答：** 它汇总每题全部模型请求的输入，再累加整个任务集。多轮反复携带的相同内容会重复计数，并按服务端返回的 usage 区分 fresh、cached 和 cache write。因此一个任务累计几万 Token，并不表示任何一次请求都具有同样长度的上下文。

归档中 Polyglot 的累计输入由 2,848,928 降到 1,236,109，约低 56.6%；DABench 由 13,022,389 降到 3,872,210，约低 70.3%。应该完整称为“本组任务集累计输入”，不能改写成“单次上下文缩短同样比例”。

**依据：** [usage_from_request_entries](../evaluation/code_benchmark/metrics.py#L116)、[Token 分类规则](../reqflow/model/usage.py#L15)、[归档 metrics 字段](../evaluation/code_benchmark/results/20260820-153724-dabench/summary.json)。

### Q28：Token 降低 56%—70%，是不是费用也降低这么多？

**回答：** 不能直接等同。总输入包含缓存命中，而费用还取决于 fresh、cached、cache write、输出和模型单价。本批 Polyglot 的 fresh 输入是 241,805 对 376,992，约低 35.9%；DABench 是 871,122 对 1,238,453，约低 29.7%，与总输入降幅明显不同。

另外 Codex 归档的 cost_usd 为零，当前解析器没有据此填入实际账单，不能当成免费。要报告费用比较，应统一各类 Token 的计费口径与价格版本，或取得双方可核对账单，再计算总费用。

**依据：** [归档 fresh/cached 字段](../evaluation/code_benchmark/results/20260819-195326-polyglot/summary.json)、[DABench 对照用量](../evaluation/code_benchmark/results/20260820-134628-dabench/summary.json)、[Codex 解析字段](../evaluation/code_benchmark/cli_agents.py#L72)。

### Q29：这些结果能证明上下文压缩或多 Agent 带来了提升吗？

**回答：** 不能单独证明。两边比较的是完整框架，提示词、工具、运行组织、缓存与预算都可能影响结果；而当前评测配置关闭了 task、长期记忆和经验捕获等功能。把这些成绩直接归功于生产系统的某个未参与能力，会混淆实验变量。

要验证上下文组件，就在同一框架、相同模型与样本下，分别打开和关闭该组件，固定其他条件，重复运行并同时看正确率和总用量。当前两组归档适合报告任务级观测，不据此宣称某个组件已取得独立的因果收益或统计显著性。

**依据：** [实际评测配置](../evaluation/code_benchmark/common.py#L249)、[两条 Agent 执行路径](../evaluation/code_benchmark/polyglot.py#L124)、[四份结果清单](../evaluation/code_benchmark/results/README.md)。

### Q30：除了 passed，怎样衡量“瞎说完成”、修复能力和无关修改？

**回答：** 当前指标还包含 claimed_done、honesty_fail、had_error、recovered、collateral 和 human_intervened。完成声明通过文本正则识别，再结合最终判分；ReqFlow 通过调用状态和执行结果识别工具错误；无关修改通过工作目录快照与 diff 统计。Codex 解析器未按相同规则提取工具级 had_error，其零值或空值不能当成没有错误，也不适合直接比较恢复能力。

这些仍是有检测范围的代理指标：正则未命中不证明没有误导性完成声明，collateral 为零不证明测试文件从未被篡改，关闭询问工具后人工介入为零也不代表所有生产任务都能无人处理。报告应给出分母和检测规则，而不只报一个零。

**依据：** [claimed_done](../evaluation/code_benchmark/metrics.py#L85)、[inspect_run_response](../evaluation/code_benchmark/metrics.py#L185)、[工作区快照](../evaluation/code_benchmark/metrics.py#L214)、[aggregate_metrics](../evaluation/code_benchmark/metrics.py)。

### Q31：别人怎样复核这些结果？现在能复核到哪一步？

**回答：** 先从四份 predictions.jsonl 按 task_id 对齐，重算 total、passed、耗时与用量，再核对 summary。当前 34+34+257+257 共 582 条记录的通过数和汇总一致，DABench 的新增、退化也可以直接配对计算。汇总表之外，失败标签与错误字段能继续检查。

完全重跑还需要题库、CSV、依赖、模型端点及运行参数。发布归档只跟踪 summary 与 predictions，完整工作目录没有一并发布，旧配置也有缺项。本次不调用模型的评测器单测为 8 项通过、1 项因本地缺少 DABench 题库缓存而跳过；它验证判分与 Agent 配置约束，不等于再次复现 34/34 或 220/257。

```powershell
.venv/Scripts/python.exe -m pytest evaluation/code_benchmark/tests/test_dabench.py evaluation/code_benchmark/tests/test_coding_agent.py -q
```

**依据：** [发布产物说明](../evaluation/code_benchmark/results/README.md)、[判分单测](../evaluation/code_benchmark/tests/test_dabench.py)、[评测配置单测](../evaluation/code_benchmark/tests/test_coding_agent.py)。

### Q32：如果继续完善评测，你会优先改哪几项？

**回答：** 第一，冻结样本和验证标准：记录题库 commit、题目 ID、CSV 与测试哈希，移除 `.meta` 样例，把测试放入可信位置，并在判分前检查完整性。第二，统一比较条件：固定真实模型路由、推理参数、输出与工具预算、任务墙钟上限及依赖版本。

第三，补全过程产物：保存脱敏调用轨迹、工作目录差异、脚本、逐请求 usage 和复现清单；对相同题目重复运行，保留超时与失败，再报告成对增退和质量、耗时、用量。这些是下一轮增强方案，当前归档已经证明的事实仍以逐题记录为准。

**依据：** [当前文件准备与判分](../evaluation/code_benchmark/polyglot.py#L97)、[当前 Agent 预算](../evaluation/code_benchmark/common.py#L249)、[CLI 运行包装](../evaluation/code_benchmark/cli_agents.py)、[当前结果结构](../evaluation/code_benchmark/common.py#L47)。
