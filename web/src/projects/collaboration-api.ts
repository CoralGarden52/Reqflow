import { CLIENT_HEADER } from "../api";
import { call } from "./api";

import { getProjectStrings } from "./i18n";

export type TaskState = "todo" | "in_progress" | "blocked" | "done";
export type TaskPriority = "low" | "medium" | "high" | "urgent";

export interface WorkItem {
  item_id: string; title: string; description: string; status: TaskState;
  priority: TaskPriority; assignee: string | null; start_date: string | null; due_date: string | null;
  source_object_id: string | null; version: number; created_at: number; updated_at: number;
}
export interface Note { note_id: string; title: string; body: string; color: "white" | "blue" | "yellow" | "red"; pinned: number; version: number }
export interface ProjectDocument {
  document_id: string; name: string; extension: string; size: number; status: string; error: string | null;
  created_by: string; created_at: number;
}
export interface WikiPage {
  topic_key: string;
  page_id: string; title: string; content?: string; origin: string; stale: number; version: number;
  source_refs: string[]; updated_at: number;
  page_type: string; tags: string[];
  related?: { page_id: string; title: string; score: number }[];
  backlinks?: WikiEdge[];
  revisions?: { version: number; title: string; origin: string; created_at: number }[];
}
export interface WikiJob { job_id: string; status: string; reason: string; result: string | null; error: string | null; created_at: number }
export interface WikiNode { id: string; key?: string; title: string; type: string; stale: boolean; tags: string[]; path?: string }
export interface WikiEdge { id: string; source: string; target: string; kind: string; description: string; source_refs: string[]; stale: boolean }
export interface WikiGraphData { nodes: WikiNode[]; edges: WikiEdge[]; groups: string[][] }
export interface WikiReview { review_id: string; kind: string; title: string; detail: string; page_keys: string[]; source_refs: string[]; status: string; comment: string }
export interface WikiSettings { purpose: string; schema: string; overview: string; version: number }
export interface WikiQuery { query_id: string; question: string; status: string; answer: string | null; error: string | null; sources_only: number;
  citations: { ref: string; title: string; path: string; excerpt: string }[]; created_at: number }
export interface WikiData { pages: WikiPage[]; jobs: WikiJob[]; sources: { ref: string; path: string; title: string }[];
  graph: WikiGraphData; settings: WikiSettings; reviews: WikiReview[]; queries: WikiQuery[];
  issues: { kind: string; page_id: string; title: string; detail: string }[] }
export interface Template { template_id: string; name: string; task_count: number; builtin: boolean }
export interface Dashboard {
  tasks: Record<string, number>; total_tasks: number; overdue: number; documents: number; wiki_pages: number;
  active_members: number; messages: number; period_days: number; timezone: string;
  members: { member_id: string; display_name: string; role: string; active: number; messages: number; contributions: number; last_active: number | null }[];
  daily: { date: string; count: number }[];
}

export function projectCall<T>(id: string, path: string, method = "GET", body?: unknown) {
  return call<T>(`/${encodeURIComponent(id)}${path}`, method, body);
}

export async function uploadProjectDocument(id: string, file: File) {
  const body = new FormData();
  body.append("file", file);
  const response = await fetch(`/api/projects/${encodeURIComponent(id)}/documents`, {
    method: "POST", headers: { [CLIENT_HEADER]: "web" }, body,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : getProjectStrings().common.uploadFailedStatus(response.status));
  return data as ProjectDocument;
}
