import { useEffect, useState, type FormEvent } from "react";
import { call, type ProjectDetail } from "./api";

interface WorkspaceProps { project: ProjectDetail; onRefresh: () => Promise<void> }

export function ProjectWorkspace({ project, onRefresh }: WorkspaceProps) {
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
    } catch (e) { setError(e instanceof Error ? e.message : "目录绑定失败"); }
    finally { setBusy(false); }
  }
  function submit(e: FormEvent) { e.preventDefault(); void bind(path.trim()); }
  return <section className="group-workspace" aria-label="项目目录">
    <header><h3>项目目录</h3>{manage && <button className="btn" aria-expanded={open} onClick={() => { setOpen(!open); setError(""); }}>{project.workspace_path ? "更换" : "绑定目录"}</button>}</header>
    <p className="workspace-path">{project.workspace_path || "未绑定"}</p>
    {error && <p className="project-error" role="alert">{error}</p>}
    {open && <form className="project-form workspace-binding" onSubmit={submit}>
      <label>服务端项目目录<input aria-label="服务端项目目录" placeholder="D:\\github\\你的项目" value={path} onChange={e => setPath(e.target.value)} required autoFocus /></label>
      {project.channel === "reqflow" && <label className="workspace-network"><input type="checkbox" checked={network} onChange={e => setNetwork(e.target.checked)} />允许沙箱命令联网</label>}
      <div className="project-actions"><button className="btn primary" disabled={busy || !path.trim()}>{busy ? "保存中…" : "保存绑定"}</button>
        {project.workspace_path && <button type="button" className="btn" disabled={busy} onClick={() => void bind(null)}>解除绑定</button>}</div>
    </form>}
  </section>;
}
