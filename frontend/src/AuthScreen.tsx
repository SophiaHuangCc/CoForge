import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, Layers, ShieldCheck, UserPlus } from "lucide-react";
import { api, json, person, setToken } from "./api";
import { Avatar } from "./components";
import type { Person } from "./types";

type AuthConfig = { mode: "local" | "hosted"; demo: boolean; signup: boolean; google?: string | null };

/** Google's own sign-in button. It hands back a signed token, which the server checks with Google. */
function GoogleButton({ clientId, onCredential }: { clientId: string; onCredential: (credential: string) => void }) {
  const holder = useRef<HTMLDivElement>(null);
  const handler = useRef(onCredential);
  handler.current = onCredential;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const show = () => {
      const google = (window as any).google;
      if (cancelled || !holder.current || !google?.accounts?.id) return;
      google.accounts.id.initialize({
        client_id: clientId,
        callback: (response: { credential?: string }) => response.credential && handler.current(response.credential),
      });
      google.accounts.id.renderButton(holder.current, {
        theme: "outline",
        size: "large",
        text: "continue_with",
        shape: "pill",
        width: Math.min(400, holder.current.clientWidth || 320),
      });
    };
    if ((window as any).google?.accounts?.id) show();
    else {
      const src = "https://accounts.google.com/gsi/client";
      let script = document.querySelector<HTMLScriptElement>(`script[src="${src}"]`);
      if (!script) {
        script = document.createElement("script");
        script.src = src;
        script.async = true;
        document.head.appendChild(script);
      }
      script.addEventListener("load", show);
      script.addEventListener("error", () => !cancelled && setFailed(true));
    }
    return () => {
      cancelled = true;
    };
  }, [clientId]);
  return (
    <div className="google-option">
      <div ref={holder} aria-label="Continue with Google" />
      {failed && <p className="subtle">Google sign-in could not load. Check your connection, or use email below.</p>}
    </div>
  );
}
type Invite = { workspace_name: string; invited_by: string };

export function inviteCode() {
  return new URLSearchParams(window.location.search).get("join");
}

export default function AuthScreen({ onSignedIn }: { onSignedIn: (p: Person) => void }) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [invite, setInvite] = useState<Invite | null>(null);
  const [tab, setTab] = useState<"signin" | "signup">(inviteCode() ? "signup" : "signin");
  const [name, setName] = useState(""),
    [email, setEmail] = useState(""),
    [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");

  useEffect(() => {
    void api<AuthConfig>("/auth/config")
      .then(setConfig)
      .catch(() => setConfig({ mode: "local", demo: true, signup: true }));
    const code = inviteCode();
    if (code)
      void api<Invite>(`/invites/${encodeURIComponent(code)}`)
        .then(setInvite)
        .catch((e) => setError(e instanceof Error ? e.message : "Invite not found"));
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const data = await api<{ token: string; user: { id: string; name: string } }>(
        tab === "signup" ? "/auth/signup" : "/auth/login",
        json("POST", tab === "signup" ? { name, email, password } : { email, password }),
      );
      setToken(data.token);
      onSignedIn({ id: data.user.id, name: data.user.name });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in");
    } finally {
      setBusy(false);
    }
  }
  async function google(credential: string) {
    setBusy(true);
    setError("");
    try {
      const data = await api<{ token: string; user: { id: string; name: string } }>(
        "/auth/google",
        json("POST", { credential }),
      );
      setToken(data.token);
      onSignedIn({ id: data.user.id, name: data.user.name });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in with Google");
    } finally {
      setBusy(false);
    }
  }
  async function guest() {
    setBusy(true);
    setError("");
    try {
      const data = await api<{ token: string; user: { id: string; name: string } }>("/auth/guest", json("POST", {}));
      setToken(data.token);
      onSignedIn({ id: data.user.id, name: data.user.name });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not continue as a guest");
    } finally {
      setBusy(false);
    }
  }
  async function demo(id: string) {
    setBusy(true);
    setError("");
    try {
      const data = await api<{ user_id: string; name: string; token: string }>(
        "/auth/demo-session",
        json("POST", { user_id: id }),
      );
      setToken(data.token);
      onSignedIn({ id: data.user_id, name: data.name });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not continue");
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
          Co<span>Taste</span>
        </div>
        {invite ? (
          <div className="invite-banner">
            <UserPlus size={18} />
            <span>
              <strong>{invite.invited_by}</strong> invited you to{" "}
              <strong>{invite.workspace_name}</strong>. Create an account or sign in to join.
            </span>
          </div>
        ) : (
          <div className="eyebrow">SKIP THE SYNC MEETING</div>
        )}
        <h1>
          See what your teammates
          <br />
          and their agents decided.
        </h1>
        <p>
          CoTaste collects the Codex and Claude Code chats your team chooses to share, and
          summarizes the design decisions and the reasons behind them, plus code changes and handoffs, with links back
          to the exact message.
        </p>
        {config?.google && (
          <>
            <GoogleButton clientId={config.google} onCredential={(credential) => void google(credential)} />
            <div className="auth-or">or use email</div>
          </>
        )}
        <div className="auth-tabs" role="tablist">
          <button role="tab" aria-selected={tab === "signin"} onClick={() => setTab("signin")}>
            Sign in
          </button>
          {config?.signup !== false && (
            <button role="tab" aria-selected={tab === "signup"} onClick={() => setTab("signup")}>
              Create account
            </button>
          )}
        </div>
        <form className="auth-form" onSubmit={submit}>
          {tab === "signup" && (
            <label>
              Your name
              <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} autoComplete="name" />
            </label>
          )}
          <label>
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={tab === "signup" ? 8 : 1}
              autoComplete={tab === "signup" ? "new-password" : "current-password"}
            />
          </label>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
          <button className="primary" disabled={busy}>
            {tab === "signup" ? "Create account" : "Sign in"}
            <ArrowRight size={15} />
          </button>
        </form>
        {config?.signup !== false && (
          <div className="guest-option">
            <button type="button" className="secondary" disabled={busy} onClick={() => void guest()}>
              <UserPlus size={15} />
              Continue as guest
            </button>
            <p className="subtle">
              No email needed. You start with an empty account; it cannot be reopened after you sign out.
            </p>
          </div>
        )}
        {config?.demo && (
          <div className="demo-notice">
            <ShieldCheck size={18} />
            <div>
              <strong>Local demo</strong>
              <p>This server runs on your computer. Try the two demo teammates without an account.</p>
              <div className="identity-options">
                {["sophia", "weiwei"].map((id) => (
                  <button key={id} disabled={busy} onClick={() => void demo(id)}>
                    <Avatar id={id} />
                    <span>Continue as {person(id)}</span>
                    <ArrowRight size={17} />
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
