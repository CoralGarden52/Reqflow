import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { ProjectMarkdown } from "./ProjectMarkdown";
import { projectText } from "../lib/project-display.mjs";
import { mentionsReqflow, mergeGroupMessages } from "../lib/project-chat.mjs";
import { type ProjectSyncMode } from "../lib/project-sync.mjs";
import { call, type GroupFeed, type GroupMessage, type GroupPostResult, type ProjectDetail, type ProjectExecution, type Run } from "./api";
import { projectLocale, useProjectStrings } from "./i18n";
import { GroupMembers } from "./GroupMembers";
import { ProjectWorkspace } from "./ProjectWorkspace";

interface ProjectChatProps {
  project: ProjectDetail; runs: Run[]; onRefresh: () => Promise<void>;
  onRuns: () => void; onReview: () => void; onExecutions: () => void; executions: ProjectExecution[];
  syncRevision: number; syncMode: ProjectSyncMode;
}

export function ProjectChat({ project, runs, executions, onRefresh, onRuns, onReview, onExecutions, syncRevision, syncMode }: ProjectChatProps) {
  const s = useProjectStrings();
  const c = s.chat;
  const time = (value: number) => new Date(value * 1000).toLocaleString(projectLocale(s.lang), { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  const [messages, setMessages] = useState<GroupMessage[]>([]);
  const [viewer, setViewer] = useState("");
  const [older, setOlder] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [requestedRun, setRequestedRun] = useState<{ id: string | null } | null>(null);
  const [paging, setPaging] = useState(false);
  const [accessLost, setAccessLost] = useState(false);
  const [mode, setMode] = useState<"discuss" | "execute">("discuss");
  const canExecute = !!project.workspace_path && ["owner", "manager"].includes(project.role);
  const executing = executions.some(execution => ["queued", "running"].includes(execution.status));
  useEffect(() => { if (!canExecute) setMode("discuss"); }, [canExecute]);
  const newest = useRef(0);
  const mounted = useRef(true);
  const inFlight = useRef(false);
  const again = useRef(false);
  const sticky = useRef(true);
  const scroll = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const pending = useRef<{ content: string; mode: string; key: string } | null>(null);
  const sendInFlight = useRef(false);
  const path = `/${project.project_id}/chat/messages`;
  const working = runs.some(run => ["queued", "running"].includes(run.status)) ||
    !!requestedRun && (requestedRun.id === null || !runs.some(run => run.run_id === requestedRun.id));
  useEffect(() => {
    if (requestedRun?.id && runs.some(run => run.run_id === requestedRun.id)) setRequestedRun(null);
  }, [requestedRun, runs]);
  const refreshChat = useCallback(async function load(): Promise<void> {
    if (inFlight.current) { again.current = true; return; }
    inFlight.current = true;
    try {
      const initial = newest.current === 0;
      const data = await call<GroupFeed>(`${path}?after=${newest.current}`);
      if (!mounted.current) return;
      setMessages(previous => mergeGroupMessages(previous, data.messages));
      newest.current = Math.max(newest.current, data.next_cursor);
      setViewer(data.viewer_account_id);
      if (initial) setOlder(data.has_more);
      setAccessLost(false); setLoaded(true); setError("");
    } catch (e) {
      if (mounted.current) {
        const message = e instanceof Error ? e.message : c.loadFailed;
        setError(message);
        if (message.includes("访问或管理权限") || /access|permission/i.test(message)) { setAccessLost(true); setMessages([]); newest.current = 0; }
      }
    } finally {
      inFlight.current = false;
      if (mounted.current && again.current) { again.current = false; void load(); }
    }
  }, [path]);
  useEffect(() => {
    mounted.current = true;
    void refreshChat();
    const timer = window.setInterval(() => { if (!document.hidden) void refreshChat(); }, syncMode === "live" ? 30000 : 2000);
    return () => { mounted.current = false; window.clearInterval(timer); };
  }, [refreshChat, syncMode]);
  useEffect(() => { if (syncRevision) void refreshChat(); }, [syncRevision, refreshChat]);
  useEffect(() => {
    if (sticky.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [messages]);
  async function send(e?: FormEvent) {
    e?.preventDefault();
    const content = text.trim();
    if (!content || sendInFlight.current || !viewer || accessLost || (mode === "execute" && !canExecute)) return;
    const organize = mode === "discuss" && mentionsReqflow(content);
    if (pending.current?.content !== content || pending.current?.mode !== mode) pending.current = { content, mode, key: crypto.randomUUID() };
    const key = pending.current.key;
    const localId = `pending:${key}`;
    const member = project.members.find(member => member.account_id === viewer);
    const optimistic: GroupMessage = { message_id: localId, seq: Number.MAX_SAFE_INTEGER, project_id: project.project_id,
      inbox_message_id: null, sender_id: viewer, sender_name: viewer, display_name: member?.display_name,
      kind: "user", content, source_channel: "reqflow", run_id: null, created_at: Date.now() / 1000,
      client_key: `${viewer}:${key}`, pending: true };
    sendInFlight.current = true;
    sticky.current = true;
    setSending(true); setError("");
    if (organize) setRequestedRun({ id: null });
    setMessages(previous => mergeGroupMessages(previous, [optimistic]));
    setText("");
    input.current?.focus();
    try {
      const result = await call<GroupPostResult>(path, "POST", { content, mode, idempotency_key: key });
      if (!mounted.current) return;
      pending.current = null;
      setMessages(previous => mergeGroupMessages(previous, [result.message]));
      if (result.run) setRequestedRun(["queued", "running"].includes(result.run.status) ? { id: result.run.run_id } : null);
      void onRefresh();
    } catch (e) {
      if (mounted.current) {
        if (organize) setRequestedRun(null);
        setMessages(previous => previous.filter(message => message.message_id !== localId));
        setText(previous => previous === "" ? content : previous);
        setError(e instanceof Error ? e.message : c.sendFailed);
      }
    } finally { sendInFlight.current = false; if (mounted.current) setSending(false); }
  }
  async function loadOlder() {
    if (!messages.length || paging) return;
    setPaging(true);
    try {
      const data = await call<GroupFeed>(`${path}?before=${messages[0].seq}`);
      if (!mounted.current) return;
      sticky.current = false;
      setMessages(previous => mergeGroupMessages(previous, data.messages)); setOlder(data.has_more);
    } catch (e) { if (mounted.current) setError(e instanceof Error ? e.message : c.historyFailed); }
    finally { if (mounted.current) setPaging(false); }
  }
  function keydown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); }
  }
  return <div className="project-group-shell">
    <section className="project-conversation" aria-label={c.headerTitle}>
      <header className="group-chat-header"><div><h2>{project.name}</h2>
        {syncMode === "polling" && <span className="group-sync" role="status" aria-label={c.syncAria}>{c.reconnecting}</span>}</div>
        <div className="project-actions"><button className="btn" onClick={onRuns}>{c.runsBtn}</button><button className="btn" onClick={onExecutions}>{c.executionsBtn}</button><button className="btn" onClick={onReview}>{c.approvalsBtn}</button></div></header>
      {error && <div className="project-alert" role="alert">{error}</div>}
      <div className="group-message-feed" ref={scroll} role="log" aria-label={c.messagesAria} aria-live="polite" aria-relevant="additions"
        onScroll={() => { const el = scroll.current; if (el) sticky.current = el.scrollHeight - el.scrollTop - el.clientHeight < 100; }}>
        {older && <button className="group-history btn" disabled={paging} onClick={() => void loadOlder()}>{paging ? c.loading : c.loadEarlier}</button>}
        {!loaded && !error && <p className="group-empty">{c.loadingMessages}</p>}
        {loaded && !messages.length && !accessLost && <div className="group-welcome"><span className="group-avatar bot">R</span><h3>{c.emptyReady}</h3></div>}
        {messages.map(message => message.kind === "system" ? <div className="group-system" key={message.message_id}>{projectText(message.content)}</div> :
          <article className={"group-message " + (message.kind === "assistant" ? "is-agent" : message.sender_id === viewer && message.source_channel === "reqflow" ? "is-self" : "")}
            key={message.message_id} data-message-id={message.message_id} aria-busy={!!message.pending}>
            <span className={"group-avatar " + (message.kind === "assistant" ? "bot" : "")}>{message.kind === "assistant" ? "R" : (message.display_name || message.sender_name).slice(0, 1).toUpperCase()}</span>
            <div className="group-message-main"><header><strong>{message.display_name || message.sender_name}</strong><time>{time(message.created_at)}</time></header>
              <div className="group-bubble">{message.kind === "assistant" ? <ProjectMarkdown text={message.content} /> : <p>{message.content}</p>}</div>
              {message.run_id && <button className="group-run-link" onClick={onRuns}>{c.viewProcess}</button>}
            </div>
          </article>)}
      </div>
      {working && <div className="group-working" role="status"><span />{c.analyzingBanner}</div>}
      {executing && <button type="button" className="group-working execution-progress" onClick={onExecutions}><span />{c.executingBanner}</button>}
      <form className="group-composer" onSubmit={e => void send(e)}>
        <textarea ref={input} aria-label={c.inputLabel} placeholder={c.inputPlaceholder} maxLength={16000} rows={3}
          value={text} disabled={accessLost} onChange={e => setText(e.target.value)} onKeyDown={keydown} />
        <footer><div className="group-compose-actions"><select aria-label={c.modeAria} value={mode} disabled={sending || accessLost} onChange={e => setMode(e.target.value as "discuss" | "execute")}>
          <option value="discuss">{c.modeOrganize}</option><option value="execute" disabled={!canExecute}>{c.modeExecute}</option></select>
          <button type="button" className={"btn " + (mentionsReqflow(text) ? "is-mentioned" : "")} disabled={accessLost || mode === "execute"}
          onClick={() => { if (!mentionsReqflow(text)) setText(value => "@ReqFlow " + value); input.current?.focus(); }}>@ReqFlow</button>
          </div><button className="btn primary" aria-busy={sending} disabled={!text.trim() || !viewer || sending || accessLost}>{mode === "execute" ? c.sendExecute : c.send}</button></footer>
      </form>
    </section>
    <div className="group-sidebar"><ProjectWorkspace project={project} onRefresh={onRefresh} /><GroupMembers project={project} onRefresh={onRefresh} /></div>
  </div>;
}
