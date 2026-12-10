import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowLeft, Check, ChevronRight, Download, Folder, Layers, ListChecks, LogOut, Plus, RefreshCw, Settings, Sparkles } from "lucide-react";
import { ago, api, ApiError, json } from "./api";
import { useConnectionReads } from "./connection";
import { ProjectActivity } from "./ProjectActivity";
import { Dialog } from "./components";
import { AgentPairing } from "./AgentPairing";
import { InviteTeammate, JoinProject } from "./ProjectInvites";
import { ProjectSettings } from "./ProjectSettings";
import { AutoSync, CollaboratorChats, RemoveChatButton, supportsAutoSync } from "./CollaboratorChats";
import { ComputersView } from "./team";
import { ConversationView, toolLabel } from "./history";
import type { AnswerSettings, Conversation, DeviceConnection, LocalSource } from "./conversationTypes";
import { MODEL_PROVIDERS, modelProviderLabel } from "./conversationTypes";
import type { Member, Person, Workspace as Project } from "./types";
import { canManageProject } from "./types";
import "./style.css";
import "./consultation.css";
import "./history.css";
import "./workspace.css";

const EMPTY_SETTINGS: AnswerSettings = { configured: false, provider: null, model: null, key_storage: "", mode: "not_configured" };
const message = (error: unknown) => error instanceof Error ? error.message : "Something went wrong. Try again.";
type Catalog = { items: LocalSource[]; connected: boolean; hosted?: boolean; offline?: boolean; label?: string };
type ProgressCitation = { conversation_id: string; ordinal: number; quote: string; title: string; owner_name: string };
type ProjectSnapshot = {
  coverage: string; provider: string; model: string; generated_at: string; stale: boolean;
  source_conversations: { id: string; title: string; revision: number; detail?: string; event_count?: number }[];
};
type ProjectBrief = ProjectSnapshot & { text: string; citations: ProgressCitation[] };
type ProjectDecisions = ProjectSnapshot & { decisions: { topic: string; decision: string; citations: ProgressCitation[] }[] };

function readableReport<T extends ProjectSnapshot>(report: T | null, rows: Conversation[]): T | null {
  if (!report) return null;
  const byId = new Map(rows.map(row => [row.id, row]));
  return report.source_conversations.every(source => {
    const current = byId.get(source.id);
    // A changed revision can include an edited or removed message, even if the count is unchanged.
    return current && current.revision <= source.revision && (!source.detail || current.detail === source.detail) &&
      (source.event_count === undefined || (current.event_count ?? current.message_count) >= source.event_count);
  }) ? report : null;
}

