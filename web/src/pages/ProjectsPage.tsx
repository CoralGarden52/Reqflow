import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { Dialog } from "../components/Dialog";
import { ChatMarkdown } from "../components/ChatMarkdown";
import { call, kinds, statuses, type ChangeSet, type Content, type FeishuStatus, type Project, type Run, type Snapshot } from "../projects/api";
import { IdentityLink, ProjectSettings } from "../projects/ProjectSettings";
import { useProject } from "../projects/useProject";
import "../projects/projects.css";

const tabs = { overview: "概览", inbox: "讨论 Inbox", state: "正式状态", changes: "待审批", runs: "治理运行", history: "变更历史", settings: "项目设置" };
type Tab = keyof typeof tabs;
const when = (time: number) => new Date(time * 1000).toLocaleString("zh-CN");
const failure = (e: unknown) => e instanceof Error ? e.message : "操作失败，请重试";

export function ProjectsPage() {
  const nav = useNavigate();
  const { projectId } = useParams();
  const [params, setParams] = useSearchParams();
  const rawTab = params.get("tab") || "overview";
  const tab: Tab = rawTab in tabs ? rawTab as Tab : "overview";
  const [projects, setProjects] = useState<Project[]>([]);
  const [feishu, setFeishu] = useState<FeishuStatus | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState("");
  const [searchDraft, setSearchDraft] = useState("");
  const [cursor, setCursor] = useState(0);
  const [request, setRequest] = useState("整理成员讨论，保留不同意见与来源，识别需求、决策、依赖、风险、任务和待确认问题。");
  const [selectedRun, setSelectedRun] = useState<Run | null>(null);
  const { data, error: loadError, refresh } = useProject(projectId, search, cursor);
  const loadList = useCallback(async () => {
    const [list, status] = await Promise.all([call<{ projects: Project[] }>(), call<FeishuStatus>("/feishu-status")]);
    setProjects(list.projects); setFeishu(status);
  }, []);
  useEffect(() => { void loadList().catch(e => setError(failure(e))); }, [loadList, projectId]);
  useEffect(() => { setSearch(""); setSearchDraft(""); setCursor(0); setError(""); setNotice(""); setSelectedRun(null); }, [projectId]);

  async function mutate(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try { await action(); await Promise.all([refresh(), loadList()]); setNotice("操作已完成"); }
    catch (e) { setError(failure(e)); }
    finally { setBusy(false); }
  }
  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    void mutate(async () => {
      const created = await call<Project>("", "POST", { name: fields.get("name"), description: fields.get("description") });
      setCreating(false); nav(`/projects/${created.project_id}?tab=settings`);
    });
  }
  function source(id: string) {
    setSearch(id); setSearchDraft(id); setCursor(0); setParams({ tab: "inbox" });
  }
  const selectTab = (value: Tab) => setParams({ tab: value });
  const manage = data && ["owner", "manager"].includes(data.detail.role);

  return <main className="main projects-main">
    <header className="topbar"><div className="project-heading">
      {projectId && <button className="btn" onClick={() => nav("/projects")}>← 项目</button>}
      <h1>{data?.detail.name || "项目协作"}</h1>
    </div><button className="settings-new-btn" onClick={() => setCreating(true)}>新建项目</button></header>
    <div className="projects-body">
      {(error || loadError) && <div className="project-alert" role="alert">{error || loadError}</div>}
      {notice && <div className="project-notice" role="status">{notice}</div>}
      {!projectId ? <>
        <section className="project-intro"><span className="project-eyebrow">FEISHU → INBOX → GOVERNANCE → REVIEW</span>
          <h2>让团队讨论成为有来源的项目共识</h2>
          <p>多人在飞书群中讨论，ReqFlow 持续收集；成员点名后统一整理，经审批更新正式状态。</p>
          <Connection status={feishu} />
        </section>
        {!projects.length ? <div className="project-empty"><h3>创建第一个飞书协作项目</h3>
          <p>创建项目 → 绑定飞书群 → 关联成员身份 → 群内讨论 → @ReqFlow 整理 → 审批生效。</p>
          <button className="btn primary" onClick={() => setCreating(true)}>创建项目</button></div> :
          <div className="project-grid">{projects.map(project => <button key={project.project_id} className="project-tile"
            onClick={() => nav(`/projects/${project.project_id}`)}><div className="project-tile-title"><h3>{project.name}</h3>
            <span className="project-badge">{project.role}</span></div><p>{project.description || "等待团队的下一次讨论"}</p>
            <footer><span>{project.message_count || 0} 条消息</span><span>{project.pending_count || 0} 项待审批</span><span>v{project.state_version}</span></footer>
          </button>)}</div>}
      </> : data ? <>
        <nav className="project-tabs" aria-label="项目视图">{Object.entries(tabs).map(([key, label]) =>
          <button key={key} aria-current={tab === key ? "page" : undefined} className={tab === key ? "active" : ""}
            onClick={() => selectTab(key as Tab)}>{label}{key === "changes" && data.changes.some(c => c.status === "pending_review") ?
              <span className="project-count">{data.changes.filter(c => c.status === "pending_review").length}</span> : null}</button>)}</nav>
        {tab === "overview" && <>
          <div className="project-stats"><div><span>正式状态版本</span><strong>v{data.state.version}</strong></div>
            <div><span>已确认对象</span><strong>{data.state.objects.length}</strong></div>
            <div><span>待审批提案</span><strong>{data.changes.filter(c => c.status === "pending_review").length}</strong></div>
            <div><span>项目成员</span><strong>{data.detail.members.length}</strong></div></div>
          <section className="project-card"><h3>飞书接入</h3><Connection status={feishu} />
            <p>{data.detail.binding ? `已绑定 ${data.detail.binding.channel_id}` : "尚未绑定群，请先完成项目设置。"}</p>
            <button className="btn" onClick={() => selectTab("settings")}>配置群与成员</button></section>
          <section className="project-card"><h3>最新讨论记忆 <span className="project-badge">分析摘要 · 未经审批</span></h3>
            {data.detail.memory ? <ChatMarkdown text={data.detail.memory.summary} /> : <p className="muted">收到消息后，在群里 @ReqFlow 或从这里发起整理。</p>}</section>
          <section className="project-card"><h3>发起一次整理或项目问答</h3>
            <label className="project-form">本次请求<textarea aria-label="本次整理请求" rows={3} maxLength={4000} value={request} onChange={e => setRequest(e.target.value)} /></label>
            <button className="btn primary" disabled={busy || !request.trim()} onClick={() => void mutate(async () => {
              await call(`/${projectId}/governance-runs`, "POST", { request, idempotency_key: crypto.randomUUID() });
              selectTab("runs");
            })}>整理群内讨论</button>
            <p className="project-hint">普通讨论不会启动模型。治理分析没有终端或文件写权限；结果经 Owner/Manager 审批后生效。</p>
          </section>
        </>}
        {tab === "settings" && <ProjectSettings key={data.detail.project_id + (data.detail.binding?.channel_id || "")} project={data.detail} feishu={feishu} mutate={mutate} busy={busy} />}
        {tab === "inbox" && <>
          <form className="project-search" onSubmit={e => { e.preventDefault(); setSearch(searchDraft); setCursor(0); }}>
            <input aria-label="检索群消息" placeholder="搜索内容、消息 ID 或成员 open_id" value={searchDraft} onChange={e => setSearchDraft(e.target.value)} />
            <button className="btn">搜索</button><button className="btn" type="button" onClick={() => { setSearch(""); setSearchDraft(""); setCursor(0); }}>重置</button></form>
          <p className="project-hint">仅展示平台实际投递并持久化的消息。界面每 4 秒刷新；未关联身份的讨论也会保留。</p>
          {!data.inbox.messages.length && <Empty text="暂未收到匹配的消息。检查群绑定、机器人群成员身份和全量群消息权限。" />}
          <div className="project-inbox">{data.inbox.messages.map(message => <article className="project-card" key={message.message_id} id={message.message_id}>
            <header><strong>{message.display_name || message.sender_name}</strong><span className={"project-badge " + (message.member_id ? "good" : "warning")}>{message.member_id ? "已关联" : "身份未关联"}</span>
              {message.trigger_kind && <span className="project-badge">{message.trigger_kind === "mention" ? "原生提及" : "/reqflow"}</span>}<time>{when(message.timestamp || message.received_at)}</time></header>
            <p className="project-message-text">{message.content}</p>
            <details><summary>消息来源与身份</summary><dl><dt>open_id</dt><dd>{message.sender_id}</dd><dt>飞书消息</dt><dd>{message.external_message_id}</dd>
              <dt>Inbox ID</dt><dd>{message.message_id}</dd><dt>群</dt><dd>{message.channel_id}</dd></dl></details>
            <IdentityLink message={message} project={data.detail} mutate={mutate} busy={busy} />
          </article>)}</div>
          <div className="project-actions"><button className="btn" disabled={cursor === 0} onClick={() => setCursor(0)}>返回首批</button>
            <button className="btn" disabled={!data.inbox.has_more} onClick={() => setCursor(data.inbox.next_cursor)}>下一批消息</button></div>
        </>}
        {tab === "state" && <><p className="project-notice">这里只展示审批生效的项目事实，当前版本 v{data.state.version}。</p>
          {!data.state.objects.length && <Empty text="尚无已批准的状态。先整理讨论，再审批候选变更。" />}
          {Object.entries(kinds).map(([kind, label]) => { const objects = data.state.objects.filter(o => o.kind === kind); return objects.length ?
            <section key={kind}><h3>{label} · {objects.length}</h3>{objects.map(object => <article className="project-card" key={object.object_id}>
              <ContentView value={object.content} /><code className="project-object-id">{object.object_id}</code><Sources refs={object.source_refs} onSource={source} /></article>)}</section> : null; })}</>}
        {tab === "changes" && <>
          {!data.changes.length && <Empty text="整理完成后，有来源的候选变更会显示在这里。" />}
          {data.changes.map(change => <ChangeCard key={change.change_set_id} change={change} projectId={projectId} manage={!!manage} busy={busy} mutate={mutate} onSource={source} />)}
        </>}
        {tab === "runs" && <>
          {!data.runs.length && <Empty text="尚未发起整理。请在群中 @ReqFlow，或从概览发起。" />}
          {data.runs.map(run => <article className="project-card" key={run.run_id}><header><Status value={run.status} /><time>{when(run.created_at)}</time></header>
            <p>{run.request}</p>{run.error && <p className="project-error">{run.error}</p>}
            {run.result && <ChatMarkdown text={(JSON.parse(run.result) as { summary: string }).summary} />}
            {run.delivery_status === "failed" && <p className="project-error">群回复失败：{run.delivery_error}；分析结果已保留。</p>}
            <div className="project-actions"><button className="btn" onClick={() => void mutate(async () => setSelectedRun(await call<Run>(`/${projectId}/governance-runs/${run.run_id}`)))}>查看 Agent 轨迹</button>
              {run.status === "failed" && <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/retry`, "POST", {}))}>重试整理</button>}
              {run.delivery_status === "failed" && run.status === "succeeded" && <button className="btn" disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/governance-runs/${run.run_id}/resend`, "POST", {}))}>重发群回复</button>}
            </div></article>)}
        </>}
        {tab === "history" && <>
          {!data.history.length && <Empty text="审批后的对象变更会保留在此，包含前后内容、来源和审批人。" />}
          {data.history.map(item => <article className="project-card" key={item.history_id}>
            <header><strong>{kinds[item.kind]} · {item.operation}</strong><time>{when(item.created_at)}</time></header>
            <p>审批人：{data.detail.members.find(m => m.member_id === item.approved_by)?.display_name || item.approved_by}</p>
            <div className="project-diff"><div><h4>变更前</h4><ContentView value={item.before_content ? JSON.parse(item.before_content) : null} /></div>
              <div><h4>变更后</h4><ContentView value={item.after_content ? JSON.parse(item.after_content) : null} /></div></div>
            <Sources refs={JSON.parse(item.source_refs)} onSource={source} /></article>)}
        </>}
      </> : !loadError && <p className="muted">正在加载项目…</p>}
    </div>
    {creating && <Dialog title="新建协作项目" onClose={() => setCreating(false)}>
      <form onSubmit={create} className="project-form"><label>项目名称<input name="name" aria-label="项目名称" required maxLength={120} autoFocus /></label>
        <label>项目说明<textarea name="description" aria-label="项目说明" rows={3} maxLength={4000} /></label>
        <p className="muted">你将成为此项目的 Owner。创建后可以绑定飞书群并添加多位成员。</p>
        <button className="btn primary" disabled={busy}>{busy ? "正在创建…" : "创建并配置飞书"}</button></form>
    </Dialog>}
    {selectedRun && <Dialog title="治理 Agent 运行轨迹" wide onClose={() => setSelectedRun(null)}>
      <p><Status value={selectedRun.status} /> · {selectedRun.run_id}</p>
      {selectedRun.context && <details><summary>消息覆盖与上下文快照</summary><pre>{JSON.stringify(JSON.parse(selectedRun.context), null, 2)}</pre></details>}
      {selectedRun.calls?.map(call => <section key={call.call_id} className="project-card"><header><strong>{call.role} Agent</strong><Status value={call.status} />
        <span>{call.elapsed?.toFixed(1)} 秒</span></header>{call.error && <p className="project-error">{call.error}</p>}
        <details><summary>输入</summary><pre>{JSON.stringify(JSON.parse(call.input), null, 2)}</pre></details>
        {call.output && <details><summary>结构化输出</summary><pre>{JSON.stringify(JSON.parse(call.output), null, 2)}</pre></details>}</section>)}
    </Dialog>}
  </main>;
}

