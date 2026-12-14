import { useState } from "react";
import { documentCall, documentPath, documentTime, type ReviewComment } from "./document-api";
import type { RelativeAnchor } from "./DocumentEditor";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

interface Props {
  id: string; pageId: string; revision: number; version: number; canComment: boolean;
  quote: (RelativeAnchor & { text: string; version: number }) | null; onClearQuote: () => void;
  onLocate: (anchor: RelativeAnchor, quote: string) => boolean;
  onAnchorExists: (anchor: RelativeAnchor, quote: string) => boolean;
}

export function DocumentComments({ id, pageId, revision, version, canComment, quote, onClearQuote, onLocate, onAnchorExists }: Props) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ comments: ReviewComment[] }>(id, `${documentPath(pageId)}/comments`, revision);
  const { data: memberData } = useCollaboration<{ members: { member_id: string; account_id: string | null; display_name: string; active: number }[] }>(id, "/members", revision);
  const action = useProjectAction(refresh);
  const [body, setBody] = useState("");
  const [reply, setReply] = useState<string | null>(null);
  const [showResolved, setShowResolved] = useState(false);
  const [mentions, setMentions] = useState<string[]>([]);
  const comments = data?.comments ?? [];
  const threads = comments.filter(comment => !comment.parent_id && (!!comment.resolved === showResolved));
  async function send() {
    const okay = await action.act(() => documentCall(id, pageId, "/comments", "POST", {
      body, version: !reply && quote ? quote.version : version, quote: !reply && quote ? quote.text : "", parent_id: reply,
      anchor_from: !reply && quote ? quote.anchor_from : null,
      anchor_to: !reply && quote ? quote.anchor_to : null,
      mentions,
    }));
    if (okay) { setBody(""); setReply(null); setMentions([]); onClearQuote(); }
  }
  return <section className="document-review" aria-label={s.documentComments.aria}><header><h3>{s.documentComments.title}</h3><span>{s.documentComments.openCount(comments.filter(comment => !comment.parent_id && !comment.resolved).length)}</span></header>
    <div className="document-review-tabs" aria-label={s.documentComments.filterAria}><button type="button" aria-pressed={!showResolved} onClick={() => setShowResolved(false)}>{s.documentComments.openFilter}</button><button type="button" aria-pressed={showResolved} onClick={() => setShowResolved(true)}>{s.documentComments.resolvedFilter}</button></div>
    {(error || action.error) && <p className="project-error" role="alert">{error || action.error}</p>}
    {!data && !error && <p className="collab-meta">{s.documentComments.loading}</p>}
    {data && !threads.length && <p className="document-review-empty">{showResolved ? s.documentComments.emptyResolved : s.documentComments.emptyOpen}</p>}
    <div className="document-threads">{threads.map(thread => <article className="document-thread" key={thread.comment_id}>
      <div className="document-comment-meta"><strong>{thread.author_name}</strong><time>{documentTime(thread.created_at, s.lang)}</time></div>
      {thread.quote && <button type="button" className="document-anchor-quote" disabled={!thread.anchor_from || !thread.anchor_to} onClick={() => thread.anchor_from && thread.anchor_to && onLocate({ anchor_from: thread.anchor_from, anchor_to: thread.anchor_to }, thread.quote)}>{thread.quote}<small>{thread.anchor_from && thread.anchor_to && !onAnchorExists({ anchor_from: thread.anchor_from, anchor_to: thread.anchor_to }, thread.quote) ? s.documentComments.anchorRemoved : s.documentComments.quotedVersion(thread.document_version)}</small></button>}
      <p>{thread.body}</p>
      {comments.filter(comment => comment.parent_id === thread.comment_id).map(comment => <div className="document-reply" key={comment.comment_id}><div className="document-comment-meta"><strong>{comment.author_name}</strong><time>{documentTime(comment.created_at, s.lang)}</time></div><p>{comment.body}</p></div>)}
      <div className="document-thread-actions">{canComment && !thread.resolved && <button className="document-text-button" type="button" onClick={() => { setReply(thread.comment_id); setBody(""); }}>{s.documentComments.replyBtn}</button>}
        {thread.can_resolve && <button type="button" className="document-text-button" disabled={action.busy} onClick={() => void action.act(() => documentCall(id, pageId, `/comments/${thread.comment_id}`, "PATCH", { resolved: !thread.resolved }))}>{thread.resolved ? s.documentComments.reopenBtn : s.documentComments.resolveBtn}</button>}</div>
    </article>)}</div>
    {canComment ? <form className="document-comment-form" onSubmit={event => { event.preventDefault(); void send(); }}>
      {reply ? <div className="document-quote-label">{s.documentComments.replyLabel} {comments.find(comment => comment.comment_id === reply)?.author_name}<button type="button" className="document-text-button" onClick={() => setReply(null)}>{s.documentComments.cancelReply}</button></div>
        : quote && <blockquote>{quote.text}<button type="button" className="document-text-button" onClick={onClearQuote}>{s.documentComments.cancelQuote}</button></blockquote>}
      <textarea aria-label={reply ? s.documentComments.replyContentAria : s.documentComments.commentContentAria} placeholder={reply ? s.documentComments.replyPlaceholder : s.documentComments.commentPlaceholder} required maxLength={4000} rows={4} value={body} onChange={event => setBody(event.target.value)} />
      {!reply && <label className="document-mention-select">{s.documentComments.notifyMembersLabel}<select multiple aria-label={s.documentComments.notifyMembersAria} value={mentions} onChange={event => setMentions(Array.from(event.currentTarget.selectedOptions, option => option.value))}>
        {(memberData?.members ?? []).filter(member => member.active && member.account_id).map(member => <option value={member.account_id!} key={member.member_id}>@{member.display_name}</option>)}
      </select></label>}
      <button type="submit" className="btn primary" disabled={action.busy || !body.trim()}>{action.busy ? s.documentComments.sendingBtn : reply ? s.documentComments.sendReplyBtn : s.documentComments.postCommentBtn}</button>
    </form> : <p className="collab-meta">{s.documentComments.cannotCommentHint}</p>}
  </section>;
}
