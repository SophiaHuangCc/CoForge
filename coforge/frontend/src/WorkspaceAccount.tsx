import { useRef, useState, type FormEvent } from "react";
import { Layers } from "lucide-react";
import { api, json } from "./api";
import { invitationCode } from "./ProjectInvites";

export type AccountSession = { user_id: string; name: string; token: string; workspace_id?: string | null };

export function WorkspaceAccount({ email, setEmail, error, setError, onSignedIn }: {
  email: string; setEmail: (value: string) => void; error: string; setError: (value: string) => void;
  onSignedIn: (session: AccountSession, created: boolean, invitation: string) => void;
}) {
  const params = new URLSearchParams(window.location.search);
  const [creating, setCreating] = useState(() => !!params.get("invite") || params.get("signup") === "1");
  const [useServerCode, setUseServerCode] = useState(false);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [invitation, setInvitation] = useState(() => params.get("invite") || "");
  const [serverCode, setServerCode] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);

  function switchMode() {
    const url = new URL(window.location.href);
    if (creating) url.searchParams.delete("signup");
    else url.searchParams.set("signup", "1");
    window.history.replaceState(null, "", url);
    setCreating(!creating); setError(""); setPassword(""); setServerCode("");
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending.current) return;
    pending.current = true; setBusy(true); setError("");
    try {
      const credentials = { email: email.trim(), password };
      const session = creating
        ? await api<AccountSession>("/auth/register", json("POST", {
            ...credentials, name: name.trim(),
            ...(useServerCode ? { signup_code: serverCode.trim() } : { invite_code: invitationCode(invitation) }),
          }))
        : await api<AccountSession>("/auth/login", json("POST", credentials));
      onSignedIn(session, creating, useServerCode ? "" : invitation);
    } catch (err) {
      setError(err instanceof Error ? err.message : creating ? "Could not create your account." : "Could not sign in.");
    } finally {
      pending.current = false; setBusy(false);
    }
  }
  return <div className="cf-login"><div className="cf-login-card">
    <div className="cf-brand"><Layers size={25} aria-hidden="true" /><span>CoForge</span></div>
    <h1>{creating ? "Sign up" : "Sign in"}</h1>
    <form onSubmit={event => void submit(event)}>
      {creating && <label>Name<input required maxLength={80} autoComplete="name" value={name} onChange={event => setName(event.target.value)} /></label>}
      <label>Email<input required type="email" maxLength={200} autoComplete={creating ? "email" : "username"} value={email} onChange={event => setEmail(event.target.value)} /></label>
      <div className="cf-password-field">
        <label>Password<input required type="password" minLength={creating ? 8 : 1} maxLength={200} autoComplete={creating ? "new-password" : "current-password"}
          aria-describedby={creating ? "password-length" : undefined} value={password} onChange={event => setPassword(event.target.value)} /></label>
        {creating && <small id="password-length">At least 8 characters.</small>}
      </div>
      {creating && <div className="cf-signup-code">
        {useServerCode
          ? <label>Server sign-up code<input required type="password" maxLength={200} autoComplete="off" value={serverCode} onChange={event => setServerCode(event.target.value)} /></label>
          : <label>Invitation link or code<input required autoComplete="off" spellCheck={false} value={invitation} onChange={event => setInvitation(event.target.value)} /></label>}
        <button type="button" className="text-button" disabled={busy} onClick={() => { setUseServerCode(!useServerCode); setServerCode(""); setError(""); }}>
          {useServerCode ? "Use a project invitation" : "Use a server sign-up code"}
        </button>
      </div>}
      {error && <p className="cf-error" role="alert">{error}</p>}
      <button className="primary" disabled={busy || (creating && !name.trim())}>{creating ? busy ? "Creating account…" : "Create account" : busy ? "Signing in…" : "Sign in"}</button>
    </form>
    <button className="secondary cf-account-switch" disabled={busy} onClick={switchMode}>{creating ? "Sign in" : "Sign up"}</button>
  </div></div>;
}
