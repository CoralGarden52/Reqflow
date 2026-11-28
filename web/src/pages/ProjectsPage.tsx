import { lazy, Suspense, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { Dialog } from "../components/Dialog";
import { ProjectMarkdown } from "../projects/ProjectMarkdown";
import { projectText } from "../lib/project-display.mjs";
import { analysisRoles, call, kinds, levels, objectStatuses, operations, roles, statuses, type ChangeSet, type Content, type FeishuStatus, type Item, type Project, type Run, type Snapshot } from "../projects/api";
import { ProjectSettings } from "../projects/ProjectSettings";
import { GroupNumber, JoinGroup } from "../projects/GroupAccess";
import { useProject } from "../projects/useProject";
import { ProjectCommunication } from "../projects/ProjectCommunication";
import { ProjectChat } from "../projects/ProjectChat";
import { ProjectExecutions } from "../projects/ProjectExecutions";
import { ProjectRename } from "../projects/ProjectRename";
import { setState } from "../store";
import "../projects/projects.css";
import "../projects/collaboration.css";

const ProjectSuite = lazy(() => import("../projects/ProjectSuite"));
const suiteTabs = new Set(["work", "dashboard", "documents", "wiki", "notes", "templates"]);
const primaryTabs = new Set(["chat", ...suiteTabs]);
const tabs = { chat: "群聊", work: "项目看板", dashboard: "仪表盘", documents: "文档", wiki: "Wiki", notes: "记事板", templates: "项目模板", overview: "概览", inbox: "讨论记录", state: "正式状态", changes: "待审批", runs: "整理记录", executions: "项目执行", communication: "跨项目通信", history: "变更历史", settings: "项目设置" };
const channels = { reqflow: "站内群聊", feishu: "飞书渠道", archived: "历史归档" };
type Tab = keyof typeof tabs;
interface ContentNames { objects: ReadonlyMap<string, string>; members: ReadonlyMap<string, string> }
const when = (time: number) => new Date(time * 1000).toLocaleString("zh-CN");
const failure = (e: unknown) => e instanceof Error ? e.message : "操作失败，请重试";

export function ProjectsPage() {
  const nav = useNavigate();
  const { projectId } = useParams();
  const [params, setParams] = useSearchParams();
  const rawChannel = params.get("channel") || "reqflow";
  const channel = rawChannel in channels ? rawChannel as keyof typeof channels : "reqflow";
  const [projectList, setProjects] = useState<Project[]>([]);
  const projects = projectList.filter(project => project.channel === channel);
  const listRequest = useRef(0);
  const [feishu, setFeishu] = useState<FeishuStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [joining, setJoining] = useState(false);
  const [search, setSearch] = useState("");
  const [searchDraft, setSearchDraft] = useState("");
  const [cursor, setCursor] = useState(0);
  const [request, setRequest] = useState("整理成员讨论，保留不同意见与来源，识别需求、决策、依赖、风险、任务和待确认问题。");
  const [selectedRun, setSelectedRun] = useState<Run | null>(null);
  const [moreTabs, setMoreTabs] = useState(false);
  const { data, error: loadError, refresh, sync } = useProject(projectId, search, cursor);
  const native = data?.detail.channel === "reqflow";
  const archived = data?.detail.channel === "archived";
  const rawTab = params.get("tab") || (native ? "chat" : "overview");
  const tab: Tab = rawTab in tabs && (!["chat", "executions", ...suiteTabs].includes(rawTab) || native) && (rawTab !== "settings" || !archived)
    ? rawTab as Tab : "overview";
  useEffect(() => {
    const narrow = window.matchMedia("(max-width: 768px)");
    const collapse = () => { if (narrow.matches) setState({ sidebarCollapsed: true }); };
    collapse();
    narrow.addEventListener("change", collapse);
    return () => narrow.removeEventListener("change", collapse);
  }, []);
  const loadList = useCallback(async () => {
    const current = ++listRequest.current;
    const [list, status] = await Promise.all([call<{ projects: Project[] }>(`?channel=${channel}`), call<FeishuStatus>("/feishu-status")]);
    if (current === listRequest.current) { setProjects(list.projects); setFeishu(status); }
  }, [channel]);
  useEffect(() => {
    let pending = false;
    const load = async () => {
      if (pending || document.hidden) return;
      pending = true;
      try { await loadList(); } catch (e) { setError(failure(e)); } finally { pending = false; }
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
      <div className="project-title"><h1 title={data?.detail.name}>{data?.detail.name || "项目协作"}</h1>
        {manage && <ProjectRename key={data.detail.project_id} project={data.detail}
          onRenamed={async () => { await Promise.all([refresh(), loadList()]); }} />}</div>
    </div><div className="project-topbar-actions"><button className="btn" onClick={() => setJoining(true)}>加入群聊</button>{(!projectId ? channel === "reqflow" : native) && <button className="settings-new-btn" onClick={() => setCreating(true)}>新建站内群</button>}</div></header>
    <div className="projects-body">
      {(error || loadError) && <div className="project-alert" role="alert">{error || loadError}</div>}
      {!projectId ? <>
        <nav className="project-tabs" aria-label="协作渠道">{Object.entries(channels).map(([key, label]) =>
          <button key={key} className={key === channel ? "active" : ""} aria-current={key === channel ? "page" : undefined}
            onClick={() => { setProjects([]); setParams({ channel: key }); }}>{label}</button>)}</nav>
        <section className="project-intro"><span className="project-eyebrow">{channels[channel]}</span>
          <h2>{channel === "archived" ? "旧会话历史" : "让团队讨论成为有来源的项目共识"}</h2>
          <p>{channel === "reqflow" ? "邀请 ReqFlow 用户加入站内群，讨论后 @ReqFlow 整理，经审批更新本群的正式状态。"
            : channel === "feishu" ? "成员直接在飞书群讨论、点名整理，回复仍在飞书。这里管理飞书渠道的独立会话与审批。"
            : "旧的混合会话仅供查阅。原始讨论已按来源移入各自渠道，后续工作分别进行。"}</p>
          {channel === "feishu" && <Connection status={feishu} />}
        </section>
        {!projects.length ? <div className="project-empty"><h3>{channel === "reqflow" ? "创建第一个站内群" : channel === "feishu" ? "等待飞书群消息" : "暂无历史归档"}</h3>
          <p>{channel === "reqflow" ? "创建站内群 → 邀请 ReqFlow 用户 → 群内讨论 → @ReqFlow 整理 → 审批生效。"
            : channel === "feishu" ? "将机器人加入飞书群，启用接收消息事件。收到消息后自动建立独立会话，无需在站内创建群。" : "归档只保留旧的混合分析记录。"}</p>
          {channel === "reqflow" && <button className="btn primary" onClick={() => setCreating(true)}>创建站内群</button>}</div> :
          <div className="project-grid">{projects.map(project => <button key={project.project_id} className="project-tile"
            onClick={() => nav(`/projects/${project.project_id}?channel=${project.channel}`)}><div className="project-tile-title"><h3>{project.name}</h3>
            <span className="project-badge">{roles[project.role]}</span></div><p>{project.description || "等待团队的下一次讨论"}</p>
            <footer>{project.group_code && <span>群号 {project.group_code}</span>}<span>{project.message_count || 0} 条消息</span><span>{project.pending_count || 0} 项待审批</span><span>v{project.state_version}</span></footer>
          </button>)}</div>}
      </> : data ? <>
        <GroupNumber key={data.detail.project_id} code={data.detail.group_code} />
        {archived && <p className="project-notice">此旧混合会话已归档，仅供查阅。请从对应渠道的独立会话继续工作。</p>}
        <nav className="project-tabs" aria-label="项目视图">{Object.entries(tabs).filter(([key]) => native ? primaryTabs.has(key) : !["chat", "executions", ...suiteTabs].includes(key) && (key !== "settings" || !archived)).map(([key, label]) =>
          <button key={key} aria-current={tab === key ? "page" : undefined} className={tab === key ? "active" : ""}
            onClick={() => selectTab(key as Tab)}>{label}{key === "changes" && data.changes.some(c => c.status === "pending_review") ?
              <span className="project-count">{data.changes.filter(c => c.status === "pending_review").length}</span> : null}</button>)}
          {native && <button aria-expanded={moreTabs} className={!primaryTabs.has(tab) ? "active" : ""} onClick={() => setMoreTabs(!moreTabs)}>更多{!primaryTabs.has(tab) ? ` · ${tabs[tab]}` : ""}</button>}</nav>
        {native && (moreTabs || !primaryTabs.has(tab)) && <nav className="project-more-tabs" aria-label="项目管理">{Object.entries(tabs).filter(([key]) => !primaryTabs.has(key)).map(([key, label]) =>
          <button key={key} className={tab === key ? "active" : ""} onClick={() => { selectTab(key as Tab); setMoreTabs(false); }}>{label}{key === "changes" && data.changes.some(c => c.status === "pending_review") ? <span className="project-count">{data.changes.filter(c => c.status === "pending_review").length}</span> : null}</button>)}</nav>}
        {native && suiteTabs.has(tab) && <Suspense fallback={null}><ProjectSuite key={`${projectId}:${tab}`} project={data.detail} tab={tab} revision={sync.revision} /></Suspense>}
        {tab === "chat" && native && <ProjectChat key={projectId} project={data.detail} runs={data.runs} onRefresh={refresh}
          syncRevision={sync.revision} syncMode={sync.mode}
          executions={data.executions} onExecutions={() => selectTab("executions")}
          onRuns={() => selectTab("runs")} onReview={() => selectTab("changes")} />}
        {tab === "executions" && native && <ProjectExecutions executions={data.executions} />}
        {tab === "overview" && <>
          <div className="project-stats"><div><span>正式状态版本</span><strong>v{data.state.version}</strong></div>
            <div><span>已确认对象</span><strong>{data.state.objects.length}</strong></div>
            <div><span>待审批提案</span><strong>{data.changes.filter(c => c.status === "pending_review").length}</strong></div>
            <div><span>项目成员</span><strong>{data.detail.members.filter(member => member.active !== 0).length}</strong></div></div>
          <section className="project-card"><h3>{channels[data.detail.channel]}</h3>
            {data.detail.channel === "feishu" && <Connection status={feishu} />}
            <p>{native ? "本群的消息、整理与审批只属于站内渠道。" : archived ? "旧分析保留在此，后续讨论已按来源拆分。" : "飞书群独立工作。消息、分析记忆、提案与正式状态均与站内群分开保存。"}</p>
            {!archived && <button className="btn" onClick={() => selectTab("settings")}>查看会话与成员</button>}</section>
          <section className="project-card"><h3>最新讨论记忆 <span className="project-badge">分析摘要 · 未经审批</span></h3>
            {data.detail.memory ? <ProjectMarkdown text={data.detail.memory.summary} /> : <p className="muted">收到消息后，在群里 @ReqFlow 或从这里发起整理。</p>}</section>
          {!archived && <section className="project-card"><h3>发起一次整理或项目问答</h3>
            <label className="project-form">本次请求<textarea aria-label="本次整理请求" rows={3} maxLength={4000} value={request} onChange={e => setRequest(e.target.value)} /></label>
            <button className="btn primary" disabled={busy || !request.trim()} onClick={() => void mutate(async () => {
              await call(`/${projectId}/governance-runs`, "POST", { request, idempotency_key: crypto.randomUUID() });
              selectTab("runs");
            })}>整理项目讨论</button>
            <p className="project-hint">普通讨论不会启动模型。整理结果经负责人或管理员审批后生效。</p>
          </section>}
        </>}
        {tab === "settings" && !archived && <ProjectSettings key={data.detail.project_id} project={data.detail} mutate={mutate} busy={busy} onRefresh={refresh} />}
        {tab === "communication" && <ProjectCommunication key={projectId} projectId={projectId} manage={!!manage} readOnly={archived} sourceId={params.get("source")} />}
        {tab === "inbox" && <>
          <form className="project-search" onSubmit={e => { e.preventDefault(); setSearch(searchDraft); setCursor(0); }}>
            <input aria-label="检索群消息" placeholder="搜索消息或成员" value={searchDraft} onChange={e => setSearchDraft(e.target.value)} />
            <button className="btn">搜索</button><button className="btn" type="button" onClick={() => { setSearch(""); setSearchDraft(""); setCursor(0); }}>重置</button></form>
          <p className="project-hint">这里只展示本会话所在渠道实际接收并保存的讨论。</p>
          {!data.inbox.messages.length && <Empty text={archived ? "原始讨论已按渠道移入独立会话；原分析轨迹仍可查阅。" : native ? "暂无匹配的讨论，请在本站内群发言。" : "暂无匹配的飞书讨论，请检查机器人和消息事件订阅。"} />}
          <div className="project-inbox">{data.inbox.messages.map(message => <article className="project-card" key={message.message_id} id={message.message_id}>
            <header><strong>{message.display_name || message.sender_name}</strong><span className={"project-badge " + (message.member_id ? "good" : "warning")}>{message.member_id ? "已关联" : "身份未关联"}</span>
              {message.trigger_kind && <span className="project-badge">{message.trigger_kind === "mention" ? "原生提及" : "/reqflow"}</span>}<time>{when(message.timestamp || message.received_at)}</time></header>
            <p className="project-message-text">{message.content}</p>
          </article>)}</div>
          <div className="project-actions"><button className="btn" disabled={cursor === 0} onClick={() => setCursor(0)}>返回首批</button>
            <button className="btn" disabled={!data.inbox.has_more} onClick={() => setCursor(data.inbox.next_cursor)}>下一批消息</button></div>
        </>}
        {tab === "state" && <><p className="project-notice">这里只展示审批生效的项目事实，当前版本 v{data.state.version}。</p>
          {!data.state.objects.length && <Empty text="尚无已批准的状态。先整理讨论，再审批候选变更。" />}
          {Object.entries(kinds).map(([kind, label]) => { const objects = data.state.objects.filter(o => o.kind === kind); return objects.length ?
            <section key={kind}><h3>{label} · {objects.length}</h3>{objects.map(object => <article className="project-card" key={object.object_id}>
              <ContentView value={object.content} names={names} /></article>)}</section> : null; })}</>}
        {tab === "changes" && <>
          {!data.changes.length && <Empty text="整理完成后，有来源的候选变更会显示在这里。" />}
          {data.changes.map(change => <ChangeCard key={change.change_set_id} change={change} projectId={projectId} manage={!!manage} busy={busy} mutate={mutate} names={names} />)}
        </>}
        {tab === "runs" && <>
          {!data.runs.length && <Empty text="尚未发起整理。请在群中 @ReqFlow，或从概览发起。" />}
          {data.runs.map(run => <article className="project-card" key={run.run_id}><header><Status value={run.status} /><time>{when(run.created_at)}</time></header>
            <p>{run.request}</p>{run.error && <p className="project-error">{projectText(run.error)}</p>}
            {run.result && <ProjectMarkdown text={(JSON.parse(run.result) as { summary: string }).summary} />}
            {run.delivery_status === "failed" && <p className="project-error">群回复失败：{run.delivery_error}；分析结果已保留。</p>}
            <div className="project-actions"><button className="btn" onClick={() => void mutate(async () => setSelectedRun(await call<Run>(`/${projectId}/governance-runs/${run.run_id}`)))}>查看 Agent 轨迹</button>
              {!archived && run.status === "failed" && <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/retry`, "POST", {}))}>重试整理</button>}
              {!archived && run.delivery_status === "failed" && run.status === "succeeded" && <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/resend`, "POST", {}))}>重发群回复</button>}
            </div></article>)}
        </>}
        {tab === "history" && <>
          {!data.history.length && <Empty text="审批后的对象变更会保留在此，包含前后内容、来源和审批人。" />}
          {data.history.map(item => <article className="project-card" key={item.history_id}>
            <header><strong>{kinds[item.kind]} · {operations[item.operation]}</strong><time>{when(item.created_at)}</time></header>
            <p>审批人：{data.detail.members.find(m => m.member_id === item.approved_by)?.display_name ?? "原项目成员"}</p>
            <div className="project-diff"><div><h4>变更前</h4><ContentView value={item.before_content ? JSON.parse(item.before_content) : null} names={names} /></div>
              <div><h4>变更后</h4><ContentView value={item.after_content ? JSON.parse(item.after_content) : null} names={names} /></div></div>
            </article>)}
        </>}
      </> : null}
    </div>
    {creating && <Dialog title="新建协作项目" onClose={() => setCreating(false)}>
      <form onSubmit={create} className="project-form"><label>项目名称<input name="name" aria-label="项目名称" required maxLength={120} autoFocus /></label>
        <label>项目说明<textarea name="description" aria-label="项目说明" rows={3} maxLength={4000} /></label>
        <button className="btn primary" disabled={busy}>{busy ? "正在创建…" : "创建项目群"}</button></form>
    </Dialog>}
    {joining && <JoinGroup onClose={() => setJoining(false)} onJoined={async project => {
      await loadList(); nav(`/projects/${project.project_id}?channel=${project.channel}&tab=${project.channel === "reqflow" ? "chat" : "inbox"}`);
    }} />}
    {selectedRun && <Dialog title="整理分析轨迹" wide onClose={() => setSelectedRun(null)}>
      <p><Status value={selectedRun.status} /></p>
      {selectedRun.calls?.map(call => {
        const output = call.output ? JSON.parse(call.output) as { summary?: string } : null;
        return <section key={call.call_id} className="project-card"><header><strong>{analysisRoles[call.role]}</strong><Status value={call.status} />
          <span>{call.elapsed?.toFixed(1)} 秒</span></header>{call.error && <p className="project-error">{projectText(call.error)}</p>}
          {output?.summary && <ProjectMarkdown text={output.summary} />}</section>;
      })}
    </Dialog>}
  </main>;
}

function Connection({ status }: { status: FeishuStatus | null }) {
  return <span className={"project-badge " + (status?.connected ? "good" : "warning")}>
    {status?.connected ? "飞书连接已启动" : status?.configured ? "飞书尚未连通，请检查凭据与日志" : "飞书未配置：设置 FEISHU_APP_ID / FEISHU_APP_SECRET 后启动网关"}</span>;
}
function Status({ value }: { value: string }) { return <span className={`project-badge status-${value}`}>{statuses[value] || value}</span>; }
function Empty({ text }: { text: string }) { return <div className="project-empty"><p>{text}</p></div>; }
function ContentView({ value, names }: { value: Content | null; names: ContentNames }) {
  if (!value) return <p className="muted">无</p>;
  const assignee = value.assignee ? names.members.get(value.assignee) ?? projectText(value.assignee) : null;
  const description = projectText(value.description);
  return <><h4>{projectText(value.title)}</h4>{description && <p className="project-message-text">{description}</p>}<span className="project-badge">{objectStatuses[value.status] || value.status}</span>
    {value.level && <span className="project-badge warning">风险 {levels[value.level]}</span>}{assignee && <p>负责人：{assignee}</p>}
    {!!value.acceptance?.length && <ul>{value.acceptance.map((a, i) => <li key={i}>{projectText(a)}</li>)}</ul>}
    {(value.from_ref || value.to_ref) && <p>{value.from_ref ? names.objects.get(value.from_ref) ?? "关联内容不可用" : "待确认"} → {value.to_ref ? names.objects.get(value.to_ref) ?? "关联内容不可用" : "待确认"}</p>}</>;
}
function ChangeCard({ change, projectId, manage, busy, mutate, names }: {
  change: ChangeSet; projectId: string; manage: boolean; busy: boolean;
  mutate: (action: () => Promise<unknown>) => Promise<void>; names: ContentNames;
}) {
  const snapshot = JSON.parse(change.snapshot) as Snapshot;
  return <article className="project-card"><header><Status value={change.status} /><span>基于 v{change.base_version}</span><time>{when(change.created_at)}</time></header>
    <ProjectMarkdown text={snapshot.summary} />
    {snapshot.items.map((item, i) => <ChangeItemCard key={i} item={item} index={i} change={change}
      projectId={projectId} manage={manage} busy={busy} mutate={mutate} names={names} />)}
    {snapshot.uncertainties.map(projectText).filter(Boolean).map((u, i) => <p className="project-hint" key={i}>待确认：{u}</p>)}
    {change.status === "stale" && <p className="project-error">正式状态已经变化。请返回概览重新整理，生成基于最新状态的提案。</p>}
  </article>;
}

function ChangeItemCard({ item, index, change, projectId, manage, busy, mutate, names }: {
  item: Item; index: number; change: ChangeSet; projectId: string; manage: boolean; busy: boolean;
  mutate: (action: () => Promise<unknown>) => Promise<void>; names: ContentNames;
}) {
  const [comment, setComment] = useState("");
  const review = change.item_reviews?.find(entry => entry.item_index === index);
  const comments = change.item_comments?.filter(entry => entry.item_index === index) ?? [];
  const decision = review?.decision ?? (change.status === "applied" ? "approve" : change.status === "rejected" ? "reject" : null);
  const pending = change.status === "pending_review" && !decision;
  const reason = projectText(item.reason);
  const title = projectText((item.after ?? item.before)!.title);
  const path = `/${projectId}/change-sets/${change.change_set_id}/items/${index}`;
  const send = (action: "comments" | "approve" | "reject") => void mutate(async () => {
    await call(`${path}/${action === "comments" ? "comments" : "review"}`, "POST", {
      snapshot_hash: change.snapshot_hash, comment: comment.trim(), ...(action !== "comments" ? { decision: action } : {}),
    });
    setComment("");
  });
  return <section className="project-change-item" aria-label={title}>
    <header className="project-item-heading"><span className="project-badge">{kinds[item.kind]} · {operations[item.operation]}</span>
      {decision && <span className={`project-badge ${decision === "approve" ? "good" : "status-rejected"}`}>{decision === "approve" ? "已通过" : "已驳回"}</span>}</header>
    {item.operation === "update" ? <div className="project-diff"><div><h5>变更前</h5><ContentView value={item.before} names={names} /></div><div><h5>变更后</h5><ContentView value={item.after} names={names} /></div></div>
      : <ContentView value={item.operation === "delete" ? item.before : item.after} names={names} />}
    {reason && <p>原因：{reason}</p>}{item.uncertainties?.map(projectText).filter(Boolean).map((u, i) => <p className="project-hint" key={i}>待确认：{u}</p>)}
    {(comments.length > 0 || review) && <div className="project-item-comments" aria-label="处理记录">
      {comments.map(entry => <div key={entry.comment_id}><header><strong>{entry.author_name}</strong><time>{when(entry.created_at)}</time></header><p>{projectText(entry.comment)}</p></div>)}
      {review && <div><header><strong>{review.reviewer_name}</strong><span>{review.decision === "approve" ? "已通过" : "已驳回"}</span><time>{when(review.created_at)}</time></header>
        {review.comment && <p>{projectText(review.comment)}</p>}</div>}
    </div>}
    {pending && <div className="project-review"><label>意见<textarea aria-label={`对“${title}”的意见`} maxLength={4000} rows={2} value={comment} onChange={e => setComment(e.target.value)} /></label>
      <div className="project-actions"><button className="btn" disabled={busy || !comment.trim()} onClick={() => send("comments")}>提交意见</button>
        {manage && <><button className="btn primary" disabled={busy} onClick={() => send("approve")}>通过并生效</button>
          <button className="btn" disabled={busy} onClick={() => send("reject")}>驳回</button></>}</div></div>}
  </section>;
}
