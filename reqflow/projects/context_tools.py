"""Page a durable governance snapshot without dropping evidence at a size cap."""
from reqflow.compression.manager import working_context_window
from reqflow.model.message import Message
from reqflow.tools.base import Tool
from reqflow.utils.tokens import count_tokens

from .store import encode


class GovernanceContextTool(Tool):
    def __init__(self, context):
        super().__init__(name="governance_context")
        self.sections = {key: encode(value) for key, value in context.items()}
        self.register(self.read_governance_context, concurrency_safe=True, is_read_only=True)

    def read_governance_context(self, section: str, offset: int = 0, limit: int = 12000) -> str:
        """Read a section of the current project snapshot using character offsets."""
        if section not in self.sections:
            raise ValueError("只能读取当前上下文清单中的字段。")
        if offset < 0 or not 1 <= limit <= 12000:
            raise ValueError("offset 必须非负，limit 必须在 1–12000 之间。")
        text = self.sections[section]
        return encode({"section": section, "offset": offset, "total": len(text),
                       "content": text[offset:offset + limit],
                       "next_offset": offset + limit if offset + limit < len(text) else None})


def prepare_context(context, model, compact_token_limit=None):
    text = encode(context)
    window = working_context_window(model.context_window, compact_token_limit) if model.context_window else None
    budget = int(window / 3) if isinstance(window, int) and window > 0 else 32000
    if count_tokens([Message(role="user", content=text)], None, model.id) <= budget:
        return text, []
    tool = GovernanceContextTool(context)
    request = encode({"project_id": context["project_id"], "request": context["request"],
        "context_sections": {key: len(value) for key, value in tool.sections.items()},
        "instruction": "完整上下文已保存在本次运行快照。先用 read_governance_context 分段读取 messages、state 及分析结果，"
                       "再按需读取其余字段。必须核对当前快照，不能只凭历史记忆生成结果。只读取本次工具提供的内容。"})
    return request, [tool]
