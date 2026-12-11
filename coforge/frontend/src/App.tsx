import React, { useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ChevronRight,
  Code2,
  FileText,
  Laptop,
  Layers,
  Link2,
  LogOut,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Users,
  X,
  ArrowLeft,
  ArrowRight,
  ExternalLink,
  Pause,
  Play,
} from "lucide-react";
import { ago, api, ApiError, count, json, person, rememberPeople, requestId, time } from "./api";
import { useConnectionReads } from "./connection";
import { Avatar, Dialog } from "./components";
import { ProjectSettings } from "./ProjectSettings";
import { InviteTeammate } from "./ProjectInvites";
import {
  ConversationView,
  DELETE_WARNING,
  MessageCard,
  State,
  toolLabel,
  UnsharedConversations,
} from "./history";
import { AccountScreen, ComputersView, ConnectorSteps, InvitePanel } from "./team";
import { MODEL_PROVIDERS, modelProviderLabel } from "./conversationTypes";
import { canManageProject, type Person, type Workspace, type Member } from "./types";
import type {
  AnswerSettings,
  Citation,
  Conversation,
  DeviceConnection,
  LocalSource,
  Message,
  Preview,
  Question,
  SearchResult,
} from "./conversationTypes";
import "./style.css";
import "./consultation.css";
import "./history.css";

type View = "conversations" | "ask" | "people" | "computers";
type Modal = "attach" | "model" | "project" | "settings" | "invite" | null;
const emptySettings: AnswerSettings = {
  configured: false,
  provider: null,
  model: null,
  key_storage: "",
  mode: "not_configured",
};
const PROJECT_KEY = "coforge-project";
const PROJECT_MATCHES = 15;
const DELETED_NOTICE =
  "Shared copy deleted. The original chat on its owner's computer was not changed.";
const prompts = [
  "What has the team been working on?",
  "Why did we choose this approach?",
  "What questions are still unresolved?",
  "Do the attached conversations disagree?",
];

