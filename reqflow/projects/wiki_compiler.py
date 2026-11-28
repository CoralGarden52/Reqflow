"""Incremental two-stage knowledge ingestion through native Agent file tools."""
import json
import shutil
import tempfile
from pathlib import Path

from .collaboration_models import WikiAnalysis, WikiCompilation
from .governance import configured_model
from .library import atomic_text, tool_text
from .library_tools import ProjectLibraryTools
from .wiki_agent import run_knowledge_agent, validate_evidence
from .wiki_vault import page_path

EDITOR = """你是项目事实笔记的整理者。根据实际读到的资料、成员原话和项目记忆维护笔记，不审核、不评价、不推测、不反问。
先读取 index.md、purpose.md、schema.md 和 analysis.json，再检索相关原始资料及已有页面。
每页围绕一个具体对象、功能、选择或事件。标题直接点明内容，如“邮箱验证码登录”“竞品官网链接输入”；正文写清实际要求、现状、理由和变化中有来源支持的部分。
同一功能的输入、输出和限制放在同一篇笔记，不按每句话或每个字段拆页。优先直接写业务内容，例如“周宁提出首版面向产品经理，输入竞品官网链接，结果保留原文链接”。
用短段落或少量要点写笔记，不套报告结构，不写抽象导语、泛化总结、建议方案或无依据的评价；资料只够一句就只记一句，不设固定章节或页数。
不附“资料未说明展示方式”“尚未审批”“提出人待确认”等常规尾注。缺少说话人、精确时间或审批记录不妨碍记下原文明确的业务内容，来源没写的直接省略。
不要按“项目概览”“核心能力与功能构成”“技术选型候选”“评分维度”“治理状态”等固定栏目生成报告。确有具体技术选择或评价标准时，只记录来源中明确提到的选择、数值、理由与适用条件。
建页须同时满足：有可追溯的具体事实；以后回答项目问题会复用；现有笔记无法自然容纳为同一主题的一部分。优先更新已有笔记，同一对象或功能只保留一份；不因收到消息、上传资料或运行整理就建页。
空模板、占位稿、重复请求、审批计数、整理过程、状态条目清单、缺口分析、风险评审和“未找到代码证据”都不生成知识页。没有新增事实且现有笔记不需要修订时 pages=[]，不要换个标题重写已有内容；规则迁移时允许核对原始事实后精简旧的自动报告页。
原始资料保留在 raw/ 并通过 source_refs 追溯，不要求每份文档生成摘要页。页面类型只用于存放与检索，不是必须凑齐的栏目；实体用 entity，具体需求用 requirement，明确选择用 decision，其余具体笔记可用 topic。
不要建立聊天记录摘要、发言时间线、取证请求记录、已登记需求清单或风险等级清单。这些属于原始记录或业务管理界面；其中值得保留的具体要求并入对应功能笔记，不重复抄录。
同一主题沿用已有 topic_key，合并新证据与历史上下文，不创建同义重复节点。相关旧的自动页面若有具体内容，沿用原 key 改成清楚的标题和笔记；不要照搬其抽象表达或从旧结论反推事实。
deleted_topics 是成员主动删除的页面，不恢复这些页面，不换标题或换标识重新生成同样的内容。新资料中的独立事实仍可并入其他相关笔记。
content 为 Markdown，直接写事实；不要重复页面标题，不套“原文记载／与课题的关系／推断／未确认／来源”等报告章节。来源、版本和维护状态只保存于元数据。
例如部门介绍只记录部门名称、职责、原话明确给出的目标和业务范围；不推测它与课题的发起、汇报、验收关系，不追加“缺少书面依据”等问题。
实际任务和风险如确需长期记忆，只在对应功能笔记记录已发生的阻碍或已明确的安排，不复制审批库条目、数量、等级和治理口径。
只为相关的真实笔记添加 [[topic_key|标题]]，不为凑图谱制造页面或关系。
relations 为有来源支持的语义关系：关联、依赖、支持、冲突、定义、决策；不能把共同出现当作依赖。
每条关系必须连接本次输出或已有的真实节点。为每个更新节点返回完整的出向关系。
人工维护页面不覆盖：若新资料影响人工内容，将改动建议写入 reviews（manual_update）。
不同说法只在相关事实笔记中注明各自原话，不裁决、不追问。不要生成 conflict 或 gap 审核事项；reviews 只用于不能覆盖人工笔记时的 manual_update 建议。
overview 用几句具体事实和相关笔记链接串起当前项目，不另写整体方案、抽象评价或审批情况。只有模板或过程信息时 overview 留空，不把模板状态写成项目概览。
summary 只写一句简短更新记录，说明新增或更新了哪些实质笔记；没有可记录的内容时只说明没有新的事实，不复述占位稿、审批或整理过程。
只输出需要新增或更新的节点，保留仍有效的旧证据；已删除来源不可继续引用。只有空模板、过程信息或没有新知识时允许 pages=[]，不为完成任务编造笔记。
"""


