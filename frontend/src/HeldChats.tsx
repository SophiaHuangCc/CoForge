import { useEffect, useState } from "react";
import { EyeOff, ShieldQuestion, Share2 } from "lucide-react";
import { ago, api, json } from "./api";

type Held = {
  provider: "codex" | "claude";
  external_id: string;
  title: string;
  message_count: number;
  device: string;
  folder: string;
  updated_at: string;
};

/**
 * Chats started in a folder above a connected repo may also hold other projects' work, so the
 * connector keeps them on the owner's computer until the owner chooses. Only the owner sees this.
 */
export default function HeldChats({ wid, onShared }: { wid: string; onShared?: () => void }) {
  const [rows, setRows] = useState<Held[]>([]),
    [error, setError] = useState("");
  async function load() {
    try {
      setRows(await api<Held[]>(`/workspaces/${wid}/held`));
    } catch {
      setRows([]);
    }
  }
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15000);
    return () => clearInterval(timer);
  }, [wid]);
  async function decide(h: Held, decision: "share" | "skip") {
    try {
      await api(
        `/workspaces/${wid}/held/decide`,
        json("POST", { provider: h.provider, external_id: h.external_id, decision }),
      );
      setRows((old) => old.filter((r) => r.external_id !== h.external_id));
      if (decision === "share") onShared?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save your choice");
    }
  }
  if (!rows.length) return null;
  return (
    <section className="brief-section held-chats" aria-label="Chats waiting for your OK">
      <h2>
        <ShieldQuestion size={17} /> {rows.length === 1 ? "1 chat is" : `${rows.length} chats are`} waiting for your OK
      </h2>
      <p className="held-lead">
        These were started in a folder above your repo, so they may also contain work from other projects or classes.
        They stay on your computer until you choose. Only you can see this list.
      </p>
      {rows.map((h) => (
        <article className="held-row" key={h.provider + h.external_id}>
          <div>
            <strong>{h.title}</strong>
            <small>
              {h.provider === "codex" ? "Codex" : "Claude Code"} · {h.message_count} messages · worked in{" "}
              <code>{h.folder}</code> · {h.device} · {ago(h.updated_at)}
            </small>
          </div>
          <button className="secondary" onClick={() => void decide(h, "skip")}>
            <EyeOff size={14} /> Don’t share
          </button>
          <button className="primary" onClick={() => void decide(h, "share")}>
            <Share2 size={14} /> Share with project
          </button>
        </article>
      ))}
      <small className="subtle">
        Tip: open Codex or Claude Code inside the repo folder itself and its chats are shared without asking.
      </small>
      {error && <p className="error-text">{error}</p>}
    </section>
  );
}
