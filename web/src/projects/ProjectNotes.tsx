import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { IconPlus } from "../icons";
import { projectCall, type Note, type Template } from "./collaboration-api";
import { useCollaboration, useProjectAction } from "./useCollaboration";

export function ProjectNotes({ id, revision }: { id: string; revision: number }) {
  const { data, error, refresh } = useCollaboration<{ notes: Note[] }>(id, "/notes", revision);
  const action = useProjectAction(refresh);
  const [editing, setEditing] = useState<Partial<Note> | null>(null);
  function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    void action.act(async () => {
      await projectCall(id, editing.note_id ? `/notes/${editing.note_id}` : "/notes", editing.note_id ? "PUT" : "POST",
        { title: editing.title, body: editing.body, color: editing.color, pinned: Boolean(editing.pinned), version: editing.version });
      setEditing(null);
    });
  }
  return <section className="collab-suite"><div className="collab-toolbar"><h2>记事板</h2><button className="btn primary" onClick={() => setEditing({ title: "", body: "", color: "white", pinned: 0 })}><IconPlus />添加记事</button></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}
    {data?.notes.length === 0 && <p className="collab-empty">记录想法、会议要点和待办备忘。</p>}
    <div className="collab-notes">{data?.notes.map(note => <article className={`collab-note color-${note.color}`} key={note.note_id}>
      <header><button className="collab-text-button" onClick={() => setEditing(note)}>{note.title}</button>{note.pinned !== 0 && <span className="project-badge">置顶</span>}</header>
      <p>{note.body}</p><button className="btn" onClick={() => setEditing(note)}>编辑记事</button></article>)}</div>
    {editing && <Dialog title={editing.note_id ? "编辑记事" : "添加记事"} onClose={() => setEditing(null)}><form className="project-form" onSubmit={save}>
      <label>标题<input aria-label="记事标题" required maxLength={200} autoFocus value={editing.title} onChange={e => setEditing({ ...editing, title: e.target.value })} /></label>
      <label>内容<textarea aria-label="记事内容" rows={8} maxLength={20000} value={editing.body} onChange={e => setEditing({ ...editing, body: e.target.value })} /></label>
      <label>颜色<select aria-label="记事颜色" value={editing.color} onChange={e => setEditing({ ...editing, color: e.target.value as Note["color"] })}>
        <option value="white">默认</option><option value="blue">蓝色</option><option value="yellow">黄色</option><option value="red">红色</option></select></label>
      <label className="collab-check"><input type="checkbox" checked={Boolean(editing.pinned)} onChange={e => setEditing({ ...editing, pinned: Number(e.target.checked) })} />置顶</label>
      {action.error && <p role="alert" className="project-error">{action.error}</p>}
      <div className="project-actions"><button className="btn primary" disabled={action.busy}>保存记事</button>{editing.note_id && <button type="button" className="btn danger" disabled={action.busy} onClick={() => {
        if (!window.confirm("确定删除这条记事？")) return;
        void action.act(async () => { await projectCall(id, `/notes/${editing.note_id}?version=${editing.version}`, "DELETE"); setEditing(null); });
      }}>删除记事</button>}</div></form></Dialog>}
  </section>;
}

export function ProjectTemplates({ id, revision, manage }: { id: string; revision: number; manage: boolean }) {
  const { data, error, refresh } = useCollaboration<{ templates: Template[] }>(id, "/templates", revision);
  const action = useProjectAction(refresh);
  const [name, setName] = useState("");
  const [notice, setNotice] = useState("");
  return <section className="collab-suite"><div className="collab-toolbar"><h2>项目模板</h2></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}{notice && <p role="status" className="collab-success">{notice}</p>}
    {manage && <form className="project-search" onSubmit={e => { e.preventDefault(); void action.act(async () => {
      await projectCall(id, "/templates", "POST", { name }); setName(""); setNotice("已保存当前任务与记事结构，应用时不复制成员、日期和完成状态。");
    }); }}><input aria-label="模板名称" placeholder="将当前项目结构保存为模板" maxLength={120} required value={name} onChange={e => setName(e.target.value)} />
      <button className="btn" disabled={action.busy}>保存为模板</button></form>}
    <div className="collab-template-grid">{data?.templates.map(template => <article className="collab-panel" key={template.template_id}>
      <span className="project-badge">{template.builtin ? "预置模板" : "本项目模板"}</span><h3>{template.name}</h3><p>{template.task_count} 个任务</p>
      {manage && <button className="btn primary" disabled={action.busy} onClick={() => {
        if (!window.confirm(`将「${template.name}」的任务与记事添加到当前项目？`)) return;
        const key = crypto.randomUUID();
        void action.act(async () => { const result = await projectCall<{ tasks: number; notes: number }>(id, "/templates/apply", "POST", { template_id: template.template_id, idempotency_key: key });
          setNotice(`已添加 ${result.tasks} 个任务和 ${result.notes} 条记事。`); });
      }}>应用模板</button>}</article>)}</div></section>;
}
