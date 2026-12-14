import { useStrings } from "../i18n";
import { useLayoutEffect, useState } from "react";
import { createPortal } from "react-dom";
import { closeConfirm, useAppState } from "../store";
import { ModalOverlay } from "./Dialog";

export function Toast() {
  const s = useAppState();
  const [container, setContainer] = useState<Element>(document.body);
  const visible = s.toast.show;
  useLayoutEffect(() => {
    if (!visible) return;
    const updateContainer = () => {
      const dialogs = document.querySelectorAll("dialog[open]");
      setContainer(dialogs.item(dialogs.length - 1) ?? document.body);
    };
    updateContainer();
    const observer = new MutationObserver(updateContainer);
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["open"] });
    return () => observer.disconnect();
  }, [visible]);
  if (!s.toast.show) return null;
  return createPortal(<div className="toast show" role="status">{s.toast.msg}</div>, container);
}

/** The single confirmation dialog. Everything destructive routes through
 *  `askConfirm` so a delete never depends on the browser's native prompt. */
export function ConfirmDialog() {
  const s = useAppState();
  const S = useStrings();
  if (!s.confirm.open) return null;
  const run = () => {
    const fn = s.confirm.onOk;
    closeConfirm();
    fn?.();
  };
  return (
    <ModalOverlay className="confirm-overlay open" label={s.confirm.title} onClose={closeConfirm}>
      <div className="confirm-modal" onClick={(e) => e.stopPropagation()}>
        <h3>{s.confirm.title}</h3>
        <p>{s.confirm.msg}</p>
        <div className="confirm-actions">
          <button className="dp-btn" autoFocus onClick={closeConfirm}>{S.common.cancel}</button>
          <button className="dp-btn danger" onClick={run}>{s.confirm.okLabel || S.common.delete}</button>
        </div>
      </div>
    </ModalOverlay>
  );
}
