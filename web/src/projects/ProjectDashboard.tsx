import { type Dashboard } from "./collaboration-api";
import { useCollaboration } from "./useCollaboration";
import { formatProjectTime, useProjectStrings } from "./i18n";

export default function ProjectDashboard({ id, revision }: { id: string; revision: number }) {
  const s = useProjectStrings();
  const { data, error } = useCollaboration<Dashboard>(id, "/dashboard", revision);
  if (error) return <p className="project-alert" role="alert">{error}</p>;
  if (!data) return <p>{s.dashboard.loading}</p>;
  return <section className="collab-suite"><div className="collab-toolbar"><h2>{s.dashboard.title}</h2><span className="collab-meta">{s.dashboard.period(data.period_days)}</span></div>
    <div className="collab-stat-grid">{[[s.dashboard.stats.totalTasks, data.total_tasks], [s.dashboard.stats.doneTasks, data.tasks.done ?? 0], [s.dashboard.stats.overdueTasks, data.overdue], [s.dashboard.stats.activeMembers, data.active_members], [s.dashboard.stats.documents, data.documents], [s.dashboard.stats.wikiPages, data.wiki_pages]].map(([label, value]) =>
      <article className="collab-stat" key={String(label)}><span>{label}</span><strong>{value}</strong></article>)}</div>
    <div className="collab-dashboard-grid"><section className="collab-panel"><h3>{s.dashboard.taskProgress}</h3>{Object.entries(s.maps.taskStates).map(([key, label]) => <div className="collab-progress-row" key={key}>
      <span><i className={`work-dot ${key}`} />{label}</span><meter aria-label={label} max={Math.max(1, data.total_tasks)} value={data.tasks[key] ?? 0} /><strong>{data.tasks[key] ?? 0}</strong></div>)}</section>
      <section className="collab-panel"><h3>{s.dashboard.activityTitle}</h3><div className="activity-heatmap" aria-label={s.dashboard.heatmapAria}>{data.daily.map(day => <span key={day.date} title={s.dashboard.heatmapDayTitle(day.date, day.count)}
        className={day.count > 10 ? "level-3" : day.count > 3 ? "level-2" : day.count > 0 ? "level-1" : ""} />)}</div><p className="collab-meta">{s.dashboard.messagesSummary(data.messages, data.active_members)}</p></section></div>
    <section className="collab-panel"><h3>{s.dashboard.memberActivityTitle}</h3><div className="collab-table-scroll"><table className="collab-table"><thead><tr><th>{s.dashboard.colMember}</th><th>{s.dashboard.colRole}</th><th>{s.dashboard.colMessages}</th><th>{s.dashboard.colContributions}</th><th>{s.dashboard.colLastActive}</th></tr></thead>
      <tbody>{data.members.map(member => <tr key={member.member_id}><td>{member.display_name}{member.active === 0 && s.common.leftSuffix}</td><td>{s.maps.roles[member.role] ?? member.role}</td><td>{member.messages}</td><td>{member.contributions}</td>
        <td>{member.last_active ? formatProjectTime(member.last_active, s.lang) : s.dashboard.noActivity}</td></tr>)}</tbody></table></div></section></section>;
}
