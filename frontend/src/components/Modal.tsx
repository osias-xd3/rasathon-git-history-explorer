import { useEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

/** Native modal supplies focus containment, Escape handling and inert background. */
export function Modal({ open, title, onClose, children, className = '' }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode; className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!open || !ref.current) return;
    const dialog = ref.current;
    const previous = document.activeElement as HTMLElement | null;
    dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
      if (previous?.isConnected) previous.focus();
    };
  }, [open]);
  if (!open) return null;
  return (
    <dialog ref={ref} className={`gw-modal ${className}`} aria-label={title}
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="gw-modal-inner">
        <header className="gw-modal-heading"><h2>{title}</h2><button type="button" className="gw-icon-button" onClick={onClose} aria-label={`Close ${title}`}><X size={18} /></button></header>
        <div className="gw-modal-body">{children}</div>
      </div>
    </dialog>
  );
}
