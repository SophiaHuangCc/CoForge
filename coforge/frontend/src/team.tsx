import { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  Copy,
  Download,
  Laptop,
  Layers,
  Link2,
  Pause,
  Play,
  Plus,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { ago, api, isLocalAddress, json, person, serverAddress } from "./api";
import { Avatar, Dialog } from "./components";
import type { DeviceConnection } from "./conversationTypes";
import type { Person } from "./types";

function selectText(element: HTMLElement | null) {
  const selection = window.getSelection();
  if (!element || !selection) return;
  selection.removeAllRanges();
  const range = document.createRange();
  range.selectNodeContents(element);
  selection.addRange(range);
}

function CopyLine({ value, label }: { value: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const text = useRef<HTMLElement>(null);
  async function copy() {
    let copied = false;
    try {
      // Browsers offer the clipboard API only over HTTPS or on localhost, and a team may use plain HTTP.
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(value);
        copied = true;
      } else {
        selectText(text.current);
        copied = document.execCommand?.("copy") === true;
      }
    } catch {
      copied = false;
    }
    if (!copied) selectText(text.current);
    setState(copied ? "copied" : "failed");
    if (copied) setTimeout(() => setState("idle"), 1500);
  }
  return (
    <div className="copy-line">
      <code ref={text}>{value}</code>
      <button className="icon-button" aria-label={"Copy " + label} onClick={() => void copy()}>
        {state === "copied" ? <Check size={14} /> : <Copy size={14} />}
      </button>
      <span role="status" className="screen-reader-only">
        {state === "copied" ? `Copied ${label}` : ""}
      </span>
      {state === "failed" && (
        <small role="alert" className="error-text">
          This browser would not copy it. The text is selected, so copy it by hand.
        </small>
      )}
    </div>
  );
}

type Session = { user_id: string; name: string; token: string; workspace_id?: string | null };

export function AccountScreen({
  invite,
  error,
  setError,
  onSignedIn,
}: {
  invite: string;
  error: string;
  setError: (message: string) => void;
  onSignedIn: (person: Person, redeemedInvitation: boolean) => void;
}) {
  const [mode, setMode] = useState<"signin" | "create">(invite ? "create" : "signin");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const data =
        mode === "signin"
          ? await api<Session>("/auth/login", json("POST", { email, password }))
          : await api<Session>(
              "/auth/register",
              json("POST", {
                name,
                email,
                password,
                ...(invite ? { invite_code: invite } : { signup_code: code }),
              }),
            );
      sessionStorage.setItem("context-token", data.token);
      onSignedIn({ id: data.user_id, name: data.name }, mode === "create" && !!invite);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="login-screen">
      <div className="login-card">
        <div className="brand">
          <span className="brand-icon">
            <Layers size={24} />
          </span>
          Co<span>Forge</span>
        </div>
        <div className="eyebrow">YOUR CONVERSATIONS, SHARED UNDERSTANDING</div>
        <h1>{invite ? "You're invited to a project." : "Sign in to your team."}</h1>
        <p>
          Read what your teammates' Codex and Claude Code chats already worked out: a summary first, and
          the full history when you need it.
        </p>
        <form className="account-form" onSubmit={submit}>
          {mode === "create" && (
            <label>
              Your name
              <input required maxLength={80} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
            </label>
          )}
          <label>
            Email
            <input required type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>
            Password
            <input
              required
              type="password"
              minLength={mode === "create" ? 8 : 1}
              autoComplete={mode === "create" ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {mode === "create" && !invite && (
            <label>
              Server sign-up code
              <input required type="password" autoComplete="off" value={code} onChange={(e) => setCode(e.target.value)} />
              <small>Whoever runs this server has it. Teammates join with an invitation instead.</small>
            </label>
          )}
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
          <button className="primary" disabled={busy}>
            {busy ? "One moment…" : mode === "signin" ? "Sign in" : invite ? "Join the project" : "Create account"}
            <ArrowRight size={15} />
          </button>
        </form>
        <button
          className="text-button"
          onClick={() => {
            setMode(mode === "signin" ? "create" : "signin");
            setError("");
          }}
        >
          {mode === "signin" ? "Need an account?" : "Already have an account? Sign in"}
        </button>
      </div>
    </div>
  );
}

const defaultClient = "python3 ~/.coforge/coforge-client/coforge.py";

function AssistantCommands({ client = defaultClient }: { client?: string }) {
  if (client !== defaultClient) return <>
    <p>From your project folder, run this and follow the registration and skill-install commands for your assistant.</p>
    <CopyLine label="assistant setup command" value={`${client} mcp-setup`} />
    <p>Open that folder in your assistant and ask <strong>“Download project context”</strong>.</p>
  </>;
  return (
    <>
      <CopyLine label="Claude Code command" value={'claude mcp add coforge --scope user -- python3 "$HOME/.coforge/coforge-client/context_mcp.py"'} />
      <CopyLine label="Codex command" value={'codex mcp add coforge -- python3 "$HOME/.coforge/coforge-client/context_mcp.py"'} />
      <p className="muted-note">
        Have Codex only inside the ChatGPT app? Run <code>python3 ~/.coforge/coforge-client/coforge.py mcp-setup</code>{" "}
        instead. It prints the line with the app's path.
      </p>
      <p>In your project folder, install the skill for your assistant.</p>
      <CopyLine label="Claude Code skill command" value="python3 ~/.coforge/coforge-client/coforge.py install-skill claude --project ." />
      <CopyLine label="Codex skill command" value="python3 ~/.coforge/coforge-client/coforge.py install-skill codex --project ." />
      <p>Open that folder in your assistant and ask <strong>“Download project context”</strong>.</p>
    </>
  );
}

export function ConnectorSteps({ token, canShare = true, canRead = true, client = defaultClient }: {
  token?: string; canShare?: boolean; canRead?: boolean; client?: string;
}) {
  const address = serverAddress();
  const insecure = address.startsWith("http://") && !isLocalAddress() ? " --allow-insecure-http" : "";
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");
  async function download() {
    setDownloading(true);
    setError("");
    try {
      const response = await fetch("/api/client/download", {
        headers: { Authorization: "Bearer " + sessionStorage.getItem("context-token") },
      });
      if (!response.ok) throw new Error("Could not download the connector.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "coforge-client.zip";
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not download the connector.");
    } finally {
      setDownloading(false);
    }
  }
  return (
    <ol className="connector-steps">
      <li>
        <strong>Get the connector.</strong> {canShare ? <>It needs only Python, plus <code>zstd</code> for Codex chats idle for about a
        week, and it's the only part of CoForge that reads your chats.</> : "Download and unzip the Python client on the computer where you use your assistant."}
        <div>
          <button className="secondary" disabled={downloading} onClick={() => void download()}>
            <Download size={14} /> Download connector
          </button>
        </div>
        <CopyLine label="unzip command" value="unzip -o ~/Downloads/coforge-client.zip -d ~/.coforge" />
        {error && <p className="error-text">{error}</p>}
      </li>
      <li>
        <strong>Connect this computer.</strong> It asks for the credential, which never appears in your shell history.
        <CopyLine label="connect command" value={`${client} connect --server ${address}${insecure}`} />
        {token && (
          <>
            <small>Credential, shown only now:</small>
            <CopyLine label="credential" value={token} />
          </>
        )}
      </li>
      {canShare && (
        <>
          <li>
            <strong>Choose a chat and share it.</strong> You see a preview and confirm first. Nothing leaves your computer before that.
            <CopyLine label="list command" value={`${client} list`} />
            <CopyLine label="share command" value={`${client} share "Name of your chat"`} />
          </li>
          <li>
            <strong>Keep it updating.</strong> New messages reach your team while this runs.
            <CopyLine label="watch command" value={`${client} watch`} />
          </li>
        </>
      )}
      {canRead && (
        <li>
          <strong>Let your assistant read shared history</strong>{client === defaultClient && " (optional). Run the line for the one you use."}
          <AssistantCommands client={client} />
        </li>
      )}
    </ol>
  );
}

export function ComputersView({
  wid,
  meId,
  isOwner,
  connections,
  waiting,
  onChanged,
  manageOnly = false,
}: {
  wid: string;
  meId: string;
  isOwner: boolean;
  connections: DeviceConnection[];
  /** Not known yet, or not loaded. An empty list here doesn't mean there are none. */
  waiting: string;
  onChanged: () => void;
  manageOnly?: boolean;
}) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [sync, setSync] = useState(true);
  const [read, setRead] = useState(true);
  const [created, setCreated] = useState<DeviceConnection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Any credential that works has to be here, even one with no scope from the API, or nobody could find and revoke it.
  const devices = connections.filter((c) => c.state !== "revoked" && (c.can_share_selected_chats || c.can_capture || c.can_read_history || c.state === "active"));
  const canReadHere = devices.some((c) => c.owner_id === meId && c.state === "active" && c.can_read_history);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const row = await api<DeviceConnection>(
        `/workspaces/${wid}/connections`,
        json("POST", { name, provider: "CoForge connector", read_context: false, can_capture: sync, can_read_history: read }),
      );
      setCreated(row);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not connect this computer.");
    } finally {
      setBusy(false);
    }
  }
  async function change(id: string, state: string) {
    setError("");
    try {
      await api(`/connections/${id}`, json("PATCH", { state }));
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change this computer.");
    }
  }
  function close() {
    setAdding(false);
    setCreated(null);
    setName("");
    setError("");
  }
  return (
    <>
      <div className="heading">
        <div>
          {manageOnly ? <><h1>Connected devices</h1>
            {devices.some(device => device.can_share_selected_chats) && <p>Pausing or revoking a paired computer also pauses or revokes its assistant’s access to this project.</p>}
          </> : <>
            <div className="eyebrow">EACH TEAMMATE SHARES FROM THEIR OWN MACHINE</div>
            <h1>Connected computers.</h1>
            <p>
              A connector on each computer sends only the chats its owner picks to this shared project.
              Nobody can reach into anyone else's computer or files through CoForge.
            </p>
          </>}
        </div>
        {!manageOnly && <button
          className="primary"
          onClick={() => {
            setError("");
            setAdding(true);
          }}
        >
          <Plus size={16} />
          Connect a computer
        </button>}
      </div>
      {error && !adding && <div className="alert" role="alert">{error}</div>}
      {!devices.length && waiting ? (
        <div className="empty">{waiting}</div>
      ) : !devices.length ? (
        <div className="empty welcome">
          <Laptop size={32} />
          <h2>{manageOnly ? "No connected devices yet." : "No computers connected yet."}</h2>
          {!manageOnly && <p>Connect the computer where your Codex or Claude Code chats live, then pick one to share.</p>}
        </div>
      ) : (
        <div className="people-list">
          {devices.map((device) => {
            const mine = device.owner_id === meId;
            return (
              <article className="person-card" key={device.id}>
                <div className="row">
                  <Avatar id={device.owner_id} />
                  <div>
                    <h3>{device.name}</h3>
                    <p>
                      {person(device.owner_id)}
                      {mine ? " (you)" : ""} · last signal {ago(device.last_seen_at)}
                      {device.state === "paused" ? " · paused" : ""}
                    </p>
                    <small>
                      {[
                        device.can_capture ? "Shares chats" : "",
                        device.can_share_selected_chats ? "Shares chats you select" : "",
                        device.can_read_history ? "Reads shared history" : "",
                        device.read_context ? "Reads confirmed context" : "",
                      ]
                        .filter(Boolean)
                        .join(" · ") || "No access granted"}
                    </small>
                  </div>
                </div>
                {(mine || isOwner) && (
                  <div className="row">
                    {device.state === "paused" && !mine ? (
                      <small>Only {person(device.owner_id)} can resume it.</small>
                    ) : (
                      <button
                        className="text-button"
                        onClick={() => void change(device.id, device.state === "paused" ? "active" : "paused")}
                      >
                        {device.state === "paused" ? <Play size={13} /> : <Pause size={13} />}
                        {device.state === "paused" ? "Resume" : "Pause"}
                      </button>
                    )}
                    <button className="text-button danger-text" onClick={() => void change(device.id, "revoked")}>
                      <Trash2 size={13} /> Revoke
                    </button>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
      {!manageOnly && canReadHere && !adding && (
        <div className="invite-panel">
          <div>
            <strong>Let your assistant read shared history</strong>
            <p>On a computer that is already connected, run the line for the one you use. No new credential is needed.</p>
          </div>
          <AssistantCommands client={defaultClient} />
        </div>
      )}
      {adding && (
        <Dialog title={created ? `Set up ${created.name}` : "Connect a computer"} wide={!!created} onClose={close}>
          {!created ? (
            <form onSubmit={create}>
              <p>Name this computer so teammates can see where a chat is syncing from.</p>
              <label>
                Computer name
                <input
                  required
                  maxLength={80}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Weiwei's MacBook"
                />
              </label>
              <label className="check-label">
                <input type="checkbox" checked={sync} onChange={(e) => setSync(e.target.checked)} />
                <span>Can share chats I select on this computer</span>
              </label>
              <label className="check-label">
                <input type="checkbox" checked={read} onChange={(e) => setRead(e.target.checked)} />
                <span>Lets my assistant on this computer read the project's shared history</span>
              </label>
              {error && <p className="error-text" role="alert">{error}</p>}
              <button className="primary" disabled={busy || !name.trim() || (!sync && !read)}>
                Create credential
              </button>
            </form>
          ) : (
            <>
              <div className="model-privacy">
                <ShieldCheck size={17} />
                <p>
                  Keep this credential private. It works only for this project and can be revoked here any time. It
                  can't change people or settings.
                </p>
              </div>
              <ConnectorSteps token={created.token} canShare={created.can_capture} canRead={created.can_read_history} client={defaultClient} />
              <button className="primary" onClick={close}>
                Done
              </button>
            </>
          )}
        </Dialog>
      )}
    </>
  );
}

export function InvitePanel({ wid }: { wid: string }) {
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setLink(""), [wid]);
  return (
    <div className="invite-panel">
      <div>
        <strong>Invite a teammate</strong>
        <p>Send each teammate their own link. It works once and expires in 7 days.</p>
        {isLocalAddress() && (
          <p role="note" className="error-text">
            This is your own computer's address, so a link made here won't open for a teammate on another computer. Open
            CoForge at the address your teammates use, then create the link.
          </p>
        )}
      </div>
      {link ? (
        <>
          <CopyLine label="invitation link" value={link} />
          <button className="text-button" onClick={() => setLink("")}>
            <Plus size={13} /> Create another link
          </button>
        </>
      ) : (
        <button
          className="secondary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              const invite = await api<{ link: string }>(`/workspaces/${wid}/invites`, { method: "POST" });
              setLink(window.location.origin + invite.link);
            } catch (e) {
              setError(e instanceof Error ? e.message : "Could not create an invitation.");
            } finally {
              setBusy(false);
            }
          }}
        >
          <Link2 size={15} /> Create invitation link
        </button>
      )}
      {error && <p className="error-text" role="alert">{error}</p>}
    </div>
  );
}
