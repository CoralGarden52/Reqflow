import { lazy, Suspense, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Dialog } from "../components/Dialog";
import { IconClose, IconClock } from "../icons";
import { DocumentNotifications } from "./DocumentNotifications";
import { DocumentSuggestions, type DocumentSuggestionItem } from "./DocumentSuggestions";
import { DocumentComments } from "./DocumentComments";
import { documentCall, documentPath, documentTime, type DocumentRevision, type DocumentSnapshot, type OnlineDocument } from "./document-api";
import type { DocumentEditorHandle, RelativeAnchor } from "./DocumentEditor";
import { getProjectStrings, useProjectStrings } from "./i18n";
import { useProjectAction, useCollaboration } from "./useCollaboration";
import { useYjsDocument, type DocumentSyncStatus } from "./useYjsDocument";

const DocumentEditor = lazy(() => import("./DocumentEditor"));
type SidePanel = "comments" | "suggestions" | "history" | "notifications" | null;

export function ProjectDocumentSession({ id, pageId, revision, onSelect, onRefresh }: {
  id: string; pageId: string; revision: number; onSelect: (id: string | null) => void; onRefresh: () => Promise<void>;
}) {
  const s = useProjectStrings();
  const remote = useCollaboration<OnlineDocument>(id, documentPath(pageId), revision);
  if (!remote.data) return <section className="document-loading" role="status">{remote.error ? <p className="project-error" role="alert">{remote.error}</p> : s.documentSession.openingDoc}</section>;
  return <LiveDocument key={`${id}:${pageId}`} id={id} pageId={pageId} data={remote.data} revision={revision} onSelect={onSelect} onRefresh={onRefresh} />;
}

