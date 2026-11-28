import { useMemo, useState, type CSSProperties, type FormEvent } from "react";
import { DndContext, KeyboardSensor, PointerSensor, useDraggable, useDroppable, useSensor, useSensors } from "@dnd-kit/core";
import { flexRender, getCoreRowModel, getSortedRowModel, useReactTable, type ColumnDef, type SortingState } from "@tanstack/react-table";
import FullCalendar from "@fullcalendar/react";
import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import zhCnLocale from "@fullcalendar/core/locales/zh-cn";
import { Dialog } from "../components/Dialog";
import { IconPlus, IconSearch } from "../icons";
import { calendarRange, droppedDates, timelineRange } from "../lib/project-planning.mjs";
import type { ProjectDetail } from "./api";
import { priorities, projectCall, taskStates, type WorkItem } from "./collaboration-api";
import { useCollaboration, useProjectAction } from "./useCollaboration";

const views = { board: "看板", table: "表格", timeline: "时间线", calendar: "日历" };
type Draft = Pick<WorkItem, "title" | "description" | "status" | "priority" | "assignee" | "start_date" | "due_date"> & { version?: number };
const draftOf = (item: WorkItem): Draft => ({ title: item.title, description: item.description, status: item.status,
  priority: item.priority, assignee: item.assignee, start_date: item.start_date, due_date: item.due_date, version: item.version });

