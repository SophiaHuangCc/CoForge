import { useEffect, useRef, useState } from "react";
import { Copy } from "lucide-react";
import { api, serverAddress } from "./api";
import { Dialog } from "./components";
import type { Workspace } from "./types";

type Pairing = { code: string; expires_at: string };
type Prompt = { text: string; expires: number };
const title = "Connect Codex or Claude Code";

function allowsPairing(server: URL) {
  return server.protocol === "https:" ||
    (server.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(server.hostname));
}

function setupPrompt(server: string, workspace: string, account: string, code: string) {
  const args = ["--server", server, "--project", ".", "--workspace", workspace, "--account", account];
  return [
    "Connect this assistant to my CoForge project from the current project directory.",
    `Download ${server}/api/agent/setup.py to a new, safely created temporary directory outside the project. Keep the download on this origin.`,
    `From the project directory, run python3 -I with the downloaded file followed by these separate arguments: ${JSON.stringify(args)}. Append --assistant codex for Codex or --assistant claude for Claude Code.`,
    `Pass the following one-time pairing code as one line on the installer's standard input. Keep it out of arguments, files and shell history: ${code}`,
    `Verify the connected workspace ID is ${JSON.stringify(workspace)} for account ${JSON.stringify(account)} and list its readable chats. If MCP tools are not available in this chat yet, use the fallback command printed by the installer. Fetch full transcripts only when I ask for project context.`,
  ].join("\n\n");
}

export function AgentPairing({ project, account, onManage, onClose }: {
  project: Workspace; account: string; onManage: () => void; onClose: () => void;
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
        api<Pairing>(`/workspaces/${encodeURIComponent(project.id)}/agent-pairings`, { method: "POST" }).then(pairing => {
          const expires = Date.parse(pairing.expires_at);
          if (!active.current) throw new Error("Dialog closed.");
          if (!pairing.code || !Number.isFinite(expires) || expires <= Date.now()) throw new Error("The pairing code expired. Copy a new prompt.");
          return { text: setupPrompt(server.origin, project.id, account, pairing.code), expires };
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
        else setStatus(copied ? "copied" : "manual");
      }
    } catch (err) {
      if (active.current) setError(err instanceof Error ? err.message : "Could not prepare the setup prompt.");
    } finally {
      copying.current = false;
      if (active.current) setBusy(false);
    }
  }

  return <Dialog title={title} onClose={onClose}>
    <p>Open Codex or Claude Code in your project folder and paste the setup prompt to read shared context from <strong>{project.name}</strong>.</p>
    <p className="cf-small">The prompt includes a single-use code that expires in 10 minutes.</p>
    {!allowed && <p className="cf-error" role="alert">Open CoForge over HTTPS or on localhost to connect an assistant.</p>}
    {error && <p className="cf-error" role="alert">{error}</p>}
    {status === "copied" && !busy && !error && <p role="status">Copied. Paste the prompt into your assistant, then ask “Download project context” when you need it.</p>}
    {status === "expired" && <p role="status">This prompt expired. Copy a new one to connect.</p>}
    {status === "manual" && prompt && <label>Copy this setup prompt manually
      <textarea ref={field} readOnly value={prompt.text} rows={5} onFocus={event => event.currentTarget.select()} />
    </label>}
    <div className="cf-pairing-actions">
      <button className="primary" disabled={busy || !allowed} onClick={event => { if (event.detail < 2) void copy(status === "copied"); }}>
        <Copy size={15} />{busy ? "Preparing prompt…" : status === "copied" ? "Copy new setup prompt" : "Copy setup prompt"}
      </button>
      {status === "manual" && <button className="text-button" disabled={busy} onClick={event => { if (event.detail < 2) void copy(true); }}>Get a new code</button>}
      <button className="text-button" onClick={onManage}>Manage connected devices</button>
    </div>
  </Dialog>;
}
