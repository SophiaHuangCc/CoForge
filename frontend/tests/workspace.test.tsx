import React from "react";
import { beforeEach, afterEach, it, expect, vi } from "vitest";
import {
  render,
  screen,
  within,
  waitFor,
  cleanup,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App";
import { Dialog } from "../src/components";
let captured: any[],
  conversations: any[],
  questions: any[],
  configured: boolean,
  active: string,
  deny: boolean,
  authConfig: any,
  devices: any[],
  tourSteps: string[] = [],
  brief: any;
const base = {
  id: "c1",
  title: "Database planning",
  provider: "codex",
  owner_id: "sophia",
  external_id: "real-thread",
  source_kind: "local",
  state: "watching",
  message_count: 2,
  revision: 1,
  synced_at: "2026-11-03T10:00:00Z",
  checked_at: "2026-11-03T10:00:00Z",
};
const message = {
  id: "m1",
  role: "assistant",
  ordinal: 2,
  content: "We chose PostgreSQL for transactions.",
  content_hash: "hash",
  active: 1,
};
const citation = {
  source_id: "S1",
  conversation_id: "c1",
  message_id: "m1",
  title: base.title,
  role: "assistant",
  ordinal: 2,
  quote: message.content,
  content_hash: "hash",
  source_revision: 1,
};
beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  // The getting-started guide opens once for a new account; most tests start past it.
  for (const id of ["sophia", "weiwei"]) localStorage.setItem(`cotaste-tour-opened-${id}`, "1");
  window.history.replaceState(null, "", "/");
  authConfig = { mode: "local", demo: true, signup: true };
  devices = [];
  brief = {
    since: "2026-11-01T00:00:00Z",
    generated_at: "2026-11-03T10:00:00Z",
    last_seen_at: null,
    ai: true,
    me: "Sophia Huang",
    needs_you: [
      {
        conversation_id: "c1",
        title: "Database planning",
        owner_id: "weiwei",
        owner_name: "Weiwei Wu",
        at: "2026-11-03T10:00:00Z",
        text: "Choose the rice seasoning.",
        to: "Sophia",
        message: 2,
        message_id: "m1",
        quote: "We chose PostgreSQL",
      },
    ],
    people: [
      {
        user_id: "weiwei",
        name: "Weiwei Wu",
        conversations: [
          {
            conversation_id: "c1",
            title: "Database planning",
            owner_id: "weiwei",
            owner_name: "Weiwei Wu",
            at: "2026-11-03T10:00:00Z",
            provider: "codex",
            headline: "Chose PostgreSQL for transactional writes.",
            status: "done",
            summary_kind: "ai",
            decisions: 1,
            message_count: 2,
            changes: ["Added migrations"],
            project: "demo",
            updates: 1,
          },
        ],
        commits: [
          { sha: "abcdef1234", subject: "Add schema", author: "Weiwei Wu", committed_at: "2026-11-03T09:00:00Z", files: [], branch: "main" },
        ],
        files: ["db/schema.sql"],
      },
    ],
    decisions: [
      {
        conversation_id: "c1",
        title: "Database planning",
        owner_id: "weiwei",
        owner_name: "Weiwei Wu",
        at: "2026-11-03T10:00:00Z",
        text: "Use PostgreSQL.",
        topic: "Database",
        why: "Writes must be transactional.",
        decided_by: "agreed",
        message: 2,
        message_id: "m1",
        quote: "We chose PostgreSQL",
      },
    ],
    open_questions: [],
    counts: { conversations: 1, commits: 1, decisions: 1, people: 1 },
  };
  captured = [];
  tourSteps = [];
  conversations = [{ ...base }];
  questions = [];
  configured = false;
  active = "sophia";
  deny = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: any, init: any = {}) => {
      const path = String(input).replace("/api", ""),
        method = init.method || "GET",
        data = init.body ? JSON.parse(init.body) : {};
      captured.push({ path, method, data });
      let result: any;
      if (path === "/auth/config") result = authConfig;
      else if (path === "/auth/google") {
        active = "u_google";
        result = { token: "google-token", user: { id: "u_google", name: "Google Person", email: "g@example.com" } };
      }       else if (path === "/auth/guest") {
        active = "u_guest";
        result = { token: "guest-token", user: { id: "u_guest", name: "Guest 1234", guest: true } };
      } else if (path === "/me/tour") {
        if (method === "POST") tourSteps = [...new Set([...tourSteps, data.step])];
        result = { steps: tourSteps };
      } else if (path === "/auth/signup" || path === "/auth/login") {
        active = "u_new";
        result = { token: "account-token", user: { id: "u_new", name: data.name || "New Person", email: data.email } };
      } else if (path.startsWith("/workspaces/w1/brief")) {
        if (method === "POST") brief = { ...brief, needs_you: [], people: [], decisions: [], counts: { conversations: 0, commits: 0, decisions: 0, people: 0 } };
        result = brief;
      } else if (path.endsWith("/devices/pair"))
        result = {
          code: "cfp_code",
          command: "curl -fsSL 'http://localhost/api/connect/cfp_code' | python3 -",
          expires_at: "2026-11-03T10:30:00Z",
        };
      else if (path.endsWith("/devices")) result = devices;
      else if (path.endsWith("/invites")) result = { code: "invite123" };
      else if (path.endsWith("/timeline"))
        result = {
          title: "Database planning",
          message_count: 2,
          last_seen_at: null,
          entries: [
            { at: "2026-11-03T10:00:00Z", from_message: 1, to_message: 2, update: "Weiwei settled on PostgreSQL.", headline: "", status: "done", decisions: [], model: "m" },
          ],
        };
      else if (path.endsWith("/summary"))
        result = {
          current_revision: 1,
          files_touched: ["db/schema.sql"],
          summary: {
            kind: "ai",
            revision: 1,
            model: "claude-opus-5-5",
            error: null,
            generated_at: "2026-11-03T10:00:00Z",
            headline: "Chose PostgreSQL for transactional writes.",
            status: "done",
            decisions: [{ text: "Use PostgreSQL.", decided_by: "agreed", message: 2, message_id: "m1", quote: "We chose PostgreSQL" }],
            changes: [],
            open_questions: [],
            handoffs: [],
            next_steps: [],
            coverage: { messages: 2, omitted: 0 },
          },
        };
      else if (path === "/auth/demo-session") {
        active = data.user_id;
        result = {
          user_id: active,
          name: active === "sophia" ? "Sophia Huang" : "Weiwei Wu",
          token: active + "-token",
        };
      } else if (path === "/workspaces")
        result = [{ id: "w1", name: "Test project" }];
      else if (path.endsWith("/members"))
        result = [
          { user_id: "sophia", name: "Sophia Huang", role: "owner" },
          { user_id: "weiwei", name: "Weiwei Wu", role: "member" },
        ];
      else if (path.endsWith("/answering/models"))
        result = {
          models: data.provider === "openai" ? ["gpt-test"] : ["claude-test"],
        };
      else if (path.endsWith("/answering")) {
        if (method === "PUT") configured = true;
        result = { configured, provider: "openai", model: "gpt-test" };
      } else if (
        path.includes("/local-conversations/") &&
        path.includes("/preview")
      )
        result = {
          source: {
            id: "source1",
            title: "Existing coding conversation",
            provider: "codex",
            external_id: "real-thread",
          },
          message_count: 2,
          messages: [
            { ...message, content: "Preview only: choose PostgreSQL." },
          ],
          offset: 0,
          has_more: false,
          redaction: "Common credentials are redacted.",
        };
      else if (path.includes("/local-conversations?"))
        result = {
          items: [
            {
              id: "source1",
              title: "Existing coding conversation",
              provider: "codex",
              external_id: "real-thread",
              project: "demo",
            },
          ],
        };
      else if (path.endsWith("/conversations/attach")) {
        if (deny)
          return {
            ok: false,
            json: async () => ({ detail: "Source is no longer available" }),
          };
        result = { ...base, id: "c2", title: data.title };
        conversations.push(result);
      } else if (path.endsWith("/conversations")) result = conversations;
      else if (path.endsWith("/questions")) {
        if (method === "POST") {
          result = {
            id: "q" + (questions.length + 1),
            user_id: active,
            question: data.question,
            answer: "The assistant chose PostgreSQL. [S1]",
            citations: [citation],
            scope: ["c1"],
            provider: "openai",
            model: "gpt-test",
            coverage: "Used 1 excerpt; context may be incomplete.",
            created_at: "2026-11-03T10:00:00Z",
          };
          questions.unshift(result);
        } else result = questions;
      } else if (path.includes("/messages/m1"))
        result = { conversation: base, message };
      else if (path.startsWith("/conversations/c1") && method === "PATCH") {
        conversations = conversations.filter((c) => c.id !== "c1");
        questions = [];
        result = { ...base, state: data.state };
      } else if (path.startsWith("/conversations/"))
        result = {
          ...conversations.find((c) => path.includes(c.id)),
          messages: [message],
          offset: 0,
          has_more: false,
        };
      else throw new Error("Unhandled " + method + " " + path);
      return { ok: true, json: async () => result };
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
async function enter() {
  const user = userEvent.setup();
  render(<App />);
  await user.click(
    await screen.findByRole("button", { name: "Continue as Sophia Huang" }),
  );
  await screen.findByText("What changed while you were away.");
  await user.click(screen.getByRole("button", { name: "Conversations" }));
  await screen.findByRole("button", { name: "Database planning" });
  return user;
}
it("shows attached conversations and removes the credential-publishing setup", async () => {
  await enter();
  expect(screen.queryByRole("button", { name: "Connect an agent" })).toBeNull();
  expect(screen.getByText("Watching local updates")).toBeTruthy();
  expect(localStorage.getItem("context-token")).toBe("sophia-token");
});
it("requires selecting, previewing and consenting before attaching the exact thread", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Add one manually" }));
  const d = screen.getByRole("dialog");
  await u.click(
    await within(d).findByRole("button", {
      name: /Existing coding conversation/,
    }),
  );
  expect(
    await within(d).findByText("Preview only: choose PostgreSQL."),
  ).toBeTruthy();
  const attach = within(d).getByRole("button", { name: "Attach to project" });
  expect((attach as HTMLButtonElement).disabled).toBe(true);
  expect(captured.some((c) => c.path.endsWith("/conversations/attach"))).toBe(
    false,
  );
  await u.click(within(d).getByRole("checkbox"));
  await u.click(attach);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(
    captured.find((c) => c.path.endsWith("/conversations/attach")).data,
  ).toEqual({
    source_id: "source1",
    title: "Existing coding conversation",
    share_with_project: true,
  });
});
it("retains a failed attachment preview and displays the server error", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Add one manually" }));
  const d = screen.getByRole("dialog");
  await u.click(
    await within(d).findByRole("button", {
      name: /Existing coding conversation/,
    }),
  );
  await within(d).findByRole("checkbox");
  await u.click(within(d).getByRole("checkbox"));
  deny = true;
  await u.click(within(d).getByRole("button", { name: "Attach to project" }));
  expect(
    await within(d).findByText("Source is no longer available"),
  ).toBeTruthy();
  expect(screen.getByRole("dialog")).toBeTruthy();
});
it("fills in the example question when Tab is pressed in the empty box", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Ask CoTaste" }));
  const box = screen.getByLabelText(
    "What would you like to understand?",
  ) as HTMLTextAreaElement;
  await u.click(box);
  await u.tab();
  expect(box.value).toBe(box.placeholder);
  expect(document.activeElement).toBe(box);
  await u.tab();
  expect(document.activeElement).not.toBe(box);
  expect(box.value).toBe(box.placeholder);
});
it("requires a configured model and supports private setup for both providers", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Ask CoTaste" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  expect(
    (
      screen
        .getAllByRole("button", { name: "Ask CoTaste" })
        .find((e) => e.className === "primary") as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  await u.click(screen.getByRole("button", { name: "Configure model" }));
  const d = screen.getByRole("dialog");
  await u.type(
    within(d).getByLabelText("Provider API key"),
    "private-test-key",
  );
  expect(
    (within(d).getByLabelText("Provider API key") as HTMLInputElement).type,
  ).toBe("password");
  await u.selectOptions(
    within(d).getByLabelText("Answering provider"),
    "anthropic",
  );
  expect(
    (within(d).getByLabelText("Provider API key") as HTMLInputElement).value,
  ).toBe("");
  await u.type(
    within(d).getByLabelText("Provider API key"),
    "another-private-key",
  );
  await u.click(
    within(d).getByRole("button", { name: "Check key and load models" }),
  );
  await within(d).findByRole("option", { name: "claude-test" });
  await u.click(
    within(d).getByRole("button", { name: "Save answering model" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(captured.find((c) => c.method === "PUT").data.provider).toBe(
    "anthropic",
  );
  expect(sessionStorage.getItem("private-test-key")).toBeNull();
  expect(screen.queryByDisplayValue("another-private-key")).toBeNull();
});
it("answers a teammate question here, opens evidence, and supports followups", async () => {
  configured = true;
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Ask CoTaste" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  await u.click(
    screen
      .getAllByRole("button", { name: "Ask CoTaste" })
      .find((e) => e.className === "primary")!,
  );
  expect(
    await screen.findByText("The assistant chose PostgreSQL. [S1]"),
  ).toBeTruthy();
  await u.click(screen.getByRole("button", { name: /S1 Database planning/ }));
  const d = screen.getByRole("dialog");
  expect(
    await within(d).findByText(message.content, { selector: ".markdown p" }),
  ).toBeTruthy();
  await u.keyboard("{Escape}");
  await u.click(screen.getByRole("button", { name: "Ask a follow-up" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "What remains unresolved?",
  );
  await u.click(
    screen
      .getAllByRole("button", { name: "Ask CoTaste" })
      .find((e) => e.className === "primary")!,
  );
  await waitFor(() => expect(questions.length).toBe(2));
  expect(
    captured.filter(
      (c) => c.method === "POST" && c.path.endsWith("/questions"),
    )[1].data.previous_question_id,
  ).toBe("q1");
});
it("unshares a conversation without modifying its original thread", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Database planning" }));
  await u.click(await screen.findByRole("button", { name: "Manage sharing" }));
  await u.click(
    screen.getByRole("button", { name: "Unshare from this project" }),
  );
  await waitFor(() => expect(conversations.length).toBe(0));
  expect(captured.find((c) => c.method === "PATCH").data).toEqual({
    state: "detached",
  });
  expect(captured.some((c) => c.method === "DELETE")).toBe(false);
});
it("switches local identities and removes owner-only model settings", async () => {
  const u = await enter();
  await u.selectOptions(screen.getByLabelText("LOCAL DEMO IDENTITY"), "weiwei");
  await waitFor(() =>
    expect(localStorage.getItem("context-token")).toBe("weiwei-token"),
  );
  await screen.findByRole("button", { name: "Database planning" });
  expect(screen.queryByRole("button", { name: "Answering model" })).toBeNull();
});
it("renders source markup as text", async () => {
  message.content = '<img src=x onerror="alert(1)">';
  try {
    const u = await enter();
    await u.click(screen.getByRole("button", { name: "Database planning" }));
    expect(await screen.findByText(message.content)).toBeTruthy();
    expect(document.querySelector("img[onerror]")).toBeNull();
  } finally {
    message.content = "We chose PostgreSQL for transactions.";
  }
});
it("keeps dialog typing focused and supports Escape", async () => {
  const u = userEvent.setup(),
    close = vi.fn();
  function Test() {
    const [v, setV] = React.useState("");
    return (
      <Dialog title="Test" onClose={close}>
        <label>
          Value
          <input value={v} onChange={(e) => setV(e.target.value)} />
        </label>
      </Dialog>
    );
  }
  render(<Test />);
  const input = screen.getByLabelText("Value");
  await u.type(input, "continuous typing");
  expect(document.activeElement).toBe(input);
  await u.keyboard("{Escape}");
  expect(close).toHaveBeenCalledOnce();
});

it("reuses the request ID when retrying the same failed question", async () => {
  configured = true;
  const u = await enter();
  const original = vi.mocked(fetch).getMockImplementation()!;
  let attempts = 0;
  const requestIDs: string[] = [];
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    if (String(input).endsWith("/questions") && init?.method === "POST") {
      requestIDs.push(JSON.parse(String(init.body)).request_id);
      if (++attempts === 1)
        return {
          ok: false,
          json: async () => ({ detail: "Provider timed out" }),
        } as Response;
    }
    return original(input, init);
  });
  await u.click(screen.getByRole("button", { name: "Ask CoTaste" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  const submit = () =>
    screen
      .getAllByRole("button", { name: "Ask CoTaste" })
      .find((e) => e.className === "primary")!;
  await u.click(submit());
  await screen.findByText("Provider timed out");
  await u.click(submit());
  await screen.findByText("The assistant chose PostgreSQL. [S1]");
  expect(requestIDs.length).toBe(2);
  expect(requestIDs[0]).toBe(requestIDs[1]);
});

it("opens on the Team brief with handoffs, decisions and source links", async () => {
  const u = userEvent.setup();
  render(<App />);
  await u.click(await screen.findByRole("button", { name: "Continue as Sophia Huang" }));
  expect(await screen.findByText("Handed to you")).toBeTruthy();
  expect(screen.getByText("Choose the rice seasoning.")).toBeTruthy();
  // Decisions open first, grouped by topic, each with a plain reason.
  expect(screen.getByRole("tab", { name: /Decisions/ }).getAttribute("aria-selected")).toBe("true");
  expect(screen.getByText("Database")).toBeTruthy();
  expect(screen.getByText("Writes must be transactional.")).toBeTruthy();
  expect(screen.getByText("Agent proposed · developer agreed")).toBeTruthy();
  // The exact words open in place; opening the conversation is a separate choice.
  await u.click(screen.getByRole("button", { name: /Use PostgreSQL/ }));
  expect(screen.getByText("“We chose PostgreSQL”")).toBeTruthy();
  // Each conversation keeps a dated history of its summary updates.
  expect(screen.getByText("Last step done")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: /History · 1 update/ }));
  expect(await screen.findByText("Weiwei settled on PostgreSQL.")).toBeTruthy();
  expect(screen.getByText("New")).toBeTruthy();
  await u.click(screen.getByRole("tab", { name: /Active work/ }));
  expect(screen.getByText("Added migrations")).toBeTruthy();
  await u.click(screen.getByRole("tab", { name: /Code activity/ }));
  expect(screen.getByText("Add schema")).toBeTruthy();
  expect(screen.getByText("db/schema.sql")).toBeTruthy();
  await u.click(screen.getByRole("tab", { name: /Decisions/ }));
  await u.click(screen.getByRole("button", { name: /Open conversation at this message/ }));
  expect(await screen.findByText("Chose PostgreSQL for transactional writes.")).toBeTruthy();
  expect(screen.getByText("Developer agreed")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "Team brief" }));
  await u.click(await screen.findByRole("button", { name: "Mark caught up" }));
  expect(await screen.findByText("You’re caught up.")).toBeTruthy();
});
it("connects a computer with one command and notices when it checks in", async () => {
  const u = userEvent.setup();
  render(<App />);
  await u.click(await screen.findByRole("button", { name: "Continue as Sophia Huang" }));
  await u.click(await screen.findByRole("button", { name: "Connect this computer" }));
  const d = screen.getByRole("dialog");
  await u.click(within(d).getByRole("button", { name: "Get my connect command" }));
  expect(within(d).getByLabelText("Connect command").textContent).toBe(
    "curl -fsSL 'http://localhost/api/connect/cfp_code' | python3 - --summaries=claude",
  );
  // Summaries by the person's own Claude Code are opt-out.
  await u.click(within(d).getByRole("checkbox", { name: /write AI summaries/ }));
  expect(within(d).getByLabelText("Connect command").textContent).toBe(
    "curl -fsSL 'http://localhost/api/connect/cfp_code' | python3 -",
  );
  // Starting fresh keeps chats from before connecting private.
  await u.click(within(d).getByRole("checkbox", { name: /Start fresh/ }));
  expect(within(d).getByLabelText("Connect command").textContent).toBe(
    "curl -fsSL 'http://localhost/api/connect/cfp_code' | python3 - --new-only",
  );
  const pair = captured.find((c) => c.path.endsWith("/devices/pair"));
  expect(pair.data.api_base).toBe(window.location.origin + "/api");
  devices = [
    { id: "d1", user_id: "sophia", user_name: "Sophia Huang", name: "Sophia's MacBook", folder: "cotaste", created_at: "", last_seen_at: null, last_sync_at: null },
  ];
  expect(await within(d).findByText("Sophia's MacBook is connected.", {}, { timeout: 4000 })).toBeTruthy();
});
it("signs up with an account when demo identities are off and accepts an invite", async () => {
  authConfig = { mode: "hosted", demo: false, signup: true };
  window.history.replaceState(null, "", "/?join=invite123");
  const u = userEvent.setup();
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const path = String(input).replace("/api", "");
    if (path === "/invites/invite123") return { ok: true, json: async () => ({ workspace_name: "Test project", invited_by: "Weiwei Wu" }) } as Response;
    if (path === "/invites/invite123/accept") return { ok: true, json: async () => ({ workspace_id: "w1", workspace_name: "Test project" }) } as Response;
    return original(input, init);
  });
  render(<App />);
  expect(await screen.findByText(/invited you to/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Continue as Sophia Huang" })).toBeNull();
  await u.type(screen.getByLabelText("Your name"), "Sophia Huang");
  await u.type(screen.getByLabelText("Email"), "sophia@example.com");
  await u.type(screen.getByLabelText("Password"), "correct horse");
  await u.click(screen.getAllByRole("button", { name: "Create account" }).find((b) => b.className === "primary")!);
  expect(await screen.findByText(/You joined Test project/)).toBeTruthy();
  expect(localStorage.getItem("context-token")).toBe("account-token");
  expect(window.location.search).toBe("");
  expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
});
it("lets a guest in without an email and keeps guide progress with the account", async () => {
  authConfig = { mode: "hosted", demo: false, signup: true };
  const u = userEvent.setup();
  render(<App />);
  await u.click(await screen.findByRole("button", { name: "Continue as guest" }));
  expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
  expect(localStorage.getItem("context-token")).toBe("guest-token");
  expect(captured.some((c) => c.path === "/auth/guest" && c.method === "POST")).toBe(true);
  // Progress is read from the account, not only from this browser.
  expect(captured.some((c) => c.path === "/me/tour" && c.method === "GET")).toBe(true);
});
it("signs in with Google when the server offers it", async () => {
  authConfig = { mode: "hosted", demo: false, signup: true, google: "client-1.apps.googleusercontent.com" };
  let options: any;
  (window as any).google = {
    accounts: { id: { initialize: (o: any) => (options = o), renderButton: (el: HTMLElement) => (el.textContent = "Continue with Google") } },
  };
  try {
    render(<App />);
    expect(await screen.findByText("Continue with Google")).toBeTruthy();
    expect(options.client_id).toBe("client-1.apps.googleusercontent.com");
    options.callback({ credential: "signed-google-token" });
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(localStorage.getItem("context-token")).toBe("google-token");
    expect(captured.find((c) => c.path === "/auth/google").data).toEqual({ credential: "signed-google-token" });
  } finally {
    delete (window as any).google;
  }
});
it("hides Google sign-in when the server has not set it up", async () => {
  authConfig = { mode: "hosted", demo: false, signup: true };
  render(<App />);
  expect(await screen.findByRole("button", { name: "Continue as guest" })).toBeTruthy();
  expect(screen.queryByText("or use email")).toBeNull();
});
it("creates an invite link from People", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "People" }));
  await u.click(screen.getByRole("button", { name: "Create invite link" }));
  expect((await screen.findByLabelText("Invite link")).textContent).toBe(window.location.origin + "/?join=invite123");
});
it("formats code blocks in messages without rendering HTML", async () => {
  message.content = "Plan:\n- **Use** `pg`\n```\n<b>raw</b>\n```";
  try {
    const u = await enter();
    await u.click(screen.getByRole("button", { name: "Database planning" }));
    expect(await screen.findByText("<b>raw</b>")).toBeTruthy();
    expect(screen.getByText("Use").tagName).toBe("STRONG");
    expect(document.querySelector(".markdown b")).toBeNull();
  } finally {
    message.content = "We chose PostgreSQL for transactions.";
  }
});

it("walks a new person through the getting-started guide", async () => {
  localStorage.removeItem("cotaste-tour-opened-sophia");
  const u = userEvent.setup();
  render(<App />);
  await u.click(await screen.findByRole("button", { name: "Continue as Sophia Huang" }));
  const guide = await screen.findByRole("dialog", { name: "Getting started with CoTaste" });
  expect(within(guide).getByText("Open the sample project")).toBeTruthy();
  expect(within(guide).getByText("Connect this computer")).toBeTruthy();
  await u.click(within(guide).getByRole("button", { name: /Open AI summaries/ }));
  const pay = await screen.findByRole("dialog", { name: "AI summaries: who pays?" });
  await u.type(within(pay).getByLabelText("Your Claude API key"), "sk-ant-mine");
  await u.click(within(pay).getByRole("button", { name: "Save" }));
  expect(localStorage.getItem("cotaste-anthropic-key")).toBe("sk-ant-mine");
  expect(within(pay).getByText("Saved in this browser.")).toBeTruthy();
  await u.click(within(pay).getByRole("button", { name: /close/i }));
  expect(screen.getByRole("button", { name: /Getting started/ }).textContent).toMatch(/[1-9] of 8 steps/);
});
