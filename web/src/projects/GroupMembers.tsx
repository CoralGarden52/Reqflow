import { useEffect, useState } from "react";
import { call, roles, type ProjectDetail } from "./api";

interface GroupMembersProps { project: ProjectDetail; onRefresh: () => Promise<void> }

export function GroupMembers({ project, onRefresh }: GroupMembersProps) {
  const [open, setOpen] = useState(false);
  const [users, setUsers] = useState<{ account_id: string }[]>([]);
  const [search, setSearch] = useState("");
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const members = project.members.filter(member => member.active !== 0);
  const manage = ["owner", "manager"].includes(project.role);
  const memberAccounts = members.map(member => member.account_id || member.member_id).sort().join(",");
  useEffect(() => {
    setUsers([]); setLoaded(false); setSearching(false);
    const query = search.trim();
    if (!open || !manage || !query) return;
    let active = true;
    const timer = window.setTimeout(() => {
      setSearching(true); setError("");
      void call<{ users: { account_id: string }[] }>(`/${project.project_id}/invitees?search=${encodeURIComponent(query)}`).then(data => {
        if (active) { setUsers(data.users); setLoaded(true); }
      }).catch(e => { if (active) setError(e instanceof Error ? e.message : "搜索失败，请重试"); })
        .finally(() => { if (active) setSearching(false); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [search, open, manage, project.project_id, memberAccounts]);
  async function invite(accountId: string) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      await call(`/${project.project_id}/members`, "POST", { display_name: accountId, account_id: accountId, role: "member" });
      setSearch(""); setOpen(false); await onRefresh();
    } catch (e) { setError(e instanceof Error ? e.message : "邀请失败"); }
    finally { setBusy(false); }
  }
  async function remove(id: string) {
    if (busy || !window.confirm("移除后，该成员将无法访问此项目群聊及项目数据。确定移除？")) return;
    setBusy(true); setError("");
    try { await call(`/${project.project_id}/members/${id}`, "DELETE"); await onRefresh(); }
    catch (e) { setError(e instanceof Error ? e.message : "移除失败"); }
    finally { setBusy(false); }
  }
  return <aside className="group-members" aria-label="群成员">
    <div className="group-members-heading"><h3>群成员 <span>{members.length}</span></h3>
      {manage && <button className="btn" aria-expanded={open} onClick={() => { setOpen(!open); setSearch(""); setError(""); }}>邀请成员</button>}</div>
    {error && <p className="project-error" role="alert">{error}</p>}
    {open && <div className="project-form group-invite">
      <label>搜索成员<input type="search" aria-label="成员用户名或 ID" placeholder="输入用户名或用户 ID" maxLength={120}
        value={search} disabled={busy} autoComplete="off" autoFocus onChange={e => { setSearch(e.target.value); setUsers([]); setLoaded(false); setError(""); }} /></label>
      {searching && <p className="project-hint" role="status">正在搜索…</p>}
      {loaded && !users.length && <p className="project-hint" role="status">未找到可邀请的成员</p>}
      {users.map(user => <div className="group-invite-result" key={user.account_id}><strong>{user.account_id}</strong>
        <button type="button" className="btn primary" disabled={busy} onClick={() => void invite(user.account_id)}>邀请加入</button></div>)}
    </div>}
    <ul className="group-member-list">
      <li><span className="group-avatar bot">R</span><div><strong>ReqFlow</strong></div><span className="project-badge">助手</span></li>
      {members.map(member => <li key={member.member_id}>
        <span className="group-avatar">{member.display_name.slice(0, 1).toUpperCase()}</span>
        <div><strong>{member.display_name}</strong></div>
        <span className="project-badge">{roles[member.role]}</span>
        {manage && member.role !== "owner" && (project.role === "owner" || member.role !== "manager") &&
          <button className="group-remove" title={`移除 ${member.display_name}`} aria-label={`移除 ${member.display_name}`} disabled={busy} onClick={() => void remove(member.member_id)}>×</button>}
      </li>)}
    </ul>
  </aside>;
}
