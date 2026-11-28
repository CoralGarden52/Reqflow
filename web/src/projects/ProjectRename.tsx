import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { IconPencil } from "../icons";
import { call, type Project } from "./api";

interface ProjectRenameProps {
  project: Project;
  onRenamed: () => Promise<void>;
}

export function ProjectRename({ project, onRenamed }: ProjectRenameProps) {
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
      setError(e instanceof Error ? e.message : "修改失败，请重试");
    } finally { setBusy(false); }
  }

  return <>
    <button type="button" className="ib project-rename-button" aria-label="修改项目名称" title="修改名称"
      onClick={() => { setName(project.name); setError(""); setEditing(true); }}><IconPencil /></button>
    {editing && <Dialog title="修改项目名称" onClose={close}>
      <form className="project-form project-rename-form" onSubmit={save} onKeyDown={e => {
        if (e.key === "Escape") { e.stopPropagation(); close(); }
      }}>
        <label>项目名称<input aria-label="项目名称" autoFocus required maxLength={120} disabled={busy}
          value={name} onChange={e => setName(e.target.value)} /></label>
        {error && <p className="project-error" role="alert">{error}</p>}
        <div className="project-actions"><button className="btn" type="button" disabled={busy} onClick={close}>取消</button>
          <button className="btn primary" disabled={busy || !name.trim() || name.trim() === project.name}>{busy ? "保存中…" : "保存"}</button></div>
      </form>
    </Dialog>}
  </>;
}
