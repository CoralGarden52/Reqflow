import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { IconPencil } from "../icons";
import { call, type Project } from "./api";
import { useProjectStrings } from "./i18n";

interface ProjectRenameProps {
  project: Project;
  onRenamed: () => Promise<void>;
}

export function ProjectRename({ project, onRenamed }: ProjectRenameProps) {
  const s = useProjectStrings();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const close = () => { if (!busy) setEditing(false); };

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true); setError("");
    try {
      await call(`/${project.project_id}`, "PATCH", { name: name.trim() });
      await onRenamed();
      setEditing(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : s.projectRename.failed);
    } finally { setBusy(false); }
  }

  return <>
    <button type="button" className="ib project-rename-button" aria-label={s.projectRename.dialogTitle} title={s.projectRename.triggerBtn}
      onClick={() => { setName(project.name); setError(""); setEditing(true); }}><IconPencil /></button>
    {editing && <Dialog title={s.projectRename.dialogTitle} onClose={close}>
      <form className="project-form project-rename-form" onSubmit={save} onKeyDown={e => {
        if (e.key === "Escape") { e.stopPropagation(); close(); }
      }}>
        <label>{s.projectRename.label}<input aria-label={s.projectRename.placeholder} autoFocus required maxLength={120} disabled={busy}
          value={name} onChange={e => setName(e.target.value)} /></label>
        {error && <p className="project-error" role="alert">{error}</p>}
        <div className="project-actions"><button className="btn" type="button" disabled={busy} onClick={close}>{s.common.cancel}</button>
          <button className="btn primary" disabled={busy || !name.trim() || name.trim() === project.name}>{busy ? s.common.saving : s.common.save}</button></div>
      </form>
    </Dialog>}
  </>;
}
