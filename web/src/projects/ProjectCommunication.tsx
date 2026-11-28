import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { call, kinds, type Delivery, type ProgressFeed, type ProjectConnection } from "./api";
import { projectText } from "../lib/project-display.mjs";

interface Props { projectId: string; manage: boolean; readOnly?: boolean; sourceId?: string | null }
interface Data { connections: ProjectConnection[]; progress: ProgressFeed; deliveries: Delivery[] }
const when = (time: number) => new Date(time * 1000).toLocaleString("zh-CN");
const labels: Record<string, string> = {
  pending: "等待处理", active: "已连接", rejected: "已拒绝", revoked: "已撤销", sending: "正在投递",
  queued: "等待接收确认", sent: "已确认投递", dead: "重试耗尽", cancelled: "已取消", failed: "失败",
};

export function ProjectCommunication({ projectId, manage, readOnly = false, sourceId }: Props) {
  const path = `/${encodeURIComponent(projectId)}`;
  const generation = useRef(0);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    try {
      const [links, progress, outbox] = await Promise.all([
        call<{ connections: ProjectConnection[] }>(`${path}/connections`), call<ProgressFeed>(`${path}/progress`),
        call<{ deliveries: Delivery[] }>(`${path}/outbox`),
      ]);
      if (current === generation.current) {
        setData({ connections: links.connections, progress, deliveries: outbox.deliveries });
        setError("");
      }
    } catch (e) {
      if (current === generation.current) setError(e instanceof Error ? e.message : "加载失败");
    }
  }, [path]);
  useEffect(() => {
    setData(null); setNotice(""); void reload();
    const timer = window.setInterval(() => { if (!document.hidden) void reload(); }, 4000);
    return () => { generation.current += 1; window.clearInterval(timer); };
  }, [reload]);

  async function mutate(action: () => Promise<unknown>, message: string) {
    if (busy) return false;
    setBusy(true); setError(""); setNotice("");
    try { await action(); await reload(); setNotice(message); return true; }
    catch (e) { setError(e instanceof Error ? e.message : "操作失败"); return false; }
    finally { setBusy(false); }
  }
  function connect(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const target = String(new FormData(form).get("target") || "").trim();
    void mutate(() => call(`${path}/connections`, "POST", { target_project_id: target }), "连接申请已记录，等待对方管理员确认");
  }
  function report(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const summary = String(new FormData(form).get("summary") || "").trim();
    void mutate(() => call(`${path}/progress`, "POST", { summary, idempotency_key: crypto.randomUUID() }),
      "进度已保存，将投递给已连接项目").then(ok => { if (ok) form.reset(); });
  }

  return <div className="project-communication">
    {error && <p role="alert" className="project-alert">{error}</p>}
    {notice && <p role="status" className="project-notice">{notice}</p>}
    <section className="project-card">
      <h3>跨项目进度通信</h3>
      <p className="muted">仅限同一渠道内的项目。双方 Owner/Manager 确认后，共享已审批对象的进度及明确标注的分析、成员报告。飞书与站内渠道彼此独立。</p>
      <p>本项目 ID：<code className="project-id">{projectId}</code></p>
      {manage && <form className="project-form" onSubmit={connect}>
        <label>对方项目 ID<input name="target" aria-label="对方项目 ID" required maxLength={120} placeholder="prj_…" /></label>
        <button className="btn primary" disabled={busy}>申请共享进度</button>
      </form>}
      {!data ? <p className="muted">正在加载连接…</p> : !data.connections.length ? <p className="muted">暂无项目连接</p> :
        data.connections.map(link => <article className="project-link" key={link.connection_id}>
          <div><strong>{link.other_name}</strong> <span className="project-badge">{labels[link.status]}</span>
            </div>
          {manage && <div className="project-toolbar">
            {link.status === "pending" && link.requested_by_project !== projectId && <>
              <button className="btn primary" disabled={busy} onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}/review`, "POST", { decision: "accept" }), "已确认，双方开始共享进度")}>接受共享</button>
              <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}/review`, "POST", { decision: "reject" }), "已拒绝申请")}>拒绝</button>
            </>}
            {["active", "pending"].includes(link.status) && <button className="btn" disabled={busy}
              onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}`, "DELETE"), "连接已撤销，后续进度停止共享")}>撤销连接</button>}
          </div>}
        </article>)}
    </section>
    {!readOnly && <section className="project-card"><h3>发布项目进度</h3>
      <p className="muted">治理和审批完成时会自动发布进度；成员也可补充报告。报告不会修改正式状态，也不会自动触发对方模型。</p>
      <form className="project-form" onSubmit={report}><label>进度说明<textarea name="summary" aria-label="进度说明" required maxLength={4000} rows={3} /></label>
        <button className="btn primary" disabled={busy}>保存并共享进度</button></form>
    </section>}
    <section><h3>收到的项目进度</h3>
      {data?.progress.received.length === 0 && <p className="muted">暂无进度消息。连接确认后，通过原生跨会话通道接收双方进度。</p>}
      {sourceId && data && !data.progress.received.some(item => item.source_ref === sourceId) &&
        <p className="project-hint">该来源不在近期进度中，或对应连接已撤销。可以在治理运行的上下文快照中核对当时读取的证据。</p>}
      {data?.progress.received.map(item => <article key={item.source_ref} className={`project-card ${sourceId === item.source_ref ? "project-source-highlight" : ""}`}>
        <header><strong>{item.snapshot.name}</strong><span className="project-badge">正式状态 v{item.snapshot.state_version}</span><time>{when(item.received_at)}</time></header>
        {item.snapshot.member_report && <><span className="project-badge warning">成员报告 · 未审批</span><p className="project-message-text">{item.snapshot.member_report.summary}</p></>}
        {item.snapshot.analysis && <details><summary>最近分析 · 不代表已审批事实</summary><p className="project-message-text">{projectText(item.snapshot.analysis.summary)}</p></details>}
        <p>{Object.entries(item.snapshot.counts).map(([kind, count]) => `${kinds[kind] || kind} ${count}`).join(" · ") || "暂无已审批对象"}</p>
        {!!item.snapshot.approved_objects.length && <details><summary>已审批对象进度</summary><ul>{item.snapshot.approved_objects.map(object =>
          <li key={object.object_id}>{kinds[object.kind] || object.kind}：{object.title} <span className="project-badge">{object.status}</span></li>)}</ul>
          {item.snapshot.objects_truncated && <p className="muted">仅展示前 200 项，数量统计覆盖全部对象。</p>}</details>}
      </article>)}
    </section>
    <section className="project-card"><h3>投递状态</h3>
      <p className="muted">发送失败会自动退避重试；跨项目消息收到持久化确认后才标记送达。</p>
      {data?.deliveries.length === 0 && <p className="muted">暂无待投递或历史消息</p>}
      {data?.deliveries.map(item => <div className="project-link" key={item.outbox_id}><div>
        <strong>{item.channel === "project_peer" ? "跨项目进度" : item.channel === "reqflow" ? "站内群回复" : "飞书通知"}</strong> · {labels[item.status] || item.status} · 已尝试 {item.attempts} 次
        {item.last_error && <p className="project-error">{item.last_error}</p>}
      </div>{manage && item.status === "dead" && <button className="btn" disabled={busy}
        onClick={() => void mutate(() => call(`${path}/outbox/${item.outbox_id}/retry`, "POST"), "消息已重新排队")}>重新投递</button>}</div>)}
    </section>
  </div>;
}
