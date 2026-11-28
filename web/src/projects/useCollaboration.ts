import { useCallback, useEffect, useRef, useState } from "react";
import { projectCall } from "./collaboration-api";

export function useCollaboration<T>(id: string, path: string, revision: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++sequence.current;
    try {
      const next = await projectCall<T>(id, path);
      if (request === sequence.current) { setData(next); setError(""); }
    } catch (e) {
      if (request === sequence.current) setError(e instanceof Error ? e.message : "加载失败");
    }
  }, [id, path]);
  useEffect(() => { void refresh(); return () => { sequence.current += 1; }; }, [refresh, revision]);
  return { data, error, refresh };
}

export function useProjectAction(refresh: () => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef(false);
  const act = async (operation: () => Promise<unknown>) => {
    if (active.current) return false;
    active.current = true; setBusy(true); setError("");
    try { await operation(); await refresh(); return true; }
    catch (e) { setError(e instanceof Error ? e.message : "操作失败"); return false; }
    finally { active.current = false; setBusy(false); }
  };
  return { busy, error, act };
}
