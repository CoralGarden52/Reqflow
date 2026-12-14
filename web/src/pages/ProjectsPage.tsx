import { lazy, Suspense, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { Dialog } from "../components/Dialog";
import { IconTrash } from "../icons";
import { ProjectMarkdown } from "../projects/ProjectMarkdown";
import { projectText } from "../lib/project-display.mjs";
import { call, type ChangeSet, type Content, type FeishuStatus, type Item, type Project, type Run, type RunResult, type Snapshot } from "../projects/api";
import { formatProjectTime, useProjectStrings } from "../projects/i18n";
import { ProjectSettings } from "../projects/ProjectSettings";
import { GroupNumber, JoinGroup } from "../projects/GroupAccess";
import { useProject } from "../projects/useProject";
import { ProjectCommunication } from "../projects/ProjectCommunication";
import { ProjectChat } from "../projects/ProjectChat";
import { ProjectExecutions } from "../projects/ProjectExecutions";
import { ProjectDeleteDialog } from "../projects/ProjectDelete";
import { ProjectRename } from "../projects/ProjectRename";
import "../projects/projects.css";
import "../projects/collaboration.css";

const ProjectSuite = lazy(() => import("../projects/ProjectSuite"));
const suiteTabs = new Set(["work", "dashboard", "documents", "wiki", "notes", "templates"]);
const primaryTabs = new Set(["chat", ...suiteTabs]);
const TAB_KEYS = ["chat", "work", "dashboard", "documents", "wiki", "notes", "templates", "overview", "inbox", "state", "changes", "runs", "executions", "communication", "history", "settings"] as const;
const CHANNEL_KEYS = ["reqflow", "feishu", "archived"] as const;
type Tab = typeof TAB_KEYS[number];
interface ContentNames { objects: ReadonlyMap<string, string>; members: ReadonlyMap<string, string> }

export function ProjectsPage() {
  const s = useProjectStrings();
  const p = s.projectsPage;
  const tabs = p.tabs;
  const channels = p.channels;
  const when = (time: number) => formatProjectTime(time, s.lang);
  const failure = (e: unknown) => e instanceof Error ? e.message : s.common.actionFailed;
  const nav = useNavigate();
  const { projectId } = useParams();
  const [params, setParams] = useSearchParams();
  const rawChannel = params.get("channel") || "reqflow";
  const channel = CHANNEL_KEYS.includes(rawChannel as typeof CHANNEL_KEYS[number]) ? rawChannel as typeof CHANNEL_KEYS[number] : "reqflow";
  const [projectList, setProjects] = useState<Project[]>([]);
  const projects = projectList.filter(project => project.channel === channel);
  const listRequest = useRef(0);
  const [feishu, setFeishu] = useState<FeishuStatus | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [joining, setJoining] = useState(false);
  const [deleting, setDeleting] = useState<Project | null>(null);
  const [search, setSearch] = useState("");
  const [searchDraft, setSearchDraft] = useState("");
  const [cursor, setCursor] = useState(0);
  const [requestDirty, setRequestDirty] = useState(false);
  const [request, setRequest] = useState(() => p.defaultRequest);
  useEffect(() => {
    if (!requestDirty) setRequest(p.defaultRequest);
  }, [requestDirty, p.defaultRequest]);
  const [selectedRun, setSelectedRun] = useState<Run | null>(null);
  const [moreTabs, setMoreTabs] = useState(false);
  const { data, error: loadError, refresh, sync, revision } = useProject(projectId, search, cursor);
  const native = data?.detail.channel === "reqflow";
  const archived = data?.detail.channel === "archived";
  const rawTab = params.get("tab") || (native ? "chat" : "overview");
  const tab: Tab = rawTab in tabs && (!["chat", "executions", ...suiteTabs].includes(rawTab) || native) && (rawTab !== "settings" || !archived)
    ? rawTab as Tab : "overview";
  const loadList = useCallback(async () => {
    const current = ++listRequest.current;
    const [list, status] = await Promise.all([call<{ projects: Project[] }>(`?channel=${channel}`), call<FeishuStatus>("/feishu-status")]);
    if (current === listRequest.current) { setProjects(list.projects); setFeishu(status); setListError(""); setListLoading(false); }
  }, [channel]);
  useEffect(() => {
    let pending = false;
    const load = async () => {
      if (pending || document.hidden) return;
      pending = true;
      try { await loadList(); } catch (e) { setListError(failure(e)); setListLoading(false); } finally { pending = false; }
    };
    void load();
    window.addEventListener("focus", load);
    window.addEventListener("online", load);
    document.addEventListener("visibilitychange", load);
    const timer = window.setInterval(() => void load(), 4000);
    return () => {
      listRequest.current += 1;
      window.clearInterval(timer);
      window.removeEventListener("focus", load);
      window.removeEventListener("online", load);
      document.removeEventListener("visibilitychange", load);
    };
  }, [loadList, projectId]);
  useEffect(() => { setSearch(""); setSearchDraft(""); setCursor(0); setError(""); setSelectedRun(null); }, [projectId]);

  async function mutate(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true); setError("");
    try { await action(); await Promise.all([refresh(), loadList()]); }
    catch (e) { setError(failure(e)); }
    finally { setBusy(false); }
  }
  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    void mutate(async () => {
      const created = await call<Project>("", "POST", { name: fields.get("name"), description: fields.get("description") });
      setCreating(false); nav(`/projects/${created.project_id}?channel=reqflow&tab=chat`);
    });
  }
  const selectTab = (value: Tab) => setParams({ channel: data?.detail.channel || channel, tab: value });
  const manage = data && !archived && ["owner", "manager"].includes(data.detail.role);
  const names: ContentNames = {
    objects: new Map(data?.state.objects.map(object => [object.object_id, object.content.title])),
    members: new Map(data?.detail.members.flatMap(member => [[member.member_id, member.display_name],
      ...(member.account_id ? [[member.account_id, member.display_name]] : [])] as [string, string][])),
  };

  return <main className="main projects-main">
    <header className="topbar"><div className="project-heading">
      {projectId && <button className="btn" onClick={() => nav(`/projects?channel=${data?.detail.channel || channel}`)}>← {channels[data?.detail.channel || channel]}</button>}
      <div className="project-title"><h1 title={data?.detail.name}>{data?.detail.name || p.titleFallback}</h1>
        {manage && <ProjectRename key={data.detail.project_id} project={data.detail}
          onRenamed={async () => { await Promise.all([refresh(), loadList()]); }} />}</div>
    </div><div className="project-topbar-actions"><button className="btn" onClick={() => setJoining(true)}>{p.joinGroup}</button>{(!projectId ? channel === "reqflow" : native) && <button className="settings-new-btn" onClick={() => setCreating(true)}>{p.newGroup}</button>}</div></header>
    <div className="projects-body">
      {(error || loadError || listError) && <div className="project-alert" role="alert">{error || loadError || listError}</div>}
      {!projectId ? <>
        <nav className="project-tabs" aria-label={p.channelsNavAria}>{Object.entries(channels).map(([key, label]) =>
          <button key={key} className={key === channel ? "active" : ""} aria-current={key === channel ? "page" : undefined}
            onClick={() => { if (key !== channel) { setProjects([]); setListLoading(true); setParams({ channel: key }); } }}>{label}</button>)}</nav>
        <section className="project-intro"><span className="project-eyebrow">{channels[channel]}</span>
          <h2>{channel === "archived" ? p.heroArchived : p.heroDefault}</h2>
          {channel === "feishu" && <Connection status={feishu} />}
        </section>
        {listLoading ? <p role="status">{p.loadingProjects}</p> : listError && !projects.length ? <button className="btn" onClick={() => void loadList().catch(e => setListError(failure(e)))}>{p.retryLoadProjects}</button> : !projects.length ? <div className="project-empty"><h3>{channel === "reqflow" ? p.emptyReqflowTitle : channel === "feishu" ? p.emptyFeishuTitle : p.emptyArchivedTitle}</h3>
          <p>{channel === "reqflow" ? p.emptyReqflowDesc
            : channel === "feishu" ? p.emptyFeishuDesc : p.emptyArchivedDesc}</p>
          {channel === "reqflow" && <button className="btn primary" onClick={() => setCreating(true)}>{p.createGroupBtn}</button>}</div> :
          <div className="project-grid">{projects.map(project => <div key={project.project_id} className="project-tile"
            onClick={() => nav(`/projects/${project.project_id}?channel=${project.channel}`)}><div className="project-tile-title">
            <h3><button type="button" className="project-tile-link"
              onClick={e => { e.stopPropagation(); nav(`/projects/${project.project_id}?channel=${project.channel}`); }}>{project.name}</button></h3>
            <span className="project-badge">{s.maps.roles[project.role] ?? project.role}</span>
            {project.channel === "reqflow" && ["owner", "manager"].includes(project.role) && <button type="button"
              className="ib project-tile-delete" aria-label={p.deleteGroupAria(project.name)} title={p.deleteGroupTitle}
              onClick={e => { e.stopPropagation(); setDeleting(project); }}><IconTrash /></button>}
          </div><p>{project.description || p.waitingDiscussion}</p>
            <footer>{project.group_code && <span>{p.groupCode(project.group_code)}</span>}<span>{p.messageCount(project.message_count || 0)}</span><span>{p.pendingCount(project.pending_count || 0)}</span><span>v{project.state_version}</span></footer>
          </div>)}</div>}
      </> : data ? <>
        <GroupNumber key={`group-number:${data.detail.project_id}`} code={data.detail.group_code} />
        {archived && <p className="project-notice">{p.archivedNotice}</p>}
        <nav className="project-tabs" aria-label={p.projectViewsAria}>{Object.entries(tabs).filter(([key]) => native ? primaryTabs.has(key) : !["chat", "executions", ...suiteTabs].includes(key) && (key !== "settings" || !archived)).map(([key, label]) =>
          <button key={key} aria-current={tab === key ? "page" : undefined} className={tab === key ? "active" : ""}
            onClick={() => selectTab(key as Tab)}>{label}{key === "changes" && data.changes.some(c => c.status === "pending_review") ?
              <span className="project-count">{data.changes.filter(c => c.status === "pending_review").length}</span> : null}</button>)}
          {native && <button aria-expanded={moreTabs} className={!primaryTabs.has(tab) ? "active" : ""} onClick={() => setMoreTabs(!moreTabs)}>{p.more}{!primaryTabs.has(tab) ? ` · ${tabs[tab]}` : ""}</button>}</nav>
        {native && (moreTabs || !primaryTabs.has(tab)) && <nav className="project-more-tabs" aria-label={p.projectManageAria}>{Object.entries(tabs).filter(([key]) => !primaryTabs.has(key)).map(([key, label]) =>
          <button key={key} className={tab === key ? "active" : ""} onClick={() => { selectTab(key as Tab); setMoreTabs(false); }}>{label}{key === "changes" && data.changes.some(c => c.status === "pending_review") ? <span className="project-count">{data.changes.filter(c => c.status === "pending_review").length}</span> : null}</button>)}</nav>}
        {native && suiteTabs.has(tab) && <Suspense fallback={null}><ProjectSuite key={`${projectId}:${tab}`} project={data.detail} tab={tab} revision={revision} /></Suspense>}
        {tab === "chat" && native && <ProjectChat key={projectId} project={data.detail} runs={data.runs} onRefresh={refresh}
          syncRevision={sync.revision} syncMode={sync.mode}
          executions={data.executions} onExecutions={() => selectTab("executions")}
          onRuns={() => selectTab("runs")} onReview={() => selectTab("changes")} />}
        {tab === "executions" && native && <ProjectExecutions executions={data.executions} />}
        {tab === "overview" && <>
          <div className="project-stats"><div><span>{p.statVersion}</span><strong>v{data.state.version}</strong></div>
            <div><span>{p.statConfirmed}</span><strong>{data.state.objects.length}</strong></div>
            <div><span>{p.statPending}</span><strong>{data.changes.filter(c => c.status === "pending_review").length}</strong></div>
            <div><span>{p.statMembers}</span><strong>{data.detail.members.filter(member => member.active !== 0).length}</strong></div></div>
          <section className="project-card"><h3>{channels[data.detail.channel]}</h3>
            {data.detail.channel === "feishu" && <Connection status={feishu} />}
            {!archived && <button className="btn" onClick={() => selectTab("settings")}>{p.viewSessionsAndMembers}</button>}</section>
          <section className="project-card"><h3>{p.latestMemoryTitle} <span className="project-badge">{p.latestMemoryBadge}</span></h3>
            {data.detail.memory ? <ProjectMarkdown text={data.detail.memory.summary} /> : <p className="muted">{p.latestMemoryEmpty}</p>}</section>
          {!archived && <section className="project-card"><h3>{p.triggerTitle}</h3>
            <label className="project-form">{p.requestLabel}<textarea aria-label={p.requestAria} rows={3} maxLength={4000} value={request} onChange={e => { setRequest(e.target.value); setRequestDirty(true); }} /></label>
            <button className="btn primary" disabled={busy || !request.trim()} onClick={() => void mutate(async () => {
              await call(`/${projectId}/governance-runs`, "POST", { request, idempotency_key: crypto.randomUUID() });
              selectTab("runs");
            })}>{p.analyzeBtn}</button>
          </section>}
        </>}
        {tab === "settings" && !archived && <ProjectSettings key={data.detail.project_id} project={data.detail} mutate={mutate} busy={busy} onRefresh={refresh}
          onDeleted={async () => {
            setProjects(current => current.filter(item => item.project_id !== data.detail.project_id));
            nav("/projects?channel=reqflow");
            await loadList();
          }} />}
        {tab === "communication" && <ProjectCommunication key={projectId} projectId={projectId} manage={!!manage} readOnly={archived} sourceId={params.get("source")} />}
        {tab === "inbox" && <>
          <form className="project-search" onSubmit={e => { e.preventDefault(); setSearch(searchDraft); setCursor(0); }}>
            <input aria-label={p.inboxTitle} placeholder={p.searchMessagesPlaceholder} value={searchDraft} onChange={e => setSearchDraft(e.target.value)} />
            <button className="btn">{s.common.search}</button><button className="btn" type="button" onClick={() => { setSearch(""); setSearchDraft(""); setCursor(0); }}>{s.common.reset}</button></form>
          {!data.inbox.messages.length && <Empty text={archived ? p.inboxMovedNotice : native ? p.inboxEmptyReqflow : p.inboxEmptyFeishu} />}
          <div className="project-inbox">{data.inbox.messages.map(message => <article className="project-card" key={message.message_id} id={message.message_id}>
            <header><strong>{message.display_name || message.sender_name}</strong><span className={"project-badge " + (message.member_id ? "good" : "warning")}>{message.member_id ? p.boundIdentity : p.unboundIdentity}</span>
              {message.trigger_kind && <span className="project-badge">{message.trigger_kind === "mention" ? p.nativeMention : "/reqflow"}</span>}<time>{when(message.timestamp || message.received_at)}</time></header>
            <p className="project-message-text">{message.content}</p>
          </article>)}</div>
          <div className="project-actions"><button className="btn" disabled={cursor === 0} onClick={() => setCursor(0)}>{p.firstBatch}</button>
            <button className="btn" disabled={!data.inbox.has_more} onClick={() => setCursor(data.inbox.next_cursor)}>{p.nextBatch}</button></div>
        </>}
        {tab === "state" && <><p className="project-notice">{p.stateAppliedTitle(data.state.objects.length, data.state.version)}</p>
          {!data.state.objects.length && <Empty text={p.stateEmpty} />}
          {Object.entries(s.maps.kinds).map(([kind, label]) => { const objects = data.state.objects.filter(o => o.kind === kind); return objects.length ?
            <section key={kind}><h3>{label} · {objects.length}</h3>{objects.map(object => <article className="project-card" key={object.object_id}>
              <header><span className="project-badge good">{p.approvedBadge}</span></header>
              <ContentView value={object.content} names={names} /></article>)}</section> : null; })}</>}
        {tab === "changes" && <>
          {!data.changes.length && <Empty text={p.changesEmpty} />}
          {data.changes.map(change => <ChangeCard key={change.change_set_id} change={change} projectId={projectId} manage={!!manage} busy={busy} mutate={mutate} names={names} />)}
        </>}
        {tab === "runs" && <>
          {!data.runs.length && <Empty text={p.runsEmpty} />}
          {data.runs.map(run => <article className="project-card" key={run.run_id}><header><Status value={run.status} /><time>{when(run.created_at)}</time></header>
            <p>{run.request}</p>{run.error && <p className="project-error">{projectText(run.error)}</p>}
            {run.result && <AnalysisResult value={JSON.parse(run.result) as RunResult} />}
            {run.delivery_status === "failed" && <p className="project-error">{p.groupReplyFailed(run.delivery_error ?? "")}</p>}
            <div className="project-actions"><button className="btn" onClick={() => void mutate(async () => setSelectedRun(await call<Run>(`/${projectId}/governance-runs/${run.run_id}`)))}>{p.viewAgentTrace}</button>
              {!archived && ["failed", "partial"].includes(run.status) && <button className="btn project-analysis-retry" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/retry`, "POST", {}))}>{run.status === "partial" ? p.retryCompleteAnalysis : p.retryAnalysis}</button>}
              {!archived && run.delivery_status === "failed" && ["succeeded", "partial"].includes(run.status) && <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/resend`, "POST", {}))}>{p.resendReply}</button>}
            </div></article>)}
        </>}
        {tab === "history" && <>
          {!data.history.length && <Empty text={p.historyIntro} />}
          {data.history.map(item => <article className="project-card" key={item.history_id}>
            <header><strong>{s.maps.kinds[item.kind] ?? item.kind} · {s.maps.operations[item.operation] ?? item.operation}</strong><time>{when(item.created_at)}</time></header>
            <p>{p.approverPrefix(data.detail.members.find(m => m.member_id === item.approved_by)?.display_name ?? s.common.removedMember)}</p>
            <div className="project-diff"><div><h4>{p.beforeChange}</h4><ContentView value={item.before_content ? JSON.parse(item.before_content) : null} names={names} /></div>
              <div><h4>{p.afterChange}</h4><ContentView value={item.after_content ? JSON.parse(item.after_content) : null} names={names} /></div></div>
            </article>)}
        </>}
      </> : !loadError && <p role="status">{p.loadingProjects}</p>}
    </div>
    {creating && <Dialog title={p.createDialogTitle} busy={busy} onClose={() => setCreating(false)}>
      <form onSubmit={create} className="project-form"><label>{p.projectNameLabel}<input name="name" aria-label={p.projectNamePlaceholder} required maxLength={120} autoFocus /></label>
        <label>{p.projectDescLabel}<textarea name="description" aria-label={p.projectDescPlaceholder} rows={3} maxLength={4000} /></label>
        <button className="btn primary" disabled={busy}>{busy ? p.creatingBtn : p.createProjectBtn}</button></form>
    </Dialog>}
    {joining && <JoinGroup onClose={() => setJoining(false)} onJoined={async project => {
      await loadList(); nav(`/projects/${project.project_id}?channel=${project.channel}&tab=${project.channel === "reqflow" ? "chat" : "inbox"}`);
    }} />}
    {deleting && <ProjectDeleteDialog project={deleting} onClose={() => setDeleting(null)} onDeleted={async () => {
      const removed = deleting.project_id;
      setDeleting(null);
      setProjects(current => current.filter(item => item.project_id !== removed));
      await loadList();
    }} />}
    {selectedRun && <Dialog title={p.runTraceDialogTitle} wide onClose={() => setSelectedRun(null)}>
      <p><Status value={selectedRun.status} /></p>
      {selectedRun.result && <AnalysisResult value={JSON.parse(selectedRun.result) as RunResult} />}
      {selectedRun.calls?.map(call => {
        const output = call.output ? JSON.parse(call.output) as { summary?: string } : null;
        return <section key={call.call_id} className="project-card"><header><strong>{s.maps.analysisRoles[call.role] ?? call.role}</strong>{call.status === "partial" ? <span className="project-badge status-partial">{p.partialUsableBadge}</span> : <Status value={call.status} />}
          <span>{call.elapsed?.toFixed(1)} {p.secondUnit}</span></header>{call.error && (call.status === "partial"
            ? <details className="project-notice"><summary>{p.formatMismatchSummary}</summary><p>{projectText(call.error)}</p></details>
            : <p className="project-error">{projectText(call.error)}</p>)}
          {output?.summary && <ProjectMarkdown text={output.summary} />}</section>;
      })}
    </Dialog>}
  </main>;
}

