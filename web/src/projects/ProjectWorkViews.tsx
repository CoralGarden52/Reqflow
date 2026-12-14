import { useMemo, useState, type CSSProperties, type FormEvent } from "react";
import { DndContext, KeyboardSensor, PointerSensor, useDraggable, useDroppable, useSensor, useSensors } from "@dnd-kit/core";
import { flexRender, getCoreRowModel, getSortedRowModel, useReactTable, type ColumnDef, type SortingState } from "@tanstack/react-table";
import FullCalendar from "@fullcalendar/react";
import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import zhCnLocale from "@fullcalendar/core/locales/zh-cn";
import { Dialog } from "../components/Dialog";
import { IconPlus, IconSearch, IconTrash } from "../icons";
import { calendarRange, droppedDates, timelineRange } from "../lib/project-planning.mjs";
import type { ProjectDetail } from "./api";
import { projectCall, type WorkItem } from "./collaboration-api";
import { jobTitleLabel, useProjectStrings, type ProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";
import { AnalysisScheduleBanner, useAnalysisSchedule } from "./ProjectAnalysisSchedule";
import ProjectWorkAgent from "./ProjectWorkAgent";

type Draft = Pick<WorkItem, "title" | "description" | "status" | "priority" | "assignee" | "start_date" | "due_date"> & { version?: number };
const draftOf = (item: WorkItem): Draft => ({ title: item.title, description: item.description, status: item.status,
  priority: item.priority, assignee: item.assignee, start_date: item.start_date, due_date: item.due_date, version: item.version });
function assigneeName(members: ProjectDetail["members"], id: string | null, s: ProjectStrings) {
  if (!id) return s.workViews.unassigned;
  const member = members.find(value => value.member_id === id);
  if (!member) return s.common.removedMember;
  return member.display_name + (member.job_title ? ` (${jobTitleLabel(member.job_title, s.lang)})` : "") + (member.active === 0 ? s.common.leftSuffix : "");
}

export default function ProjectWorkViews({ project, revision }: { project: ProjectDetail; revision: number }) {
  const s = useProjectStrings();
  const wv = s.workViews;
  const views = wv.views;
  const { data, error, refresh, setData } = useCollaboration<{ items: WorkItem[] }>(project.project_id, "/work-items", revision);
  const action = useProjectAction(refresh);
  const schedule = useAnalysisSchedule(project.project_id, revision, refresh);
  const [view, setView] = useState<keyof typeof views>("board");
  const [search, setSearch] = useState("");
  const [owner, setOwner] = useState("");
  const [editing, setEditing] = useState<{ item: WorkItem | null; draft: Draft } | null>(null);
  const [agentOpen, setAgentOpen] = useState(false);
  const [month, setMonth] = useState(() => new Date().toLocaleDateString("sv-SE").slice(0, 7));
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }), useSensor(KeyboardSensor));
  const members = project.members.filter(m => m.active !== 0);
  const allItems = data?.items ?? [];
  const items = allItems.filter(item => (!search || (item.title + item.description).toLocaleLowerCase().includes(search.toLocaleLowerCase())) && (!owner || item.assignee === owner));
  function open(item: WorkItem) { setEditing({ item, draft: draftOf(item) }); }
  function create(day: string | null = null) { setEditing({ item: null,
    draft: { title: "", description: "", status: "todo", priority: "medium", assignee: null, start_date: day, due_date: day } }); }
  function saved(item: WorkItem) {
    setData(current => current ? { ...current, items: current.items.some(existing => existing.item_id === item.item_id)
      ? current.items.map(existing => existing.item_id === item.item_id ? item : existing) : [...current.items, item] } : current);
  }
  function update(item: WorkItem, change: Partial<Draft>) {
    return action.act(async () => {
      saved(await projectCall<WorkItem>(project.project_id, `/work-items/${item.item_id}`, "PUT", { ...draftOf(item), ...change }));
    });
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    void action.act(async () => {
      saved(await projectCall<WorkItem>(project.project_id, editing.item ? `/work-items/${editing.item.item_id}` : "/work-items", editing.item ? "PUT" : "POST", editing.draft));
      setEditing(null);
    });
  }
  function removeItem(item: WorkItem) {
    if (action.busy || !window.confirm(wv.deleteConfirm(item.title))) return;
    void action.act(async () => {
      await projectCall(project.project_id, `/work-items/${item.item_id}?version=${item.version}`, "DELETE");
      setData(current => current ? { ...current, items: current.items.filter(entry => entry.item_id !== item.item_id) } : current);
      setEditing(current => current?.item?.item_id === item.item_id ? null : current);
    });
  }
  const edit = (values: Partial<Draft>) => setEditing(current => current ? { ...current, draft: { ...current.draft, ...values } } : null);
  const events = items.map(item => {
    const range = calendarRange(item);
    return range ? { ...range, classNames: [`work-event-${item.status}`] } : null;
  }).filter(item => item !== null);

  return <section className="collab-suite">
    <div className="collab-toolbar"><div><h2>{wv.boardTitle}</h2><span className="collab-meta">{wv.taskCount(allItems.length)}</span></div>
      <div className="project-actions"><button className="btn" disabled={action.busy} onClick={() => void action.act(() => projectCall(project.project_id, "/work-items/import-approved", "POST", {}))}>{wv.importApproved}</button>
        <button className="btn" disabled={action.busy || schedule.busy || schedule.pendingCount === 0}
          title={schedule.pendingCount ? s.analysisSchedule.titleReady(schedule.pendingCount) : s.analysisSchedule.titleEmpty}
          onClick={() => void schedule.run()}>
          {schedule.busy ? s.analysisSchedule.schedulingBtn : schedule.pendingCount > 0 ? s.analysisSchedule.btnWithCount(schedule.pendingCount) : s.analysisSchedule.btnNoCount}
        </button>
        <button className="btn work-agent-trigger" onClick={() => setAgentOpen(true)}>{wv.collaborateBtn}</button>
        <button className="btn primary" onClick={() => create()}><IconPlus />{wv.newTaskBtn}</button></div></div>
    {(error || action.error) && <p className="project-alert" role="alert">{error || action.error}</p>}
    <AnalysisScheduleBanner busy={schedule.busy} error={schedule.error} plan={schedule.plan} onDismiss={schedule.dismiss} />
    <div className="work-controls"><nav className="work-view-tabs" aria-label={wv.viewsAria}>{Object.entries(views).map(([key, label]) =>
      <button key={key} className={key === view ? "active" : ""} aria-pressed={key === view} onClick={() => setView(key as keyof typeof views)}>{label}</button>)}</nav>
      <label className="work-search"><IconSearch /><input aria-label={wv.searchPlaceholder} placeholder={wv.searchPlaceholder} value={search} onChange={e => setSearch(e.target.value)} /></label>
      <select aria-label={wv.filterAssigneeAria} value={owner} onChange={e => setOwner(e.target.value)}><option value="">{wv.allAssignees}</option>{project.members.filter(m => m.active !== 0 || allItems.some(item => item.assignee === m.member_id)).map(m => <option key={m.member_id} value={m.member_id}>{assigneeName(project.members, m.member_id, s)}</option>)}</select></div>
    {!data && !error && <p>{wv.loadingTasks}</p>}
    {data && view === "board" && <DndContext sensors={sensors} onDragEnd={({ active, over }) => {
      const item = items.find(item => item.item_id === active.id);
      if (item && over && over.id in s.maps.taskStates && item.status !== over.id) void update(item, { status: over.id as WorkItem["status"] });
    }}><div className="work-board">{Object.entries(s.maps.taskStates).map(([status, title]) => <BoardColumn key={status} status={status} title={title}
      items={items.filter(item => item.status === status)} members={project.members} onOpen={open} onDelete={removeItem} busy={action.busy} />)}</div></DndContext>}
    {data && view === "table" && <TaskTable items={items} project={project} onOpen={open} />}
    {data && view === "timeline" && <TaskTimeline items={items} month={month} onMonth={setMonth} onOpen={open} />}
    {data && view === "calendar" && <div className="work-calendar"><FullCalendar plugins={[dayGridPlugin, interactionPlugin]} locale={s.lang === "zh" ? zhCnLocale : undefined}
      initialView="dayGridMonth" height="auto" events={events} editable={!action.busy} eventDurationEditable
      headerToolbar={{ start: "prev,next today", center: "title", end: "dayGridMonth,dayGridWeek" }}
      dateClick={info => create(info.dateStr)} eventClick={info => { const item = items.find(item => item.item_id === info.event.id); if (item) open(item); }}
      eventDrop={async info => { const item = items.find(item => item.item_id === info.event.id); if (!item || !await update(item, droppedDates(info.event.startStr, info.event.endStr))) info.revert(); }}
      eventResize={async info => { const item = items.find(item => item.item_id === info.event.id); if (!item || !await update(item, droppedDates(info.event.startStr, info.event.endStr))) info.revert(); }} />
      {items.some(item => !item.start_date && !item.due_date) && <section className="work-unscheduled"><h3>{wv.unscheduledTitle}</h3>{items.filter(item => !item.start_date && !item.due_date).map(item => <button key={item.item_id} className="btn" onClick={() => open(item)}>{item.title}</button>)}</section>}</div>}
    {agentOpen && <ProjectWorkAgent key={project.project_id} project={project} revision={revision} onApplied={refresh} onClose={() => setAgentOpen(false)} />}
    {editing && <Dialog title={editing.item ? wv.editTaskTitle : wv.newTaskTitle} busy={action.busy} onClose={() => setEditing(null)} wide>
      <form className="project-form" onSubmit={save}>
        <label>{wv.taskNameLabel}<input aria-label={wv.taskNameAria} autoFocus required maxLength={300} value={editing.draft.title} onChange={e => edit({ title: e.target.value })} /></label>
        <label>{wv.taskDescLabel}<textarea aria-label={wv.taskDescAria} rows={4} maxLength={12000} value={editing.draft.description} onChange={e => edit({ description: e.target.value })} /></label>
        <div className="collab-form-grid"><label>{wv.statusLabel}<select aria-label={wv.statusAria} value={editing.draft.status} onChange={e => edit({ status: e.target.value as WorkItem["status"] })}>{Object.entries(s.maps.taskStates).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
          <label>{wv.priorityLabel}<select aria-label={wv.priorityAria} value={editing.draft.priority} onChange={e => edit({ priority: e.target.value as WorkItem["priority"] })}>{Object.entries(s.maps.priorities).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
          <label>{wv.assigneeLabel}<select aria-label={wv.assigneeAria} value={editing.draft.assignee ?? ""} onChange={e => edit({ assignee: e.target.value || null })}><option value="">{wv.unassigned}</option>
            {editing.draft.assignee && !members.some(m => m.member_id === editing.draft.assignee) && <option value={editing.draft.assignee} disabled>{assigneeName(project.members, editing.draft.assignee, s)}</option>}
            {members.map(m => <option key={m.member_id} value={m.member_id}>{m.display_name}</option>)}</select></label>
          <label>{wv.startDateLabel}<input type="date" aria-label={wv.startDateAria} value={editing.draft.start_date ?? ""} onChange={e => edit({ start_date: e.target.value || null })} /></label>
          <label>{wv.dueDateLabel}<input type="date" aria-label={wv.dueDateAria} min={editing.draft.start_date ?? undefined} value={editing.draft.due_date ?? ""} onChange={e => edit({ due_date: e.target.value || null })} /></label></div>
        {action.error && <p className="project-error" role="alert">{action.error}</p>}
        <div className="project-actions"><button className="btn primary" disabled={action.busy}>{wv.saveTaskBtn}</button>{editing.item && <button className="btn danger" type="button" disabled={action.busy} onClick={() => removeItem(editing.item!)}>{wv.deleteTaskBtn}</button>}</div>
      </form></Dialog>}
  </section>;
}

function BoardColumn({ status, title, items, members, onOpen, onDelete, busy }: {
  status: string; title: string; items: WorkItem[]; members: ProjectDetail["members"];
  onOpen: (item: WorkItem) => void; onDelete: (item: WorkItem) => void; busy: boolean;
}) {
  const s = useProjectStrings();
  const { setNodeRef, isOver } = useDroppable({ id: status });
  return <section ref={setNodeRef} className={`work-column ${isOver ? "is-over" : ""}`} aria-label={title}>
    <h3><span className={`work-dot ${status}`} />{title}<span>{items.length}</span></h3>
    {items.map(item => <TaskCard key={item.item_id} item={item} assignee={assigneeName(members, item.assignee, s)} onOpen={onOpen} onDelete={onDelete} busy={busy} />)}
    {!items.length && <p className="work-column-empty">{s.workViews.noTasksInColumn}</p>}</section>;
}

function TaskCard({ item, assignee, onOpen, onDelete, busy }: {
  item: WorkItem; assignee?: string; onOpen: (item: WorkItem) => void; onDelete: (item: WorkItem) => void; busy: boolean;
}) {
  const s = useProjectStrings();
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({ id: item.item_id });
  return <article ref={setNodeRef} className={`work-card ${isDragging ? "dragging" : ""}`} style={transform ? { transform: `translate3d(${transform.x}px,${transform.y}px,0)` } : undefined} {...attributes} {...listeners}>
    <div className="work-card-top"><span className={`work-priority ${item.priority}`}>{s.maps.priorities[item.priority]}</span>
      <button type="button" className="work-card-delete" aria-label={s.workViews.deleteTaskAria(item.title)} title={s.workViews.deleteTaskTitle} disabled={busy}
        onPointerDown={e => e.stopPropagation()} onClick={e => { e.stopPropagation(); onDelete(item); }}><IconTrash /></button></div>
    <button type="button" className="work-card-title" onPointerDown={e => e.stopPropagation()} onClick={() => onOpen(item)}>{item.title}</button>
    {item.description && <p>{item.description}</p>}
    <footer><span>{assignee ?? s.workViews.unassigned}</span>{item.due_date && <time>{item.due_date.slice(5)}</time>}{item.source_object_id && <span title={s.workViews.fromApprovedSourceTitle}>{s.workViews.approvedSourceBadge}</span>}</footer></article>;
}

function TaskTable({ items, project, onOpen }: { items: WorkItem[]; project: ProjectDetail; onOpen: (item: WorkItem) => void }) {
  const s = useProjectStrings();
  const [sorting, setSorting] = useState<SortingState>([]);
  const columns = useMemo<ColumnDef<WorkItem>[]>(() => [
    { accessorKey: "title", header: s.workViews.colTask, cell: info => <button className="collab-text-button" onClick={() => onOpen(info.row.original)}>{info.row.original.title}</button> },
    { accessorKey: "status", header: s.workViews.colStatus, cell: info => s.maps.taskStates[info.row.original.status] },
    { accessorKey: "priority", header: s.workViews.colPriority, cell: info => s.maps.priorities[info.row.original.priority] },
    { accessorKey: "assignee", header: s.workViews.colAssignee, cell: info => assigneeName(project.members, info.row.original.assignee, s) },
    { accessorKey: "start_date", header: s.workViews.startDateLabel, cell: info => info.row.original.start_date ?? s.workViews.unscheduledLabel },
    { accessorKey: "due_date", header: s.workViews.dueDateLabel, cell: info => info.row.original.due_date ?? s.workViews.unscheduledLabel },
  ], [project.members, onOpen, s]);
  const table = useReactTable({ data: items, columns, state: { sorting }, onSortingChange: setSorting, getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel() });
  return <div className="collab-table-scroll"><table className="collab-table"><thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th key={header.id} aria-sort={header.column.getIsSorted() === "asc" ? "ascending" : header.column.getIsSorted() === "desc" ? "descending" : "none"}>
    <button onClick={header.column.getToggleSortingHandler()}>{flexRender(header.column.columnDef.header, header.getContext())}{header.column.getIsSorted() === "asc" ? " ↑" : header.column.getIsSorted() === "desc" ? " ↓" : ""}</button></th>)}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map(row => <tr key={row.id}>{row.getVisibleCells().map(cell => <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}</tr>)}</tbody></table>{!items.length && <p className="collab-empty">{s.workViews.noMatchingTasks}</p>}</div>;
}

