"""Versioned Agent work plans; only explicit requests or reviews can commit."""
import hashlib
import json
import time
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError

from .collaboration_models import WorkItemInput
from .models import ProjectError
from .work_agent_models import WorkAgentRequest, WorkPlanDraft

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_work_plans (
 plan_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 created_by TEXT NOT NULL REFERENCES members, idempotency_key TEXT NOT NULL,
 instruction TEXT NOT NULL, explicit_apply INTEGER NOT NULL,
 snapshot TEXT NOT NULL, snapshot_hash TEXT NOT NULL,
 status TEXT NOT NULL, result TEXT, reviewed_by TEXT REFERENCES members,
 created_at REAL NOT NULL, reviewed_at REAL,
 UNIQUE(project_id,created_by,idempotency_key));
CREATE INDEX IF NOT EXISTS project_work_plans_project ON project_work_plans(project_id,created_at);
"""


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _public(row):
    return {"plan_id": row["plan_id"], "created_by": row["created_by"], "instruction": row["instruction"],
            "snapshot": json.loads(row["snapshot"]), "snapshot_hash": row["snapshot_hash"],
            "status": row["status"], "result": json.loads(row["result"]) if row["result"] is not None else None,
            "reviewed_by": row["reviewed_by"], "created_at": row["created_at"]}


def _prepare(draft, context):
    originals = {item["item_id"]: item for item in context["work_items"]}
    members = {member["member_id"] for member in context["members"]}
    prepared, seen = [], set()
    for change in draft.changes:
        before = None
        if change.operation != "create":
            if change.item_id not in originals or change.item_id in seen:
                raise ProjectError("只能修改快照内的本项目任务，同一任务不能重复操作。")
            seen.add(change.item_id)
            before = originals[change.item_id]
        after = None
        if change.operation != "delete":
            values = {key: before[key] for key in WorkItemInput.model_fields} if before else {}
            values.update(change.fields.model_dump(mode="json", exclude_unset=True))
            after = WorkItemInput.model_validate(values).model_dump(mode="json")
            if after["assignee"] is not None and after["assignee"] not in members:
                raise ProjectError("负责人必须是当前项目的有效成员。")
        prepared.append({"operation": change.operation, "item_id": change.item_id,
                         "before": before, "after": after})
    return {"summary": draft.summary, "changes": prepared}


class WorkPlanStore:
    def work_agent_context(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            return self._work_agent_context(db, project_id)

    @staticmethod
    def _work_agent_context(db, project_id):
        return {"project_id": project_id, "now_utc": datetime.now(timezone.utc).isoformat(),
                "work_items": [dict(row) for row in db.execute(
                    "SELECT * FROM project_work_items WHERE project_id=? ORDER BY created_at,item_id", (project_id,))],
                "members": [dict(row) for row in db.execute(
                    "SELECT member_id,display_name,role,account_id,job_title FROM members WHERE project_id=? AND active=1",
                    (project_id,))]}

    @staticmethod
    def _scheduled_run_ids(db, project_id):
        scheduled = set()
        rows = db.execute(
            "SELECT snapshot FROM project_work_plans WHERE project_id=? AND status='applied' "
            "AND json_extract(snapshot,'$.analysis_schedule') IS NOT NULL",
            (project_id,),
        ).fetchall()
        for row in rows:
            info = json.loads(row["snapshot"]).get("analysis_schedule") or {}
            run_id = info.get("run_id")
            if isinstance(run_id, str) and run_id:
                scheduled.add(run_id)
            run_ids = info.get("run_ids")
            if isinstance(run_ids, list):
                scheduled.update(item for item in run_ids if isinstance(item, str) and item)
        return scheduled

    @staticmethod
    def _analysis_schedule(db, project_id, run_id):
        rows = db.execute("""SELECT * FROM project_work_plans WHERE project_id=?
            AND json_extract(snapshot,'$.analysis_schedule') IS NOT NULL AND status='applied'
            ORDER BY created_at DESC""", (project_id,)).fetchall()
        for row in rows:
            info = json.loads(row["snapshot"]).get("analysis_schedule") or {}
            if info.get("run_id") == run_id or run_id in (info.get("run_ids") or ()):
                return _public(row)
        return None

    def find_analysis_schedule(self, project_id, account_id, run_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            return self._analysis_schedule(db, project_id, run_id)

    def analysis_schedule_status(self, project_id, account_id):
        from .work_scheduling import unscheduled_analysis_runs

        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            scheduled = self._scheduled_run_ids(db, project_id)
            pending = unscheduled_analysis_runs(db, project_id, scheduled)
            latest = db.execute(
                """SELECT * FROM project_work_plans WHERE project_id=?
                   AND json_extract(snapshot,'$.analysis_schedule') IS NOT NULL AND status='applied'
                   ORDER BY created_at DESC LIMIT 1""",
                (project_id,),
            ).fetchone()
            return {"pending_count": len(pending), "pending_run_ids": [row["run_id"] for row in pending],
                    "latest_plan": _public(latest) if latest else None}

    def analysis_schedule_context(self, project_id, account_id, run_id, start_date, zone):
        from .work_scheduling import analysis_sources

        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            context = self._work_agent_context(db, project_id)
            context["analysis"] = analysis_sources(db, project_id, run_id)
            context["analysis_schedule"] = {"run_id": run_id, "start_date": start_date, "timezone": zone}
            return context

    def batch_schedule_context(self, project_id, account_id, start_date, zone):
        from .work_scheduling import batch_analysis_sources

        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            scheduled = self._scheduled_run_ids(db, project_id)
            context = self._work_agent_context(db, project_id)
            context["analysis"] = batch_analysis_sources(db, project_id, scheduled)
            context["analysis_schedule"] = {"run_ids": context["analysis"]["run_ids"],
                                            "start_date": start_date, "timezone": zone}
            return context

    @staticmethod
    def _existing_work_plan(db, project_id, member_id, request):
        row = db.execute("""SELECT * FROM project_work_plans WHERE project_id=? AND created_by=?
            AND idempotency_key=?""", (project_id, member_id, request.idempotency_key)).fetchone()
        if row and (row["instruction"] != request.instruction or bool(row["explicit_apply"]) != request.apply):
            raise ProjectError("此请求标识已用于另一条指令或授权方式。", 409)
        return row

    def find_work_plan(self, project_id, account_id, request):
        request = WorkAgentRequest.model_validate(request)
        with self.read_connection() as db:
            member = self._collaborator(db, project_id, account_id)
            row = self._existing_work_plan(db, project_id, member["member_id"], request)
            return _public(row) if row else None

    def work_plans(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            return [_public(row) for row in db.execute(
                "SELECT * FROM project_work_plans WHERE project_id=? ORDER BY created_at DESC LIMIT 50", (project_id,))]

    def save_work_plan(self, project_id, account_id, request, draft, context):
        request = WorkAgentRequest.model_validate(request)
        if context["project_id"] != project_id:
            raise ProjectError("协作任务快照不属于当前项目。", 403)
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            scheduling = context.get("analysis_schedule")
            if scheduling:
                from .work_scheduling import analysis_sources, batch_analysis_sources, schedule_basis

                scheduled = self._scheduled_run_ids(db, project_id)
                if "run_id" in scheduling:
                    previous = self._analysis_schedule(db, project_id, scheduling["run_id"])
                    if previous:
                        return previous
                    current = self._work_agent_context(db, project_id)
                    current["analysis"] = analysis_sources(db, project_id, scheduling["run_id"])
                else:
                    target_ids = scheduling.get("run_ids") or []
                    if not target_ids or set(target_ids) & scheduled:
                        raise ProjectError("部分或全部待排期分析已被处理，请刷新后重试。", 409)
                    current = self._work_agent_context(db, project_id)
                    current["analysis"] = batch_analysis_sources(db, project_id, scheduled)
                if schedule_basis(current) != schedule_basis(context):
                    raise ProjectError("分析、成员或任务已变化，请根据最新记录重新排期。", 409)
            existing = self._existing_work_plan(db, project_id, member["member_id"], request)
            if existing:
                return _public(existing)
            try:
                snapshot = _prepare(WorkPlanDraft.model_validate(draft), context)
            except ValidationError as exc:
                raise ProjectError("Agent 协作变更未通过字段校验：" + str(exc)) from exc
            if scheduling:
                snapshot["analysis_schedule"] = scheduling
            encoded = _encode(snapshot)
            plan_id = "workplan_" + uuid4().hex
            db.execute("""INSERT INTO project_work_plans
                (plan_id,project_id,created_by,idempotency_key,instruction,explicit_apply,snapshot,
                 snapshot_hash,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (plan_id, project_id, member["member_id"], request.idempotency_key, request.instruction,
                        int(request.apply), encoded, hashlib.sha256(encoded.encode()).hexdigest(), "pending_review", time.time()))
            row = db.execute("SELECT * FROM project_work_plans WHERE plan_id=?", (plan_id,)).fetchone()
            if request.apply:
                self._commit_work_plan(db, row, member)
                if scheduling and snapshot["changes"]:
                    self._publish_progress(db, project_id, "analysis_scheduled", key="schedule:" + plan_id)
            self._event(db, project_id, "work_plan_created", plan_id,
                        {"plan_id": plan_id, "member_id": member["member_id"], "explicit_apply": request.apply})
            return _public(db.execute("SELECT * FROM project_work_plans WHERE plan_id=?", (plan_id,)).fetchone())

    def _commit_work_plan(self, db, row, member):
        snapshot = json.loads(row["snapshot"])
        if hashlib.sha256(row["snapshot"].encode()).hexdigest() != row["snapshot_hash"]:
            raise ProjectError("协作草案快照已改变，请重新生成。", 409)
        for change in snapshot["changes"]:
            if change["operation"] != "create":
                current = self._owned_row(db, "project_work_items", "item_id", row["project_id"], change["item_id"])
                if current["version"] != change["before"]["version"]:
                    raise ProjectError("任务已被修改，请根据最新任务重新生成草案。", 409)
        counts = {"created": 0, "updated": 0, "deleted": 0}
        for change in snapshot["changes"]:
            if change["operation"] == "delete":
                self._delete_work_item(db, row["project_id"], member, change["item_id"], change["before"]["version"])
                counts["deleted"] += 1
            else:
                self._save_work_item(db, row["project_id"], member, change["after"], change["item_id"])
                counts["created" if change["operation"] == "create" else "updated"] += 1
        db.execute("UPDATE project_work_plans SET status='applied',result=?,reviewed_by=?,reviewed_at=? WHERE plan_id=?",
                   (_encode(counts), member["member_id"], time.time(), row["plan_id"]))

    def review_work_plan(self, project_id, account_id, plan_id, decision, snapshot_hash):
        if decision not in ("approve", "reject"):
            raise ProjectError("不支持的协作审批操作。")
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id, manage=True)
            row = db.execute("SELECT * FROM project_work_plans WHERE project_id=? AND plan_id=?", (project_id, plan_id)).fetchone()
            if row is None:
                raise ProjectError("协作草案不存在。", 404)
            if row["snapshot_hash"] != snapshot_hash:
                raise ProjectError("协作草案快照不匹配，请刷新后重试。", 409)
            target = "applied" if decision == "approve" else "rejected"
            if row["status"] == target:
                return _public(row)
            if row["status"] != "pending_review":
                raise ProjectError("此协作草案已处理。", 409)
            if decision == "approve":
                self._commit_work_plan(db, row, member)
            else:
                db.execute("UPDATE project_work_plans SET status='rejected',reviewed_by=?,reviewed_at=? WHERE plan_id=?",
                           (member["member_id"], time.time(), plan_id))
            self._event(db, project_id, "work_plan_reviewed", "review:" + plan_id,
                        {"plan_id": plan_id, "member_id": member["member_id"], "decision": decision})
            return _public(db.execute("SELECT * FROM project_work_plans WHERE plan_id=?", (plan_id,)).fetchone())
