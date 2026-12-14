import { projectCall } from "./collaboration-api";
import { getProjectStrings, projectLocale } from "./i18n";
import { CLIENT_HEADER } from "../api";

export interface DocumentSummary {
  page_id: string; title: string; version: number; member_access: "edit" | "comment" | "view";
  created_by: string; updated_by: string; updated_by_name: string; updated_at: number; created_at: number;
  can_edit: boolean; can_comment: boolean; can_suggest: boolean; can_manage: boolean; open_comments: number;
  parent_page_id: string | null; sort_order: number;
}
export interface DocumentRevision { version: number; title: string; created_at: number; updated_by_name: string }
export interface OnlineDocument extends DocumentSummary {
  content: string; revisions: DocumentRevision[]; viewer_account_id: string; viewer_display_name: string;
  collaboration_initialized: number;
}
export interface DocumentSnapshot { title: string; content: string; version: number }
export interface ReviewComment {
  comment_id: string; parent_id: string | null; body: string; quote: string; document_version: number;
  author_name: string; created_at: number; resolved: number; can_resolve: boolean;
  anchor_from: string | null; anchor_to: string | null;
}
export const documentPath = (pageId: string) => `/document-pages/${encodeURIComponent(pageId)}`;
export const documentCall = <T>(id: string, pageId: string, path = "", method = "GET", body?: unknown) =>
  projectCall<T>(id, `${documentPath(pageId)}${path}`, method, body);
export const documentTime = (time: number, lang = getProjectStrings().lang) =>
  new Date(time * 1000).toLocaleString(projectLocale(lang), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export interface DocumentAttachment {
  attachment_id: string; page_id: string; name: string; mime_type: string; size: number; created_at: number;
}

export async function uploadDocumentAttachment(id: string, pageId: string, file: File) {
  const body = new FormData();
  body.append("file", file);
  const response = await fetch(`/api/projects/${encodeURIComponent(id)}${documentPath(pageId)}/attachments`, {
    method: "POST", headers: { [CLIENT_HEADER]: "web" }, body,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : getProjectStrings().common.uploadFailedStatus(response.status));
  return result as DocumentAttachment;
}