export default function App() {
  const { read, reconnecting } = useConnectionReads();
  const [me, setMe] = useState<Person | null>(null),
    [authMode, setAuthMode] = useState<"demo" | "accounts">("demo"),
    [invite, setInvite] = useState(
      () => new URLSearchParams(window.location.search).get("invite") || "",
    ),
    [boot, setBoot] = useState(true),
    [bootError, setBootError] = useState(""),
    [identityBusy, setIdentityBusy] = useState(false);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]),
    [wid, setWid] = useState(""),
    [workspacesLoaded, setWorkspacesLoaded] = useState(false),
    [listAttempt, setListAttempt] = useState(0),
    [view, setView] = useState<View>("conversations");
  const [conversations, setConversations] = useState<Conversation[]>([]),
    [unshared, setUnshared] = useState<Conversation[]>([]),
    [members, setMembers] = useState<Member[]>([]),
    [settings, setSettings] = useState<AnswerSettings>(emptySettings),
    [questions, setQuestions] = useState<Question[]>([]),
    [connections, setConnections] = useState<DeviceConnection[]>([]);
  const [cid, setCid] = useState<string | null>(null),
    [focus, setFocus] = useState<{ ordinal: number; nonce: number } | null>(null),
    [query, setQuery] = useState(""),
    [matches, setMatches] = useState<SearchResult[]>([]),
    [matchError, setMatchError] = useState(false);
  const [error, setError] = useState(""),
    [pollError, setPollError] = useState(""),
    [notice, setNotice] = useState(""),
    [loaded, setLoaded] = useState(false),
    [busy, setBusy] = useState(false),
    [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState(""),
    [scope, setScope] = useState("all"),
    [previous, setPrevious] = useState<string | null>(null),
    [pendingQuestion, setPendingQuestion] = useState("");
  const [modal, setModal] = useState<Modal>(null),
    [attachmentMode, setAttachmentMode] = useState<"local" | "export">("local");
  const [localSources, setLocalSources] = useState<LocalSource[]>([]),
    [catalogLoading, setCatalogLoading] = useState(false),
    [sourceQuery, setSourceQuery] = useState(""),
    [preview, setPreview] = useState<Preview | null>(null),
    [previewLoading, setPreviewLoading] = useState(false),
    [shareConsent, setShareConsent] = useState(false);
  const [attachTitle, setAttachTitle] = useState(""),
    [exportJSON, setExportJSON] = useState(""),
    [exportProvider, setExportProvider] = useState("other");
  const [modelProvider, setModelProvider] = useState("openai"),
    [modelKey, setModelKey] = useState(""),
    [modelID, setModelID] = useState(""),
    [modelIDs, setModelIDs] = useState<string[]>([]);
  const [projectName, setProjectName] = useState(""),
    [projectDescription, setProjectDescription] = useState("");
  const [sourceCitation, setSourceCitation] = useState<Citation | null>(null),
    [sourceMessage, setSourceMessage] = useState<{
      conversation: Conversation;
      message: Message;
    } | null>(null),
    [sourceError, setSourceError] = useState("");
  const [manage, setManage] = useState<Conversation | null>(null),
    [confirmDelete, setConfirmDelete] = useState(false),
    [memberTarget, setMemberTarget] = useState<Member | null>(null);
  const projectScope = useRef("");
  projectScope.current = wid + "|" + (me?.id || "");
  const pendingRequest = useRef<{ fingerprint: string; id: string } | null>(
    null,
  );
  const generation = useRef(0),
    unsharedRequest = useRef<AbortController | null>(null),
    inspection = useRef(0),
    newestAnswer = useRef<HTMLDivElement>(null),
    viewNow = useRef(view);
  viewNow.current = view;
  const workspace = workspaces.find((w) => w.id === wid),
    myProjectRole = members.find((m) => m.user_id === me?.id)?.role,
    canManage = canManageProject(myProjectRole);
  const fail = (e: unknown) =>
    setError(
      e instanceof Error ? e.message : "Something went wrong. Please retry.",
    );
  function closeModal() {
    setModal(null);
    setModelKey("");
    setShareConsent(false);
    setPreview(null);
    setError("");
  }
  // What a dialog holds was for one project and one person: a ticked consent must not carry over to another.
  function closeDialogs() {
    setModal(null);
    setModelKey("");
    setShareConsent(false);
    setPreview(null);
    setExportJSON("");
    setAttachTitle("");
    setManage(null);
    setConfirmDelete(false);
    setMemberTarget(null);
    closeEvidence();
  }

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void (async () => {
      try {
        const config = await read<{ mode: "demo" | "accounts" }>("/auth/config", signal);
        if (signal.aborted) return;
        setAuthMode(config.mode);
        if (sessionStorage.getItem("context-token")) {
          const person = await read<Person>("/me", signal);
          if (!signal.aborted) setMe(person);
        }
      } catch (e) {
        if (signal.aborted) return;
        // Only the server saying the session is over ends it. A failed load says nothing about that.
        if (e instanceof ApiError && e.status === 401) sessionStorage.removeItem("context-token");
        else setBootError(e instanceof Error ? e.message : "CoForge could not load.");
      } finally {
        if (!signal.aborted) setBoot(false);
      }
    })();
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!me) return;
    let live = true;
    const controller = new AbortController();
    generation.current++;
    setWid("");
    setConversations([]);
    setUnshared([]);
    setQuestions([]);
    setCid(null);
    setWorkspaces([]);
    setWorkspacesLoaded(false);
    const code = invite;
    const finishInvite = () => {
      setInvite("");
      const url = new URL(window.location.href);
      url.searchParams.delete("invite");
      window.history.replaceState(null, "", url);
    };
    void (async () => {
      // Someone who already has an account joins directly from an invitation link. The project list
      // waits for that: read earlier it would leave out the project, and replace the selection.
      let joined: (Workspace & { already_member?: boolean }) | null = null;
      if (code) {
        try {
          joined = await api<Workspace>("/invites/accept", json("POST", { code }));
          finishInvite();
        } catch (e) {
          // A brief failure says nothing about the link, so it stays for Retry and for a reload.
          if (e instanceof ApiError && e.status === 403) finishInvite();
          if (live)
            setError(
              e instanceof ApiError && e.status === 403
                ? `${e.message} Ask the project owner for a new link.`
                : e instanceof Error
                  ? e.message
                  : "Could not use this invitation.",
            );
        }
      }
      if (!live) return;
      const rows = await read<Workspace[]>("/workspaces", controller.signal);
      if (!live) return;
      const remembered = sessionStorage.getItem(PROJECT_KEY);
      setWorkspaces(rows);
      setWid(
        joined?.id ||
          rows.find((w) => w.id === remembered)?.id ||
          rows.find((w) => w.id === "demo-workspace")?.id ||
          rows[0]?.id ||
          "",
      );
      setWorkspacesLoaded(true);
      if (joined) setNotice(joined.already_member ? `You're already in ${joined.name}.` : `You joined ${joined.name}.`);
    })().catch((e) => {
      if (live) fail(e);
    });
    return () => {
      live = false;
      controller.abort();
      generation.current++;
    };
  }, [me?.id, listAttempt]);
  useEffect(() => {
    if (wid) sessionStorage.setItem(PROJECT_KEY, wid);
  }, [wid]);
  useEffect(() => {
    generation.current++;
    setConversations([]);
    setUnshared([]);
    setQuestions([]);
    setMembers([]);
    setSettings(emptySettings);
    setConnections([]);
    setCid(null);
    setLoaded(false);
    setScope("all");
    setPrevious(null);
    setQuestion("");
    setQuery("");
    closeDialogs();
  }, [wid]);
  async function refresh(signal?: AbortSignal) {
    if (!wid || !me) return;
    const current = ++generation.current;
    // Outside the Promise.all: if this optional list fails or hangs, the project still loads.
    unsharedRequest.current?.abort();
    const request = new AbortController();
    unsharedRequest.current = request;
    void api<Conversation[]>(`/workspaces/${wid}/conversations/unshared`, { signal: request.signal })
      .then((rows) => {
        if (current === generation.current) setUnshared(rows);
      })
      .catch(() => undefined);
    try {
      const get = <T,>(path: string) => signal ? read<T>(path, signal) : api<T>(path);
      const [c, m, s, q, n] = await Promise.all([
        get<Conversation[]>(`/workspaces/${wid}/conversations`),
        get<Member[]>(`/workspaces/${wid}/members`),
        get<AnswerSettings>(`/workspaces/${wid}/answering`),
        // By far the largest reply, and only one view shows it.
        viewNow.current === "ask" ? get<Question[]>(`/workspaces/${wid}/questions`) : Promise.resolve(null),
        get<DeviceConnection[]>(`/workspaces/${wid}/connections`),
      ]);
      if (current !== generation.current) return;
      // Someone who left the project is no longer a member, but their chats and questions stay.
      rememberPeople(m);
      rememberPeople(c.map((row) => ({ user_id: row.owner_id, name: row.owner_name })));
      setConversations(c);
      setMembers(m);
      setSettings(s);
      if (q) {
        rememberPeople(q.map((row) => ({ user_id: row.user_id, name: row.user_name })));
        setQuestions(q);
      }
      setConnections(n);
      setLoaded(true);
      setPollError("");
    } catch (e) {
      if (current !== generation.current) return;
      if (e instanceof ApiError && e.status === 401) {
        sessionStorage.removeItem("context-token");
        closeDialogs();
        setMe(null);
        setError(e.message);
      } else if (e instanceof ApiError && e.status === 403) {
        const others = workspaces.filter((w) => w.id !== wid);
        setWorkspaces(others);
        setWid(others[0]?.id || "");
        setNotice("You no longer have access to that project.");
      } else {
        // Not marked loaded: empty lists here would read as a project with nothing in it.
        setPollError(e instanceof Error ? e.message : "Cannot refresh project");
      }
    }
  }
  useEffect(() => {
    let currentRead: AbortController | null = null;
    const tick = async () => {
      if (currentRead || document.hidden) return;
      currentRead = new AbortController();
      try {
        await refresh(currentRead.signal);
      } finally {
        currentRead.abort();
        currentRead = null;
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), 3000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      currentRead?.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
      generation.current++;
    };
  }, [wid, me?.id]);
  useEffect(() => {
    if (view === "ask") void refresh();
  }, [view]);
  // A new view starts at its top, not at wherever the last one was scrolled to.
  useEffect(() => {
    document.documentElement.scrollTop = 0;
  }, [view, cid]);
  // A chosen source a teammate has since unshared must not stay selected out of sight.
  useEffect(() => {
    if (loaded && scope !== "all" && !conversations.some((c) => c.id === scope)) {
      setScope("all");
      setPrevious(null);
    }
  }, [loaded, scope, conversations]);
  // An answer goes when a teammate unshares or deletes what it read, and a follow-up on it could only fail.
  useEffect(() => {
    if (previous && !questions.some((q) => q.id === previous)) setPrevious(null);
  }, [previous, questions]);
  // Search inside the stored history, not just titles. Any length: 登录 and CI are whole words.
  useEffect(() => {
    const needle = query.trim();
    setMatchError(false);
    if (!wid || view !== "conversations" || cid || !needle) {
      setMatches([]);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      void api<{ results: SearchResult[] }>(
        `/workspaces/${wid}/history/search?q=${encodeURIComponent(needle.slice(0, 200))}&limit=${PROJECT_MATCHES}`,
      )
        .then((data) => {
          if (live) setMatches(data.results);
        })
        .catch(() => {
          if (live) {
            setMatches([]);
            setMatchError(true);
          }
        });
    }, 300);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [query, wid, view, cid]);
  async function login(id: string) {
    setIdentityBusy(true);
    setError("");
    try {
      const data = await api<{ user_id: string; name: string; token: string }>(
        "/auth/demo-session",
        json("POST", { user_id: id }),
      );
      sessionStorage.setItem("context-token", data.token);
      setMe({ id: data.user_id, name: data.name });
      setModal(null);
      setSourceCitation(null);
      setSourceMessage(null);
      setManage(null);
      setMemberTarget(null);
    } catch (e) {
      fail(e);
    } finally {
      setIdentityBusy(false);
    }
  }
  async function signOut() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    sessionStorage.removeItem("context-token");
    setMe(null);
    setError("");
    setNotice("");
    setView("conversations");
  }
  async function loadCatalog(force = false) {
    setCatalogLoading(true);
    try {
      const data = await api<{ items: LocalSource[] }>(
        `/workspaces/${wid}/local-conversations?refresh=${force}`,
      );
      setLocalSources(data.items);
    } catch (e) {
      fail(e);
    } finally {
      setCatalogLoading(false);
    }
  }
  function openAttach() {
    setError("");
    setPreview(null);
    setSourceQuery("");
    setShareConsent(false);
    setAttachTitle("");
    setExportJSON("");
    setAttachmentMode("local");
    setModal("attach");
    if (authMode !== "accounts") void loadCatalog();
  }
  async function previewSource(source: LocalSource, page = 0) {
    setPreviewLoading(true);
    setError("");
    try {
      const data = await api<Preview>(
        `/workspaces/${wid}/local-conversations/${source.id}/preview?offset=${page}&limit=20`,
      );
      setPreview(data);
      if (!page) {
        setAttachTitle(source.title);
        setShareConsent(false);
      }
    } catch (e) {
      fail(e);
    } finally {
      setPreviewLoading(false);
    }
  }
  async function attach(e: React.FormEvent) {
    e.preventDefault();
    if (!shareConsent) return;
    setBusy(true);
    try {
      const c =
        attachmentMode === "local"
          ? await api<Conversation>(
              `/workspaces/${wid}/conversations/attach`,
              json("POST", {
                source_id: preview!.source.id,
                title: attachTitle,
                share_with_project: true,
              }),
            )
          : await api<Conversation>(
              `/workspaces/${wid}/conversations/import`,
              json("POST", {
                title: attachTitle,
                provider: exportProvider,
                export_json: exportJSON,
                share_with_project: true,
              }),
            );
      closeModal();
      // Listed before it opens, and an older list still on its way is dropped, or this new chat looks gone.
      generation.current++;
      setConversations((old) => [c, ...old.filter((row) => row.id !== c.id)]);
      setFocus(null);
      setCid(c.id);
      setView("conversations");
      setNotice(
        teamServer
          ? "Conversation shared. Your teammates can now read its messages and ask CoForge about it."
          : "Conversation attached. Your teammates can now inspect its messages and ask CoForge about it.",
      );
      await refresh();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  function openModel() {
    setError("");
    setModelProvider(settings.provider || "openai");
    setModelID(settings.model || "");
    setModelIDs([]);
    setModelKey("");
    setModal("model");
  }
  async function checkKey() {
    setBusy(true);
    setError("");
    try {
      const data = await api<{ models: string[] }>(
        `/workspaces/${wid}/answering/models`,
        json("POST", { provider: modelProvider, api_key: modelKey }),
      );
      setModelIDs(data.models);
      setModelID(
        data.models.includes(modelID) ? modelID : data.models[0] || "",
      );
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function saveModel(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await api(
        `/workspaces/${wid}/answering`,
        json("PUT", {
          provider: modelProvider,
          model: modelID,
          api_key: modelKey,
        }),
      );
      closeModal();
      setNotice(
        "Answering model configured. Questions can now use the conversations you choose.",
      );
      await refresh();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function ask(text = question, selected = scope, followup = previous) {
    if (!text.trim() || asking) return;
    setAsking(true);
    setError("");
    try {
      const target = projectScope.current;
      const fingerprint = JSON.stringify([target, text, selected, followup]);
      if (pendingRequest.current?.fingerprint !== fingerprint)
        pendingRequest.current = { fingerprint, id: requestId() };
      const requestID = pendingRequest.current!.id;
      setPendingQuestion(text);
      setView("ask");
      setCid(null);
      const data = await api<Question>(
        `/workspaces/${wid}/questions`,
        json("POST", {
          question: text,
          conversation_ids: selected === "all" ? [] : [selected],
          previous_question_id: followup,
          request_id: requestID,
        }),
      );
      if (projectScope.current !== target) return;
      pendingRequest.current = null;
      generation.current++; // A list read before this answer existed must not replace this one.
      // The newest answer comes first. Left on, scroll anchoring would hold the older ones in view instead.
      document.documentElement.style.overflowAnchor = "none";
      setQuestions((old) => [data, ...old.filter((q) => q.id !== data.id)]);
      setPrevious(data.id);
      // The box stays editable while an answer is written, and that text is the next question.
      setQuestion((current) => (current === text ? "" : current));
      setTimeout(() => {
        newestAnswer.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
        document.documentElement.style.overflowAnchor = "";
      }, 50);
    } catch (e) {
      fail(e);
    } finally {
      setAsking(false);
      setPendingQuestion("");
    }
  }
  async function inspect(citation: Citation) {
    // Only the most recent request may fill the dialog, however late others reply.
    const request = ++inspection.current;
    setSourceCitation(citation);
    setSourceMessage(null);
    setSourceError("");
    try {
      const data = await api<{ conversation: Conversation; message: Message }>(
        `/conversations/${citation.conversation_id}/messages/${citation.message_id}`,
      );
      if (request === inspection.current) setSourceMessage(data);
    } catch (e) {
      if (request === inspection.current)
        setSourceError(e instanceof Error ? e.message : "Could not load the source message.");
    }
  }
  function closeEvidence() {
    inspection.current++;
    setSourceCitation(null);
    setSourceMessage(null);
    setSourceError("");
  }
  function openConversation(id: string, ordinal?: number) {
    setFocus(ordinal ? { ordinal, nonce: Date.now() } : null);
    setCid(id);
    setView("conversations");
  }
  async function changeSource(state: string) {
    if (!manage) return;
    setBusy(true);
    setError("");
    try {
      await api(`/conversations/${manage.id}`, json("PATCH", { state }));
      if (state === "detached") {
        setCid(null);
        setScope("all");
        setPrevious(null);
      }
      setManage(null);
      await refresh();
      setNotice(
        state === "detached"
          ? "Conversation unshared. It is hidden from the project, and its stored copy stays until someone deletes it."
          : state === "paused"
            ? "Updates paused. What was already shared stays readable."
            : "Updates resumed.",
      );
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function deleteSource() {
    if (!manage) return;
    setBusy(true);
    setError("");
    try {
      await api(`/conversations/${manage.id}`, { method: "DELETE" });
      setCid(null);
      setScope("all");
      setPrevious(null);
      setManage(null);
      setConfirmDelete(false);
      await refresh();
      setNotice(DELETED_NOTICE);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function createProject(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const w = await api<Workspace>(
        "/workspaces",
        json("POST", { name: projectName, description: projectDescription }),
      );
      setWorkspaces((old) => [...old, w]);
      setWid(w.id);
      closeModal();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  const visible = conversations.filter((c) =>
    `${c.title} ${toolLabel(c.provider)} ${c.provider} ${c.owner_name || person(c.owner_id)} ${c.device_name || ""} ${c.headline || ""}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  const conversationMap = new Map(conversations.map((c) => [c.id, c]));
  const allMessages = conversations.reduce((n, c) => n + c.message_count, 0);
  const allTools = conversations.reduce((n, c) => n + (c.tool_count || 0), 0);
  const teamServer = authMode === "accounts";
  const openRow = conversations.find((c) => c.id === cid);

  if (boot)
    return (
      <div className="login-screen">
        <Layers size={30} />
        <p role="status">{reconnecting ? "Reconnecting to CoForge…" : "Opening CoForge…"}</p>
      </div>
    );
  if (bootError)
    return (
      <div className="login-screen">
        <div className="login-card">
          <div className="brand">
            <span className="brand-icon">
              <Layers size={24} />
            </span>
            Co<span>Forge</span>
          </div>
          <p role="alert" className="error-text">
            {bootError}
          </p>
          <button className="primary" onClick={() => window.location.reload()}>
            Try again
          </button>
        </div>
      </div>
    );
  if (!me && teamServer)
    return (
      <AccountScreen
        invite={invite}
        error={error}
        setError={setError}
        onSignedIn={(person, created, workspaceId) => {
          setError("");
          const url = new URL(window.location.href);
          url.searchParams.delete("signup");
          if (created) {
            if (workspaceId) sessionStorage.setItem(PROJECT_KEY, workspaceId);
            else sessionStorage.removeItem(PROJECT_KEY);
            setInvite("");
            url.searchParams.delete("invite");
            url.hash = "";
          }
          window.history.replaceState(null, "", url);
          setMe(person);
        }}
      />
    );
  if (!me)
    return (
      <div className="login-screen">
        <div className="login-card">
          <div className="brand">
            <span className="brand-icon">
              <Layers size={24} />
            </span>
            Co<span>Forge</span>
          </div>
          <div className="eyebrow">
            YOUR CONVERSATIONS, SHARED UNDERSTANDING
          </div>
          <h1>
            Keep your tools.
            <br />
            Bring your team into context.
          </h1>
          <p>
            Attach specific coding conversations. Ask questions across them,
            with answers that point back to the original messages.
          </p>
          <div className="demo-notice">
            <ShieldCheck size={18} />
            <div>
              <strong>Local collaboration demo</strong>
              <p>
                Choose an identity to explore the same project as two teammates.
                Real account sign-in is not configured.
              </p>
            </div>
          </div>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
          <div className="identity-options">
            {["sophia", "weiwei"].map((id) => (
              <button
                key={id}
                disabled={identityBusy}
                onClick={() => void login(id)}
              >
                <Avatar id={id} />
                <span>Continue as {person(id)}</span>
                <ArrowRight size={17} />
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  return (
    <div className="shell consult-shell">
      <aside className="sidebar">
        <a
          href="#"
          className="brand"
          onClick={(e) => {
            e.preventDefault();
            setView("conversations");
            setCid(null);
          }}
        >
          <span className="brand-icon">
            <Layers size={21} />
          </span>
          Co<span>Forge</span>
        </a>
        <div className="workspace-switch">
          <span className="workspace-avatar">CF</span>
          <div>
            <label htmlFor="project">PROJECT WORKSPACE</label>
            <select
              id="project"
              disabled={asking || busy}
              value={wid}
              onChange={(e) => {
                setError("");
                setNotice("");
                setWid(e.target.value);
              }}
            >
              {workspaces.length ? (
                workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))
              ) : (
                <option value="">No projects yet</option>
              )}
            </select>
          </div>
        </div>
        <div className="nav-caption">WORK TOGETHER</div>
        <nav>
          {(
            [
              { id: "conversations", label: "Conversations", icon: BookOpen },
              { id: "ask", label: "Ask CoForge", icon: Sparkles },
              { id: "people", label: "People", icon: Users },
              { id: "computers", label: "Computers", icon: Laptop },
            ] as const
          ).map(({ id, label, icon: Icon }) => (
            <button
              className={"nav " + (view === id ? "active" : "")}
              aria-current={view === id ? "page" : undefined}
              key={id}
              onClick={() => {
                setView(id);
                setCid(null);
                setQuery("");
                setError("");
              }}
            >
              <Icon size={18} />
              {label}
            </button>
          ))}
        </nav>
        <div className="nav-caption">PROJECT</div>
        <button
          className="nav"
          onClick={() => {
            setProjectName("");
            setProjectDescription("");
            setModal("project");
            setError("");
          }}
        >
          <Plus size={18} />
          New project
        </button>
        {wid && canManage && (
          <button className="nav" onClick={openModel}>
            <Settings2 size={18} />
            Answering model
          </button>
        )}
        <div className="sidebar-bottom">
          <div className="alpha-card">
            <span className="live-dot" /> KEEP THE ORIGINAL THREAD
            <p>
              Your conversations stay yours.
              <br />
              Your team reads only what you share.
            </p>
            <small>{teamServer ? "Team server" : "Local alpha"} · summaries with full history</small>
          </div>
          <div className="profile">
            <Avatar id={me.id} />
            <div>
              <strong>{me.name}</strong>
              {teamServer ? (
                <button className="text-button" onClick={() => void signOut()}>
                  <LogOut size={12} /> Sign out
                </button>
              ) : (
                <>
                  <label htmlFor="identity">LOCAL DEMO IDENTITY</label>
                  <select
                    id="identity"
                    value={me.id}
                    disabled={identityBusy || asking}
                    onChange={(e) => void login(e.target.value)}
                  >
                    <option value="sophia">Sophia Huang</option>
                    <option value="weiwei">Weiwei Wu</option>
                  </select>
                </>
              )}
            </div>
          </div>
        </div>
      </aside>
      <main>
        <header>
          <div className="breadcrumb">
            Workspace
            <ChevronRight size={13} />
            <span>{workspace?.name || "Getting started"}</span>
            {cid && (
              <>
                <ChevronRight size={13} />
                <span>Conversation</span>
              </>
            )}
          </div>
          <div className="row">
            <span className="alpha-pill">CoForge · {teamServer ? "team alpha" : "local alpha"}</span>
            <button
              className="icon-button"
              aria-label="Refresh project"
              onClick={() => void refresh()}
            >
              <RefreshCw size={15} />
            </button>
          </div>
        </header>
        <div className="content consult-content">
          {reconnecting && <p className="muted-note" role="status">Reconnecting to CoForge…</p>}
          {(error || pollError) && (
            <div className="alert" role="alert">
              <span>{error || pollError}</span>
              <button
                onClick={() => {
                  setError("");
                  if (workspacesLoaded && !invite) void refresh();
                  else setListAttempt((attempt) => attempt + 1);
                }}
              >
                {/* A failed action isn't sent again from here. Its button and what was typed are still there. */}
                {error && workspacesLoaded && !invite ? "Dismiss" : "Retry"}
              </button>
            </div>
          )}
          {notice && (
            <div className="notice" role="status">
              <span>{notice}</span>
              <button
                className="icon-button"
                aria-label="Dismiss notification"
                onClick={() => setNotice("")}
              >
                <X size={15} />
              </button>
            </div>
          )}
          {!wid && !workspacesLoaded ? (
            <div className="empty">{error ? "Your projects could not be loaded." : "Loading your projects…"}</div>
          ) : !wid ? (
            <div className="empty welcome">
              <Layers size={36} />
              <h2>A project for your team’s conversations.</h2>
              <p>
                Create a project, share a conversation from your computer, and
                let teammates read it without touching your machine.
              </p>
              <button
                className="primary"
                onClick={() => {
                  setError("");
                  setModal("project");
                }}
              >
                <Plus size={16} />
                Create project
              </button>
            </div>
          ) : (
            <>
              {view === "conversations" && !cid && (
                <>
                  <div className="heading">
                    <div>
                      <div className="eyebrow">A WINDOW INTO THE WORK</div>
                      <h1>
                        Many conversations.
                        <br className="mobile-break" /> One shared
                        understanding.
                      </h1>
                      <p>
                        Share the chats you choose, from Codex or Claude Code.
                        Teammates read a summary first and the full history when
                        they need it, here or from their own assistant.
                      </p>
                    </div>
                    <button className="primary" onClick={openAttach}>
                      <Plus size={16} />
                      {teamServer ? "Share a conversation" : "Attach conversation"}
                    </button>
                  </div>
                  {loaded && (
                    <div className="consult-stats">
                      <div>
                        <BookOpen size={18} />
                        <strong>{conversations.length}</strong>
                        <span>shared conversations</span>
                      </div>
                      <div>
                        <MessageSquare size={18} />
                        <strong>{allMessages.toLocaleString()}</strong>
                        <span>shared messages</span>
                      </div>
                      <div>
                        <Terminal size={18} />
                        <strong>{allTools.toLocaleString()}</strong>
                        <span>tool calls</span>
                      </div>
                      <div>
                        <Users size={18} />
                        <strong>{members.length}</strong>
                        <span>people in context</span>
                      </div>
                    </div>
                  )}
                  <div className="consult-banner">
                    <div className="banner-icon">
                      <Sparkles size={23} />
                    </div>
                    <div>
                      <strong>Your assistant can read this too.</strong>
                      <p>
                        Give Codex or Claude Code the shared history, so it can
                        look up what a teammate already worked out.
                      </p>
                    </div>
                    <button
                      className="secondary"
                      onClick={() => setView("computers")}
                    >
                      Connect your assistant
                      <ArrowRight size={15} />
                    </button>
                  </div>
                  <div className="toolbar">
                    <h2>Shared conversations</h2>
                    <span className="subtle">
                      Only the conversations explicitly shared here
                    </span>
                  </div>
                  <div className="search conversation-search">
                    <Search size={16} />
                    <input
                      aria-label="Search shared conversations"
                      placeholder="Search titles, people, tools, or anything said in a chat…"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                  </div>
                  {matchError && visible.length > 0 && (
                    <p className="muted-note">Searching inside chats failed, so this only checked titles, people and tools.</p>
                  )}
                  {!loaded ? (
                    <div className="empty">{pollError ? "This project could not be loaded. Nothing has been lost." : "Loading conversations…"}</div>
                  ) : !visible.length ? (
                    <div className="empty welcome">
                      <Link2 size={32} />
                      <h2>
                        {conversations.length
                          ? "No matching conversations"
                          : teamServer
                            ? "Share your first conversation."
                            : "Choose a conversation to share."}
                      </h2>
                      <p>
                        {conversations.length
                          ? matches.length
                            ? "No titles match, but the search below found it inside a chat."
                            : matchError
                              ? "Searching inside chats failed, so this only checked titles, people and tools. Try again."
                              : "Try another search."
                          : teamServer
                            ? "A connector on your computer lists your Codex and Claude Code chats. You pick one, preview it, and only then does it upload."
                            : "Browse local Codex and Claude threads, preview the messages, then attach one to this project. Nothing is shared until you choose it."}
                      </p>
                      {!conversations.length && (
                        <button className="primary" onClick={openAttach}>
                          <Plus size={15} />
                          {teamServer ? "Share a conversation" : "Attach conversation"}
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="conversation-grid">
                      {visible.map((c) => (
                        <article className="conversation-card" key={c.id}>
                          <div className="row between">
                            <span className={"provider-pill " + c.provider}>
                              <Code2 size={14} />
                              {toolLabel(c.provider)}
                            </span>
                            {c.source_kind === "example" && (
                              <span className="example-pill">
                                Synthetic example
                              </span>
                            )}
                          </div>
                          <button
                            className="conversation-title"
                            onClick={() => openConversation(c.id)}
                          >
                            {c.title}
                            <ExternalLink size={15} />
                          </button>
                          {c.headline && (
                            <p className="conversation-headline">
                              {c.headline_kind === "summary" && (
                                <span className="headline-kind">
                                  <Sparkles size={10} /> AI summary
                                </span>
                              )}{" "}
                              {c.headline}
                            </p>
                          )}
                          <div className="conversation-owner">
                            <Avatar id={c.owner_id} />
                            <span>Shared by {c.owner_name || person(c.owner_id)}</span>
                          </div>
                          {c.device_name && (
                            <div className="conversation-device">
                              <Laptop size={12} /> {c.device_name}
                            </div>
                          )}
                          <div className="conversation-metrics">
                            <span>
                              {count(c.message_count, "message")}
                              {c.tool_count ? ` · ${count(c.tool_count, "tool call")}` : ""}
                            </span>
                            <State conversation={c} />
                          </div>
                          <div className="conversation-card-footer">
                            <small>Updated {ago(c.synced_at)}</small>
                            <button
                              onClick={() => {
                                setScope(c.id);
                                setPrevious(null);
                                setView("ask");
                              }}
                            >
                              Ask about this
                              <Sparkles size={13} />
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                  {matches.length > 0 && (
                    <div className="project-matches">
                      <h3>Found inside shared chats{matches.length >= PROJECT_MATCHES ? ` (first ${PROJECT_MATCHES}, there may be more)` : ""}</h3>
                      <div className="search-results">
                        {matches.map((m) => (
                          <button
                            key={m.id}
                            onClick={() => openConversation(m.conversation_id, m.ordinal)}
                          >
                            <span className="jump-ordinal">#{m.ordinal}</span>
                            <span>
                              <small>
                                {m.title} · {m.owner_name}
                              </small>
                              {m.snippet}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  <UnsharedConversations
                    rows={unshared}
                    onDeleted={(id) => {
                      setUnshared((old) => old.filter((c) => c.id !== id));
                      setScope("all");
                      setPrevious(null);
                      setNotice(DELETED_NOTICE);
                      void refresh();
                    }}
                  />
                </>
              )}
              {view === "conversations" && cid && (
                <ConversationView
                  key={cid}
                  id={cid}
                  row={openRow}
                  listLoaded={loaded}
                  wid={wid}
                  settings={settings}
                  isOwner={canManage}
                  canManage={openRow?.owner_id === me.id || canManage}
                  focus={focus}
                  onBack={() => setCid(null)}
                  onGone={() => {
                    setCid(null);
                    setManage(null);
                    setNotice("That conversation is no longer shared with this project.");
                  }}
                  onManage={(c) => {
                    setError("");
                    setConfirmDelete(false);
                    setManage(c);
                  }}
                  onAsk={(c) => {
                    setScope(c.id);
                    setPrevious(null);
                    setView("ask");
                    setCid(null);
                  }}
                  onOpenModel={openModel}
                />
              )}
              {view === "computers" && (
                <ComputersView
                  key={wid}
                  wid={wid}
                  meId={me.id}
                  isOwner={canManage}
                  connections={connections}
                  waiting={loaded ? "" : pollError ? "This project could not be loaded. Nothing has been lost." : "Loading computers…"}
                  onChanged={() => void refresh()}
                />
              )}
              {view === "ask" && (
                <>
                  <div className="heading">
                    <div>
                      <div className="eyebrow">PROJECT QUESTIONS</div>
                      <h1>The context behind the answer.</h1>
                      <p>
                        Ask about the conversations shared with this project.
                        CoForge answers here and links to supporting messages;
                        the original threads stay untouched.
                      </p>
                    </div>
                    {canManage && (
                      <button className="secondary" onClick={openModel}>
                        <Settings2 size={15} />
                        Model settings
                      </button>
                    )}
                  </div>
                  <div
                    className={
                      "answer-model-status " +
                      (settings.configured ? "ready" : "")
                    }
                  >
                    <span className="model-status-icon">
                      <Sparkles size={19} />
                    </span>
                    <div>
                      <strong>
                        {!loaded
                          ? pollError
                            ? "The answering model could not be checked"
                            : "Checking the answering model…"
                          : settings.configured
                            ? `${modelProviderLabel(settings.provider)} · ${settings.model}`
                            : "Choose an answering model"}
                      </strong>
                      {loaded && (
                        <p>
                          {settings.configured
                            ? "Questions use selected excerpts from the conversations you choose. Answers are visible to project members."
                            : `${teamServer ? "Sharing" : "Attaching"} a conversation shares source content. Answering questions also requires a separately configured model.`}
                        </p>
                      )}
                    </div>
                    {loaded && !settings.configured && canManage && (
                      <button className="secondary" onClick={openModel}>
                        Configure model
                        <ArrowRight size={14} />
                      </button>
                    )}
                    {loaded && !settings.configured && !canManage && (
                      <span className="subtle">
                        Ask the project owner or an admin to configure a model.
                      </span>
                    )}
                  </div>
                  <div className="ask-layout">
                    <section className="ask-main">
                      <form
                        className="ask-form"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void ask();
                        }}
                      >
                        <label htmlFor="question">
                          What would you like to understand?
                        </label>
                        <textarea
                          id="question"
                          value={question}
                          maxLength={6000}
                          onChange={(e) => setQuestion(e.target.value)}
                          placeholder="What did Sophia work on, and why that approach?"
                          required
                        />
                        <div className="ask-options">
                          <label>
                            Sources
                            <select
                              aria-label="Question sources"
                              value={scope}
                              onChange={(e) => {
                                setScope(e.target.value);
                                setPrevious(null);
                              }}
                            >
                              <option value="all">
                                {teamServer ? "All shared conversations" : "All attached conversations"}
                              </option>
                              {conversations.map((c) => (
                                <option key={c.id} value={c.id}>
                                  {c.title}
                                </option>
                              ))}
                            </select>
                          </label>
                          <button
                            className="primary"
                            disabled={
                              asking ||
                              !question.trim() ||
                              !settings.configured ||
                              !conversations.length
                            }
                          >
                            {asking ? (
                              <RefreshCw size={15} className="spin" />
                            ) : (
                              <Send size={15} />
                            )}{" "}
                            {asking ? "Reading the sources…" : "Ask CoForge"}
                          </button>
                        </div>
                        {previous && (
                          <div className="followup-note">
                            Following up on {previous === questions[0]?.id ? "the last answer" : "an earlier answer"}.
                            <button
                              type="button"
                              onClick={() => setPrevious(null)}
                            >
                              Start a new question
                            </button>
                          </div>
                        )}
                        <small>
                          Relevant excerpts are sent to the selected provider
                          when you ask. Answers may be incomplete; check their
                          citations.
                        </small>
                      </form>
                      {loaded && !conversations.length && (
                        <div className="empty">
                          <BookOpen size={28} />
                          <h3>{teamServer ? "Share a source first." : "Attach a source first."}</h3>
                          <p>
                            CoForge can only answer from conversations that have
                            been shared with this project.
                          </p>
                          <button className="secondary" onClick={openAttach}>
                            {teamServer ? "Share a conversation" : "Attach conversation"}
                          </button>
                        </div>
                      )}
                      {!questions.length &&
                        !asking &&
                        conversations.length > 0 && (
                          <div className="suggested-prompts">
                            {prompts.map((p) => (
                              <button key={p} onClick={() => setQuestion(p)}>
                                <MessageSquare size={15} />
                                {p}
                                <ArrowRight size={13} />
                              </button>
                            ))}
                          </div>
                        )}
                      {asking && (
                        <div className="answer-loading" role="status">
                          <Sparkles size={20} className="spin" />
                          <div>
                            <strong>Consulting your shared sources…</strong>
                            <p>{pendingQuestion}</p>
                            <small>
                              Your original coding agents are not being resumed
                              or asked to execute anything.
                            </small>
                          </div>
                        </div>
                      )}
                      <div ref={newestAnswer} />
                      <div className="answers">
                        {questions.map((q) => {
                          const changed = q.citations.some(
                            (c) =>
                              conversationMap.get(c.conversation_id)
                                ?.revision !== c.source_revision,
                          );
                          return (
                            <article className="answer-card" key={q.id}>
                              <div className="answer-question">
                                <Avatar id={q.user_id} />
                                <div>
                                  <small>
                                    {person(q.user_id)} asked ·{" "}
                                    {time(q.created_at)}
                                  </small>
                                  <h3>{q.question}</h3>
                                </div>
                              </div>
                              <div className="answer-body">
                                <div className="row between">
                                  <span>
                                    <Sparkles size={15} />
                                    CoForge answer
                                  </span>
                                  <small>
                                    {modelProviderLabel(q.provider)} · {q.model}
                                  </small>
                                </div>
                                {q.insufficient_evidence && (
                                  <div className="answer-caution">
                                    The model reported missing or insufficient
                                    evidence.
                                  </div>
                                )}
                                {changed && (
                                  <div className="answer-caution">
                                    A source has changed since this answer. Ask
                                    again for the current context.
                                  </div>
                                )}
                                <div className="answer-text">{q.answer}</div>
                                {q.citations.length > 0 && (
                                  <div className="answer-citations">
                                    <h4>Supporting messages</h4>
                                    {q.citations.map((c, index) => (
                                      <button
                                        key={c.source_id + "-" + index}
                                        onClick={() => void inspect(c)}
                                      >
                                        <span className="citation-label">
                                          {c.source_id}
                                        </span>
                                        <div>
                                          <strong>{c.title}</strong>
                                          <small>
                                            {c.role === "user"
                                              ? "Human · message"
                                              : c.role === "tool"
                                                ? "Tool output · event"
                                                : c.role === "system"
                                                  ? "Session marker · event"
                                                  : "Assistant · message"}{" "}
                                            {c.ordinal}
                                          </small>
                                          <blockquote>{c.quote}</blockquote>
                                        </div>
                                        <ExternalLink size={13} />
                                      </button>
                                    ))}
                                  </div>
                                )}
                                <p className="answer-coverage">{q.coverage}</p>
                                <button
                                  className="text-button"
                                  onClick={() => {
                                    setPrevious(q.id);
                                    setScope(
                                      q.scope.length === 1 ? q.scope[0] : "all",
                                    );
                                    document
                                      .getElementById("question")
                                      ?.focus();
                                  }}
                                >
                                  Ask a follow-up
                                  <ArrowRight size={13} />
                                </button>
                              </div>
                            </article>
                          );
                        })}
                      </div>
                    </section>
                    <aside className="ask-source-list">
                      <h3>Available to this project</h3>
                      <p>
                        Only these {teamServer ? "shared" : "attached"} conversations can inform an answer.
                      </p>
                      {conversations.map((c) => (
                        <button
                          key={c.id}
                          onClick={() => {
                            setScope(c.id);
                            setPrevious(null);
                          }}
                          className={scope === c.id ? "selected" : ""}
                        >
                          <span className={"provider-dot " + c.provider} />
                          <div>
                            <strong>{c.title}</strong>
                            <small>
                              {count(c.message_count, "message")} · {c.owner_name || person(c.owner_id)}
                            </small>
                            <State conversation={c} />
                          </div>
                        </button>
                      ))}
                    </aside>
                  </div>
                </>
              )}
              {view === "people" && (
                <>
                  <div className="heading">
                    <div>
                      <div className="eyebrow">
                        A PROJECT WITH SHARED ACCESS
                      </div>
                      <h1>Bring your teammate into context.</h1>
                      <p>
                        Project members read what has been shared here. They do
                        not gain access to the original agent session, your
                        computer, or your private files.
                      </p>
                    </div>
                    {canManage && <button className="secondary" onClick={() => setModal("settings")}>
                      <Settings2 size={15} /> Project settings
                    </button>}
                  </div>
                  {teamServer ? (
                    canManage && <InvitePanel wid={wid} />
                  ) : (
                    <div className="demo-notice">
                      <Users size={19} />
                      <div>
                        <strong>Local demonstration identities</strong>
                        <p>
                          Switch identities to try this as your teammate. For
                          separate computers, run the team server with real
                          accounts and connectors.
                        </p>
                      </div>
                    </div>
                  )}
                  <div className="people-list">
                    {members.map((m) => (
                      <article className="person-card" key={m.user_id}>
                        <div className="row">
                          <Avatar id={m.user_id} />
                          <div>
                            <h3>
                              {m.name}
                              {m.user_id === me.id ? " (you)" : ""}
                            </h3>
                            <p>
                              {`Project ${m.role}`}{" "}
                              ·{" "}
                              {count(
                                conversations.filter((c) => c.owner_id === m.user_id).length,
                                "conversation",
                              )}{" "}
                              shared
                            </p>
                          </div>
                        </div>
                        {canManage && m.role !== "owner" && (myProjectRole === "owner" || m.role === "member" || m.user_id === me.id) && (
                          <button
                            className="text-button danger-text"
                            onClick={() => {
                              setError("");
                              setMemberTarget(m);
                            }}
                          >
                            Remove access
                          </button>
                        )}
                      </article>
                    ))}
                  </div>
                  {canManage &&
                    !teamServer &&
                    ["sophia", "weiwei"]
                      .filter((id) => !members.some((m) => m.user_id === id))
                      .map((id) => (
                        <button
                          className="secondary"
                          disabled={busy}
                          key={id}
                          onClick={async () => {
                            setBusy(true);
                            try {
                              await api(
                                `/workspaces/${wid}/members`,
                                json("POST", { user_id: id }),
                              );
                              await refresh();
                            } catch (e) {
                              fail(e);
                            } finally {
                              setBusy(false);
                            }
                          }}
                        >
                          <Plus size={15} />
                          Add {person(id)}
                        </button>
                      ))}
                </>
              )}
            </>
          )}
          <footer>
            <span>CoForge · your conversations, shared understanding</span>
            <span>
              {teamServer ? "Team alpha" : "Local alpha"} · {count(conversations.length, "shared conversation")}
            </span>
          </footer>
        </div>
      </main>

      {modal === "attach" && (
        <Dialog
          title={teamServer ? "Share a conversation" : "Attach a specific conversation"}
          wide
          onClose={() => {
            if (!busy) closeModal();
          }}
        >
          <p>
            {teamServer
              ? "You choose each conversation on your own computer. This server can't see your chats until you share one."
              : "Choose the actual conversation you want your project to consult. A credential or agent connection alone does not attach its history."}
          </p>
          <div className="attach-tabs">
            <button
              className={attachmentMode === "local" ? "selected" : ""}
              onClick={() => {
                setAttachmentMode("local");
                setError("");
              }}
            >
              <Code2 size={15} />
              {teamServer ? "From your computer" : "From this computer"}
            </button>
            <button
              className={attachmentMode === "export" ? "selected" : ""}
              onClick={() => {
                setAttachmentMode("export");
                setError("");
              }}
            >
              <FileText size={15} />
              Import an export
            </button>
          </div>
          {attachmentMode === "local" && teamServer ? (
            <>
              <p>
                Already connected? Go straight to <code>list</code> and{" "}
                <code>share</code>. To connect a new computer and get its credential, use{" "}
                <button
                  className="text-button inline"
                  onClick={() => {
                    closeModal();
                    setView("computers");
                  }}
                >
                  Computers
                </button>
                .
              </p>
              <ConnectorSteps />
            </>
          ) : attachmentMode === "local" ? (
            !preview ? (
              <>
                <div className="row">
                  <div className="search">
                    <Search size={15} />
                    <input
                      aria-label="Search local conversations"
                      value={sourceQuery}
                      onChange={(e) => setSourceQuery(e.target.value)}
                      placeholder="Search conversation titles, project folders, or thread IDs…"
                    />
                  </div>
                  <button
                    className="icon-button"
                    aria-label="Refresh local conversations"
                    disabled={catalogLoading}
                    onClick={() => void loadCatalog(true)}
                  >
                    <RefreshCw size={16} />
                  </button>
                </div>
                <p className="picker-privacy">
                  Local discovery shows titles and identifiers. Messages are
                  shared with the project only after you preview and attach a
                  conversation. Showing up to 500 recent local logs.
                </p>
                {catalogLoading ? (
                  <div className="empty">
                    Looking for local Codex and Claude conversations…
                  </div>
                ) : (
                  <div className="local-picker">
                    {localSources
                      .filter((s) =>
                        `${s.title} ${s.project} ${s.external_id}`
                          .toLowerCase()
                          .includes(sourceQuery.toLowerCase()),
                      )
                      .map((s) => (
                        <button
                          key={s.id}
                          disabled={previewLoading}
                          onClick={() => void previewSource(s)}
                        >
                          <span className={"provider-pill " + s.provider}>
                            {s.provider === "codex" ? "Codex" : "Claude"}
                          </span>
                          <div>
                            <strong>{s.title}</strong>
                            <small>
                              {s.project || "Local conversation"} ·{" "}
                              {time(s.updated_at)}
                            </small>
                            <code>{s.external_id}</code>
                          </div>
                          <ChevronRight size={16} />
                        </button>
                      ))}
                    {!localSources.length && (
                      <div className="empty">
                        <Code2 size={27} />
                        <h3>No supported local conversations found</h3>
                        <p>
                          This picker reads local Codex and Claude logs on the
                          server’s computer. For a web-only or unavailable
                          conversation, import a supported JSON export.
                        </p>
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : (
              <form onSubmit={attach}>
                <button
                  type="button"
                  className="back-link"
                  onClick={() => {
                    setPreview(null);
                    setShareConsent(false);
                  }}
                >
                  <ArrowLeft size={14} />
                  Choose another conversation
                </button>
                <div className="preview-meta">
                  <span className={"provider-pill " + preview.source.provider}>
                    {preview.source.provider}
                  </span>
                  <strong>{preview.message_count} visible messages</strong>
                  <code>Thread ID: {preview.source.external_id}</code>
                </div>
                <label>
                  Conversation title
                  <input
                    required
                    maxLength={160}
                    value={attachTitle}
                    onChange={(e) => setAttachTitle(e.target.value)}
                  />
                </label>
                <p>{preview.redaction}</p>
                <div className="preview-messages">
                  {preview.messages.map((m, index) => (
                    <MessageCard
                      key={m.external_id || index}
                      message={{ ...m, ordinal: preview.offset + index + 1 }}
                      provider={preview.source.provider}
                    />
                  ))}
                </div>
                <div className="pagination">
                  <span>
                    Messages {preview.offset + 1}–
                    {preview.offset + preview.messages.length} of{" "}
                    {preview.message_count}
                  </span>
                  <button
                    type="button"
                    className="secondary"
                    disabled={previewLoading || !preview.offset}
                    onClick={() =>
                      void previewSource(
                        preview.source,
                        Math.max(0, preview.offset - 20),
                      )
                    }
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={previewLoading || !preview.has_more}
                    onClick={() =>
                      void previewSource(preview.source, preview.offset + 20)
                    }
                  >
                    Next
                  </button>
                </div>
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={shareConsent}
                    onChange={(e) => setShareConsent(e.target.checked)}
                  />
                  <span>
                    Share this conversation’s messages and tool activity with
                    the people in {workspace?.name || "this project"}, and watch this exact local
                    conversation for new messages.
                  </span>
                </label>
                <p>
                  Hidden reasoning, system instructions and image bytes are
                  excluded. The original conversation remains unchanged.
                </p>
                {error && (
                  <p role="alert" className="error-text">
                    {error}
                  </p>
                )}
                <button
                  className="primary"
                  disabled={busy || !shareConsent || !attachTitle.trim()}
                >
                  {busy ? "Attaching…" : "Attach to project"}
                  <Link2 size={15} />
                </button>
              </form>
            )
          ) : (
            <form onSubmit={attach}>
              <p>
                Upload one JSON conversation export containing a messages array,
                a Claude chat_messages array, or a ChatGPT conversation mapping.
                Imported exports are snapshots, not live connections.
              </p>
              <label>
                Conversation title
                <input
                  required
                  maxLength={160}
                  value={attachTitle}
                  onChange={(e) => setAttachTitle(e.target.value)}
                  placeholder="e.g. Authentication redesign"
                />
              </label>
              <label>
                Original tool
                <select
                  value={exportProvider}
                  onChange={(e) => setExportProvider(e.target.value)}
                >
                  <option value="codex">Codex</option>
                  <option value="claude">Claude</option>
                  <option value="other">Other / ChatGPT</option>
                </select>
              </label>
              <label>
                Conversation JSON file
                <input
                  type="file"
                  accept=".json,application/json"
                  onChange={async (e) => {
                    const file = e.target.files?.[0];
                    if (file) {
                      if (file.size > 5_000_000) {
                        setError("Choose an export smaller than 5 MB.");
                        return;
                      }
                      setExportJSON(await file.text());
                      if (!attachTitle)
                        setAttachTitle(file.name.replace(/\.json$/, ""));
                    }
                  }}
                />
              </label>
              <label>
                Or paste the JSON
                <textarea
                  required
                  value={exportJSON}
                  maxLength={5_000_000}
                  onChange={(e) => setExportJSON(e.target.value)}
                  placeholder={
                    '{"messages":[{"role":"user","content":"…"},{"role":"assistant","content":"…"}]}'
                  }
                />
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={shareConsent}
                  onChange={(e) => setShareConsent(e.target.checked)}
                />
                <span>
                  I reviewed this export and want to share its visible messages
                  with {workspace?.name || "this project"}.
                </span>
              </label>
              {error && (
                <p className="error-text" role="alert">
                  {error}
                </p>
              )}
              <button
                className="primary"
                disabled={
                  busy || !shareConsent || !exportJSON || !attachTitle.trim()
                }
              >
                Import and attach
              </button>
            </form>
          )}
          {attachmentMode === "local" && !preview && error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
      {modal === "model" && (
        <Dialog
          title="Choose how CoForge answers"
          onClose={() => {
            if (!busy) closeModal();
          }}
        >
          <p>
            This model answers questions and writes AI summaries from shared
            history, only when someone asks. It does not resume your original
            coding agent or modify its conversation.
          </p>
          <form onSubmit={saveModel}>
            <label>
              Answering provider
              <select
                value={modelProvider}
                disabled={busy}
                onChange={(e) => {
                  setModelProvider(e.target.value);
                  setModelKey("");
                  setModelIDs([]);
                  setModelID("");
                }}
              >
                {Array.from(MODEL_PROVIDERS, ([id, label]) => (
                  <option key={id} value={id}>{label} API</option>
                ))}
              </select>
            </label>
            <label>
              Provider API key
              <input
                type="password"
                autoComplete="off"
                required
                value={modelKey}
                disabled={busy}
                onChange={(e) => {
                  setModelKey(e.target.value);
                  setModelIDs([]);
                }}
                placeholder="Enter privately here"
              />
            </label>
            <button
              type="button"
              className="secondary check-model"
              disabled={busy || modelKey.length < 10}
              onClick={() => void checkKey()}
            >
              {busy ? "Checking…" : "Check key and load models"}
            </button>
            {modelIDs.length > 0 && (
              <label>
                Answering model
                <select
                  required
                  value={modelID}
                  onChange={(e) => setModelID(e.target.value)}
                >
                  {modelIDs.map((id) => (
                    <option key={id}>{id}</option>
                  ))}
                </select>
              </label>
            )}
            <p>
              Use a provider API key. A ChatGPT or Claude app subscription does
              not automatically configure API access.
            </p>
            <div className="model-privacy">
              <ShieldCheck size={17} />
              <p>
                The key stays in server memory and is never returned to
                teammates. Re-enter it after a server restart. Selected source
                excerpts are sent to this provider only when someone asks;
                provider API usage may be billed.
              </p>
            </div>
            {error && (
              <p role="alert" className="error-text">
                {error}
              </p>
            )}
            <button
              className="primary"
              disabled={busy || !modelIDs.length || !modelID}
            >
              Save answering model
            </button>
          </form>
          {settings.configured && (
            <button
              className="text-button danger-text"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api(`/workspaces/${wid}/answering`, {
                    method: "DELETE",
                  });
                  closeModal();
                  await refresh();
                } catch (e) {
                  fail(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Disconnect the current answering model
            </button>
          )}
        </Dialog>
      )}
      {modal === "project" && (
        <Dialog title="Create a project" onClose={closeModal}>
          <form onSubmit={createProject}>
            <p>
              A shared space for the conversations your team chooses to make
              available.
            </p>
            <label>
              Project name
              <input
                required
                maxLength={100}
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                placeholder="e.g. CoForge"
              />
            </label>
            <label>
              Description
              <textarea
                maxLength={1000}
                value={projectDescription}
                onChange={(e) => setProjectDescription(e.target.value)}
              />
            </label>
            {error && (
              <p role="alert" className="error-text">
                {error}
              </p>
            )}
            <button className="primary" disabled={busy || !projectName.trim()}>
              Create project
            </button>
          </form>
        </Dialog>
      )}
      {sourceCitation && (
        <Dialog
          title="Evidence from the attached conversation"
          wide
          onClose={closeEvidence}
        >
          <div className="row source-labels">
            <span className="citation-label">{sourceCitation.source_id}</span>
            <strong>{sourceCitation.title}</strong>
          </div>
          <label>Quoted in this answer</label>
          <blockquote>{sourceCitation.quote}</blockquote>
          {sourceMessage ? (
            <>
              {sourceMessage.message.content_hash !==
                sourceCitation.content_hash && (
                <div className="answer-caution">
                  This message has changed since the answer was generated. The
                  quote above is the evidence captured at that time.
                </div>
              )}
              {sourceMessage.message.active !== undefined &&
                !sourceMessage.message.active && (
                  <p>This message is from an earlier imported version.</p>
                )}
              <label>Source message</label>
              <MessageCard
                message={sourceMessage.message}
                provider={sourceMessage.conversation.provider}
                exact
              />
              <button
                className="secondary"
                onClick={() => {
                  openConversation(sourceCitation.conversation_id, sourceCitation.ordinal);
                  closeEvidence();
                }}
              >
                Open conversation
                <ExternalLink size={13} />
              </button>
            </>
          ) : sourceError ? (
            <p role="alert" className="error-text">
              {sourceError}
            </p>
          ) : (
            <p>Loading the source message…</p>
          )}
        </Dialog>
      )}
      {manage && (
        <Dialog
          title="Manage conversation sharing"
          onClose={() => {
            setManage(null);
            setError("");
          }}
        >
          <h3>{manage.title}</h3>
          <p>
            Pausing stops new updates and keeps what was already shared
            readable. Unsharing hides this conversation and any answers that
            used it from the project and stops its updates. The stored copy
            stays on the server until someone deletes it
            {manage.source_kind === "connector"
              ? ", and sharing it again from the connector restores it"
              : ""}
            . None of this changes the original chat on the sharer's computer.
          </p>
          {(manage.source_kind === "local" || manage.source_kind === "connector") && (
            <>
              {manage.owner_id === me.id && (
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() =>
                    void changeSource(
                      manage.state === "paused" ? "watching" : "paused",
                    )
                  }
                >
                  {manage.state === "paused" ? (
                    <Play size={14} />
                  ) : (
                    <Pause size={14} />
                  )}{" "}
                  {manage.state === "paused" ? "Resume updates" : "Pause updates"}
                </button>
              )}
              {manage.owner_id !== me.id && (
                <p className="muted-note">
                  Only {manage.owner_name || person(manage.owner_id)}, who shared
                  this conversation, can change auto-sync.
                </p>
              )}
            </>
          )}
          <button
            className="text-button danger-text"
            disabled={busy}
            onClick={() => void changeSource("detached")}
          >
            Unshare from this project
          </button>
          <div className="manage-danger">
            {confirmDelete ? (
              <>
                <p>{DELETE_WARNING}</p>
                <div className="dialog-actions">
                  <button className="secondary" onClick={() => setConfirmDelete(false)}>
                    Keep it
                  </button>
                  <button className="danger" disabled={busy} onClick={() => void deleteSource()}>
                    Delete permanently
                  </button>
                </div>
              </>
            ) : (
              <button className="text-button danger-text" onClick={() => setConfirmDelete(true)}>
                <Trash2 size={13} /> Delete the shared copy
              </button>
            )}
          </div>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
      {modal === "invite" && teamServer && wid && canManage && <InviteTeammate wid={wid} onClose={closeModal} />}
      {modal === "settings" && workspace && canManage && (
        <ProjectSettings key={workspace.id} project={workspace} members={members} viewerId={me.id} isOwner={myProjectRole === "owner"}
          onClose={closeModal} onModel={openModel}
          onInvite={teamServer ? () => setModal("invite") : undefined}
          onMemberRemoved={uid => {
            generation.current++;
            setMembers(current => current.filter(member => member.user_id !== uid));
            void refresh();
          }}
          onRoleChange={member => {
            generation.current++;
            setMembers(current => current.map(row => row.user_id === member.user_id ? member : row));
          }}
          onDeleted={() => {
            generation.current++;
            closeDialogs();
            const others = workspaces.filter(row => row.id !== wid);
            setWorkspaces(others);
            setWid(others[0]?.id || "");
          }}
        />
      )}
      {memberTarget && (
        <Dialog
          title="Remove this person’s project access?"
          onClose={() => {
            setMemberTarget(null);
            setError("");
          }}
        >
          <p>
            {memberTarget.name} will no longer be able to read attached
            conversations or ask project questions, and their computers will
            be disconnected. Conversations they shared stay readable here, with
            updates paused. Previous project contributions remain stored.
          </p>
          <div className="dialog-actions">
            <button
              className="secondary"
              onClick={() => {
                setMemberTarget(null);
                setError("");
              }}
            >
              Cancel
            </button>
            <button
              className="danger"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                setError("");
                try {
                  await api(
                    `/workspaces/${wid}/members/${memberTarget.user_id}`,
                    { method: "DELETE" },
                  );
                  setMemberTarget(null);
                  await refresh();
                } catch (e) {
                  fail(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Remove project access
            </button>
          </div>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
    </div>
  );
}
