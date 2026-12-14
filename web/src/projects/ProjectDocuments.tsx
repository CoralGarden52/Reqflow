import { lazy, Suspense, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { useSearchParams } from "react-router";
import { Dialog } from "../components/Dialog";
import { IconBook, IconPlus, IconSearch } from "../icons";
import { projectCall } from "./collaboration-api";
import { documentCall, documentTime, type DocumentSummary, type OnlineDocument } from "./document-api";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";
import "./documents.css";

const ProjectDocumentFiles = lazy(() => import("./ProjectDocumentFiles"));
const ProjectDocumentSession = lazy(() => import("./ProjectDocumentSession").then(module => ({ default: module.ProjectDocumentSession })));

export default function ProjectDocuments({ id, revision }: { id: string; revision: number }) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ pages: DocumentSummary[] }>(id, "/document-pages", revision);
  const action = useProjectAction(refresh);
  const [params, setParams] = useSearchParams();
  const [view, setView] = useState<"pages" | "files">("pages");
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const [dragged, setDragged] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const pages = data?.pages ?? [];
  const visible = pages.filter(page => page.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const activeId = params.get("doc") ?? pages[0]?.page_id;
  function select(pageId: string | null) {
    setParams(previous => { const next = new URLSearchParams(previous); if (pageId) next.set("doc", pageId); else next.delete("doc"); return next; }, { replace: true });
  }
  function descendants(pageId: string) {
    const result = new Set<string>();
    const pending = [pageId];
    while (pending.length) {
      const parent = pending.pop()!;
      for (const child of pages) if (child.parent_page_id === parent && !result.has(child.page_id)) {
        result.add(child.page_id); pending.push(child.page_id);
      }
    }
    return result;
  }
  function moveDocument(sourceId: string, parentId: string | null) {
    if (parentId && (parentId === sourceId || descendants(sourceId).has(parentId))) return;
    void action.act(async () => { await documentCall(id, sourceId, "/move", "POST", { parent_page_id: parentId }); setDragged(null); setDropTarget(null); });
  }
  function renderPage(page: DocumentSummary, depth: number): ReactNode {
    const childPages = pages.filter(item => item.parent_page_id === page.page_id);
    const excluded = descendants(page.page_id);
    return <div key={page.page_id} className={`document-tree-entry${dropTarget === page.page_id ? " drop-target" : ""}`} style={{ "--tree-depth": depth } as CSSProperties}
      onDragOver={event => { if (dragged) { event.preventDefault(); setDropTarget(page.page_id); } }}
      onDrop={event => { event.preventDefault(); event.stopPropagation(); const source = event.dataTransfer.getData("text/plain") || dragged; if (source) moveDocument(source, page.page_id); }}>
      <div className="document-tree-row"><button type="button" draggable={page.can_manage} className={page.page_id === activeId ? "active" : ""} aria-current={page.page_id === activeId ? "page" : undefined}
        onDragStart={event => { setDragged(page.page_id); event.dataTransfer.setData("text/plain", page.page_id); event.dataTransfer.effectAllowed = "move"; }}
        onDragEnd={() => { setDragged(null); setDropTarget(null); }} onClick={() => select(page.page_id)}>
        <IconBook /><div><strong>{page.title}</strong><span>{documentTime(page.updated_at, s.lang)}{page.open_comments > 0 ? ` · ${s.documents.commentsCount(page.open_comments)}` : ""}</span></div>
      </button>
      {page.can_manage && <select aria-label={s.documents.moveAria(page.title)} value="" onChange={event => moveDocument(page.page_id, event.target.value === "__root__" ? null : event.target.value || null)}><option value="">{s.documents.moveOption}</option><option value="__root__">{s.documents.rootOption}</option>
        {pages.filter(item => item.page_id !== page.page_id && !excluded.has(item.page_id)).map(item => <option value={item.page_id} key={item.page_id}>{item.title}</option>)}
      </select>}</div>
      {childPages.map(child => renderPage(child, depth + 1))}
    </div>;
  }
  return <section className="document-hub"><header className="document-hub-header"><div><h2>{s.documents.hubTitle}</h2></div>
    <button type="button" className="btn primary" onClick={() => { setTitle(""); setCreating(true); }}><IconPlus />{s.documents.newDocBtn}</button></header>
    <nav className="document-view-tabs" aria-label={s.documents.docTypesAria}><button type="button" aria-pressed={view === "pages"} onClick={() => setView("pages")}>{s.documents.onlineDocsTab}{data && <span>{pages.length}</span>}</button>
      <button type="button" aria-pressed={view === "files"} onClick={() => setView("files")}>{s.documents.uploadedFilesTab}</button></nav>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}
    {view === "files" ? <Suspense fallback={<p>{s.documents.loadingFiles}</p>}><ProjectDocumentFiles id={id} revision={revision} /></Suspense>
      : <div className="document-layout"><aside className="document-library"><label className="document-search"><IconSearch /><input aria-label={s.documents.searchAria} placeholder={s.documents.searchPlaceholder} value={search} onChange={event => setSearch(event.target.value)} /></label>
        <div className="document-list-heading"><span>{s.documents.hubTitle}</span><span>{visible.length}</span></div>
        {!data && !error && <p className="collab-meta">{s.documents.loadingDocs}</p>}
        {data && !visible.length && <p className="document-list-empty">{search ? s.documents.noMatchingDocs : s.documents.noOnlineDocs}</p>}
        <nav className={`document-page-list${dragged ? " is-dragging" : ""}`} aria-label={s.documents.treeAria}
          onDragOver={event => { if (dragged) { event.preventDefault(); setDropTarget("root"); } }}
          onDrop={event => { event.preventDefault(); if (dropTarget === "root") moveDocument(event.dataTransfer.getData("text/plain") || dragged!, null); }}>
          {search ? visible.map(page => renderPage(page, 0)) : pages.filter(page => !page.parent_page_id || !pages.some(candidate => candidate.page_id === page.parent_page_id)).map(page => renderPage(page, 0))}
          {dragged && <div className={`document-tree-root-drop${dropTarget === "root" ? " active" : ""}`} onDragOver={event => { event.preventDefault(); setDropTarget("root"); }} onDrop={event => { event.preventDefault(); event.stopPropagation(); moveDocument(event.dataTransfer.getData("text/plain") || dragged, null); }}>{s.documents.moveToRoot}</div>}
        </nav>
      </aside>{activeId ? <Suspense fallback={<p className="document-loading">{s.documents.openingDoc}</p>}><ProjectDocumentSession key={`${id}:${activeId}`} id={id} pageId={activeId} revision={revision} onSelect={select} onRefresh={refresh} /></Suspense>
        : <div className="document-welcome"><span className="document-welcome-icon"><IconBook /></span><h3>{s.documents.welcomeTitle}</h3><button type="button" className="btn primary" onClick={() => { setTitle(""); setCreating(true); }}><IconPlus />{s.documents.createFirstBtn}</button></div>}
      </div>}
    {creating && <Dialog title={s.documents.createModalTitle} busy={action.busy} onClose={() => setCreating(false)}><form className="project-form" onSubmit={event => { event.preventDefault(); void action.act(async () => {
      const created = await projectCall<OnlineDocument>(id, "/document-pages", "POST", { title, content: "" });
      setCreating(false); setView("pages"); select(created.page_id);
    }); }}><label>{s.documents.docTitleLabel}<input aria-label={s.documents.docTitleAria} required maxLength={200} autoFocus placeholder={s.documents.docTitlePlaceholder} value={title} onChange={event => setTitle(event.target.value)} /></label>
      {action.error && <p className="project-error" role="alert">{action.error}</p>}<button className="btn primary" disabled={action.busy || !title.trim()}>{s.documents.createDocBtn}</button></form></Dialog>}
  </section>;
}
