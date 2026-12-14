import { useCallback, useEffect, useRef, useState } from "react";
import { Editor } from "@tiptap/core";
import { prosemirrorToYXmlFragment } from "@tiptap/y-tiptap";
import { IndexeddbPersistence } from "y-indexeddb";
import { WebsocketProvider } from "y-websocket";
import * as Y from "yjs";
import { documentCall, type OnlineDocument } from "./document-api";
import { documentExtensions } from "./document-extensions";
import { getProjectStrings } from "./i18n";

export type DocumentSyncStatus = "loading" | "connecting" | "online" | "offline" | "pending" | "readonly" | "error";

interface Room {
  doc: Y.Doc;
  provider: WebsocketProvider;
  user: { name: string; color: string };
}

function encodeBase64(value: Uint8Array) {
  let binary = "";
  for (let offset = 0; offset < value.length; offset += 0x8000) {
    binary += String.fromCharCode(...value.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

function decodeBase64(value: string) {
  return Uint8Array.from(atob(value), char => char.charCodeAt(0));
}

function userColor(value: string) {
  const colors = ["#2f6fdb", "#b44f76", "#16806b", "#8a58b4", "#b46628"];
  let hash = 0;
  for (const char of value) hash = (hash * 31 + char.charCodeAt(0)) | 0;
  return colors[Math.abs(hash) % colors.length];
}

function sameState(left: Uint8Array, right: Uint8Array) {
  return left.length === right.length && left.every((byte, index) => byte === right[index]);
}

function markdownUpdate(content: string) {
  const editor = new Editor({
    element: document.createElement("div"),
    extensions: documentExtensions(),
    content,
    contentType: "markdown",
    editable: false,
  });
  const doc = new Y.Doc();
  prosemirrorToYXmlFragment(editor.state.doc, doc.getXmlFragment("default"));
  const update = Y.encodeStateAsUpdate(doc);
  editor.destroy();
  doc.destroy();
  return update;
}

export function useYjsDocument({ id, pageId, accountId, displayName, initialContent, canEdit }: {
  id: string; pageId: string; accountId: string; displayName: string; initialContent: string; canEdit: boolean;
}) {
  const [room, setRoom] = useState<Room | null>(null);
  const [status, setStatus] = useState<DocumentSyncStatus>("loading");
  const [error, setError] = useState("");
  const [version, setVersion] = useState<number | null>(null);
  const latestContent = useRef(initialContent);
  const initialContentRef = useRef(initialContent);
  const pendingProjection = useRef(false);
  const projectionVector = useRef<Uint8Array | null>(null);
  const projectionTimer = useRef<number | null>(null);
  const flushProjection = useRef<(() => void) | null>(null);
  const projectionBusy = useRef(false);

  useEffect(() => {
    let active = true;
    let persistence: IndexeddbPersistence | null = null;
    let provider: WebsocketProvider | null = null;
    let doc: Y.Doc | null = null;
    const handleOffline = () => {
      provider?.disconnect();
      setStatus("offline");
    };
    const handleOnline = () => provider?.connect();
    window.addEventListener("offline", handleOffline);
    window.addEventListener("online", handleOnline);
    setRoom(null);
    setStatus("loading");
    setError("");
    setVersion(null);

    async function connect() {
      doc = new Y.Doc();
      if (canEdit) {
        persistence = new IndexeddbPersistence(`reqflow-document:${accountId}:${id}:${pageId}`, doc);
        await persistence.whenSynced;
        if (!active) return;
      }

      const localFragment = doc.getXmlFragment("default");
      const update = !canEdit ? Y.encodeStateAsUpdate(doc)
        : localFragment.length > 0 ? Y.encodeStateAsUpdate(doc) : markdownUpdate(initialContentRef.current);
      const initialized = await documentCall<{ accepted: boolean; initialized: boolean; state_update?: string }>(
        id, pageId, "/collaboration/initialize", "POST", { state_update: encodeBase64(update) },
      );
      if (!initialized.initialized) {
        if (!active) return;
        setStatus("readonly");
        return;
      }
      const authoritativeUpdate = initialized.accepted ? update : decodeBase64(initialized.state_update!);
      const authoritative = new Y.Doc();
      Y.applyUpdate(authoritative, authoritativeUpdate);
      projectionVector.current = Y.encodeStateVector(authoritative);
      Y.applyUpdate(doc, authoritativeUpdate);
      authoritative.destroy();

      const socketUrl = `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}/api/projects/${encodeURIComponent(id)}/document-pages/collaboration`;
      provider = new WebsocketProvider(socketUrl, pageId, doc);
      const user = { name: displayName, color: userColor(accountId) };
      provider.awareness.setLocalStateField("user", user);
      provider.on("status", ({ status: state }) => {
        if (!active) return;
        if (state === "disconnected") setStatus("offline");
        else setStatus("connecting");
      });
      provider.on("sync", synced => {
        if (!active || !synced) return;
        setStatus(pendingProjection.current ? "pending" : "online");
        if (pendingProjection.current) flushProjection.current?.();
      });
      provider.on("closed", event => {
        if (!active || event.code < 4400) return;
        setStatus("readonly");
        setError(event.reason || getProjectStrings().useYjs.permissionClosed);
      });
      if (!active) {
        provider.destroy();
        return;
      }
      setRoom({ doc, provider, user });
      setStatus("connecting");
    }

    void connect().catch(reason => {
      if (!active) return;
      setStatus("error");
      setError(reason instanceof Error ? reason.message : getProjectStrings().useYjs.initFailed);
    });
    return () => {
      active = false;
      window.removeEventListener("offline", handleOffline);
      window.removeEventListener("online", handleOnline);
      if (projectionTimer.current !== null) window.clearTimeout(projectionTimer.current);
      flushProjection.current = null;
      provider?.destroy();
      void persistence?.destroy();
      doc?.destroy();
    };
  }, [accountId, canEdit, displayName, id, pageId]);

  const projectContent = useCallback((content: string) => {
    latestContent.current = content;
    pendingProjection.current = true;
    setStatus("pending");
    if (projectionTimer.current !== null) window.clearTimeout(projectionTimer.current);
    projectionTimer.current = window.setTimeout(() => flushProjection.current?.(), 700);
  }, []);

  useEffect(() => {
    if (!room) return;
    async function flush() {
      if (!room || !canEdit || !room.provider.synced || projectionBusy.current || !projectionVector.current) return;
      projectionBusy.current = true;
      const stateVector = Y.encodeStateVector(room.doc);
      const stateUpdate = Y.encodeStateAsUpdate(room.doc, projectionVector.current);
      try {
        const saved = await documentCall<OnlineDocument>(id, pageId, "/projection", "PUT", {
          content: latestContent.current,
          state_update: encodeBase64(stateUpdate),
          state_vector: encodeBase64(stateVector),
        });
        projectionVector.current = stateVector;
        pendingProjection.current = !sameState(stateVector, Y.encodeStateVector(room.doc));
        setVersion(saved.version);
        setError("");
        setStatus(pendingProjection.current ? "pending" : "online");
        if (pendingProjection.current) {
          projectionTimer.current = window.setTimeout(() => flushProjection.current?.(), 100);
        }
      } catch (reason) {
        const statusCode = (reason as { status?: number }).status;
        if (statusCode === 409) {
          setStatus("pending");
          if (projectionTimer.current !== null) window.clearTimeout(projectionTimer.current);
          projectionTimer.current = window.setTimeout(() => flushProjection.current?.(), 600);
        } else if (statusCode === 403 || statusCode === 404) {
          setStatus("readonly");
          room.provider.disconnect();
          setError(reason instanceof Error ? reason.message : getProjectStrings().useYjs.permissionChanged);
        } else {
          setStatus("offline");
          setError(reason instanceof Error ? reason.message : getProjectStrings().useYjs.projectionRetry);
        }
      } finally {
        projectionBusy.current = false;
      }
    }
    flushProjection.current = () => { void flush(); };
    if (pendingProjection.current && room.provider.synced) flushProjection.current();
    return () => { flushProjection.current = null; };
  }, [canEdit, id, pageId, room]);

  return { room, status, error, version, setVersion, projectContent };
}