export default function ProjectWorkViews({ project, revision }: { project: ProjectDetail; revision: number }) {
  const { data, error, refresh } = useCollaboration<{ items: WorkItem[] }>(project.project_id, "/work-items", revision);
  const action = useProjectAction(refresh);
  const [view, setView] = useState<keyof typeof views>("board");
  const [search, setSearch] = useState("");
  const [owner, setOwner] = useState("");
  const [editing, setEditing] = useState<{ item: WorkItem | null; draft: Draft } | null>(null);
  const [month, setMonth] = useState(() => new Date().toLocaleDateString("sv-SE").slice(0, 7));
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }), useSensor(KeyboardSensor));
  const members = project.members.filter(m => m.active !== 0);
  const allItems = data?.items ?? [];
  const items = allItems.filter(item => (!search || (item.title + item.description).toLocaleLowerCase().includes(search.toLocaleLowerCase())) && (!owner || item.assignee === owner));
  function open(item: WorkItem) { setEditing({ item, draft: draftOf(item) }); }
  function create(day: string | null = null) { setEditing({ item: null,
    draft: { title: "", description: "", status: "todo", priority: "medium", assignee: null, start_date: day, due_date: day } }); }
  function update(item: WorkItem, change: Partial<Draft>) {
    return action.act(() => projectCall(project.project_id, `/work-items/${item.item_id}`, "PUT", { ...draftOf(item), ...change }));
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    void action.act(async () => {
      await projectCall(project.project_id, editing.item ? `/work-items/${editing.item.item_id}` : "/work-items", editing.item ? "PUT" : "POST", editing.draft);
      setEditing(null);
    });
  }
  const edit = (values: Partial<Draft>) => setEditing(current => current ? { ...current, draft: { ...current.draft, ...values } } : null);
  const events = items.map(item => {
    const range = calendarRange(item);
    return range ? { ...range, classNames: [`work-event-${item.status}`] } : null;
  }).filter(item => item !== null);

  return <section className="collab-suite">
    <div className="collab-toolbar"><div><h2>项目看板</h2><span className="collab-meta">{allItems.length} 个任务</span></div>
      <div className="project-actions"><button className="btn" disabled={action.busy} onClick={() => void action.act(() => projectCall(project.project_id, "/work-items/import-approved", "POST", {}))}>导入已审批任务</button>
        <button className="btn primary" onClick={() => create()}><IconPlus />新建任务</button></div></div>
    {(error || action.error) && <p className="project-alert" role="alert">{error || action.error}</p>}
    <div className="work-controls"><nav className="work-view-tabs" aria-label="任务视图">{Object.entries(views).map(([key, label]) =>
      <button key={key} className={key === view ? "active" : ""} aria-pressed={key === view} onClick={() => setView(key as keyof typeof views)}>{label}</button>)}</nav>
      <label className="work-search"><IconSearch /><input aria-label="搜索任务" placeholder="搜索任务" value={search} onChange={e => setSearch(e.target.value)} /></label>
      <select aria-label="按负责人筛选" value={owner} onChange={e => setOwner(e.target.value)}><option value="">所有负责人</option>{members.map(m => <option key={m.member_id} value={m.member_id}>{m.display_name}</option>)}</select></div>
    {!data && !error && <p>正在加载任务…</p>}
    {data && view === "board" && <DndContext sensors={sensors} onDragEnd={({ active, over }) => {
      const item = items.find(item => item.item_id === active.id);
      if (item && over && over.id in taskStates && item.status !== over.id) void update(item, { status: over.id as WorkItem["status"] });
    }}><div className="work-board">{Object.entries(taskStates).map(([status, title]) => <BoardColumn key={status} status={status} title={title}
      items={items.filter(item => item.status === status)} members={members} onOpen={open} />)}</div></DndContext>}
    {data && view === "table" && <TaskTable items={items} project={project} onOpen={open} />}
    {data && view === "timeline" && <TaskTimeline items={items} month={month} onMonth={setMonth} onOpen={open} />}
    {data && view === "calendar" && <div className="work-calendar"><FullCalendar plugins={[dayGridPlugin, interactionPlugin]} locale={zhCnLocale}
      initialView="dayGridMonth" height="auto" events={events} editable={!action.busy} eventDurationEditable
      headerToolbar={{ start: "prev,next today", center: "title", end: "dayGridMonth,dayGridWeek" }}
      dateClick={info => create(info.dateStr)} eventClick={info => { const item = items.find(item => item.item_id === info.event.id); if (item) open(item); }}
      eventDrop={async info => { const item = items.find(item => item.item_id === info.event.id); if (!item || !await update(item, droppedDates(info.event.startStr, info.event.endStr))) info.revert(); }}
      eventResize={async info => { const item = items.find(item => item.item_id === info.event.id); if (!item || !await update(item, droppedDates(info.event.startStr, info.event.endStr))) info.revert(); }} />
      {items.some(item => !item.start_date && !item.due_date) && <section className="work-unscheduled"><h3>尚未安排日期</h3>{items.filter(item => !item.start_date && !item.due_date).map(item => <button key={item.item_id} className="btn" onClick={() => open(item)}>{item.title}</button>)}</section>}</div>}
    {editing && <Dialog title={editing.item ? "编辑任务" : "新建任务"} onClose={() => setEditing(null)} wide>
      <form className="project-form" onSubmit={save}>
        <label>任务名称<input aria-label="任务名称" autoFocus required maxLength={300} value={editing.draft.title} onChange={e => edit({ title: e.target.value })} /></label>
        <label>任务说明<textarea aria-label="任务说明" rows={4} maxLength={12000} value={editing.draft.description} onChange={e => edit({ description: e.target.value })} /></label>
        <div className="collab-form-grid"><label>状态<select aria-label="任务状态" value={editing.draft.status} onChange={e => edit({ status: e.target.value as WorkItem["status"] })}>{Object.entries(taskStates).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
          <label>优先级<select aria-label="任务优先级" value={editing.draft.priority} onChange={e => edit({ priority: e.target.value as WorkItem["priority"] })}>{Object.entries(priorities).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
          <label>负责人<select aria-label="任务负责人" value={editing.draft.assignee ?? ""} onChange={e => edit({ assignee: e.target.value || null })}><option value="">未分配</option>{members.map(m => <option key={m.member_id} value={m.member_id}>{m.display_name}</option>)}</select></label>
          <label>开始日期<input type="date" aria-label="开始日期" value={editing.draft.start_date ?? ""} onChange={e => edit({ start_date: e.target.value || null })} /></label>
          <label>截止日期<input type="date" aria-label="截止日期" min={editing.draft.start_date ?? undefined} value={editing.draft.due_date ?? ""} onChange={e => edit({ due_date: e.target.value || null })} /></label></div>
        {action.error && <p className="project-error" role="alert">{action.error}</p>}
        <div className="project-actions"><button className="btn primary" disabled={action.busy}>保存任务</button>{editing.item && <button className="btn danger" type="button" disabled={action.busy} onClick={() => {
          if (!window.confirm("确定删除这个任务？")) return;
          void action.act(async () => { await projectCall(project.project_id, `/work-items/${editing.item!.item_id}?version=${editing.item!.version}`, "DELETE"); setEditing(null); });
        }}>删除任务</button>}</div>
      </form></Dialog>}
  </section>;
}

function BoardColumn({ status, title, items, members, onOpen }: { status: string; title: string; items: WorkItem[]; members: ProjectDetail["members"]; onOpen: (item: WorkItem) => void }) {
  const { setNodeRef, isOver } = useDroppable({ id: status });
  return <section ref={setNodeRef} className={`work-column ${isOver ? "is-over" : ""}`} aria-label={title}>
    <h3><span className={`work-dot ${status}`} />{title}<span>{items.length}</span></h3>
    {items.map(item => <TaskCard key={item.item_id} item={item} assignee={members.find(m => m.member_id === item.assignee)?.display_name} onOpen={onOpen} />)}
    {!items.length && <p className="work-column-empty">暂无任务</p>}</section>;
}

function TaskCard({ item, assignee, onOpen }: { item: WorkItem; assignee?: string; onOpen: (item: WorkItem) => void }) {
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({ id: item.item_id });
  return <article ref={setNodeRef} className={`work-card ${isDragging ? "dragging" : ""}`} style={transform ? { transform: `translate3d(${transform.x}px,${transform.y}px,0)` } : undefined}>
    <div className="work-card-top"><span className={`work-priority ${item.priority}`}>{priorities[item.priority]}</span>
      <button className="work-drag" aria-label={`拖动任务 ${item.title}`} {...attributes} {...listeners}><svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">{[4, 8, 12].flatMap(y => [6, 10].map(x => <circle key={`${x}-${y}`} cx={x} cy={y} r="1" />))}</svg></button></div>
    <button className="work-card-title" onClick={() => onOpen(item)}>{item.title}</button>
    {item.description && <p>{item.description}</p>}
    <footer><span>{assignee ?? "未分配"}</span>{item.due_date && <time>{item.due_date.slice(5)}</time>}{item.source_object_id && <span title="来自已审批的正式任务">已审批来源</span>}</footer></article>;
}

function TaskTable({ items, project, onOpen }: { items: WorkItem[]; project: ProjectDetail; onOpen: (item: WorkItem) => void }) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const columns = useMemo<ColumnDef<WorkItem>[]>(() => [
    { accessorKey: "title", header: "任务", cell: info => <button className="collab-text-button" onClick={() => onOpen(info.row.original)}>{info.row.original.title}</button> },
    { accessorKey: "status", header: "状态", cell: info => taskStates[info.row.original.status] },
    { accessorKey: "priority", header: "优先级", cell: info => priorities[info.row.original.priority] },
    { accessorKey: "assignee", header: "负责人", cell: info => project.members.find(m => m.member_id === info.row.original.assignee)?.display_name ?? "未分配" },
    { accessorKey: "start_date", header: "开始日期", cell: info => info.row.original.start_date ?? "未安排" },
    { accessorKey: "due_date", header: "截止日期", cell: info => info.row.original.due_date ?? "未安排" },
  ], [project.members, onOpen]);
  const table = useReactTable({ data: items, columns, state: { sorting }, onSortingChange: setSorting, getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel() });
  return <div className="collab-table-scroll"><table className="collab-table"><thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th key={header.id} aria-sort={header.column.getIsSorted() === "asc" ? "ascending" : header.column.getIsSorted() === "desc" ? "descending" : "none"}>
    <button onClick={header.column.getToggleSortingHandler()}>{flexRender(header.column.columnDef.header, header.getContext())}{header.column.getIsSorted() === "asc" ? " ↑" : header.column.getIsSorted() === "desc" ? " ↓" : ""}</button></th>)}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map(row => <tr key={row.id}>{row.getVisibleCells().map(cell => <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}</tr>)}</tbody></table>{!items.length && <p className="collab-empty">暂无匹配的任务</p>}</div>;
}

