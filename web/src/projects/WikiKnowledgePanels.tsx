import { useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { projectCall, type WikiData, type WikiQuery, type WikiSettings } from "./collaboration-api";
import { useProjectStrings } from "./i18n";
import { useProjectAction } from "./useCollaboration";

interface Props { id: string; data: WikiData; refresh: () => Promise<void> }

export function WikiQueries({ id, data, refresh, onCitation }: Props & { onCitation: (title: string, text: string) => void }) {
  const s = useProjectStrings();
  const action = useProjectAction(refresh);
  const [question, setQuestion] = useState("");
  const [sourcesOnly, setSourcesOnly] = useState(false);
  async function ask(event: FormEvent) {
    event.preventDefault();
    if (await action.act(() => projectCall<WikiQuery>(id, "/wiki/query", "POST", { question, sources_only: sourcesOnly }))) setQuestion("");
  }
  return <div className="knowledge-query"><form onSubmit={ask} className="knowledge-ask">
    <textarea aria-label={s.wiki.queryAria} placeholder={s.wiki.queryPlaceholder} required maxLength={4000} rows={3} value={question} onChange={e => setQuestion(e.target.value)} />
    <div className="collab-toolbar"><label><input type="checkbox" checked={sourcesOnly} onChange={e => setSourcesOnly(e.target.checked)} />{s.wiki.sourcesOnlyLabel}</label><button className="btn primary" disabled={action.busy}>{action.busy ? s.wiki.queryingBtn : s.wiki.askBtn}</button></div>
    {action.error && <p role="alert" className="project-error">{action.error}</p>}
  </form>{data.queries.length === 0 && <div className="collab-empty">{s.wiki.queryEmpty}</div>}
    {data.queries.map(query => <article key={query.query_id} className="collab-panel knowledge-query-result"><h3>{query.question}</h3>
      {query.answer ? <><div className="wiki-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{query.answer}</ReactMarkdown></div>
        <div className="wiki-sources">{query.citations.map((citation, index) => <button className="btn" key={citation.ref} onClick={() => onCitation(citation.title, citation.excerpt)}>[{index + 1}] {citation.title}</button>)}</div></>
        : <p className={query.status === "failed" ? "project-error" : "collab-meta"}>{query.error ?? (query.status === "pending" ? s.wiki.queryWaiting : s.wiki.queryRunning)}</p>}
    </article>)}</div>;
}

export function WikiMaintenance({ id, data, refresh, onPage }: Props & { onPage: (id: string) => void }) {
  const s = useProjectStrings();
  const action = useProjectAction(refresh);
  const [comments, setComments] = useState<Record<string, string>>({});
  const [showClosed, setShowClosed] = useState(false);
  const reviews = data.reviews.filter(review => review.kind === "manual_update" && (showClosed || review.status === "open")
    && data.pages.some(page => page.origin === "manual" && review.page_keys.includes(page.topic_key)));
  const maintaining = data.jobs.some(job => job.status === "pending" || job.status === "running");
  return <div className="knowledge-maintenance"><div className="collab-toolbar"><h3>{s.wiki.maintenanceTitle}</h3><div className="project-actions"><label><input type="checkbox" checked={showClosed} onChange={e => setShowClosed(e.target.checked)} />{s.wiki.showClosedLabel}</label><button className="btn" disabled={action.busy || maintaining} onClick={() => void action.act(() => projectCall(id, "/wiki/lint", "POST", {}))}>{maintaining ? s.wiki.checkingBtn : s.wiki.checkKnowledgeBtn}</button></div></div>
    {action.error && <p role="alert" className="project-error">{action.error}</p>}
    {!reviews.length && <p className="collab-meta">{s.wiki.noReviews}</p>}
    {reviews.map(review => <article className="collab-panel" key={review.review_id}><h3>{review.title}</h3><div className="wiki-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{review.detail}</ReactMarkdown></div>
      <div className="project-actions">{review.page_keys.map(key => { const page = data.pages.find(p => p.topic_key === key); return page ? <button key={key} className="btn" onClick={() => onPage(page.page_id)}>{page.title}</button> : null; })}</div>
      {review.source_refs.length > 0 && <p className="collab-meta">{s.wiki.basisPrefix}{review.source_refs.map(ref => data.sources.find(source => source.ref === ref)?.title ?? s.wiki.historicalSource).join(s.wiki.basisJoiner)}</p>}
      {review.status === "open" ? <form onSubmit={event => { event.preventDefault(); void action.act(() => projectCall(id, `/wiki/reviews/${review.review_id}`, "POST", { status: "resolved", comment: comments[review.review_id] })); }}>
        <label>{s.wiki.resolutionNoteLabel}<textarea aria-label={s.wiki.resolutionNoteAria(review.title)} required maxLength={4000} rows={2} value={comments[review.review_id] ?? ""} onChange={e => setComments({ ...comments, [review.review_id]: e.target.value })} /></label>
        <div className="project-actions"><button className="btn primary" disabled={action.busy}>{s.wiki.markResolvedBtn}</button><button type="button" className="btn" disabled={action.busy || !comments[review.review_id]?.trim()} onClick={() => void action.act(() => projectCall(id, `/wiki/reviews/${review.review_id}`, "POST", { status: "dismissed", comment: comments[review.review_id] }))}>{s.common.dismiss}</button></div>
      </form> : <p>{review.status === "resolved" ? s.wiki.resolvedTag : s.wiki.dismissedTag} · {review.comment}</p>}
    </article>)}
    <h3>{s.wiki.lintTitle}</h3>{data.issues.length === 0 ? <div className="collab-empty">{s.wiki.noLintIssues}</div> : <div className="knowledge-lint">{data.issues.map((issue, index) => <button key={`${issue.page_id}:${issue.kind}:${index}`} onClick={() => onPage(issue.page_id)}><span className="project-badge">{s.wiki.issueTypes[issue.kind] ?? issue.kind}</span><strong>{issue.title}</strong><span>{issue.detail}</span></button>)}</div>}
  </div>;
}

export function WikiRules({ id, data, refresh }: Props) {
  const s = useProjectStrings();
  const action = useProjectAction(refresh);
  const [draft, setDraft] = useState<WikiSettings>(data.settings);
  return <form className="project-form knowledge-rules" onSubmit={event => { event.preventDefault(); void action.act(async () => setDraft(await projectCall<WikiSettings>(id, "/wiki/settings", "PUT", { purpose: draft.purpose, schema: draft.schema, version: draft.version }))); }}>
    <label>{s.wiki.purposeLabel}<textarea aria-label={s.wiki.purposeAria} rows={5} maxLength={12000} value={draft.purpose} onChange={e => setDraft({ ...draft, purpose: e.target.value })} /></label>
    <label>{s.wiki.schemaLabel}<textarea aria-label={s.wiki.schemaAria} rows={12} required maxLength={12000} value={draft.schema} onChange={e => setDraft({ ...draft, schema: e.target.value })} /></label>
    {action.error && <p className="project-error" role="alert">{action.error}</p>}<button className="btn primary" disabled={action.busy}>{s.wiki.saveRulesBtn}</button>
  </form>;
}
