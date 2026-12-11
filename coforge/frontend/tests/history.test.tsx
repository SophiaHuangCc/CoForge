import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App";
import { Dialog } from "../src/components";
import { groupEvents, MessageCard, Rendered } from "../src/history";
import type { Message } from "../src/conversationTypes";
import { ConnectorSteps, InvitePanel } from "../src/team";

type Handler = (path: string, method: string, data: any) => any;
let captured: { path: string; method: string; data: any }[];
let conversations: any[];
let unshared: any[];
let events: any[];
let summary: any;
let connections: any[];
let settings: any;
let mode: string;
let override: Handler | null;

const row = {
  id: "c1",
  title: "Sync design",
  provider: "codex",
  owner_id: "u_weiwei",
  owner_name: "Weiwei Wu",
  external_id: "thread-1",
  source_kind: "connector",
  state: "watching",
  message_count: 2,
  event_count: 4,
  tool_count: 1,
  device_name: "Weiwei's MacBook",
  headline: "Which database should we use?",
  detail: "full",
  revision: 3,
  synced_at: new Date().toISOString(),
  checked_at: new Date().toISOString(),
  error: null,
  created_at: "2026-11-04T10:00:00Z",
};
const baseEvents = [
  { id: "e1", ordinal: 1, kind: "message", role: "user", content: "Which database should we use?", timestamp: "2026-11-04T10:00:00Z", meta: {} },
  { id: "e2", ordinal: 2, kind: "tool_call", role: "assistant", tool_name: "exec_command", call_id: "k1", content: '{"cmd":"grep sqlite"}', timestamp: "", meta: { command: "grep sqlite backend/" } },
  { id: "e3", ordinal: 3, kind: "tool_result", role: "tool", tool_name: "exec_command", call_id: "k1", content: "A".repeat(20), clipped: true, content_chars: 90000, timestamp: "", meta: { is_error: true } },
  { id: "e4", ordinal: 4, kind: "message", role: "assistant", content: "I suggest **SQLite** for the alpha.", timestamp: "", meta: {} },
];
const digest = {
  generator: "digest",
  source_revision: 3,
  through_ordinal: 4,
  counts: { human: 1, assistant: 1, tool_calls: 1, tool_results: 1, events: 0 },
  first_event_at: null,
  last_event_at: null,
  started_with: { ordinal: 1, text: "Which database should we use?" },
  latest_request: { ordinal: 1, text: "Which database should we use?" },
  latest_reply: { ordinal: 4, text: "I suggest SQLite for the alpha." },
  requests: [{ id: "e1", ordinal: 1, text: "Which database should we use?" }],
  requests_total: 1,
  tools: [{ name: "exec_command", count: 1 }],
  files: [{ path: "backend/app/db.py", count: 2, ordinal: 2 }],
  files_total: 1,
  commands: [{ ordinal: 2, text: "grep sqlite backend/" }],
  commands_total: 1,
  errors: [{ ordinal: 3, tool: "exec_command", text: "boom" }],
  errors_total: 1,
};
const ai = {
  id: "s1",
  generator: "agent",
  provider: "Sophia's Claude Code",
  model: "claude-test",
  created_by: "u_sophia",
  created_by_name: "Sophia Huang",
  overview: "The team is choosing storage for sync.",
  status: "No decision yet.",
  coverage: "Quotes were checked.",
  created_at: "2026-11-04T10:05:00Z",
  source_revision: 3,
  through_ordinal: 4,
  stale: false,
  new_events: 0,
  goals: [{ text: "Pick a database", attribution: "human", citations: [{ ordinal: 1, message_id: "e1", role: "user", kind: "message", quote: "Which database", content_hash: "h" }] }],
  decisions: [],
  discoveries: [],
  open_questions: [],
  assumptions: [{ text: "SQLite is enough for the alpha", attribution: "assistant", citations: [{ ordinal: 4, message_id: "e4", role: "assistant", kind: "message", quote: "SQLite", content_hash: "h" }] }],
  next_steps: [],
};

