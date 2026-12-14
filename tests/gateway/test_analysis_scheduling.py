"""Click-to-schedule uses analysis evidence and commits one shared task dataset."""
import asyncio
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes.project_collaboration import router
from reqflow.projects.collaboration_models import WorkItemInput
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore
from reqflow.projects.work_scheduling import build_work_schedule


BODY = {"start_date": "2027-01-08", "timezone": "Asia/Shanghai"}


@pytest.fixture
def case(tmp_path):
    store = ProjectStore(tmp_path / "projects.db")
    project = store.create_project("owner", "研发排期")
    pid = project["project_id"]
    first = store.add_member(pid, "owner", {"display_name": "开发", "role": "member", "account_id": "dev"})
    second = store.add_member(pid, "owner", {"display_name": "测试", "role": "member", "account_id": "qa"})
    store.post_chat(pid, "owner", "先开发接口，再测试验收；文档整理可并行。", "discussion")
    run = store.enqueue(pid, "owner", "分析并拆分任务", "analysis")
    context = store.begin_run(run["run_id"])
    proposal = Proposal.model_validate({"summary": "开发、测试和文档三项工作。", "items": [
        {"kind": "task", "after": {"title": title}, "reason": "讨论提出",
         "source_refs": [context["messages"][0]["message_id"]]}
        for title in ("接口开发", "测试验收", "文档整理")]})
    store.save_result(run["run_id"], context, proposal)
    busy = store.save_work_item(pid, "owner", WorkItemInput(title="已有工作", assignee=first["member_id"],
        start_date="2027-01-08", due_date="2027-01-11").model_dump(mode="json"))
    draft = {"summary": "开发估计 2 个工作日，测试与文档各 1 个工作日。", "tasks": [
        {"key": "build", "title": "接口开发", "effort_days": 2, "assignee": first["member_id"], "source_refs": ["analysis:item:0"]},
        {"key": "qa", "title": "测试验收", "effort_days": 1, "assignee": second["member_id"],
         "source_refs": ["analysis:item:1"], "depends_on": ["build"]},
        {"key": "docs", "title": "文档整理", "effort_days": 1, "assignee": second["member_id"], "source_refs": ["analysis:item:2"]},
    ]}
    return SimpleNamespace(store=store, pid=pid, run=run, busy=busy, draft=draft,
                           first=first["member_id"], second=second["member_id"])


def context(case):
    return case.store.analysis_schedule_context(case.pid, "owner", case.run["run_id"], BODY["start_date"], BODY["timezone"])


@pytest.fixture
def api(case, monkeypatch):
    service = ProjectService(case.store, MagicMock())
    service.work_agent.schedule = AsyncMock(return_value=case.draft)
    monkeypatch.setattr(deps, "project_service", service)
    app = FastAPI()

    @app.middleware("http")
    async def principal(request, call_next):
        request.state.principal = SimpleNamespace(user_id=request.headers.get("x-test-account", "owner"))
        return await call_next(request)

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, service=service, url=f"/api/projects/{case.pid}",
                              schedule=f"/api/projects/{case.pid}/governance-runs/{case.run['run_id']}/schedule")
    asyncio.run(service.close())


def test_one_click_writes_dates_dependencies_and_shared_progress(case, api):
    response = api.client.post(api.schedule, json=BODY)
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["status"] == "applied" and plan["result"] == {"created": 3, "updated": 0, "deleted": 0}
    items = {item["title"]: item for item in api.client.get(api.url + "/work-items").json()["items"]}
    assert (items["接口开发"]["start_date"], items["接口开发"]["due_date"]) == ("2027-01-12", "2027-01-13")
    assert items["测试验收"]["start_date"] == "2027-01-14"
    assert items["文档整理"]["start_date"] == items["文档整理"]["due_date"] == "2027-01-08"
    assert items["已有工作"] == case.busy
    assert "Agent 排期估计" in items["接口开发"]["description"]
    dashboard = api.client.get(api.url + "/dashboard").json()
    assert dashboard["total_tasks"] == 4 and dashboard["tasks"] == {"todo": 4}
    assert case.store.state(case.pid, "owner")["version"] == 0
    assert case.store.collection(case.pid, "owner", "change_sets")[0]["status"] == "pending_review"
    with case.store.read_connection() as db:
        shared = json.loads(db.execute("SELECT snapshot FROM project_progress WHERE project_id=? ORDER BY rowid DESC LIMIT 1",
                                       (case.pid,)).fetchone()[0])
    assert shared["reason"] == "analysis_scheduled" and len(shared["work_items"]) == 4
    reopened = ProjectStore(case.store.path)
    assert len(reopened.work_items(case.pid, "owner")) == 4


