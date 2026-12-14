import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { call, type Delivery, type ProgressFeed, type ProgressQuery, type ProjectConnection } from "./api";
import { formatProjectTime, useProjectStrings } from "./i18n";
import { projectText } from "../lib/project-display.mjs";

interface Props { projectId: string; manage: boolean; readOnly?: boolean; sourceId?: string | null }
interface Data { connections: ProjectConnection[]; progress: ProgressFeed; deliveries: Delivery[]; queries: ProgressQuery[] }

export function ProjectCommunication({ projectId, manage, readOnly = false, sourceId }: Props) {
  const s = useProjectStrings();
  const c = s.communication;
  const when = (time: number) => formatProjectTime(time, s.lang);
  const path = `/${encodeURIComponent(projectId)}`;
  const generation = useRef(0);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [queryTarget, setQueryTarget] = useState("");
  const queryInput = useRef<HTMLInputElement>(null);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    try {
      const [links, progress, outbox, queries] = await Promise.all([
        call<{ connections: ProjectConnection[] }>(`${path}/connections`), call<ProgressFeed>(`${path}/progress`),
        call<{ deliveries: Delivery[] }>(`${path}/outbox`),
        call<{ queries: ProgressQuery[] }>(`${path}/progress/queries`),
      ]);
      if (current === generation.current) {
        setData({ connections: links.connections, progress, deliveries: outbox.deliveries, queries: queries.queries });
        setError("");
      }
    } catch (e) {
      if (current === generation.current) setError(e instanceof Error ? e.message : s.common.loadFailed);
    }
  }, [path, s.common.loadFailed]);
  useEffect(() => {
    setData(null); setNotice(""); setQueryTarget(""); void reload();
    const timer = window.setInterval(() => { if (!document.hidden) void reload(); }, 4000);
    return () => { generation.current += 1; window.clearInterval(timer); };
  }, [reload]);

  async function mutate(action: () => Promise<unknown>, message: string) {
    if (busy) return false;
    setBusy(true); setError(""); setNotice("");
    try { await action(); await reload(); setNotice(message); return true; }
    catch (e) { setError(e instanceof Error ? e.message : s.common.actionFailed); return false; }
    finally { setBusy(false); }
  }
  function connect(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const target = String(new FormData(form).get("target") || "").trim();
    void mutate(() => call(`${path}/connections`, "POST", { target_project_id: target }), c.connectRecorded);
  }
  function report(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const summary = String(new FormData(form).get("summary") || "").trim();
    void mutate(() => call(`${path}/progress`, "POST", { summary, idempotency_key: crypto.randomUUID() }),
      c.progressSaved).then(ok => { if (ok) form.reset(); });
  }
  function askProgress(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const values = new FormData(form);
    const question = String(values.get("question") || "").trim();
    void mutate(() => call(`${path}/progress/queries`, "POST", {
      target_project_id: queryTarget.trim(), question, idempotency_key: crypto.randomUUID(),
    }), c.querySent).then(ok => { if (ok) form.reset(); });
  }

  return <div className="project-communication">
    {error && <p role="alert" className="project-alert">{error}</p>}
    {notice && <p role="status" className="project-notice">{notice}</p>}
    <section className="project-card">
      <h3>{c.connectionsTitle}</h3>
      <p>{c.projectIdPrefix}<code className="project-id">{projectId}</code></p>
      {manage && <form className="project-form" onSubmit={connect}>
        <label>{c.targetProjectLabel}<input name="target" aria-label={c.targetProjectAria} required maxLength={120} placeholder={c.targetProjectPlaceholder} /></label>
        <button className="btn primary" disabled={busy}>{c.requestShareBtn}</button>
      </form>}
      {!data ? <p className="muted">{c.loadingConnections}</p> : !data.connections.length ? <p className="muted">{c.noConnections}</p> :
        data.connections.map(link => <article className="project-link" key={link.connection_id}>
          <div><strong>{link.other_name}</strong> <span className="project-badge">{c.labels[link.status] ?? link.status}</span>
            </div>
          <div className="project-toolbar">
            {!readOnly && link.status === "active" && <button className="btn" disabled={busy} onClick={() => {
              setQueryTarget(link.other_project_id); queryInput.current?.focus();
            }}>{c.askProgressBtn}</button>}
          {manage && <>
            {link.status === "pending" && link.requested_by_project !== projectId && <>
              <button className="btn primary" disabled={busy} onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}/review`, "POST", { decision: "accept" }), c.acceptedNotice)}>{c.acceptBtn}</button>
              <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}/review`, "POST", { decision: "reject" }), c.rejectedNotice)}>{c.rejectBtn}</button>
            </>}
            {["active", "pending"].includes(link.status) && <button className="btn" disabled={busy}
              onClick={() => void mutate(() => call(`${path}/connections/${link.connection_id}`, "DELETE"), c.revokedNotice)}>{c.revokeBtn}</button>}
          </>}
          </div>
        </article>)}
    </section>
    {!readOnly && <section className="project-card"><h3>{c.askTitle}</h3>
      <form className="project-form" onSubmit={askProgress}>
        <label>{c.askTargetLabel}<input ref={queryInput} name="query_target" aria-label={c.askTargetAria}
          required maxLength={120} placeholder={c.targetProjectPlaceholder} value={queryTarget} onChange={e => setQueryTarget(e.target.value)} /></label>
        <label>{c.questionLabel}<textarea name="question" aria-label={c.questionAria} required maxLength={2000} rows={2}
          defaultValue={c.defaultQuestion} /></label>
        <button className="btn primary" disabled={busy}>{c.sendQueryBtn}</button>
      </form>
    </section>}
    <section><h3>{c.queriesTitle}</h3>
      {data?.queries.length === 0 && <p className="muted">{c.noQueries}</p>}
      {data?.queries.map(query => <article className="project-card" key={query.query_id}>
        <header><strong>{query.source_project_id === projectId ? c.askedTarget(query.target_name) : c.receivedAskFrom(query.source_name)}</strong>
          <span className="project-badge">{query.delivery_status === "dead" ? c.summarizeOrDeliveryFailed : (c.labels[query.status] ?? query.status)}</span><time>{when(query.created_at)}</time></header>
        <p className="project-message-text">{query.question}</p>
        {query.delivery_error && <p className="project-error">{query.delivery_error}</p>}
        {query.response && <ProgressReply snapshot={query.response} />}
      </article>)}
    </section>
    {!readOnly && <section className="project-card"><h3>{c.publishTitle}</h3>
      <form className="project-form" onSubmit={report}><label>{c.summaryLabel}<textarea name="summary" aria-label={c.summaryAria} required maxLength={4000} rows={3} /></label>
        <button className="btn primary" disabled={busy}>{c.publishBtn}</button></form>
    </section>}
    <section><h3>{c.feedTitle}</h3>
      {data?.progress.received.length === 0 && <p className="muted">{c.noFeed}</p>}
      {sourceId && data && !data.progress.received.some(item => item.source_ref === sourceId) &&
        <p className="project-hint">{c.evidenceMissing}</p>}
      {data?.progress.received.map(item => <article key={item.source_ref} className={`project-card ${sourceId === item.source_ref ? "project-source-highlight" : ""}`}>
        <header><strong>{item.snapshot.name}</strong><span className="project-badge">{c.officialVersion(item.snapshot.state_version)}</span><time>{when(item.received_at)}</time></header>
        {item.snapshot.answer && <><span className="project-badge">{c.modelSummaryTag}</span><p className="project-message-text">{item.snapshot.answer.summary}</p></>}
        {item.snapshot.member_report && <><span className="project-badge warning">{c.memberReportTag}</span><p className="project-message-text">{item.snapshot.member_report.summary}</p></>}
        {item.snapshot.analysis && <details><summary>{c.recentAnalysisSummary}</summary><p className="project-message-text">{projectText(item.snapshot.analysis.summary)}</p></details>}
        <p>{Object.entries(item.snapshot.counts).map(([kind, count]) => `${s.maps.kinds[kind] || kind} ${count}`).join(" · ") || c.noApprovedObjects}</p>
        {!!item.snapshot.approved_objects.length && <details><summary>{c.approvedObjectsSummary(item.snapshot.approved_objects.length)}</summary><ul>{item.snapshot.approved_objects.map(object =>
          <li key={object.object_id}>{s.maps.kinds[object.kind] || object.kind}: {object.title} <span className="project-badge">{s.maps.objectStatuses[object.status] || object.status}</span></li>)}</ul>
          {item.snapshot.objects_truncated && <p className="muted">{c.approvedTruncatedNote}</p>}</details>}
        {!!item.snapshot.work_items?.length && <details><summary>{c.workItemsSummary(item.snapshot.work_items.length)}</summary><WorkItems snapshot={item.snapshot} /></details>}
      </article>)}
    </section>
    <section className="project-card"><h3>{c.outboxTitle}</h3>
      {data?.deliveries.length === 0 && <p className="muted">{c.noOutbox}</p>}
      {data?.deliveries.map(item => <div className="project-link" key={item.outbox_id}><div>
        <strong>{item.channel === "project_peer" ? c.kinds.progress : item.channel === "reqflow" ? c.kinds.reply : c.kinds.feishu}</strong> · {c.labels[item.status] || item.status} · {c.attemptsCount(item.attempts)}
        {item.last_error && <p className="project-error">{item.last_error}</p>}
      </div>{manage && item.status === "dead" && <button className="btn" disabled={busy}
        onClick={() => void mutate(() => call(`${path}/outbox/${item.outbox_id}/retry`, "POST"), c.requeuedNotice)}>{c.retrySendBtn}</button>}</div>)}
    </section>
  </div>;
}