function AnalysisResult({ value }: { value: RunResult }) {
  const s = useProjectStrings();
  const p = s.projectsPage;
  return <div className="project-analysis-result">
    {value.warnings?.length ? <div className="project-notice" role="status">
      <strong>{p.partialCompletedTitle}</strong>
      <ul>{value.warnings.map(warning => <li key={warning}>{projectText(warning)}</li>)}</ul>
      <p>{p.partialCursorHint}</p>
    </div> : null}
    <ProjectMarkdown text={value.summary} />
    {value.items?.length ? <details><summary>{p.preservedDraftsSummary(value.items.length)}</summary>
      <ul>{value.items.map((item, index) => {
        const content = item.after ?? item.before;
        if (!content) throw new Error(p.draftMissingContent);
        return <li key={index}>{s.maps.kinds[item.kind] ?? item.kind}{s.lang === "zh" ? "：" : ": "}{projectText(content.title)}<p>{projectText(item.reason)}</p></li>;
      })}</ul>
    </details> : null}
  </div>;
}

function Connection({ status }: { status: FeishuStatus | null }) {
  const p = useProjectStrings().projectsPage;
  return <span className={"project-badge " + (status?.connected ? "good" : "warning")}>
    {status?.connected ? p.feishuConnected : status?.configured ? p.feishuDisconnected : p.feishuUnconfigured}</span>;
}
function Status({ value }: { value: string }) {
  const s = useProjectStrings();
  return <span className={`project-badge status-${value}`}>{s.maps.statuses[value] || value}</span>;
}
function Empty({ text }: { text: string }) { return <div className="project-empty"><p>{text}</p></div>; }
function ContentView({ value, names }: { value: Content | null; names: ContentNames }) {
  const s = useProjectStrings();
  if (!value) return <p className="muted">{s.common.none}</p>;
  const assignee = value.assignee ? names.members.get(value.assignee) ?? projectText(value.assignee) : null;
  const description = projectText(value.description);
  return <><h4>{projectText(value.title)}</h4>{description && <p className="project-message-text">{description}</p>}{assignee && <p>{s.common.ownerPrefix}{assignee}</p>}
    {!!value.acceptance?.length && <ul>{value.acceptance.map((a, i) => <li key={i}>{projectText(a)}</li>)}</ul>}
    {(value.from_ref || value.to_ref) && <p>{value.from_ref ? names.objects.get(value.from_ref) ?? s.common.originalUnavailable : s.common.pendingConfirm} → {value.to_ref ? names.objects.get(value.to_ref) ?? s.common.originalUnavailable : s.common.pendingConfirm}</p>}</>;
}
function ChangeCard({ change, projectId, manage, busy, mutate, names }: {
  change: ChangeSet; projectId: string; manage: boolean; busy: boolean;
  mutate: (action: () => Promise<unknown>) => Promise<void>; names: ContentNames;
}) {
  const s = useProjectStrings();
  const p = s.projectsPage;
  const snapshot = JSON.parse(change.snapshot) as Snapshot;
  return <article className="project-card"><header><Status value={change.status} /><span>{p.basedOnVersion(change.base_version)}</span><time>{formatProjectTime(change.created_at, s.lang)}</time></header>
    <ProjectMarkdown text={snapshot.summary} />
    {snapshot.items.map((item, i) => <ChangeItemCard key={i} item={item} index={i} change={change}
      projectId={projectId} manage={manage} busy={busy} mutate={mutate} names={names} />)}
    {change.status === "stale" && <p className="project-error">{p.staleWarning}</p>}
  </article>;
}

