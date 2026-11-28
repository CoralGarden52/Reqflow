"""Deterministic presentation shared by initial delivery and retries."""
import re

KINDS = {"requirement": "需求", "dependency": "依赖", "risk": "风险", "task": "任务",
         "decision": "决策", "open_question": "待确认问题"}
INTERNAL_REF = (
    r"(?:(?:wiki|memory|state|note):)?\b(?:requirement|dependency|risk|task|decision|open_question|"
    r"msg|cs|run|mem|prj|wiki|doc|note|progress|chat|call|evt|exec|hist)_[a-f0-9]{8,}"
    r"(?::\d+)?(?:…|\.{3})?"
)
METADATA_LINE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\*\*|__)?(?:来源(?:消息|编号|ID)?|消息来源|提案(?:号|编号|ID)?|"
    r"待审批提案|对象(?:编号|ID)|运行(?:编号|ID)|source_refs|target_ref|change_set_id|object_id|run_id)"
    r"(?:\*\*|__)?\s*[:：].*$", re.IGNORECASE,
)


def public_text(text):
    """Hide storage references at presentation boundaries, without changing evidence."""
    text = "\n".join(line for line in text.splitlines() if not METADATA_LINE.match(line))
    text = re.sub(r"[（(][^()（）\n]*" + INTERNAL_REF + r"[^()（）\n]*[)）]", "", text)
    text = re.sub(r"`+(?:" + INTERNAL_REF + r")`+", "", text)
    text = re.sub(INTERNAL_REF, "", text)
    text = re.sub(r"提案[ \t]+(?=已)", "提案", text)
    text = re.sub(r"\[(requirement|dependency|risk|task|decision|open_question)/(create|update|delete)\]",
                  lambda match: {"create": "", "update": "更新", "delete": "删除"}[match[2]]
                  + KINDS[match[1]] + "：", text)
    text = re.sub(r"[（(]\s*[)）]", "", text)
    lines = [line.rstrip() for line in text.splitlines()
             if not re.fullmatch(r"\s*[-*•]?\s*[,，、;；:：]*\s*", line) or not line.strip()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def render_result(context, proposal, result):
    text = f"ReqFlow 讨论整理（覆盖 {len(context['messages'])} 条消息）\n\n{result['summary']}"
    if proposal.items:
        text += "\n\n候选变更（尚未生效）："
        for item in proposal.items:
            title = item.after.title if item.after else next(
                obj["content"]["title"] for obj in context["state"]["objects"]
                if obj["object_id"] == item.target_ref)
            operation = {"create": "", "update": "更新", "delete": "删除"}[item.operation]
            text += f"\n• {operation}{KINDS[item.kind]}：{title}"
        text += ("\n项目状态已改变，提案已过期，请重新整理。" if result["change_set_status"] == "stale" else
                 "\n请由项目负责人或管理员在「待审批」中审核。")
    if proposal.uncertainties:
        text += "\n\n待确认：\n" + "\n".join(f"• {q}" for q in proposal.uncertainties)
    return public_text(text)