function SourceLinks({ citations, onOpen }: { citations: ProgressCitation[]; onOpen: (id: string, ordinal: number) => void }) {
  return <div className="cf-citations">{citations.map((citation, i) => <button
    key={citation.conversation_id + ":" + citation.ordinal + ":" + i} title={citation.quote}
    onClick={() => onOpen(citation.conversation_id, citation.ordinal)}>{citation.title} · #{citation.ordinal}</button>)}</div>;
}

function ProjectDevices({ project, me, canManage, onBack, onReadOnly }: {
  project: Project; me: Person; canManage: boolean; onBack: () => void; onReadOnly: () => void;
}) {
  const [connections, setConnections] = useState<DeviceConnection[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const { read, reconnecting } = useConnectionReads();
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void read<DeviceConnection[]>(`/workspaces/${project.id}/connections`, controller.signal).then(devices => {
      if (!controller.signal.aborted) setConnections(devices);
    }).catch(err => {
      if (!controller.signal.aborted) { setConnections(null); setError(message(err)); }
    });
    return () => controller.abort();
  }, [project.id, attempt]);
  return <section className="cf-agent-setup">
    <button className="text-button cf-return" onClick={onBack}><ArrowLeft size={16} />Back to {project.name}</button>
    {error ? <div className="alert" role="alert">{error}<button className="text-button" onClick={() => setAttempt(n => n + 1)}>Retry</button></div>
      : <ComputersView wid={project.id} meId={me.id} isOwner={canManage} connections={connections ?? []}
          waiting={reconnecting ? "Reconnecting to CoForge…" : connections ? "" : "Loading devices…"} manageOnly onChanged={() => setAttempt(n => n + 1)} />}
    <button className="text-button" onClick={onReadOnly}>Connect for reading only</button>
  </section>;
}

export default function Workspace() {
  const requestedAccount = new URLSearchParams(window.location.search).get("account");
  const [email, setEmail] = useState(requestedAccount === "sophia" ? "sophia@coforge.local" : requestedAccount === "weiwei" ? "weiwei@coforge.local" : "");
  const [password, setPassword] = useState("");
  const [me, setMe] = useState<Person | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const { read, reconnecting } = useConnectionReads();
  const signingOut = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void (async () => {
      if (!sessionStorage.getItem("context-token")) { setLoading(false); return; }
      try {
        const person = await read<Person>("/me", controller.signal);
        if (controller.signal.aborted) return;
        // A newly opened tab may inherit its opener's sessionStorage. A named
        // account link must still ask for that account's own login.
        if (["weiwei", "sophia"].includes(requestedAccount || "") && person.id !== requestedAccount) sessionStorage.removeItem("context-token");
        else setMe(person);
        setLoading(false);
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 401) {
          sessionStorage.removeItem("context-token");
          setLoading(false);
        }
        setError(message(err));
      }
    })();
    return () => controller.abort();
  }, [attempt, requestedAccount, read]);
  async function login(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const result = await api<{ user_id: string; name: string; token: string }>("/auth/login", json("POST", { email: email.trim(), password }));
      sessionStorage.setItem("context-token", result.token);
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      setPassword(""); setMe({ id: result.user_id, name: result.name });
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }
  async function logout() {
    if (signingOut.current) return;
    signingOut.current = true;
    const token = sessionStorage.getItem("context-token");
    try { await api("/auth/logout", { method: "POST" }); }
    finally {
      if (sessionStorage.getItem("context-token") === token) { sessionStorage.removeItem("context-token"); setMe(null); setPassword(""); }
      signingOut.current = false;
    }
  }
  if (loading) return <div className="cf-login">{error
    ? <div className="alert" role="alert">{error}<button onClick={() => setAttempt(n => n + 1)}>Retry</button></div>
    : <p role="status">{reconnecting ? "Reconnecting to CoForge…" : "Opening CoForge…"}</p>}</div>;
  if (!me) return <div className="cf-login"><div className="cf-login-card">
    <div className="cf-brand"><Layers size={25} aria-hidden="true" /><span>CoForge</span></div>
    <h1>Sign in</h1>
    <form onSubmit={event => void login(event)}>
      <label>Email<input required type="email" autoComplete="username" value={email} onChange={event => setEmail(event.target.value)} /></label>
      <label>Password<input required type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} /></label>
      {error && <p className="cf-error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
    </form>
  </div></div>;
  return <ProjectWorkspace key={me.id} me={me} onLogout={() => { void logout().catch(err => setError(message(err))); }} onExpired={() => { sessionStorage.removeItem("context-token"); setMe(null); setError("Your session expired. Sign in again."); }} />;
}

