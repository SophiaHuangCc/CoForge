import { useEffect, useRef, useState } from "react";
import { api, isLocalAddress, json } from "./api";
import { Dialog } from "./components";
import type { Workspace } from "./types";

function useActive() {
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  return active;
}

export function InviteTeammate({ wid, onClose }: { wid: string; onClose: () => void }) {
  return <InviteDialog key={wid} wid={wid} onClose={onClose} />;
}

function InviteDialog({ wid, onClose }: { wid: string; onClose: () => void }) {
  const [link, setLink] = useState("");
  const [expires, setExpires] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const active = useActive();

  async function create() {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      const invite = await api<{ link: string; expires_at: string }>(`/workspaces/${wid}/invites`, { method: "POST" });
      if (!active.current) return;
      setLink(new URL(invite.link, window.location.origin).href);
      const date = new Date(invite.expires_at);
      setExpires(Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString(undefined, { month: "short", day: "numeric" }));
    } catch (e) {
      if (active.current) setError(e instanceof Error ? e.message : "Could not create an invitation.");
    } finally {
      pending.current = false;
      if (active.current) setBusy(false);
    }
  }

  async function copy() {
    setError("");
    setCopied(false);
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(link);
      else {
        input.current?.select();
        if (document.execCommand?.("copy") !== true) throw new Error("Copy unavailable");
      }
      if (active.current) setCopied(true);
    } catch {
      if (!active.current) return;
      input.current?.focus();
      input.current?.select();
      setError("Copy the selected link manually.");
    }
  }

  return <Dialog title="Invite teammate" onClose={() => { if (!pending.current) onClose(); }}>
    <div className="cf-model-form">
      {link ? <>
        <label>Invitation link<input ref={input} readOnly value={link} onFocus={e => e.currentTarget.select()} /></label>
        <p className="cf-small">One use.{expires ? ` Expires ${expires}.` : ""}</p>
        {isLocalAddress() && <p className="cf-small">This address works on this computer only.</p>}
        <button type="button" className="primary" onClick={() => void copy()}>Copy link</button>
        {copied && <p className="cf-small" role="status">Link copied.</p>}
      </> : <>
        <p className="cf-small">Create a link for one teammate to join this project.</p>
        <button type="button" className="primary" disabled={busy} onClick={() => void create()}>{busy ? "Creating…" : "Create invitation link"}</button>
      </>}
      {error && <p className="cf-error" role="alert">{error}</p>}
    </div>
  </Dialog>;
}

export function invitationCode(value: string) {
  const text = value.trim();
  if (/^[A-Za-z0-9_-]{8,200}$/.test(text)) return text;
  let url: URL;
  try { url = new URL(text, window.location.origin); }
  catch { throw new Error("Enter a valid invitation link or code."); }
  if (url.origin !== window.location.origin) throw new Error("This invitation is for another CoForge address. Open its link to join there.");
  const code = url.searchParams.get("invite") || "";
  if (!/^[A-Za-z0-9_-]{8,200}$/.test(code)) throw new Error("Enter a valid invitation link or code.");
  return code;
}

export function JoinProject({ initialCode = "", onJoined, onClose }: {
  initialCode?: string;
  onJoined: (workspace: Workspace) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState(initialCode);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const active = useActive();

  async function join(event: React.FormEvent) {
    event.preventDefault();
    if (pending.current) return;
    setError("");
    let code: string;
    try { code = invitationCode(value); }
    catch (e) { setError((e as Error).message); return; }
    pending.current = true;
    setBusy(true);
    try {
      const workspace = await api<Workspace>("/invites/accept", json("POST", { code }));
      if (active.current) onJoined(workspace);
    } catch (e) {
      if (active.current) setError(e instanceof Error ? e.message : "Could not join this project.");
    } finally {
      pending.current = false;
      if (active.current) setBusy(false);
    }
  }

  return <Dialog title="Join project" onClose={() => { if (!pending.current) onClose(); }}>
    <form className="cf-model-form" onSubmit={event => void join(event)}>
      <label>Invitation link or code<input required autoComplete="off" spellCheck={false} value={value} disabled={busy} onChange={event => setValue(event.target.value)} /></label>
      {error && <p className="cf-error" role="alert">{error}</p>}
      <button type="submit" className="primary" disabled={busy || !value.trim()}>{busy ? "Joining…" : "Join project"}</button>
    </form>
  </Dialog>;
}