beforeEach(() => {
  sessionStorage.clear();
  captured = [];
  conversations = [{ ...row }];
  unshared = [];
  events = baseEvents.map((e) => ({ ...e }));
  summary = { digest, ai };
  connections = [];
  settings = { configured: false, provider: null, model: null, key_storage: "", mode: "not_configured" };
  mode = "accounts";
  override = null;
  window.history.replaceState(null, "", "/");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: any, init: any = {}) => {
      const path = String(input).replace("/api", "");
      const method = init.method || "GET";
      const data = init.body ? JSON.parse(init.body) : {};
      captured.push({ path, method, data });
      const reply = (value: any, status = 200) => ({ ok: status < 400, status, json: async () => value });
      if (override) {
        const value = override(path, method, data);
        if (value !== undefined) return value;
      }
      if (path === "/auth/config") return reply({ mode });
      if (path === "/auth/login") return data.password === "right-password" ? reply({ user_id: "u_sophia", name: "Sophia Huang", token: "cf_session_x" }) : reply({ detail: "That email and password do not match." }, 401);
      if (path === "/auth/register") return reply({ user_id: "u_sophia", name: "Sophia Huang", token: "cf_session_x", workspace_id: "w1" }, 201);
      if (path === "/auth/logout") return reply({ status: "signed_out" });
      if (path === "/me") return reply({ id: "u_sophia", name: "Sophia Huang", mode });
      if (path === "/invites/accept") return reply({ detail: "This invitation is invalid, expired or already used." }, 403);
      if (path === "/workspaces") return reply([{ id: "w1", name: "CoForge team", description: "" }]);
      if (path.endsWith("/members")) return reply([{ user_id: "u_weiwei", name: "Weiwei Wu", role: "owner" }, { user_id: "u_sophia", name: "Sophia Huang", role: "member" }]);
      if (path.endsWith("/invites")) return reply({ id: "i1", code: "abc", link: "/?invite=abc", expires_at: "" }, 201);
      if (path.endsWith("/answering")) return reply(settings);
      if (path.endsWith("/questions")) return reply([]);
      if (path.endsWith("/connections") && method === "POST") return reply({ id: "d1", owner_id: "u_sophia", name: data.name, state: "active", can_capture: data.can_capture, can_read_history: data.can_read_history, last_seen_at: null, created_at: "", token: "cf_agent_shown_once" }, 201);
      if (path.endsWith("/connections")) return reply(connections);
      if (path.startsWith("/connections/")) return reply({});
      if (path.endsWith("/conversations")) return reply(conversations);
      if (path.endsWith("/conversations/unshared")) return reply(unshared);
      if (path.includes("/history/search")) return reply({ results: [{ id: "e4", conversation_id: "c1", ordinal: 4, role: "assistant", kind: "message", title: "Sync design", provider: "codex", owner_id: "u_weiwei", owner_name: "Weiwei Wu", snippet: "I suggest SQLite…" }] });
      if (path.endsWith("/summary")) return reply(summary);
      if (path.includes("/messages/")) return reply({ message: { ...events[2], content: "FULL OUTPUT", clipped: false }, conversation: row });
      if (path.startsWith("/conversations/c1?")) {
        const current = conversations.find((c) => c.id === "c1");
        if (!current) return reply({ detail: "gone" }, 404);
        return reply({ ...current, messages: [...events], offset: 0, total: events.length, has_more: false });
      }
      throw new Error("Unhandled " + method + " " + path);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
async function signedIn() {
  sessionStorage.setItem("context-token", "cf_session_x");
  const user = userEvent.setup();
  render(<App />);
  await screen.findByRole("button", { name: "Sync design" });
  return user;
}
async function signedIn0() {
  sessionStorage.setItem("context-token", "cf_session_x");
  const user = userEvent.setup();
  render(<App />);
  await screen.findByRole("button", { name: "Ask CoForge" });
  return user;
}
async function openConversation() {
  const user = await signedIn();
  await user.click(screen.getByRole("button", { name: "Sync design" }));
  await screen.findByRole("tab", { name: /Summary/ });
  return user;
}

it("shows the summary first, then jumps from a citation to the exact event", async () => {
  const u = await openConversation();
  expect(await screen.findByText("The team is choosing storage for sync.")).toBeTruthy();
  expect(screen.getByText("Pick a database")).toBeTruthy();
  expect(screen.getByText(/Written by Sophia Huang's assistant/)).toBeTruthy();
  expect(screen.getByText("The assistant")).toBeTruthy(); // A proposal is not presented as a decision.
  expect(screen.getByText("backend/app/db.py ×2")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "#4" }));
  expect(await screen.findByRole("tab", { name: /Full history/, selected: true })).toBeTruthy();
  await waitFor(() => expect(captured.some((c) => c.path.includes("kinds=all") && c.path.includes("around=4"))).toBe(true));
  expect(await screen.findByText("SQLite")).toBeTruthy();
});
it("never implies an AI summary exists when none does, and offers honest ways to get one", async () => {
  summary = { digest, ai: null };
  await openConversation();
  expect(await screen.findByText(/No AI summary yet/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Generate AI summary" })).toBeNull();
  expect(screen.getByText(/own assistant can write one/)).toBeTruthy();
  expect(screen.getByText("Activity digest")).toBeTruthy();
  expect(captured.some((c) => c.path.endsWith("/summary") && c.method === "POST")).toBe(false);
});
it("generates a summary only on request and shows provider failures", async () => {
  summary = { digest, ai: null };
  settings = { configured: true, provider: "anthropic", model: "claude-test", key_storage: "", mode: "provider_api" };
  override = (path, method) => (path.endsWith("/summary") && method === "POST" ? { ok: false, status: 429, json: async () => ({ detail: "Provider quota reached." }) } : undefined);
  const u = await openConversation();
  const button = await screen.findByRole("button", { name: "Generate AI summary" });
  expect(captured.some((c) => c.path.endsWith("/summary") && c.method === "POST")).toBe(false);
  await u.click(button);
  expect(await screen.findByText("Provider quota reached.")).toBeTruthy();
  override = null;
  summary = { digest, ai };
  await u.click(screen.getByRole("button", { name: "Generate AI summary" }));
  expect(await screen.findByText("The team is choosing storage for sync.")).toBeTruthy();
});
it("shows a summary a teammate's assistant just published, with no new events and no reload", async () => {
  summary = { digest, ai: null };
  await openConversation();
  await screen.findByText(/No AI summary yet/);
  summary = { digest, ai };
  conversations[0] = { ...conversations[0], summary_id: "s1" };
  expect(await screen.findByText("The team is choosing storage for sync.", {}, { timeout: 5000 })).toBeTruthy();
}, 12000);
it("flags a stale summary and says how much is new", async () => {
  summary = { digest, ai: { ...ai, stale: true, new_events: 3 } };
  await openConversation();
  expect(await screen.findByText(/3 new events since this summary/)).toBeTruthy();
});
it("shows tool calls with their results, marks failures, and fetches clipped output on demand", async () => {
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  expect(await screen.findByText("grep sqlite backend/")).toBeTruthy();
  expect(screen.getByText("Failed")).toBeTruthy();
  expect(screen.getByText("SQLite").tagName).toBe("STRONG");
  await u.click(screen.getByRole("button", { name: "Show all 90,000 characters" }));
  expect(await screen.findByText("FULL OUTPUT")).toBeTruthy();
});
it("shows new events without any action and highlights them", async () => {
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("SQLite");
  expect(document.querySelector(".fresh")).toBeNull();
  events.push({ id: "e5", ordinal: 5, kind: "message", role: "user", content: "Now add invitations", timestamp: "", meta: {} });
  conversations[0] = { ...conversations[0], revision: 4, event_count: 5 };
  expect(await screen.findByText("Now add invitations", {}, { timeout: 5000 })).toBeTruthy();
  await waitFor(() => expect(document.querySelector(".message-card.fresh")).toBeTruthy());
}, 12000);
it("does not refetch the whole history while nothing has changed", async () => {
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("SQLite");
  const before = captured.filter((c) => c.path.startsWith("/conversations/c1?")).length;
  await new Promise((resolve) => setTimeout(resolve, 3300));
  expect(captured.filter((c) => c.path.startsWith("/conversations/c1?")).length).toBe(before);
}, 8000);
it("leaves the conversation cleanly when someone else unshares it, and keeps polling", async () => {
  await openConversation();
  await screen.findByText("The team is choosing storage for sync.");
  conversations = [{ ...row, id: "c2", title: "Other chat" }];
  expect(await screen.findByText("That conversation is no longer shared with this project.", {}, { timeout: 5000 })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Other chat" })).toBeTruthy();
  conversations = [{ ...row, id: "c2", title: "Renamed chat" }];
  expect(await screen.findByRole("button", { name: "Renamed chat" }, { timeout: 5000 })).toBeTruthy();
}, 12000);
it("says plainly when the sharing computer has gone quiet", async () => {
  conversations = [{ ...row, checked_at: new Date(Date.now() - 300000).toISOString() }];
  await signedIn();
  expect(screen.getByText("Waiting for sharing device")).toBeTruthy();
});
it("searches inside chats from the project page and opens the exact event", async () => {
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), "sqlite");
  const result = await screen.findByRole("button", { name: /I suggest SQLite/ }, { timeout: 3000 });
  await u.click(result);
  await waitFor(() => expect(captured.some((c) => c.path.includes("around=4"))).toBe(true));
});
it("signs in with an account, with no demo identities on a team server", async () => {
  const u = userEvent.setup();
  render(<App />);
  await screen.findByRole("heading", { name: "Sign in to your team." });
  expect(screen.queryByText(/Continue as/)).toBeNull();
  await u.type(screen.getByLabelText("Email"), "s@example.com");
  await u.type(screen.getByLabelText("Password"), "wrong-password");
  await u.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByText("That email and password do not match.")).toBeTruthy();
  await u.clear(screen.getByLabelText("Password"));
  await u.type(screen.getByLabelText("Password"), "right-password");
  await u.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(sessionStorage.getItem("context-token")).toBe("cf_session_x");
  expect(screen.queryByLabelText("LOCAL DEMO IDENTITY")).toBeNull();
  await u.click(screen.getByRole("button", { name: "Sign out" }));
  await screen.findByRole("heading", { name: "Sign in to your team." });
  expect(sessionStorage.getItem("context-token")).toBeNull();
});
it.each(["/?advanced=1", "/?advanced=1&signup=1"])("uses only the three public registration fields from %s", async url => {
  window.history.replaceState(null, "", url);
  const u = userEvent.setup();
  render(<App />);
  if (!url.includes("signup=1")) await u.click(await screen.findByRole("button", { name: "Sign up", exact: true }));
  await screen.findByRole("heading", { name: "Sign up" });
  await u.type(screen.getByLabelText("Your name"), "New Member");
  await u.type(screen.getByLabelText("Email"), "new@example.test");
  await u.type(screen.getByLabelText("Password"), "long-enough-password");
  const submit = screen.getByRole("button", { name: "Create account" });
  expect(submit.closest("form")!.querySelectorAll("input")).toHaveLength(3);
  expect(screen.queryByRole("button", { name: /invitation|sign-up code/i })).toBeNull();
  await u.click(submit);
  await waitFor(() => expect(captured.filter(call => call.path === "/auth/register")).toHaveLength(1));
  expect(captured.find(call => call.path === "/auth/register")!.data).toEqual({
    name: "New Member", email: "new@example.test", password: "long-enough-password",
  });
  await waitFor(() => expect(new URLSearchParams(window.location.search).has("signup")).toBe(false));
  expect(new URLSearchParams(window.location.search).get("advanced")).toBe("1");
});
it("opens an invitation link as a join form that needs no sign-up code", async () => {
  window.history.replaceState(null, "", "/?invite=abc123");
  const u = userEvent.setup();
  render(<App />);
  await screen.findByRole("heading", { name: "You're invited to a project." });
  expect(screen.queryByLabelText(/sign-up code/)).toBeNull();
  await u.type(screen.getByLabelText("Your name"), "Sophia Huang");
  await u.type(screen.getByLabelText("Email"), "s@example.com");
  await u.type(screen.getByLabelText("Password"), "long-enough-password");
  await u.click(screen.getByRole("button", { name: "Join the project" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(captured.find((c) => c.path === "/auth/register")!.data.invite_code).toBe("abc123");
  expect(window.location.search).toBe("");
  expect(screen.queryByRole("alert")).toBeNull(); // Redeeming twice is not an error to show.
});
it("explains sharing through the connector and never lists the server's own chats", async () => {
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Share a conversation" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText(/can't see your chats until you share one/)).toBeTruthy();
  expect(within(dialog).getByText(/coforge.py share "Name of your chat"/)).toBeTruthy();
  expect(captured.some((c) => c.path.includes("local-conversations"))).toBe(false);
});
it("shows a device credential once with setup steps, and lets its owner revoke it", async () => {
  connections = [{ id: "d9", owner_id: "u_sophia", name: "Old laptop", state: "active", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" },
                 { id: "legacy", owner_id: "u_sophia", name: "Example agent", state: "paused", can_capture: false, can_read_history: false, last_seen_at: null, created_at: "" }];
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  expect(screen.getByText("Old laptop")).toBeTruthy();
  expect(screen.queryByText("Example agent")).toBeNull();
  await u.click(screen.getByRole("button", { name: "Connect a computer" }));
  const dialog = screen.getByRole("dialog");
  await u.type(within(dialog).getByLabelText("Computer name"), "Sophia's iMac");
  await u.click(within(dialog).getByRole("button", { name: "Create credential" }));
  expect(await within(dialog).findByText("cf_agent_shown_once")).toBeTruthy();
  const sent = captured.find((c) => c.path.endsWith("/connections") && c.method === "POST")!.data;
  expect(sent).toMatchObject({ can_capture: true, can_read_history: true, read_context: false });
  expect(within(dialog).getByText(/claude mcp add coforge/)).toBeTruthy();
  expect(within(dialog).getByText(/codex mcp add coforge/)).toBeTruthy();
  await u.click(within(dialog).getByRole("button", { name: "Done" }));
  expect(screen.queryByText("cf_agent_shown_once")).toBeNull();
  await u.click(screen.getByRole("button", { name: "Revoke" }));
  await waitFor(() => expect(captured.find((c) => c.path === "/connections/d9")?.data).toEqual({ state: "revoked" }));
});
it("creates an invitation link for the project owner only", async () => {
  override = (path) => (path.endsWith("/members") ? { ok: true, status: 200, json: async () => [{ user_id: "u_sophia", name: "Sophia Huang", role: "owner" }] } : undefined);
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "People" }));
  await u.click(await screen.findByRole("button", { name: "Create invitation link" }));
  expect(await screen.findByText(window.location.origin + "/?invite=abc")).toBeTruthy();
});
it("requires a second step before permanently deleting a shared copy", async () => {
  override = (path, method) => (path === "/conversations/c1" && method === "DELETE" ? { ok: true, status: 200, json: async () => { conversations = []; return { status: "deleted" }; } } : undefined);
  conversations = [{ ...row, owner_id: "u_sophia" }];
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  await u.click(screen.getByRole("button", { name: "Delete the shared copy" }));
  expect(captured.some((c) => c.method === "DELETE")).toBe(false);
  await u.click(screen.getByRole("button", { name: "Delete permanently" }));
  await waitFor(() => expect(captured.some((c) => c.method === "DELETE" && c.path === "/conversations/c1")).toBe(true));
  expect(await screen.findByText(/Shared copy deleted/)).toBeTruthy();
});
const projectOwner = (path: string) =>
  path.endsWith("/members")
    ? { ok: true, status: 200, json: async () => [{ user_id: "u_sophia", name: "Sophia Huang", role: "owner" }, { user_id: "u_weiwei", name: "Weiwei Wu", role: "member" }] }
    : undefined;
const patched = () => captured.filter((c) => c.method === "PATCH").map((c) => [c.path, c.data]);
it("lets only the person who shared a paused chat resume it", async () => {
  conversations = [{ ...row, owner_id: "u_sophia", state: "paused" }];
  override = (path, method) => (path === "/conversations/c1" && method === "PATCH" ? { ok: true, status: 200, json: async () => ({ ...row, state: "watching" }) } : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  expect(screen.queryByText(/can resume updates/)).toBeNull();
  await u.click(screen.getByRole("button", { name: "Resume updates" }));
  await waitFor(() => expect(patched()).toEqual([["/conversations/c1", { state: "watching" }]]));
  expect(await screen.findByText("Updates resumed.")).toBeTruthy();
});
it("shows a project owner a note instead of Resume on someone else's paused chat, and keeps unshare", async () => {
  conversations = [{ ...row, state: "paused" }];
  override = (path, method) => (path === "/conversations/c1" && method === "PATCH" ? { ok: true, status: 200, json: async () => { conversations = []; return { ...row, state: "detached" }; } } : projectOwner(path));
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).queryByRole("button", { name: "Resume updates" })).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Pause updates" })).toBeNull();
  expect(within(dialog).getByText("Only Weiwei Wu, who shared this conversation, can change auto-sync.")).toBeTruthy();
  await u.click(within(dialog).getByRole("button", { name: "Unshare from this project" }));
  await waitFor(() => expect(patched()).toEqual([["/conversations/c1", { state: "detached" }]]));
});
it("keeps auto-sync in the sharer's control even when the project owner manages an active chat", async () => {
  override = (path) => projectOwner(path);
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText("Only Weiwei Wu, who shared this conversation, can change auto-sync.")).toBeTruthy();
  expect(within(dialog).queryByRole("button", { name: "Pause updates" })).toBeNull();
  expect(within(dialog).getByRole("button", { name: "Unshare from this project" })).toBeTruthy();
  expect(patched()).toEqual([]);
});
it("says what unsharing and deleting really do, and never that unsharing removes the copy", async () => {
  conversations = [{ ...row, owner_id: "u_sophia" }];
  override = (path, method) => (path === "/conversations/c1" && method === "PATCH" ? { ok: true, status: 200, json: async () => { conversations = []; return { ...row, state: "detached" }; } } : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  const text = screen.getByRole("dialog").textContent || "";
  expect(text).toContain("The stored copy stays on the server until someone deletes it, and sharing it again from the connector restores it.");
  expect(text).toContain("hides this conversation and any answers that used it");
  expect(text).not.toMatch(/removes this conversation|stops its connector/);
  await u.click(screen.getByRole("button", { name: "Unshare from this project" }));
  expect(await screen.findByText(/It is hidden from the project, and its stored copy stays until someone deletes it/)).toBeTruthy();
});
it("does not promise that an imported copy can be restored from the connector", async () => {
  conversations = [{ ...row, owner_id: "u_sophia", source_kind: "export", state: "snapshot" }];
  const u = await openConversation();
  await u.click(screen.getByRole("button", { name: "Manage sharing" }));
  const text = screen.getByRole("dialog").textContent || "";
  expect(text).toContain("The stored copy stays on the server until someone deletes it. None of this");
  expect(text).not.toContain("restores it");
});
it("hides the unshared section when there is nothing in it", async () => {
  await signedIn();
  await waitFor(() => expect(captured.some((c) => c.path === "/workspaces/w1/conversations/unshared")).toBe(true));
  expect(screen.queryByRole("heading", { name: "Unshared conversations" })).toBeNull();
});
it("lists unshared chats under the main list and deletes one only after a second step", async () => {
  unshared = [
    { ...row, id: "old1", title: "Old planning chat", state: "detached", owner_name: "Weiwei Wu" },
    { ...row, id: "old2", title: "Another old chat", state: "detached", owner_id: "u_sophia", owner_name: "Sophia Huang" },
  ];
  override = (path, method) => (path === "/conversations/old1" && method === "DELETE" ? { ok: true, status: 200, json: async () => { unshared = unshared.filter((c) => c.id !== "old1"); return { id: "old1", status: "deleted" }; } } : undefined);
  const u = await signedIn();
  const heading = await screen.findByRole("heading", { name: "Unshared conversations" });
  expect(screen.getByRole("heading", { name: "Shared conversations" }).compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const section = heading.closest("section")!;
  expect(section.textContent).toContain("Unsharing hid these from the project, but each stored copy remains on the server until it is deleted. A chat shared from a connector comes back if its sharer shares it again.");
  const rowFor = (title: string) => within(section).getByText(title).closest("li")!;
  expect(within(rowFor("Old planning chat")).getByText("Shared by Weiwei Wu")).toBeTruthy();
  expect(within(rowFor("Another old chat")).getByText("Shared by Sophia Huang")).toBeTruthy();
  // Unshared chats are not offered as readable conversations.
  expect(screen.queryByRole("button", { name: "Old planning chat" })).toBeNull();

  await u.click(within(rowFor("Old planning chat")).getByRole("button", { name: "Delete permanently" }));
  expect(captured.some((c) => c.method === "DELETE")).toBe(false);
  expect(within(rowFor("Old planning chat")).getByText(/permanently deletes the stored copy and any summaries or answers that used it/)).toBeTruthy();
  await u.click(within(rowFor("Old planning chat")).getByRole("button", { name: "Keep it" }));
  expect(captured.some((c) => c.method === "DELETE")).toBe(false);
  expect(within(rowFor("Old planning chat")).queryByText(/permanently deletes/)).toBeNull();

  await u.click(within(rowFor("Old planning chat")).getByRole("button", { name: "Delete permanently" }));
  await u.click(within(rowFor("Old planning chat")).getByRole("button", { name: "Delete permanently" }));
  await waitFor(() => expect(captured.some((c) => c.method === "DELETE" && c.path === "/conversations/old1")).toBe(true));
  await waitFor(() => expect(within(section).queryByText("Old planning chat")).toBeNull());
  expect(within(section).getByText("Another old chat")).toBeTruthy();
  expect(captured.filter((c) => c.method === "DELETE").length).toBe(1);
  expect(await screen.findByText(/Shared copy deleted/)).toBeTruthy();
});
it("does not promise that an unshared import can come back", async () => {
  unshared = [{ ...row, id: "old1", title: "Imported export", state: "detached", source_kind: "export", owner_name: "Weiwei Wu" }];
  await signedIn();
  const heading = await screen.findByRole("heading", { name: "Unshared conversations" });
  const text = heading.closest("section")!.textContent || "";
  expect(text).toContain("each stored copy remains on the server until it is deleted.");
  expect(text).not.toContain("comes back");
});
it("keeps a row and shows why when permanent deletion fails", async () => {
  unshared = [{ ...row, id: "old1", title: "Old planning chat", state: "detached" }];
  override = (path, method) => (path === "/conversations/old1" && method === "DELETE" ? { ok: false, status: 403, json: async () => ({ detail: "Only the person who shared this conversation or the project owner can delete it." }) } : undefined);
  const u = await signedIn();
  await u.click(await screen.findByRole("button", { name: "Delete permanently" }));
  await u.click(screen.getByRole("button", { name: "Delete permanently" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Only the person who shared");
  expect(screen.getByText("Old planning chat")).toBeTruthy();
  expect(screen.queryByText(/Shared copy deleted/)).toBeNull();
});
it("still loads the project when the unshared list fails, and keeps polling", async () => {
  let failures = 0;
  override = (path) => {
    if (path.endsWith("/conversations/unshared")) {
      failures++;
      return { ok: false, status: 500, json: async () => ({ detail: "Database is locked" }) };
    }
    return undefined;
  };
  await signedIn();
  await waitFor(() => expect(failures).toBeGreaterThan(0));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText("Database is locked")).toBeNull();
  expect(screen.queryByRole("heading", { name: "Unshared conversations" })).toBeNull();
  conversations = [{ ...row, title: "Renamed chat" }];
  expect(await screen.findByRole("button", { name: "Renamed chat" }, { timeout: 5000 })).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
}, 12000);
it("still loads and refreshes the project while the unshared list hangs, without piling up requests", async () => {
  const signals: AbortSignal[] = [];
  const realFetch = globalThis.fetch as any;
  vi.stubGlobal("fetch", (input: any, init: any = {}) => {
    if (String(input).endsWith("/conversations/unshared")) {
      signals.push(init.signal);
      return new Promise(() => undefined);
    }
    return realFetch(input, init);
  });
  await signedIn();
  conversations = [{ ...row, title: "Renamed chat" }];
  expect(await screen.findByRole("button", { name: "Renamed chat" }, { timeout: 5000 })).toBeTruthy();
  expect(signals.length).toBeGreaterThan(1);
  expect(signals.slice(0, -1).every((signal) => signal.aborted)).toBe(true);
}, 12000);
it("keeps the last unshared list through a failed refresh, and clears it on another project", async () => {
  unshared = [{ ...row, id: "old1", title: "Old planning chat", state: "detached" }];
  let failing = false;
  override = (path) => {
    if (path === "/workspaces") return { ok: true, status: 200, json: async () => [{ id: "w1", name: "CoForge team", description: "" }, { id: "w2", name: "Second project", description: "" }] };
    if (path === "/workspaces/w2/conversations/unshared") return { ok: true, status: 200, json: async () => [] };
    if (path === "/workspaces/w1/conversations/unshared" && failing) return { ok: false, status: 500, json: async () => ({}) };
    return undefined;
  };
  const u = await signedIn();
  await screen.findByText("Old planning chat");
  failing = true;
  const before = captured.length;
  await u.click(screen.getByRole("button", { name: "Refresh project" }));
  await waitFor(() => expect(captured.slice(before).some((c) => c.path === "/workspaces/w1/conversations/unshared")).toBe(true));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.getByText("Old planning chat")).toBeTruthy();
  await u.selectOptions(screen.getByLabelText("PROJECT WORKSPACE"), "w2");
  await waitFor(() => expect(screen.queryByText("Old planning chat")).toBeNull());
});
it("labels an assistant-written headline, and leaves a person's first request unlabeled", async () => {
  conversations = [
    { ...row, id: "c1", title: "Sync design", headline: "The team is choosing storage for sync.", headline_kind: "summary", summary_id: "s1" },
    { ...row, id: "c2", title: "Other chat", headline: "Which database should we use?", headline_kind: "first_request" },
  ];
  await signedIn();
  const card = (title: string) => screen.getByRole("button", { name: title }).closest("article")!;
  expect(within(card("Sync design")).getByText("AI summary")).toBeTruthy();
  expect(within(card("Sync design")).getByText("The team is choosing storage for sync.")).toBeTruthy();
  expect(within(card("Other chat")).queryByText("AI summary")).toBeNull();
  expect(within(card("Other chat")).getByText("Which database should we use?")).toBeTruthy();
});
it("keeps a late citation response from replacing the one on screen", async () => {
  mode = "demo";
  sessionStorage.setItem("context-token", "t");
  const quoteA = { source_id: "S1", conversation_id: "c1", message_id: "a", title: "A title", role: "user", ordinal: 1, quote: "Quote A", content_hash: "h", source_revision: 3 };
  const quoteB = { ...quoteA, source_id: "S2", message_id: "b", title: "B title", quote: "Quote B" };
  settings = { configured: true, provider: "openai", model: "gpt-test", key_storage: "", mode: "provider_api" };
  const question = { id: "q1", user_id: "u_sophia", question: "Why?", answer: "Because.", citations: [quoteA, quoteB], scope: ["c1"], provider: "openai", model: "gpt-test", insufficient_evidence: false, coverage: "ok", created_at: "2026-11-04T10:00:00Z" };
  let releaseA: (value: any) => void = () => undefined;
  override = (path) => {
    if (path.endsWith("/questions")) return { ok: true, status: 200, json: async () => [question] };
    if (path.endsWith("/messages/a")) return new Promise((resolve) => { releaseA = resolve; });
    if (path.endsWith("/messages/b")) return { ok: true, status: 200, json: async () => ({ conversation: row, message: { id: "b", ordinal: 2, role: "assistant", kind: "message", content: "Message from B", timestamp: "", content_hash: "h", meta: {} } }) };
    return undefined;
  };
  const u = userEvent.setup();
  render(<App />);
  await u.click(await screen.findByRole("button", { name: "Ask CoForge" }));
  await u.click(await screen.findByRole("button", { name: /S1 A title/ }));
  await u.keyboard("{Escape}");
  await u.click(screen.getByRole("button", { name: /S2 B title/ }));
  const dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText("Message from B")).toBeTruthy();
  releaseA({ ok: true, status: 200, json: async () => ({ conversation: row, message: { id: "a", ordinal: 1, role: "user", kind: "message", content: "Message from A", timestamp: "", content_hash: "h", meta: {} } }) });
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(within(dialog).queryByText("Message from A")).toBeNull();
  expect(within(dialog).getByText("Message from B")).toBeTruthy();
});
it("renders Markdown without letting shared text load images, run scripts or inject HTML", () => {
  const hostile = "**bold** `code`\n\n![tracker](https://evil.example/x.png)\n\n[click](javascript:alert(1))\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>";
  const { container } = render(<Rendered text={hostile} />);
  expect(container.querySelector("strong")?.textContent).toBe("bold");
  expect(container.querySelector("code")?.textContent).toBe("code");
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("script")).toBeNull();
  expect(container.querySelector('a[href^="javascript"]')).toBeNull();
  expect(container.textContent).toContain("[image: tracker]");
});
it("pairs a call with its result and keeps orphans visible", () => {
  const event = (id: string, kind: Message["kind"], call: string | null): Message => ({ id, kind, role: "tool", content: id, timestamp: "", call_id: call });
  const rows = groupEvents([event("c1", "tool_call", "a"), event("r1", "tool_result", "a"), event("orphan", "tool_result", "gone"), event("m", "message", null), event("x", "event", null)]);
  expect(rows.map((r) => r.type)).toEqual(["tool", "tool", "message", "marker"]);
  expect(rows[0]).toMatchObject({ call: { id: "c1" }, result: { id: "r1" } });
  expect(rows[1]).toMatchObject({ call: null, result: { id: "orphan" } });
});

const answer = (status: number, value: any) => ({ ok: status < 400, status, json: async () => value });
const later = <T,>(ms: number, value: T) => new Promise<T>((resolve) => setTimeout(() => resolve(value), ms));
function deferred() {
  let release: (value: any) => void = () => undefined;
  const promise = new Promise((resolve) => { release = resolve; });
  return { promise, release };
}
function recordScrolls() {
  const scrolled: Element[] = [];
  (Element.prototype as any).scrollIntoView = function (this: Element) { scrolled.push(this); };
  return scrolled;
}
afterEach(() => {
  delete (Element.prototype as any).scrollIntoView;
});
const GONE_NOTICE = "That conversation is no longer shared with this project.";
async function importExport(u: ReturnType<typeof userEvent.setup>) {
  await u.click(screen.getByRole("button", { name: "Share a conversation" }));
  await u.click(screen.getByRole("button", { name: "Import an export" }));
  const dialog = screen.getByRole("dialog");
  await u.type(within(dialog).getByLabelText("Conversation title"), "My export");
  fireEvent.change(within(dialog).getByLabelText("Or paste the JSON"), { target: { value: '{"messages":[{"role":"user","content":"hi"}]}' } });
  await u.click(within(dialog).getByRole("checkbox"));
  await u.click(within(dialog).getByRole("button", { name: "Import and attach" }));
}
const imported = { ...row, id: "c9", title: "My export", source_kind: "export", state: "snapshot", owner_id: "u_sophia" };

it("opens a chat just imported even though the project list has not caught up", async () => {
  override = (path, method) => {
    if (path.endsWith("/conversations/import") && method === "POST") {
      conversations = [imported, ...conversations];
      return answer(201, imported);
    }
    if (path === "/workspaces/w1/conversations") return later(15, answer(200, conversations));
    if (path.startsWith("/conversations/c9?")) return answer(200, { ...imported, messages: [], offset: 0, total: 0, has_more: false });
    return undefined;
  };
  const u = await signedIn();
  await importExport(u);
  expect(await screen.findByRole("tab", { name: /Summary/ })).toBeTruthy();
  await later(150, null);
  expect(screen.queryByText(GONE_NOTICE)).toBeNull();
  expect(screen.getByText(/Conversation shared/)).toBeTruthy();
  expect(screen.getByRole("heading", { name: "My export" })).toBeTruthy();
});
it("does not let a project list read before the import make the new chat look gone", async () => {
  const held = deferred();
  let holding = false;
  override = (path, method) => {
    if (path.endsWith("/conversations/import") && method === "POST") return answer(201, imported);
    if (path === "/workspaces/w1/conversations" && holding) {
      holding = false;
      return held.promise;
    }
    if (path === "/workspaces/w1/conversations") return answer(200, [imported, ...conversations]);
    if (path.startsWith("/conversations/c9?")) return answer(200, { ...imported, messages: [], offset: 0, total: 0, has_more: false });
    return undefined;
  };
  const u = await signedIn();
  holding = true;
  await u.click(screen.getByRole("button", { name: "Refresh project" }));
  await importExport(u);
  await screen.findByRole("tab", { name: /Summary/ });
  held.release(answer(200, conversations)); // Read before the import existed.
  await later(100, null);
  expect(screen.queryByText(GONE_NOTICE)).toBeNull();
  expect(screen.getByRole("tab", { name: /Summary/ })).toBeTruthy();
});
const DEAD_INVITE = "This invitation is invalid, expired or already used.";
it("tells a signed-in person their invitation link is dead", async () => {
  window.history.replaceState(null, "", "/?invite=expired-code-123");
  await signedIn();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain(DEAD_INVITE);
  expect(alert.textContent).toContain("Ask the project owner for a new link.");
  expect(captured.filter((c) => c.path === "/invites/accept").length).toBe(1);
  expect(window.location.search).toBe("");
});
it("tells someone who signs in from a dead invitation link, and a new account does not redeem twice", async () => {
  window.history.replaceState(null, "", "/?invite=expired-code-123");
  const u = userEvent.setup();
  render(<App />);
  await screen.findByRole("heading", { name: "You're invited to a project." });
  await u.click(screen.getByRole("button", { name: "Already have an account? Sign in" }));
  await u.type(screen.getByLabelText("Email"), "s@example.com");
  await u.type(screen.getByLabelText("Password"), "right-password");
  await u.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toContain(DEAD_INVITE);
  cleanup();
  captured = [];
  sessionStorage.clear();
  window.history.replaceState(null, "", "/?invite=abc123");
  render(<App />);
  await screen.findByRole("heading", { name: "You're invited to a project." });
  await u.type(screen.getByLabelText("Your name"), "Sophia Huang");
  await u.type(screen.getByLabelText("Email"), "s@example.com");
  await u.type(screen.getByLabelText("Password"), "long-enough-password");
  await u.click(screen.getByRole("button", { name: "Join the project" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(captured.some((c) => c.path === "/invites/accept")).toBe(false);
});
const twoProjects = [{ id: "w1", name: "CoForge team", description: "" }, { id: "w9", name: "Joined project", description: "" }];
it("joins first and reads the project list after, so the joined project is listed and selected", async () => {
  window.history.replaceState(null, "", "/?invite=goodcode1234");
  sessionStorage.setItem("context-token", "cf_session_x");
  const held = deferred();
  override = (path) => {
    if (path === "/invites/accept") return held.promise;
    if (path === "/workspaces") return answer(200, twoProjects);
    return undefined;
  };
  render(<App />);
  await waitFor(() => expect(captured.some((c) => c.path === "/invites/accept")).toBe(true));
  await later(30, null);
  expect(captured.some((c) => c.path === "/workspaces")).toBe(false);
  held.release(answer(200, twoProjects[1]));
  expect(await screen.findByText("You joined Joined project.")).toBeTruthy();
  const select = screen.getByLabelText("PROJECT WORKSPACE") as HTMLSelectElement;
  await waitFor(() => expect(select.value).toBe("w9"));
  expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["CoForge team", "Joined project"]);
});
const configured = { configured: true, provider: "openai", model: "gpt-test", key_storage: "", mode: "provider_api" };
const question = (id: string, text: string, extra: any = {}) => ({ id, user_id: "u_sophia", question: text, answer: "Because.", citations: [], scope: ["c1"], provider: "openai", model: "gpt-test", insufficient_evidence: false, coverage: "ok", created_at: "2026-11-04T10:00:00Z", ...extra });
async function submitQuestion(u: ReturnType<typeof userEvent.setup>, text = "Why?") {
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await u.type(screen.getByLabelText("What would you like to understand?"), text);
  await u.click(screen.getAllByRole("button", { name: "Ask CoForge" }).find((e) => e.className === "primary")!);
}
it("asks over plain HTTP, where crypto.randomUUID does not exist", async () => {
  settings = configured;
  vi.stubGlobal("crypto", { getRandomValues: (bytes: Uint8Array) => bytes.fill(7) });
  override = (path, method) => (path.endsWith("/questions") && method === "POST" ? answer(201, question("q1", "Why?")) : undefined);
  const u = await signedIn();
  await submitQuestion(u);
  expect(await screen.findByText("Because.")).toBeTruthy();
  const sent = captured.find((c) => c.path.endsWith("/questions") && c.method === "POST")!.data;
  expect(sent.request_id).toMatch(/^[0-9a-f]{32}$/);
  expect((screen.getByLabelText("PROJECT WORKSPACE") as HTMLSelectElement).disabled).toBe(false);
  expect(screen.getAllByRole("button", { name: "Ask CoForge" }).length).toBeGreaterThan(0);
});
it("never leaves Ask stuck when something unexpected fails before the request", async () => {
  settings = configured;
  vi.stubGlobal("crypto", {});
  const u = await signedIn();
  await submitQuestion(u);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect((screen.getByLabelText("PROJECT WORKSPACE") as HTMLSelectElement).disabled).toBe(false);
  expect(screen.queryByText("Reading the sources…")).toBeNull();
});
it("scrolls to the new answer, which comes first, not past the oldest one", async () => {
  settings = configured;
  const older = [question("q2", "Older two"), question("q3", "Older one")];
  override = (path, method) => {
    if (path.endsWith("/questions")) return method === "POST" ? answer(201, question("q1", "The new question")) : answer(200, older);
    return undefined;
  };
  const scrolled = recordScrolls();
  const u = await signedIn();
  await submitQuestion(u, "The new question");
  await screen.findByRole("heading", { name: "The new question" });
  await waitFor(() => expect(scrolled.length).toBeGreaterThan(0));
  const target = scrolled[scrolled.length - 1];
  expect(target.nextElementSibling?.className).toBe("answers");
  expect(target.nextElementSibling?.querySelector("h3")?.textContent).toBe("The new question");
  expect(document.documentElement.style.overflowAnchor).toBe("");
});
describe("copying without a clipboard API", () => {
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  const originalCommand = (document as any).execCommand;
  afterEach(() => {
    if (original) Object.defineProperty(navigator, "clipboard", original);
    else delete (navigator as any).clipboard;
    (document as any).execCommand = originalCommand;
  });
  async function invitation() {
    override = projectOwner;
    const u = await signedIn();
    await u.click(screen.getByRole("button", { name: "People" }));
    await u.click(await screen.findByRole("button", { name: "Create invitation link" }));
    await screen.findByRole("button", { name: "Copy invitation link" });
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    return u;
  }
  it("falls back to the browser's older copy command", async () => {
    const u = await invitation();
    (document as any).execCommand = vi.fn(() => true);
    await u.click(screen.getByRole("button", { name: "Copy invitation link" }));
    expect((document as any).execCommand).toHaveBeenCalledWith("copy");
    expect(document.querySelector(".copy-line .lucide-check")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("says so and selects the text when nothing could be copied", async () => {
    const u = await invitation();
    (document as any).execCommand = vi.fn(() => false);
    await u.click(screen.getByRole("button", { name: "Copy invitation link" }));
    expect((await screen.findByRole("alert")).textContent).toContain("copy it by hand");
    expect(document.querySelector(".copy-line .lucide-check")).toBeNull();
    expect(String(window.getSelection())).toContain("/?invite=abc");
  });
  it("says so when the clipboard API refuses too", async () => {
    const u = await invitation();
    Object.defineProperty(navigator, "clipboard", { value: { writeText: () => Promise.reject(new Error("denied")) }, configurable: true });
    await u.click(screen.getByRole("button", { name: "Copy invitation link" }));
    expect((await screen.findByRole("alert")).textContent).toContain("copy it by hand");
  });
});
it("creates another invitation link without leaving the page", async () => {
  override = projectOwner;
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "People" }));
  await u.click(await screen.findByRole("button", { name: "Create invitation link" }));
  await u.click(await screen.findByRole("button", { name: "Create another link" }));
  await u.click(await screen.findByRole("button", { name: "Create invitation link" }));
  await screen.findByRole("button", { name: "Copy invitation link" });
  expect(captured.filter((c) => c.path.endsWith("/invites") && c.method === "POST").length).toBe(2);
});
it("scrolls to a tool result when a failure, search hit or citation names it", async () => {
  const scrolled = recordScrolls();
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: /exec_command: boom/ }));
  await waitFor(() => expect(scrolled.some((e) => e.getAttribute("data-ordinal") === "3")).toBe(true));
  const target = scrolled.find((e) => e.getAttribute("data-ordinal") === "3")!;
  expect(target.closest(".tool-card")?.className).toContain("focused");
  expect((target.closest("details") as HTMLDetailsElement).open).toBe(true);
});
function newEvent() {
  events.push({ id: "e5", ordinal: 5, kind: "message", role: "user", content: "next one", timestamp: "", meta: {} });
  conversations[0] = { ...conversations[0], revision: 4, event_count: 5 };
}
it("keeps following when the reader is at the end", async () => {
  const scrolled = recordScrolls();
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("SQLite");
  await waitFor(() => expect(scrolled.length).toBeGreaterThan(0));
  scrolled.length = 0;
  newEvent();
  await screen.findByText("next one", {}, { timeout: 5000 });
  await waitFor(() => expect(scrolled.length).toBe(1));
  expect(scrolled[0].getAttribute("data-ordinal")).toBeNull();
  expect(screen.getByText(/Following latest/)).toBeTruthy();
}, 12000);
it("leaves a reader who scrolled up where they are when a new event arrives", async () => {
  const scrolled = recordScrolls();
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("SQLite");
  await waitFor(() => expect(scrolled.length).toBeGreaterThan(0));
  scrolled.length = 0;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => ({ top: 9000 }) as DOMRect);
  newEvent();
  await waitFor(() => expect(captured.some((c) => c.path.startsWith("/conversations/c1?") && c.path.includes("offset=0"))).toBe(true), { timeout: 5000 });
  await screen.findByText("next one");
  expect(scrolled).toEqual([]);
  expect(screen.queryByText(/Following latest/)).toBeNull();
}, 12000);
it("scrolls to a jumped-to event once, and later updates do not pull the reader back", async () => {
  const scrolled = recordScrolls();
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: "#4" }));
  await waitFor(() => expect(scrolled.filter((e) => e.getAttribute("data-ordinal") === "4").length).toBe(1));
  await screen.findByText("SQLite");
  await later(50, null);
  scrolled.length = 0;
  newEvent();
  await screen.findByText("next one", {}, { timeout: 5000 });
  await later(50, null);
  expect(scrolled).toEqual([]);
  expect(document.querySelector(".focused")?.getAttribute("data-ordinal")).toBe("4");
}, 12000);
it("keeps saying how many newer events there are, and takes the reader to them", async () => {
  let total = 81;
  const page = Array.from({ length: 40 }, (_, i) => ({ id: `r${i}`, ordinal: i + 1, kind: "message", role: "user", content: `row ${i + 1}`, timestamp: "", meta: {} }));
  override = (path) => {
    if (!path.startsWith("/conversations/c1?")) return undefined;
    const offset = /offset=(\d+)/.exec(path);
    return answer(200, { ...conversations[0], messages: page, offset: offset ? Number(offset[1]) : total - 40, total, has_more: !!offset });
  };
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("row 1");
  await u.click(screen.getByRole("button", { name: "Previous" }));
  await waitFor(() => expect(captured.some((c) => c.path.includes("offset=1&") || c.path.endsWith("offset=1"))).toBe(true));
  await later(30, null);
  expect(screen.queryByRole("button", { name: /Jump to latest/ })).toBeNull();
  total = 83;
  conversations[0] = { ...conversations[0], revision: 4, event_count: 83 };
  expect(await screen.findByRole("button", { name: /2 newer events. Jump to latest/ }, { timeout: 5000 })).toBeTruthy();
  await later(3300, null); // The page refetches and its total catches up. The notice must stay.
  const before = captured.length;
  await u.click(screen.getByRole("button", { name: /2 newer events. Jump to latest/ }));
  await waitFor(() => expect(captured.slice(before).some((c) => c.path.includes("tail=true"))).toBe(true));
  await waitFor(() => expect(screen.queryByRole("button", { name: /Jump to latest/ })).toBeNull());
}, 15000);
const clip = (event: any, chars: number) => ({ ...event, clipped: true, content_chars: chars });
it("loads the rest of a long message on request", async () => {
  events[3] = clip(events[3], 60000);
  override = (path) => (path.endsWith("/messages/e4") ? answer(200, { message: { ...baseEvents[3], content: "the part past the cut" }, conversation: row }) : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  expect(await screen.findByText("Long message, showing the start.")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "Show all 60,000 characters" }));
  expect(await screen.findByText("the part past the cut")).toBeTruthy();
  expect(screen.queryByText("Long message, showing the start.")).toBeNull();
});
it("loads the whole message when a citation or search hit lands on a clipped one", async () => {
  events[3] = clip(events[3], 60000);
  override = (path) => (path.endsWith("/messages/e4") ? answer(200, { message: { ...baseEvents[3], content: "the quote past the cut" }, conversation: row }) : undefined);
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: "#4" }));
  expect(await screen.findByText("the quote past the cut")).toBeTruthy();
});
it("shows a long session marker in full on request and says it is cut until then", async () => {
  events.push(clip({ id: "e5", ordinal: 5, kind: "event", role: "system", tool_name: "compaction_summary", content: "c".repeat(20000), timestamp: "", meta: {} }, 30000));
  override = (path) => (path.endsWith("/messages/e5") ? answer(200, { message: { ...events[4], content: "the end of the recap" }, conversation: row }) : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await u.click(await screen.findByRole("button", { name: "Show all 30,000 characters" }));
  expect(await screen.findByText("the end of the recap")).toBeTruthy();
});
it("opens a long marker when a jump lands on it", async () => {
  events.push({ id: "e5", ordinal: 5, kind: "event", role: "system", tool_name: "compaction_summary", content: "c".repeat(500), timestamp: "", meta: {} });
  summary = { digest: { ...digest, latest_reply: { ordinal: 5, text: "marker" } }, ai: null };
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: /marker/ }));
  await waitFor(() => expect((document.querySelector(".event-marker.focused details") as HTMLDetailsElement)?.open).toBe(true));
});
it("offers Resume only on the person's own paused computer", async () => {
  connections = [{ id: "theirs", owner_id: "u_weiwei", name: "Their laptop", state: "paused", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" },
                 { id: "mine", owner_id: "u_sophia", name: "My laptop", state: "paused", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" },
                 { id: "running", owner_id: "u_weiwei", name: "Their desktop", state: "active", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" }];
  override = projectOwner;
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  const card = (name: string) => screen.getByRole("heading", { name }).closest("article")!;
  expect(within(card("Their laptop")).queryByRole("button", { name: "Resume" })).toBeNull();
  expect(within(card("Their laptop")).getByText("Only Weiwei Wu can resume it.")).toBeTruthy();
  expect(within(card("Their laptop")).getByRole("button", { name: "Revoke" })).toBeTruthy();
  expect(within(card("Their desktop")).getByRole("button", { name: "Pause" })).toBeTruthy();
  await u.click(within(card("My laptop")).getByRole("button", { name: "Resume" }));
  await waitFor(() => expect(captured.find((c) => c.path === "/connections/mine")?.data).toEqual({ state: "active" }));
});
it("registers Claude Code for every project, and shows only the steps a credential can do", async () => {
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  await u.click(screen.getByRole("button", { name: "Connect a computer" }));
  const dialog = screen.getByRole("dialog");
  await u.type(within(dialog).getByLabelText("Computer name"), "Laptop");
  await u.click(within(dialog).getByLabelText(/Lets my assistant/));
  await u.click(within(dialog).getByRole("button", { name: "Create credential" }));
  await within(dialog).findByText("cf_agent_shown_once");
  expect(within(dialog).getByText(/coforge.py share/)).toBeTruthy();
  expect(within(dialog).queryByText(/mcp add/)).toBeNull();
  cleanup();
  const again = await signedIn();
  await again.click(screen.getByRole("button", { name: "Computers" }));
  await again.click(screen.getByRole("button", { name: "Connect a computer" }));
  const second = screen.getByRole("dialog");
  await again.type(within(second).getByLabelText("Computer name"), "Laptop");
  await again.click(within(second).getByLabelText(/Can share chats/));
  await again.click(within(second).getByRole("button", { name: "Create credential" }));
  await within(second).findByText("cf_agent_shown_once");
  expect(within(second).queryByText(/coforge.py share/)).toBeNull();
  expect(within(second).getByText(/claude mcp add coforge --scope user --/)).toBeTruthy();
});
it("drops a selected source a teammate unshared, instead of sending it unseen", async () => {
  settings = configured;
  conversations = [{ ...row }, { ...row, id: "c2", title: "Other chat" }];
  override = (path, method) => (path.endsWith("/questions") && method === "POST" ? answer(201, question("q1", "Why?")) : undefined);
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  const sources = screen.getByLabelText("Question sources") as HTMLSelectElement;
  await u.selectOptions(sources, "c2");
  conversations = [{ ...row }];
  await waitFor(() => expect(sources.value).toBe("all"), { timeout: 5000 });
  await u.type(screen.getByLabelText("What would you like to understand?"), "Why?");
  await u.click(screen.getAllByRole("button", { name: "Ask CoForge" }).find((e) => e.className === "primary")!);
  await waitFor(() => expect(captured.find((c) => c.path.endsWith("/questions") && c.method === "POST")?.data.conversation_ids).toEqual([]));
}, 12000);
it("keeps the session and shows an error when the page cannot load", async () => {
  sessionStorage.setItem("context-token", "cf_session_x");
  override = (path) => (path === "/auth/config" ? answer(502, { detail: "Bad gateway" }) : undefined);
  render(<App />);
  await waitFor(() => expect(captured.some(call => call.path === "/auth/config")).toBe(true));
  await act(async () => { window.dispatchEvent(new Event("online")); });
  expect(await screen.findByText("Reconnecting to CoForge…")).toBeTruthy();
  expect(sessionStorage.getItem("context-token")).toBe("cf_session_x");
  expect(screen.queryByText(/Continue as/)).toBeNull();
  expect(screen.queryByText(/not configured/)).toBeNull();
  override = null;
  await act(async () => { window.dispatchEvent(new Event("online")); });
  expect(await screen.findByRole("button", { name: "Sync design" })).toBeTruthy();
  expect(screen.queryByText("Reconnecting to CoForge…")).toBeNull();
  cleanup();
  override = (path) => (path === "/me" ? answer(500, { detail: "Database is locked" }) : undefined);
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Database is locked");
  expect(sessionStorage.getItem("context-token")).toBe("cf_session_x");
  cleanup();
  override = (path) => (path === "/me" ? answer(401, { detail: "Your sign-in has expired. Sign in again." }) : undefined);
  render(<App />);
  await screen.findByRole("heading", { name: "Sign in to your team." });
  expect(sessionStorage.getItem("context-token")).toBeNull();
});
it("retries a failed project list, and never offers to create a project because of the failure", async () => {
  let failing = true;
  override = (path) => (path === "/workspaces" && failing ? answer(500, { detail: "Database is locked" }) : undefined);
  sessionStorage.setItem("context-token", "cf_session_x");
  const u = userEvent.setup();
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Database is locked");
  expect(screen.queryByRole("button", { name: "Create project" })).toBeNull();
  failing = false;
  await u.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(screen.queryByRole("alert")).toBeNull();
});
it("moves someone removed from a project out of it, and offers to create one only when none is left", async () => {
  let removed = false;
  override = (path) => {
    if (path === "/workspaces") return answer(200, twoProjects);
    if (path.startsWith("/workspaces/w1/") && removed) return answer(403, { detail: "Workspace access denied" });
    if (path.startsWith("/workspaces/w9/")) return answer(200, path.endsWith("/answering") ? settings : []);
    return undefined;
  };
  const u = await signedIn();
  removed = true;
  await u.click(screen.getByRole("button", { name: "Refresh project" }));
  expect(await screen.findByText("You no longer have access to that project.")).toBeTruthy();
  const select = screen.getByLabelText("PROJECT WORKSPACE") as HTMLSelectElement;
  await waitFor(() => expect(select.value).toBe("w9"));
  expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Joined project"]);
  expect(screen.queryByText("Sync design")).toBeNull();
  expect(screen.queryByText("Workspace access denied")).toBeNull();
});
it("returns to sign-in with a reason when a session expires while the page is open", async () => {
  let expired = false;
  override = (path) => (path.startsWith("/workspaces/w1/") && expired ? answer(401, { detail: "Your sign-in has expired. Sign in again." }) : undefined);
  const u = await signedIn();
  expired = true;
  await u.click(screen.getByRole("button", { name: "Refresh project" }));
  await screen.findByRole("heading", { name: "Sign in to your team." });
  expect(screen.getByRole("alert").textContent).toContain("Your sign-in has expired");
  expect(sessionStorage.getItem("context-token")).toBeNull();
});
it("names people who left the project, and labels tool output as tool output", async () => {
  settings = configured;
  const cited = { source_id: "S1", conversation_id: "c1", message_id: "e3", title: "Sync design", role: "tool", ordinal: 3, quote: "boom", content_hash: "h", source_revision: 3 };
  conversations = [{ ...row, owner_id: "u_gone", owner_name: "Someone Who Left", message_count: 1 }];
  override = (path, method) => {
    if (path.endsWith("/questions") && method === "GET") return answer(200, [question("q1", "Why?", { user_id: "u_also_gone", user_name: "Another Person", citations: [cited] })]);
    if (path.endsWith("/messages/e3")) return answer(200, { conversation: row, message: { ...baseEvents[2], content: "boom" } });
    return undefined;
  };
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  expect(await screen.findByText(/Another Person asked/)).toBeTruthy();
  expect(screen.getByText("1 message · Someone Who Left")).toBeTruthy();
  expect(screen.getByText("Tool output · event 3")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: /S1 Sync design/ }));
  expect(await within(screen.getByRole("dialog")).findByText(/Tool output · #3/)).toBeTruthy();
});
it("shows a failed evidence load inside its dialog, and leaves nothing behind when it closes", async () => {
  settings = configured;
  const cited = { source_id: "S1", conversation_id: "c1", message_id: "e3", title: "Sync design", role: "assistant", ordinal: 3, quote: "boom", content_hash: "h", source_revision: 3 };
  override = (path, method) => {
    if (path.endsWith("/questions") && method === "GET") return answer(200, [question("q1", "Why?", { citations: [cited] })]);
    if (path.endsWith("/messages/e3")) return answer(404, { detail: "Source message not found" });
    return undefined;
  };
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await u.click(await screen.findByRole("button", { name: /S1 Sync design/ }));
  const dialog = screen.getByRole("dialog");
  expect(await within(dialog).findByText("Source message not found")).toBeTruthy();
  expect(within(dialog).queryByText(/Loading the source message/)).toBeNull();
  await u.keyboard("{Escape}");
  expect(screen.queryByText("Source message not found")).toBeNull();
});
it("clears a summary error once a later load works, and offers a retry when history will not load", async () => {
  let failing = true;
  override = (path) => {
    if (path.endsWith("/summary") && failing) return answer(500, { detail: "Summary failed" });
    if (path.startsWith("/conversations/c1?") && failing) return answer(500, { detail: "History failed" });
    return undefined;
  };
  const u = await openConversation();
  expect(await screen.findByText("Summary failed")).toBeTruthy();
  failing = false;
  await u.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("The team is choosing storage for sync.")).toBeTruthy();
  expect(screen.queryByText("Summary failed")).toBeNull();
  cleanup();
  failing = true;
  const again = await openConversation();
  await again.click(screen.getByRole("tab", { name: /Full history/ }));
  expect((await screen.findAllByText("History failed")).length).toBeGreaterThan(0);
  expect(screen.queryByText("Loading source messages…")).toBeNull();
  failing = false;
  await again.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("SQLite")).toBeTruthy();
  expect(screen.queryByText("History failed")).toBeNull();
});
it("clears an old error when Show all works on a retry", async () => {
  let failing = true;
  override = (path) => (path.includes("/messages/") && failing ? answer(500, { detail: "Output failed" }) : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await u.click(await screen.findByRole("button", { name: "Show all 90,000 characters" }));
  expect(await screen.findByText("Output failed")).toBeTruthy();
  failing = false;
  await u.click(screen.getByRole("button", { name: "Show all 90,000 characters" }));
  expect(await screen.findByText("FULL OUTPUT")).toBeTruthy();
  expect(screen.queryByText("Output failed")).toBeNull();
});
it("shows an import error once in its dialog", async () => {
  override = (path, method) => (path.endsWith("/conversations/import") && method === "POST" ? answer(422, { detail: "Unsupported export." }) : undefined);
  const u = await signedIn();
  await importExport(u);
  expect((await within(screen.getByRole("dialog")).findAllByText("Unsupported export.")).length).toBe(1);
});
it("shows a failed removal inside its dialog", async () => {
  override = (path, method) => (method === "DELETE" && path.includes("/members/") ? answer(500, { detail: "Database is locked" }) : projectOwner(path));
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "People" }));
  await u.click(await screen.findByRole("button", { name: "Remove access" }));
  const dialog = screen.getByRole("dialog");
  await u.click(within(dialog).getByRole("button", { name: "Remove project access" }));
  expect(await within(dialog).findByText("Database is locked")).toBeTruthy();
});
it("says a failed search inside chats failed, instead of that nothing matches", async () => {
  override = (path) => (path.includes("/history/search") ? answer(500, { detail: "Database is locked" }) : undefined);
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), "zzz-nothing");
  expect(await screen.findByText(/Searching inside chats failed/, {}, { timeout: 3000 })).toBeTruthy();
  expect(screen.queryByText("Try another search.")).toBeNull();
});
it("shows the newest search in a chat when replies arrive out of order, and a late one reopens nothing", async () => {
  const slow = deferred();
  const result = (text: string) => answer(200, { results: [{ id: text, conversation_id: "c1", ordinal: 4, role: "assistant", kind: "message", title: "Sync design", provider: "codex", owner_id: "u_weiwei", owner_name: "Weiwei Wu", snippet: `result for ${text}` }] });
  override = (path) => {
    if (path.includes("q=first")) return slow.promise;
    if (path.includes("q=second")) return result("second");
    return undefined;
  };
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  const box = await screen.findByRole("textbox", { name: "Search this conversation" });
  await u.type(box, "first{Enter}");
  await u.clear(box);
  await u.type(box, "second{Enter}");
  await screen.findByText("result for second");
  slow.release(result("first"));
  await later(30, null);
  expect(screen.queryByText("result for first")).toBeNull();
  expect(screen.getByText("result for second")).toBeTruthy();
});
it("does not poll from a hidden tab, picks up again when shown, and fetches answers only for the Ask page", async () => {
  const hidden = Object.getOwnPropertyDescriptor(document, "hidden");
  const u = await signedIn();
  expect(captured.some((c) => c.path.endsWith("/questions"))).toBe(false);
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  const before = captured.length;
  try {
    await later(3300, null);
    expect(captured.length).toBe(before);
  } finally {
    if (hidden) Object.defineProperty(document, "hidden", hidden);
    else delete (document as any).hidden;
  }
  document.dispatchEvent(new Event("visibilitychange"));
  await waitFor(() => expect(captured.length).toBeGreaterThan(before));
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await waitFor(() => expect(captured.some((c) => c.path.endsWith("/questions"))).toBe(true));
}, 8000);
it("uses share wording on a team server and plain words when the network or server fails", async () => {
  conversations = [];
  const u = await signedIn0();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  expect(await screen.findByRole("heading", { name: "Share a source first." })).toBeTruthy();
  expect(screen.queryByText(/attached/i)).toBeNull();
  cleanup();
  conversations = [{ ...row }];
  override = (path, method) => {
    if (path.endsWith("/summary") && method === "POST") throw new TypeError("Failed to fetch");
    return undefined;
  };
  settings = configured;
  summary = { digest, ai: null };
  const v = await openConversation();
  await v.click(await screen.findByRole("button", { name: "Generate AI summary" }));
  expect(await screen.findByText(/CoForge could not confirm this request/)).toBeTruthy();
  override = (path, method) => (path.endsWith("/summary") && method === "POST" ? answer(500, {}) : undefined);
  await v.click(screen.getByRole("button", { name: "Generate AI summary" }));
  expect(await screen.findByText(/The server could not finish this \(500\)/)).toBeTruthy();
});
it("comes back to the project in use after a reload", async () => {
  sessionStorage.setItem("coforge-project", "w9");
  override = (path) => {
    if (path === "/workspaces") return answer(200, twoProjects);
    if (path.startsWith("/workspaces/w9/")) return answer(200, path.endsWith("/answering") ? settings : []);
    return undefined;
  };
  sessionStorage.setItem("context-token", "cf_session_x");
  render(<App />);
  const select = (await screen.findByLabelText("PROJECT WORKSPACE")) as HTMLSelectElement;
  await waitFor(() => expect(select.value).toBe("w9"));
});
it("starts a new view at its top", async () => {
  const u = await signedIn();
  document.documentElement.scrollTop = 700;
  await u.click(screen.getByRole("button", { name: "Sync design" }));
  await screen.findByRole("tab", { name: /Summary/ });
  expect(document.documentElement.scrollTop).toBe(0);
});
it("says edits come from edit tools, marks ones that failed, and claims no checking for a summary without citations", async () => {
  summary = {
    digest: { ...digest, files: [{ path: "src/failed.py", count: 2, failed: 2, ordinal: 2 }, { path: "src/edited.py", count: 1, failed: 0, ordinal: 3 }], files_total: 2, files_edited: 1 },
    ai: { ...ai, goals: [], assumptions: [], coverage: "It cites no events, so nothing in it was checked." },
  };
  await openConversation();
  expect(await screen.findByText("files edited")).toBeTruthy();
  expect(screen.getByText(/src\/failed\.py ×2 · edit failed/)).toBeTruthy();
  expect(screen.getByText(/From edit tools/)).toBeTruthy();
  const note = screen.getByText(/nothing in it was checked/).textContent || "";
  expect(note).not.toContain("conclusions are not checked");
});
it("exposes the selected filter and page to assistive technology", async () => {
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  expect((await screen.findByRole("button", { name: "Everything" })).getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByRole("button", { name: "Messages" }).getAttribute("aria-pressed")).toBe("false");
  expect(screen.getByRole("button", { name: "Conversations" }).getAttribute("aria-current")).toBe("page");
});

