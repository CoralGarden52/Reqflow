export function dateShift(day, amount) {
  const value = new Date(day + "T00:00:00Z");
  value.setUTCDate(value.getUTCDate() + amount);
  return value.toISOString().slice(0, 10);
}

export function calendarRange(item) {
  const start = item.start_date || item.due_date;
  if (!start) return null;
  return { id: item.item_id, title: item.title, start, end: dateShift(item.due_date || start, 1), allDay: true };
}

export function droppedDates(start, exclusiveEnd) {
  return { start_date: start, due_date: exclusiveEnd ? dateShift(exclusiveEnd, -1) : start };
}

export function timelineRange(item, month) {
  const first = month + "-01";
  const day = new Date(first + "T00:00:00Z");
  day.setUTCMonth(day.getUTCMonth() + 1);
  const last = dateShift(day.toISOString().slice(0, 10), -1);
  const start = item.start_date || item.due_date;
  const end = item.due_date || item.start_date;
  if (!start || !end || start > last || end < first) return null;
  const left = start < first ? 1 : Number(start.slice(-2));
  const right = end > last ? Number(last.slice(-2)) : Number(end.slice(-2));
  return { column: left + 1, span: right - left + 1 };
}
