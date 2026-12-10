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
  deny: boolean;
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
  captured = [];
  conversations = [{ ...base }];
  questions = [];
  configured = false;
  let provider = "openai", model = "gpt-test";
  const modelsByProvider: Record<string, string[]> = {
    openai: ["gpt-test"], anthropic: ["claude-test"], openrouter: ["synthetic/test-model"],
  };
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
      if (path === "/auth/config") result = { mode: "demo" };
      else if (path === "/auth/demo-session") {
        active = data.user_id;
        result = {
          user_id: active,
          name: active === "sophia" ? "Sophia Huang" : "Weiwei Wu",
          token: active + "-token",
        };
      } else if (path === "/workspaces")
        result = [{ id: "w1", name: "Test project" }];
      else if (path.endsWith("/connections")) result = [];
      else if (path.endsWith("/members"))
        result = [
          { user_id: "sophia", name: "Sophia Huang", role: "owner" },
          { user_id: "weiwei", name: "Weiwei Wu", role: "member" },
        ];
      else if (path.endsWith("/answering/models"))
        result = {
          models: modelsByProvider[data.provider] || [],
        };
      else if (path.endsWith("/answering")) {
        if (method === "PUT") {
          configured = true;
          provider = data.provider;
          model = data.model;
        }
        result = { configured, provider, model };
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
      else if (path.endsWith("/conversations/unshared")) result = [];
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
      else if (path.endsWith("/summary"))
        result = {
          ai: null,
          digest: {
            counts: { human: 1, assistant: 1, tool_calls: 0, tool_results: 0, events: 0 },
            requests: [],
            requests_total: 0,
            tools: [],
            files: [],
            files_total: 0,
            commands: [],
            commands_total: 0,
            errors: [],
            errors_total: 0,
          },
        };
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
  await screen.findByRole("button", { name: "Database planning" });
  return user;
}
it("shows attached conversations and removes the credential-publishing setup", async () => {
  await enter();
  expect(screen.queryByRole("button", { name: "Connect an agent" })).toBeNull();
  expect(screen.getByText("Watching local updates")).toBeTruthy();
  expect(sessionStorage.getItem("context-token")).toBe("sophia-token");
});
it("requires selecting, previewing and consenting before attaching the exact thread", async () => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Attach conversation" }));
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
  await u.click(screen.getByRole("button", { name: "Attach conversation" }));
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
it.each([
  ["anthropic", "Anthropic", "claude-test"],
  ["openrouter", "OpenRouter", "synthetic/test-model"],
])("sets up %s with a private key and displays the selected provider", async (provider, label, model) => {
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  expect(
    (
      screen
        .getAllByRole("button", { name: "Ask CoForge" })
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
    provider,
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
  await within(d).findByRole("option", { name: model });
  await u.click(
    within(d).getByRole("button", { name: "Save answering model" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(captured.find((c) => c.method === "PUT").data.provider).toBe(
    provider,
  );
  expect(sessionStorage.getItem("private-test-key")).toBeNull();
  expect(screen.queryByDisplayValue("another-private-key")).toBeNull();
  expect(await screen.findByText(`${label} · ${model}`)).toBeTruthy();
});
it("answers a teammate question here, opens evidence, and supports followups", async () => {
  configured = true;
  const u = await enter();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  await u.click(
    screen
      .getAllByRole("button", { name: "Ask CoForge" })
      .find((e) => e.className === "primary")!,
  );
  expect(
    await screen.findByText("The assistant chose PostgreSQL. [S1]"),
  ).toBeTruthy();
  await u.click(screen.getByRole("button", { name: /S1 Database planning/ }));
  const d = screen.getByRole("dialog");
  expect(
    await within(d).findByText(message.content, { selector: "pre" }),
  ).toBeTruthy();
  await u.keyboard("{Escape}");
  await u.click(screen.getByRole("button", { name: "Ask a follow-up" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "What remains unresolved?",
  );
  await u.click(
    screen
      .getAllByRole("button", { name: "Ask CoForge" })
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
    expect(sessionStorage.getItem("context-token")).toBe("weiwei-token"),
  );
  await screen.findByRole("button", { name: "Database planning" });
  expect(screen.queryByRole("button", { name: "Answering model" })).toBeNull();
});
it("renders source markup as text", async () => {
  message.content = '<img src=x onerror="alert(1)">';
  try {
    const u = await enter();
    await u.click(screen.getByRole("button", { name: "Database planning" }));
    await u.click(await screen.findByRole("tab", { name: /Full history/ }));
    expect(await screen.findByText(message.content)).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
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
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await u.type(
    screen.getByLabelText("What would you like to understand?"),
    "Why PostgreSQL?",
  );
  const submit = () =>
    screen
      .getAllByRole("button", { name: "Ask CoForge" })
      .find((e) => e.className === "primary")!;
  await u.click(submit());
  await screen.findByText("Provider timed out");
  await u.click(submit());
  await screen.findByText("The assistant chose PostgreSQL. [S1]");
  expect(requestIDs.length).toBe(2);
  expect(requestIDs[0]).toBe(requestIDs[1]);
});
