import { useEffect, useState, type FormEvent } from "react";
import { call, type ProjectDetail } from "./api";
import { useProjectStrings } from "./i18n";

interface WorkspaceProps { project: ProjectDetail; onRefresh: () => Promise<void> }

export function ProjectWorkspace({ project, onRefresh }: WorkspaceProps) {
  const s = useProjectStrings();
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState(project.workspace_path || "");
  const [network, setNetwork] = useState(project.workspace_network_access);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const manage = ["owner", "manager"].includes(project.role);
  useEffect(() => { setPath(project.workspace_path || ""); }, [project.workspace_path]);
  useEffect(() => { setNetwork(project.workspace_network_access); }, [project.workspace_network_access]);

  async function bind(value: string | null) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      await call(`/${project.project_id}/workspace`, "PUT", { path: value, network_access: network });
      setOpen(false); await onRefresh();
    } catch (e) { setError(e instanceof Error ? e.message : s.workspace.bindFailed); }
    finally { setBusy(false); }
  }
  function submit(e: FormEvent) { e.preventDefault(); void bind(path.trim()); }
  return <section className="group-workspace" aria-label={s.workspace.title}>
    <header><h3>{s.workspace.title}</h3>{manage && <button className="btn" aria-expanded={open} onClick={() => { setOpen(!open); setError(""); }}>{project.workspace_path ? s.workspace.change : s.workspace.bind}</button>}</header>
    <p className="workspace-path">{project.workspace_path || s.workspace.unbound}</p>
    {error && <p className="project-error" role="alert">{error}</p>}
    {open && <form className="project-form workspace-binding" onSubmit={submit}>
      <label>{s.workspace.serverPathLabel}<input aria-label={s.workspace.serverPathAria} placeholder={s.workspace.serverPathPlaceholder} value={path} onChange={e => setPath(e.target.value)} required autoFocus /></label>
      {project.channel === "reqflow" && <label className="workspace-network"><input type="checkbox" checked={network} onChange={e => setNetwork(e.target.checked)} />{s.workspace.allowNetwork}</label>}
      <div className="project-actions"><button className="btn primary" disabled={busy || !path.trim()}>{busy ? s.common.saving : s.workspace.saveBind}</button>
        {project.workspace_path && <button type="button" className="btn" disabled={busy} onClick={() => void bind(null)}>{s.workspace.unbind}</button>}</div>
    </form>}
  </section>;
}
