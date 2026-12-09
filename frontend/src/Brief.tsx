import { useEffect, useState } from "react";
import {
  ArrowRight,
  CheckCheck,
  ChevronDown,
  CircleHelp,
  GitCommitHorizontal,
  Hand,
  Laptop,
  Lightbulb,
  RefreshCw,
  Sparkles,
  UserPlus,
} from "lucide-react";
import { ago, api, time } from "./api";
import { Avatar } from "./components";
import type { Brief as BriefData, BriefItem, BriefPerson } from "./conversationTypes";
import HeldChats from "./HeldChats";
import Timeline, { StatusPill } from "./Timeline";
import { markStep } from "./Tutorial";

const PERIODS = [
  { id: "last", label: "Since my last visit" },
  { id: "1", label: "Last 24 hours" },
  { id: "7", label: "Last 7 days" },
  { id: "30", label: "Last 30 days" },
] as const;
const DECIDER: Record<string, string> = {
  human: "Developer decided",
  agreed: "Agent proposed · developer agreed",
  assistant: "Agent only (not confirmed)",
};
type Tab = "decisions" | "work" | "questions" | "code";
const tool = (p: string) => (p === "codex" ? "Codex" : p === "claude" ? "Claude Code" : "Imported");

export default function Brief({
  wid,
  me,
  hasSources,
  sample = false,
  onSample,
  onOpen,
  onConnect,
  onInvite,
}: {
  wid: string;
  me: string;
  hasSources: boolean;
  sample?: boolean;
  onSample?: () => void;
  onOpen: (conversationId: string, messageNumber?: number) => void;
  onConnect: () => void;
  onInvite: () => void;
}) {
  const [period, setPeriod] = useState<string>("last");
  const [brief, setBrief] = useState<BriefData | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("decisions");
  const [open, setOpen] = useState<string | null>(null);
  const [history, setHistory] = useState<string | null>(null);

  async function load() {
    const since =
      period === "last" ? "" : "?since=" + encodeURIComponent(new Date(Date.now() - Number(period) * 86400000).toISOString());
    try {
      setBrief(await api<BriefData>(`/workspaces/${wid}/brief${since}`));
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the brief");
    }
  }
  useEffect(() => {
    setBrief(null);
    void load();
    const timer = setInterval(() => void load(), 10000);
    return () => clearInterval(timer);
  }, [wid, period]);

  async function caughtUp() {
    await api(`/workspaces/${wid}/brief/seen`, { method: "POST" });
    markStep(me, "caughtup");
    setPeriod("last");
    await load();
  }

  /** One item: a readable line first; its exact source opens in place, not as a jump. */
  const item = (it: BriefItem, id: string, extra?: React.ReactNode) => {
    const expanded = open === id;
    return (
      <article key={id} className={"brief-item" + (expanded ? " expanded" : "")}>
        <button className="brief-item-head" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : id)}>
          <span className="brief-item-text">
            <strong>{it.text}</strong>
            {it.why && <span className="brief-why">{it.why}</span>}
          </span>
          {extra}
          <ChevronDown size={15} className="chevron" />
        </button>
        {expanded && (
          <div className="brief-item-source">
            <blockquote>“{it.quote}”</blockquote>
            <small>
              {it.owner_name} · {it.title} · message {it.message} · {ago(it.at)}
            </small>
            <button className="text-button" onClick={() => onOpen(it.conversation_id, it.message)}>
              Open conversation at this message <ArrowRight size={13} />
            </button>
          </div>
        )}
      </article>
    );
  };

  const conversations = brief ? brief.people.flatMap((p) => p.conversations) : [];
  const topics = new Map<string, BriefItem[]>();
  for (const d of brief?.decisions || []) {
    const t = d.topic?.trim() || "Other decisions";
    topics.set(t, [...(topics.get(t) || []), d]);
  }
  const commits = brief ? brief.people.reduce((n, p) => n + p.commits.length, 0) : 0;
  const tabs: { id: Tab; label: string; count: number }[] = brief
    ? [
        { id: "decisions", label: "Decisions", count: brief.counts.decisions },
        { id: "work", label: "Active work", count: brief.counts.conversations },
        { id: "questions", label: "Unresolved questions", count: brief.open_questions.length },
        { id: "code", label: "Code activity", count: commits },
      ]
    : [];
  const empty = brief && !brief.counts.conversations && !brief.counts.commits;

  return (
    <>
      <div className="heading">
        <div>
          <div className="eyebrow">TEAM BRIEF</div>
          <h1>What changed while you were away.</h1>
          <p>Decisions first, then the work behind them. Every line can show the exact message it came from.</p>
        </div>
        <div className="row">
          <select aria-label="Brief period" value={period} onChange={(e) => setPeriod(e.target.value)}>
            {PERIODS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
          <button className="secondary" onClick={() => void caughtUp()}>
            <CheckCheck size={15} />
            Mark caught up
          </button>
        </div>
      </div>
      {error && <div className="alert">{error}</div>}
      {!brief ? (
        <div className="empty">Loading the brief…</div>
      ) : (
        <>
          {sample && (
            <div className="demo-notice sample-notice">
              <Sparkles size={18} />
              <div>
                <strong>You’re in a sample project</strong>
                <p>
                  Maya and Leo are fictional teammates. Try this: read the recaps, open a decision to see who decided
                  it and their exact words, then look at <em>Handed to you</em>. Switch to your real project in the
                  project menu when you’re ready.
                </p>
              </div>
            </div>
          )}
          {!brief.ai && hasSources && (
            <div className="demo-notice">
              <Sparkles size={18} />
              <div>
                <strong>AI summaries are off for these chats</strong>
                <p>
                  Without a model, CoTaste shows each chat’s first request and cannot extract decisions. Turn them on
                  under <em>AI summaries</em> in the sidebar (your own Claude Code, or your own key).
                </p>
              </div>
            </div>
          )}
          {!hasSources && (
            <div className="onboarding">
              <h2>Get your team’s context flowing</h2>
              <p className="onboarding-lead">
                No copying links or uploading files. Connect once, and every Codex or Claude Code chat that works in
                your repo shows up here, and keeps updating as you keep asking in the same chat.
              </p>
              <div className="onboarding-steps">
                <button onClick={onConnect}>
                  <Laptop size={20} />
                  <strong>1 · Connect this computer</strong>
                  <span>One command in your repo folder shares your Codex and Claude Code chats from it.</span>
                  <ArrowRight size={15} />
                </button>
                <button onClick={onInvite}>
                  <UserPlus size={20} />
                  <strong>2 · Invite your teammate</strong>
                  <span>Send them a link. They sign up and connect their own computer.</span>
                  <ArrowRight size={15} />
                </button>
                <div className="onboarding-step-static">
                  <RefreshCw size={20} />
                  <strong>3 · Keep working as usual</strong>
                  <span>
                    New chats and new messages sync within seconds. This page summarizes decisions, code changes and
                    handoffs.
                  </span>
                </div>
              </div>
              {onSample && (
                <p className="onboarding-sample">
                  Want to see a filled-in brief first?{" "}
                  <button className="text-button" onClick={onSample}>
                    Open a sample project with fictional teammates
                  </button>
                </p>
              )}
            </div>
          )}
          {!sample && <HeldChats wid={wid} onShared={() => void load()} />}
          {brief.needs_you.length > 0 && (
            <section className="brief-section needs-you">
              <h2>
                <Hand size={17} /> Handed to you
              </h2>
              {brief.needs_you.map((h, i) => item({ ...h, why: `From ${h.owner_name} in “${h.title}”.` }, "need-" + i))}
            </section>
          )}
          {empty && hasSources ? (
            <div className="empty">
              <CheckCheck size={30} />
              <h3>You’re caught up.</h3>
              <p>Nothing new {period === "last" ? "since your last visit" : "in this period"}.</p>
            </div>
          ) : (
            hasSources && (
              <>
                <div className="brief-tabs" role="tablist" aria-label="Brief sections">
                  {tabs.map((t) => (
                    <button
                      key={t.id}
                      role="tab"
                      aria-selected={tab === t.id}
                      className={tab === t.id ? "selected" : ""}
                      onClick={() => setTab(t.id)}
                    >
                      {t.label} <span className="tab-count">{t.count}</span>
                    </button>
                  ))}
                </div>
                {tab === "decisions" && (
                  <div role="tabpanel" aria-label="Decisions">
                    <section className="brief-section">
                      <h2>
                        <Sparkles size={17} /> In plain words
                      </h2>
                      <p className="section-note">
                        What each active conversation did in this period, written for someone who wasn’t there.
                      </p>
                      {conversations.map((c) => (
                        <article className="recap" key={c.conversation_id}>
                          <div className="row between">
                            <span className="recap-who">
                              <Avatar id={c.owner_id} /> <strong>{c.owner_name}</strong> · {tool(c.provider)} ·{" "}
                              <button className="text-button" onClick={() => onOpen(c.conversation_id)}>
                                {c.title}
                              </button>
                            </span>
                            <StatusPill status={c.status} stale={c.summary_stale} />
                          </div>
                          <p>{c.recap || c.headline}</p>
                          {(c.updates || 0) > 0 && (
                            <button
                              className="text-button history-toggle"
                              aria-expanded={history === c.conversation_id}
                              onClick={() => setHistory(history === c.conversation_id ? null : c.conversation_id)}
                            >
                              <ChevronDown size={13} className={history === c.conversation_id ? "flip" : ""} />
                              {history === c.conversation_id ? "Hide history" : `History · ${c.updates} update${c.updates === 1 ? "" : "s"}`}
                            </button>
                          )}
                          {history === c.conversation_id && (
                            <Timeline cid={c.conversation_id} onJump={(n) => onOpen(c.conversation_id, n)} />
                          )}
                        </article>
                      ))}
                    </section>
                    <section className="brief-section">
                      <h2>
                        <Lightbulb size={17} /> Decisions by topic
                      </h2>
                      <p className="section-note">
                        Open a decision to see who made it and their exact words. “Agent only” means no human confirmed
                        it.
                      </p>
                      {topics.size === 0 ? (
                        <p className="subtle">No decisions recorded in this period.</p>
                      ) : (
                        [...topics.entries()].map(([topic, list]) => (
                          <div className="topic" key={topic}>
                            <h3>{topic}</h3>
                            {list.map((d, i) =>
                              item(
                                d,
                                `d-${topic}-${i}`,
                                <span className={"decider " + d.decided_by}>{DECIDER[d.decided_by || ""] || ""}</span>,
                              ),
                            )}
                          </div>
                        ))
                      )}
                    </section>
                  </div>
                )}
                {tab === "work" && (
                  <div role="tabpanel" aria-label="Active work">
                    {brief.people
                      .filter((p) => p.conversations.length)
                      .map((p) => (
                        <PersonWork key={p.user_id} p={p} me={me} onOpen={onOpen} />
                      ))}
                  </div>
                )}
                {tab === "questions" && (
                  <section className="brief-section" role="tabpanel" aria-label="Unresolved questions">
                    <h2>
                      <CircleHelp size={17} /> Unresolved questions
                    </h2>
                    <p className="section-note">
                      Questions raised in a teammate’s conversation that the conversation itself did not settle. Answer
                      them, or bring them to that person.
                    </p>
                    {brief.open_questions.length === 0 ? (
                      <p className="subtle">Nothing unresolved in this period.</p>
                    ) : (
                      brief.open_questions.map((q, i) =>
                        item({ ...q, why: `Raised in ${q.owner_name}’s “${q.title}”.` }, "q-" + i),
                      )
                    )}
                  </section>
                )}
                {tab === "code" && (
                  <div role="tabpanel" aria-label="Code activity">
                    {brief.people.filter((p) => p.commits.length || p.files.length).length === 0 && (
                      <p className="subtle">No commits or edited files in this period.</p>
                    )}
                    {brief.people
                      .filter((p) => p.commits.length || p.files.length)
                      .map((p) => (
                        <section className="brief-section" key={p.user_id}>
                          <h2>
                            <Avatar id={p.user_id} /> {p.name}
                            {p.user_id === me ? " (you)" : ""}
                          </h2>
                          {p.commits.length > 0 && (
                            <div className="brief-commits">
                              {p.commits.slice(0, 12).map((c) => (
                                <div key={c.sha}>
                                  <GitCommitHorizontal size={14} />
                                  <code>{c.sha.slice(0, 7)}</code> {c.subject}
                                  <small> · {time(c.committed_at)}</small>
                                </div>
                              ))}
                            </div>
                          )}
                          {p.files.length > 0 && (
                            <div className="file-chips" aria-label={`Files ${p.name}'s agents edited`}>
                              {p.files.slice(0, 24).map((f) => (
                                <code key={f}>{f}</code>
                              ))}
                              {p.files.length > 24 && <small>+{p.files.length - 24} more</small>}
                            </div>
                          )}
                        </section>
                      ))}
                  </div>
                )}
              </>
            )
          )}
          <p className="subtle brief-footnote">
            Showing work since {time(brief.since)}. AI summaries must quote the message they rely on; anything the model
            could not back with an exact quote is left out.
          </p>
        </>
      )}
    </>
  );
}

function PersonWork({
  p,
  me,
  onOpen,
}: {
  p: BriefPerson;
  me: string;
  onOpen: (conversationId: string, messageNumber?: number) => void;
}) {
  return (
    <section className="brief-section person-brief">
      <h2>
        <Avatar id={p.user_id} /> {p.name}
        {p.user_id === me ? " (you)" : ""}
      </h2>
      {p.conversations.map((c) => (
        <article className="brief-conversation" key={c.conversation_id}>
          <div className="row between">
            <button className="conversation-title" onClick={() => onOpen(c.conversation_id)}>
              {c.title}
            </button>
            <StatusPill status={c.status} stale={c.summary_stale} />
          </div>
          <p>{c.headline}</p>
          {c.changes.length > 0 && (
            <ul>
              {c.changes.map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          )}
          <small>
            {tool(c.provider)} · {c.message_count} messages · {c.decisions} decision{c.decisions === 1 ? "" : "s"} ·
            active {ago(c.at)}
            {c.summary_kind === "activity" ? " · not AI-summarized yet" : ""}
          </small>
        </article>
      ))}
    </section>
  );
}
