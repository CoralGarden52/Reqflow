import { useEffect, useState } from "react";
import { call, type ProjectDetail } from "./api";
import { jobTitleLabel, useProjectStrings } from "./i18n";

interface GroupMembersProps { project: ProjectDetail; onRefresh: () => Promise<void> }

export function GroupMembers({ project, onRefresh }: GroupMembersProps) {
  const s = useProjectStrings();
  const [open, setOpen] = useState(false);
  const [users, setUsers] = useState<{ account_id: string; job_title?: string }[]>([]);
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
      void call<{ users: { account_id: string; job_title?: string }[] }>(`/${project.project_id}/invitees?search=${encodeURIComponent(query)}`).then(data => {
        if (active) { setUsers(data.users); setLoaded(true); }
      }).catch(e => { if (active) setError(e instanceof Error ? e.message : s.groupMembers.searchFailed); })
        .finally(() => { if (active) setSearching(false); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [search, open, manage, project.project_id, memberAccounts]);
  async function invite(user: { account_id: string; job_title?: string }) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      await call(`/${project.project_id}/members`, "POST", {
        display_name: user.account_id, account_id: user.account_id, role: "member", job_title: user.job_title || "",
      });
      setSearch(""); setOpen(false); await onRefresh();
    } catch (e) { setError(e instanceof Error ? e.message : s.groupMembers.inviteFailed); }
    finally { setBusy(false); }
  }
  async function remove(id: string) {
    if (busy || !window.confirm(s.groupMembers.removeConfirm)) return;
    setBusy(true); setError("");
    try { await call(`/${project.project_id}/members/${id}`, "DELETE"); await onRefresh(); }
    catch (e) { setError(e instanceof Error ? e.message : s.groupMembers.removeFailed); }
    finally { setBusy(false); }
  }
  return <aside className="group-members" aria-label={s.groupMembers.title}>
    <div className="group-members-heading"><h3>{s.groupMembers.title} <span>{members.length}</span></h3>
      {manage && <button className="btn" aria-expanded={open} onClick={() => { setOpen(!open); setSearch(""); setError(""); }}>{s.groupMembers.inviteBtn}</button>}</div>
    {error && <p className="project-error" role="alert">{error}</p>}
    {open && <div className="project-form group-invite">
      <label>{s.groupMembers.searchLabel}<input type="search" aria-label={s.groupMembers.searchAria} placeholder={s.groupMembers.searchPlaceholder} maxLength={120}
        value={search} disabled={busy} autoComplete="off" autoFocus onChange={e => { setSearch(e.target.value); setUsers([]); setLoaded(false); setError(""); }} /></label>
      {searching && <p className="project-hint" role="status">{s.groupMembers.searching}</p>}
      {loaded && !users.length && <p className="project-hint" role="status">{s.groupMembers.noResults}</p>}
      {users.map(user => <div className="group-invite-result" key={user.account_id}><strong>{user.account_id}</strong>{user.job_title && <span className="project-badge">{jobTitleLabel(user.job_title, s.lang)}</span>}
        <button type="button" className="btn primary" disabled={busy} onClick={() => void invite(user)}>{s.groupMembers.inviteJoinBtn}</button></div>)}
    </div>}
    <ul className="group-member-list">
      <li><span className="group-avatar bot">R</span><div><strong>ReqFlow</strong></div><span className="project-badge">{s.groupMembers.assistantTag}</span></li>
      {members.map(member => <li key={member.member_id}>
        <span className="group-avatar">{member.display_name.slice(0, 1).toUpperCase()}</span>
        <div><strong>{member.display_name}</strong></div>
        {member.job_title && <span className="project-badge">{jobTitleLabel(member.job_title, s.lang)}</span>}
        <span className="project-badge">{s.maps.roles[member.role] ?? member.role}</span>
        {manage && member.role !== "owner" && (project.role === "owner" || member.role !== "manager") &&
          <button className="group-remove" title={s.groupMembers.removeAria(member.display_name)} aria-label={s.groupMembers.removeAria(member.display_name)} disabled={busy} onClick={() => void remove(member.member_id)}>×</button>}
      </li>)}
    </ul>
  </aside>;
}
