import { useState } from "react";
import { KeyRound, Laptop, Server } from "lucide-react";
import { PERSONAL_MODELS, personalKey, setPersonalKey } from "./api";
import { Dialog } from "./components";
import { markStep } from "./Tutorial";

/** Explains who pays for AI summaries and lets a person add their own key (stored only in this browser). */
export default function SummariesDialog({
  uid,
  serverModel,
  onClose,
  onConnect,
}: {
  uid: string;
  serverModel: string | null;
  onClose: () => void;
  onConnect: () => void;
}) {
  const saved = personalKey();
  const [key, setKey] = useState(saved.key),
    [model, setModel] = useState(saved.model),
    [done, setDone] = useState("");
  function save() {
    setPersonalKey(key.trim(), model);
    if (key.trim()) markStep(uid, "summaries");
    setDone(key.trim() ? "Saved in this browser." : "Removed from this browser.");
  }
  return (
    <Dialog title="AI summaries: who pays?" wide onClose={onClose}>
      <p className="dialog-lead">
        AI summaries turn each shared chat into decisions, code changes, open questions and handoffs, each quoting the
        exact message. A model writes them, so someone’s plan or key is used. Pick what fits your team; they can be
        combined.
      </p>
      <div className="pay-options">
        <section>
          <Laptop size={20} />
          <div>
            <strong>1 · Your own Claude Code writes summaries and answers your questions (recommended)</strong>
            <p>
              Your connected computer asks your Claude Code to summarize your chats after they go quiet for a minute or
              two, using your existing Claude subscription. No API key. Each person pays for their own chats. Turn it on
              when connecting (the box is checked by default), or on a computer that is already connected run:
            </p>
            <code className="block-code">python3 ~/.cotaste/cotaste.py summaries on --model=sonnet</code>
            <button className="text-button" onClick={onConnect}>
              Open Connect this computer
            </button>
          </div>
        </section>
        <section>
          <KeyRound size={20} />
          <div>
            <strong>2 · Your API key, only when you click</strong>
            <p>
              Paste a Claude API key from console.anthropic.com. It stays in this browser and is sent only with requests
              you make: <em>Refresh summary</em> on any chat, and questions in <em>Ask</em>. The server uses it once and
              never stores it. You pay only for what you click.
            </p>
            <div className="key-row">
              <input
                type="password"
                aria-label="Your Claude API key"
                placeholder="sk-ant-…"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                autoComplete="off"
              />
              <select aria-label="Model for your key" value={model} onChange={(e) => setModel(e.target.value)}>
                {PERSONAL_MODELS.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
              <button className="primary" onClick={save} disabled={!key.trim() && !saved.key}>
                {!key.trim() && saved.key ? "Remove" : "Save"}
              </button>
            </div>
            {done && <small className="subtle">{done}</small>}
          </div>
        </section>
        <section>
          <Server size={20} />
          <div>
            <strong>3 · One key for the whole server</strong>
            <p>
              Whoever runs the server can set <code>ANTHROPIC_API_KEY</code>; then every chat in every project is
              summarized automatically on that key (at most 60 an hour). Simple, but one person pays for everyone.{" "}
              {serverModel ? <strong>On for this project ({serverModel}).</strong> : "Off on this server."}
            </p>
          </div>
        </section>
      </div>
    </Dialog>
  );
}