function ChangeItemCard({ item, index, change, projectId, manage, busy, mutate, names }: {
  item: Item; index: number; change: ChangeSet; projectId: string; manage: boolean; busy: boolean;
  mutate: (action: () => Promise<unknown>) => Promise<void>; names: ContentNames;
}) {
  const s = useProjectStrings();
  const p = s.projectsPage;
  const when = (time: number) => formatProjectTime(time, s.lang);
  const [comment, setComment] = useState("");
  const review = change.item_reviews?.find(entry => entry.item_index === index);
  const comments = change.item_comments?.filter(entry => entry.item_index === index) ?? [];
  const decision = review?.decision ?? (change.status === "applied" ? "approve" : change.status === "rejected" ? "reject" : null);
  const pending = change.status === "pending_review" && !decision;
  const title = projectText((item.after ?? item.before)!.title);
  const path = `/${projectId}/change-sets/${change.change_set_id}/items/${index}`;
  const send = (action: "comments" | "approve" | "reject") => void mutate(async () => {
    await call(`${path}/${action === "comments" ? "comments" : "review"}`, "POST", {
      snapshot_hash: change.snapshot_hash, comment: comment.trim(), ...(action !== "comments" ? { decision: action } : {}),
    });
    setComment("");
  });
  return <section className="project-change-item" aria-label={title}>
    <header className="project-item-heading"><span className="project-badge">{s.maps.kinds[item.kind] ?? item.kind} · {s.maps.operations[item.operation] ?? item.operation}</span>
      {decision && <span className={`project-badge ${decision === "approve" ? "good" : "status-rejected"}`}>{decision === "approve" ? p.reviewApproved : p.reviewRejected}</span>}</header>
    {item.operation === "update" ? <div className="project-diff"><div><h5>{p.beforeChange}</h5><ContentView value={item.before} names={names} /></div><div><h5>{p.afterChange}</h5><ContentView value={item.after} names={names} /></div></div>
      : <ContentView value={item.operation === "delete" ? item.before : item.after} names={names} />}
    {(comments.length > 0 || review) && <div className="project-item-comments" aria-label={p.reviewRecords}>
      {comments.map(entry => <div key={entry.comment_id}><header><strong>{entry.author_name}</strong><time>{when(entry.created_at)}</time></header><p>{projectText(entry.comment)}</p></div>)}
      {review && <div><header><strong>{review.reviewer_name}</strong><span>{review.decision === "approve" ? p.reviewApproved : p.reviewRejected}</span><time>{when(review.created_at)}</time></header>
        {review.comment && <p>{projectText(review.comment)}</p>}</div>}
    </div>}
    {pending && <div className="project-review"><label>{p.commentLabel}<textarea aria-label={p.commentAria(title)} maxLength={4000} rows={2} value={comment} onChange={e => setComment(e.target.value)} /></label>
      <div className="project-actions"><button className="btn" disabled={busy || !comment.trim()} onClick={() => send("comments")}>{p.submitComment}</button>
        {manage && <><button className="btn primary" disabled={busy} onClick={() => send("approve")}>{p.approveAndApply}</button>
          <button className="btn" disabled={busy} onClick={() => send("reject")}>{s.common.reject}</button></>}</div></div>}
  </section>;
}
