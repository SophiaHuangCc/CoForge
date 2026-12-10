import { memo, useEffect, useMemo, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ChevronRight,
  FileCode,
  ListTree,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Wrench,
} from "lucide-react";
import { ago, api, ApiError, count, json, person, time } from "./api";
import { useConnectionReads } from "./connection";
import type {
  AISummary,
  AnswerSettings,
  Conversation,
  ConversationDetail,
  Digest,
  Jump,
  Message,
  SearchResult,
  SummaryPayload,
} from "./conversationTypes";
import { modelProviderLabel, SUMMARY_SECTIONS } from "./conversationTypes";

const PAGE = 40;
const OFFLINE_AFTER_SECONDS = 45;
const STICK_TO_END_PIXELS = 240;
const SEARCH_LIMIT = 30;
const SEARCH_CHARS = 200; // What the server takes. It matches on the first few words, so a long paste loses nothing.
export const toolLabel = (provider: string) =>
  provider === "codex" ? "Codex" : provider === "claude" ? "Claude Code" : "Imported";

export function connectorOffline(c: Conversation, now = Date.now()) {
  return (
    c.source_kind === "connector" &&
    c.state === "watching" &&
    !!c.checked_at &&
    now - new Date(c.checked_at).getTime() > OFFLINE_AFTER_SECONDS * 1000
  );
}
export function State({ conversation }: { conversation: Conversation }) {
  const offline = connectorOffline(conversation);
  const label = offline
    ? "Waiting for sharing device"
    : conversation.source_kind === "connector" && conversation.state === "watching"
      ? "Syncing live"
      : {
          watching: "Watching local updates",
          snapshot: "Snapshot",
          paused: "Updates paused",
          unavailable: "Source unavailable",
          detached: "Unshared",
        }[conversation.state];
  return (
    <span className={"source-state " + (offline ? "unavailable" : conversation.state)}
      title={offline ? "The app on the sharing computer hasn’t checked in recently. You can still read the shared history." : undefined}>
      <span />
      {label}
    </span>
  );
}

/** Shared text is untrusted: raw HTML stays text and remote images never load.
 * Memoized because the project poll re-renders the page every few seconds, and parsing is what a long page pays for. */