def test_repeated_clicks_by_different_members_reuse_one_plan(case, api):
    first = api.client.post(api.schedule, json=BODY).json()
    again = api.client.post(api.schedule, json=BODY, headers={"x-test-account": "dev"}).json()
    assert first == again
    api.service.work_agent.schedule.assert_awaited_once()
    assert len(case.store.work_items(case.pid, "owner")) == 4


def test_concurrent_commits_do_not_duplicate_analysis_tasks(case):
    snapshot = context(case)
    draft = build_work_schedule(snapshot, case.draft)
    def apply(account):
        return case.store.save_work_plan(case.pid, account,
            {"instruction": "本次分析排期", "idempotency_key": "schedule", "apply": True}, draft, snapshot)
    with ThreadPoolExecutor(max_workers=2) as pool:
        plans = list(pool.map(apply, ["owner", "dev"]))
    assert plans[0]["plan_id"] == plans[1]["plan_id"]
    assert len(case.store.work_items(case.pid, "owner")) == 4


@pytest.mark.parametrize("kind", ["cycle", "missing_dependency", "foreign_source", "foreign_assignee", "foreign_item", "duplicate"])
def test_invalid_schedule_is_atomic(case, api, kind):
    tasks = copy.deepcopy(case.draft)
    task = tasks["tasks"][0]
    if kind == "cycle":
        task["depends_on"] = ["qa"]
    elif kind == "missing_dependency":
        task["depends_on"] = ["unrecorded"]
    elif kind == "foreign_source":
        task["source_refs"] = ["other-project"]
    elif kind == "foreign_assignee":
        task["assignee"] = "other-member"
    elif kind == "foreign_item":
        task["existing_item_id"] = "other-task"
    else:
        tasks["tasks"].append(dict(task))
    api.service.work_agent.schedule.return_value = tasks
    assert api.client.post(api.schedule, json=BODY).status_code == 400
    assert case.store.work_items(case.pid, "owner") == [case.busy]
    assert case.store.work_plans(case.pid, "owner") == []


def test_manual_change_during_model_call_prevents_stale_schedule(case, api):
    async def changed(*args):
        case.store.save_work_item(case.pid, "owner", WorkItemInput(
            title="临时会议", start_date="2027-01-12", due_date="2027-01-12").model_dump(mode="json"))
        return case.draft
    api.service.work_agent.schedule.side_effect = changed
    assert api.client.post(api.schedule, json=BODY).status_code == 409
    assert len(case.store.work_items(case.pid, "owner")) == 2
    assert case.store.work_plans(case.pid, "owner") == []


def test_existing_task_is_scheduled_once_without_overwriting_fields(case, api):
    original = case.store.save_work_item(case.pid, "owner", WorkItemInput(
        title="接口开发", description="人工验收标准", status="in_progress", assignee=case.first, priority="urgent"
    ).model_dump(mode="json"))
    response = api.client.post(api.schedule, json=BODY)
    assert response.status_code == 201, response.text
    assert response.json()["result"] == {"created": 2, "updated": 1, "deleted": 0}
    item = next(item for item in case.store.work_items(case.pid, "owner") if item["item_id"] == original["item_id"])
    assert (item["description"], item["status"], item["priority"], item["assignee"]) == (
        "人工验收标准", "in_progress", "urgent", case.first)


@pytest.mark.parametrize("scenario", ["outsider", "foreign_run", "unfinished", "rejected", "past", "timezone"])
def test_schedule_access_and_input_validation(case, api, scenario):
    url, body, headers = api.schedule, dict(BODY), {}
    if scenario == "outsider":
        headers = {"x-test-account": "stranger"}
        expected = 403
    elif scenario == "foreign_run":
        other = case.store.create_project("owner", "另一个项目")["project_id"]
        url = f"/api/projects/{other}/governance-runs/{case.run['run_id']}/schedule"
        expected = 404
    elif scenario == "unfinished":
        with case.store.connection() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (case.run["run_id"],))
        expected = 409
    elif scenario == "rejected":
        change = case.store.collection(case.pid, "owner", "change_sets")[0]
        case.store.review(case.pid, "owner", change["change_set_id"], "reject", change["snapshot_hash"], "不做")
        expected = 409
    elif scenario == "past":
        body["start_date"] = "2000-01-01"
        expected = 400
    else:
        body["timezone"] = "invalid/timezone"
        expected = 422
    assert api.client.post(url, json=body, headers=headers).status_code == expected
    api.service.work_agent.schedule.assert_not_awaited()


