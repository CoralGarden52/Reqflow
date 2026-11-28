export function dateShift(day: string, amount: number): string;
export function calendarRange(item: { item_id: string; title: string; start_date: string | null; due_date: string | null }): { id: string; title: string; start: string; end: string; allDay: boolean } | null;
export function droppedDates(start: string, exclusiveEnd: string): { start_date: string; due_date: string };
export function timelineRange(item: { start_date: string | null; due_date: string | null }, month: string): { column: number; span: number } | null;