export const Rendered = memo(function Rendered({ text }: { text: string }) {
  return (
    <div className="rendered">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          img: ({ alt }) => <span className="muted-note">[image{alt ? `: ${alt}` : ""}]</span>,
          // A link with no scheme is a path on the sharer's computer. Against this site's address it opens an error page.
          a: ({ href, children }) =>
            href && /^[a-z][a-z0-9+.-]*:/i.test(href) ? (
              <a href={href} target="_blank" rel="noreferrer noopener">
                {children}
              </a>
            ) : (
              <span className="local-path" title={href || undefined}>
                {children}
              </span>
            ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
});

/** The page clips long events. `wanted` is a jump landing here: what it came to verify can be past the cut. */
function useFullText(conversationId: string | undefined, event: Message, wanted: boolean) {
  const [full, setFull] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    if (!conversationId) return;
    setBusy(true);
    setError("");
    try {
      const data = await api<{ message: Message }>(`/conversations/${conversationId}/messages/${event.id}`);
      setFull(data.message.content);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the rest of this.");
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (wanted && event.clipped && full === null) void load();
  }, [wanted, event.clipped]);
  return { full, busy, error, load };
}

function ShowAll({
  event,
  text,
}: {
  event: Message;
  text: ReturnType<typeof useFullText>;
}) {
  return (
    <>
      {event.clipped && text.full === null && (
        <button className="text-button" disabled={text.busy} onClick={() => void text.load()}>
          {text.busy ? "Loading…" : `Show all ${(event.content_chars || 0).toLocaleString()} characters`}
        </button>
      )}
      {text.error && <p className="error-text">{text.error}</p>}
    </>
  );
}

function FullContent({
  conversationId,
  event,
  wanted,
}: {
  conversationId: string;
  event: Message;
  wanted: boolean;
}) {
  const text = useFullText(conversationId, event, wanted);
  return (
    <>
      <pre className="tool-text">{text.full ?? event.content}</pre>
      <ShowAll event={event} text={text} />
    </>
  );
}

function ShortenedNote({ event }: { event: Message }) {
  if (!event.truncated) return null;
  return (
    <p className="muted-note">
      Shortened when synced. The original was {(event.full_chars || 0).toLocaleString()} characters
      and the rest was not uploaded.
    </p>
  );
}

export function MessageCard({
  message,
  provider,
  humanName,
  conversationId,
  focused = false,
  fresh = false,
  exact = false,
}: {
  message: Message;
  provider: string;
  humanName?: string;
  conversationId?: string;
  focused?: boolean;
  fresh?: boolean;
  /** For checking a quote against its source, where formatting would show text the event doesn't hold. */
  exact?: boolean;
}) {
  const text = useFullText(conversationId, message, focused);
  const speaker =
    message.role === "user"
      ? humanName || "Human"
      : message.role === "tool"
        ? "Tool output"
        : message.role === "system"
          ? "Session marker"
          : provider === "codex"
            ? "Codex"
            : provider === "claude"
              ? (humanName ? "Claude Code" : "Claude")
              : "Assistant";
  return (
    <article
      className={
        "message-card " +
        message.role +
        (focused ? " focused" : "") +
        (fresh ? " fresh" : "") +
        (message.meta?.phase === "commentary" ? " commentary" : "")
      }
      data-ordinal={message.ordinal}
      aria-label={humanName ? (message.ordinal ? `${speaker}, message ${message.ordinal}` : speaker) : undefined}
    >
      <div className="row between">
        <span className="message-role">
          {speaker}
          {message.ordinal ? ` · #${message.ordinal}` : ""}
          {message.meta?.phase === "commentary" ? " · progress note" : ""}
        </span>
        {message.timestamp && <small><time dateTime={message.timestamp}>{time(message.timestamp)}</time></small>}
      </div>
      {exact ? (
        <pre className="tool-text">{text.full ?? message.content}</pre>
      ) : message.role === "user" ? (
        // What a person typed is plain text: Markdown would join lines and eat the underscores in pasted code.
        <div className="human-text">{text.full ?? message.content}</div>
      ) : (
        <Rendered text={text.full ?? message.content} />
      )}
      {message.clipped && text.full === null && <p className="muted-note">Long message, showing the start.</p>}
      {conversationId && <ShowAll event={message} text={text} />}
      <ShortenedNote event={message} />
    </article>
  );
}

function toolHeadline(call: Message | null, result: Message | null) {
  const meta = call?.meta || {};
  const line = meta.command || meta.description || meta.files?.join(", ") || meta.file_path || call?.content || result?.content || "";
  return line.split("\n").find((part) => part.trim())?.trim().slice(0, 150) || "";
}
function ToolCard({
  conversationId,
  call,
  result,
  focused,
  fresh,
}: {
  conversationId: string;
  call: Message | null;
  result: Message | null;
  focused: boolean;
  fresh: boolean;
}) {
  const failed = !!result?.meta?.is_error;
  const ordinal = call?.ordinal ?? result?.ordinal;
  return (
    <details
      className={"tool-card" + (focused ? " focused" : "") + (fresh ? " fresh" : "") + (failed ? " failed" : "")}
      data-ordinal={ordinal}
      open={focused || undefined}
    >
      <summary>
        <ChevronRight size={14} className="tool-chevron" />
        <Terminal size={14} />
        <strong>{call?.tool_name || result?.tool_name || "Tool"}</strong>
        <code>{toolHeadline(call, result)}</code>
        {failed && <span className="tool-failed">{result?.meta?.failed_inside ? "A step failed" : "Failed"}</span>}
        <small>#{ordinal}</small>
      </summary>
      {call && (
        <div className="tool-section">
          <label>Input</label>
          <FullContent conversationId={conversationId} event={call} wanted={focused} />
          <ShortenedNote event={call} />
        </div>
      )}
      {result ? (
        <div className="tool-section" data-ordinal={result.ordinal}>
          <label>Output{result.ordinal ? ` · #${result.ordinal}` : ""}</label>
          {result.meta?.failed_inside && <p className="tool-failure-note">{result.meta.failed_inside}</p>}
          <FullContent conversationId={conversationId} event={result} wanted={focused} />
          <ShortenedNote event={result} />
        </div>
      ) : (
        <p className="muted-note">Output may appear later in the conversation.</p>
      )}
    </details>
  );
}

function Marker({ conversationId, event, focused, fresh }: { conversationId: string; event: Message; focused: boolean; fresh: boolean }) {
  const long = event.content.length > 180;
  const from = event.meta?.author ? `${event.meta.author} → ${event.meta.recipient || ""}: ` : "";
  return (
    <div className={"event-marker" + (focused ? " focused" : "") + (fresh ? " fresh" : "")} data-ordinal={event.ordinal}>
      {long ? (
        <details open={focused || undefined}>
          <summary>
            {from}
            {event.tool_name === "compaction_summary" ? "Compaction summary" : event.content.slice(0, 120) + "…"}
            <small> #{event.ordinal}</small>
          </summary>
          <FullContent conversationId={conversationId} event={event} wanted={focused} />
          <ShortenedNote event={event} />
        </details>
      ) : (
        <span>
          {from}
          {event.content} <small>#{event.ordinal}</small>
        </span>
      )}
    </div>
  );
}

type Row =
  | { type: "message"; key: string; event: Message }
  | { type: "marker"; key: string; event: Message }
  | { type: "tool"; key: string; call: Message | null; result: Message | null };

/** A call and its result read as one step when they share an ID on this page. */
export function groupEvents(events: Message[], adjacentToolsOnly = false): Row[] {
  const rows: Row[] = [];
  const open = new Map<string, Extract<Row, { type: "tool" }>>();
  for (const event of events) {
    const key = event.id || String(event.ordinal);
    if (event.kind === "tool_call") {
      const row: Extract<Row, { type: "tool" }> = { type: "tool", key, call: event, result: null };
      rows.push(row);
      if (event.call_id) open.set(event.call_id, row);
    } else if (event.kind === "tool_result") {
      const row = event.call_id ? open.get(event.call_id) : undefined;
      if (row && !row.result && (!adjacentToolsOnly || row === rows[rows.length - 1])) row.result = event;
      else rows.push({ type: "tool", key, call: null, result: event });
    } else if (event.kind === "event") rows.push({ type: "marker", key, event });
    else rows.push({ type: "message", key, event });
  }
  return rows;
}

function JumpLink({ item, onJump, children }: { item: Jump; onJump: (ordinal: number) => void; children: React.ReactNode }) {
  return (
    <button className="jump-link" onClick={() => onJump(item.ordinal)}>
      {children}
      <span className="jump-ordinal">#{item.ordinal}</span>
    </button>
  );
}

function DigestPanel({ digest, currentRevision, onJump, compact = false }: { digest: Digest; currentRevision: number; onJump: (ordinal: number) => void; compact?: boolean }) {
  const stats = (
    <div className="digest-stats">
      <div>
        <strong>{digest.counts.human}</strong>
        <span>human requests</span>
      </div>
      <div>
        <strong>{digest.counts.assistant}</strong>
        <span>replies</span>
      </div>
      <div>
        <strong>{digest.counts.tool_calls}</strong>
        <span>tool calls</span>
      </div>
      <div>
        <strong>{digest.files_edited ?? digest.files_total}</strong>
        <span>files edited</span>
      </div>
      <div className={digest.errors_total ? "has-errors" : ""}>
        <strong>{digest.errors_total}</strong>
        <span>tool failures</span>
      </div>
    </div>
  );
  const activity = (
    <div className="digest-columns">
      <div className="digest-block">
        <h4>
          What was asked, in order
          {digest.requests_total > digest.requests.length ? ` (latest ${digest.requests.length} of ${digest.requests_total})` : ""}
        </h4>
        {digest.requests.length ? (
          <ol className="digest-list">
            {digest.requests.map((request) => (
              <li key={request.id}>
                <JumpLink item={request} onJump={onJump}>
                  {request.text}
                </JumpLink>
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted-note">No human messages yet.</p>
        )}
      </div>
      <div>
        {digest.files.length > 0 && (
          <div className="digest-block">
            <h4>
              <FileCode size={13} /> Files edited
              {digest.files_total > digest.files.length ? ` (${digest.files.length} of ${digest.files_total})` : ""}
            </h4>
            <p className="muted-note">From edit tools. A change made by a shell command shows only under commands.</p>
            <ul className="digest-list mono">
              {digest.files.map((file) => (
                <li key={file.path}>
                  <JumpLink item={file} onJump={onJump}>
                    {file.path}
                    {file.count > 1 ? ` ×${file.count}` : ""}
                    {file.failed ? (file.failed === file.count ? " · edit failed" : ` · ${file.failed} failed`) : ""}
                  </JumpLink>
                </li>
              ))}
            </ul>
          </div>
        )}
        {digest.commands.length > 0 && (
          <div className="digest-block">
            <h4>
              <Terminal size={13} /> Recent commands ({digest.commands_total})
            </h4>
            <ul className="digest-list mono">
              {digest.commands.map((command) => (
                <li key={command.ordinal}>
                  <JumpLink item={command} onJump={onJump}>
                    {command.text}
                  </JumpLink>
                </li>
              ))}
            </ul>
          </div>
        )}
        {digest.errors.length > 0 && (
          <div className="digest-block">
            <h4>
              <AlertTriangle size={13} /> Latest failures
            </h4>
            <ul className="digest-list mono">
              {digest.errors.map((error) => (
                <li key={error.ordinal}>
                  <JumpLink item={error} onJump={onJump}>
                    {error.tool ? `${error.tool}: ` : ""}
                    {error.text}
                  </JumpLink>
                </li>
              ))}
            </ul>
          </div>
        )}
        {digest.tools.length > 0 && (
          <div className="digest-block">
            <h4>
              <Wrench size={13} /> Tools used
            </h4>
            <div className="tool-chips">
              {digest.tools.map((tool) => (
                <span key={tool.name}>
                  {tool.name} <b>{tool.count}</b>
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
  return (
    <section className="summary-card digest-card">
      <div className="summary-head">
        <span className="summary-kind">
          <ListTree size={15} /> Activity digest
        </span>
        <small>Computed from stored history revision {digest.source_revision}. No AI involved.</small>
      </div>
      {digest.source_revision < currentRevision && <p role="status" className="muted-note">Newer shared history is available. This overview has not caught up yet.</p>}
      {!compact && stats}
      {digest.latest_request && (
        <div className="digest-block">
          <h4>Latest request</h4>
          <JumpLink item={digest.latest_request} onJump={onJump}>
            {digest.latest_request.text}
          </JumpLink>
        </div>
      )}
      {digest.latest_reply && (
        <div className="digest-block">
          <h4>Latest reply</h4>
          <JumpLink item={digest.latest_reply} onJump={onJump}>
            {digest.latest_reply.text}
          </JumpLink>
        </div>
      )}
      {compact ? (
        <details className="expo-activity-details">
          <summary>Activity details</summary>
          <p className="muted-note">Requests, files and tool activity from the shared history.</p>
          {stats}
          {activity}
        </details>
      ) : activity}
    </section>
  );
}

const ATTRIBUTION = { human: "A person", assistant: "The assistant", tool: "A tool", unclear: "Unclear" };

function AIPanel({
  ai,
  title,
  settings,
  isOwner,
  busy,
  error,
  onGenerate,
  onOpenModel,
  onJump,
}: {
  ai: AISummary | null;
  title: string;
  settings: AnswerSettings;
  isOwner: boolean;
  busy: boolean;
  error: string;
  onGenerate: () => void;
  onOpenModel: () => void;
  onJump: (ordinal: number) => void;
}) {
  const generate = settings.configured ? (
    <button className="primary" disabled={busy} onClick={onGenerate}>
      {busy ? <RefreshCw size={15} className="spin" /> : <Sparkles size={15} />}
      {busy ? "Reading the history…" : ai ? "Update summary" : "Generate AI summary"}
    </button>
  ) : null;
  if (!ai)
    return (
      <section className="summary-card ai-empty">
        <div className="summary-head">
          <span className="summary-kind">
            <Sparkles size={15} /> AI summary
          </span>
        </div>
        <p>
          No AI summary yet. The digest below already shows what happened; an AI summary adds why:
          goals, decisions, discoveries and open questions, each linked to the message behind it.
        </p>
        <div className="row wrap">
          {generate}
          {!settings.configured && isOwner && (
            <button className="secondary" onClick={onOpenModel}>
              <Settings2 size={15} /> Choose a model
            </button>
          )}
        </div>
        <p className="muted-note">
          {settings.configured
            ? `Uses ${settings.model}. Excerpts go to that provider and may be billed; nothing runs until someone clicks.`
            : "No API key? A teammate's own assistant can write one through CoForge's tools."}{" "}
          {!settings.configured && (
            <>
              Ask it: <em>"Summarize '{title}' from CoForge and publish the summary."</em>
            </>
          )}
        </p>
        {error && <p className="error-text" role="alert">{error}</p>}
      </section>
    );
  const cited = SUMMARY_SECTIONS.some(([key]) => ai[key]?.length > 0);
  const author =
    ai.generator === "agent"
      ? `Written by ${ai.created_by_name}'s assistant${ai.model ? ` (${ai.model})` : ""}`
      : `${modelProviderLabel(ai.provider)} · ${ai.model}, requested by ${ai.created_by_name}`;
  return (
    <section className="summary-card ai-summary">
      <div className="summary-head">
        <span className="summary-kind">
          <Sparkles size={15} /> AI summary
        </span>
        <small>
          {author} · {time(ai.created_at)}
        </small>
      </div>
      {ai.stale && (
        <div className="answer-caution row between wrap">
          <span>
            {ai.new_events > 0
              ? `${count(ai.new_events, "new event")} since this summary. It covers the conversation up to #${ai.through_ordinal}.`
              : "The history changed after this summary was written."}
          </span>
          {generate}
        </div>
      )}
      <p className="summary-overview">{ai.overview}</p>
      {ai.status && (
        <p className="summary-status">
          <strong>Status</strong> {ai.status}
        </p>
      )}
      <div className="summary-sections">
        {SUMMARY_SECTIONS.map(([key, label]) =>
          ai[key]?.length ? (
            <div key={key} className={"summary-section " + key}>
              <h4>{label}</h4>
              <ul>
                {ai[key].map((item, index) => (
                  <li key={index}>
                    <span>{item.text}</span>
                    <span className="summary-evidence">
                      <small className={"attribution " + item.attribution}>{ATTRIBUTION[item.attribution]}</small>
                      {item.citations.map((citation, position) => (
                        <button
                          key={position}
                          className="citation-chip"
                          title={citation.quote}
                          onClick={() => onJump(citation.ordinal)}
                        >
                          #{citation.ordinal}
                        </button>
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null,
        )}
      </div>
      <p className="muted-note">
        {ai.coverage} AI summaries can be wrong
        {cited ? "; the overview and conclusions are not checked" : ""}. Open the history to
        verify.
      </p>
      {error && <p className="error-text" role="alert">{error}</p>}
    </section>
  );
}

export const DELETE_WARNING =
  "This permanently deletes the stored copy and any summaries or answers that used it. It cannot be undone. People may already have read it.";

export function UnsharedConversations({
  rows,
  onDeleted,
}: {
  rows: Conversation[];
  onDeleted: (id: string) => void;
}) {
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function remove(id: string) {
    setBusy(true);
    setError("");
    try {
      await api(`/conversations/${id}`, { method: "DELETE" });
      setConfirming(null);
      onDeleted(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete this conversation.");
    } finally {
      setBusy(false);
    }
  }
  if (!rows.length) return null;
  return (
    <section className="unshared-section">
      <h3>Unshared conversations</h3>
      <p className="muted-note">
        Unsharing hid these from the project, but each stored copy remains on the server until it is
        deleted.
        {rows.some((c) => c.source_kind === "connector") &&
          " A chat shared from a connector comes back if its sharer shares it again."}
      </p>
      <ul className="unshared-list">
        {rows.map((c) => (
          <li className="unshared-row" key={c.id}>
            <div className="row between wrap">
              <div className="unshared-name">
                <strong id={"unshared-" + c.id}>{c.title}</strong>
                <small>Shared by {c.owner_name || person(c.owner_id)}</small>
              </div>
              {confirming !== c.id && (
                <button
                  className="text-button danger-text"
                  aria-describedby={"unshared-" + c.id}
                  onClick={() => {
                    setError("");
                    setConfirming(c.id);
                  }}
                >
                  <Trash2 size={13} /> Delete permanently
                </button>
              )}
            </div>
            {confirming === c.id && (
              <div className="unshared-confirm">
                <p>{DELETE_WARNING}</p>
                <div className="dialog-actions">
                  <button className="secondary" onClick={() => setConfirming(null)}>
                    Keep it
                  </button>
                  <button
                    className="danger"
                    aria-describedby={"unshared-" + c.id}
                    disabled={busy}
                    onClick={() => void remove(c.id)}
                  >
                    Delete permanently
                  </button>
                </div>
                {error && <p className="error-text" role="alert">{error}</p>}
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ConversationView({
  id,
  row,
  listLoaded,
  wid,
  settings,
  canManage,
  isOwner,
  focus,
  onBack,
  onGone,
  onManage,
  onAsk,
  onOpenModel,
  presentation = "full",
}: {
  id: string;
  row: Conversation | undefined;
  listLoaded: boolean;
  wid: string;
  settings: AnswerSettings;
  canManage: boolean;
  isOwner: boolean;
  focus: { ordinal: number; nonce: number } | null;
  onBack: () => void;
  onGone: () => void;
  onManage: (conversation: Conversation) => void;
  onAsk: (conversation: Conversation) => void;
  onOpenModel: () => void;
  presentation?: "full" | "expo" | "workspace";
}) {
  const isThread = presentation === "workspace";
  const [tab, setTab] = useState<"summary" | "history">(focus || isThread ? "history" : "summary");
  const loadOverview = !isThread || tab === "summary";
  const [kinds, setKinds] = useState<"all" | "message" | "tool">("all");
  const [follow, setFollow] = useState(!focus && !isThread);
  const [offset, setOffset] = useState(0);
  const [around, setAround] = useState<number | null>(focus?.ordinal ?? null);
  const [focused, setFocused] = useState<number | null>(focus?.ordinal ?? null);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [summary, setSummary] = useState<SummaryPayload | null>(null);
  const { read, reconnecting } = useConnectionReads();
  const [actionError, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const error = actionError || detailError;
  const [generationError, setSummaryError] = useState("");
  const [overviewError, setOverviewError] = useState("");
  const summaryError = generationError || overviewError;
  const [generating, setGenerating] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [needle, setNeedle] = useState("");
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [readTotal, setReadTotal] = useState<number | null>(null); // How much existed when the reader left the live view.
  const highWater = useRef(0);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const listEnd = useRef<HTMLDivElement>(null);
  const listTop = useRef<HTMLDivElement>(null);
  const searchRequest = useRef(0);
  const tabNow = useRef(tab);
  tabNow.current = tab;
  const wantEnd = useRef(true); // The next render of the latest page should end at its last event.
  const scrolledTo = useRef<number | null>(null); // A jump moves the page once, not on every later update.
  const revision = row?.revision;
  const conversation: Conversation | null = row || detail;

  // A vanished conversation only clears this view. It never blocks the project poll.
  // Never in the list at all can mean the list is older than this chat, and then loading it decides.
  const wasListed = useRef(false);
  if (row) wasListed.current = true;
  useEffect(() => {
    if (listLoaded && !row && wasListed.current) onGone();
  }, [listLoaded, row]);
  useEffect(() => {
    if (focus) openEvent(focus.ordinal);
  }, [focus?.nonce]);

  useEffect(() => {
    const controller = new AbortController();
    const position = around !== null ? `around=${around}` : follow ? "tail=true" : `offset=${offset}`;
    read<ConversationDetail>(`/conversations/${id}?kinds=${kinds}&limit=${PAGE}&max_chars=20000&${position}`, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        // The copy shrank under this page, for example because the sharer narrowed what they share.
        if (!follow && around === null && data.total && data.offset >= data.total) {
          setOffset(Math.max(0, data.total - PAGE));
          return;
        }
        // Someone who scrolled up to read stays there: they leave the live view on the rows they have.
        if (follow && detail && tabNow.current === "history" && !wantEnd.current) {
          const end = listEnd.current;
          if (end && end.getBoundingClientRect().top > window.innerHeight + STICK_TO_END_PIXELS) {
            setReadTotal(detail.total ?? 0);
            setFollow(false);
            setOffset(detail.offset);
            return;
          }
          wantEnd.current = true;
        }
        setReadTotal((old) => (follow ? null : (old ?? data.total ?? 0)));
        setDetail(data);
        setDetailError("");
        const ordinals = data.messages.map((m) => m.ordinal || 0);
        const top = Math.max(0, ...ordinals);
        if (highWater.current && top > highWater.current && follow)
          setFresh(new Set(ordinals.filter((value) => value > highWater.current)));
        highWater.current = Math.max(highWater.current, top);
        if (around !== null) {
          setOffset(data.offset);
          setAround(null);
        }
      })
      .catch((e) => {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && (e.status === 404 || e.status === 403)) onGone();
        else setDetailError(e instanceof Error ? e.message : "Could not load this conversation.");
      });
    return () => controller.abort();
  }, [id, revision, kinds, follow, offset, around, attempt]);

  useEffect(() => {
    if (!loadOverview) return;
    const controller = new AbortController();
    read<SummaryPayload>(`/conversations/${id}/summary`, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setSummary(data);
          setOverviewError("");
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted && !(e instanceof ApiError && (e.status === 404 || e.status === 403)))
          setOverviewError(e instanceof Error ? e.message : "Could not load the summary.");
      });
    return () => controller.abort();
  }, [id, revision, row?.summary_id, attempt, loadOverview]); // A teammate's assistant can publish without new events.

  useEffect(() => {
    if (tab !== "history" || !detail) return;
    if (focused !== null) {
      if (around !== null || scrolledTo.current === focused) return; // Wait for the page fetched for this jump.
      const target = document.querySelector<HTMLElement>(`[data-ordinal="${focused}"]`);
      if (!target) return;
      scrolledTo.current = focused;
      target.scrollIntoView?.({ behavior: "smooth", block: target.offsetHeight > window.innerHeight ? "start" : "center" });
    } else if (follow && wantEnd.current) {
      wantEnd.current = false;
      listEnd.current?.scrollIntoView?.({ block: "end" });
    }
  }, [tab, detail?.messages, focused, around]);

  function followLatest() {
    setFocused(null);
    setFollow(true);
    wantEnd.current = true;
  }
  function openEvent(ordinal: number) {
    searchRequest.current++; // A search still on its way must not reopen its results over this.
    scrolledTo.current = null;
    setTab("history");
    setKinds("all");
    setFollow(false);
    setAround(ordinal);
    setFocused(ordinal);
    setResults(null);
  }
  function page(next: number) {
    setFollow(false);
    setFocused(null);
    setOffset(Math.max(0, next));
    listTop.current?.scrollIntoView?.({ block: "start" });
  }
  async function generate() {
    setGenerating(true);
    setSummaryError("");
    try {
      setSummary(await api<SummaryPayload>(`/conversations/${id}/summary`, { method: "POST" }));
    } catch (e) {
      setSummaryError(e instanceof Error ? e.message : "The summary could not be generated.");
    } finally {
      setGenerating(false);
    }
  }
  async function refreshLocal() {
    setRefreshing(true);
    try {
      await api(`/conversations/${id}/refresh`, { method: "POST" });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not refresh.");
    } finally {
      setRefreshing(false);
    }
  }
  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (!needle.trim()) return;
    const request = ++searchRequest.current;
    setError("");
    try {
      const data = await api<{ results: SearchResult[] }>(
        `/workspaces/${wid}/history/search?q=${encodeURIComponent(needle.trim().slice(0, SEARCH_CHARS))}&conversation_id=${id}&limit=${SEARCH_LIMIT}`,
      );
      if (request === searchRequest.current) setResults(data.results);
    } catch (err) {
      if (request === searchRequest.current) setError(err instanceof Error ? err.message : "Search failed.");
    }
  }

  const rows = useMemo(() => groupEvents(detail?.messages || [], isThread), [detail?.messages, isThread]);
  const HistoryTools = isThread ? "details" : "div";
  if (!conversation)
    return (
      <>
        <button className="back-link" onClick={onBack}>
          <ArrowLeft size={15} />
          {isThread ? "Back to shared chats" : "All conversations"}
        </button>
        <div className="empty">{error || (reconnecting ? "Reconnecting to shared history…" : "Loading the shared history…")}</div>
      </>
    );
  const total = detail?.total ?? detail?.message_count ?? 0;
  const eventCount = conversation.event_count || conversation.message_count;
  const uploading =
    conversation.source_event_total && conversation.source_event_total > eventCount
      ? conversation.source_event_total
      : 0;
  const stillSending = conversation.state === "watching" && !connectorOffline(conversation);
  const atEnd = follow || !detail?.has_more;
  const missed = !follow && detail && readTotal !== null ? Math.max(0, total - Math.max(readTotal, detail.offset + detail.messages.length)) : 0;
  return (
    <>
      <button className="back-link" onClick={onBack}>
        <ArrowLeft size={15} />
        {isThread ? "Back to shared chats" : "All conversations"}
      </button>
      <div className="heading source-heading">
        <div>
          <div className="row source-labels">
            <span className={"provider-pill " + conversation.provider}>{toolLabel(conversation.provider)}</span>
            <State conversation={conversation} />
            {conversation.source_kind === "example" && <span className="example-pill">Synthetic example</span>}
          </div>
          <h1>{conversation.title}</h1>
          <p>
            Shared by {conversation.owner_name || person(conversation.owner_id)}
            {conversation.device_name ? ` from ${conversation.device_name}` : ""} ·{" "}
            {count(conversation.message_count, "message")}
            {conversation.tool_count ? ` · ${count(conversation.tool_count, "tool call")}` : ""}
            {conversation.project_label ? ` · ${conversation.project_label}` : ""}
          </p>
        </div>
        {presentation === "full" && <button className="secondary" onClick={() => onAsk(conversation)}>
          <Sparkles size={16} />
          Ask about this
        </button>}
      </div>
      {(!isThread || !!uploading) && <div className="source-toolbar">
        <div>
          <strong>
            {connectorOffline(conversation)
              ? `Not hearing from ${conversation.device_name || "the sharing computer"}.`
              : conversation.source_kind === "connector"
                ? conversation.state === "watching"
                  ? `Syncing from ${conversation.device_name || "the sharer's computer"}.`
                  : conversation.state === "paused"
                    ? "New updates are paused."
                    : "The original chat log can't be read on the sharing computer."
                : conversation.state === "watching"
                  ? "This exact local conversation is being watched."
                  : conversation.state === "snapshot"
                    ? "This is an imported snapshot."
                    : conversation.state === "paused"
                      ? "New imports are paused."
                      : "The original local source is unavailable."}
          </strong>
          {presentation !== "workspace" && <p>
            {conversation.source_kind === "connector"
              ? conversation.state === "watching" && !connectorOffline(conversation)
                ? "This is a stored copy. Teammates read it here, never from anyone's computer."
                : "What was already synced stays readable here, but it may be missing recent work."
              : conversation.state === "snapshot"
                ? "It will not include later changes in the original tool."
                : "The last imported messages remain available."}
          </p>}
          <small>
            Last change {ago(conversation.synced_at)} · last signal {ago(conversation.checked_at)}
            {uploading
              ? stillSending
                ? ` · uploading ${eventCount.toLocaleString()} of ${uploading.toLocaleString()} events`
                : ` · ${eventCount.toLocaleString()} of ${uploading.toLocaleString()} events arrived before this stopped`
              : ""}
          </small>
          {presentation === "full" && conversation.external_id && <small className="source-id">Original thread ID: {conversation.external_id}</small>}
        </div>
        {canManage && (
          <div className="row">
            {conversation.source_kind === "local" && (
              <button className="secondary" disabled={refreshing} onClick={() => void refreshLocal()}>
                <RefreshCw size={14} />
                Refresh source
              </button>
            )}
            <button className="secondary" onClick={() => onManage(conversation)}>
              Manage sharing
            </button>
          </div>
        )}
      </div>}
      {reconnecting && <p className="muted-note" role="status">Reconnecting to shared history…</p>}
      {conversation.error && <div className="alert">{conversation.error}</div>}
      {error && (
        <div className="alert" role="alert">
          <span>{error}</span>
          {/* Clicking what failed sets the same offset or filter, and nothing would load again. */}
          {detail && (
            <button
              onClick={() => {
                setError("");
                setAttempt((value) => value + 1);
              }}
            >
              Try again
            </button>
          )}
        </div>
      )}
      {!isThread && <div className="history-tabs" role="tablist">
        <button role="tab" aria-selected={tab === "summary"} className={tab === "summary" ? "selected" : ""} onClick={() => setTab("summary")}>
          <Sparkles size={15} /> {presentation !== "full" && !summary?.ai ? "Activity overview" : "Summary"}
        </button>
        <button
          role="tab"
          aria-selected={tab === "history"}
          className={tab === "history" ? "selected" : ""}
          onClick={() => {
            wantEnd.current = true;
            scrolledTo.current = null;
            setTab("history");
          }}
        >
          <ListTree size={15} /> Full history <span>{eventCount.toLocaleString()}</span>
        </button>
      </div>}
      {isThread && tab === "summary" && <button className="text-button" onClick={() => setTab("history")}><ArrowLeft size={15} />Back to transcript</button>}
      {tab === "summary" &&
        (summary ? (
          <>
            {(presentation === "full" || summary.ai) && <AIPanel
              ai={summary.ai}
              title={conversation.title}
              settings={settings}
              isOwner={isOwner}
              busy={generating}
              error={summaryError}
              onGenerate={() => void generate()}
              onOpenModel={onOpenModel}
              onJump={openEvent}
            />}
            {presentation !== "full" && !summary.ai && summaryError && <div className="alert" role="alert"><span>{summaryError}</span><button className="secondary" onClick={() => setAttempt(value => value + 1)}>Retry overview</button></div>}
            <DigestPanel digest={summary.digest} currentRevision={conversation.revision} onJump={openEvent} compact={presentation !== "full"} />
          </>
        ) : (
          <div className="empty">
            {summaryError ? (
              <>
                <p role="alert">{summaryError}</p>
                <button className="secondary" onClick={() => setAttempt((value) => value + 1)}>
                  Try again
                </button>
              </>
            ) : (
              "Reading the shared history…"
            )}
          </div>
        ))}
      {tab === "history" && (
        <>
          <div ref={listTop} />
          {!isThread && <div className="coverage-note">
            <ShieldCheck size={16} />
            <span>
              {conversation.detail === "messages"
                ? "The sharer chose messages only, so tool activity is not here. "
                : "Messages, tool calls, tool results and session markers. "}
              Hidden reasoning, system instructions and image bytes are never shared. Common credentials
              are redacted, best effort. The original thread is never modified.
            </span>
          </div>}
          {isThread && conversation.detail === "messages" && <p className="muted-note">Shared as messages only.</p>}
          <HistoryTools className={isThread ? "cf-transcript-tools" : undefined}>
          {isThread && <summary>Search and options</summary>}
          <div className="history-controls">
            <div className="filter-group" role="group" aria-label="Show">
              {(
                [
                  ["all", "Everything"],
                  ["message", "Messages"],
                  ["tool", "Tools"],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  className={kinds === value ? "selected" : ""}
                  aria-pressed={kinds === value}
                  onClick={() => {
                    setKinds(value);
                    if (isThread) { setAround(null); setReadTotal(null); page(0); }
                    else followLatest();
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <form className="search history-search" onSubmit={search}>
              <Search size={15} />
              <input
                aria-label="Search this conversation"
                placeholder="Search this conversation…"
                value={needle}
                onChange={(e) => {
                  setNeedle(e.target.value);
                  if (!e.target.value) {
                    searchRequest.current++;
                    setResults(null);
                    setError("");
                  }
                }}
              />
              <button className="secondary" disabled={!needle.trim()}>
                Search
              </button>
            </form>
            {isThread && <button className="text-button" onClick={() => setTab("summary")}>Activity overview</button>}
          </div>
          </HistoryTools>
          {results && (
            <div className="search-results">
              <div className="row between">
                <strong>
                  {results.length >= SEARCH_LIMIT
                    ? `First ${SEARCH_LIMIT} matches, messages before tools. There may be more.`
                    : count(results.length, "match", "matches")}
                </strong>
                <button className="text-button" onClick={() => setResults(null)}>
                  Close
                </button>
              </div>
              {results.map((result) => (
                <button key={result.id} onClick={() => openEvent(result.ordinal)}>
                  <span className="jump-ordinal">#{result.ordinal}</span>
                  <span>
                    <small>{result.kind === "message" ? (result.role === "user" ? "Human" : "Assistant") : result.tool_name || result.kind}</small>
                    {result.snippet}
                  </span>
                </button>
              ))}
            </div>
          )}
          {missed > 0 && (
            <button className="new-events" onClick={followLatest}>
              <ArrowDown size={14} /> {count(missed, "newer event")}. Jump to latest
            </button>
          )}
          {!detail ? (
            <div className="empty">
              {error ? (
                <button className="secondary" onClick={() => { setError(""); setAttempt((value) => value + 1); }}>
                  Try again
                </button>
              ) : (
                "Loading source messages…"
              )}
            </div>
          ) : (
            <div className={"source-messages timeline" + (isThread ? " cf-transcript" : "")} role={isThread ? "region" : undefined} aria-label={isThread ? "Conversation transcript" : undefined}>
              {rows.map((item) =>
                item.type === "message" ? (
                  <MessageCard
                    key={item.key}
                    conversationId={id}
                    message={item.event}
                    provider={conversation.provider}
                    humanName={isThread ? conversation.owner_name || person(conversation.owner_id) : undefined}
                    focused={item.event.ordinal === focused}
                    fresh={fresh.has(item.event.ordinal || 0)}
                  />
                ) : item.type === "marker" ? (
                  <Marker
                    key={item.key}
                    conversationId={id}
                    event={item.event}
                    focused={item.event.ordinal === focused}
                    fresh={fresh.has(item.event.ordinal || 0)}
                  />
                ) : (
                  <ToolCard
                    key={item.key}
                    conversationId={id}
                    call={item.call}
                    result={item.result}
                    focused={focused !== null && (item.call?.ordinal === focused || item.result?.ordinal === focused)}
                    fresh={fresh.has(item.call?.ordinal || item.result?.ordinal || 0)}
                  />
                ),
              )}
              {!rows.length && <div className="empty">Nothing to show with this filter.</div>}
            </div>
          )}
          {detail && (
            <div className="pagination">
              <span>
                {follow && (
                  <span className="live-tag">
                    <span className="live-dot" /> Following latest ·{" "}
                  </span>
                )}
                {total
                  ? `${(detail.offset + 1).toLocaleString()}–${Math.min(detail.offset + detail.messages.length, total).toLocaleString()} of ${total.toLocaleString()}`
                  : "No events"}
              </span>
              <button className="secondary" disabled={!detail.offset} onClick={() => page(0)}>
                Start
              </button>
              <button className="secondary" disabled={!detail.offset} onClick={() => page(detail.offset - PAGE)}>
                Previous
              </button>
              <button className="secondary" disabled={atEnd} onClick={() => page(detail.offset + PAGE)}>
                Next
              </button>
              <button
                className="secondary"
                disabled={follow}
                onClick={followLatest}
              >
                Latest
              </button>
            </div>
          )}
          <div ref={listEnd} />
        </>
      )}
    </>
  );
}
