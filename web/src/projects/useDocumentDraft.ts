import { useEffect, useRef, useState } from "react";
import { ProjectApiError } from "./api";
import { documentCall, documentPath, type DocumentSnapshot, type OnlineDocument } from "./document-api";
import { getProjectStrings } from "./i18n";
import { useCollaboration } from "./useCollaboration";

export function useDocumentDraft(id: string, pageId: string, revision: number) {
  const remote = useCollaboration<OnlineDocument>(id, documentPath(pageId), revision);
  const cacheKey = remote.data ? `reqflow-document:v1:${remote.data.viewer_account_id}:${id}:${pageId}` : null;
  const [draft, setDraft] = useState<DocumentSnapshot | null>(null);
  const [baseline, setBaseline] = useState<DocumentSnapshot | null>(null);
  const [epoch, setEpoch] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const inFlight = useRef(false);
  const currentDraft = useRef(draft);
  currentDraft.current = draft;
  const dirty = !!draft && !!baseline && (draft.title !== baseline.title || draft.content !== baseline.content);
  const conflict = !!remote.data && !!draft && remote.data.version > draft.version && dirty;

  useEffect(() => {
    if (!remote.data || !cacheKey || saving) return;
    if (!draft) {
      const saved = sessionStorage.getItem(cacheKey);
      let cached: DocumentSnapshot | null = null;
      if (saved) {
        try {
          const value = JSON.parse(saved);
          if (typeof value.title !== "string" || typeof value.content !== "string" || !Number.isInteger(value.version)) throw new Error(getProjectStrings().useDraft.invalidDraft);
          cached = value;
        } catch { setSaveError(getProjectStrings().useDraft.restoreFailed); }
      }
      setDraft(cached ?? remote.data); setBaseline(remote.data);
    } else if (remote.data.version > draft.version && !dirty) {
      setDraft(remote.data); setBaseline(remote.data); setEpoch(value => value + 1);
    }
  }, [remote.data, saving, draft, dirty, cacheKey]);

  useEffect(() => {
    if (!draft || !baseline || !cacheKey) return;
    if (dirty) sessionStorage.setItem(cacheKey, JSON.stringify(draft));
    else sessionStorage.removeItem(cacheKey);
  }, [cacheKey, draft, baseline, dirty]);

  useEffect(() => {
    if (!dirty) return;
    const beforeUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [dirty]);

  function change(value: Partial<Pick<DocumentSnapshot, "title" | "content">>) {
    setDraft(previous => previous && { ...previous, ...value }); setSaveError("");
  }
  function accept(value: OnlineDocument) {
    setDraft(value); setBaseline(value); setSaveError(""); setEpoch(previous => previous + 1);
  }
  async function save() {
    const sent = currentDraft.current;
    if (!sent || !dirty || !remote.data?.can_edit || conflict || inFlight.current) return false;
    if (!sent.title.trim()) { setSaveError(getProjectStrings().useDraft.missingTitle); return false; }
    if (sent.content.length > 100000) { setSaveError(getProjectStrings().useDraft.tooLong); return false; }
    inFlight.current = true; setSaving(true); setSaveError("");
    try {
      const saved = await documentCall<OnlineDocument>(id, pageId, "", "PUT", { title: sent.title, content: sent.content, version: sent.version });
      setBaseline(saved);
      setDraft(current => current && { ...current, title: current.title === sent.title ? saved.title : current.title,
        content: current.content === sent.content ? saved.content : current.content, version: saved.version });
      await remote.refresh();
      return true;
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : getProjectStrings().common.saveFailed);
      if (error instanceof ProjectApiError && [403, 404, 409].includes(error.status)) await remote.refresh();
      return false;
    } finally { inFlight.current = false; setSaving(false); }
  }
  useEffect(() => {
    if (!dirty || conflict || saving || saveError || !remote.data?.can_edit) return;
    const timer = window.setTimeout(() => void save(), 1200);
    return () => window.clearTimeout(timer);
  }, [draft, dirty, conflict, saving, saveError, remote.data?.can_edit]);

  return { ...remote, draft, dirty, saving, saveError, conflict, epoch, change, save, accept, setSaveError };
}