def test_empty_analysis_plan_creates_no_fake_work(case, api):
    api.service.work_agent.schedule.return_value = {"summary": "本次仅为情况说明，没有可执行任务。", "tasks": []}
    response = api.client.post(api.schedule, json=BODY)
    assert response.status_code == 201 and response.json()["result"]["created"] == 0
    assert case.store.work_items(case.pid, "owner") == [case.busy]


def test_rejected_items_are_not_available_as_scheduling_sources(case):
    change = case.store.collection(case.pid, "owner", "change_sets")[0]
    case.store.review_item(case.pid, "owner", change["change_set_id"], 0, "reject", change["snapshot_hash"], "不做开发")
    snapshot = context(case)
    assert "analysis:item:0" not in snapshot["analysis"]["sources"]
    assert "analysis:summary" not in snapshot["analysis"]["sources"]
    with pytest.raises(ProjectError):
        build_work_schedule(snapshot, case.draft)


@pytest.mark.asyncio
async def test_model_planner_uses_schedule_schema_and_closes_client(monkeypatch):
    from reqflow.projects.work_agent import ProjectWorkAgent
    captured = {}
    model = SimpleNamespace(context_window=128000, id="test", close_client=AsyncMock())
    def create(*args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(
            content=json.dumps({"summary": "无待排任务", "tasks": []}), break_reason=None)))
    runtime = SimpleNamespace(create=create, tool_config=lambda: SimpleNamespace(compact_token_limit=None))
    planner = ProjectWorkAgent(SimpleNamespace(agent_runtime=runtime), model_factory=lambda: model)
    result = await planner.schedule("project", "按分析排期", {"project_id": "project"})
    assert result == {"summary": "无待排任务", "tasks": []}
    assert "effort_days" in captured["instructions"] and "analysis.sources" in captured["instructions"]
    assert captured["tools"] == [] and not captured["tool_config"].include_memory_tools
    model.close_client.assert_awaited_once()


def test_weekend_and_unassigned_work_are_scheduled_in_a_conservative_queue(case):
    snapshot = context(case)
    snapshot["analysis_schedule"]["start_date"] = "2027-01-09"
    raw = copy.deepcopy(case.draft)
    for task in raw["tasks"]:
        task["assignee"] = None
    result = build_work_schedule(snapshot, raw)
    dates = {change["fields"]["title"]: (change["fields"]["start_date"], change["fields"]["due_date"])
             for change in result["changes"]}
    assert dates["接口开发"] == ("2027-01-11", "2027-01-12")
    assert dates["测试验收"][0] > dates["接口开发"][1]
    assert len({day for pair in dates.values() for day in pair}) >= 4
    assert all(change["fields"]["assignee"] is None for change in result["changes"])


def test_completed_and_fully_scheduled_tasks_are_preserved(case):
    case.store.save_work_item(case.pid, "owner", WorkItemInput(
        title="接口开发", status="done", start_date="2027-02-01", due_date="2027-02-03"
    ).model_dump(mode="json"))
    manual = case.store.save_work_item(case.pid, "owner", WorkItemInput(
        title="文档整理", assignee=case.second, start_date="2027-01-15", due_date="2027-01-18"
    ).model_dump(mode="json"))
    plan = build_work_schedule(context(case), case.draft)
    change, = plan["changes"]
    assert change["fields"]["title"] == "测试验收" and change["fields"]["start_date"] == "2027-01-08"
    assert case.store.work_items(case.pid, "owner")[-1] == manual


def test_partial_manual_dates_are_preserved_or_conflict_explicitly(case):
    existing = case.store.save_work_item(case.pid, "owner", WorkItemInput(
        title="接口开发", assignee=case.first, due_date="2027-01-15"
    ).model_dump(mode="json"))
    plan = build_work_schedule(context(case), case.draft)
    change = next(change for change in plan["changes"] if change["item_id"] == existing["item_id"])
    assert change["fields"] == {"start_date": "2027-01-12", "due_date": "2027-01-15"}
    case.store.save_work_item(case.pid, "owner", WorkItemInput(
        title="接口开发", assignee=case.first, start_date="2027-01-08", version=1
    ).model_dump(mode="json"), existing["item_id"])
    with pytest.raises(ProjectError, match="工作负载冲突"):
        build_work_schedule(context(case), case.draft)
