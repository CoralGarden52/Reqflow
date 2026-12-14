import { useState } from "react";
import { Dialog } from "../components/Dialog";
import { call, type Project } from "./api";
import { useProjectStrings } from "./i18n";

interface ProjectDeleteDialogProps {
  project: Pick<Project, "project_id" | "name">;
  onClose: () => void;
  onDeleted: () => Promise<void>;
}

export function ProjectDeleteDialog({ project, onClose, onDeleted }: ProjectDeleteDialogProps) {
  const s = useProjectStrings();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const close = () => { if (!busy) onClose(); };

  async function confirmDelete() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await call(`/${project.project_id}`, "DELETE");
      await onDeleted();
    } catch (e) {
      setError(e instanceof Error ? e.message : s.projectDelete.failed);
      setBusy(false);
    }
  }

  return (
    <Dialog title={s.projectDelete.title} busy={busy} onClose={close}>
      <div className="project-form">
        <p>{s.projectDelete.confirmQuestion(project.name)}</p>
        <p className="muted">{s.projectDelete.warning}</p>
        {error && <p className="project-error" role="alert">{error}</p>}
        <div className="project-actions">
          <button type="button" className="btn" disabled={busy} onClick={close}>{s.common.cancel}</button>
          <button type="button" className="btn danger" disabled={busy} onClick={() => void confirmDelete()}>
            {busy ? s.common.deleting : s.common.confirmDelete}
          </button>
        </div>
      </div>
    </Dialog>
  );
}
