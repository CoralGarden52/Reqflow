import { useRef, useState } from "react";
import { IconPlus, IconSearch } from "../icons";
import { projectCall, uploadProjectDocument, type ProjectDocument } from "./collaboration-api";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

const fileSize = (bytes: number) => bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

export default function ProjectDocumentFiles({ id, revision }: { id: string; revision: number }) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ documents: ProjectDocument[]; formats: string[]; max_size_mb: number }>(id, "/documents", revision);
  const action = useProjectAction(refresh);
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [output, setOutput] = useState("");
  const [selected, setSelected] = useState<ProjectDocument | null>(null);
  const [offset, setOffset] = useState(0);
  const [uploading, setUploading] = useState("");
  async function read(document: ProjectDocument, line = 0) {
    await action.act(async () => {
      const result = await projectCall<{ output: string }>(id, `/library/query?action=read&path=${encodeURIComponent(`raw/sources/${document.document_id}.extracted.md`)}&offset=${line}&limit=150`);
      setSelected(document); setOffset(line); setOutput(result.output);
    });
  }
  return <section className="collab-suite"><div className="collab-toolbar"><div><h2>{s.documentFiles.title}</h2><span className="collab-meta">{data ? s.documentFiles.formatsHint(data.max_size_mb) : ""}</span></div>
    <button className="btn primary" disabled={action.busy} onClick={() => input.current?.click()}><IconPlus />{uploading || s.documentFiles.uploadBtn}</button>
    <input type="file" hidden ref={input} multiple accept={data?.formats.join(",")} aria-label={s.documentFiles.uploadAria} onChange={e => {
      const files = Array.from(e.target.files ?? []); e.target.value = "";
      if (!files.length) return;
      void action.act(async () => {
        const failures = [];
        for (const [index, file] of files.entries()) {
          setUploading(s.documentFiles.uploadProgress(index + 1, files.length));
          try { await uploadProjectDocument(id, file); }
          catch (error) { failures.push(s.documentFiles.uploadFileError(file.name, error instanceof Error ? error.message : s.documentFiles.uploadFailed)); }
        }
        setUploading(""); await refresh();
        if (failures.length) throw new Error(failures.join(s.documentFiles.failureJoiner));
      });
    }} /></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}
    <form className="project-search" onSubmit={e => { e.preventDefault(); void action.act(async () => {
      const result = await projectCall<{ output: string }>(id, `/library/query?action=grep&q=${encodeURIComponent(query)}`);
      setSelected(null); setOutput(result.output);
    }); }}><label className="work-search"><IconSearch /><input required aria-label={s.documentFiles.searchAria} placeholder={s.documentFiles.searchPlaceholder} value={query} onChange={e => setQuery(e.target.value)} /></label><button className="btn" disabled={action.busy}>{s.documentFiles.fullTextSearchBtn}</button>
      <button type="button" className="btn" disabled={action.busy} onClick={() => void action.act(async () => {
        const result = await projectCall<{ output: string }>(id, "/library/query?action=glob&q=**%2F*.md"); setSelected(null); setOutput(result.output);
      })}>{s.documentFiles.browseFilesBtn}</button></form>
    {data?.documents.length === 0 && <p className="collab-empty">{s.documentFiles.emptyFiles}</p>}
    <div className="collab-documents">{data?.documents.map(document => <article className="collab-document" key={document.document_id}>
      <span className="document-format">{document.extension.slice(1).toUpperCase()}</span><div><strong>{document.name}</strong><p>{fileSize(document.size)} <span className={`project-badge status-${document.status}`}>{s.documentFiles.states[document.status] ?? document.status}</span></p>
        {document.error && <p className="project-error">{document.error}</p>}</div><div className="project-actions">
        {document.status === "ready" && <button className="btn" onClick={() => void read(document)}>{s.documentFiles.readBtn}</button>}
        {document.status === "failed" && <button className="btn" disabled={action.busy} onClick={() => void action.act(() => projectCall(id, `/documents/${document.document_id}/retry`, "POST", {}))}>{s.documentFiles.retryParseBtn}</button>}
        <a className="btn" href={`/api/projects/${id}/documents/${document.document_id}/download`}>{s.documentFiles.downloadBtn}</a>
        <button className="btn danger" disabled={action.busy} onClick={() => { if (!window.confirm(s.documentFiles.deleteConfirm(document.name))) return;
          void action.act(async () => { await projectCall(id, `/documents/${document.document_id}`, "DELETE"); if (selected?.document_id === document.document_id) { setSelected(null); setOutput(""); } }); }}>{s.common.delete}</button></div></article>)}</div>
    {output && <section className="collab-panel"><div className="collab-toolbar"><h3>{selected?.name ?? s.documentFiles.searchResultsTitle}</h3><button className="btn" onClick={() => { setSelected(null); setOutput(""); }}>{s.documentFiles.closeResultsBtn}</button></div>
      <pre className="library-output">{output}</pre>{selected && <div className="project-actions"><button className="btn" disabled={offset === 0 || action.busy} onClick={() => void read(selected, Math.max(0, offset - 150))}>{s.common.prevPage}</button>
        <span className="collab-meta">{s.documentFiles.lineRange(offset + 1, offset + 150)}</span><button className="btn" disabled={action.busy} onClick={() => void read(selected, offset + 150)}>{s.common.nextPage}</button></div>}</section>}
  </section>;
}
