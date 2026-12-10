import React, { useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ChevronRight,
  Code2,
  FileText,
  Layers,
  Link2,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
  X,
  ArrowLeft,
  ArrowRight,
  ExternalLink,
  Pause,
  Play,
  Newspaper,
  Laptop,
  LogOut,
  UserPlus,
  Copy,
} from "lucide-react";
import { api, getToken, json, person, personalHeaders, personalKey, registerPeople, setToken, time } from "./api";
import AuthScreen, { inviteCode } from "./AuthScreen";
import Brief from "./Brief";
import ConnectDialog from "./ConnectDialog";
import Markdown from "./Markdown";
import SummaryPanel from "./SummaryPanel";
import HeldChats from "./HeldChats";
import SummariesDialog from "./SummariesDialog";
import TutorialDialog, { TourCard, markStep, refreshTour, useTour } from "./Tutorial";
import { Avatar, Dialog } from "./components";
import type { Person, Workspace, Member } from "./types";
import type {
  AnswerSettings,
  Citation,
  Conversation,
  ConversationDetail,
  LocalSource,
  Message,
  Preview,
  Question,
} from "./conversationTypes";
import "./style.css";
import "./consultation.css";
import "./cotaste.css";

type View = "brief" | "conversations" | "ask" | "people";
type Modal = "attach" | "model" | "project" | "connect" | "summaries" | "tour" | null;
const emptySettings: AnswerSettings = {
  configured: false,
  provider: null,
  model: null,
  key_storage: "",
  mode: "not_configured",
};
const prompts = [
  "What has the team been working on?",
  "Why did we choose this approach?",
  "What questions are still unresolved?",
  "Do the attached conversations disagree?",
];

function State({ conversation }: { conversation: Conversation }) {
  const label = {
    watching:
      conversation.source_kind === "device"
        ? "Syncing from " + person(conversation.owner_id).split(" ")[0] + "’s computer"
        : "Watching local updates",
    snapshot: "Snapshot",
    paused: "Updates paused",
    unavailable: "Source unavailable",
    detached: "Unshared",
  }[conversation.state];
  return (
    <span className={"source-state " + conversation.state}>
      <span />
      {label}
    </span>
  );
}
function MessageCard({
  message,
  provider,
}: {
  message: Message;
  provider: string;
}) {
  return (
    <article
      className={"message-card " + message.role}
      id={message.ordinal ? `message-${message.ordinal}` : undefined}
    >
      <div className="row between">
        <span className="message-role">
          {message.role === "user"
            ? "Human"
            : provider === "codex"
              ? "Codex"
              : provider === "claude"
                ? "Claude"
                : "Assistant"}
          {message.ordinal ? ` · message ${message.ordinal}` : ""}
        </span>
        <small>{message.timestamp ? time(message.timestamp) : ""}</small>
      </div>
      <Markdown text={message.content} />
    </article>
  );
}

