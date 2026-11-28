import { useRef, useState } from "react";
import { IconPlus, IconSearch } from "../icons";
import { projectCall, uploadProjectDocument, type ProjectDocument } from "./collaboration-api";
import { useCollaboration, useProjectAction } from "./useCollaboration";

const states: Record<string, string> = { pending: "等待解析", processing: "正在解析", ready: "可读取", failed: "解析失败" };
const fileSize = (bytes: number) => bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

export default function ProjectDocuments({ id, revision }: { id: string; revision: number }) {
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
  return <section className="collab-suite"><div className="collab-toolbar"><div><h2>项目文档</h2><span className="collab-meta">PDF、TXT、Markdown、Office 等格式{data ? `，单份最多 ${data.max_size_mb} MB` : ""}</span></div>
    <button className="btn primary" disabled={action.busy} onClick={() => input.current?.click()}><IconPlus />{uploading || "上传文档"}</button>
    <input type="file" hidden ref={input} multiple accept={data?.formats.join(",")} aria-label="上传项目文档" onChange={e => {
      const files = Array.from(e.target.files ?? []); e.target.value = "";
      if (!files.length) return;
      void action.act(async () => {
        const failures = [];
        for (const [index, file] of files.entries()) {
          setUploading(`上传 ${index + 1}/${files.length}`);
          try { await uploadProjectDocument(id, file); }
          catch (error) { failures.push(`${file.name}：${error instanceof Error ? error.message : "上传失败"}`); }
        }
        setUploading(""); await refresh();
        if (failures.length) throw new Error(failures.join("；"));
      });
    }} /></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}
    <form className="project-search" onSubmit={e => { e.preventDefault(); void action.act(async () => {
      const result = await projectCall<{ output: string }>(id, `/library/query?action=grep&q=${encodeURIComponent(query)}`);
      setSelected(null); setOutput(result.output);
    }); }}><label className="work-search"><IconSearch /><input required aria-label="搜索项目文档和 Wiki" placeholder="搜索项目文档和 Wiki" value={query} onChange={e => setQuery(e.target.value)} /></label><button className="btn" disabled={action.busy}>全文搜索</button>
      <button type="button" className="btn" disabled={action.busy} onClick={() => void action.act(async () => {
        const result = await projectCall<{ output: string }>(id, "/library/query?action=glob&q=**%2F*.md"); setSelected(null); setOutput(result.output);
      })}>浏览知识文件</button></form>
    {data?.documents.length === 0 && <p className="collab-empty">上传本项目的需求、方案或调研资料。解析后可检索正文，并自动整理到 Wiki。</p>}
    <div className="collab-documents">{data?.documents.map(document => <article className="collab-document" key={document.document_id}>
      <span className="document-format">{document.extension.slice(1).toUpperCase()}</span><div><strong>{document.name}</strong><p>{fileSize(document.size)} <span className={`project-badge status-${document.status}`}>{states[document.status]}</span></p>
        {document.error && <p className="project-error">{document.error}</p>}</div><div className="project-actions">
        {document.status === "ready" && <button className="btn" onClick={() => void read(document)}>读取</button>}
        {document.status === "failed" && <button className="btn" disabled={action.busy} onClick={() => void action.act(() => projectCall(id, `/documents/${document.document_id}/retry`, "POST", {}))}>重试解析</button>}
        <a className="btn" href={`/api/projects/${id}/documents/${document.document_id}/download`}>下载</a>
        <button className="btn danger" disabled={action.busy} onClick={() => { if (!window.confirm(`删除「${document.name}」？引用它的 Wiki 将标记为待更新。`)) return;
          void action.act(async () => { await projectCall(id, `/documents/${document.document_id}`, "DELETE"); if (selected?.document_id === document.document_id) { setSelected(null); setOutput(""); } }); }}>删除</button></div></article>)}</div>
    {output && <section className="collab-panel"><div className="collab-toolbar"><h3>{selected?.name ?? "检索结果"}</h3><button className="btn" onClick={() => { setSelected(null); setOutput(""); }}>关闭结果</button></div>
      <pre className="library-output">{output}</pre>{selected && <div className="project-actions"><button className="btn" disabled={offset === 0 || action.busy} onClick={() => void read(selected, Math.max(0, offset - 150))}>上一页</button>
        <span className="collab-meta">第 {offset + 1}–{offset + 150} 行</span><button className="btn" disabled={action.busy} onClick={() => void read(selected, offset + 150)}>下一页</button></div>}</section>}
  </section>;
}