class WikiCompiler:
    def __init__(self, store, model_factory=configured_model, timeout=240):
        self.store, self.model_factory, self.timeout = store, model_factory, timeout

    async def compile(self, job):
        if not job["snapshot"]["changed_paths"] and not job["snapshot"]["removed_paths"] and job["reason"] not in ("knowledge_lint", "fact_notes_policy_updated"):
            return WikiCompilation(summary="资料没有变化，保留现有知识图谱。")
        if not job["sources"]:
            return WikiCompilation(summary="原始资料已移除，本次没有新增笔记。")
        root = Path(tempfile.mkdtemp(prefix="reqflow-wiki-"))
        try:
            return await self._run(job, root)
        finally:
            shutil.rmtree(root)

    async def _run(self, job, root):
        for source in job["sources"]:
            atomic_text(root / source["path"], tool_text(f"# {source['title']}\n\n来源：{source['ref']}\n\n{source['content']}"))
        for page in job["pages"]:
            atomic_text(root / page_path(page), tool_text(
                f"# {page['title']}\n\ntopic_key: {page['topic_key']}\n维护者：{page['origin']}\n来源：{page['source_refs']}\n\n{page['content']}"))
        manifest = {"sources": job["snapshot"]["sources"], "changed_paths": job["snapshot"]["changed_paths"],
                    "removed_paths": job["snapshot"]["removed_paths"], "deleted_topics": job.get("deleted_topics", []),
                    "relations": job["relations"], "existing_pages": [
                        {"title": p["title"], "topic_key": p["topic_key"], "type": p["page_type"], "origin": p["origin"],
                         "path": page_path(p)} for p in job["pages"]]}
        atomic_text(root / "index.md", "# 项目知识索引\n\n" + json.dumps(manifest, ensure_ascii=False, indent=2))
        atomic_text(root / "purpose.md", job["settings"]["purpose"])
        atomic_text(root / "schema.md", job["settings"]["schema"])
        tools = ProjectLibraryTools(root)

        def callback(record):
            if record["type"] in ("run.started", "tool.started", "tool.completed"):
                self.store.wiki_tool_event(job["job_id"], record)

        def validate_analysis(result):
            validate_evidence(result.source_refs + [ref for review in result.reviews for ref in review.source_refs], job["sources"], tools)
            if any(path not in tools.read_paths for path in job["snapshot"]["changed_paths"]):
                from .models import ProjectError
                raise ProjectError("知识分析未实际读取本次变动资料。")
            if any(review.kind != "manual_update" for review in result.reviews):
                from .models import ProjectError
                raise ProjectError("Wiki 只记录事实，不生成知识缺口或冲突审核事项。")
            if job["reason"] == "fact_notes_policy_updated" and any(
                    page_path(page) not in tools.read_paths for page in job["pages"] if page["origin"] == "agent"):
                from .models import ProjectError
                raise ProjectError("规则迁移需要实际读取已有的自动笔记，再决定保留或改写。")

        def validate_compilation(result):
            refs = [ref for page in result.pages for ref in page.source_refs]
            refs += [ref for relation in result.relations for ref in relation.source_refs]
            refs += [ref for review in result.reviews for ref in review.source_refs]
            validate_evidence(refs, job["sources"], tools)
            if any(review.kind != "manual_update" for review in result.reviews):
                from .models import ProjectError
                raise ProjectError("Wiki 只记录事实，不生成知识缺口或冲突审核事项。")
            if {page.key for page in result.pages} & {page["topic_key"] for page in job.get("deleted_topics", [])}:
                from .models import ProjectError
                raise ProjectError("成员删除的笔记不能自动恢复，请将新事实并入其他相关笔记。")

        analysis = await run_knowledge_agent(job["project_id"], root, tools, self.model_factory, WikiAnalysis,
            "分析本次变动来源，提取可写入项目笔记的具体事实、成员要求、选择、反馈和变化，不写抽象报告。\n"
            "先读取规则和所有 changed_paths 的完整内容，再按需检索旧资料与已有知识。topics 仅列确实需要新增或更新的事实笔记主题。\n"
            "topics 以实际功能、对象或事件命名，保留必要的说话人、时间与事实依据，不按概览、技术选型、评分、治理等栏目凑主题。\n"
            "同一功能的输入、输出和限制归为同一主题，不把每句话拆成一页。缺少说话人、精确日期或审批记录时省略，不将其自动列为知识缺口，也不在每条事实后附信息缺失声明。\n"
            "空模板、占位稿、重复请求和整理或审批过程不作为知识主题，不要求每份文档都有主题；没有实质信息时 topics=[]。\n"
            "只有有来源支持、今后可复用、无法自然并入已有笔记的具体事实才建议新建页面，优先更新同一对象的已有笔记；不为每次整理或每份资料生成文档。deleted_topics 不恢复。\n"
            "不检查项目合规、审批、材料齐全与否，不推断课题归属和因果，不生成缺口清单、风险评审或追问。不同说法可记录各自原话，不裁决。\n"
            "记忆只用于恢复上下文；原始文档和成员原话才是事实依据，自动分析摘要和旧 Wiki 的推断、问题、审核意见不能当成新事实。已有报告页的有效事实核对后改写成简短笔记。\n"
            "reviews 只允许新事实确需改动人工笔记时的 manual_update 建议，其余情况为空。page_keys 只能用清单中已有标识。\n"
            "summary 只用一句简短中文说明哪些事实笔记需要更新，不复述资料内容，不输出条目统计、审核结论或缺口清单。\n"
            "此阶段只输出结构化分析，不生成页面。",
            "请读取 index.md、purpose.md、schema.md，分析本次资料变动。" + (
                "本次是旧 Wiki 的事实笔记规则迁移，existing_pages 是待检查改写的历史草稿，不能假定它们符合新规则。"
                "请实际读取每个现有自动页面以及相关原始资料。即使没有新增业务事实，也要把含推断、审核章节、缺口、统计或报告式内容的页面列入 topics，"
                "供下一阶段保留其中具体事实并精简重写。人工页面不覆盖。没有必要新建页面。"
                if job["reason"] == "fact_notes_policy_updated" else ""), self.timeout, callback, validate_analysis,
            runtime=self.store.agent_runtime)
        self.store.save_wiki_analysis(job["job_id"], analysis)
        if not analysis.topics:
            return WikiCompilation(summary="没有需要新增或更新的事实笔记。", reviews=analysis.reviews)
        atomic_text(root / "analysis.json", analysis.model_dump_json(indent=2))
        result = await run_knowledge_agent(job["project_id"], root, tools, self.model_factory, WikiCompilation, EDITOR,
            "请根据 analysis.json 更新项目事实笔记及其关联。实际阅读并复用相关已有知识，只整理有依据的具体内容，不生成报告或占位笔记。" + (
                "本次为规则迁移：逐一改写分析列出的旧自动页面，沿用原 key，保留原始资料支持的具体事实，去掉推断、未确认、治理统计及审核段落。"
                "这属于修订旧内容，即使没有新业务事实也应输出修订页。不要把既有报告视为已经完成的事实笔记。"
                if job["reason"] == "fact_notes_policy_updated" else ""), self.timeout, callback, validate_compilation,
            runtime=self.store.agent_runtime)
        for review in analysis.reviews:
            if review not in result.reviews:
                result.reviews.append(review)
        return result
