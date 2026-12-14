import { useLayoutEffect, useRef, type ReactNode } from "react";
import { IconClose } from "../icons";
import { useStrings } from "../i18n";

export function ModalOverlay({ className, label, onClose, children }: {
  className: string; label: string; onClose: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const previousFocus = useRef(document.activeElement instanceof HTMLElement ? document.activeElement : null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => { dialog.close(); if (previousFocus.current?.isConnected) previousFocus.current.focus(); };
  }, []);
  return <dialog ref={ref} className={`modal-overlay ${className}`} aria-label={label} aria-modal="true"
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    {children}
  </dialog>;
}

/** A labelled overlay. ConfirmDialog stays for destructive yes/no; this one
 *  is for forms (add user, change password) that need more than a sentence. */
export function Dialog({
  title, onClose, footer, children, wide, busy = false,
}: {
  title: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
  wide?: boolean;
  busy?: boolean;
}) {
  const S = useStrings();
  const close = () => { if (!busy) onClose(); };
  return (
    <ModalOverlay className="dlg-overlay open" label={title} onClose={close}>
      <div className={"dlg" + (wide ? " wide" : "")} onClick={(e) => e.stopPropagation()}>
        <div className="dlg-head">
          <h3>{title}</h3>
          <button type="button" className="ib" aria-label={S.common.close} disabled={busy} onClick={close}><IconClose /></button>
        </div>
        <div className="dlg-body" aria-busy={busy}><fieldset className="dlg-fields" disabled={busy}>{children}</fieldset></div>
        {footer && <div className="dlg-foot">{footer}</div>}
      </div>
    </ModalOverlay>
  );
}

export function Field({
  label, required, hint, error, children,
}: {
  label: string;
  required?: boolean;
  hint?: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <label className={"fld" + (error ? " has-error" : "")}>
      <span className="fld-label">
        {label}{required && <span className="fld-req">*</span>}
      </span>
      {children}
      {error ? <span className="fld-err" role="alert">{error}</span>
        : hint ? <span className="fld-hint">{hint}</span> : null}
    </label>
  );
}
