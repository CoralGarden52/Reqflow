import { useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import { call, type Project } from "./api";

export function GroupNumber({ code }: { code: string | null }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  if (!code) return null;
  return <div className="project-group-number"><button type="button" className="btn" aria-label="复制群号" onClick={() => {
    void navigator.clipboard.writeText(code).then(() => { setCopied(true); setError(""); }).catch(() => setError("复制失败，请手动复制群号"));
  }}>{copied ? "已复制" : "群号"} <strong>{code}</strong></button>{error && <span role="alert">{error}</span>}</div>;
}

export function JoinGroup({ onClose, onJoined }: { onClose: () => void; onJoined: (project: Project) => Promise<void> }) {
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
    } catch (e) { setError(e instanceof Error ? e.message : "加入群聊失败"); }
    finally { setBusy(false); }
  }
  return <Dialog title="通过群号加入" onClose={onClose}><form className="project-form" onSubmit={join}>
    <label>群号<input aria-label="群号" value={code} onChange={e => setCode(e.target.value)} inputMode="numeric" pattern="[1-9][0-9]{7}" minLength={8} maxLength={8} required autoFocus placeholder="输入 8 位群号" /></label>
    {error && <p className="project-error" role="alert">{error}</p>}
    <button className="btn primary" disabled={busy}>{busy ? "正在加入…" : "加入群聊"}</button>
  </form></Dialog>;
}
