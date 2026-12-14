import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { call, type Project } from "./api";
import { useProjectStrings } from "./i18n";

export function GroupNumber({ code }: { code: string | null }) {
  const s = useProjectStrings();
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  if (!code) return null;
  return <div className="project-group-number"><button type="button" className="btn" aria-label={s.groupAccess.copyCode} onClick={() => {
    void navigator.clipboard.writeText(code).then(() => { setCopied(true); setError(""); }).catch(() => setError(s.groupAccess.copyFailed));
  }}>{copied ? s.groupAccess.copied : s.groupAccess.groupCodeLabel} <strong>{code}</strong></button>{error && <span role="alert">{error}</span>}</div>;
}

export function JoinGroup({ onClose, onJoined }: { onClose: () => void; onJoined: (project: Project) => Promise<void> }) {
  const s = useProjectStrings();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function join(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError("");
    try {
      const project = await call<Project>("/join", "POST", { group_code: code.trim() });
      await onJoined(project);
      onClose();
    } catch (e) { setError(e instanceof Error ? e.message : s.groupAccess.joinFailed); }
    finally { setBusy(false); }
  }
  return <Dialog title={s.groupAccess.joinByCodeTitle} busy={busy} onClose={onClose}><form className="project-form" onSubmit={join}>
    <label>{s.groupAccess.groupCodeLabel}<input aria-label={s.groupAccess.groupCodeInputAria} value={code} onChange={e => setCode(e.target.value)} inputMode="numeric" pattern="[1-9][0-9]{7}" minLength={8} maxLength={8} required autoFocus placeholder={s.groupAccess.groupCodePlaceholder} /></label>
    {error && <p className="project-error" role="alert">{error}</p>}
    <button className="btn primary" disabled={busy}>{busy ? s.groupAccess.joining : s.groupAccess.joinBtn}</button>
  </form></Dialog>;
}
