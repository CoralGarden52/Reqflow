export type ProjectSyncMode = "connecting" | "live" | "polling";
export function subscribeProjectUpdates(
  url: string, onUpdate: () => void, onStatus: (mode: ProjectSyncMode) => void,
): () => void;
