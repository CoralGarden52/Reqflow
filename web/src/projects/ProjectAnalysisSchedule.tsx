import { useRef, useState } from "react";
import { projectRequest } from "../api";
import { result } from "./api";
import type { WorkPlan } from "./ProjectWorkAgent";
import { ProjectMarkdown } from "./ProjectMarkdown";
import { getProjectStrings, useProjectStrings } from "./i18n";
import { useCollaboration } from "./useCollaboration";

interface ScheduleStatus {
  pending_count: number;
  pending_run_ids: string[];
  latest_plan: WorkPlan | null;
}

export function useAnalysisSchedule(projectId: string, revision: number, onApplied: () => Promise<void>) {
  const { data, refresh } = useCollaboration<ScheduleStatus>(projectId, "/analysis-schedule", revision);
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<WorkPlan | null>(null);
  const pendingCount = data?.pending_count ?? 0;

  async function run() {
    if (inFlight.current || pendingCount === 0) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      const today = new Date();
      const start_date = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
      const scheduled = await result(projectRequest<WorkPlan>(
        `/api/projects/${encodeURIComponent(projectId)}/analysis-schedule`, "POST",
        { start_date, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }, 165000,
      ));
      setPlan(scheduled);
      await Promise.all([refresh(), onApplied()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : getProjectStrings().analysisSchedule.failed);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return { busy, error, plan, pendingCount, run, dismiss: () => setPlan(null) };
}

export function AnalysisScheduleBanner({
  busy, error, plan, onDismiss,
}: {
  busy: boolean; error: string; plan: WorkPlan | null; onDismiss: () => void;
}) {
  const s = useProjectStrings();
  if (!busy && !error && !plan) return null;
  return (
    <section className="analysis-schedule" aria-label={s.analysisSchedule.buttonLabel} aria-busy={busy}>
      {busy && <p role="status">{s.analysisSchedule.scheduling}</p>}
      {error && <p className="project-error" role="alert">{error}</p>}
      {plan && <div className="collab-panel" role="status">
        <div className="collab-toolbar">
          <p>{plan.snapshot.changes.length
            ? s.analysisSchedule.appliedMsg
            : s.analysisSchedule.emptyMsg}</p>
          <button type="button" className="btn" onClick={onDismiss}>{s.common.close}</button>
        </div>
        <ProjectMarkdown text={plan.snapshot.summary} />
        {!!plan.snapshot.changes.length && <details><summary>{s.analysisSchedule.viewChangesSummary(plan.snapshot.changes.length)}</summary><ul>
          {plan.snapshot.changes.map((change, index) => <li key={index}>
            {change.after?.title ?? change.before?.title} ({s.common.fromTo(change.after?.start_date ?? "", change.after?.due_date ?? "")})
          </li>)}
        </ul></details>}
      </div>}
    </section>
  );
}