function projectFromLocation() {
  return window.location.hash.match(/^#project\/([a-zA-Z0-9_-]+)$/)?.[1] || "";
}

function ProjectWorkspace({ me, onLogout, onExpired }: { me: Person; onLogout: () => void; onExpired: () => void }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [wid, setWid] = useState(projectFromLocation);
  const [invitation, setInvitation] = useState(() => new URLSearchParams(window.location.search).get("invite") || "");
  const [dialog, setDialog] = useState<"new" | "join" | null>(invitation ? "join" : null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const { read, reconnecting } = useConnectionReads();
  const project = projects.find(item => item.id === wid);

  useEffect(() => {
    if (invitation) {
      const url = new URL(window.location.href);
      url.searchParams.delete("invite");
      window.history.replaceState(null, "", url);
    }
    function restorePage() {
      const id = projectFromLocation();
      setDialog(null);
      setWid(id);
      if (!id) setAttempt(value => value + 1);
    }
    window.addEventListener("popstate", restorePage);
    return () => window.removeEventListener("popstate", restorePage);
  }, [invitation]);

  useEffect(() => {
    if (project) return;
    const controller = new AbortController();
    setError("");
    let fetching = false;
    let stopped = false;
    async function refreshDirectory() {
      if (fetching || stopped) return;
      fetching = true;
      try {
        const next = await read<Project[]>("/workspaces", controller.signal);
        if (!controller.signal.aborted) { setLoading(false); setProjects(next); }
      } catch (err) {
        if (controller.signal.aborted) return;
        stopped = true;
        if (err instanceof ApiError && err.status === 401) onExpired();
        else setError(message(err));
      } finally { fetching = false; }
    }
    void refreshDirectory();
    const timer = window.setInterval(() => { if (!document.hidden) void refreshDirectory(); }, 10000);
    window.addEventListener("focus", refreshDirectory);
    return () => { controller.abort(); window.clearInterval(timer); window.removeEventListener("focus", refreshDirectory); };
  }, [project?.id, attempt, read]);

  function navigate(id: string) {
    const url = new URL(window.location.href);
    url.hash = id ? `project/${id}` : "";
    window.history.pushState(null, "", url);
    setWid(id);
    if (!id) setAttempt(value => value + 1);
  }
  function enterProject(value: Project) {
    setProjects(old => [...old.filter(item => item.id !== value.id), value]);
    setInvitation("");
    setDialog(null);
    navigate(value.id);
  }
  function leaveUnavailableProject(id: string) {
    const url = new URL(window.location.href);
    url.hash = "";
    window.history.replaceState(null, "", url);
    setProjects(current => current.filter(item => item.id !== id));
    setWid("");
    setAttempt(value => value + 1);
  }
  return <div className="cf-workspace">
    <header className="cf-topbar"><div className="cf-brand"><Layers size={23} aria-hidden="true" /><span>CoForge</span></div>
      <div className="cf-account"><span>{me.name}</span><button className="cf-icon" aria-label="Sign out" title="Sign out" onClick={onLogout}><LogOut size={18} /></button></div>
    </header>
    <main className="cf-main">
      {project && !loading ? <>
        <nav aria-label="Project navigation"><button className="text-button cf-return" onClick={() => navigate("")}><ArrowLeft size={16} />Projects</button></nav>
        <ProjectContent key={project.id} me={me} project={project} onExpired={onExpired} onGone={() => leaveUnavailableProject(project.id)} />
      </> : <>
        <div className="cf-page-heading cf-directory-heading">
          <h1>Projects</h1>
          <div className="cf-actions">
            <button className="text-button" disabled={loading || !!error} onClick={() => setDialog("join")}>Join project</button>
            <button className="primary" disabled={loading || !!error} onClick={() => setDialog("new")}><Plus size={17} />New Project</button>
          </div>
        </div>
        {reconnecting && <p className="cf-muted" role="status">Reconnecting to CoForge…</p>}
        {error ? <div className="alert" role="alert">{error}<button onClick={() => setAttempt(value => value + 1)}>Retry</button></div>
          : loading ? !reconnecting && <p className="cf-muted" role="status">Loading projects…</p>
          : projects.length ? <ul className="cf-projects">{projects.map(item => <li key={item.id}>
            <button className="cf-project-row" aria-label={item.name} onClick={() => navigate(item.id)}>
              <span className="cf-folder"><Folder size={21} aria-hidden="true" /></span>
              <span className="cf-project-copy"><strong>{item.name}</strong>{item.description && <span>{item.description}</span>}</span>
              <ChevronRight size={18} aria-hidden="true" />
            </button>
          </li>)}</ul> : <p className="cf-empty">No projects yet. Create one or join with an invitation.</p>}
      </>}
      {dialog === "new" && <CreateProject onCreated={enterProject} onClose={() => setDialog(null)} />}
      {dialog === "join" && !loading && <JoinProject initialCode={invitation} onJoined={enterProject} onClose={() => { setDialog(null); setInvitation(""); }} />}
    </main>
  </div>;
}

function CreateProject({ onCreated, onClose }: { onCreated: (project: Project) => void; onClose: () => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || submitting.current) return;
    submitting.current = true;
    setSaving(true); setError("");
    try {
      const project = await api<Project>("/workspaces", json("POST", { name: name.trim() }));
      onCreated(project);
    } catch (err) {
      submitting.current = false;
      setSaving(false); setError(message(err));
    }
  }
  return <Dialog title="New Project" onClose={() => { if (!submitting.current) onClose(); }}>
    <form className="cf-model-form" onSubmit={create}>
      <label>Project name<input value={name} required maxLength={100} onChange={event => setName(event.target.value)} /></label>
      {error && <p className="cf-error" role="alert">{error}</p>}
      <button className="primary" disabled={saving || !name.trim()}>{saving ? "Creating…" : "Create project"}</button>
    </form>
  </Dialog>;
}

function ProjectContent({ me, project, onExpired, onGone }: { me: Person; project: Project; onExpired: () => void; onGone: () => void }) {
  const wid = project.id;
  const [rows, setRows] = useState<Conversation[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [settings, setSettings] = useState<AnswerSettings>(EMPTY_SETTINGS);
  const summaryModel = settings.configured ? settings.model : settings.brief_model;
  const summaryProvider = settings.configured ? settings.provider : settings.brief_provider;
  const [catalog, setCatalog] = useState<Catalog>({ connected: true, items: [] });
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [chosenAutoSync, setChosenAutoSync] = useState<boolean | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ ordinal: number; nonce: number } | null>(null);
  const [savedProgress, setProgress] = useState<ProjectBrief | null>(null);
  const [savedDecisions, setDecisions] = useState<ProjectDecisions | null>(null);
  const progress = readableReport(savedProgress, rows);
  const decisions = readableReport(savedDecisions, rows);
  const [collaboratorId, setCollaboratorId] = useState<string | null>(null);
  const [showModel, setShowModel] = useState(false);
  const [agentMode, setAgentMode] = useState<"sharing" | "read" | null>(null);
  const [promptCopied, setPromptCopied] = useState(false);
  const [showDevices, setShowDevices] = useState(false);
  const [showShare, setShowShare] = useState(false);
  const [removeId, setRemoveId] = useState<string | null>(null);
  const [showInvite, setShowInvite] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const active = useRef(true);
  const revision = useRef(0);
  const acting = useRef(false);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const { read, reconnecting } = useConnectionReads();
  const catalogConnection = useConnectionReads();
  const membersVersion = useRef(0);
  const myRole = members.find(member => member.user_id === me.id)?.role;
  const canManage = canManageProject(myRole);
  const selectedRow = rows.find(row => row.id === selected);
  const canRemove = (row: Conversation) => row.owner_id === me.id || canManage;
  const removeTarget = rows.find(row => row.id === removeId && canRemove(row));
  const source = catalog.items.find(item => item.id === sourceId);
  const existingShare = source && rows.find(row => row.owner_id === me.id && row.provider === source.provider && row.external_id === source.external_id);
  const pickerAutoSync = chosenAutoSync ?? (existingShare ? existingShare.state !== "paused" : !source?.hosted);
  const stale = progress && (progress.stale || progress.source_conversations.length !== rows.length);
  const decisionsStale = decisions && (decisions.stale || decisions.source_conversations.length !== rows.length);
  function failed(err: unknown) { if (active.current) { if (err instanceof ApiError && err.status === 401) onExpired(); else setError(message(err)); } }
  useEffect(() => {
    if (removeId && !removeTarget) setRemoveId(null);
  }, [removeId, removeTarget]);
  async function refreshMembers(signal: AbortSignal) {
    const version = membersVersion.current;
    try {
      const next = await read<Member[]>(`/workspaces/${wid}/members`, signal);
      if (!signal.aborted && version === membersVersion.current) setMembers(next);
    } catch (err) {
      if (signal.aborted) return;
      if (err instanceof ApiError && (err.status === 403 || err.status === 404)) onGone();
      else failed(err);
    }
  }
  async function refreshRows(signal?: AbortSignal) {
    const version = revision.current;
    const path = `/workspaces/${wid}/conversations`;
    const next = signal ? await read<Conversation[]>(path, signal) : await api<Conversation[]>(path);
    if (active.current && !signal?.aborted && version === revision.current) {
      setRows(next); setLoaded(true);
      setProgress(old => readableReport(old, next));
      setDecisions(old => readableReport(old, next));
    }
  }
  useEffect(() => {
    const waitingForSetup = agentMode === "sharing" && promptCopied;
    if (!showShare && !waitingForSetup) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let previouslyDisconnected = false;
    let autoRefresh = false;
    let pending = false;
    setCatalogLoading(true); setCatalogError("");
    async function refresh() {
      if (pending) return;
      window.clearTimeout(timer); pending = true;
      try {
        const data = await catalogConnection.read<Catalog>(`/workspaces/${wid}/device/chats`, controller.signal);
        if (controller.signal.aborted) return;
        autoRefresh = !!data.hosted || !data.connected;
        setCatalog(data); setCatalogError("");
        setSourceId(value => data.items.some(item => item.id === value) ? value : "");
        if (waitingForSetup && previouslyDisconnected && data.connected) {
          openSharing();
          return;
        }
        previouslyDisconnected = !data.connected;
        // A standalone launcher profile scans on demand. A connected helper updates its own title index.
        if (autoRefresh) timer = window.setTimeout(() => void refresh(), 4000);
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 404) setCatalog({ connected: false, items: [] });
        else if (err instanceof ApiError && err.status === 401) onExpired();
        else setCatalogError(message(err));
      } finally {
        pending = false;
        if (!controller.signal.aborted) setCatalogLoading(false);
      }
    }
    const onFocus = () => { if (autoRefresh) void refresh(); };
    window.addEventListener("focus", onFocus);
    void refresh();
    return () => { controller.abort(); window.clearTimeout(timer); window.removeEventListener("focus", onFocus); };
  }, [wid, showShare, agentMode, promptCopied, catalogAttempt, catalogConnection.read]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    active.current = true;
    const report = (err: unknown) => { if (!signal.aborted) failed(err); };
    void read<AnswerSettings>(`/workspaces/${wid}/answering`, signal).then(value => { if (!signal.aborted) setSettings(value); }).catch(report);
    let rowsPending = false, membersPending = false;
    function poll() {
      if (acting.current) return;
      if (!rowsPending) {
        rowsPending = true;
        void refreshRows(signal).catch(report).finally(() => { rowsPending = false; });
      }
      if (!membersPending) {
        membersPending = true;
        void refreshMembers(signal).finally(() => { membersPending = false; });
      }
    }
    poll();
    const timer = window.setInterval(poll, 3000);
    return () => { active.current = false; controller.abort(); window.clearInterval(timer); };
  }, []);
  async function action(name: string, run: () => Promise<void>) {
    if (acting.current) return;
    acting.current = true; setBusy(name); setError(""); setNotice("");
    try { await run(); } catch (err) { failed(err); }
    finally { acting.current = false; if (active.current) setBusy(""); }
  }
  function open(id: string, ordinal?: number) {
    setSelected(id); setFocus(ordinal === undefined ? null : { ordinal, nonce: Date.now() }); setNotice("");
  }
  function syncSourceId(row: Conversation) {
    if (row.owner_id === me.id && typeof row.sync_pending === "boolean") return row.id;
    if (row.owner_id !== me.id || row.source_kind !== "connector" || row.detail !== "full" || !catalog.connected || catalogError) return undefined;
    return catalog.items.find(item => item.provider === row.provider && item.external_id === row.external_id)?.id;
  }
  function openSharing() {
    setError(""); setSourceId(""); setChosenAutoSync(null); setAgentMode(null); setShowShare(true);
  }
  function connectComputer() { setPromptCopied(false); setShowShare(false); setAgentMode("sharing"); }
  function manageDevices() { setAgentMode(null); setShowShare(false); setShowDevices(true); }
  async function share(sourceId: string, previous?: Conversation, autoSync?: boolean) {
    await action("share", async () => {
      const receipt = await api<Conversation>(`/workspaces/${wid}/device/share`, json("POST", {
        source_id: sourceId, share_with_project: true, expected_share_id: previous?.id, auto_sync: autoSync,
      }));
      if (!active.current) return;
      revision.current++; setRows(old => [{ ...receipt, owner_name: receipt.owner_name || me.name }, ...old.filter(row => row.id !== receipt.id)]);
      setShowShare(false);
      if (collaboratorId && collaboratorId !== me.id) setCollaboratorId(me.id);
      if (!receipt.sync_pending) setNotice(previous ? `Updated “${receipt.title}”.` : `Connected “${receipt.title}”.`);
    });
  }
  async function generate(kind: "brief" | "decisions") {
    await action(kind, async () => {
      const latest = await api<AnswerSettings>(`/workspaces/${wid}/answering`);
      if (!active.current) return;
      setSettings(latest);
      if (!latest.configured && !latest.brief_model) {
        if (canManage) setShowModel(true);
        else setError("Ask the project owner or an admin to connect a model.");
        return;
      }
      const path = `/workspaces/${wid}/${kind}`;
      if (kind === "brief") {
        const result = await api<ProjectBrief>(path, { method: "POST" });
        if (active.current) setProgress(result);
      } else {
        const result = await api<ProjectDecisions>(path, { method: "POST" });
        if (active.current) setDecisions(result);
      }
    });
  }
  async function downloadHistory(chat?: Conversation) {
    await action("download", async () => {
      const scope = chat ? `/conversations/${encodeURIComponent(chat.id)}` : "";
      const response = await fetch(`/api/workspaces/${wid}${scope}/history/export`, { headers: { Authorization: `Bearer ${sessionStorage.getItem("context-token") || ""}` } });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new ApiError(result.detail || "Could not download history.", response.status);
      }
      const blob = await response.blob();
      if (!active.current) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a"); link.href = url; link.download = chat ? `${(chat.title.replace(/[^\p{L}\p{N} ._-]/gu, "-").trim().slice(0, 100) || "coforge-chat")}.txt` : "coforge-project-history.txt";
      document.body.appendChild(link); link.click(); link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(chat ? "Chat downloaded." : "Project context downloaded.");
    });
  }
  async function setAutoSync(row: Conversation, enabled: boolean) {
    if (row.owner_id !== me.id || !supportsAutoSync(row)) return;
    await action("auto-sync", async () => {
      const result = await api<Conversation>(`/conversations/${row.id}`, json("PATCH", { state: enabled ? "watching" : "paused" }));
      if (active.current) { revision.current++; setRows(old => old.map(item => item.id === row.id ? { ...item, ...result } : item)); }
    });
  }
  function askToRemove(row: Conversation) {
    if (canRemove(row)) { setError(""); setRemoveId(row.id); }
  }
  async function removeChat(row: Conversation) {
    if (!canRemove(row)) return;
    await action("remove", async () => {
      await api(`/conversations/${encodeURIComponent(row.id)}`, json("PATCH", { state: "detached" }));
      if (!active.current) return;
      revision.current++;
      setRows(current => current.filter(chat => chat.id !== row.id));
      setProgress(null); setDecisions(null); setRemoveId(null);
      if (selected === row.id) { setSelected(null); setFocus(null); }
      setNotice(`Removed “${row.title}” from ${project.name}.`);
    });
  }
  return <>
    {reconnecting && <p className="cf-muted" role="status">Reconnecting to CoForge…</p>}
    {error && !showShare && !removeTarget && <div className="alert" role="alert">{error}<button className="text-button" onClick={() => { setError(""); void refreshRows().catch(failed); }}>Dismiss</button></div>}
    {notice && <div className="cf-notice" role="status"><Check size={16} />{notice}</div>}
    {showDevices ? <ProjectDevices project={project} me={me} canManage={canManage} onBack={() => setShowDevices(false)} onReadOnly={() => setAgentMode("read")} /> : selected ? <section className="cf-conversation">
      {selectedRow && <div className="cf-detail-actions">
        {supportsAutoSync(selectedRow) && <AutoSync title={selectedRow.title} enabled={selectedRow.state !== "paused"} disabled={!!busy}
          ownerName={selectedRow.owner_name || selectedRow.owner_id}
          onChange={selectedRow.owner_id === me.id ? enabled => void setAutoSync(selectedRow, enabled) : undefined} />}
        <button className="secondary" disabled={!!busy} onClick={() => void downloadHistory(selectedRow)}><Download size={15} />Download chat (.txt)</button>
        {canRemove(selectedRow) && <RemoveChatButton title={selectedRow.title} disabled={!!busy} onClick={() => askToRemove(selectedRow)} />}
      </div>}
      <ConversationView key={selected} id={selected} row={selectedRow} listLoaded={loaded} wid={wid} settings={settings} canManage={false} isOwner={canManage} focus={focus} presentation="workspace" onBack={() => { setSelected(null); setFocus(null); }} onGone={() => { setSelected(null); void refreshRows().catch(failed); }} onManage={() => undefined} onAsk={() => undefined} onOpenModel={() => setShowModel(true)} />
    </section> : <>
      <div className="cf-page-heading cf-project-heading">
        <div><h1>{project.name}</h1>{project.description && <p className="cf-muted">{project.description}</p>}</div>
        <div className="cf-actions">
          <button className="primary" disabled={!!busy} onClick={openSharing}><Plus size={16} />Connect a chat</button>
          <button className="secondary" disabled={!!busy || !rows.length} onClick={() => void downloadHistory()}><Download size={16} />Download project context</button>
          <button className="text-button" onClick={connectComputer}>Connect this computer</button>
          {canManage && <button className="cf-icon" aria-label="Project settings" title="Project settings" onClick={() => setShowSettings(true)}><Settings size={18} /></button>}
        </div>
      </div>
      {loaded && <ProjectActivity key={wid} wid={wid} version={rows.map(row => `${row.id}/${row.revision}`).sort().join(",")} />}
      <section className="cf-brief" aria-label="Project summary">
        <div className="cf-brief-top">
          <div className="cf-brief-label"><Sparkles size={17} aria-hidden="true" /><h2>Project summary</h2></div>
          <button className="secondary" disabled={!!busy || !rows.length} onClick={() => void generate("brief")}>
            {busy === "brief" ? "Summarizing…" : progress ? "Refresh summary" : "Summarize project"}
          </button>
        </div>
        {progress ? <>
          <p className="cf-brief-text">{progress.text}</p>
          <details className="cf-coverage"><summary>{stale ? "Shared chats have changed · " : ""}Sources and coverage</summary>
            <p>{progress.coverage} · {modelProviderLabel(progress.provider)} · {progress.model} · {ago(progress.generated_at)}</p>
            <SourceLinks citations={progress.citations} onOpen={open} />
          </details>
        </> : <p className="cf-small">{rows.length
          ? summaryModel ? `${modelProviderLabel(summaryProvider ?? null)} · ${summaryModel}` : "Summarize progress across everyone’s shared chats."
          : "Connect a chat to summarize the project."}</p>}
      </section>
      <section className="cf-brief" aria-labelledby="project-decisions-heading">
        <div className="cf-brief-top">
          <div className="cf-brief-label"><ListChecks size={17} aria-hidden="true" /><h2 id="project-decisions-heading">Decisions by topic</h2></div>
          <button className="secondary" disabled={!!busy || !rows.length} onClick={() => void generate("decisions")}>
            {busy === "decisions" ? "Finding decisions…" : decisions ? "Refresh decisions" : "Find decisions"}
          </button>
        </div>
        {decisions && <>
          {decisionsStale && <p className="cf-small" role="status">Shared chats have changed. Refresh decisions for the latest choices.</p>}
          {decisions.decisions.length ? <table className="cf-decisions" aria-labelledby="project-decisions-heading">
            <thead><tr><th scope="col">Topic</th><th scope="col">Decision</th></tr></thead>
            <tbody>{decisions.decisions.map(row => <tr key={row.topic}>
              <th scope="row">{row.topic}</th>
              <td>{row.decision}<SourceLinks citations={row.citations} onOpen={open} /></td>
            </tr>)}</tbody>
          </table> : <p className="cf-small" role="status">No confirmed decisions found in the shared chats.</p>}
          <details className="cf-coverage"><summary>Coverage</summary>
            <p>{decisions.coverage} · {modelProviderLabel(decisions.provider)} · {decisions.model} · {ago(decisions.generated_at)}</p>
          </details>
        </>}
      </section>
      <CollaboratorChats viewerId={me.id} members={members} rows={rows} loaded={loaded} busy={!!busy} selected={collaboratorId}
        onSelect={setCollaboratorId} onOpen={open} onDownload={row => void downloadHistory(row)} canRemove={canRemove} onRemove={askToRemove} onAutoSync={setAutoSync}
        canSyncNow={row => !!syncSourceId(row)} onSyncNow={row => { const id = syncSourceId(row); if (id) void share(id, row); }} />
    </>}
    {agentMode && <AgentPairing project={project} account={me.id} sharing={agentMode === "sharing"} onClose={() => setAgentMode(null)} onManage={manageDevices}
      onChoose={agentMode === "sharing" ? openSharing : undefined} onCopied={() => setPromptCopied(true)} />}
    {showSettings && canManage && <ProjectSettings project={project} members={members} isOwner={myRole === "owner"}
      viewerId={me.id} onInvite={() => { setShowSettings(false); setShowInvite(true); }}
      onMemberRemoved={id => {
        membersVersion.current++;
        setMembers(current => current.filter(member => member.user_id !== id));
        if (id === me.id) onGone();
      }}
      onClose={() => setShowSettings(false)} onModel={() => { setShowSettings(false); setShowModel(true); }}
      onRoleChange={updated => {
        membersVersion.current++;
        setMembers(current => current.map(member => member.user_id === updated.user_id ? updated : member));
      }} onDeleted={onGone} />}
    {showInvite && canManage && <InviteTeammate wid={wid} onClose={() => setShowInvite(false)} />}
    {removeTarget && <Dialog title="Remove chat from project?" onClose={() => { if (!acting.current) { setError(""); setRemoveId(null); } }}>
      <p>Remove <strong>{removeTarget.title}</strong> from <strong>{project.name}</strong>? This stops future updates and removes the chat from the team’s shared context. The original stays on its owner’s computer.</p>
      {error && <p className="cf-error" role="alert">{error}</p>}
      <div className="cf-confirm-actions">
        <button className="secondary" disabled={!!busy} onClick={() => { setError(""); setRemoveId(null); }}>Cancel</button>
        <button className="danger" disabled={!!busy} onClick={() => void removeChat(removeTarget)}>{busy === "remove" ? "Removing…" : "Remove"}</button>
      </div>
    </Dialog>}
    {showShare && <Dialog title="Connect a chat" onClose={() => { if (!acting.current) setShowShare(false); }}>
      <p className="cf-share-destination">Connect to {project.name}</p>
        {catalog.connected ? <><div className="cf-share-controls"><label className="screen-reader-only" htmlFor="share-chat">Choose a chat</label><select id="share-chat" value={sourceId} disabled={catalogLoading || !!busy} onChange={event => { setSourceId(event.target.value); setChosenAutoSync(null); }}><option value="">{catalogLoading ? "Finding chats…" : "Choose a chat"}</option>{catalog.items.map(item => <option key={item.id} value={item.id}>{item.title} · {toolLabel(item.provider)}</option>)}</select>
          <button className="cf-icon" aria-label="Refresh chats" title="Refresh chats" disabled={catalogLoading || !!busy} onClick={() => setCatalogAttempt(n => n + 1)}><RefreshCw size={17} /></button>
        </div>
          {catalog.hosted && <p className="cf-small">Only you can see these titles until you connect a chat to the project.</p>}
          {source && <div className="cf-share-mode">
            <AutoSync title={source.title} enabled={pickerAutoSync} disabled={!!busy || !loaded} onChange={setChosenAutoSync} />
            <p className="cf-small">{pickerAutoSync ? "Share messages and tool activity, including future updates." : "Share the current messages and tool activity. Use Sync latest for future updates."}</p>
          </div>}
          <div className="cf-share-footer"><button className="primary" disabled={!source || !loaded || !!busy || catalogLoading || !!catalogError}
            onClick={() => source && void share(source.id, existingShare, existingShare ? chosenAutoSync ?? undefined : pickerAutoSync)}>
            {busy === "share" ? "Syncing…" : existingShare ? "Sync latest" : "Connect this chat"}
          </button></div>
          {!catalogLoading && !catalogError && !catalog.items.length && <p className="cf-muted">No chats found in the connected project folder yet.</p>}</>
          : catalog.offline ? <><p className="cf-muted" role="status">Your connected computer is offline. Its chats will appear here when it reconnects.</p>
            <button className="secondary" onClick={connectComputer}>Connect this computer</button></>
          : !catalogLoading && !catalogError && <AgentPairing project={project} account={me.id} sharing inline onManage={manageDevices} onClose={() => setShowShare(false)} />}
        {catalogConnection.reconnecting && <p className="cf-muted" role="status">Reconnecting to CoForge…</p>}
        {catalogError && <p className="cf-error" role="alert">{catalogError}</p>}
      {error && <p role="alert" className="cf-error">{error}</p>}
    </Dialog>}
    {showModel && canManage && <ModelDialog wid={wid} settings={settings} onClose={() => setShowModel(false)} onSaved={value => { setSettings(value); setShowModel(false); setNotice("Model connected."); }} />}
  </>;
}