describe("a dialog closes only on a click that stays outside it", () => {
  function shown() {
    const closed = vi.fn();
    render(
      <Dialog title="Set up" onClose={closed}>
        <code>cf_agent_one_time</code>
      </Dialog>,
    );
    return { closed, overlay: document.querySelector(".overlay")!, inside: screen.getByText("cf_agent_one_time") };
  }
  it("stays open when a text selection is dragged past its edge", () => {
    const { closed, overlay, inside } = shown();
    // What a browser sends: the click goes to the common ancestor, which is the overlay.
    fireEvent.mouseDown(inside);
    fireEvent.mouseUp(overlay);
    fireEvent.click(overlay);
    expect(closed).not.toHaveBeenCalled();
    expect(screen.getByText("cf_agent_one_time")).toBeTruthy();
  });
  it("stays open when a drag starts outside and ends inside", () => {
    const { closed, overlay, inside } = shown();
    fireEvent.mouseDown(overlay);
    fireEvent.mouseUp(inside);
    fireEvent.click(overlay);
    expect(closed).not.toHaveBeenCalled();
  });
  it("closes on a real click outside, and an earlier drag does not count against it", () => {
    const { closed, overlay, inside } = shown();
    fireEvent.mouseDown(inside);
    fireEvent.mouseUp(overlay);
    fireEvent.click(overlay);
    fireEvent.mouseDown(overlay);
    fireEvent.mouseUp(overlay);
    fireEvent.click(overlay);
    expect(closed).toHaveBeenCalledTimes(1);
  });
});
const PASTED = "First line of my note\nSecond line\n    indented third\ndef __init__(self, *args, **kwargs):\n# a shell comment\n1. x\n7. y";
it("shows what a person typed exactly, and still formats what an assistant wrote", () => {
  const { container } = render(
    <>
      <MessageCard message={{ id: "h", ordinal: 1, kind: "message", role: "user", content: PASTED } as Message} provider="codex" />
      <MessageCard message={{ id: "a", ordinal: 2, kind: "message", role: "assistant", content: "I suggest **SQLite**." } as Message} provider="codex" />
    </>,
  );
  const human = container.querySelector(".message-card.user")!;
  expect(human.querySelector(".human-text")!.textContent).toBe(PASTED);
  expect(human.querySelector("strong, h1, ol, em")).toBeNull();
  expect(container.querySelector(".message-card.assistant strong")!.textContent).toBe("SQLite");
});
it("shows cited text unformatted, whatever kind of event it is, so a quote can be checked against it", () => {
  const diff = "diff --git a/app.py b/app.py\n-def old(**kwargs):\n+def new(**kwargs):\n    return __name__\n\n# trailing comment\n";
  const { container } = render(
    <>
      <MessageCard exact message={{ id: "t", ordinal: 3, kind: "tool_result", role: "tool", content: diff } as Message} provider="codex" />
      <MessageCard exact message={{ id: "a", ordinal: 4, kind: "message", role: "assistant", content: "Use __name__ here" } as Message} provider="codex" />
    </>,
  );
  const shown = [...container.querySelectorAll("pre")].map((element) => element.textContent);
  expect(shown).toEqual([diff, "Use __name__ here"]);
  expect(container.querySelector("strong, h1, .rendered")).toBeNull();
});
it("opens tool evidence from an answer as exact text", async () => {
  settings = configured;
  const log = "Traceback\n  __init__ failed\n# not a heading";
  override = (path, method) => {
    if (path.endsWith("/questions") && method === "POST")
      return answer(201, question("q1", "Why?", { citations: [{ source_id: "S1", conversation_id: "c1", message_id: "e3", title: "Sync design", role: "tool", ordinal: 3, quote: "__init__ failed", content_hash: "h", source_revision: 3 }] }));
    if (path.includes("/messages/")) return answer(200, { message: { ...events[2], content: log, content_hash: "h", clipped: false }, conversation: row });
    return undefined;
  };
  const u = await signedIn();
  await submitQuestion(u);
  await u.click(await screen.findByRole("button", { name: /S1 Sync design/ }));
  const dialog = screen.getByRole("dialog");
  expect((await within(dialog).findByText(/Traceback/, { selector: "pre" })).textContent).toBe(log);
  expect(dialog.querySelector("h1, strong.rendered")).toBeNull();
});
it("can retry a failed page, which clicking the same button again would not", async () => {
  let failing = false;
  override = (path) => (path.startsWith("/conversations/c1?") && failing ? answer(500, { detail: "Page failed" }) : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("SQLite");
  failing = true;
  await u.click(screen.getByRole("button", { name: "Everything" }));
  await u.click(screen.getByRole("button", { name: "Messages" }));
  expect(await screen.findByText("Page failed")).toBeTruthy();
  failing = false;
  const before = captured.filter((c) => c.path.startsWith("/conversations/c1?")).length;
  await u.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(captured.filter((c) => c.path.startsWith("/conversations/c1?")).length).toBeGreaterThan(before));
  await waitFor(() => expect(screen.queryByText("Page failed")).toBeNull());
});
it("searches a chat with a long paste instead of refusing it, and a good search clears an old error", async () => {
  let failing = true;
  override = (path) => (path.includes("/history/search") && failing ? answer(500, { detail: "Search failed" }) : undefined);
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  const box = await screen.findByRole("textbox", { name: "Search this conversation" });
  fireEvent.change(box, { target: { value: "Traceback ".repeat(40) } });
  fireEvent.submit(box.closest("form")!);
  expect(await screen.findByText("Search failed")).toBeTruthy();
  const sent = new URL("http://x" + captured.filter((c) => c.path.includes("/history/search")).at(-1)!.path).searchParams.get("q")!;
  expect(sent.length).toBeLessThanOrEqual(200);
  failing = false;
  fireEvent.submit(box.closest("form")!);
  expect(await screen.findByText("1 match")).toBeTruthy();
  expect(screen.queryByText("Search failed")).toBeNull();
});
it("does not present a search's limit as the number of matches", async () => {
  const many = (limit: number) => Array.from({ length: limit }, (_, index) => ({ id: "r" + index, conversation_id: "c1", ordinal: index + 1, role: "assistant", kind: "message", title: "Sync design", provider: "codex", owner_id: "u_weiwei", owner_name: "Weiwei Wu", snippet: "sqlite " + index }));
  override = (path) => {
    if (!path.includes("/history/search")) return undefined;
    return answer(200, { results: many(Number(new URL("http://x" + path).searchParams.get("limit"))) });
  };
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), "sqlite");
  expect(await screen.findByText(/first 15, there may be more/, {}, { timeout: 3000 })).toBeTruthy();
  await u.clear(screen.getByRole("textbox", { name: "Search shared conversations" }));
  await u.click(screen.getByRole("button", { name: "Sync design" }));
  await u.click(await screen.findByRole("tab", { name: /Full history/ }));
  await u.type(await screen.findByRole("textbox", { name: "Search this conversation" }), "sqlite{Enter}");
  expect(await screen.findByText(/First 30 matches.*There may be more/)).toBeTruthy();
  expect(screen.queryByText("30 matches")).toBeNull();
});
it("keeps an invitation through a brief failure, so Retry joins", async () => {
  window.history.replaceState(null, "", "/?invite=goodcode1234");
  sessionStorage.setItem("context-token", "cf_session_x");
  let failing = true;
  override = (path) => {
    if (path === "/invites/accept") return failing ? answer(500, { detail: "Database is locked" }) : answer(200, twoProjects[1]);
    if (path === "/workspaces") return answer(200, failing ? [twoProjects[0]] : twoProjects);
    return undefined;
  };
  const u = userEvent.setup();
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Database is locked");
  expect(window.location.search).toBe("?invite=goodcode1234");
  failing = false;
  await u.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("You joined Joined project.")).toBeTruthy();
  expect(window.location.search).toBe("");
});
it("does not call opening your own used invitation an error", async () => {
  window.history.replaceState(null, "", "/?invite=goodcode1234");
  sessionStorage.setItem("context-token", "cf_session_x");
  override = (path) => {
    if (path === "/invites/accept") return answer(200, { ...twoProjects[1], already_member: true });
    if (path === "/workspaces") return answer(200, twoProjects);
    return undefined;
  };
  render(<App />);
  expect(await screen.findByText("You're already in Joined project.")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});
it("leaves a failed action's error behind on other views, and does not offer to retry what it won't", async () => {
  settings = configured;
  override = (path, method) => {
    if (path.endsWith("/questions") && method === "POST") return answer(409, { detail: "An answer is already being generated." });
    return projectOwner(path);
  };
  const u = await signedIn();
  await submitQuestion(u);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("already being generated");
  expect(within(alert).getByRole("button", { name: "Dismiss" })).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "People" }));
  expect(screen.queryByText(/already being generated/)).toBeNull();
});
it("keeps what was typed while an answer was being written", async () => {
  settings = configured;
  const held = deferred();
  override = (path, method) => (path.endsWith("/questions") && method === "POST" ? held.promise : undefined);
  const u = await signedIn();
  await submitQuestion(u, "First question");
  const box = screen.getByLabelText("What would you like to understand?") as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "A draft of the next one" } });
  held.release(answer(201, question("q1", "First question")));
  expect(await screen.findByText("Because.")).toBeTruthy();
  expect(box.value).toBe("A draft of the next one");
  await u.click(screen.getByRole("button", { name: "Ask a follow-up" }));
  expect(box.value).toBe("A draft of the next one");
});
it("empties the question box after an answer when nothing else was typed", async () => {
  settings = configured;
  override = (path, method) => (path.endsWith("/questions") && method === "POST" ? answer(201, question("q1", "First question")) : undefined);
  const u = await signedIn();
  await submitQuestion(u, "First question");
  expect(await screen.findByText("Because.")).toBeTruthy();
  expect((screen.getByLabelText("What would you like to understand?") as HTMLTextAreaElement).value).toBe("");
});
it("does not make a project that failed to load look empty", async () => {
  let failing = true;
  override = (path) => (failing && (path.endsWith("/conversations") || path.endsWith("/members")) ? answer(500, { detail: "Database is locked" }) : undefined);
  sessionStorage.setItem("context-token", "cf_session_x");
  const u = userEvent.setup();
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Database is locked");
  expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
  expect(screen.queryByText("Share your first conversation.")).toBeNull();
  expect(screen.queryByText("shared conversations")).toBeNull();
  failing = false;
  await u.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(screen.getByText("shared conversations")).toBeTruthy();
});
it("does not say a chat is uploading when it is paused or its computer has gone quiet", async () => {
  conversations = [{ ...row, state: "paused", source_event_total: 100, event_count: 2 }];
  await openConversation();
  expect(await screen.findByText(/2 of 100 events arrived before this stopped/)).toBeTruthy();
  expect(screen.queryByText(/uploading/)).toBeNull();
  cleanup();
  conversations = [{ ...row, source_event_total: 100, event_count: 2, checked_at: "2026-01-01T00:00:00Z" }];
  await openConversation();
  expect(await screen.findByText(/2 of 100 events arrived before this stopped/)).toBeTruthy();
  cleanup();
  conversations = [{ ...row, source_event_total: 100, event_count: 2, checked_at: new Date().toISOString() }];
  await openConversation();
  expect(await screen.findByText(/uploading 2 of 100 events/)).toBeTruthy();
});
it("gives someone already connected the assistant commands, with no new credential", async () => {
  connections = [{ id: "d9", owner_id: "u_sophia", name: "Old laptop", state: "active", can_capture: true, can_read_history: true, last_seen_at: null, created_at: "" }];
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Connect your assistant" }));
  expect(await screen.findByText(/claude mcp add coforge --scope user/)).toBeTruthy();
  expect(screen.getByText(/codex mcp add coforge/)).toBeTruthy();
  expect(captured.some((c) => c.path.endsWith("/connections") && c.method === "POST")).toBe(false);
});
it("lists a working credential that has no share or read access, so it can be found and revoked", async () => {
  connections = [{ id: "d8", owner_id: "u_sophia", name: "Made with the API", state: "active", can_capture: false, can_read_history: false, read_context: true, last_seen_at: null, created_at: "" }];
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  expect(await screen.findByText("Made with the API")).toBeTruthy();
  expect(screen.getByText("Reads confirmed context")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "Revoke" }));
  await waitFor(() => expect(captured.find((c) => c.path === "/connections/d8")?.data).toEqual({ state: "revoked" }));
});
it("announces a successful copy to a screen reader", async () => {
  override = projectOwner;
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "People" }));
  await u.click(await screen.findByRole("button", { name: "Create invitation link" }));
  await screen.findByRole("button", { name: "Copy invitation link" });
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText: async () => undefined } });
  fireEvent.click(screen.getByRole("button", { name: "Copy invitation link" }));
  expect(await screen.findByText("Copied invitation link")).toBeTruthy();
  expect(screen.getByText("Copied invitation link").getAttribute("role")).toBe("status");
});
it("does not parse an unchanged message again when the project poll re-renders the page", () => {
  expect((Rendered as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
});

// ---- A dialog belongs to the project it was opened in ------------------------------
function removedFromFirstProject() {
  const state = { removed: false };
  override = (path) => {
    if (path === "/workspaces") return answer(200, twoProjects);
    if (path.startsWith("/workspaces/w1/") && state.removed) return answer(403, { detail: "Workspace access denied" });
    if (path.startsWith("/workspaces/w9/")) return answer(200, path.endsWith("/answering") ? settings : []);
    return undefined;
  };
  return state;
}
it("closes the import dialog when its project goes away, and never shares the export with another project", async () => {
  const state = removedFromFirstProject();
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Share a conversation" }));
  await u.click(screen.getByRole("button", { name: "Import an export" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("want to share its visible messages with CoForge team.");
  await u.type(within(dialog).getByLabelText("Conversation title"), "My export");
  fireEvent.change(within(dialog).getByLabelText("Or paste the JSON"), { target: { value: '{"messages":[{"role":"user","content":"hi"}]}' } });
  await u.click(within(dialog).getByRole("checkbox"));
  state.removed = true;
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 5000 });
  expect((screen.getByLabelText("PROJECT WORKSPACE") as HTMLSelectElement).value).toBe("w9");
  expect(screen.getByText("You no longer have access to that project.")).toBeTruthy();
  expect(captured.some((c) => c.path.endsWith("/conversations/import"))).toBe(false);
  await u.click(screen.getAllByRole("button", { name: "Share a conversation" })[0]);
  await u.click(screen.getByRole("button", { name: "Import an export" }));
  const fresh = screen.getByRole("dialog");
  expect((within(fresh).getByLabelText("Or paste the JSON") as HTMLTextAreaElement).value).toBe("");
  expect((within(fresh).getByLabelText("Conversation title") as HTMLInputElement).value).toBe("");
  expect((within(fresh).getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
  expect(fresh.textContent).toContain("want to share its visible messages with Joined project.");
}, 10000);
it("closes the credential dialog when its project goes away, and creates nothing in another project", async () => {
  const state = removedFromFirstProject();
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  await u.click(await screen.findByRole("button", { name: "Connect a computer" }));
  await u.type(within(screen.getByRole("dialog")).getByLabelText("Computer name"), "Carol laptop");
  state.removed = true;
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 5000 });
  expect(captured.some((c) => c.path.endsWith("/connections") && c.method === "POST")).toBe(false);
}, 10000);
it("does not bring a dialog back after a session expires and someone signs in", async () => {
  conversations = [{ ...row, owner_id: "u_sophia" }];
  let expired = false;
  override = (path) => (path.startsWith("/workspaces/w1/") && expired ? answer(401, { detail: "Your sign-in has expired. Sign in again." }) : undefined);
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: "Manage sharing" }));
  expect(screen.getByRole("dialog", { name: "Manage conversation sharing" })).toBeTruthy();
  expired = true;
  await screen.findByRole("heading", { name: "Sign in to your team." }, { timeout: 5000 });
  expired = false;
  await u.type(screen.getByLabelText("Email"), "someone@example.com");
  await u.type(screen.getByLabelText("Password"), "right-password");
  await u.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByRole("button", { name: "Sync design" });
  expect(screen.queryByRole("dialog")).toBeNull();
}, 10000);

