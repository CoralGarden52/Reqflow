import { type ApiResult, projectRequest } from "../api";

export interface Project {
  project_id: string; name: string; description: string; role: string;
  state_version: number; message_count?: number; pending_count?: number;
}
export interface Member { member_id: string; display_name: string; role: string; account_id: string | null }
export interface Identity { member_id: string; tenant_key: string; external_user_id: string }
export interface Binding { tenant_key: string; channel_id: string }
export interface ProjectDetail extends Project {
  members: Member[]; identities: Identity[]; binding: Binding | null;
  memory: { summary: string; cursor: number; version: number } | null;
}
export interface InboxMessage {
  seq: number; message_id: string; external_message_id: string; tenant_key: string;
  channel_id: string; sender_id: string; sender_name: string; member_id: string | null;
  display_name?: string; content: string; timestamp: number; received_at: number; trigger_kind: string;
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
}
export interface Run {
  run_id: string; request: string; status: string; error: string | null; result: string | null;
  context?: string | null; created_at: number; delivery_status: string | null; delivery_error: string | null;
  calls?: AgentCall[];
}
export interface AgentCall {
  call_id: string; role: string; status: string; input: string; output: string | null;
  error: string | null; elapsed: number | null;
}
export interface History {
  history_id: string; kind: string; operation: string; object_id: string; approved_by: string;
  before_content: string | null; after_content: string | null; source_refs: string; created_at: number;
}
export interface StateObject { object_id: string; kind: string; content: Content; source_refs: string[] }
export interface FeishuStatus { configured: boolean; connected: boolean; tenant_key: string; bot_identity_ready: boolean }
export interface InboxPage { messages: InboxMessage[]; has_more: boolean; next_cursor: number }

export async function result<T>(request: Promise<ApiResult<T>>): Promise<T> {
  const response = await request;
  if (!response.ok || response.data == null) {
    const detail = (response.data as { detail?: unknown } | null)?.detail;
    throw new Error(typeof detail === "string" ? detail : `请求失败 (${response.status || "网络连接不可用"})`);
  }
  return response.data;
}

export function call<T>(path = "", method = "GET", body?: unknown) {
  return result(projectRequest<T>(`/api/projects${path}`, method, body));
}

export const kinds: Record<string, string> = {
  requirement: "需求", decision: "决策", dependency: "依赖", risk: "风险", task: "任务", open_question: "待确认",
};
export const statuses: Record<string, string> = {
  queued: "等待整理", running: "正在分析", succeeded: "已完成", failed: "失败",
  pending_review: "待审批", applied: "已生效", rejected: "已驳回", stale: "已过期",
};