function ModelDialog({ wid, settings, onClose, onSaved }: { wid: string; settings: AnswerSettings; onClose: () => void; onSaved: (settings: AnswerSettings) => void }) {
  const [provider, setProvider] = useState(settings.provider || "openai");
  const [model, setModel] = useState(settings.model || "");
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const value = await api<AnswerSettings>(`/workspaces/${wid}/answering`, json("PUT", { provider, model, api_key: key }));
      setKey(""); onSaved(value);
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }
  return <Dialog title="Model settings" onClose={() => { if (!busy) onClose(); }}><form className="cf-model-form" onSubmit={event => void save(event)}>
    <label>Provider<select value={provider} onChange={event => { setProvider(event.target.value); setModel(""); setKey(""); }}>
      {Array.from(MODEL_PROVIDERS, ([id, label]) => <option key={id} value={id}>{label}</option>)}
    </select></label>
    <label>Model<input required value={model} onChange={event => setModel(event.target.value)} placeholder="Model ID" /></label>
    <label>API key<input required type="password" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} /></label>
    <p className="cf-small">Summarizing sends shared history to this provider and may incur API charges. The key stays in server memory.</p>
    {error && <p className="cf-error" role="alert">{error}</p>}
    <button className="primary" disabled={busy}>{busy ? "Connecting…" : "Connect model"}</button>
  </form></Dialog>;
}