// ---- Links into the sharer's computer ---------------------------------------------
it("shows a link to a path on the sharer's computer as text, and keeps real links", () => {
  render(<Rendered text={"See [App.tsx](/Users/name/project/src/App.tsx#L10), [the doc](docs/x.md), [a line](src/App.tsx:10), [gone](file:///Users/name/x) and [the site](https://example.com/a) or <mailto:a@example.com>."} />);
  for (const label of ["App.tsx", "the doc", "a line", "gone"]) {
    const element = screen.getByText(label);
    expect(element.tagName).toBe("SPAN");
    expect(element.closest("a")).toBeNull();
  }
  expect(screen.getByText("App.tsx").getAttribute("title")).toBe("/Users/name/project/src/App.tsx#L10");
  const real = screen.getByRole("link", { name: "the site" });
  expect(real.getAttribute("href")).toBe("https://example.com/a");
  expect(real.getAttribute("target")).toBe("_blank");
  expect(screen.getByRole("link", { name: "mailto:a@example.com" }).getAttribute("href")).toBe("mailto:a@example.com");
});

// ---- Short searches ---------------------------------------------------------------
it.each(["登录", "db", "CI", "q"])("searches inside chats for the short query %s", async (term) => {
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), term);
  expect(await screen.findByText("Found inside shared chats", {}, { timeout: 3000 })).toBeTruthy();
  const searched = captured.filter((c) => c.path.includes("/history/search")).at(-1)!.path;
  expect(new URLSearchParams(searched.split("?")[1]).get("q")).toBe(term);
  expect(screen.queryByText("Try another search.")).toBeNull();
});
it("sends no search for an empty or blank box", async () => {
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), "   ");
  await later(450, null);
  expect(captured.some((c) => c.path.includes("/history/search"))).toBe(false);
});

