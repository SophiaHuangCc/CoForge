import { useEffect, useState } from "react";
import { Lightbulb } from "lucide-react";
import { api, time } from "./api";
import type { Timeline as TimelineData } from "./conversationTypes";

/** How the work is described: where the latest exchange left it, not a verdict on the whole chat. */
export const STATUS: Record<string, string> = {
  in_progress: "Mid-task",
  done: "Last step done",
  blocked: "Blocked",
  exploring: "Exploring",
};
export const STATUS_HELP =
  "The AI's read of where the latest exchange left the work, re-checked after each update. It is not a verdict on the whole conversation.";

export function StatusPill({ status, stale }: { status: string; stale?: boolean }) {
  if (stale)
    return (
      <span className="status-pill live" title="New messages arrived after the last summary; it updates once the chat goes quiet.">
        Active now · updating summary
      </span>
    );
  return (
    <span className={"status-pill " + status} title={STATUS_HELP}>
      {STATUS[status] || status}
    </span>
  );
}

/** Every summary update of one conversation, oldest first: when, which messages, what was new, decisions added. */
export default function Timeline({ cid, onJump }: { cid: string; onJump: (messageNumber: number) => void }) {
  const [data, setData] = useState<TimelineData | null>(null),
    [error, setError] = useState("");
  useEffect(() => {
    void api<TimelineData>(`/conversations/${cid}/timeline`)
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the history"));
  }, [cid]);
  if (error) return <p className="error-text">{error}</p>;
  if (!data) return <p className="subtle">Loading history…</p>;
  if (!data.entries?.length)
    return <p className="subtle">No AI summary yet, so there is no history to show. It starts with the first summary.</p>;
  const seen = data.last_seen_at ? new Date(data.last_seen_at).getTime() : 0;
  return (
    <ol className="timeline" aria-label="Summary history">
      {data.entries.map((e, i) => (
        <li key={i}>
          <div className="timeline-meta">
            <strong>{time(e.at)}</strong>
            <button className="text-button" onClick={() => onJump(e.from_message)}>
              {e.from_message === e.to_message ? `message ${e.to_message}` : `messages ${e.from_message}–${e.to_message}`}
            </button>
            <StatusPill status={e.status} />
            {new Date(e.at).getTime() > seen && <span className="new-badge">New</span>}
          </div>
          <p>{e.update}</p>
          {e.decisions.length > 0 && (
            <ul>
              {e.decisions.map((d, j) => (
                <li key={j}>
                  <Lightbulb size={12} /> {d.text}
                  {d.why && <span className="summary-why">{d.why}</span>}
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ol>
  );
}
