"""Recover presentation noise without relaxing business contracts."""
import json

from pydantic import ValidationError
from pydantic_core import from_json

from reqflow.utils.json_parse import extract_json_object

from .models import ChangeItem, ObjectContent, ProjectError, Proposal


class ModelOutputError(ProjectError):
    """Invalid model output, distinct from authorization and storage failures."""


class GovernanceOutputError(ModelOutputError):
    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial


class GovernanceUnavailableError(ProjectError):
    """A role did not produce an answer within its execution budget."""


def model_json(content):
    result = extract_json_object(content)
    if result is None:
        raise json.JSONDecodeError("模型未返回可解析的 JSON 对象", content, 0)
    return result


def _governance_data(content, errors):
    try:
        return model_json(content)
    except json.JSONDecodeError as exc:
        start = content.find("{")
        if start >= 0:
            try:
                data = from_json(content[start:], allow_partial=True)
            except ValueError:
                data = None
            if isinstance(data, dict) and data:
                errors.append("JSON 未完整解析，已保留可完整读取的字段，不补写截断内容。")
                return data
        text = content.strip()
        if start < 0 and text and not text.startswith(("[", "```json")):
            errors.append("仅返回文字分析，已保留原文供汇总参考，未从中推断候选变更。")
            return {"summary": text}
        raise GovernanceOutputError("没有可读取的分析内容，请重新生成完整结果。") from exc


def _governance_uncertainties(data, errors):
    raw = data.get("uncertainties", [])
    if isinstance(raw, str):
        errors.append("uncertainties 应为数组，已保留原文问题。")
        raw = [raw]
    if not isinstance(raw, list):
        errors.append("uncertainties 格式无效，已隔离该字段。")
        return []
    texts = [text.strip() for text in raw if isinstance(text, str) and text.strip()]
    if len(texts) != len(raw) or len(texts) > 100:
        errors.append("待确认项含无效内容或超过 100 项，已保留上限内的有效原文。")
    return texts[:100]


def governance_output(content, role):
    errors = []
    data = _governance_data(content, errors)
    items = []
    raw_items = data.get("items", [])
    if isinstance(raw_items, dict):
        errors.append("items 应为数组，已按单个候选保留原对象。")
        raw_items = [raw_items]
    if not isinstance(raw_items, list):
        errors.append("items 必须是数组，已隔离该字段并保留其他分析。")
        raw_items = []
    for index, raw in enumerate(raw_items):
        try:
            # Ignore model metadata, while retaining the strict write contract.
            if isinstance(raw, dict):
                raw = {key: value for key, value in raw.items() if key in ChangeItem.model_fields}
                for field in ("source_refs", "uncertainties"):
                    if isinstance(raw.get(field), str):
                        errors.append(f"第 {index + 1} 项 {field} 应为数组，已保留单条原文。")
                        raw[field] = [raw[field]]
                if isinstance(raw.get("after"), dict):
                    raw["after"] = {key: value for key, value in raw["after"].items() if key in ObjectContent.model_fields}
                    if isinstance(raw["after"].get("acceptance"), str):
                        errors.append(f"第 {index + 1} 项 acceptance 应为数组，已保留单条原文。")
                        raw["after"]["acceptance"] = [raw["after"]["acceptance"]]
            item = ChangeItem.model_validate(raw)
        except ValidationError as exc:
            detail = exc.errors(include_input=False, include_url=False, include_context=False)
            errors.append(f"第 {index + 1} 项格式无效：{detail}")
            continue
        if role in ("dependency", "risk") and item.kind not in (role, "open_question"):
            errors.append(f"第 {index + 1} 项超出职责，只允许 {role} 或 open_question。")
        elif len(items) == 6:
            errors.append("候选超过 6 项，请合并后重新输出。")
        else:
            items.append(item)
    uncertainties = _governance_uncertainties(data, errors)
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        errors.append("摘要字段缺失或格式无效，已使用保留候选的原文说明或待确认问题。")
        summary = "\n\n".join(item.reason for item in items) if items else "\n\n".join(uncertainties)
    summary = summary.strip()
    if not summary:
        raise GovernanceOutputError("没有可用摘要、候选或待确认问题。\n" + "\n".join(errors)[:2500])
    if len(summary) > 12000:
        errors.append("摘要超过 12000 字，已保留上限内的原文。")
    proposal = Proposal(summary=summary[:12000], items=items, uncertainties=uncertainties)
    if errors:
        raise GovernanceOutputError("\n".join(errors)[:3000], partial=proposal)
    return proposal


def combine_analyses(analyses, warnings):
    """Retain validated role outputs when synthesis itself is unavailable."""
    summaries, items, uncertainties = [], [], []
    seen = set()
    for analysis in analyses:
        if analysis["summary"] not in summaries:
            summaries.append(analysis["summary"])
        for item in analysis["items"]:
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                items.append(item)
                seen.add(key)
        for text in analysis["uncertainties"]:
            if text not in uncertainties:
                uncertainties.append(text)
    summary = "\n\n".join(summaries)
    if len(summary) > 12000 or len(items) > 6 or len(uncertainties) > 100:
        warnings.append("汇集草稿超过展示上限，摘要保留前 12000 字、候选前 6 项和待确认前 100 项；完整分角色结果可在分析轨迹查看。")
    return Proposal(summary=summary[:12000], items=items[:6], uncertainties=uncertainties[:100]).model_dump()