function Connection({ status }: { status: FeishuStatus | null }) {
  return <span className={"project-badge " + (status?.connected ? "good" : "warning")}>
    {status?.connected ? "飞书连接已启动" : status?.configured ? "飞书尚未连通，请检查凭据与日志" : "飞书未配置：设置 FEISHU_APP_ID / FEISHU_APP_SECRET 后启动网关"}</span>;
}
function Status({ value }: { value: string }) { return <span className={`project-badge status-${value}`}>{statuses[value] || value}</span>; }
function Empty({ text }: { text: string }) { return <div className="project-empty"><p>{text}</p></div>; }
function Sources({ refs, onSource }: { refs: string[]; onSource: (id: string) => void }) {
  return <div className="project-sources"><span>来源</span>{refs.map(ref => <button key={ref} onClick={() => onSource(ref)}>{ref.slice(0, 14)}…</button>)}</div>;
}
function ContentView({ value }: { value: Content | null }) {
  if (!value) return <p className="muted">无</p>;
  return <><h4>{value.title}</h4><p className="project-message-text">{value.description}</p><span className="project-badge">{value.status}</span>
    {value.level && <span className="project-badge warning">风险 {value.level}</span>}{value.assignee && <p>负责人：{value.assignee}</p>}
    {!!value.acceptance?.length && <ul>{value.acceptance.map((a, i) => <li key={i}>{a}</li>)}</ul>}
    {(value.from_ref || value.to_ref) && <p>{value.from_ref || "待确认"} → {value.to_ref || "待确认"}</p>}</>;
}
function ChangeCard({ change, projectId, manage, busy, mutate, onSource }: {
  change: ChangeSet; projectId: string; manage: boolean; busy: boolean;
  mutate: (action: () => Promise<unknown>) => Promise<void>; onSource: (id: string) => void;
}) {
  const [comment, setComment] = useState("");
  const snapshot = JSON.parse(change.snapshot) as Snapshot;
  return <article className="project-card"><header><Status value={change.status} /><span>基于 v{change.base_version}</span><time>{when(change.created_at)}</time></header>
    <ChatMarkdown text={snapshot.summary} /><p className="project-hint">此提案覆盖下列全部变更，审批绑定当前完整快照。</p>
    {snapshot.items.map((item, i) => <section key={i} className="project-change-item"><h4>{kinds[item.kind]} · {item.operation}</h4>
      <div className="project-diff"><div><h5>变更前</h5><ContentView value={item.before} /></div><div><h5>变更后</h5><ContentView value={item.after} /></div></div>
      <p>依据：{item.reason}</p>{item.uncertainties?.map((u, j) => <p className="project-hint" key={j}>待确认：{u}</p>)}<Sources refs={item.source_refs} onSource={onSource} /></section>)}
    {snapshot.uncertainties.map((u, i) => <p className="project-hint" key={i}>待确认：{u}</p>)}
    {change.status === "pending_review" && (manage ? <div className="project-review"><label>审批意见<textarea aria-label="审批意见" maxLength={4000} rows={2} value={comment} onChange={e => setComment(e.target.value)} /></label>
      <div className="project-actions">{([['approve', '批准并生效'], ['reject', '驳回提案']] as const).map(([decision, label]) => <button key={decision} className={"btn " + (decision === "approve" ? "primary" : "")}
        disabled={busy} onClick={() => void mutate(() => call(`/${projectId}/change-sets/${change.change_set_id}/review`, "POST", {
          decision, snapshot_hash: change.snapshot_hash, comment,
        }))}>{label}</button>)}</div></div> : <p className="muted">仅此项目 Owner/Manager 可以审批。</p>)}
    {change.status === "stale" && <p className="project-error">正式状态已经变化。请返回概览重新整理，生成基于最新状态的提案。</p>}
  </article>;
}