function TaskTimeline({ items, month, onMonth, onOpen }: { items: WorkItem[]; month: string; onMonth: (month: string) => void; onOpen: (item: WorkItem) => void }) {
  const days = new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0).getDate();
  const dated = items.map(item => ({ item, range: timelineRange(item, month) })).filter(entry => entry.range !== null);
  return <section><div className="collab-toolbar"><h3>任务排期</h3><input type="month" aria-label="时间线月份" value={month} onChange={e => { if (e.target.value) onMonth(e.target.value); }} /></div>
    <div className="work-timeline-scroll"><div className="work-timeline" style={{ "--timeline-days": days } as CSSProperties}>
      <div className="work-timeline-label">任务</div>{Array.from({ length: days }, (_, index) => <div className="work-timeline-day" key={index}>{index + 1}</div>)}
      {dated.map(({ item, range }, index) => <div className="work-timeline-row" key={item.item_id} style={{ gridRow: index + 2 }}>
        <button className="work-timeline-label" style={{ gridRow: index + 2 }} onClick={() => onOpen(item)}>{item.title}</button>
        <button className={`work-timeline-bar ${item.status}`} style={{ gridRow: index + 2, gridColumn: `${range!.column} / span ${range!.span}` }} title={`${item.title} ${item.start_date ?? item.due_date} 至 ${item.due_date ?? item.start_date}`} onClick={() => onOpen(item)}>{item.title}</button></div>)}
    </div></div>{!dated.length && <p className="collab-empty">本月暂无排期任务，可在任务中设置开始和截止日期。</p>}
    {items.some(item => !item.start_date && !item.due_date) && <p className="collab-meta">{items.filter(item => !item.start_date && !item.due_date).length} 个任务尚未安排日期</p>}</section>;
}
