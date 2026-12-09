import { useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, Circle, GraduationCap } from "lucide-react";
import { api, personalKey } from "./api";
import { Dialog } from "./components";
import type { Device } from "./conversationTypes";

/** Steps a person has done, remembered per account in this browser. */
type Step = "sample" | "source" | "ask" | "project" | "connect" | "summaries" | "invite" | "caughtup";
const key = (uid: string) => `cotaste-tour-${uid}`;

export function markStep(uid: string, step: Step) {
  if (!uid) return;
  const done = new Set<string>(JSON.parse(localStorage.getItem(key(uid)) || "[]"));
  if (done.has(step)) return;
  done.add(step);
  localStorage.setItem(key(uid), JSON.stringify([...done]));
  window.dispatchEvent(new Event("cotaste-tour"));
}
function doneSteps(uid: string) {
  return new Set<string>(JSON.parse(localStorage.getItem(key(uid)) || "[]"));
}

export type TourActions = {
  sample: () => void;
  brief: () => void;
  ask: () => void;
  project: () => void;
  connect: () => void;
  summaries: () => void;
  invite: () => void;
};

const STEPS: { id: Step; part: string; title: string; why: string; action: keyof TourActions; button: string }[] = [
  {
    id: "sample",
    part: "Learn with sample data (5 minutes, just you)",
    title: "Open the sample project",
    why: "A project with two fictional teammates and their coding chats already summarized. Nothing you do there affects real work.",
    action: "sample",
    button: "Create the sample project",
  },
  {
    id: "source",
    part: "Learn with sample data (5 minutes, just you)",
    title: "Read the Team brief, then open a decision",
    why: "Decisions come first, grouped by topic, each with the reason and whether a human or only the agent made it. Open one to see the exact words; “History” under a recap shows every update of that conversation over time.",
    action: "brief",
    button: "Go to the Team brief",
  },
  {
    id: "ask",
    part: "Learn with sample data (5 minutes, just you)",
    title: "Ask CoTaste a question",
    why: "For example “Why did we pick magic links?”. The answer cites the messages it used. No API key needed once this computer is connected with your own Claude Code (step 5): it answers with your Claude subscription. Until then, Ask needs a key.",
    action: "ask",
    button: "Open Ask",
  },
  {
    id: "project",
    part: "Set up your real team",
    title: "Create your project",
    why: "One project per team or repo. Skip this if a teammate already invited you: you are in their project.",
    action: "project",
    button: "New project",
  },
  {
    id: "connect",
    part: "Set up your real team",
    title: "Connect this computer",
    why: "Copy one command and paste it in a terminal inside your repo folder. From then on, every Codex and Claude Code chat that works in that repo is shared, and new messages in the same chat keep syncing within seconds. Nothing to upload or re-attach. Chats started in a folder above the repo wait for your OK, since they may mix in other projects.",
    action: "connect",
    button: "Get my connect command",
  },
  {
    id: "summaries",
    part: "Set up your real team",
    title: "Choose how AI summaries are paid for",
    why: "Recommended: your own Claude Code summarizes your chats and answers your questions (your subscription, no API key). This step completes by itself once your computer is connected that way. Or keep a personal key in this browser.",
    action: "summaries",
    button: "Open AI summaries",
  },
  {
    id: "invite",
    part: "Set up your real team",
    title: "Invite your teammate",
    why: "Send the link. They create an account, join the project, and connect their own computer. To test alone, open the link in a private window and sign up as a second person.",
    action: "invite",
    button: "Create an invite link",
  },
  {
    id: "caughtup",
    part: "Every day",
    title: "Start your day with the Team brief, then Mark caught up",
    why: "Instead of a status meeting: read what changed since your last visit, act on what was handed to you, and mark it caught up so tomorrow only shows new work.",
    action: "brief",
    button: "Go to the Team brief",
  },
];

export function useTour(uid: string, wid: string, hasSample: boolean, hasProject: boolean) {
  const [tick, setTick] = useState(0);
  const [connected, setConnected] = useState(false);
  const [ownClaude, setOwnClaude] = useState(false);
  useEffect(() => {
    const update = () => setTick((t) => t + 1);
    window.addEventListener("cotaste-tour", update);
    return () => window.removeEventListener("cotaste-tour", update);
  }, []);
  useEffect(() => {
    if (!wid || wid.startsWith("sample-")) return;
    void api<Device[]>(`/workspaces/${wid}/devices`)
      .then((rows) => {
        setConnected(rows.some((d) => d.user_id === uid));
        setOwnClaude(rows.some((d) => d.user_id === uid && d.claude_code));
      })
      .catch(() => undefined);
  }, [wid, uid, tick]);
  const done = doneSteps(uid);
  if (hasSample) done.add("sample");
  if (hasProject) done.add("project");
  if (connected) done.add("connect");
  if (personalKey().key || ownClaude) done.add("summaries");
  return { done, count: STEPS.filter((s) => done.has(s.id)).length, total: STEPS.length };
}

export function TourCard({ count, total, onOpen }: { count: number; total: number; onOpen: () => void }) {
  return (
    <button className="tour-card" onClick={onOpen}>
      <GraduationCap size={18} />
      <span>
        <strong>Getting started</strong>
        <small>
          {count === total ? "All done. Open the guide any time." : `${count} of ${total} steps · walk through CoTaste`}
        </small>
      </span>
      <span className="tour-meter" aria-hidden>
        <span style={{ width: `${(100 * count) / total}%` }} />
      </span>
    </button>
  );
}

export default function TutorialDialog({
  done,
  actions,
  onClose,
}: {
  done: Set<string>;
  actions: TourActions;
  onClose: () => void;
}) {
  const parts = [...new Set(STEPS.map((s) => s.part))];
  const next = STEPS.find((s) => !done.has(s.id));
  return (
    <Dialog title="Getting started with CoTaste" wide onClose={onClose}>
      <p className="dialog-lead">
        CoTaste shares your team’s coding-agent chats and turns them into a daily brief, so you read a few lines instead of
        reviewing every diff or holding a status meeting. The loop: <strong>connect once</strong> →{" "}
        <strong>keep working with Codex or Claude Code as usual</strong> → <strong>teammates read the brief</strong>{" "}
        (and their agents can search it too).
      </p>
      {parts.map((part) => (
        <section className="tour-part" key={part}>
          <h3>{part}</h3>
          <ol>
            {STEPS.filter((s) => s.part === part).map((s) => {
              const finished = done.has(s.id);
              return (
                <li key={s.id} className={(finished ? "finished " : "") + (next?.id === s.id ? "next" : "")}>
                  {finished ? <CheckCircle2 size={18} className="tour-check" /> : <Circle size={18} />}
                  <div>
                    <strong>{s.title}</strong>
                    <p>{s.why}</p>
                  </div>
                  <button
                    className={next?.id === s.id ? "primary" : "secondary"}
                    onClick={() => {
                      onClose();
                      actions[s.action]();
                    }}
                  >
                    {s.button}
                    <ArrowRight size={14} />
                  </button>
                </li>
              );
            })}
          </ol>
        </section>
      ))}
      <p className="subtle tour-foot">
        Progress is saved in this browser. Reopen this guide from <em>Getting started</em> in the sidebar.
      </p>
    </Dialog>
  );
}
