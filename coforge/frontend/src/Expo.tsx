import { useEffect, useRef, useState } from "react";
import { Check, Layers, Laptop, MessageSquare, Pause, Play, RefreshCw, Search, Users } from "lucide-react";
import { ago, api, json } from "./api";
import { ConversationView, MessageCard, State, toolLabel } from "./history";
import type { AnswerSettings, Conversation, LocalSource, Preview } from "./conversationTypes";
import type { Workspace } from "./types";
import "./style.css";
import "./consultation.css";
import "./history.css";
import "./expo.css";

type Identity = "weiwei" | "sophia";
const WORKSPACE = "expo-workspace";
const NO_MODEL: AnswerSettings = { configured: false, provider: null, model: null, key_storage: "", mode: "not_configured" };
const VIEW_KEY = "coforge-expo-view";
const errorText = (error: unknown) => error instanceof Error ? error.message : "Could not finish. Please try again.";

/** A single-computer presentation of the existing local-demo API, never an account-server login bypass. */
export default function Expo() {
  const [identity, setIdentity] = useState<Identity>("weiwei");
  const [ready, setReady] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pollError, setPollError] = useState("");
  const [page, setPage] = useState<"mine" | "team">("mine");
  const [sources, setSources] = useState<LocalSource[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [sharedId, setSharedId] = useState<string | null>(null);
  const epoch = useRef(0);
  const catalogRequest = useRef(0);
  const catalogFlight = useRef<Promise<{ items: LocalSource[] }> | null>(null);
  const revision = useRef(0);
  const acting = useRef(false);

  async function loadCatalog(ticket: number, refresh = false) {
    const request = ++catalogRequest.current;
    setCatalogLoading(true);
    setCatalogError("");
    // Returning to Weiwei during cold discovery reuses the same private scan.
    // Only Weiwei calls this; each consumer still checks its current view ticket.
    const pending = catalogFlight.current ?? api<{ items: LocalSource[] }>(`/workspaces/${WORKSPACE}/local-conversations?refresh=${refresh}`);
    catalogFlight.current = pending;
    try {
      const catalog = await pending;
      if (ticket === epoch.current && request === catalogRequest.current) setSources(catalog.items);
    } catch (err) {
      if (ticket === epoch.current && request === catalogRequest.current) setCatalogError(errorText(err));
    } finally {
      if (catalogFlight.current === pending) catalogFlight.current = null;
      if (ticket === epoch.current && request === catalogRequest.current) setCatalogLoading(false);
    }
  }

  async function changeIdentity(next: Identity, openId: string | null = null) {
    const ticket = ++epoch.current;
    setReady(false);
    setBusy("identity");
    setError("");
    setNotice("");
    setPollError("");
    setSources([]);
    setCatalogLoading(false);
    setCatalogError("");
    setConversations([]);
    setSelected(null);
    setPreview(null);
    setSharedId(null);
    setQuery("");
    setPage(next === "weiwei" ? "mine" : "team");
    try {
      const session = await api<{ token: string }>("/auth/demo-session", json("POST", { user_id: next }));
      if (ticket !== epoch.current) return;
      sessionStorage.setItem("context-token", session.token);
      const workspaces = await api<Workspace[]>("/workspaces");
      if (ticket !== epoch.current) return;
      if (!workspaces.some(workspace => workspace.id === WORKSPACE)) throw new Error("The expo workspace is missing. Start this view with python3 scripts/expo.py.");
      const shared = await api<Conversation[]>(`/workspaces/${WORKSPACE}/conversations`);
      if (ticket !== epoch.current) return;
      setIdentity(next);
      sessionStorage.setItem(VIEW_KEY, next);
      setConversations(shared);
      if (openId && shared.some(row => row.id === openId)) {
        setSelected(openId);
        setPage("team");
      }
      setReady(true);
      // Private discovery must not block access to the already shared database.
      if (next === "weiwei") void loadCatalog(ticket);
    } catch (err) {
      if (ticket === epoch.current) setError(errorText(err));
    } finally {
      if (ticket === epoch.current) setBusy("");
    }
  }

  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const config = await api<{ mode: string }>("/auth/config");
        if (!live) return;
        if (config.mode !== "demo") { setBlocked(true); return; }
        await changeIdentity(sessionStorage.getItem(VIEW_KEY) === "sophia" ? "sophia" : "weiwei");
      } catch (err) { if (live) setError(errorText(err)); }
    })();
    return () => { live = false; epoch.current++; };
  }, []);

  useEffect(() => {
    if (!ready) return;
    let pending = false;
    const ticket = epoch.current;
    const timer = window.setInterval(() => {
      if (pending || acting.current) return;
      pending = true;
      const version = revision.current;
      void api<Conversation[]>(`/workspaces/${WORKSPACE}/conversations`).then(rows => {
        if (ticket !== epoch.current || version !== revision.current) return;
        setConversations(rows);
        setPollError("");
      }).catch(err => {
        if (ticket === epoch.current) setPollError(errorText(err));
      }).finally(() => { pending = false; });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [ready, identity]);

  async function action(name: string, run: () => Promise<void>) {
    if (acting.current) return;
    acting.current = true;
    setBusy(name);
    setError("");
    setNotice("");
    try { await run(); } catch (err) { setError(errorText(err)); }
    finally { acting.current = false; setBusy(""); }
  }

  function sharedSource(source: LocalSource) {
    return conversations.find(c => c.source_kind === "local" && c.provider === source.provider && c.external_id === source.external_id);
  }

  async function share(source: LocalSource) {
    if (identity !== "weiwei" || !ready) return;
    await action(source.id, async () => {
      const receipt = await api<Conversation>(`/workspaces/${WORKSPACE}/conversations/attach`, json("POST", {
        source_id: source.id, title: source.title.slice(0, 160), share_with_project: true,
      }));
      revision.current++;
      setConversations(rows => [receipt, ...rows.filter(row => row.id !== receipt.id)]);
      setNotice(`Shared “${receipt.title}” with the CS146S team.`);
      setSharedId(receipt.id);
      setPreview(null);
    });
  }

  async function inspect(source: LocalSource, offset = 0) {
    if (identity !== "weiwei") return;
    await action("preview", async () => {
      const data = await api<Preview>(`/workspaces/${WORKSPACE}/local-conversations/${source.id}/preview?offset=${offset}&limit=20`);
      setPreview(data);
    });
  }

  function navigate(next: "mine" | "team") {
    setPage(next); setSelected(null); setPreview(null); setQuery(""); setError(""); setNotice(""); setSharedId(null);
  }

  async function pause(row: Conversation) {
    await action("pause", async () => {
      const updated = await api<Conversation>(`/conversations/${row.id}`, json("PATCH", { state: row.state === "paused" ? "watching" : "paused" }));
      revision.current++;
      setConversations(rows => rows.map(c => c.id === row.id ? { ...c, ...updated } : c));
      setNotice(updated.state === "paused" ? "Updates paused. The shared history remains available." : "Updates resumed for this conversation.");
    });
  }

  const active = conversations.find(c => c.id === selected);
  const filteredSources = sources.filter(s => `${s.title} ${toolLabel(s.provider)} ${s.project}`.toLowerCase().includes(query.toLowerCase()));
  const filteredTeam = conversations.filter(c => `${c.title} ${toolLabel(c.provider)} ${c.owner_name || c.owner_id}`.toLowerCase().includes(query.toLowerCase()));
  const open = (id: string) => { setPreview(null); setSelected(id); setPage("team"); setError(""); setNotice(""); setSharedId(null); };

  return <div className="expo-app">
    <div className="expo-demo-bar"><span>Solo expo demo · two views on one computer</span>{ready && <label>View as <select aria-label="Demo view" value={identity} disabled={!!busy} onChange={e => void changeIdentity(e.target.value as Identity, selected)}><option value="weiwei">Weiwei</option><option value="sophia">Sophia — simulated</option></select></label>}</div>
    <div className="expo-shell">
      <aside className="expo-sidebar">
        <header className="expo-header"><span className="expo-brand-mark"><Layers size={20} aria-hidden="true" /></span><strong>CoForge</strong></header>
        <div className="expo-workspace"><span>Workspace</span><strong>CS146S team</strong></div>
        {ready && <nav className="expo-nav" aria-label="Workspace">
          {identity === "weiwei" && <button disabled={!!busy} aria-pressed={page === "mine"} onClick={() => navigate("mine")}><Laptop size={17} aria-hidden="true" />My conversations</button>}
          <button disabled={!!busy} aria-pressed={page === "team"} onClick={() => navigate("team")}><Users size={17} aria-hidden="true" />Team conversations <span>{conversations.length}</span></button>
        </nav>}
        <div className="expo-person"><span className="expo-avatar" aria-hidden="true">{identity === "weiwei" ? "W" : "S"}</span><div><strong>{identity === "weiwei" ? "Weiwei" : "Sophia"}</strong><span>{identity === "weiwei" ? "Your workspace" : "Simulated teammate"}</span></div></div>
      </aside>
      <div className="expo-content">
      <main className="expo-main">
        {blocked ? <div className="expo-empty"><h1>This view is for the local expo demo</h1><p>This server uses account sign-in. Open the normal app here, or run the separate local expo launcher.</p><a className="secondary" href="/">Open CoForge</a></div> : <>
          {error && <div className="alert" role="alert">{error}</div>}
          {pollError && <div className="alert" role="alert">Updates could not be checked. Showing the last loaded copy. {pollError}</div>}
          {notice && <div className="expo-notice" role="status"><span><Check size={17} />{notice}</span>{identity === "weiwei" && sharedId && <button className="primary" disabled={!!busy} onClick={() => void changeIdentity("sophia", sharedId)}>View as Sophia</button>}</div>}
          {!ready ? <div className="expo-empty">{error ? <button className="secondary" onClick={() => window.location.reload()}>Try again</button> : <p>Opening the local demo…</p>}</div> : preview ? <>
            <button className="back-link" disabled={!!busy} onClick={() => setPreview(null)}>Back to my conversations</button>
            <div className="expo-title"><div><p className="expo-eyebrow">Private preview · not shared</p><h1>{preview.source.title}</h1><p>{preview.redaction}</p></div><button className="primary" disabled={!!busy} onClick={() => void share(preview.source)}>Share to team</button></div>
            <div className="source-messages">{preview.messages.map((message, index) => <MessageCard key={message.id || index} message={message} provider={preview.source.provider} />)}</div>
            <div className="expo-pagination"><button className="secondary" disabled={!!busy || preview.offset === 0} onClick={() => void inspect(preview.source, Math.max(0, preview.offset - 20))}>Previous messages</button><span>{preview.message_count} messages · tools are included when shared</span><button className="secondary" disabled={!!busy || !preview.has_more} onClick={() => void inspect(preview.source, preview.offset + 20)}>Next messages</button></div>
          </> : selected ? <>
            <div className="expo-handoff">
              <div><strong>{identity === "sophia" ? "Sophia’s view" : "Your shared conversation"}</strong><p>{identity === "sophia" ? "Simulated teammate · reading the shared database copy" : "Show your teammate the same conversation, starting with its overview."}</p></div>
              <div className="expo-row-actions">
                {active?.owner_id === identity && active.source_kind === "local" && <button className="secondary" disabled={!!busy} onClick={() => void pause(active)}>{active.state === "paused" ? <Play size={15} /> : <Pause size={15} />}{active.state === "paused" ? "Resume updates" : "Pause updates"}</button>}
                <button className={identity === "weiwei" ? "primary" : "secondary"} disabled={!!busy} onClick={() => void changeIdentity(identity === "weiwei" ? "sophia" : "weiwei", selected)}>{identity === "weiwei" ? "View as Sophia" : "Return to Weiwei"}</button>
              </div>
            </div>
            <ConversationView key={`${identity}:${selected}`} id={selected} row={active} listLoaded={true} wid={WORKSPACE} settings={NO_MODEL} canManage={false} isOwner={false} focus={null} presentation="expo" onBack={() => setSelected(null)} onGone={() => { setSelected(null); setNotice("This conversation is no longer shared."); }} onManage={() => undefined} onAsk={() => undefined} onOpenModel={() => undefined} />
          </> : <>
            <div className="expo-title"><div><p className="expo-eyebrow">{page === "mine" ? "On this computer" : "Shared workspace"}</p><h1>{page === "mine" ? "My conversations" : "Team conversations"}</h1><p>{page === "mine" ? "Choose a Codex or Claude Code chat to share with your team." : identity === "sophia" ? "Sophia’s simulated view reads the shared database copy." : "Read the conversations your team has shared."}</p></div>{page === "mine" && <button className="secondary" disabled={!!busy || catalogLoading} onClick={() => void loadCatalog(epoch.current, true)}><RefreshCw size={15} />{catalogLoading ? "Finding chats…" : "Refresh list"}</button>}</div>
            {page === "mine" && <p className="expo-sharing-scope">Share messages and tool activity with the CS146S team. Selected chats keep updating until paused.</p>}
            {page === "mine" && catalogError && <div className="alert" role="alert"><span>{catalogError} Your team’s shared conversations are still available.</span><button className="secondary" disabled={catalogLoading} onClick={() => void loadCatalog(epoch.current, true)}>Retry finding chats</button></div>}
            <div className="expo-list-toolbar"><label className="expo-search"><Search size={17} aria-hidden="true" /><input aria-label="Search conversations" placeholder={page === "mine" ? "Find a conversation…" : "Search shared conversations…"} value={query} onChange={e => setQuery(e.target.value)} /></label><span>{page === "mine" && catalogLoading ? "Loading local list…" : `${page === "mine" ? filteredSources.length : filteredTeam.length} conversations`}</span></div>
            {page === "mine" && catalogLoading && !sources.length && <div className="expo-empty" role="status"><h2>Finding your local chats…</h2><p>You can open Team conversations while this list loads. Nothing is shared automatically.</p></div>}
            <div className="expo-list">
              {page === "mine" ? filteredSources.map(source => { const shared = sharedSource(source); return <article className="expo-chat" key={source.id}>
                <div className="expo-chat-info"><span className="expo-chat-icon" aria-hidden="true"><MessageSquare size={18} /></span><div><h2>{source.title}</h2><p><span className="expo-provider">{toolLabel(source.provider)}</span><span>{source.project.split(/[\\/]/).filter(Boolean).pop() || "Local chat"}</span><span>{ago(source.updated_at)}</span></p></div></div>
                <div className="expo-row-actions">{shared ? <><span className="expo-shared"><Check size={15} />Shared</span><button className="secondary" disabled={!!busy} onClick={() => open(shared.id)}>Open</button></> : <><button className="text-button" aria-label={`Preview ${source.title}`} disabled={!!busy} onClick={() => void inspect(source)}>Preview</button><button className="primary" aria-label={`Share ${source.title}`} disabled={!!busy} onClick={() => void share(source)}>{busy === source.id ? "Sharing…" : "Share to team"}</button></>}</div>
              </article>; }) : filteredTeam.map(conversation => <article className="expo-chat" key={conversation.id}>
                <div className="expo-chat-info"><span className="expo-chat-icon" aria-hidden="true"><MessageSquare size={18} /></span><div><button className="expo-chat-title" onClick={() => open(conversation.id)}>{conversation.title}</button><p><span className="expo-provider">{toolLabel(conversation.provider)}</span><span>Shared by {conversation.owner_name || (conversation.owner_id === "weiwei" ? "Weiwei" : "Sophia")}</span></p><State conversation={conversation} /></div></div><button className="secondary" onClick={() => open(conversation.id)}>Open conversation</button>
              </article>)}
            </div>
            {(page === "mine" ? !catalogLoading && !catalogError && !filteredSources.length : !filteredTeam.length) && <div className="expo-empty"><MessageSquare size={24} /><h2>{query ? "No matching conversations" : page === "mine" ? "No local conversations found" : "No conversations shared yet"}</h2><p>{query ? "Try a different title or assistant name." : page === "mine" ? "Start a Codex or Claude Code chat on this Mac, then refresh the list." : "Share a conversation as Weiwei, then open it here."}</p>{identity === "sophia" && !query && <button className="secondary" onClick={() => void changeIdentity("weiwei")}>Switch to Weiwei</button>}</div>}
            {page === "mine" && <p className="expo-footnote">Showing up to 500 recent chats. Unselected conversations stay private. Preview is optional; Share to team is your confirmation.</p>}
          </>}
        </>}
      </main>
      <footer className="expo-footer">Local presentation · Sophia’s participation is simulated · sharing and storage use the app’s database</footer>
      </div>
    </div>
  </div>;
}
