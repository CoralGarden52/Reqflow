# ReqFlow 相关 Agent 与框架简介

本文介绍 ReqFlow 注释涉及的 11 个项目，每项一段，概括定位、核心机制与典型用途。其中既有面向用户的 Agent 产品，也有开发框架和研究系统。资料核对日期：2026-12-12；具体借鉴位置见[Python 注释中的 Agent 设计借鉴汇总](AGENT_DESIGN_REFERENCES_FROM_PY_COMMENTS.zh-CN.md)。

## 1. Codex

Codex 是 OpenAI 的编程 Agent 产品体系，本文重点介绍 ReqFlow 注释中经常对照的开源 Codex CLI。它在项目环境中读取代码、修改文件、运行命令和测试，通过多轮模型决策与工具执行完成代码理解、功能开发、故障修复和代码审查。其工程设计把执行边界与审批策略分开：操作系统沙箱限制命令能够访问的文件和网络，审批策略决定哪些操作需要人工确认；同时提供交互终端、非交互任务执行和 MCP 扩展，适合本地开发及脚本、CI 工作流。来源：[GitHub](https://github.com/openai/codex)、[CLI 官方介绍](https://learn.chatgpt.com/docs/cli)、[沙箱与审批](https://learn.chatgpt.com/docs/agent-approvals-security)。

## 2. Hermes Agent

Hermes Agent 是 Nous Research 开发的开源通用助手，强调跨会话记忆和从任务经验中积累技能。它把终端工具、历史会话检索、持久记忆、技能文件、定时任务和子 Agent 委派整合到同一运行环境中，使助手能够保留有效做法并在后续任务中复用；用户既可以通过终端交互，也可以通过 Telegram、Discord、Slack 等消息渠道使用同一个助手。Hermes 支持多种模型服务和本地、容器、SSH 等执行后端，适合需要长期运行、远程访问、自动执行任务和持续积累个人工作经验的助手场景。来源：[GitHub 与项目说明](https://github.com/NousResearch/hermes-agent/blob/main/README.md)。

## 3. Claude Code

Claude Code 是 Anthropic 的编程 Agent，可在终端、IDE、桌面应用和浏览器等入口中协助开发。它围绕收集上下文、执行操作、验证结果的循环工作，能够搜索仓库、协调修改多个文件、运行测试和处理 Git 工作流。其扩展机制包括用 `CLAUDE.md` 保存项目约定、用自动记忆保留跨会话经验、用 Skills 封装重复流程、用 Hooks 在操作前后执行命令，以及通过 MCP 和子 Agent 接入外部能力、分派任务。这些机制使它适合在真实代码仓库中承担持续的开发、维护与自动化工作。来源：[GitHub](https://github.com/anthropics/claude-code)、[官方介绍](https://code.claude.com/docs/en/overview)、[工作机制](https://code.claude.com/docs/en/how-claude-code-works)。

## 4. OpenClaw

OpenClaw 是运行在用户自己设备上的开源 AI 助手，强调通过已有聊天渠道使用个人或共享助手。它以 Gateway 作为本地控制中心，统一管理会话、工具、事件和渠道连接，将 Telegram、WhatsApp、Slack、Discord 等消息入口与工作区、记忆及模型运行能力连接起来；状态、记忆和凭证保存在用户控制的设备上，模型与 Agent 执行框架可以通过插件替换。其设计重点是助手的持续运行、多渠道接入和本地状态管理，适合把文件处理、工具操作及日常自动化放进统一的聊天入口。来源：[GitHub 与架构介绍](https://github.com/openclaw/openclaw/blob/main/README.md)。

## 5. OpenCode

OpenCode 是 Anomaly 团队维护的开源编程 Agent，提供终端、桌面和 Web 界面。它通过不同 Agent 角色组织开发任务：内置 `build` 面向实际开发，`plan` 面向分析和代码探索，默认限制文件修改并对 Shell 操作施加权限要求，另有 `general` 子 Agent 处理复杂搜索和多步骤任务。项目还提供模型、工具、MCP、技能、权限与上下文压缩等配置入口，便于围绕项目需求调整执行方式。其特点是把代码执行、分析规划和角色权限放在同一套可配置的开发环境中。来源：[GitHub](https://github.com/anomalyco/opencode/blob/dev/README.md)、[官方文档](https://opencode.ai/docs/)。

## 6. Penguin / PenguinHarness

本文中的 Penguin 对应 ReqFlow 注释明确提到的 PenguinHarness，即 Prism-Shadow 的开源 Agent 运行与应用平台。它把模型调用、工具、记忆、权限、沙箱和用量观察统一到共享底座，并提供桌面、Web、CLI 和 SDK 等入口；多个 Agent 应用可以在其上运行，结合目标模式持续推进任务。其特色是围绕固定底层模型改进提示词、Skills、工具与 Hooks，并通过优化器、评估器和基准任务筛选有效版本，因此既可作为通用助手环境，也可用于构建和迭代具有持续记忆及自我改进流程的 Agent 应用。来源：[GitHub 与项目说明](https://github.com/Prism-Shadow/penguin-harness/blob/main/README.md)。

## 7. OpenAI Agents SDK

OpenAI Agents SDK 是构建 Agent 应用和多 Agent 工作流的开发框架，提供 Python 与 TypeScript 实现。开发者用模型、指令和工具定义 Agent，由 SDK 运行模型调用与工具执行循环，再通过 Handoffs 转移任务控制权，或把其他 Agent 作为工具调用；框架同时提供 Guardrails、人工审批、会话状态和 Tracing，用于控制执行过程并观察每一步发生了什么。应用自身仍负责部署、业务工具和存储等系统边界，适合把 Agent 能力嵌入客服、业务处理、研究分析或其他已有产品。来源：[Python GitHub 仓库](https://github.com/openai/openai-agents-python)、[官方 SDK 指南](https://developers.openai.com/api/docs/guides/agents/sdk)。

## 8. Phidata / Agno

Phidata 是面向开发者的开源多模态 Agent 框架，后来更名并演进为 Agno。早期 Phidata 围绕模型、工具、记忆、知识库和团队协作提供统一接口，支持结构化输出、Agentic RAG、多模态输入及运行监控，使开发者可以组合向量数据库、文档检索和外部工具来构建应用；ReqFlow 注释中的 Phidata 来源主要对应这一时期的模型、知识库、Embedding、向量库及工具模块。当前 Agno 进一步提供 Agent、团队和工作流的服务化运行能力，并通过 AgentOS 管理 API、持久执行、审批和调度，形成从开发框架到运行平台的延伸。来源：[Phidata 原项目说明](https://github.com/agno-agi/phidata/blob/main/README.md)、[Agno 当前项目](https://github.com/agno-agi/agno/blob/main/README.md)。

## 9. MetaGPT

MetaGPT 是以角色分工和标准作业流程（SOP）组织协作的开源多 Agent 框架，典型形态是模拟一家软件公司的工作过程。用户提出需求后，产品经理、架构师、项目经理和工程师等角色按照流程生成用户故事、需求、数据结构、API、文档和代码等交付物；其核心理念是用明确的职责与流程组织多个大模型，而非只让它们自由对话。项目还提供 Data Interpreter 等能力处理数据分析和代码执行任务，适合研究需求到软件交付的多角色协作，以及带有明确中间产物的 Agent 工作流。来源：[GitHub 与项目说明](https://github.com/FoundationAgents/MetaGPT/blob/main/README.md)。

## 10. Magentic-One

Magentic-One 是微软基于 AutoGen 构建的通用多 Agent 系统，面向需要结合网页、文件和代码操作的开放式任务。其原始架构由 Orchestrator 负责规划、分派任务和检查进度，WebSurfer 操作浏览器，FileSurfer 阅读本地文件，Coder 编写代码，ComputerTerminal 执行程序；协调者通过 Task Ledger 维护任务事实和计划，通过 Progress Ledger 跟踪当前进展，在持续受阻时重新规划。它体现了集中协调、专用执行角色和显式进度记录相结合的协作方式，适合跨网页检索、文档处理和编程执行的综合任务。来源：[原始架构说明（AutoGen v0.4.4）](https://github.com/microsoft/autogen/blob/v0.4.4/python/packages/autogen-magentic-one/README.md)。

## 11. CarePilot

CarePilot 是论文《CarePilot: A Multi-Agent Framework for Long-Horizon Computer Task Automation in Healthcare》提出的研究框架，关注医疗标注、医学影像查看、电子病历等软件中的长流程界面操作。它采用 Actor–Critic 分工：Actor 结合界面状态、工具语义及短期和长期记忆预测下一步动作，Critic 评估动作并产生纠正反馈，通过动作、轨迹和全局目标层面的反思更新经验；论文还将经过 Critic 修正的成功轨迹用于训练 Actor，使蒸馏后的推理阶段只保留 Actor。配套的 CareFlow 基准用于评测这类多步骤任务，其主要研究价值在于长流程操作的记忆利用、错误纠正和经验迁移。来源：[论文摘要](https://arxiv.org/abs/2603.24157)、[方法与训练过程](https://arxiv.org/html/2603.24157v1)。
