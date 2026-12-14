"""Usable model analysis survives malformed envelopes and incomplete retries."""
import asyncio
import json

import pytest

from reqflow.projects.governance import GovernanceAgent, GovernanceRunner
from reqflow.projects.model_output import GovernanceOutputError, governance_output
from reqflow.projects.models import Proposal
from reqflow.projects.store import ProjectStore


def risk(ref="message"):
    return {"kind": "risk", "after": {"title": "登录恢复流程待明确"},
            "reason": "成员提出需要明确锁定后的恢复流程。", "source_refs": [ref]}


def recovered(data):
    with pytest.raises(GovernanceOutputError) as caught:
        governance_output(json.dumps(data, ensure_ascii=False), "risk")
    assert caught.value.partial is not None
    return caught.value.partial


@pytest.mark.parametrize("summary", [None, 42, {"text": "格式错误"}, ""])
def test_invalid_summary_does_not_discard_valid_items_or_uncertainties(summary):
    proposal = recovered({"summary": summary, "items": [risk()],
                          "uncertainties": ["恢复流程由谁负责？", 42, "何时解除锁定？"]})
    assert proposal.items[0].model_dump()["source_refs"] == ["message"]
    assert proposal.summary == risk()["reason"]
    assert proposal.uncertainties == ["恢复流程由谁负责？", "何时解除锁定？"]


def test_uncertainties_are_independent_of_the_summary_and_candidates():
    proposal = recovered({"summary": "需要明确恢复流程。", "items": [risk()],
                          "uncertainties": "恢复流程由谁负责？"})
    assert proposal.summary == "需要明确恢复流程。" and len(proposal.items) == 1
    assert proposal.uncertainties == ["恢复流程由谁负责？"]


def test_single_candidate_and_scalar_list_fields_preserve_exact_business_values():
    item = risk()
    item["source_refs"] = "message"
    item["uncertainties"] = "恢复流程由谁负责？"
    item["after"]["acceptance"] = "管理员可以解除锁定。"
    proposal = recovered({"summary": "需要明确恢复流程。", "items": item})
    saved, = proposal.items
    assert saved.source_refs == ["message"] and saved.reason == item["reason"]
    assert saved.uncertainties == ["恢复流程由谁负责？"]
    assert saved.after.title == item["after"]["title"]
    assert saved.after.acceptance == ["管理员可以解除锁定。"]


def test_complete_uncertainty_text_can_be_retained_without_inventing_candidates():
    proposal = recovered({"items": [{"kind": "risk"}], "uncertainties": ["恢复流程由谁负责？"]})
    assert proposal.summary == "恢复流程由谁负责？"
    assert proposal.items == [] and proposal.uncertainties == ["恢复流程由谁负责？"]


def test_truncated_json_keeps_complete_fields_but_not_incomplete_source_ids():
    prefix = json.dumps({"summary": "需要明确恢复流程。", "items": [risk()]}, ensure_ascii=False)
    content = prefix[:-2] + ',{"kind":"risk","after":{"title":"不完整候选"},"reason":"未写完","source_refs":["other'
    with pytest.raises(GovernanceOutputError) as caught:
        governance_output(content, "risk")
    proposal = caught.value.partial
    assert proposal is not None and len(proposal.items) == 1
    assert proposal.items[0].source_refs == ["message"]
    assert proposal.summary == "需要明确恢复流程。"


def test_readable_plain_text_is_analysis_without_structured_changes():
    text = "需要补充账户恢复流程，目前还没有明确的责任人。"
    with pytest.raises(GovernanceOutputError) as caught:
        governance_output(text, "risk")
    assert caught.value.partial is not None
    assert caught.value.partial.summary == text and caught.value.partial.items == []


@pytest.mark.parametrize("content", ["", "  \n", "{}", '{"summary":42,"items":[]}'])
def test_output_without_any_usable_analysis_has_no_partial_result(content):
    with pytest.raises(GovernanceOutputError) as caught:
        governance_output(content, "risk")
    assert caught.value.partial is None


