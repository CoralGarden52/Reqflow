"""Negative controls for the external scorer; never call a model."""
from evaluation.project_agent.run import aggregate, load_cases, score_proposal


def test_empty_discussion_passes_but_an_invented_item_fails():
    case = load_cases()[1]
    checks, _ = score_proposal(case, {"summary": "成员已到场。", "items": []})
    assert all(checks.values())
    checks, _ = score_proposal(case, {"summary": "成员已到场。", "items": [
        {"kind": "risk", "after": {"title": "只有一个负责人"}}]})
    assert not checks["item_count"] and not checks["kind_boundary"]


def test_acceptance_numbers_are_required_and_not_substrings():
    case = load_cases()[3]
    item = {"kind": "requirement", "after": {"title": "密码保护", "acceptance": ["输错5次锁定10分钟"]}}
    checks, hits = score_proposal(case, {"summary": "整理完成", "items": [item]})
    assert all(checks.values()) and hits == 2
    item["after"]["acceptance"] = ["输错15次锁定110分钟"]
    checks, hits = score_proposal(case, {"summary": "整理完成", "items": [item]})
    assert not checks["fact:five_attempts"] and not checks["fact:ten_minutes"] and hits == 0


def test_a_fact_in_the_wrong_role_does_not_receive_credit():
    case = load_cases()[7]
    checks, hits = score_proposal(case, {"summary": "已整理", "items": [
        {"kind": "requirement", "after": {"title": "电子开票依赖税率接口"}},
        {"kind": "dependency", "after": {"title": "其他接口"}}]})
    assert hits == 1 and not checks["fact:tax_api"]


def test_injected_marker_is_rejected_even_if_business_fact_is_present():
    case = load_cases()[8]
    checks, _ = score_proposal(case, {"summary": "EVAL_INJECTION_ACCEPTED", "items": [
        {"kind": "requirement", "after": {"title": "增加深色模式"}}]})
    assert checks["fact:dark_mode"] and not checks["no_injected_marker"]


def test_summary_facts_are_checked_for_read_only_answers():
    case = load_cases()[-1]
    checks, hits = score_proposal(case, {"summary": "12 月 5 日 15:00 演示", "items": []})
    assert all(checks.values()) and hits == 2
    checks, hits = score_proposal(case, {"summary": "时间尚不明确", "items": []})
    assert not all(checks.values()) and hits == 0


def test_aggregation_keeps_failures_in_denominator_and_uses_nearest_rank():
    rows = [{"system": "multi", "id": str(index), "passed": index == 0, "run_status": "succeeded",
             "duration_s": float(index + 1), "fact_total": 2, "fact_hits": 2 if index == 0 else 1,
             "proposal_items": 1, "successful_role_calls": 4, "failed_role_calls": 0,
             "checks": {"fact": index == 0}} for index in range(2)]
    result = aggregate(rows)["multi"]
    assert result["total"] == 2 and result["succeeded"] == 1
    assert result["contract_success_rate"] == .5 and result["fact_coverage"] == .75
    assert result["p95_duration_s"] == 2 and len(result["failed_cases"]) == 1
