import { useCallback, useEffect, useRef, useState } from "react";
import { call, type ChangeSet, type History, type InboxPage, type ProjectDetail, type ProjectExecution, type Run, type StateObject } from "./api";
import { useProjectSync } from "./useProjectSync";

export interface ProjectData {
  detail: ProjectDetail; inbox: InboxPage; state: { version: number; objects: StateObject[] };
  runs: Run[]; changes: ChangeSet[]; history: History[]; executions: ProjectExecution[];
}

export function useProject(id: string | undefined, search: string, page: number) {
  const [data, setData] = useState<ProjectData | null>(null);
  const sync = useProjectSync(data && data.detail.project_id === id && data.detail.channel === "reqflow" ? id : undefined);
  const [error, setError] = useState("");
  const generation = useRef(0);
  const loading = useRef(false);
  const again = useRef(false);
  const refresh = useCallback(async function load(): Promise<void> {
    if (!id) return;
    if (loading.current) { again.current = true; return; }
    loading.current = true;
    const current = generation.current;
    const path = `/${encodeURIComponent(id)}`;
    try {
      const [detail, inbox, state, runs, changes, history, executions] = await Promise.all([
        call<ProjectDetail>(path), call<InboxPage>(`${path}/inbox?search=${encodeURIComponent(search)}&after=${page}`),
        call<ProjectData["state"]>(`${path}/state`), call<{ runs: Run[] }>(`${path}/governance-runs`),
        call<{ change_sets: ChangeSet[] }>(`${path}/change-sets`), call<{ history: History[] }>(`${path}/history`),
        call<{ executions: ProjectExecution[] }>(`${path}/executions`),
      ]);
      if (generation.current === current) {
        setData({ detail, inbox, state, runs: runs.runs, changes: changes.change_sets, history: history.history, executions: executions.executions });
        setError("");
      }
    } catch (e) {
      if (generation.current === current) setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      if (generation.current === current) {
        loading.current = false;
        if (again.current) { again.current = false; void load(); }
      }
    }
  }, [id, search, page]);

  useEffect(() => {
    generation.current += 1;
    loading.current = false; again.current = false;
    setData(null);
    void refresh();
    return () => { generation.current += 1; };
  }, [refresh]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, sync.mode === "live" ? 30000 : 4000);
    return () => window.clearInterval(timer);
  }, [refresh, sync.mode]);
  useEffect(() => { if (sync.revision) void refresh(); }, [sync.revision, refresh]);
  return { data, error, refresh, sync };
}
