import { useRef, useState, type FormEvent } from "react";
import { projectRequest } from "../api";
import { Dialog } from "../components/Dialog";
import { result, type ProjectDetail } from "./api";
import { projectCall, type WorkItem } from "./collaboration-api";
import { formatProjectTime, jobTitleLabel, useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

type WorkFields = Pick<WorkItem, "title" | "description" | "status" | "priority" | "assignee" | "start_date" | "due_date">;
interface WorkChange {
  operation: "create" | "update" | "delete";
  before: WorkFields | null;
  after: WorkFields | null;
}
export interface WorkPlan {
  plan_id: string; instruction: string; created_by: string; created_at: number;
  status: "pending_review" | "applied" | "rejected"; snapshot_hash: string;
  snapshot: { summary: string; changes: WorkChange[] };
  result: { created: number; updated: number; deleted: number } | null;
}
interface Props {
  project: ProjectDetail;
  revision: number;
  onApplied: () => Promise<void>;
  onClose: () => void;
}
export default function ProjectWorkAgent({ project, revision, onApplied, onClose }: Props) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ plans: WorkPlan[] }>(project.project_id, "/work-plans", revision);
  const action = useProjectAction(async () => { await Promise.all([refresh(), onApplied()]); });
  const [instruction, setInstruction] = useState("");
  const [notice, setNotice] = useState("");
  const pending = useRef<{ instruction: string; apply: boolean; key: string } | null>(null);
  const manage = ["owner", "manager"].includes(project.role);

  function submit(event: FormEvent, apply: boolean) {
    event.preventDefault();
    const text = instruction.trim();
    if (!text || action.busy) return;
    if (pending.current?.instruction !== text || pending.current.apply !== apply) {
      pending.current = { instruction: text, apply, key: crypto.randomUUID() };
    }
    const idempotency_key = pending.current.key;
    setNotice("");
    void action.act(async () => {
      const plan = await result(projectRequest<WorkPlan>(
        `/api/projects/${encodeURIComponent(project.project_id)}/work-plans`, "POST",
        { instruction: text, apply, idempotency_key }, 165000,
      ));
      pending.current = null;
      setInstruction("");
      setNotice(!plan.snapshot.changes.length ? plan.snapshot.summary : plan.status === "applied"
        ? s.workAgent.appliedNotice : s.workAgent.draftSavedNotice);
    });
  }

  function review(plan: WorkPlan, decision: "approve" | "reject") {
    setNotice("");
    void action.act(async () => {
      await projectCall(project.project_id, `/work-plans/${encodeURIComponent(plan.plan_id)}/review`, "POST", {
        decision, snapshot_hash: plan.snapshot_hash,
      });
      setNotice(decision === "approve" ? s.workAgent.approvedNotice : s.workAgent.rejectedNotice);
    });
  }

  return <Dialog title={s.workAgent.dialogTitle} onClose={() => { if (!action.busy) onClose(); }} wide>
    <section className="work-agent" aria-label={s.workAgent.dialogTitle} aria-busy={action.busy}>
      <form className="project-form" onSubmit={event => submit(event, false)}>
        <label>{s.workAgent.instructionLabel}<textarea autoFocus required rows={3} maxLength={4000} disabled={action.busy}
          placeholder={s.workAgent.instructionPlaceholder}
          value={instruction} onChange={event => setInstruction(event.target.value)} /></label>
        <div className="project-actions">
          <button className="btn primary" disabled={action.busy || !instruction.trim()}>{s.workAgent.generateDraft}</button>
          <button className="btn" type="button" disabled={action.busy || !instruction.trim()} onClick={event => submit(event, true)}>{s.workAgent.applyDirectly}</button>
        </div>
      </form>
      {action.busy && <p role="status">{s.workAgent.busyHint}</p>}
      {notice && <p role="status" className="work-agent-notice">{notice}</p>}
      {(error || action.error) && <p className="project-error" role="alert">{action.error || error}</p>}
      <div className="work-agent-plans"><h4>{s.workAgent.recentChangesTitle}</h4>
        {!data && !error && <p>{s.workAgent.loadingPlans}</p>}
        {data?.plans.length === 0 && <p className="collab-meta">{s.workAgent.noPlans}</p>}
        {data?.plans.map(plan => <article key={plan.plan_id} className="project-change-item">
          <header><strong>{s.maps.statuses[plan.status] ?? plan.status}</strong><time>{formatProjectTime(plan.created_at, s.lang)}</time></header>
          <p className="work-agent-instruction">{plan.instruction}</p>
          <p>{plan.snapshot.summary}</p>
          <details open={plan.status === "pending_review"}><summary>{s.workAgent.viewChanges(plan.snapshot.changes.length)}</summary>
            {plan.snapshot.changes.map((change, index) => <ChangePreview key={index} change={change} project={project} />)}
          </details>
          {plan.result && <p className="collab-meta">{s.workAgent.statsSummary(plan.result.created, plan.result.updated, plan.result.deleted)}</p>}
          {plan.status === "pending_review" && (manage ? <div className="project-actions">
            <button className="btn primary" disabled={action.busy || !plan.snapshot.changes.length} onClick={() => review(plan, "approve")}>{s.workAgent.approveApply}</button>
            <button className="btn" disabled={action.busy} onClick={() => review(plan, "reject")}>{s.common.reject}</button>
          </div> : <p className="collab-meta">{s.workAgent.waitingAdminApproval}</p>)}
        </article>)}
      </div>
    </section>
  </Dialog>;
}

function ChangePreview({ change, project }: { change: WorkChange; project: ProjectDetail }) {
  const s = useProjectStrings();
  function display(field: keyof WorkFields, value: string | null) {
    if (value === null || value === "") return s.common.unset;
    if (field === "assignee") {
      const member = project.members.find(m => m.member_id === value);
      return member ? member.display_name + (member.job_title ? ` (${jobTitleLabel(member.job_title, s.lang)})` : "") : s.common.removedMember;
    }
    if (field === "status") return s.maps.taskStates[value as WorkItem["status"]] ?? value;
    if (field === "priority") return s.maps.priorities[value as WorkItem["priority"]] ?? value;
    return value;
  }
  return <section className="work-agent-change">
    <h5>{s.maps.operations[change.operation] ?? change.operation}: {change.after?.title ?? change.before?.title}</h5>
    {change.operation === "delete" ? <p>{s.workAgent.deleteTaskDesc}</p> : <dl>{(Object.keys(s.workAgent.fields) as (keyof WorkFields)[])
      .filter(key => change.before ? change.before[key] !== change.after![key] : change.after![key] !== null && change.after![key] !== "")
      .map(key => <div key={key}><dt>{s.workAgent.fields[key]}</dt><dd>
        {change.before && <><del>{display(key, change.before[key])}</del><span aria-label={s.workAgent.changedTo}> → </span></>}
        <span>{display(key, change.after![key])}</span>
      </dd></div>)}</dl>}
  </section>;
}