@pytest.fixture
def run(tmp_path):
    store = ProjectStore(tmp_path / "recovery.sqlite3")
    pid = store.create_project("owner", "容错验证")["project_id"]
    run = store.post_chat(pid, "owner", "@ReqFlow 明确账户锁定后的恢复流程。", "initial")["run"]
    return store, pid, run, store.begin_run(run["run_id"])


@pytest.mark.asyncio
async def test_trace_persists_usable_output_and_validation_issue_as_partial(run, monkeypatch):
    store, pid, task, context = run
    ref = context["messages"][0]["message_id"]

    async def analyze(agent, payload):
        return governance_output(json.dumps({"summary": "已识别恢复风险。", "items": [risk(ref), {"kind": "risk"}]}), agent.role)

    monkeypatch.setattr(GovernanceAgent, "analyze", analyze)
    warnings = []
    result = await GovernanceRunner(store).call(task["run_id"], "risk", context, warnings)
    assert len(result["items"]) == 1 and warnings
    calls = store.get_run(pid, "owner", task["run_id"])["calls"]
    assert len(calls) == 2
    assert all(call["status"] == "partial" and call["error"] for call in calls)
    assert all(len(json.loads(call["output"])["items"]) == 1 for call in calls)
    with store.read_connection() as db:
        events = list(db.execute("SELECT kind,payload FROM project_events WHERE run_id=? AND kind LIKE 'subtask_%'", (task["run_id"],)))
    assert not any(event["kind"] == "subtask_failed" for event in events)
    assert sum(event["kind"] == "subtask_partial" for event in events) == 2


@pytest.mark.asyncio
async def test_failed_correction_cannot_destroy_the_first_usable_analysis(run, monkeypatch):
    store, pid, task, context = run
    ref = context["messages"][0]["message_id"]
    attempts = 0

    async def analyze(agent, payload):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise asyncio.TimeoutError("correction timed out")
        return governance_output(json.dumps({"summary": None, "items": [risk(ref)]}), agent.role)

    monkeypatch.setattr(GovernanceAgent, "analyze", analyze)
    result = await GovernanceRunner(store).call(task["run_id"], "risk", context, [])
    assert result["summary"] == risk(ref)["reason"] and result["items"][0]["source_refs"] == [ref]
    first, second = store.get_run(pid, "owner", task["run_id"])["calls"]
    assert first["status"] == "partial" and first["output"]
    assert second["status"] == "failed" and second["output"] is None


@pytest.mark.asyncio
async def test_usable_role_analysis_reaches_synthesis_and_survives_restart(run, monkeypatch):
    store, pid, task, context = run
    ref = context["messages"][0]["message_id"]
    synthesized = []

    async def analyze(agent, payload):
        if agent.role == "risk":
            return governance_output(json.dumps({"summary": None, "items": [risk(ref)],
                                                  "uncertainties": ["恢复流程由谁负责？", 42]}), "risk")
        if agent.role == "main":
            analysis = payload["analyses"][0]["risk"]
            synthesized.append(analysis)
            return Proposal.model_validate(analysis)
        return Proposal(summary="已核对本轮讨论。")

    monkeypatch.setattr(GovernanceAgent, "analyze", analyze)
    proposal = await GovernanceRunner(store).analyze(task["run_id"], context)
    result = store.save_result(task["run_id"], context, proposal)
    assert synthesized[0]["summary"] == risk(ref)["reason"]
    assert len(synthesized[0]["items"]) == 1
    assert result["warnings"] and result["change_set_id"] is None
    reopened = ProjectStore(store.path)
    saved = reopened.get_run(pid, "owner", task["run_id"])
    assert saved["status"] == "partial" and saved["error"] is None
    assert json.loads(saved["result"])["items"][0]["source_refs"] == [ref]
    assert reopened.state(pid, "owner")["objects"] == []
    assert reopened.detail(pid, "owner")["memory"] is None


def test_invalid_candidate_fields_are_not_fabricated_to_make_a_valid_item():
    proposal = recovered({"summary": "需要明确恢复流程。", "items": [
        {"kind": "risk", "after": {"title": "缺少依据"}},
        {**risk(), "source_refs": []},
        {**risk(), "after": {"description": "缺少标题"}},
    ]})
    assert proposal.summary == "需要明确恢复流程。" and proposal.items == []
