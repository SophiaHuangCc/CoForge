import { useEffect, useState } from "react";
import { Check, Copy, Laptop, Loader2, ShieldCheck } from "lucide-react";
import { ago, api, json } from "./api";
import { Dialog } from "./components";
import type { Device } from "./conversationTypes";

type Pairing = { code: string; command: string; expires_at: string };

export default function ConnectDialog({
  wid,
  me,
  onClose,
  onConnected,
}: {
  wid: string;
  me: string;
  onClose: () => void;
  onConnected: () => void;
}) {
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [known, setKnown] = useState<Set<string> | null>(null);
  const [summarize, setSummarize] = useState(true);
  const [newOnly, setNewOnly] = useState(false);
  const command = pairing
    ? pairing.command + (summarize ? " --summaries=claude" : "") + (newOnly ? " --new-only" : "")
    : "";
  const [copied, setCopied] = useState(false),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const mine = devices.filter((d) => d.user_id === me);
  const fresh = known ? mine.find((d) => !known.has(d.id)) : undefined;

  async function loadDevices() {
    const rows = await api<Device[]>(`/workspaces/${wid}/devices`);
    setDevices(rows);
    return rows;
  }
  useEffect(() => {
    void loadDevices()
      .then((rows) => setKnown(new Set(rows.map((d) => d.id))))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load computers"));
  }, [wid]);
  // While the dialog is open after showing a command, watch the computer check in and share chats.
  useEffect(() => {
    if (!pairing) return;
    const timer = setInterval(() => void loadDevices().catch(() => undefined), 2000);
    return () => clearInterval(timer);
  }, [pairing]);
  useEffect(() => {
    if (fresh) onConnected();
  }, [fresh?.id]);

  async function generate() {
    setBusy(true);
    setError("");
    try {
      setPairing(
        await api<Pairing>(
          `/workspaces/${wid}/devices/pair`,
          json("POST", { api_base: window.location.origin + "/api" }),
        ),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create a connect command");
    } finally {
      setBusy(false);
    }
  }
  async function copy() {
    if (!pairing) return;
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Copy failed. Select the command and copy it manually.");
    }
  }
  async function disconnect(d: Device) {
    try {
      await api(`/devices/${d.id}`, { method: "DELETE" });
      await loadDevices();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not disconnect");
    }
  }

  return (
    <Dialog title="Connect this computer" wide onClose={onClose}>
      <p className="dialog-lead">
        Paste one command in the terminal, <strong>inside your project’s repo folder</strong>. One connection
        covers both Codex and Claude Code. From then on, every chat that works in that repo is shared
        automatically, and new messages in the same chat keep appearing here. Your coding agents can also read the
        team’s context.
      </p>
      {fresh ? (
        <div className="connect-success" role="status">
          <Check size={20} />
          <div>
            <strong>{fresh.name} is connected.</strong>
            <p>
              {fresh.shared_conversations
                ? `${fresh.shared_conversations} chat(s) from `
                : "Watching "}
              <code>{fresh.folder}</code>
              {fresh.shared_conversations
                ? " shared. New messages keep syncing while you work."
                : ". No chats found there yet: open Codex or Claude Code in that folder (or ask it to work there) and they appear within seconds."}
            </p>
          </div>
        </div>
      ) : !pairing ? (
        <ol className="connect-steps">
          <li>Open a terminal and <code>cd</code> into the repo you’re working on.</li>
          <li>Paste the command. It needs Python 3 (already on macOS) and takes a few seconds.</li>
          <li>Keep working as usual. New chats and new messages sync every few seconds; nothing to re-attach.</li>
        </ol>
      ) : (
        <>
          <div className="command-box">
            <code aria-label="Connect command">{command}</code>
            <button className="secondary" onClick={() => void copy()}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="waiting">
            <Loader2 size={14} className="spin" /> Waiting for your computer… This command works once and expires in 30
            minutes.
          </p>
        </>
      )}
      {!fresh && (
        <label className="check-row">
          <input type="checkbox" checked={summarize} onChange={(e) => setSummarize(e.target.checked)} />
          <span>
            Let my own Claude Code write AI summaries of my chats (uses my Claude subscription, no API key; skipped if
            Claude Code isn’t installed). Change later with <code>python3 ~/.cotaste/cotaste.py summaries on|off</code>.
          </span>
        </label>
      )}
      {!fresh && (
        <label className="check-row">
          <input type="checkbox" checked={newOnly} onChange={(e) => setNewOnly(e.target.checked)} />
          <span>
            Start fresh: share only chats I start from now on. Without this, chats from the last 30 days that worked
            in this repo are shared too, whichever account you connect with.
          </span>
        </label>
      )}
      {!pairing && !fresh && (
        <button className="primary" disabled={busy} onClick={() => void generate()}>
          <Laptop size={15} />
          Get my connect command
        </button>
      )}
      <div className="coverage-note">
        <ShieldCheck size={16} />
        <span>
          Shared automatically: chats started in the repo folder. Chats started in a folder above it (like your course
          folder) that worked in the repo may also contain other projects, so they wait for your OK on the website
          first. From shared chats: what you and your agent wrote, paths of files the
          agent edited inside the repo, and recent commit messages. Not shared: tool output, hidden reasoning, chats
          that never worked in this repo. Common secrets are redacted.
          You can unshare any chat later. The command also adds read-only CoTaste tools to Claude Code and Codex, and
          starts a small background sync. Run <code>python3 ~/.cotaste/cotaste.py disconnect</code> to stop.
        </span>
      </div>
      {error && (
        <p role="alert" className="error-text">
          {error}
        </p>
      )}
      {devices.length > 0 && (
        <div className="device-list">
          <h3>Connected computers</h3>
          {devices.map((d) => (
            <div className="device-row" key={d.id}>
              <Laptop size={16} />
              <span>
                <strong>{d.name}</strong> · {d.user_name} · <code>{d.folder}</code>
              </span>
              <small className="device-meta">
                {d.shared_conversations ?? 0} chat{d.shared_conversations === 1 ? "" : "s"} · checked{" "}
                {ago(d.last_seen_at || d.last_sync_at)}
              </small>
              {d.user_id === me && (
                <button className="text-button danger-text" onClick={() => void disconnect(d)}>
                  Disconnect
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </Dialog>
  );
}
