import { useCallback, useEffect, useRef, useState } from "react";
import { call, type ChangeSet, type History, type InboxPage, type ProjectDetail, type Run, type StateObject } from "./api";

export interface ProjectData {
  detail: ProjectDetail; inbox: InboxPage; state: { version: number; objects: StateObject[] };
  runs: Run[]; changes: ChangeSet[]; history: History[];
}

export function useProject(id: string | undefined, search: string, page: number) {
  const [data, setData] = useState<ProjectData | null>(null);
  const [error, setError] = useState("");
  const generation = useRef(0);
  const loading = useRef(false);
  const refresh = useCallback(async () => {
    if (!id || loading.current) return;
    loading.current = true;
    const current = generation.current;
    const path = `/${encodeURIComponent(id)}`;
    try {
      const [detail, inbox, state, runs, changes, history] = await Promise.all([
        call<ProjectDetail>(path), call<InboxPage>(`${path}/inbox?search=${encodeURIComponent(search)}&after=${page}`),
        call<ProjectData["state"]>(`${path}/state`), call<{ runs: Run[] }>(`${path}/governance-runs`),
        call<{ change_sets: ChangeSet[] }>(`${path}/change-sets`), call<{ history: History[] }>(`${path}/history`),
      ]);
      if (generation.current === current) {
        setData({ detail, inbox, state, runs: runs.runs, changes: changes.change_sets, history: history.history });
        setError("");
      }
    } catch (e) {
      if (generation.current === current) setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      if (generation.current === current) loading.current = false;
    }
  }, [id, search, page]);

  useEffect(() => {
    generation.current += 1;
    loading.current = false;
    setData(null);
    void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, 4000);
    return () => { generation.current += 1; window.clearInterval(timer); };
  }, [refresh]);
  return { data, error, refresh };
}
