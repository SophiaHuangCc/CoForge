import { useEffect, useState } from "react";
import { CircleHelp, FileCode2, Hand, Lightbulb, RefreshCw, Sparkles, Wrench } from "lucide-react";
import { api, personalHeaders, personalKey, time } from "./api";
import type { SummaryItem, SummaryResponse } from "./conversationTypes";
import Timeline from "./Timeline";

const DECIDER: Record<string, string> = {
  human: "Developer decided",
  agreed: "Developer agreed",
  assistant: "Agent only",
};

export default function SummaryPanel({
  cid,
  revision,
  onJump,
  onSetup,
}: {
  cid: string;
  revision: number;
  onJump: (messageNumber: number) => void;
  onSetup?: () => void;
}) {
  const mine = Boolean(personalKey().key);
  const [data, setData] = useState<SummaryResponse | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function load() {
    try {
      setData(await api<SummaryResponse>(`/conversations/${cid}/summary`));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the summary");
    }
  }
  useEffect(() => {
    void load();
  }, [cid, revision]);
  async function regenerate() {
    setBusy(true);
    setError("");
    try {
      setData(
        await api<SummaryResponse>(`/conversations/${cid}/summary`, { method: "POST", headers: personalHeaders() }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not regenerate");
    } finally {
      setBusy(false);
    }
  }
  const s = data?.summary;
  const list = (title: string, icon: React.ReactNode, items: SummaryItem[], badge?: (i: SummaryItem) => string) =>
    items.length > 0 && (
      <div className="summary-list">
        <h3>
          {icon} {title}
        </h3>
        {items.map((item, i) => (
          <div key={i} className="summary-item">
            <span>
              {item.topic && <strong>{item.topic}: </strong>}
              {item.text}
              {badge && <em className={"decider " + item.decided_by}>{badge(item)}</em>}
              {item.why && <span className="summary-why">{item.why}</span>}
            </span>
            <button className="text-button" onClick={() => onJump(item.message)} title={`“${item.quote}”`}>
              message {item.message}
            </button>
          </div>
        ))}
      </div>
    );
  return (
    <section className="summary-panel" aria-label="Conversation summary">
      <div className="row between">
        <span className="eyebrow">
          <Sparkles size={12} /> {s?.kind === "ai" ? "AI SUMMARY" : "ACTIVITY"}
        </span>
        <button className="text-button" disabled={busy} onClick={() => void regenerate()}>
          <RefreshCw size={13} className={busy ? "spin" : ""} /> {busy ? "Summarizing…" : mine ? "Summarize with my key" : "Refresh summary"}
        </button>
      </div>
      {!s ? (
        <p className="subtle">The summary appears a few seconds after the conversation is shared.</p>
      ) : (
        <>
          <p className="summary-headline">{s.headline}</p>
          {s.recap && <p className="summary-recap">{s.recap}</p>}
          {s.kind === "activity" && (
            <>
              {s.latest_request && (
                <p className="summary-latest">
                  <strong>Latest request:</strong> {s.latest_request.text}{" "}
                  <button className="text-button" onClick={() => onJump(s.latest_request!.message)}>
                    message {s.latest_request.message}
                  </button>
                </p>
              )}
              <p className="subtle">
                This is not an AI summary yet: no model has summarized this chat, so decisions and handoffs are not
                extracted.{" "}
                {onSetup && (
                  <button className="text-button inline-link" onClick={onSetup}>
                    Turn on AI summaries
                  </button>
                )}
              </p>
            </>
          )}
          {list("Handoffs", <Hand size={14} />, s.handoffs.map((h) => ({ ...h, text: (h.to ? h.to + ": " : "") + h.text })))}
          {list("Decisions", <Lightbulb size={14} />, s.decisions, (i) => DECIDER[i.decided_by || ""] || "")}
          {list("Code changes the agent reported", <Wrench size={14} />, s.changes)}
          {list("Open questions", <CircleHelp size={14} />, s.open_questions)}
          {s.next_steps.length > 0 && (
            <div className="summary-list">
              <h3>Next steps</h3>
              <ul>
                {s.next_steps.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </div>
          )}
          {data && data.files_touched.length > 0 && (
            <div className="file-chips">
              <FileCode2 size={14} />
              {data.files_touched.slice(0, 24).map((f) => (
                <code key={f}>{f}</code>
              ))}
            </div>
          )}
          {s.kind === "ai" && (
            <details className="summary-history">
              <summary>History of this conversation’s updates</summary>
              <Timeline cid={cid} onJump={onJump} />
            </details>
          )}
          <small className="subtle">
            {s.kind === "ai" ? `${s.model} · ` : ""}updated {time(s.generated_at)}
            {data && s.revision !== data.current_revision ? " · new messages since; refreshing soon" : ""}
            {s.coverage.unsupported_items_dropped ? ` · ${s.coverage.unsupported_items_dropped} unsupported item(s) left out` : ""}
            {s.coverage.omitted ? ` · ${s.coverage.omitted} middle messages not read` : ""}
            {s.error ? ` · ${s.error}` : ""}
          </small>
        </>
      )}
      {error && <p className="error-text">{error}</p>}
    </section>
  );
}