// ---- Answers that go away ---------------------------------------------------------
it("stops following up on an answer once it is gone, and says which answer it is following", async () => {
  settings = configured;
  let listed = [question("q2", "Newer?"), question("q1", "Older?")];
  override = (path, method) => (path.endsWith("/questions") && method === "GET" ? answer(200, listed) : undefined);
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  await screen.findByText("Older?");
  const followUps = screen.getAllByRole("button", { name: "Ask a follow-up" });
  await u.click(followUps[1]);
  expect(screen.getByText(/Following up on an earlier answer/)).toBeTruthy();
  await u.click(followUps[0]);
  expect(screen.getByText(/Following up on the last answer/)).toBeTruthy();
  listed = [];
  await waitFor(() => expect(screen.queryByText(/Following up on/)).toBeNull(), { timeout: 5000 });
  await u.type(screen.getByLabelText("What would you like to understand?"), "Next question");
  const reply = question("q3", "Next question");
  override = (path, method) => (path.endsWith("/questions") && method === "POST" ? answer(201, reply) : path.endsWith("/questions") ? answer(200, listed) : undefined);
  await u.click(screen.getAllByRole("button", { name: "Ask CoForge" }).find((e) => e.className === "primary")!);
  await waitFor(() => expect(captured.find((c) => c.path.endsWith("/questions") && c.method === "POST")?.data.previous_question_id).toBeNull());
}, 10000);

