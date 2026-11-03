import { useEffect, useRef } from "react";
import {
  Check,
  Copy,
  FileText,
  GitBranch,
  Lightbulb,
  CircleHelp,
  Target,
  ShieldCheck,
  X,
} from "lucide-react";
import { person, time } from "./api";
import type { Knowledge } from "./types";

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
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        ref.current?.querySelectorAll<HTMLElement>(
          'button:not([disabled]),input,textarea,select,a[href],[tabindex="0"]',
        ) || [],
      );
    focusable()[0]?.focus();
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
      }
      if (e.key === "Tab") {
        const all = focusable(),
          first = all[0],
          last = all[all.length - 1];
        if (!ref.current?.contains(document.activeElement)) {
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
    if (!ref.current?.contains(document.activeElement))
      ref.current
        ?.querySelector<HTMLElement>(
          "button:not([disabled]),input,textarea,select",
        )
        ?.focus();
  }, [title]);
  return (
    <div
      className="overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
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
export function Avatar({ id, agent = false }: { id: string; agent?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={
        "avatar " +
        (id === "weiwei" ? "mint" : "") +
        (agent ? " agent-avatar" : "")
      }
    >
      {agent ? <GitBranch size={16} /> : id === "weiwei" ? "WW" : "SH"}
    </span>
  );
}
export function Badge({ value }: { value: string }) {
  const labels: Record<string, string> = {
    awaiting_first_update: "Not verified",
    recent: "Recently connected",
    stale: "No recent signal",
    active: "Active",
    published_updates: "Selected updates",
    human_discussion: "Human discussion",
    synthetic_example: "Synthetic example",
  };
  return (
    <span className={"badge " + value}>
      {value === "confirmed" && <Check size={11} />}{" "}
      {labels[value] || value.replaceAll("_", " ")}
    </span>
  );
}
const icons: Record<string, typeof GitBranch> = {
  decision: GitBranch,
  discovery: Lightbulb,
  question: CircleHelp,
  goal: Target,
  assumption: ShieldCheck,
};
export function KnowledgeCard({
  item,
  onSource,
  onReview,
  onEdit,
  onHistory,
  busy,
}: {
  item: Knowledge;
  onSource: () => void;
  onReview: (status: string) => void;
  onEdit: () => void;
  onHistory: () => void;
  busy: boolean;
}) {
  const Icon = icons[item.category] || FileText;
  return (
    <article className="knowledge-card">
      <div className="row between">
        <span className={"category " + item.category}>
          <Icon size={14} />
          {item.category}
        </span>
        <Badge value={item.status} />
      </div>
      <p>{item.content}</p>
      <button className="source-link" onClick={onSource}>
        <FileText size={13} />
        {item.thread_title || item.session_title || "View supporting update"}
      </button>
      <div className="item-actions">
        {item.status !== "confirmed" && (
          <button disabled={busy} onClick={() => onReview("confirmed")}>
            <Check size={13} />
            Confirm
          </button>
        )}
        <button onClick={onEdit}>Correct</button>
        {item.status !== "dismissed" && (
          <button disabled={busy} onClick={() => onReview("dismissed")}>
            Dismiss
          </button>
        )}
        <button onClick={onHistory}>History</button>
      </div>
      {item.edited_by && (
        <small className="attribution">
          Reviewed by {person(item.edited_by)} · {time(item.updated_at)}
        </small>
      )}
    </article>
  );
}
export async function copy(text: string, notify: (message: string) => void) {
  try {
    await navigator.clipboard.writeText(text);
    notify("Copied to clipboard.");
  } catch {
    notify("Clipboard access unavailable. Select and copy the displayed text.");
  }
}
export function CopyButton({
  text,
  notify,
  label = "Copy",
}: {
  text: string;
  notify: (message: string) => void;
  label?: string;
}) {
  return (
    <button className="secondary" onClick={() => void copy(text, notify)}>
      <Copy size={14} />
      {label}
    </button>
  );
}