function ProgressReply({ snapshot }: { snapshot: ProgressFeed["own"] }) {
  const s = useProjectStrings();
  const c = s.communication;
  const sourceLabels: Record<string, string> = { project: c.snapshotStats, member_report: c.memberReportSection };
  snapshot.approved_objects.forEach(item => { sourceLabels[`object:${item.object_id}`] = c.approvedObjectsCount(0).replace("0", item.title); });
  snapshot.work_items?.forEach(item => { sourceLabels[`work:${item.item_id}`] = c.workItemsCount(0).replace("0", item.title); });
  if (snapshot.analysis) sourceLabels[`analysis:${snapshot.analysis.run_id}`] = c.recentAnalysisSection;
  return <div className="project-progress-reply">
    <p><strong>{snapshot.name}{c.replyTitleSuffix}</strong> · {c.officialVersion(snapshot.state_version)} · {formatProjectTime(snapshot.generated_at, s.lang)}</p>
    {snapshot.answer && <><span className="project-badge">{c.modelSummaryTag}</span><p className="project-message-text">{snapshot.answer.summary}</p></>}
    <details open={!snapshot.answer}><summary>{c.rawSourcesSummary}</summary>
    {!!snapshot.answer?.source_refs.length && <p className="muted">{c.citedReportsPrefix}{snapshot.answer.source_refs.map(ref => sourceLabels[ref] || ref).join(c.citedJoiner)}</p>}
    {snapshot.member_report && <p className="project-message-text">{c.memberReportLabelPrefix}{snapshot.member_report.summary}</p>}
    {snapshot.analysis && <p className="project-message-text">{c.recentAnalysisLabelPrefix}{projectText(snapshot.analysis.summary)}</p>}
    {!!snapshot.approved_objects.length && <ul>{snapshot.approved_objects.map(item =>
      <li key={item.object_id}>{s.maps.kinds[item.kind] || item.kind}: {item.title} · {s.maps.objectStatuses[item.status] || item.status}</li>)}</ul>}
    <WorkItems snapshot={snapshot} />
    {!snapshot.approved_objects.length && !snapshot.work_items?.length && !snapshot.member_report && !snapshot.analysis &&
      <p className="muted">{c.peerEmpty}</p>}
    </details>
  </div>;
}

function WorkItems({ snapshot }: { snapshot: ProgressFeed["own"] }) {
  const s = useProjectStrings();
  const c = s.communication;
  return <>
    <ul>{snapshot.work_items?.map(item => <li key={item.item_id}>
      {item.title} · {s.maps.objectStatuses[item.status] || item.status}{item.due_date ? ` · ${c.duePrefix(item.due_date)}` : ""}
    </li>)}</ul>
    {snapshot.work_items_truncated && <p className="muted">{c.workItemsTruncatedNote}</p>}
  </>;
}