export default function App() {
  const [me, setMe] = useState<Person | null>(null),
    [boot, setBoot] = useState(true),
    [identityBusy, setIdentityBusy] = useState(false);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]),
    [wid, setWid] = useState(""),
    [view, setView] = useState<View>("brief");
  const [mode, setMode] = useState<{ mode: string; demo: boolean }>({
    mode: "local",
    demo: true,
  });
  const [jumpTo, setJumpTo] = useState<number | null>(null),
    [inviteLink, setInviteLink] = useState("");
  const [conversations, setConversations] = useState<Conversation[]>([]),
    [members, setMembers] = useState<Member[]>([]),
    [settings, setSettings] = useState<AnswerSettings>(emptySettings),
    [questions, setQuestions] = useState<Question[]>([]);
  const [cid, setCid] = useState<string | null>(null),
    [detail, setDetail] = useState<ConversationDetail | null>(null),
    [offset, setOffset] = useState(0),
    [query, setQuery] = useState("");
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
    } | null>(null);
  const [manage, setManage] = useState<Conversation | null>(null),
    [memberTarget, setMemberTarget] = useState<Member | null>(null);
  const projectScope = useRef("");
  projectScope.current = wid + "|" + (me?.id || "");
  const pendingRequest = useRef<{ fingerprint: string; id: string } | null>(
    null,
  );
  const generation = useRef(0),
    answerEnd = useRef<HTMLDivElement>(null);
  const workspace = workspaces.find((w) => w.id === wid),
    isOwner = members.some((m) => m.user_id === me?.id && m.role === "owner"),
    demoIdentity = mode.demo && (me?.id === "sophia" || me?.id === "weiwei"),
    hosted = mode.mode === "hosted";
  const tour = useTour(
    me?.id || "",
    wid,
    workspaces.some((w) => w.id.startsWith("sample-")),
    workspaces.some((w) => !w.id.startsWith("sample-")),
  );
  // Check guide progress again whenever a dialog opens or closes (a key saved, a computer connected).
  useEffect(() => {
    if (me) refreshTour();
  }, [modal, me?.id]);
  // Open the guide once for a new account, or whenever the link has ?tutorial.
  useEffect(() => {
    if (!me || boot) return;
    const seen = `cotaste-tour-opened-${me.id}`;
    const asked = new URLSearchParams(window.location.search).has("tutorial");
    if (asked || (!localStorage.getItem(seen) && tour.count === 0)) {
      localStorage.setItem(seen, "1");
      setModal("tour");
    }
  }, [me?.id, boot]);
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

  useEffect(() => {
    void api<{ mode: string; demo: boolean }>("/auth/config")
      .then(setMode)
      .catch(() => undefined);
    if (!getToken()) {
      setBoot(false);
      return;
    }
    void api<Person>("/me")
      .then(setMe)
      .catch(() => setToken(null))
      .finally(() => setBoot(false));
  }, []);
  useEffect(() => {
    if (!me) return;
    let live = true;
    generation.current++;
    setWid("");
    setConversations([]);
    setQuestions([]);
    setDetail(null);
    setCid(null);
    setWorkspaces([]);
    const code = inviteCode();
    const joined = code
      ? api<{ workspace_id: string; workspace_name: string }>(
          `/invites/${encodeURIComponent(code)}/accept`,
          { method: "POST" },
        )
          .then((r) => {
            window.history.replaceState(null, "", window.location.pathname);
            setNotice(`You joined ${r.workspace_name}. Connect this computer to share your own chats.`);
            return r.workspace_id;
          })
          .catch((e) => {
            fail(e);
            return "";
          })
      : Promise.resolve("");
    void joined
      .then((joinedId) =>
        api<Workspace[]>("/workspaces").then((rows) => {
          if (live) {
            setWorkspaces(rows);
            setWid(
              (joinedId && rows.find((w) => w.id === joinedId)?.id) ||
                rows.find((w) => w.id === "demo-workspace")?.id ||
                rows[0]?.id ||
                "",
            );
          }
        }),
      )
      .catch(fail);
    return () => {
      live = false;
      generation.current++;
    };
  }, [me?.id]);
  useEffect(() => {
    generation.current++;
    setConversations([]);
    setQuestions([]);
    setMembers([]);
    setSettings(emptySettings);
    setCid(null);
    setDetail(null);
    setLoaded(false);
    setScope("all");
    setPrevious(null);
    setQuestion("");
    setQuery("");
    setOffset(0);
  }, [wid]);
  async function refresh() {
    if (!wid || !me) return;
    const current = ++generation.current;
    try {
      const [c, m, s, q] = await Promise.all([
        api<Conversation[]>(`/workspaces/${wid}/conversations`),
        api<Member[]>(`/workspaces/${wid}/members`),
        api<AnswerSettings>(`/workspaces/${wid}/answering`),
        api<Question[]>(`/workspaces/${wid}/questions`),
      ]);
      const d = cid
        ? await api<ConversationDetail>(
            `/conversations/${cid}?offset=${offset}&limit=40`,
          )
        : null;
      if (current !== generation.current) return;
      registerPeople(m);
      setConversations(c);
      setMembers(m);
      setSettings(s);
      setQuestions(q);
      setDetail(d);
      setLoaded(true);
      setPollError("");
    } catch (e) {
      if (current === generation.current) {
        setPollError(e instanceof Error ? e.message : "Cannot refresh project");
        setLoaded(true);
      }
    }
  }
  useEffect(() => {
    let inFlight = false;
    const tick = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        await refresh();
      } finally {
        inFlight = false;
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), 3000);
    return () => {
      clearInterval(timer);
      generation.current++;
    };
  }, [wid, me?.id, cid, offset]);
  useEffect(() => {
    if (!jumpTo || !detail) return;
    const el = document.getElementById(`message-${jumpTo}`);
    if (el) {
      el.scrollIntoView?.({ behavior: "smooth", block: "center" });
      el.classList.add("highlight");
      setTimeout(() => el.classList.remove("highlight"), 2500);
      setJumpTo(null);
    }
  }, [jumpTo, detail]);
  async function login(id: string) {
    setIdentityBusy(true);
    setError("");
    try {
      const data = await api<{ user_id: string; name: string; token: string }>(
        "/auth/demo-session",
        json("POST", { user_id: id }),
      );
      setToken(data.token);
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
    try {
      if (!demoIdentity) await api("/auth/logout", { method: "POST" });
    } catch {
      /* the token is discarded either way */
    }
    setToken(null);
    setMe(null);
    setWorkspaces([]);
    setWid("");
  }
  async function createInvite() {
    setBusy(true);
    try {
      const data = await api<{ code: string }>(`/workspaces/${wid}/invites`, { method: "POST" });
      setInviteLink(`${window.location.origin}/?join=${encodeURIComponent(data.code)}`);
      if (me) markStep(me.id, "invite");
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  function openConversation(id: string, ordinal?: number) {
    setView("conversations");
    setCid(id);
    setDetail(null);
    setOffset(ordinal ? Math.floor((ordinal - 1) / 40) * 40 : 0);
    setJumpTo(ordinal || null);
    if (ordinal && me) markStep(me.id, "source");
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
    setAttachmentMode(hosted ? "export" : "local");
    setModal("attach");
    if (!hosted) void loadCatalog();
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
      setCid(c.id);
      setOffset(0);
      setView("conversations");
      setNotice(
        "Conversation attached. Your teammates can now inspect its messages and ask CoTaste about it.",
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
    setModelProvider(settings.own_agent ? "openai" : settings.provider || "openai");
    setModelID(settings.own_agent ? "" : settings.model || "");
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
    const target = projectScope.current;
    const fingerprint = JSON.stringify([target, text, selected, followup]);
    if (pendingRequest.current?.fingerprint !== fingerprint)
      pendingRequest.current = { fingerprint, id: crypto.randomUUID() };
    const requestID = pendingRequest.current!.id;
    setPendingQuestion(text);
    setView("ask");
    setCid(null);
    try {
      type Waiting = { id: string; status: string; error: string | null; question: Question | null };
      let data = await api<Question | Waiting>(`/workspaces/${wid}/questions`, {
        headers: personalHeaders(),
        ...json("POST", {
          question: text,
          conversation_ids: selected === "all" ? [] : [selected],
          previous_question_id: followup,
          request_id: requestID,
        }),
      });
      // Answered by the asker's own Claude Code: the connected computer picks the question up within seconds.
      while ("status" in data) {
        if (data.status === "done" && data.question) data = data.question;
        else if (data.status === "failed")
          throw new Error(data.error || "Your Claude Code could not answer. Ask again.");
        else {
          await new Promise((resolve) => setTimeout(resolve, 2000));
          data = await api<Waiting>(`/workspaces/${wid}/questions/pending/${data.id}`);
        }
      }
      if (me) markStep(me.id, "ask");
      if (projectScope.current !== target) return;
      pendingRequest.current = null;
      setQuestions((old) => [data, ...old.filter((q) => q.id !== data.id)]);
      setPrevious(data.id);
      setQuestion("");
      setTimeout(
        () =>
          answerEnd.current?.scrollIntoView?.({
            behavior: "smooth",
            block: "end",
          }),
        50,
      );
    } catch (e) {
      fail(e);
    } finally {
      setAsking(false);
      setPendingQuestion("");
    }
  }
  async function inspect(citation: Citation) {
    setSourceCitation(citation);
    setSourceMessage(null);
    try {
      setSourceMessage(
        await api(
          `/conversations/${citation.conversation_id}/messages/${citation.message_id}`,
        ),
      );
    } catch (e) {
      fail(e);
    }
  }
  async function changeSource(state: string) {
    if (!manage) return;
    setBusy(true);
    try {
      await api(`/conversations/${manage.id}`, json("PATCH", { state }));
      if (state === "detached") {
        setCid(null);
        setDetail(null);
        setScope("all");
        setPrevious(null);
      }
      setManage(null);
      await refresh();
      setNotice(
        state === "detached"
          ? "Conversation unshared. New questions and source views cannot access it."
          : "Conversation update settings changed.",
      );
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function refreshSource(c: Conversation) {
    setBusy(true);
    try {
      await api(`/conversations/${c.id}/refresh`, { method: "POST" });
      await refresh();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function createSample() {
    setBusy(true);
    try {
      const w = await api<Workspace>("/workspaces/sample", { method: "POST" });
      setWorkspaces((old) => [...old, w]);
      setWid(w.id);
      setView("brief");
      setNotice("Sample project created. Its teammates are fictional, so you can explore every screen on your own.");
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
    `${c.title} ${c.provider} ${person(c.owner_id)}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  const conversationMap = new Map(conversations.map((c) => [c.id, c]));
  const allMessages = conversations.reduce((n, c) => n + c.message_count, 0);

  if (boot)
    return (
      <div className="login-screen">
        <Layers size={30} />
        <p>Opening CoTaste…</p>
      </div>
    );
  if (!me)
    return <AuthScreen onSignedIn={(p) => setMe(p)} />;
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
          Co<span>Taste</span>
        </a>
        <div className="workspace-switch">
          <span className="workspace-avatar">CT</span>
          <div>
            <label htmlFor="project">PROJECT WORKSPACE</label>
            <select
              id="project"
              disabled={asking || busy}
              value={wid}
              onChange={(e) => setWid(e.target.value)}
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
              { id: "brief", label: "Team brief", icon: Newspaper },
              { id: "conversations", label: "Conversations", icon: BookOpen },
              { id: "ask", label: "Ask CoTaste", icon: Sparkles },
              { id: "people", label: "People", icon: Users },
            ] as const
          ).map(({ id, label, icon: Icon }) => (
            <button
              className={"nav " + (view === id ? "active" : "")}
              key={id}
              onClick={() => {
                setView(id);
                setCid(null);
                setQuery("");
              }}
            >
              <Icon size={18} />
              {label}
            </button>
          ))}
        </nav>
        <div className="nav-caption">PROJECT</div>
        {wid && (
          <button className="nav" onClick={() => setModal("connect")}>
            <Laptop size={18} />
            Connect this computer
          </button>
        )}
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
        {wid && (
          <button className="nav" onClick={() => setModal("summaries")}>
            <Sparkles size={18} />
            AI summaries
          </button>
        )}
        {wid && isOwner && (
          <button className="nav" onClick={openModel}>
            <Settings2 size={18} />
            Answering model
          </button>
        )}
        <div className="sidebar-bottom">
          {me && <TourCard count={tour.count} total={tour.total} onOpen={() => setModal("tour")} />}
          <div className="alpha-card">
            <span className="live-dot" /> KEEP THE ORIGINAL THREAD
            <p>
              Only chats from folders you connect are shared.
              <br />
              Summaries link back to the exact message.
            </p>
            <small>{hosted ? "Team server" : "Local server"} · source-backed summaries</small>
          </div>
          <div className="profile">
            <Avatar id={me.id} />
            <div>
              <strong>{me.name}</strong>
              {demoIdentity ? (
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
              ) : (
                <button className="text-button" onClick={() => void signOut()}>
                  <LogOut size={13} /> Sign out
                </button>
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
            <span className="alpha-pill">{hosted ? "CoTaste" : "CoTaste · local"}</span>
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
          {(error || pollError) && (
            <div className="alert" role="alert">
              <span>{error || pollError}</span>
              <button
                onClick={() => {
                  setError("");
                  void refresh();
                }}
              >
                Retry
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
          {!wid ? (
            <div className="empty welcome">
              <Layers size={36} />
              <h2>A project for your team’s conversations.</h2>
              <p>
                Create a project, connect your computer, and invite your
                teammate. Or try a sample project to see a filled-in Team
                brief first.
              </p>
              <div className="row">
                <button className="primary" onClick={() => setModal("project")}>
                  <Plus size={16} />
                  Create project
                </button>
                <button className="secondary" disabled={busy} onClick={() => void createSample()}>
                  <Sparkles size={16} />
                  Try a sample project
                </button>
              </div>
            </div>
          ) : (
            <>
              {view === "brief" && (
                <Brief
                  wid={wid}
                  me={me.id}
                  hasSources={conversations.length > 0}
                  sample={wid.startsWith("sample-")}
                  onSample={() => void createSample()}
                  onOpen={openConversation}
                  onConnect={() => setModal("connect")}
                  onInvite={() => {
                    setView("people");
                    void createInvite();
                  }}
                />
              )}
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
                        Chats appear here on their own once you connect your
                        computer, and keep updating as you keep working in
                        them. Teammates can read them and ask questions without
                        entering the original conversation.
                      </p>
                    </div>
                    <div className="row">
                      <button className="secondary" onClick={openAttach}>
                        <Plus size={16} />
                        Add one manually
                      </button>
                      <button className="primary" onClick={() => setModal("connect")}>
                        <Laptop size={16} />
                        Connect this computer
                      </button>
                    </div>
                  </div>
                  <div className="consult-stats">
                    <div>
                      <BookOpen size={18} />
                      <strong>{conversations.length}</strong>
                      <span>attached conversations</span>
                    </div>
                    <div>
                      <MessageSquare size={18} />
                      <strong>{allMessages}</strong>
                      <span>shared messages</span>
                    </div>
                    <div>
                      <Users size={18} />
                      <strong>{members.length}</strong>
                      <span>people in context</span>
                    </div>
                  </div>
                  <div className="consult-banner">
                    <div className="banner-icon">
                      <Sparkles size={23} />
                    </div>
                    <div>
                      <strong>“Why did we choose that approach?”</strong>
                      <p>
                        Ask CoTaste to connect the dots across your team’s
                        shared conversations.
                      </p>
                    </div>
                    <button
                      className="secondary"
                      onClick={() => setView("ask")}
                    >
                      Ask your project
                      <ArrowRight size={15} />
                    </button>
                  </div>
                  {!wid.startsWith("sample-") && <HeldChats wid={wid} onShared={() => void refresh()} />}
                  <div className="toolbar">
                    <h2>Attached conversations</h2>
                    <span className="subtle">
                      Only the conversations explicitly shared here
                    </span>
                  </div>
                  <div className="search conversation-search">
                    <Search size={16} />
                    <input
                      aria-label="Search attached conversations"
                      placeholder="Search titles, people, or AI tools…"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                  </div>
                  {!loaded ? (
                    <div className="empty">Loading conversations…</div>
                  ) : !visible.length ? (
                    <div className="empty welcome">
                      <Link2 size={32} />
                      <h2>
                        {conversations.length
                          ? "No matching conversations"
                          : "No chats shared yet."}
                      </h2>
                      <p>
                        {conversations.length
                          ? "Try another search."
                          : "Connect this computer once: run one command in your repo folder, and your Codex and Claude Code chats for that repo show up here and stay up to date as you keep chatting. No files to find or upload."}
                      </p>
                      {!conversations.length && (
                        <div className="row">
                          <button className="primary" onClick={() => setModal("connect")}>
                            <Laptop size={15} />
                            Connect this computer
                          </button>
                          <button className="secondary" disabled={busy} onClick={() => void createSample()}>
                            <Sparkles size={15} />
                            Try a sample project
                          </button>
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="conversation-grid">
                      {visible.map((c) => (
                        <article className="conversation-card" key={c.id}>
                          <div className="row between">
                            <span className={"provider-pill " + c.provider}>
                              <Code2 size={14} />
                              {c.provider === "codex"
                                ? "Codex"
                                : c.provider === "claude"
                                  ? "Claude"
                                  : "Imported"}
                            </span>
                            {c.source_kind === "example" && (
                              <span className="example-pill">
                                Synthetic example
                              </span>
                            )}
                          </div>
                          <button
                            className="conversation-title"
                            onClick={() => {
                              setCid(c.id);
                              setDetail(null);
                              setOffset(0);
                            }}
                          >
                            {c.title}
                            <ExternalLink size={15} />
                          </button>
                          <div className="conversation-owner">
                            <Avatar id={c.owner_id} />
                            <span>Shared by {person(c.owner_id)}</span>
                          </div>
                          <div className="conversation-metrics">
                            <span>{c.message_count} messages</span>
                            <State conversation={c} />
                          </div>
                          <div className="conversation-card-footer">
                            <small>Imported {time(c.synced_at)}</small>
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
                </>
              )}
              {view === "conversations" && cid && (
                <>
                  <button
                    className="back-link"
                    onClick={() => {
                      setCid(null);
                      setDetail(null);
                    }}
                  >
                    <ArrowLeft size={15} />
                    All conversations
                  </button>
                  {!detail ? (
                    <div className="empty">Loading source messages…</div>
                  ) : (
                    <>
                      <div className="heading source-heading">
                        <div>
                          <div className="row source-labels">
                            <span
                              className={"provider-pill " + detail.provider}
                            >
                              {detail.provider === "codex"
                                ? "Codex"
                                : detail.provider === "claude"
                                  ? "Claude"
                                  : "Imported conversation"}
                            </span>
                            <State conversation={detail} />
                            {detail.source_kind === "example" && (
                              <span className="example-pill">
                                Synthetic example
                              </span>
                            )}
                          </div>
                          <h1>{detail.title}</h1>
                          <p>
                            Shared by {person(detail.owner_id)} ·{" "}
                            {detail.message_count} visible messages · revision{" "}
                            {detail.revision}
                          </p>
                        </div>
                        <button
                          className="primary"
                          onClick={() => {
                            setScope(detail.id);
                            setPrevious(null);
                            setView("ask");
                            setCid(null);
                          }}
                        >
                          <Sparkles size={16} />
                          Ask about this
                        </button>
                      </div>
                      <div className="source-toolbar">
                        <div>
                          <strong>
                            {detail.state === "watching" && detail.source_kind === "device"
                              ? `Synced from ${person(detail.owner_id)}’s computer as they work.`
                              : detail.state === "watching"
                              ? "This exact local conversation is being watched."
                              : detail.state === "snapshot"
                                ? "This is an imported snapshot."
                                : detail.state === "paused"
                                  ? "New imports are paused."
                                  : "The original local source is unavailable."}
                          </strong>
                          <p>
                            {detail.state === "watching"
                              ? "New visible text is imported while this server and the local log remain available."
                              : detail.state === "snapshot"
                                ? "It will not include later changes in the original tool."
                                : detail.state === "paused"
                                  ? "Your team can ask about the last imported version."
                                  : "The last imported messages remain available; answers may miss recent changes."}
                          </p>
                          <small>
                            Last imported {time(detail.synced_at)} · checked{" "}
                            {time(detail.checked_at)}
                          </small>
                          {detail.external_id && (
                            <small className="source-id">
                              Original thread ID: {detail.external_id}
                            </small>
                          )}
                        </div>
                        {(detail.owner_id === me.id || isOwner) && (
                          <div className="row">
                            {detail.source_kind === "local" && (
                              <button
                                className="secondary"
                                disabled={busy}
                                onClick={() => void refreshSource(detail)}
                              >
                                <RefreshCw size={14} />
                                Refresh source
                              </button>
                            )}
                            <button
                              className="secondary"
                              onClick={() => setManage(detail)}
                            >
                              Manage sharing
                            </button>
                          </div>
                        )}
                      </div>
                      <SummaryPanel
                        cid={detail.id}
                        revision={detail.revision}
                        onSetup={() => setModal("summaries")}
                        onJump={(n) => {
                          setOffset(Math.floor((n - 1) / 40) * 40);
                          setJumpTo(n);
                        }}
                      />
                      <div className="coverage-note">
                        <ShieldCheck size={16} />
                        <span>
                          Imported user and assistant text. Tool calls, hidden
                          reasoning, images and attachments are excluded. Common
                          credentials are redacted; review before sharing
                          sensitive work. The original thread is never modified.
                        </span>
                      </div>
                      {detail.error && (
                        <div className="alert">{detail.error}</div>
                      )}
                      <div className="source-messages">
                        {detail.messages.map((m, index) => (
                          <MessageCard
                            key={m.id || index}
                            message={m}
                            provider={detail.provider}
                          />
                        ))}
                      </div>
                      <div className="pagination">
                        <span>
                          Messages {detail.offset + 1}–
                          {Math.min(
                            detail.offset + detail.messages.length,
                            detail.message_count,
                          )}{" "}
                          of {detail.message_count}
                        </span>
                        <button
                          className="secondary"
                          disabled={!offset}
                          onClick={() => setOffset((p) => Math.max(0, p - 40))}
                        >
                          Previous
                        </button>
                        <button
                          className="secondary"
                          disabled={!detail.has_more}
                          onClick={() => setOffset((p) => p + 40)}
                        >
                          Next
                        </button>
                      </div>
                    </>
                  )}
                </>
              )}
              {view === "ask" && (
                <>
                  <div className="heading">
                    <div>
                      <div className="eyebrow">PROJECT QUESTIONS</div>
                      <h1>The context behind the answer.</h1>
                      <p>
                        Ask about the conversations shared with this project.
                        CoTaste answers here and links to supporting messages;
                        the original threads stay untouched.
                      </p>
                    </div>
                    {isOwner && (
                      <button className="secondary" onClick={openModel}>
                        <Settings2 size={15} />
                        Model settings
                      </button>
                    )}
                  </div>
                  <div
                    className={
                      "answer-model-status " +
                      (settings.configured || personalKey().key ? "ready" : "")
                    }
                  >
                    <span className="model-status-icon">
                      <Sparkles size={19} />
                    </span>
                    <div>
                      <strong>
                        {personalKey().key
                          ? `Your API key · ${personalKey().model}`
                          : settings.own_agent
                            ? "Your own Claude Code · no API key"
                            : settings.configured
                              ? `${settings.provider === "openai" ? "OpenAI" : "Anthropic"} · ${settings.model}`
                              : "No answering model yet"}
                      </strong>
                      <p>
                        {personalKey().key
                          ? "Your questions are paid with the key saved in this browser. Answers are visible to project members."
                          : settings.own_agent
                            ? "Your connected computer answers with your Claude subscription, usually in 10 to 40 seconds. The question runs separately, so it never appears in your coding chats or their summaries. Answers are visible to project members."
                            : settings.configured
                              ? "Questions use selected excerpts from the conversations you choose. Answers are visible to project members."
                              : "Answering needs a model. Connect this computer with your own Claude Code (your subscription, no API key), add your own Claude key, or the project owner configures one."}
                      </p>
                    </div>
                    {!settings.configured && !personalKey().key && (
                      <div className="row">
                        {isOwner && (
                          <button className="secondary" onClick={openModel}>
                            Configure model
                            <ArrowRight size={14} />
                          </button>
                        )}
                        <button className="secondary" onClick={() => setModal("summaries")}>
                          Use my own key
                          <ArrowRight size={14} />
                        </button>
                      </div>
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
                          onKeyDown={(e) => {
                            // Tab on an empty box accepts the example question.
                            if (
                              e.key === "Tab" &&
                              !e.shiftKey &&
                              !e.altKey &&
                              !e.ctrlKey &&
                              !e.metaKey &&
                              !question
                            ) {
                              e.preventDefault();
                              setQuestion(e.currentTarget.placeholder);
                            }
                          }}
                          placeholder="What did Sophia work on, and why did she choose that approach?"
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
                                All attached conversations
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
                              !(settings.configured || personalKey().key) ||
                              !conversations.length
                            }
                          >
                            {asking ? (
                              <RefreshCw size={15} className="spin" />
                            ) : (
                              <Send size={15} />
                            )}{" "}
                            {asking ? "Reading the sources…" : "Ask CoTaste"}
                          </button>
                        </div>
                        {error && !asking && (
                          <p className="error-text ask-error">
                            No answer was saved: {error}
                          </p>
                        )}
                        {previous && (
                          <div className="followup-note">
                            Following up on the last answer.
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
                      {!conversations.length && (
                        <div className="empty">
                          <BookOpen size={28} />
                          <h3>Attach a source first.</h3>
                          <p>
                            CoTaste can only answer from conversations that have
                            been shared with this project.
                          </p>
                          <button className="secondary" onClick={openAttach}>
                            Attach conversation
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
                            <strong>
                              {settings.own_agent && !personalKey().key
                                ? "Your own Claude Code is reading the shared sources…"
                                : "Consulting your shared sources…"}
                            </strong>
                            <p>{pendingQuestion}</p>
                            <small>
                              Your original coding agents are not being resumed
                              or asked to execute anything.
                            </small>
                          </div>
                        </div>
                      )}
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
                                    CoTaste answer
                                  </span>
                                  <small>
                                    {q.provider === "openai"
                                      ? "OpenAI"
                                      : "Anthropic"}{" "}
                                    · {q.model}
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
                                              ? "Human"
                                              : "Assistant"}{" "}
                                            · message {c.ordinal}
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
                                    setQuestion("");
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
                      <div ref={answerEnd} />
                    </section>
                    <aside className="ask-source-list">
                      <h3>Available to this project</h3>
                      <p>
                        Only these attached conversations can inform an answer.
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
                              {c.message_count} messages · {person(c.owner_id)}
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
                        Project members can read attached messages and ask
                        questions here. They do not gain access to the original
                        agent session or your private files.
                      </p>
                    </div>
                  </div>
                  <div className="invite-card">
                    <UserPlus size={19} />
                    <div>
                      <strong>Invite a teammate</strong>
                      <p>
                        Send them a link. They create an account, join this project, and connect their own computer.
                        Links work for 7 days.
                      </p>
                      {inviteLink ? (
                        <div className="command-box">
                          <code aria-label="Invite link">{inviteLink}</code>
                          <button
                            className="secondary"
                            onClick={() => void navigator.clipboard?.writeText(inviteLink).then(() => setNotice("Invite link copied."))}
                          >
                            <Copy size={14} /> Copy
                          </button>
                        </div>
                      ) : (
                        <button className="primary" disabled={busy} onClick={() => void createInvite()}>
                          <UserPlus size={15} /> Create invite link
                        </button>
                      )}
                    </div>
                  </div>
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
                              {m.role === "owner"
                                ? "Project owner"
                                : "Project member"}{" "}
                              ·{" "}
                              {
                                conversations.filter(
                                  (c) => c.owner_id === m.user_id,
                                ).length
                              }{" "}
                              conversations shared
                            </p>
                          </div>
                        </div>
                        {isOwner && m.role !== "owner" && (
                          <button
                            className="text-button danger-text"
                            onClick={() => setMemberTarget(m)}
                          >
                            Remove access
                          </button>
                        )}
                      </article>
                    ))}
                  </div>
                  {isOwner &&
                    demoIdentity &&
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
            <span>CoTaste · your conversations, shared understanding</span>
            <span>
              {hosted ? "Team server" : "Local server"} · {conversations.length} shared conversations
            </span>
          </footer>
        </div>
      </main>

      {modal === "connect" && wid && (
        <ConnectDialog
          wid={wid}
          me={me.id}
          onClose={() => setModal(null)}
          onConnected={() => void refresh()}
        />
      )}
      {modal === "summaries" && me && (
        <SummariesDialog
          uid={me.id}
          serverModel={settings.configured && !settings.own_agent ? settings.model : null}
          onClose={() => setModal(null)}
          onConnect={() => setModal("connect")}
        />
      )}
      {modal === "tour" && me && (
        <TutorialDialog
          done={tour.done}
          onClose={() => setModal(null)}
          actions={{
            sample: () => {
              const existing = workspaces.find((w) => w.id.startsWith("sample-"));
              if (existing) {
                setWid(existing.id);
                setView("brief");
              } else void createSample();
            },
            brief: () => {
              setCid(null);
              setView("brief");
            },
            ask: () => {
              setCid(null);
              setView("ask");
            },
            project: () => {
              setProjectName("");
              setProjectDescription("");
              setModal("project");
            },
            connect: () => {
              const real = workspaces.find((w) => !w.id.startsWith("sample-"));
              if (wid.startsWith("sample-") && real) setWid(real.id);
              if (!real) setNotice("Create your own project first, then connect this computer to it.");
              else setModal("connect");
            },
            summaries: () => setModal("summaries"),
            invite: () => {
              const real = workspaces.find((w) => !w.id.startsWith("sample-"));
              if (!real) {
                setNotice("Create your own project first, then invite your teammate to it.");
                return;
              }
              if (wid !== real.id && wid.startsWith("sample-")) setWid(real.id);
              setView("people");
              setCid(null);
            },
          }}
        />
      )}
      {modal === "attach" && (
        <Dialog
          title="Add a conversation manually"
          wide
          onClose={() => {
            if (!busy) closeModal();
          }}
        >
          <p>
            {hosted
              ? "Most people never need this: Connect this computer shares chats automatically and keeps them updated. Use this only to import a one-off JSON export (for example from a tool CoTaste does not read)."
              : "Choose the actual conversation you want your project to consult. For automatic sharing from any computer, use Connect this computer."}
          </p>
          <div className="attach-tabs">
            {hosted ? (
              <button
                onClick={() => {
                  closeModal();
                  setModal("connect");
                }}
              >
                <Laptop size={15} />
                Connect this computer
              </button>
            ) : (
            <button
              className={attachmentMode === "local" ? "selected" : ""}
              onClick={() => {
                setAttachmentMode("local");
                setError("");
              }}
            >
              <Code2 size={15} />
              From this computer
            </button>
            )}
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
          {attachmentMode === "local" ? (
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
                    Share this conversation’s imported visible messages with the
                    people in this project, and watch this exact local
                    conversation for new messages.
                  </span>
                </label>
                <p>
                  Tools, images, attachments and hidden reasoning are excluded.
                  The original conversation remains unchanged.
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
                  with this project.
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
          {!preview && error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
      {modal === "model" && (
        <Dialog
          title="Choose how CoTaste answers"
          onClose={() => {
            if (!busy) closeModal();
          }}
        >
          <p>
            {settings.own_agent && (
              <strong>
                You don’t need this: your connected Claude Code already answers your questions with your Claude
                subscription. An API key here is only for teammates who have not connected a computer.{" "}
              </strong>
            )}
            The answering model consults shared messages when a teammate asks a
            question. It does not resume your original coding agent or modify
            its conversation.
          </p>
          <form onSubmit={saveModel}>
            <label>
              Answering provider
              <select
                value={modelProvider}
                onChange={(e) => {
                  setModelProvider(e.target.value);
                  setModelKey("");
                  setModelIDs([]);
                  setModelID("");
                }}
              >
                <option value="openai">OpenAI API</option>
                <option value="anthropic">Anthropic API</option>
              </select>
            </label>
            <label>
              Provider API key
              <input
                type="password"
                autoComplete="off"
                required
                value={modelKey}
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
                placeholder="e.g. CoTaste"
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
          onClose={() => {
            setSourceCitation(null);
            setSourceMessage(null);
          }}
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
              />
              <button
                className="secondary"
                onClick={() => {
                  setCid(sourceCitation.conversation_id);
                  setOffset(Math.floor((sourceCitation.ordinal - 1) / 40) * 40);
                  setView("conversations");
                  setSourceCitation(null);
                  setSourceMessage(null);
                }}
              >
                Open conversation
                <ExternalLink size={13} />
              </button>
            </>
          ) : (
            <p>Loading the source message…</p>
          )}
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
      {manage && (
        <Dialog
          title="Manage conversation sharing"
          onClose={() => setManage(null)}
        >
          <h3>{manage.title}</h3>
          <p>
            Pausing stops new imports while keeping the last shared messages
            available. Unsharing removes this conversation from new questions
            and source views. Your original conversation is unaffected.
          </p>
          {manage.source_kind === "local" && (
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
          <button
            className="text-button danger-text"
            disabled={busy}
            onClick={() => void changeSource("detached")}
          >
            Unshare from this project
          </button>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </Dialog>
      )}
      {memberTarget && (
        <Dialog
          title="Remove this person’s project access?"
          onClose={() => setMemberTarget(null)}
        >
          <p>
            {memberTarget.name} will no longer be able to read attached
            conversations or ask project questions. Previous project
            contributions remain stored.
          </p>
          <div className="dialog-actions">
            <button className="secondary" onClick={() => setMemberTarget(null)}>
              Cancel
            </button>
            <button
              className="danger"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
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
        </Dialog>
      )}
    </div>
  );
}
