# 项目群聊的原生上下文与记忆

项目群聊复用 `Agent`、`SubagentRegistry`、`CompressionManager`、`SessionLog`、`Workspace` 及原生记忆钩子。站内群聊与飞书群聊各自使用所属项目的存储，不合并渠道或个人助理记忆。

## 执行闭环

1. 依旧由服务端固定执行需求分析、并行依赖与风险分析、主 Agent 综合。原生会话按项目和角色划分；同一次整理中可复用角色 Agent，后续整理或服务重启后从原生日志恢复。
2. 原生 Runner 在模型调用前检查窗口压力，按配置回收旧工具结果、启动新工作窗口。换窗保留系统规则、当前问题及续接信息，并生成会话笔记；历史消息保留在 JSONL 中。
3. 主 Agent 使用原生记忆提取钩子。整理结果和通知先通过现有 `ProjectStore`、Outbox 落盘，然后在运行结束前调用 `flush_pending()`，避免短任务不足十轮就退出而没有提取记忆。JSON 校验失败的角色重试时清理其待提取实例。
4. 下次调用通过原生记忆选择器按当前用户请求召回相关记忆，同时启用原生跨会话检索。完整治理 JSON 用于分析，不作为全文检索查询，避免大快照拖慢本地 FTS。
5. 项目资料检索、Wiki 分析与编写、Wiki 问答同样启用原生会话和召回；它们不写长期记忆。明确发起的项目开发任务使用独立开发会话，并在成功后提取记忆。

## 存储与权限

相对于项目数据库所在目录：

```text
agent-context/<project_id>/
├── sessions/
│   ├── requirement.jsonl
│   ├── dependency.jsonl
│   ├── risk.jsonl
│   ├── main.jsonl
│   ├── main.notes.md
│   ├── knowledge.jsonl
│   ├── execution.jsonl
│   └── wiki_*.jsonl
└── users/<project_id>/
    ├── MEMORY.md
    ├── memory/
    ├── memory_candidates/
    └── conversations/
```

原生会话搜索索引按项目身份隔离。绑定同一个代码目录的两个项目也不共享会话或记忆。

自动提取沿用原生候选隔离机制，写入 `memory_candidates/`，不会自动提升为正式记忆或审批通过的需求。项目开启 `recall_memory_candidates` 后，可按需召回带有来源依据的候选，并明确标注“未经确认”；普通原生 Agent 的默认行为不变。当前项目状态和来源校验仍由 `ProjectStore` 控制。

分析角色不暴露记忆写入工具。记忆提取使用独立、无工具的模型副本，不执行开发 Agent 的文件或终端工具，也不继承治理分析的 JSON 对象输出限制，以兼容原生提取器的 JSON 数组。需求、依赖和风险仍分别返回结构化结果，由主 Agent 合并。

失败的运行不会在结束时补提取记忆；若运行中已触发换窗，原生换窗前钩子仍可能留下候选，同样标记为未经确认，不改变正式状态。

## 大上下文

不再在治理调用前按 140,000 个字符直接拒绝。输入超过当前工作窗口的预算时，使用只读 `read_governance_context` 分段读取已落盘的本次快照，保留完整内容与来源；运行中的旧历史与工具结果由原生压缩机制处理。

压缩沿用个人助理的 `enable_evict`、`enable_auto_compact`、`compact_token_limit` 设置。原始群消息、正式状态、版本、审批和 Wiki 继续使用现有数据层。

## 验证

`tests/gateway/test_project_agent_runtime.py` 使用真实原生 Agent、压缩器、会话日志、SQLite 和 Workspace，只替换模型响应，覆盖自动提取、未确认候选召回、自动换窗、重启续接、跨项目隔离、失败不触发结束补提取、提取输出格式隔离及大快照完整分页。测试不调用真实模型 API，也不发送真实群消息。
