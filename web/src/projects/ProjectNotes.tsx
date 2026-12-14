import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { IconPlus } from "../icons";
import { projectCall, type Note, type Template } from "./collaboration-api";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

export function ProjectNotes({ id, revision }: { id: string; revision: number }) {
  const s = useProjectStrings();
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
  return <section className="collab-suite"><div className="collab-toolbar"><h2>{s.notes.boardTitle}</h2><button className="btn primary" onClick={() => setEditing({ title: "", body: "", color: "white", pinned: 0 })}><IconPlus />{s.notes.addNoteBtn}</button></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}
    {data?.notes.length === 0 && <p className="collab-empty">{s.notes.boardEmpty}</p>}
    <div className="collab-notes">{data?.notes.map(note => <article className={`collab-note color-${note.color}`} key={note.note_id}>
      <header><button className="collab-text-button" onClick={() => setEditing(note)}>{note.title}</button>{note.pinned !== 0 && <span className="project-badge">{s.notes.pinnedBadge}</span>}</header>
      <p>{note.body}</p><button className="btn" onClick={() => setEditing(note)}>{s.notes.editNoteBtn}</button></article>)}</div>
    {editing && <Dialog title={editing.note_id ? s.notes.editDialogTitle : s.notes.addDialogTitle} busy={action.busy} onClose={() => setEditing(null)}><form className="project-form" onSubmit={save}>
      <label>{s.notes.titleLabel}<input aria-label={s.notes.titleAria} required maxLength={200} autoFocus value={editing.title} onChange={e => setEditing({ ...editing, title: e.target.value })} /></label>
      <label>{s.notes.contentLabel}<textarea aria-label={s.notes.contentAria} rows={8} maxLength={20000} value={editing.body} onChange={e => setEditing({ ...editing, body: e.target.value })} /></label>
      <label>{s.notes.colorLabel}<select aria-label={s.notes.colorAria} value={editing.color} onChange={e => setEditing({ ...editing, color: e.target.value as Note["color"] })}>
        <option value="white">{s.notes.colors.default}</option><option value="blue">{s.notes.colors.blue}</option><option value="yellow">{s.notes.colors.yellow}</option><option value="red">{s.notes.colors.red}</option></select></label>
      <label className="collab-check"><input type="checkbox" checked={Boolean(editing.pinned)} onChange={e => setEditing({ ...editing, pinned: Number(e.target.checked) })} />{s.notes.pinCheckbox}</label>
      {action.error && <p role="alert" className="project-error">{action.error}</p>}
      <div className="project-actions"><button className="btn primary" disabled={action.busy}>{s.notes.saveNoteBtn}</button>{editing.note_id && <button type="button" className="btn danger" disabled={action.busy} onClick={() => {
        if (!window.confirm(s.notes.deleteConfirm)) return;
        void action.act(async () => { await projectCall(id, `/notes/${editing.note_id}?version=${editing.version}`, "DELETE"); setEditing(null); });
      }}>{s.notes.deleteBtn}</button>}</div></form></Dialog>}
  </section>;
}

export function ProjectTemplates({ id, revision, manage }: { id: string; revision: number; manage: boolean }) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ templates: Template[] }>(id, "/templates", revision);
  const action = useProjectAction(refresh);
  const [name, setName] = useState("");
  const [notice, setNotice] = useState("");
  return <section className="collab-suite"><div className="collab-toolbar"><h2>{s.notes.templatesTitle}</h2></div>
    {(error || action.error) && <p role="alert" className="project-alert">{error || action.error}</p>}{notice && <p role="status" className="collab-success">{notice}</p>}
    {manage && <form className="project-search" onSubmit={e => { e.preventDefault(); void action.act(async () => {
      await projectCall(id, "/templates", "POST", { name }); setName(""); setNotice(s.notes.templateSavedNotice);
    }); }}><input aria-label={s.notes.templateNameLabel} placeholder={s.notes.templateNamePlaceholder} maxLength={120} required value={name} onChange={e => setName(e.target.value)} />
      <button className="btn" disabled={action.busy}>{s.notes.saveAsTemplateBtn}</button></form>}
    <div className="collab-template-grid">{data?.templates.map(template => <article className="collab-panel" key={template.template_id}>
      <span className="project-badge">{template.builtin ? s.notes.presetTag : s.notes.projectTemplateTag}</span><h3>{template.name}</h3><p>{s.notes.tasksCount(template.task_count)}</p>
      {manage && <button className="btn primary" disabled={action.busy} onClick={() => {
        if (!window.confirm(s.notes.applyConfirm(template.name))) return;
        const key = crypto.randomUUID();
        void action.act(async () => { const result = await projectCall<{ tasks: number; notes: number }>(id, "/templates/apply", "POST", { template_id: template.template_id, idempotency_key: key });
          setNotice(s.notes.applySuccess(result.tasks, result.notes)); });
      }}>{s.notes.applyTemplateBtn}</button>}</article>)}</div></section>;
}
