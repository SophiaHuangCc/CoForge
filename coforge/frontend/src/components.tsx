import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { initials } from "./api";

export function Dialog({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const pressedOutside = useRef(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  // A field if there is one, or the dialog itself. On Close, a keystroke meant for a field goes nowhere,
  // and one more Enter or Space closes the dialog, along with the only copy of a credential.
  function settle() {
    (ref.current?.querySelector<HTMLElement>('input:not([type="checkbox"]):not([type="file"]),textarea,select') || ref.current)?.focus();
  }
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        ref.current?.querySelectorAll<HTMLElement>(
          'button:not([disabled]),input,textarea,select,a[href],[tabindex="0"]',
        ) || [],
      );
    settle();
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
      }
      if (e.key === "Tab") {
        const all = focusable(),
          first = all[0],
          last = all[all.length - 1];
        if (!ref.current?.contains(document.activeElement) || document.activeElement === ref.current) {
          e.preventDefault();
          (e.shiftKey ? last : first)?.focus();
          return;
        }
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    }
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("keydown", key);
      previous?.focus();
    };
  }, []);
  useEffect(() => {
    if (!ref.current?.contains(document.activeElement)) settle();
  }, [title]);
  return (
    <div
      className="overlay"
      // A drag that starts inside and ends out here clicks the overlay too: selecting text must not close this.
      onMouseDown={(e) => {
        pressedOutside.current = e.target === e.currentTarget;
      }}
      onMouseUp={(e) => {
        if (e.target !== e.currentTarget) pressedOutside.current = false;
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && pressedOutside.current) onClose();
        pressedOutside.current = false;
      }}
    >
      <div
        ref={ref}
        tabIndex={-1}
        className={"dialog " + (wide ? "wide" : "")}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <button
          className="icon-button close"
          aria-label="Close dialog"
          onClick={onClose}
        >
          <X size={20} />
        </button>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  );
}
export function Avatar({ id }: { id: string }) {
  // A stable colour per person, so a name reads the same everywhere.
  const mint = [...id].reduce((sum, c) => sum + c.charCodeAt(0), 0) % 2 === 1;
  return (
    <span aria-hidden="true" className={"avatar " + (id === "weiwei" || (id !== "sophia" && mint) ? "mint" : "")}>
      {initials(id)}
    </span>
  );
}
