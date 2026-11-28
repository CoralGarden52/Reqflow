import { taskStates, type Dashboard } from "./collaboration-api";
import { useCollaboration } from "./useCollaboration";
import { roles } from "./api";

export default function ProjectDashboard({ id, revision }: { id: string; revision: number }) {
  const { data, error } = useCollaboration<Dashboard>(id, "/dashboard", revision);
  if (error) return <p className="project-alert" role="alert">{error}</p>;
  if (!data) return <p>正在加载仪表盘…</p>;
  return <section className="collab-suite"><div className="collab-toolbar"><h2>项目仪表盘</h2><span className="collab-meta">近 {data.period_days} 天协作活跃度</span></div>
    <div className="collab-stat-grid">{[["任务总数", data.total_tasks], ["已完成", data.tasks.done ?? 0], ["已逾期", data.overdue], ["活跃成员", data.active_members], ["项目文档", data.documents], ["知识页面", data.wiki_pages]].map(([label, value]) =>
      <article className="collab-stat" key={label}><span>{label}</span><strong>{value}</strong></article>)}</div>
    <div className="collab-dashboard-grid"><section className="collab-panel"><h3>任务进度</h3>{Object.entries(taskStates).map(([key, label]) => <div className="collab-progress-row" key={key}>
      <span><i className={`work-dot ${key}`} />{label}</span><meter aria-label={label} max={Math.max(1, data.total_tasks)} value={data.tasks[key] ?? 0} /><strong>{data.tasks[key] ?? 0}</strong></div>)}</section>
      <section className="collab-panel"><h3>协作动态</h3><div className="activity-heatmap" aria-label="每日协作次数">{data.daily.map(day => <span key={day.date} title={`${day.date}（UTC）：${day.count} 次协作`}
        className={day.count > 10 ? "level-3" : day.count > 3 ? "level-2" : day.count > 0 ? "level-1" : ""} />)}</div><p className="collab-meta">{data.messages} 条成员消息，{data.active_members} 位成员参与</p></section></div>
    <section className="collab-panel"><h3>成员活跃度</h3><div className="collab-table-scroll"><table className="collab-table"><thead><tr><th>成员</th><th>角色</th><th>群消息</th><th>协作操作</th><th>最近活跃</th></tr></thead>
      <tbody>{data.members.map(member => <tr key={member.member_id}><td>{member.display_name}{member.active === 0 && "（已退出）"}</td><td>{roles[member.role]}</td><td>{member.messages}</td><td>{member.contributions}</td>
        <td>{member.last_active ? new Date(member.last_active * 1000).toLocaleString("zh-CN") : "暂无活动"}</td></tr>)}</tbody></table></div></section></section>;
}
