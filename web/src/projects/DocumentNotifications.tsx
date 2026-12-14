import { useEffect } from "react";
import { documentCall, documentPath, documentTime } from "./document-api";
import { useProjectStrings } from "./i18n";
import { useCollaboration, useProjectAction } from "./useCollaboration";

interface Notice {
  notification_id: string; page_id: string; kind: string; message: string; created_at: number;
  read_at: number | null; title: string;
}

export function DocumentNotifications({ id, pageId, revision, onOpenPage }: {
  id: string; pageId: string; revision: number; onOpenPage: (pageId: string) => void;
}) {
  const s = useProjectStrings();
  const { data, error, refresh } = useCollaboration<{ notifications: Notice[] }>(id, `${documentPath(pageId)}/notifications`, revision);
  const action = useProjectAction(refresh);
  const notices = data?.notifications ?? [];
  const unread = notices.some(notice => notice.read_at === null);

  useEffect(() => {
    if (unread) void action.act(() => documentCall(id, pageId, "/notifications/read", "POST", {}));
  }, [id, pageId, unread]);

  return <section className="document-review" aria-label={s.documentNotifications.aria}><header><h3>{s.documentNotifications.title}</h3><span>{s.documentNotifications.unreadCount(notices.filter(notice => notice.read_at === null).length)}</span></header>
    {(error || action.error) && <p className="project-error" role="alert">{error || action.error}</p>}
    {data && !notices.length && <p className="document-review-empty">{s.documentNotifications.empty}</p>}
    <div className="document-notification-list">{notices.map(notice => <button type="button" key={notice.notification_id} data-unread={notice.read_at === null} onClick={() => onOpenPage(notice.page_id)}>
      <strong>{notice.title}</strong><span>{notice.message}</span><time>{documentTime(notice.created_at, s.lang)}</time>
    </button>)}</div>
  </section>;
}
