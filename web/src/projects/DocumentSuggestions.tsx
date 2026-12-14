import { useState } from "react";
import { documentCall, documentPath, documentTime } from "./document-api";
import type { RelativeAnchor } from "./DocumentEditor";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

export interface DocumentSuggestionItem {
  suggestion_id: string; anchor_from: string; anchor_to: string; quote: string; replacement: string;
  author_name: string; created_at: number; status: "pending" | "accepted" | "rejected";
}

export function DocumentSuggestions({ id, pageId, revision, canSuggest, canEdit, quote, onClearQuote, onLocate, onApply }: {
  id: string; pageId: string; revision: number; canSuggest: boolean; canEdit: boolean;
  quote: (RelativeAnchor & { text: string; version: number }) | null; onClearQuote: () => void;
  onLocate: (suggestion: DocumentSuggestionItem) => boolean; onApply: (suggestion: DocumentSuggestionItem) => boolean;
}) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ suggestions: DocumentSuggestionItem[] }>(id, `${documentPath(pageId)}/suggestions`, revision);
  const action = useProjectAction(refresh);
  const [replacement, setReplacement] = useState("");
  const [showHistory, setShowHistory] = useState(false);
  const suggestions = data?.suggestions ?? [];
  const visible = suggestions.filter(item => showHistory ? item.status !== "pending" : item.status === "pending");

  async function submit() {
    if (!quote) return;
    const created = await action.act(() => documentCall(id, pageId, "/suggestions", "POST", {
      anchor_from: quote.anchor_from, anchor_to: quote.anchor_to, quote: quote.text, replacement,
    }));
    if (created) { setReplacement(""); onClearQuote(); }
  }

  async function resolve(suggestion: DocumentSuggestionItem, status: "accepted" | "rejected") {
    if (status === "accepted" && (!onLocate(suggestion) || !onApply(suggestion))) {
      throw new Error(s.documentSuggestions.applyFailedFallback);
    }
    await documentCall(id, pageId, `/suggestions/${suggestion.suggestion_id}`, "PATCH", { status });
  }

  return <section className="document-review" aria-label={s.documentSuggestions.aria}><header><h3>{s.documentSuggestions.title}</h3><span>{s.documentSuggestions.pendingCount(suggestions.filter(item => item.status === "pending").length)}</span></header>
    <div className="document-review-tabs" aria-label={s.documentSuggestions.filterAria}><button type="button" aria-pressed={!showHistory} onClick={() => setShowHistory(false)}>{s.documentSuggestions.pendingFilter}</button><button type="button" aria-pressed={showHistory} onClick={() => setShowHistory(true)}>{s.documentSuggestions.handledFilter}</button></div>
    {(error || action.error) && <p className="project-error" role="alert">{error || action.error}</p>}
    {!data && !error && <p className="collab-meta">{s.documentSuggestions.loading}</p>}
    {data && !visible.length && <p className="document-review-empty">{showHistory ? s.documentSuggestions.emptyHandled : s.documentSuggestions.emptyPending}</p>}
    <div className="document-threads">{visible.map(suggestion => <article className="document-thread" key={suggestion.suggestion_id}>
      <div className="document-comment-meta"><strong>{suggestion.author_name}</strong><time>{documentTime(suggestion.created_at, s.lang)}</time></div>
      <button type="button" className="document-anchor-quote" onClick={() => onLocate(suggestion)}>{suggestion.quote || s.documentSuggestions.anchorRemoved}</button>
      <p className="document-suggestion-replacement">{s.documentSuggestions.replaceWith}{suggestion.replacement || s.documentSuggestions.deleteSelection}</p>
      {suggestion.status !== "pending" ? <span className="collab-meta">{suggestion.status === "accepted" ? s.documentSuggestions.accepted : s.documentSuggestions.rejected}</span>
        : canEdit && <div className="document-thread-actions"><button type="button" className="document-text-button" disabled={action.busy} onClick={() => void action.act(() => resolve(suggestion, "rejected"))}>{s.documentSuggestions.rejectBtn}</button>
          <button type="button" className="document-text-button" disabled={action.busy} onClick={() => void action.act(() => resolve(suggestion, "accepted"))}>{s.documentSuggestions.acceptBtn}</button></div>}
    </article>)}</div>
    {canSuggest && <form className="document-comment-form" onSubmit={event => { event.preventDefault(); void submit(); }}>
      {quote ? <blockquote>{quote.text}<button type="button" className="document-text-button" onClick={onClearQuote}>{s.documentSuggestions.cancelQuote}</button></blockquote>
        : <p className="document-quote-label">{s.documentSuggestions.selectTextHint}</p>}
      <textarea aria-label={s.documentSuggestions.replacementLabel} placeholder={s.documentSuggestions.replacementPlaceholder} maxLength={4000} rows={3} value={replacement} onChange={event => setReplacement(event.target.value)} />
      <button type="submit" className="btn primary" disabled={!quote || action.busy}>{s.documentSuggestions.submitBtn}</button>
    </form>}
  </section>;
}