// ---- Dialog focus -----------------------------------------------------------------
it("starts a form dialog on its first field, not on Close", async () => {
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "New project" }));
  expect(document.activeElement).toBe(within(screen.getByRole("dialog")).getByLabelText("Project name"));
  await u.keyboard("Typed");
  expect((within(screen.getByRole("dialog")).getByLabelText("Project name") as HTMLInputElement).value).toBe("Typed");
});
it("keeps a new credential on screen through a stray Enter or Space", async () => {
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  await u.click(await screen.findByRole("button", { name: "Connect a computer" }));
  const dialog = screen.getByRole("dialog");
  expect(document.activeElement).toBe(within(dialog).getByLabelText("Computer name"));
  await u.keyboard("Sophia's iMac{Enter}");
  await within(dialog).findByText("cf_agent_shown_once");
  expect(document.activeElement).not.toBe(within(dialog).getByRole("button", { name: "Close dialog" }));
  await u.keyboard(" ");
  await u.keyboard("{Enter}");
  expect(within(dialog).getByText("cf_agent_shown_once")).toBeTruthy();
  await u.tab();
  expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Close dialog" }));
  await u.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
it("keeps Tab inside a dialog that opens with no field", () => {
  render(<Dialog title="Nothing to type" onClose={() => undefined}><button>Only action</button></Dialog>);
  const dialog = screen.getByRole("dialog");
  expect(document.activeElement).toBe(dialog);
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Only action" }));
});

// ---- What an error or a notice is about ------------------------------------------
it("clears a failed action's error when the retry works", async () => {
  conversations = [{ ...row, owner_id: "u_sophia" }];
  let fails = true;
  override = (path, method) => {
    if (path === "/conversations/c1" && method === "PATCH") {
      if (fails) return answer(500, { detail: "The server could not finish this" });
      return answer(200, {});
    }
    return undefined;
  };
  const u = await openConversation();
  await u.click(await screen.findByRole("button", { name: "Manage sharing" }));
  await u.click(screen.getByRole("button", { name: /Pause updates/ }));
  expect(await within(screen.getByRole("dialog")).findByText("The server could not finish this")).toBeTruthy();
  fails = false;
  await u.click(screen.getByRole("button", { name: /Pause updates/ }));
  await screen.findByText(/Updates paused/);
  expect(screen.queryByText("The server could not finish this")).toBeNull();
});
it("does not carry an invitation's error into the create-a-project dialog", async () => {
  window.history.replaceState(null, "", "/?invite=deadcode1234");
  sessionStorage.setItem("context-token", "cf_session_x");
  override = (path) => (path === "/workspaces" ? answer(200, []) : undefined);
  const u = userEvent.setup();
  render(<App />);
  await screen.findByText(new RegExp(DEAD_INVITE.slice(0, 20)));
  await u.click(await screen.findByRole("button", { name: "Create project" }));
  expect(screen.getByRole("dialog").textContent).not.toContain(DEAD_INVITE);
});
it("leaves a project's errors and notices behind when you switch project", async () => {
  connections = [{ id: "d9", owner_id: "u_sophia", name: "Old laptop", state: "active", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" }];
  override = (path) => {
    if (path === "/workspaces") return answer(200, twoProjects);
    if (path === "/connections/d9") return answer(500, { detail: "Pause failed" });
    if (path.startsWith("/workspaces/w9/")) return answer(200, path.endsWith("/answering") ? settings : []);
    return undefined;
  };
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  await u.click(await screen.findByRole("button", { name: "Pause" }));
  expect(await screen.findByText("Pause failed")).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "Connect a computer" }));
  expect(within(screen.getByRole("dialog")).queryByText("Pause failed")).toBeNull();
  await u.keyboard("{Escape}");
  fireEvent.change(screen.getByLabelText("PROJECT WORKSPACE"), { target: { value: "w9" } });
  await waitFor(() => expect(screen.queryByText("Pause failed")).toBeNull());
  expect(screen.queryByText("Old laptop")).toBeNull();
});

// ---- Not loaded is not empty ------------------------------------------------------
it("says nothing false on Computers or Ask while a project has not loaded", async () => {
  settings = configured;
  connections = [{ id: "d9", owner_id: "u_sophia", name: "Old laptop", state: "active", can_capture: true, can_read_history: false, last_seen_at: null, created_at: "" }];
  override = (path) => {
    if (path === "/workspaces") return answer(200, twoProjects);
    if (path.startsWith("/workspaces/w9/")) return answer(500, { detail: "Database is locked" });
    return undefined;
  };
  const u = await signedIn();
  fireEvent.change(screen.getByLabelText("PROJECT WORKSPACE"), { target: { value: "w9" } });
  await u.click(screen.getByRole("button", { name: "Computers" }));
  expect(await screen.findByText("This project could not be loaded. Nothing has been lost.")).toBeTruthy();
  expect(screen.queryByText("No computers connected yet.")).toBeNull();
  await u.click(screen.getByRole("button", { name: "Ask CoForge" }));
  expect(await screen.findByText("The answering model could not be checked")).toBeTruthy();
  expect(screen.queryByText("Choose an answering model")).toBeNull();
  expect(screen.queryByText(/Ask the project owner to configure a model/)).toBeNull();
});

// ---- Reading a chat ---------------------------------------------------------------
it("opens a search hit in a chat the list has not caught up with", async () => {
  override = (path) => {
    if (path.includes("/history/search")) return answer(200, { results: [{ id: "n1", conversation_id: "c7", ordinal: 1, role: "user", kind: "message", title: "Just shared", provider: "codex", owner_id: "u_weiwei", owner_name: "Weiwei Wu", snippet: "A brand new chat" }] });
    if (path.startsWith("/conversations/c7?")) return answer(200, { ...row, id: "c7", title: "Just shared", messages: [{ ...events[0], ordinal: 1 }], offset: 0, total: 1, has_more: false });
    return undefined;
  };
  const u = await signedIn();
  await u.type(screen.getByRole("textbox", { name: "Search shared conversations" }), "brand new");
  await u.click(await screen.findByRole("button", { name: /A brand new chat/ }, { timeout: 3000 }));
  expect(await screen.findByRole("heading", { name: "Just shared" })).toBeTruthy();
  expect(screen.queryByText(GONE_NOTICE)).toBeNull();
});
it("still leaves a chat a teammate unshares after it was listed", async () => {
  await openConversation();
  conversations = [];
  expect(await screen.findByText(GONE_NOTICE, {}, { timeout: 5000 })).toBeTruthy();
}, 10000);
it("offers a button to search inside a chat", async () => {
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  const button = await screen.findByRole("button", { name: "Search" });
  expect((button as HTMLButtonElement).disabled).toBe(true);
  await u.type(screen.getByRole("textbox", { name: "Search this conversation" }), "sqlite");
  expect(captured.some((c) => c.path.includes("conversation_id=c1"))).toBe(false);
  await u.click(button);
  await waitFor(() => expect(captured.some((c) => c.path.includes("conversation_id=c1"))).toBe(true));
});
it("moves a reader back onto real pages when the copy shrinks under them", async () => {
  const many = Array.from({ length: 90 }, (_, index) => ({ id: `m${index + 1}`, ordinal: index + 1, kind: "message", role: "user", content: `Message ${index + 1}`, timestamp: "", meta: {} }));
  let stored = many;
  override = (path) => {
    if (!path.startsWith("/conversations/c1?")) return undefined;
    const query = new URLSearchParams(path.split("?")[1]);
    const limit = Number(query.get("limit"));
    const offset = query.get("tail") ? Math.max(0, stored.length - limit) : Number(query.get("offset") || 0);
    return answer(200, { ...conversations[0], messages: stored.slice(offset, offset + limit), offset, total: stored.length, has_more: offset + limit < stored.length });
  };
  const u = await openConversation();
  await u.click(screen.getByRole("tab", { name: /Full history/ }));
  await screen.findByText("Message 90");
  await u.click(screen.getByRole("button", { name: "Start" }));
  await screen.findByText("Message 1");
  await u.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText("Message 41");
  stored = many.slice(0, 5);
  conversations = [{ ...conversations[0], revision: 4 }];
  await screen.findByText("Message 5", {}, { timeout: 5000 });
  await waitFor(() => expect(document.querySelector(".pagination")?.textContent).toContain("1–5 of 5"));
  expect(screen.queryByText("Nothing to show with this filter.")).toBeNull();
}, 10000);
it("warns that an invitation link made from this computer's own address won't open for a teammate", async () => {
  // The tests run on localhost.
  render(<InvitePanel wid="w1" />);
  const warning = screen.getByRole("note");
  expect(warning.textContent).toContain("won't open for a teammate");
  expect(warning.textContent).toContain("the address your teammates use");
  await userEvent.setup().click(screen.getByRole("button", { name: "Create invitation link" }));
  expect(await screen.findByText(window.location.origin + "/?invite=abc")).toBeTruthy();
});
it("gives no address warning at an address teammates can open", () => {
  vi.stubGlobal("location", new URL("https://team.example.com/"));
  render(<InvitePanel wid="w1" />);
  expect(screen.queryByRole("note")).toBeNull();
  expect(screen.getByRole("button", { name: "Create invitation link" })).toBeTruthy();
});
it("sends anyone with Codex only inside the ChatGPT app to mcp-setup", () => {
  render(<ConnectorSteps />);
  expect(screen.getByText(/codex mcp add coforge/)).toBeTruthy();
  const note = screen.getByText(/Codex only inside the ChatGPT app/);
  expect(note.textContent).toContain("python3 ~/.coforge/coforge-client/coforge.py mcp-setup");
  expect(screen.getByText(/install-skill codex --project \./)).toBeTruthy();
  expect(screen.getByText(/install-skill claude --project \./)).toBeTruthy();
  expect(screen.getByText("“Download project context”")).toBeTruthy();
  cleanup();
  render(<ConnectorSteps canRead={false} />);
  expect(screen.queryByText(/Codex only inside the ChatGPT app/)).toBeNull();
});
it("shows the same Codex note to someone whose computer is already connected", async () => {
  connections = [{ id: "d9", owner_id: "u_sophia", name: "Old laptop", state: "active", can_capture: true, can_read_history: true, last_seen_at: null, created_at: "" }];
  const u = await signedIn();
  await u.click(screen.getByRole("button", { name: "Computers" }));
  expect(await screen.findByText(/Codex only inside the ChatGPT app/)).toBeTruthy();
});
