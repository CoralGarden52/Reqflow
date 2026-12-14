import { useCallback, useEffect, useRef, useState } from "react";
import { projectCall } from "./collaboration-api";
import { ProjectApiError } from "./api";
import { getProjectStrings } from "./i18n";

export function useCollaboration<T>(id: string, path: string, revision: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const loading = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++sequence.current;
    loading.current = request;
    try {
      const next = await projectCall<T>(id, path);
      if (request === sequence.current) { setData(next); setError(""); }
    } catch (e) {
      if (request === sequence.current) {
        if (e instanceof ProjectApiError && [403, 404].includes(e.status)) setData(null);
        setError(e instanceof Error ? e.message : getProjectStrings().common.loadFailed);
      }
    } finally {
      if (loading.current === request) loading.current = 0;
    }
  }, [id, path]);
  useEffect(() => {
    setData(null); setError("");
    return () => { sequence.current += 1; loading.current = 0; };
  }, [refresh]);
  useEffect(() => { if (!loading.current) void refresh(); }, [refresh, revision]);
  return { data, error, refresh, setData };
}

export function useProjectAction(refresh: () => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef(false);
  const act = async (operation: () => Promise<unknown>) => {
    if (active.current) return false;
    active.current = true; setBusy(true); setError("");
    try { await operation(); await refresh(); return true; }
    catch (e) { setError(e instanceof Error ? e.message : getProjectStrings().common.actionFailed); return false; }
    finally { active.current = false; setBusy(false); }
  };
  return { busy, error, act };
}
