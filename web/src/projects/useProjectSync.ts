import { useEffect, useState } from "react";
import { subscribeProjectUpdates, type ProjectSyncMode } from "../lib/project-sync.mjs";

export function useProjectSync(id: string | undefined) {
  const [revision, setRevision] = useState(0);
  const [mode, setMode] = useState<ProjectSyncMode>("connecting");
  useEffect(() => {
    setRevision(0); setMode("connecting");
    if (!id) return;
    return subscribeProjectUpdates(`/api/projects/${encodeURIComponent(id)}/events/stream`,
      () => setRevision(value => value + 1), setMode);
  }, [id]);
  return { revision, mode };
}