function TaskTimeline({ items, month, onMonth, onOpen }: { items: WorkItem[]; month: string; onMonth: (month: string) => void; onOpen: (item: WorkItem) => void }) {
  const s = useProjectStrings();
  const days = new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0).getDate();
  const dated = items.map(item => ({ item, range: timelineRange(item, month) })).filter(entry => entry.range !== null);
  return <section><div className="collab-toolbar"><h3>{s.workViews.timelineTitle}</h3><input type="month" aria-label={s.workViews.timelineMonthAria} value={month} onChange={e => { if (e.target.value) onMonth(e.target.value); }} /></div>
    <div className="work-timeline-scroll"><div className="work-timeline" style={{ "--timeline-days": days } as CSSProperties}>
      <div className="work-timeline-label">{s.workViews.timelineHeaderTask}</div>{Array.from({ length: days }, (_, index) => <div className="work-timeline-day" key={index}>{index + 1}</div>)}
      {dated.map(({ item, range }, index) => <div className="work-timeline-row" key={item.item_id} style={{ gridRow: index + 2 }}>
        <button className="work-timeline-label" style={{ gridRow: index + 2 }} onClick={() => onOpen(item)}>{item.title}</button>
        <button className={`work-timeline-bar ${item.status}`} style={{ gridRow: index + 2, gridColumn: `${range!.column} / span ${range!.span}` }} title={`${item.title} ${s.common.fromTo(item.start_date ?? item.due_date ?? "", item.due_date ?? item.start_date ?? "")}`} onClick={() => onOpen(item)}>{item.title}</button></div>)}
    </div></div>{!dated.length && <p className="collab-empty">{s.workViews.noTasksThisMonth}</p>}
    {items.some(item => !item.start_date && !item.due_date) && <p className="collab-meta">{s.workViews.unscheduledCountNote(items.filter(item => !item.start_date && !item.due_date).length)}</p>}</section>;
}
