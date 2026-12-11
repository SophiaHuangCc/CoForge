import { useEffect, useRef, useState } from "react";
import { Copy } from "lucide-react";
import { api, json, serverAddress } from "./api";
import { Dialog } from "./components";
import type { Workspace } from "./types";

type Pairing = { code: string; expires_at: string };
type Prompt = { text: string; expires: number };

function allowsPairing(server: URL) {
  return server.protocol === "https:" ||
    (server.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(server.hostname));
}

function setupPrompt(server: string, workspace: string, account: string, code: string, sharing: boolean) {
  const args = ["--server", server, "--project", ".", "--workspace", workspace, "--account", account];
  if (sharing) args.push("--enable-sharing");
  return [
    sharing
      ? "Connect this assistant and its current project folder to CoForge. Install and start the background helper for my account so it keeps working after I close this chat. List this folder’s chat titles privately for me. Upload chat contents only when I select Connect this chat on the website, and keep a selected chat updated when I turn on auto-sync."
      : "Connect this assistant to my CoForge project from the current project directory for reading shared context.",
    `Download ${server}/api/agent/setup.py to a new, safely created temporary directory outside the project. Keep the download on this origin.`,
    `From the project directory, run python3 -I with the downloaded file followed by these separate arguments: ${JSON.stringify(args)}. Append --assistant codex for Codex or --assistant claude for Claude Code.`,
    ...(sharing ? ["The helper is CoForge's open-source client, and I am asking you to install it for my own account. Its code is public at https://github.com/SophiaHuangCc/CoForge/tree/main/coforge/clients if you want to read it first. Run the installer once as a single command; it pairs, downloads the helper and starts it."] : []),
    `Pass the following one-time pairing code as one line on the installer's standard input. Keep it out of arguments, files and shell history: ${code}`,
    `Verify the connected workspace ID is ${JSON.stringify(workspace)} for account ${JSON.stringify(account)}. ${sharing ? "Confirm the helper is running, then tell me to choose a chat on the CoForge website." : "List its readable chats. If MCP tools are not available in this chat yet, use the fallback command printed by the installer. Fetch full transcripts only when I ask for project context."}`,
  ].join("\n\n");
}

export function AgentPairing({ project, account, sharing = false, inline = false, onManage, onClose, onChoose, onCopied }: {
  project: Workspace; account: string; sharing?: boolean; inline?: boolean;
  onManage: () => void; onClose: () => void; onChoose?: () => void; onCopied?: () => void;
}) {
  const server = new URL(serverAddress());
  const allowed = allowsPairing(server);
  const [prompt, setPrompt] = useState<Prompt | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<"ready" | "copied" | "manual" | "expired">("ready");
  const [error, setError] = useState("");
  const copying = useRef(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  useEffect(() => {
    if (!prompt) return;
    const timer = window.setTimeout(() => { setPrompt(null); setStatus("expired"); }, Math.max(0, prompt.expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [prompt]);
  useEffect(() => {
    if (status === "manual") { field.current?.focus(); field.current?.select(); }
  }, [status]);

  async function copy(fresh: boolean) {
    if (!allowed || copying.current) return;
    copying.current = true;
    setBusy(true); setError("");
    try {
      const next = !fresh && prompt && prompt.expires > Date.now() ? Promise.resolve(prompt) :
        api<Pairing>(`/workspaces/${encodeURIComponent(project.id)}/agent-pairings`, sharing ? json("POST", { share_device: true }) : { method: "POST" }).then(pairing => {
          const expires = Date.parse(pairing.expires_at);
          if (!active.current) throw new Error("Dialog closed.");
          if (!pairing.code || !Number.isFinite(expires) || expires <= Date.now()) throw new Error("The pairing code expired. Copy a new prompt.");
          return { text: setupPrompt(server.origin, project.id, account, pairing.code, sharing), expires };
        });
      // Safari requires the clipboard call in the original click, even when its text is still loading.
      let copyingItem: Promise<boolean> | undefined;
      if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
        const blob = next.then(value => new Blob([value.text], { type: "text/plain" }));
        void blob.catch(() => {}); // Clipboard access can be denied before the browser reads the data.
        try {
          copyingItem = navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]).then(() => true, () => false);
        } catch { /* Fall back to writeText or manual copying. */ }
      }
      const value = await next;
      if (!active.current) return;
      setPrompt(value);
      let copied = false;
      if (copyingItem) copied = await copyingItem;
      else if (navigator.clipboard?.writeText) {
        try { await navigator.clipboard.writeText(value.text); copied = true; } catch { /* Show the selectable prompt below. */ }
      }
      if (active.current) {
        if (value.expires <= Date.now()) { setPrompt(null); setStatus("expired"); }
        else {
          setStatus(copied ? "copied" : "manual");
          if (copied) onCopied?.();
        }
      }
    } catch (err) {
      if (active.current) setError(err instanceof Error ? err.message : "Could not prepare the setup prompt.");
    } finally {
      copying.current = false;
      if (active.current) setBusy(false);
    }
  }

  const content = <>
    {inline && <h3>Connect this computer</h3>}
    {sharing ? <>
      <p>Open your project folder in Codex or Claude Code and paste this prompt. It starts a background helper for <strong>{project.name}</strong> on macOS or Linux with systemd.</p>
      <p className="cf-small">Only you can see this assistant’s chat titles from that folder. Your team gets a chat’s contents when you select it and click Connect this chat.</p>
    </> : <p>Open Codex or Claude Code in your project folder and paste the setup prompt to read shared context from <strong>{project.name}</strong>.</p>}
    <p className="cf-small">The prompt includes a single-use code that expires in 10 minutes.</p>
    {!allowed && <p className="cf-error" role="alert">Open CoForge over HTTPS or on localhost to connect an assistant.</p>}
    {error && <p className="cf-error" role="alert">{error}</p>}
    {status === "copied" && !busy && !error && <p role="status">{sharing ? "Copied. Paste the prompt into your assistant, then choose a chat here." : "Copied. Paste the prompt into your assistant, then ask “Download project context” when you need it."}</p>}
    {status === "expired" && <p role="status">This prompt expired. Copy a new one to connect.</p>}
    {status === "manual" && prompt && <label>Copy this setup prompt manually
      <textarea ref={field} readOnly value={prompt.text} rows={5} onFocus={event => event.currentTarget.select()} />
    </label>}
    <div className="cf-pairing-actions">
      <button className="primary" disabled={busy || !allowed} onClick={event => { if (event.detail < 2) void copy(status === "copied"); }}>
        <Copy size={15} />{busy ? "Preparing prompt…" : status === "copied" ? "Copy new setup prompt" : "Copy setup prompt"}
      </button>
      {status === "manual" && <button className="text-button" disabled={busy} onClick={event => { if (event.detail < 2) void copy(true); }}>Get a new code</button>}
      {onChoose && (status === "copied" || status === "manual") && <button className="secondary" onClick={onChoose}>Choose a chat</button>}
      <button className="text-button" onClick={onManage}>Manage connected devices</button>
    </div>
  </>;
  return inline ? content : <Dialog title={sharing ? "Connect this computer" : "Connect for reading only"} onClose={onClose}>{content}</Dialog>;
}
