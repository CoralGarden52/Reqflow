import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useParams } from "react-router";
import { documentTime, type DocumentAttachment } from "./document-api";
import { useProjectStrings } from "./i18n";
import "./documents.css";

interface SharedDocument {
  page_id: string; title: string; content: string; updated_at: number; attachments: DocumentAttachment[];
}

export default function SharedDocumentPage() {
  const s = useProjectStrings();
  const { token = "" } = useParams();
  const [document, setDocument] = useState<SharedDocument | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void fetch(`/api/public-documents/${encodeURIComponent(token)}`).then(async response => {
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : s.sharedDocument.unavailable);
      if (active) setDocument(result as SharedDocument);
    }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : s.sharedDocument.unavailable); });
    return () => { active = false; };
  }, [token, s.sharedDocument.unavailable]);

  const attachmentUrl = (id: string) => `/api/public-documents/${encodeURIComponent(token)}/attachments/${encodeURIComponent(id)}`;
  const transformUrl = (url: string) => {
    const match = url.match(/\/document-pages\/[^/]+\/attachments\/([^/?#]+)/);
    if (match) return attachmentUrl(decodeURIComponent(match[1]));
    return /^(https?:|mailto:|tel:|\/|#)/i.test(url) ? url : "";
  };

  return <main className="document-hub shared-document-page"><div className="shared-document-shell">
    {!document && !error && <p className="document-loading" role="status">{s.sharedDocument.loading}</p>}
    {error && <section className="document-welcome"><span className="document-welcome-icon" /><h1>{s.sharedDocument.errorTitle}</h1><p>{error}</p></section>}
    {document && <article className="document-paper"><header className="document-title-area"><span className="document-kicker">{s.sharedDocument.kicker}</span><h1>{document.title}</h1><p className="document-byline">{s.sharedDocument.updatedAt(documentTime(document.updated_at, s.lang))}<span>{s.sharedDocument.readonlyBadge}</span></p></header>
      <div className="document-prose"><ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={transformUrl}>{document.content}</ReactMarkdown></div>
      {document.attachments.length > 0 && <section className="shared-document-attachments" aria-label={s.sharedDocument.attachmentsAria}><h2>{s.sharedDocument.attachmentsTitle}</h2>{document.attachments.map(file => <a key={file.attachment_id} href={attachmentUrl(file.attachment_id)}>{file.name}</a>)}</section>}
    </article>}
  </div></main>;
}
