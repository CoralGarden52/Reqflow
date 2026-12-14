import { lazy, Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Dialog } from "../components/Dialog";
import { IconBook, IconPlus } from "../icons";
import { remarkProjectWiki } from "../lib/project-wiki.mjs";
import { projectCall, type WikiData, type WikiEdge, type WikiPage } from "./collaboration-api";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";
import { WikiMaintenance, WikiQueries, WikiRules } from "./WikiKnowledgePanels";

const WikiGraph = lazy(() => import("./WikiGraph"));
interface Draft { page_id?: string; title: string; content: string; source_refs: string[]; page_type: string; tags: string[]; version?: number }
interface SourceView { title: string; output: string; path?: string; offset: number }

export default function ProjectWiki({ id, revision }: { id: string; revision: number }) {
  const s = useProjectStrings();
  const w = s.wiki;
  const { data, error, refresh } = useCollaboration<WikiData>(id, "/wiki", revision);
  const action = useProjectAction(refresh);
  const [view, setView] = useState<"graph" | "pages" | "overview" | "query" | "maintenance" | "rules">("graph");
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [historical, setHistorical] = useState<WikiPage | null>(null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [deleting, setDeleting] = useState<WikiPage | null>(null);
  const [readError, setReadError] = useState("");
  const [source, setSource] = useState<SourceView | null>(null);
  const [relation, setRelation] = useState<WikiEdge | null>(null);
  const [trace, setTrace] = useState<{ steps: string[]; summary?: string } | null>(null);
  const [search, setSearch] = useState("");
  const generation = useRef(0);
  const pages = data?.pages ?? [];
  const manualUpdates = data?.reviews.filter(review => review.kind === "manual_update" && review.status === "open"
    && pages.some(page => page.origin === "manual" && review.page_keys.includes(page.topic_key))) ?? [];
  const wikiLinks = useMemo(() => remarkProjectWiki(pages), [pages]);
  const activeId = pages.some(p => p.page_id === selected) ? selected! : (view === "graph" ? undefined : pages[0]?.page_id);
  const selectedVersion = pages.find(p => p.page_id === activeId)?.version;
  const latest = data?.jobs[0];
  const compiling = data?.jobs.some(job => job.status === "pending" || job.status === "running");
  useEffect(() => {
    const request = ++generation.current;
    setHistorical(null); setPage(null); setReadError("");
    if (activeId) void projectCall<WikiPage>(id, `/wiki/pages/${activeId}`).then(value => {
      if (request === generation.current) setPage(value);
    }).catch(e => { if (request === generation.current) setReadError(e.message); });
    return () => { generation.current += 1; };
  }, [id, activeId, selectedVersion]);
  function openPage(pageId: string) { setHistorical(null); setSelected(pageId); }
  async function readSource(item: { title: string; path: string }, offset = 0) {
    const result = await projectCall<{ output: string }>(id, `/library/query?action=read&path=${encodeURIComponent(item.path)}&offset=${offset}&limit=200`);
    setSource({ title: item.title, output: result.output, path: item.path, offset });
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    void action.act(async () => {
      const value = await projectCall<WikiPage>(id, editing.page_id ? `/wiki/pages/${editing.page_id}` : "/wiki/pages", editing.page_id ? "PUT" : "POST",
        { title: editing.title, content: editing.content, source_refs: editing.source_refs, page_type: editing.page_type, tags: editing.tags, version: editing.version });
      setEditing(null); setSelected(value.page_id); setPage(value); setView("pages");
    });
  }
  const displayed = historical ?? page;
  const reader = <article className="wiki-article">{displayed ? <><header className="collab-toolbar"><div><span className="project-badge">{w.types[page?.page_type ?? "topic"] ?? page?.page_type}</span><h2>{displayed.title}</h2></div>
    <div className="project-actions"><select aria-label={w.historySelectAria} value={displayed.version} onChange={e => {
      const version = Number(e.target.value);
      if (version === page?.version) { setHistorical(null); return; }
      void action.act(async () => setHistorical(await projectCall<WikiPage>(id, `/wiki/pages/${activeId}/revisions/${version}`)));
    }}>{page?.revisions?.map(v => <option key={v.version} value={v.version}>{w.version(v.version)}</option>)}</select>
      {!historical && page?.content && <><button className="btn" onClick={() => setEditing({ page_id: page.page_id, title: page.title, content: page.content!, source_refs: page.source_refs, page_type: page.page_type, tags: page.tags, version: page.version })}>{s.common.edit}</button><button className="btn" disabled={action.busy} onClick={() => setDeleting(page)}>{s.common.delete}</button></>}{view === "graph" && <button className="btn" onClick={() => setSelected(null)}>{s.common.collapse}</button>}</div></header>
    <div className="wiki-body"><ReactMarkdown remarkPlugins={[remarkGfm, wikiLinks]} components={{ a: ({ href, children }) => {
      const target = href?.startsWith("#wiki/") ? pages.find(p => p.topic_key === href.slice(6)) : null;
      return <a href={href} onClick={target ? event => { event.preventDefault(); openPage(target.page_id); } : undefined}>{children}</a>;
    } }}>{displayed.content}</ReactMarkdown></div>
    {displayed.source_refs.length > 0 && <section className="wiki-sources"><h3>{w.sourcesTitle}</h3>{displayed.source_refs.map((ref, index) => {
      const item = data?.sources.find(item => item.ref === ref);
      return item ? <button key={ref} className="btn" onClick={() => void action.act(() => readSource(item))}>{item.title}</button> : <span className="project-badge" key={ref}>{w.historicalSourceNumbered(index + 1)}</span>;
    })}</section>}
    {!historical && page?.backlinks && page.backlinks.length > 0 && <section className="wiki-sources"><h3>{w.backlinksTitle}</h3>{page.backlinks.map(edge => { const from = pages.find(p => p.page_id === edge.source); return from ? <button className="btn" key={edge.id} onClick={() => openPage(from.page_id)}>{from.title}</button> : null; })}</section>}
    {!historical && page?.related && page.related.length > 0 && <section className="wiki-sources"><h3>{w.relatedTitle}</h3>{page.related.map(item => <button className="btn" key={item.page_id} onClick={() => openPage(item.page_id)}>{item.title}</button>)}</section>}
  </> : <p>{activeId ? w.loadingWiki : w.selectNodeHint}</p>}</article>;
  return <section className="collab-suite"><div className="collab-toolbar"><h2><IconBook />{w.hubTitle}</h2><div className="project-actions">
    <button className="btn" disabled={action.busy || compiling} onClick={() => void action.act(() => projectCall(id, "/wiki/compile", "POST", {}))}>{compiling ? w.ingestingBtn : w.refreshWikiBtn}</button>
    <button className="btn primary" onClick={() => setEditing({ title: "", content: "", source_refs: [], page_type: "topic", tags: [] })}><IconPlus />{w.newWikiBtn}</button></div></div>
    <nav className="knowledge-tabs" aria-label={w.viewsAria}>{w.views.map(([key, label]) => <button key={key} className={view === key ? "active" : ""} aria-current={view === key ? "page" : undefined} onClick={() => setView(key as typeof view)}>{label}{key === "maintenance" && manualUpdates.length > 0 ? <span>{manualUpdates.length}</span> : null}</button>)}</nav>
    {(error || action.error || readError) && <p className="project-alert" role="alert">{error || action.error || readError}</p>}
    {latest && <div className={`wiki-job status-${latest.status}`} role="status"><span>{w.jobStates[latest.status] ?? latest.status}</span>{latest.error && <p className="project-error">{latest.error}</p>}
      <button className="collab-text-button" onClick={() => void action.act(async () => {
        const job = await projectCall<{ tools: { type: string; tool_name?: string }[]; analysis: string | null }>(id, `/wiki/jobs/${latest.job_id}`);
        setTrace({ steps: job.tools.filter(item => item.type === "tool.started").map(item => item.tool_name ? w.toolNames[item.tool_name] ?? item.tool_name : w.toolFallback), summary: job.analysis ? JSON.parse(job.analysis).summary : undefined });
      })}>{w.ingestRunsBtn}</button></div>}
    {data && view === "graph" && <div className={`knowledge-workspace${activeId ? " has-detail" : ""}`}><Suspense fallback={<p>{w.loadingGraph}</p>}><WikiGraph graph={data.graph} selected={activeId ?? null} onNode={node => {
      if (node.key) openPage(node.id); else if (node.path) void action.act(() => readSource({ title: node.title, path: node.path! }));
    }} onEdge={setRelation} /></Suspense>{activeId ? reader : null}</div>}
    {view === "pages" && (!pages.length ? <div className="collab-empty"><IconBook /><h3>{w.emptyTitle}</h3></div> : <div className="wiki-layout"><aside className="wiki-navigation"><input aria-label={w.filterPagesAria} placeholder={w.findKnowledgePlaceholder} value={search} onChange={e => setSearch(e.target.value)} />
      {Object.entries(w.types).map(([type, label]) => { const items = pages.filter(p => p.page_type === type && p.title.toLocaleLowerCase().includes(search.toLocaleLowerCase())); return items.length ? <section key={type}><h3>{label}</h3>{items.map(item => <button key={item.page_id} className={item.page_id === activeId ? "active" : ""} aria-current={item.page_id === activeId ? "page" : undefined} onClick={() => openPage(item.page_id)}><span>{item.title}</span></button>)}</section> : null; })}</aside>{reader}</div>)}
    {data && view === "overview" && <article className="collab-panel"><h3>{w.overviewTitle}</h3><div className="wiki-body"><ReactMarkdown remarkPlugins={[remarkGfm, wikiLinks]} components={{ a: ({ href, children }) => {
      const target = href?.startsWith("#wiki/") ? pages.find(p => p.topic_key === href.slice(6)) : null;
      return <a href={href} onClick={target ? event => { event.preventDefault(); openPage(target.page_id); setView("pages"); } : undefined}>{children}</a>;
    } }}>{data.settings.overview || w.overviewEmpty}</ReactMarkdown></div></article>}
    {data && view === "query" && <WikiQueries id={id} data={data} refresh={refresh} onCitation={(title, output) => setSource({ title, output, offset: 0 })} />}
    {data && view === "maintenance" && <WikiMaintenance id={id} data={data} refresh={refresh} onPage={pageId => { openPage(pageId); setView("pages"); }} />}
    {data && view === "rules" && <WikiRules key={data.settings.version} id={id} data={data} refresh={refresh} />}
    {source && <Dialog title={source.title} onClose={() => setSource(null)} wide><pre className="library-output">{source.output}</pre>{source.path && <div className="project-actions"><button className="btn" disabled={action.busy || source.offset === 0} onClick={() => void action.act(() => readSource({ title: source.title, path: source.path! }, Math.max(0, source.offset - 200)))}>{s.common.prevPage}</button><button className="btn" disabled={action.busy} onClick={() => void action.act(() => readSource({ title: source.title, path: source.path! }, source.offset + 200))}>{s.common.nextPage}</button></div>}</Dialog>}
    {relation && <Dialog title={w.relationsTitle} onClose={() => setRelation(null)}><p>{relation.description}</p>{relation.stale && <p className="project-notice">{w.staleNeedsReview}</p>}<div className="wiki-sources">{relation.source_refs.map(ref => { const item = data?.sources.find(s => s.ref === ref); return item ? <button className="btn" key={ref} onClick={() => { setRelation(null); void action.act(() => readSource(item)); }}>{item.title}</button> : <span key={ref}>{w.historicalSourceChangedBadge}</span>; })}</div></Dialog>}
    {trace && <Dialog title={w.ingestHistoryDialogTitle} onClose={() => setTrace(null)} wide>{trace.summary && <div className="wiki-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{trace.summary}</ReactMarkdown></div>}<div className="project-actions">{trace.steps.map((item, index) => <span className="project-badge" key={index}>{index + 1}. {item}</span>)}</div></Dialog>}
    {deleting && <Dialog title={w.deleteDialogTitle} busy={action.busy} onClose={() => setDeleting(null)}><p>{w.deleteConfirm(deleting.title)}</p><div className="project-actions"><button className="btn" disabled={action.busy} onClick={() => setDeleting(null)}>{s.common.cancel}</button><button className="btn primary" disabled={action.busy} onClick={() => void action.act(async () => {
      await projectCall(id, `/wiki/pages/${deleting.page_id}?version=${deleting.version}`, "DELETE");
      setDeleting(null); setSelected(null); setPage(null); setHistorical(null);
    })}>{w.deleteBtn}</button></div>{action.error && <p className="project-error" role="alert">{action.error}</p>}</Dialog>}
    {editing && <Dialog title={editing.page_id ? w.editPageTitle : w.newPageTitle} busy={action.busy} onClose={() => setEditing(null)} wide><form className="project-form" onSubmit={save}>
      <label>{w.pageTitleLabel}<input aria-label={w.wikiTitleAria} required autoFocus maxLength={200} value={editing.title} onChange={e => setEditing({ ...editing, title: e.target.value })} /></label>
      <label>{w.pageTypeLabel}<select aria-label={w.pageTypeAria} value={editing.page_type} onChange={e => setEditing({ ...editing, page_type: e.target.value })}>{Object.entries(w.types).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>{w.pageBodyLabel}<textarea aria-label={w.wikiBodyAria} required rows={15} maxLength={60000} value={editing.content} onChange={e => setEditing({ ...editing, content: e.target.value })} /></label>
      {action.error && <p className="project-error" role="alert">{action.error}</p>}<button className="btn primary" disabled={action.busy}>{w.savePageBtn}</button></form></Dialog>}
  </section>;
}
