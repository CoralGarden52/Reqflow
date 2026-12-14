import { type ApiResult, projectRequest } from "../api";
import { getProjectStrings } from "./i18n";

export interface Project {
  project_id: string; name: string; description: string; role: string;
  group_code: string | null;
  channel: "reqflow" | "feishu" | "archived";
  state_version: number; message_count?: number; pending_count?: number;
}
export interface Member { member_id: string; display_name: string; role: string; account_id: string | null; active?: number; job_title?: string }
export interface Identity { member_id: string; tenant_key: string; external_user_id: string }
export interface ExternalChat { tenant_key: string; channel_id: string }
export interface ProjectDetail extends Project {
  members: Member[]; identities: Identity[]; external_chat: ExternalChat | null;
  memory: { summary: string; cursor: number; version: number } | null;
  workspace_path: string | null;
  workspace_network_access: boolean;
}
export interface ProjectExecution {
  execution_id: string; message_id: string; request: string; workspace_path: string;
  status: string; result: string | null; error: string | null; created_at: number;
  agent_id: string | null; native_run_id: string | null;
  tools: { type: string; tool_name?: string; preview?: string; ok?: boolean; error?: string }[];
}
export interface InboxMessage {
  seq: number; message_id: string; external_message_id: string; tenant_key: string;
  channel_id: string; sender_id: string; sender_name: string; member_id: string | null;
  display_name?: string; content: string; timestamp: number; received_at: number; trigger_kind: string;
  source_channel?: "reqflow" | "feishu";
}

export interface GroupMessage {
  seq: number; message_id: string; project_id: string; inbox_message_id: string | null;
  sender_id: string; sender_name: string; display_name?: string;
  kind: "user" | "assistant" | "system"; content: string; source_channel: string;
  run_id: string | null; created_at: number; trigger_kind?: string | null;
  client_key?: string | null; pending?: boolean;
}
export interface GroupFeed {
  messages: GroupMessage[]; has_more: boolean; next_cursor: number; oldest_cursor: number;
  viewer_account_id: string;
}
export interface GroupPostResult {
  message: GroupMessage; duplicate: boolean; run: Run | null; execution: ProjectExecution | null;
}
export interface Content {
  title: string; description: string; status: string; acceptance: string[];
  assignee?: string | null; level?: string | null; from_ref?: string | null; to_ref?: string | null;
}
export interface Item {
  kind: string; operation: string; target_ref: string | null; before: Content | null;
  after: Content | null; reason: string; source_refs: string[]; uncertainties: string[];
}
export interface Snapshot { summary: string; items: Item[]; uncertainties: string[] }
export interface ChangeSet {
  change_set_id: string; run_id: string; status: string; base_version: number;
  snapshot: string; snapshot_hash: string; created_at: number;
  item_reviews?: { item_index: number; decision: "approve" | "reject"; comment: string; reviewer_name: string; created_at: number }[];
  item_comments?: { comment_id: string; item_index: number; comment: string; author_name: string; created_at: number }[];
}
export interface Run {
  run_id: string; request: string; status: string; error: string | null; result: string | null;
  context?: string | null; created_at: number; delivery_status: string | null; delivery_error: string | null;
  calls?: AgentCall[];
}
export interface RunResult {
  summary: string; uncertainties: string[]; warnings?: string[]; items?: Item[];
  change_set_id: string | null; change_set_status: string | null;
}
export interface AgentCall {
  call_id: string; role: string; status: string; input: string; output: string | null;
  error: string | null; elapsed: number | null;
  native_agent_id?: string | null; native_run_id?: string | null;
}

export interface ProjectConnection {
  connection_id: string; other_project_id: string; other_name: string;
  requested_by_project: string; status: "pending" | "active" | "rejected" | "revoked";
}
export interface ProgressSnapshot {
  project_id: string; name: string; state_version: number; generated_at: number;
  counts: Record<string, number>; reason: string; objects_truncated: boolean;
  approved_objects: { object_id: string; kind: string; title: string; status: string; level?: string | null }[];
  analysis: { run_id: string; summary: string; change_set_id: string | null; authority: string } | null;
  member_report?: { summary: string; authority: string };
  work_items?: { item_id: string; title: string; status: string; priority: string; start_date: string | null; due_date: string | null }[];
  work_item_counts?: Record<string, number>;
  work_items_truncated?: boolean;
  query?: { query_id: string; question: string; requested_by_project: string };
  answer?: { summary: string; source_refs: string[] };
}
export interface ProgressQuery {
  query_id: string; source_project_id: string; target_project_id: string;
  source_name: string; target_name: string; question: string;
  status: "queued" | "summarizing" | "responding" | "answered" | "cancelled";
  created_at: number; answered_at: number | null; progress_id: string | null;
  response: ProgressSnapshot | null; delivery_status: string; delivery_error: string | null;
}
export interface ProgressFeed {
  own: ProgressSnapshot;
  received: { seq: number; source_ref: string; source_project_id: string; received_at: number; snapshot: ProgressSnapshot }[];
  next_cursor: number;
}
export interface ProjectEvent {
  seq: number; kind: string; status: string; created_at: number; run_id: string | null; payload: Record<string, unknown>;
}
export interface Delivery {
  outbox_id: string; channel: string; status: string; attempts: number; last_error: string | null;
}
export interface History {
  history_id: string; kind: string; operation: string; object_id: string; approved_by: string;
  before_content: string | null; after_content: string | null; source_refs: string; created_at: number;
}
export interface StateObject { object_id: string; kind: string; content: Content; source_refs: string[] }
export interface FeishuStatus { configured: boolean; connected: boolean; tenant_key: string; bot_identity_ready: boolean }
export interface InboxPage { messages: InboxMessage[]; has_more: boolean; next_cursor: number }

export class ProjectApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); this.name = "ProjectApiError"; }
}

export async function result<T>(request: Promise<ApiResult<T>>): Promise<T> {
  const response = await request;
  if (!response.ok || response.data == null) {
    const detail = (response.data as { detail?: unknown } | null)?.detail;
    const s = getProjectStrings().common;
    throw new ProjectApiError(
      typeof detail === "string" ? detail : response.status ? s.requestFailed(response.status) : s.networkUnavailable,
      response.status,
    );
  }
  return response.data;
}

export function call<T>(path = "", method = "GET", body?: unknown) {
  return result(projectRequest<T>(`/api/projects${path}`, method, body));
}