function LiveDocument({ id, pageId, data, revision, onSelect, onRefresh }: {
  id: string; pageId: string; data: OnlineDocument; revision: number;
  onSelect: (id: string | null) => void; onRefresh: () => Promise<void>;
}) {
  const s = useProjectStrings();
  const ds = s.documentSession;
  const sync = useYjsDocument({ id, pageId, accountId: data.viewer_account_id, displayName: data.viewer_display_name,
    initialContent: data.content, canEdit: data.can_edit });
  const action = useProjectAction(async () => { await onRefresh(); });
  const editor = useRef<DocumentEditorHandle>(null);
  const [side, setSide] = useState<SidePanel>(null);
  const [historical, setHistorical] = useState<DocumentSnapshot | null>(null);
  const [quote, setQuote] = useState<(RelativeAnchor & { text: string; version: number }) | null>(null);
  const [title, setTitle] = useState(data.title);
  const [titleDirty, setTitleDirty] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [publicUrl, setPublicUrl] = useState("");
  const [publicLinkExists, setPublicLinkExists] = useState(false);
  const [acl, setAcl] = useState<{ members: AclMember[] } | null>(null);
  const [namedVersions, setNamedVersions] = useState<NamedVersion[]>([]);
  const [notice, setNotice] = useState("");
  const [globalError, setGlobalError] = useState("");
  const version = sync.version ?? data.version;
  const status = statusLabels(sync.status, sync.error);
  const activeTitle = historical?.title ?? title;

  useEffect(() => {
    if (!titleDirty) setTitle(data.title);
  }, [data.title, titleDirty]);

  useEffect(() => {
    if (sync.version !== null && sync.version !== data.version) void onRefresh();
  }, [data.version, onRefresh, sync.version]);

  async function saveTitle(nextTitle = title) {
    if (!titleDirty && nextTitle === title) return;
    const value = nextTitle.trim();
    if (!value) { setTitle(data.title); setTitleDirty(false); setGlobalError(ds.emptyTitleError); return; }
    if (value === data.title) { setTitleDirty(false); return; }
    await action.act(async () => {
      const query = new URLSearchParams({ title: value, version: String(version) });
      const updated = await documentCall<OnlineDocument>(id, pageId, `/title?${query}`, "PUT");
      setTitle(updated.title);
      setTitleDirty(false);
      sync.setVersion(updated.version);
    });
  }

  async function openSharing() {
    setSharing(true);
    if (!data.can_manage) return;
    await action.act(async () => {
      const [permissions, versions, publicLink] = await Promise.all([
        documentCall<{ members: AclMember[] }>(id, pageId, "/acl"),
        documentCall<{ versions: NamedVersion[] }>(id, pageId, "/named-versions"),
        documentCall<{ active: boolean }>(id, pageId, "/public-link"),
      ]);
      setAcl(permissions);
      setNamedVersions(versions.versions);
      setPublicLinkExists(publicLink.active);
    });
  }

  async function createPublicLink() {
    await action.act(async () => {
      const result = await documentCall<{ url_token: string }>(id, pageId, "/public-link", "POST", {});
      const link = new URL(`/shared/${encodeURIComponent(result.url_token)}`, window.location.origin);
      setPublicUrl(link.href);
      setPublicLinkExists(true);
      await navigator.clipboard.writeText(link.href);
      setNotice(ds.publicLinkCopied);
    });
  }

  async function revokePublicLink() {
    await action.act(async () => {
      await documentCall(id, pageId, "/public-link", "DELETE");
      setPublicUrl("");
      setPublicLinkExists(false);
      setNotice(ds.publicLinkRevoked);
    });
  }

  async function saveAcl() {
    if (!acl) return;
    await action.act(async () => {
      const updated = await documentCall<{ members: AclMember[] }>(id, pageId, "/acl", "PUT", {
        assignments: acl.members.filter(member => member.account_id && member.role === "member").map(member => ({
          member_id: member.member_id, access: member.access,
        })),
      });
      setAcl(updated);
      await onRefresh();
    });
  }

  async function createNamedVersion() {
    const name = window.prompt(ds.promptVersionName, ds.defaultVersionName);
    if (!name?.trim()) return;
    await action.act(async () => {
      await documentCall(id, pageId, "/named-versions", "POST", { name: name.trim() });
      const result = await documentCall<{ versions: NamedVersion[] }>(id, pageId, "/named-versions");
      setNamedVersions(result.versions);
    });
  }

  function exportMarkdown() {
    const markdown = `# ${activeTitle}\n\n${historical?.content ?? editor.current?.getMarkdown() ?? data.content}`;
    const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = `${activeTitle}.md`; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function previewRevision(item: DocumentRevision) {
    if (item.version === version) { setHistorical(null); return; }
    await action.act(async () => setHistorical(await documentCall<DocumentSnapshot>(id, pageId, `/revisions/${item.version}`)));
  }

  async function restoreRevision() {
    if (!historical) return;
    const restored = historical;
    editor.current?.replaceDocument(restored.content);
    setHistorical(null);
    setTitle(restored.title);
    setTitleDirty(false);
    setNotice(ds.restoringNotice(restored.version));
    await saveTitle(restored.title);
  }

  const onLocate = (anchor: RelativeAnchor, text: string) => editor.current?.locateAnchor(anchor, text) ?? false;
  const onAnchorExists = (anchor: RelativeAnchor, text: string) => editor.current?.hasAnchor(anchor, text) ?? false;
  const onApplySuggestion = (suggestion: DocumentSuggestionItem) => editor.current?.applySuggestion(
    { anchor_from: suggestion.anchor_from, anchor_to: suggestion.anchor_to }, suggestion.quote, suggestion.replacement,
  ) ?? false;

  return <section className="document-session" aria-label={ds.workspaceAria}>
    <header className="document-topbar"><div className="document-save-state" role="status" aria-live="polite" data-dirty={sync.status === "pending" || sync.status === "offline"}><span />{status}<small>{ds.versionLabel(version)}</small></div>
      <div className="document-topbar-actions">
        <button type="button" className="btn" aria-pressed={side === "comments"} onClick={() => setSide(side === "comments" ? null : "comments")}>{ds.commentsBtn}</button>
        <button type="button" className="btn" aria-pressed={side === "suggestions"} onClick={() => setSide(side === "suggestions" ? null : "suggestions")}>{ds.suggestionsBtn}</button>
        <button type="button" className="btn" aria-pressed={side === "notifications"} onClick={() => setSide(side === "notifications" ? null : "notifications")}>{ds.notificationsBtn}</button>
        <button type="button" className="btn" aria-pressed={side === "history"} onClick={() => setSide(side === "history" ? null : "history")}><IconClock />{ds.historyBtn}</button>
        <button type="button" className="btn" onClick={() => void openSharing()}>{ds.shareBtn}</button>
      </div></header>
    {(sync.error || action.error || globalError) && <p className="project-alert" role="alert">{globalError || sync.error || action.error}</p>}
    {notice && <p className="document-notice" role="status">{notice}</p>}
    {historical && <div className="document-history-banner"><span>{ds.previewingBanner(historical.version, version)}</span><button type="button" className="document-text-button" onClick={() => setHistorical(null)}>{ds.backToCurrentBtn}</button>
      <button type="button" className="btn" disabled={!data.can_edit || action.busy} onClick={() => void restoreRevision()}>{ds.restoreVersionBtn}</button></div>}
    {!data.can_edit && <p className="document-notice">{ds.permissionBannerPrefix}{data.can_suggest ? ds.permSuggest : data.can_comment ? ds.permComment : ds.permView}{ds.permissionBannerSuffix}</p>}
    <div className={`document-content-grid${side ? " has-panel" : ""}`}><article className="document-paper">
      <div className="document-title-area"><span className="document-kicker">{ds.kicker}</span>
        {historical ? <h2>{historical.title}</h2> : <input className="document-title-input" aria-label={ds.docTitleAria} maxLength={200} required readOnly={!data.can_edit} value={title} placeholder={ds.docTitleAria} onChange={event => { setTitle(event.target.value); setTitleDirty(true); }} onBlur={() => void saveTitle()} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); event.currentTarget.blur(); } }} />}
        <p className="document-byline">{ds.updatedByPrefix(data.updated_by_name, documentTime(data.updated_at, s.lang))}<span>{ds.access[data.member_access] ?? data.member_access}</span></p></div>
      {historical ? <div className="document-prose document-history-content"><ReactMarkdown remarkPlugins={[remarkGfm]}>{historical.content}</ReactMarkdown></div>
        : sync.room ? <Suspense fallback={<p className="document-loading">{ds.loadingEditor}</p>}><DocumentEditor ref={editor} id={id} pageId={pageId} ydoc={sync.room.doc} provider={sync.room.provider} user={sync.room.user}
          editable={data.can_edit} canComment={data.can_comment} canSuggest={data.can_suggest} onChange={sync.projectContent}
          onQuote={(text, anchor) => { setQuote({ ...anchor, text, version }); setSide("comments"); }}
          onSuggest={(text, anchor) => { setQuote({ ...anchor, text, version }); setSide("suggestions"); }} /></Suspense>
          : <div className="document-prose document-history-content"><ReactMarkdown remarkPlugins={[remarkGfm]}>{data.content}</ReactMarkdown></div>}
    </article>{side && <aside className="document-sidepanel"><button type="button" className="document-panel-close" aria-label={ds.closeSidebarAria} onClick={() => setSide(null)}><IconClose /></button>
      {side === "comments" ? <DocumentComments id={id} pageId={pageId} revision={revision} version={version} canComment={data.can_comment && !historical} quote={quote} onClearQuote={() => setQuote(null)} onLocate={onLocate} onAnchorExists={onAnchorExists} />
        : side === "suggestions" ? <DocumentSuggestions id={id} pageId={pageId} revision={revision} canSuggest={data.can_suggest && !historical} canEdit={data.can_edit && !historical}
          quote={quote} onClearQuote={() => setQuote(null)} onLocate={suggestion => onLocate(suggestion, suggestion.quote)} onApply={onApplySuggestion} />
          : side === "notifications" ? <DocumentNotifications id={id} pageId={pageId} revision={revision} onOpenPage={onSelect} />
            : <VersionHistory id={id} pageId={pageId} revision={revision} data={data} namedVersions={namedVersions} canName={data.can_edit && sync.status === "online"} onPreview={previewRevision} onCreateNamed={createNamedVersion} />}
    </aside>}</div>
    {sharing && <Dialog title={ds.shareTitle} onClose={() => setSharing(false)} busy={action.busy}><div className="document-share">
      <section className="document-public-share"><h3>{ds.publicLinkTitle}</h3>
        <button type="button" className="btn" disabled={!data.can_manage || action.busy} onClick={() => void createPublicLink()}>{ds.createCopyLinkBtn}</button>
        {publicUrl && <input aria-label={ds.publicLinkAria} readOnly value={publicUrl} onFocus={event => event.currentTarget.select()} />}
        {publicLinkExists && <button type="button" className="btn danger" disabled={!data.can_manage || action.busy} onClick={() => void revokePublicLink()}>{ds.revokeAllLinksBtn}</button>}
      </section>
      <label>{ds.defaultMemberAccessLabel}<select aria-label={ds.defaultMemberAccessAria} value={data.member_access} disabled={!data.can_manage || action.busy} onChange={event => void action.act(async () => {
        const updated = await documentCall<OnlineDocument>(id, pageId, "/access", "PUT", { member_access: event.target.value, version });
        sync.setVersion(updated.version); await onRefresh();
      })}>{Object.entries(ds.access).filter(([key]) => key !== "suggest" && key !== "inherit").map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
      {data.can_manage && <section className="document-acl"><h3>{ds.perMemberAccessTitle}</h3>{acl ? acl.members.filter(member => member.active && member.account_id && member.can_change).map(member => <label key={member.member_id}>
        <span>{member.display_name}{member.role !== "member" ? ` · ${s.maps.roles[member.role] ?? member.role}` : ""}</span>
        <select aria-label={ds.perMemberSelectAria(member.display_name)} value={member.access} onChange={event => setAcl(current => current && ({ members: current.members.map(item => item.member_id === member.member_id ? { ...item, access: event.target.value } : item) }))}>
          {Object.entries(ds.access).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>) : <p className="collab-meta">{ds.loadingAcl}</p>}
        <button type="button" className="btn" disabled={!acl || action.busy} onClick={() => void saveAcl()}>{ds.saveAclBtn}</button>
      </section>}
      <a className="btn" href={`/api/projects/${encodeURIComponent(id)}${documentPath(pageId)}/export`}>{ds.exportMarkdown}</a>
      {data.can_manage && <button type="button" className="btn danger" onClick={() => { setSharing(false); setDeleting(true); }}>{ds.deleteDocBtn}</button>}
      {action.error && <p className="project-error" role="alert">{action.error}</p>}
    </div></Dialog>}
    {deleting && <Dialog title={ds.deleteDocTitle} busy={action.busy} onClose={() => setDeleting(false)}><p>{ds.deleteDocWarning(data.title)}</p><div className="project-actions"><button type="button" className="btn" onClick={() => setDeleting(false)}>{s.common.cancel}</button><button type="button" className="btn danger" onClick={() => void action.act(async () => {
      await documentCall(id, pageId, `?version=${version}`, "DELETE"); setDeleting(false); onSelect(null);
    })}>{s.common.confirmDelete}</button></div>{action.error && <p className="project-error" role="alert">{action.error}</p>}</Dialog>}
  </section>;
}

interface AclMember {
  member_id: string; account_id: string | null; display_name: string; role: string; active: number; access: string; can_change: number;
}
interface NamedVersion { named_version_id: string; version: number; name: string; created_at: number; author_name: string }

function VersionHistory({ id, pageId, revision, data, namedVersions, canName, onPreview, onCreateNamed }: {
  id: string; pageId: string; revision: number; data: OnlineDocument; namedVersions: NamedVersion[]; canName: boolean;
  onPreview: (item: DocumentRevision) => void; onCreateNamed: () => Promise<void>;
}) {
  const s = useProjectStrings();
  const ds = s.documentSession;
  const { data: namedData, refresh } = useCollaboration<{ versions: NamedVersion[] }>(id, `${documentPath(pageId)}/named-versions`, revision);
  const versions = namedVersions.length ? namedVersions : namedData?.versions ?? [];
  return <section className="document-review" aria-label={ds.historyTitle}><header><h3>{ds.historyTitle}</h3></header>
    {data.can_edit && <button type="button" className="btn document-name-version" disabled={!canName} onClick={() => void (async () => { await onCreateNamed(); await refresh(); })()}>{ds.nameCurrentVersionBtn}</button>}
    {versions.length > 0 && <div className="document-named-versions"><h4>{ds.namedVersionsTitle}</h4>{versions.map(item => <button type="button" key={item.named_version_id} onClick={() => {
      const snapshot = data.revisions.find(revisionItem => revisionItem.version === item.version);
      if (snapshot) onPreview(snapshot);
    }}><strong>{item.name}</strong><span>{ds.namedVersionMeta(item.version, item.author_name)}</span></button>)}</div>}
    <div className="document-revisions">{data.revisions.map(item => <button type="button" key={item.version} aria-pressed={item.version === data.version} onClick={() => onPreview(item)}>
      <strong>{item.version === data.version ? ds.revisionCurrentLabel(item.version) : ds.versionLabel(item.version)}</strong><span>{item.updated_by_name}</span><time>{documentTime(item.created_at, s.lang)}</time>
    </button>)}</div>
  </section>;
}

function statusLabels(status: DocumentSyncStatus, error: string) {
  const l = getProjectStrings().documentSession.statusLabels;
  if (status === "offline") return (error ? l.offline : l.pending).text;
  return (l[status] ?? l.error).text;
}
