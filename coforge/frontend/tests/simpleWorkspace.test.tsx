import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Workspace from "../src/Workspace";
import type { Member } from "../src/types";
import type { AnswerSettings, Conversation, DeviceConnection, LocalSource, Message } from "../src/conversationTypes";

// All account, source and model records below are synthetic. No live service is called.
const project = { id: "team-workspace", name: "CS146S", description: "Synthetic test project" };
const anotherProject = { id: "another-project", name: "Another project", description: "Separate synthetic project" };
const people = {
  weiwei: { id: "weiwei", name: "Weiwei Wu" },
  sophia: { id: "sophia", name: "Sophia Huang" },
};
type Identity = keyof typeof people;
const source = (uid: Identity, wid = project.id): LocalSource => ({
  id: `synthetic-source-${uid}${wid === project.id ? "" : `-${wid}`}`, provider: uid === "weiwei" ? "claude" : "codex",
  external_id: `synthetic-session-${uid}-${wid}`, title: `Synthetic ${uid} approved chat${wid === project.id ? "" : ` for ${wid}`}`,
  project: "Approved project", updated_at: "2026-12-07T17:00:00Z",
});
const shared = (uid: Identity, wid = project.id): Conversation => ({
  id: `shared-${uid}-${wid}`, title: source(uid, wid).title, provider: source(uid, wid).provider,
  owner_id: uid, owner_name: people[uid].name, external_id: source(uid, wid).external_id,
  source_kind: "connector", state: "watching", detail: "full",
  message_count: 2, event_count: 2, tool_count: 0, revision: 1,
  synced_at: "2026-12-07T17:00:00Z", checked_at: "2026-12-07T17:00:00Z",
  created_at: "2026-12-07T17:00:00Z", error: null,
});
const unconfigured: AnswerSettings = { configured: false, provider: null, model: null, key_storage: "memory", mode: "not_configured" };
type Call = { path: string; method: string; body: Record<string, unknown>; authorization: string | null };
type Reply = { ok: boolean; status: number; json: () => Promise<unknown> };
const reply = (value: unknown, status = 200): Reply => ({ ok: status < 400, status, json: async () => value });
let calls: Call[];
let projects: typeof project[];
let members: Member[];
let deleteError: string | null;
let rows: Conversation[];
let otherRows: Record<string, Conversation[]>;
let settings: AnswerSettings;
let catalogReply: ((uid: Identity, wid: string) => Promise<Reply>) | null;
let shareReply: (() => Promise<Reply>) | null;
let listReply: ((wid: string) => Promise<Reply>) | null;
let logoutReply: (() => Promise<Reply>) | null;
let createReply: (() => Promise<Reply>) | null;
let decisionReply: (() => Reply) | null;
let devices: Record<string, DeviceConnection[]>;
let intercept: ((path: string, method: string) => Reply | undefined) | undefined;

function mutations(path: string) {
  return calls.filter(call => call.path === path && call.method !== "GET");
}
const shares = () => mutations(`/workspaces/${project.id}/device/share`);
const progressCalls = () => mutations(`/workspaces/${project.id}/brief`);
const decisionCalls = () => mutations(`/workspaces/${project.id}/decisions`);

beforeEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  calls = []; projects = [project]; rows = []; otherRows = {}; settings = { ...unconfigured };
  members = [
    { user_id: "weiwei", name: people.weiwei.name, role: "owner" },
    { user_id: "sophia", name: people.sophia.name, role: "member" },
  ];
  deleteError = null;
  intercept = undefined;
  decisionReply = null;
  devices = {};
  catalogReply = null; shareReply = null; listReply = null; logoutReply = null; createReply = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const path = String(input).replace(/^\/api/, "");
    const method = init.method || "GET";
    const body = init.body ? JSON.parse(String(init.body)) : {};
    const authorization = new Headers(init.headers).get("Authorization");
    calls.push({ path, method, body, authorization });
    const intercepted = intercept?.(path, method);
    if (intercepted) return intercepted;
    const uid: Identity = authorization === "Bearer test-token-sophia" ? "sophia" : "weiwei";
    if (path === "/auth/login") {
      const signedIn: Identity = body.email === "sophia@coforge.local" ? "sophia" : "weiwei";
      if (body.password !== "synthetic-password") return reply({ detail: "That email and password do not match." }, 401);
      return reply({ user_id: signedIn, name: people[signedIn].name, token: `test-token-${signedIn}` });
    }
    if (path === "/auth/logout") return logoutReply ? logoutReply() : reply({ status: "signed_out" });
    if (!authorization) return reply({ detail: "Sign in required." }, 401);
    if (path === "/me") return reply(people[uid]);
    if (path.startsWith("/conversations/")) {
      if (method === "PATCH") {
        const chat = rows.find(row => path === `/conversations/${row.id}`);
        const manager = members.some(member => member.user_id === uid && ["admin", "owner"].includes(member.role));
        if (!chat || chat.state === "detached") return reply({ detail: "Chat is unavailable." }, 404);
        if (chat.owner_id !== uid && !(body.state === "detached" && manager)) return reply({ detail: "Not permitted." }, 403);
        chat.state = body.state;
        return reply({ ...chat });
      }
      const chat = rows.find(row => path === `/conversations/${row.id}/summary` || path.startsWith(`/conversations/${row.id}?`));
      if (!chat || chat.state === "detached" || path.endsWith("/summary")) return reply({ detail: "Unavailable" }, 404);
      return reply({ ...chat, messages: [{ id: "source-event", ordinal: 2, role: "user", kind: "message", content: "Use salmon.", timestamp: chat.created_at }], offset: 0, total: 1, has_more: false });
    }
    if (path === "/workspaces") {
      if (method === "POST") {
        if (createReply) return createReply();
        const created = { id: "created-project", name: String(body.name), description: String(body.description || "") };
        projects = [...projects, created];
        return reply(created, 201);
      }
      return reply([...projects]);
    }
    const wid = path.match(/^\/workspaces\/([^/]+)(?:\/|$)/)?.[1];
    if (!wid) throw new Error(`Unexpected workspace request: ${method} ${path}`);
    if (!projects.some(item => item.id === wid)) return reply({ detail: "Project unavailable." }, 404);
    if (method === "DELETE" && path === `/workspaces/${wid}`) {
      if (deleteError) return reply({ detail: deleteError }, 403);
      projects = projects.filter(p => p.id !== wid);
      return reply({ id: wid, status: "deleted" });
    }
    const projectRows = wid === project.id ? rows : (otherRows[wid] || []);
    if (path === `/workspaces/${wid}/connections`) {
      if (method === "GET") return reply(devices[wid] || []);
      const device: DeviceConnection = { id: "test-device", owner_id: uid, name: body.name, provider: body.provider,
        state: "active", can_capture: body.can_capture, can_read_history: body.can_read_history, created_at: "", last_seen_at: null };
      devices[wid] = [...(devices[wid] || []), device];
      return reply({ ...device, token: "synthetic-scoped-token" }, 201);
    }
    if (path === `/workspaces/${wid}/activity`) return reply({ start: "2025-12-11", end: "2026-12-10", days: [] });
    if (path === `/workspaces/${wid}/members`) return reply([...members]);
    if (method === "PATCH" && path === `/workspaces/${wid}/members/sophia`) {
      const updated = { ...members[1], role: body.role };
      members = [members[0], updated];
      return reply(updated);
    }
    if (path.endsWith("/history/export")) return new Response("Synthetic shared context", { headers: { "Content-Type": "text/plain" } });
    if (path === `/workspaces/${wid}/answering`) {
      if (method === "PUT") settings = { configured: true, provider: String(body.provider), model: String(body.model), key_storage: "memory", mode: "provider" };
      return reply({ ...settings });
    }
    if (path === `/workspaces/${wid}/conversations`) return listReply ? listReply(wid) : reply(projectRows.filter(chat => chat.state !== "detached"));
    if (path === `/workspaces/${wid}/device/chats`) return catalogReply ? catalogReply(uid, wid) : reply({ connected: true, label: "Approved project", items: [source(uid, wid)] });
    if (path === `/workspaces/${wid}/device/share`) {
      if (shareReply) return shareReply();
      const receipt = shared(uid, wid);
      receipt.state = body.auto_sync === undefined
        ? projectRows.find(row => row.id === receipt.id)?.state ?? "watching"
        : body.auto_sync ? "watching" : "paused";
      const next = [receipt, ...projectRows.filter(row => row.id !== receipt.id)];
      if (wid === project.id) rows = next;
      else otherRows[wid] = next;
      return reply(receipt, 201);
    }
    if (method === "POST" && [`/workspaces/${wid}/brief`, `/workspaces/${wid}/decisions`].includes(path)) {
      const snapshot = {
        coverage: "Synthetic fixture covers all shared test messages.",
        provider: settings.provider ?? settings.brief_provider, model: settings.model ?? settings.brief_model,
        generated_at: "2026-12-07T17:00:00Z", stale: false,
        source_conversations: projectRows.map(row => ({ id: row.id, title: row.title, revision: row.revision, detail: row.detail, event_count: row.event_count })),
      };
      if (path.endsWith("/brief")) return reply({ ...snapshot, text: "Synthetic project goal.", citations: [] });
      if (decisionReply) return decisionReply();
      return reply({ ...snapshot, decisions: [{ topic: "Filling", decision: "Use salmon.", citations: projectRows.map(row =>
        ({ conversation_id: row.id, ordinal: 2, quote: "Use salmon.", title: row.title, owner_name: row.owner_name })) }] });
    }
    throw new Error(`Unexpected workspace request: ${method} ${path}`);
  }));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function openProjects(uid: Identity = "weiwei") {
  sessionStorage.setItem("context-token", `test-token-${uid}`);
  const user = userEvent.setup();
  render(<Workspace />);
  await screen.findByRole("heading", { name: "Projects", exact: true });
  return user;
}

async function openProject(user: ReturnType<typeof userEvent.setup>, selected = project) {
  await user.click(await screen.findByRole("button", { name: selected.name, exact: true }));
  await screen.findByRole("heading", { name: selected.name, exact: true });
  await screen.findByRole("region", { name: "Shared chats" });
}

async function openSignedIn(uid: Identity = "weiwei") {
  const user = await openProjects(uid);
  await openProject(user);
  return user;
}

async function openSharing(user: ReturnType<typeof userEvent.setup>, uid: Identity = "weiwei", selected = project) {
  await user.click(screen.getByRole("button", { name: "Connect a chat", exact: true }));
  await screen.findByRole("option", { name: `${source(uid, selected.id).title} · ${uid === "weiwei" ? "Claude Code" : "Codex"}` });
}

async function signIn(user: ReturnType<typeof userEvent.setup>, uid: Identity) {
  await user.clear(screen.getByLabelText("Email"));
  await user.type(screen.getByLabelText("Email"), `${uid}@coforge.local`);
  await user.type(screen.getByLabelText("Password"), "synthetic-password");
  await user.click(screen.getByRole("button", { name: "Sign in", exact: true }));
  await screen.findByRole("heading", { name: "Projects", exact: true });
}

describe("simple two-account workspace", () => {
  it.each(["/me", "/workspaces"])("automatically opens the saved project after %s recovers", async path => {
    vi.useFakeTimers();
    sessionStorage.setItem("context-token", "test-token-sophia");
    window.history.replaceState(null, "", "/?account=sophia#project/team-workspace");
    intercept = requested => {
      if (requested === path) throw new TypeError("network offline");
    };
    await act(async () => { render(<Workspace />); });
    expect(screen.queryByRole("alert")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByText("Reconnecting to CoForge…")).toBeTruthy();
    expect(sessionStorage.getItem("context-token")).toBe("test-token-sophia");
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    intercept = undefined;
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.getByRole("heading", { name: project.name })).toBeTruthy();
    expect(screen.queryByText("Reconnecting to CoForge…")).toBeNull();
    expect(calls.every(call => call.method === "GET" && call.authorization === "Bearer test-token-sophia")).toBe(true);
  });

  it("preserves the token for a real server error and expires a rejected session", async () => {
    sessionStorage.setItem("context-token", "test-token-weiwei");
    intercept = path => path === "/me" ? reply({ detail: "Database unavailable" }, 500) : undefined;
    const user = userEvent.setup();
    render(<Workspace />);
    expect((await screen.findByRole("alert")).textContent).toContain("Database unavailable");
    expect(sessionStorage.getItem("context-token")).toBe("test-token-weiwei");
    intercept = path => path === "/me" ? reply({ detail: "Sign in again" }, 401) : undefined;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(sessionStorage.getItem("context-token")).toBeNull();
  });

  it("recovers a stalled read without reloading the tab", async () => {
    vi.useFakeTimers();
    sessionStorage.setItem("context-token", "test-token-weiwei");
    const abort = vi.fn();
    vi.mocked(fetch).mockImplementationOnce((_input, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => { abort(); reject(new DOMException("Read timed out", "AbortError")); });
    }));
    await act(async () => { render(<Workspace />); });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(abort).toHaveBeenCalledOnce();
    expect(screen.getByText("Reconnecting to CoForge…")).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByRole("button", { name: project.name })).toBeTruthy();
    expect(screen.queryByText("Reconnecting to CoForge…")).toBeNull();
  });

  it("keeps the last shared chats during an outage and never replays an unconfirmed share", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    rows = [shared("sophia")];
    const user = await openSignedIn();
    await openSharing(user);
    await user.selectOptions(screen.getByLabelText("Choose a chat"), source("weiwei").id);
    shareReply = async () => { throw new TypeError("network offline"); };
    await user.click(screen.getByRole("button", { name: "Connect this chat", exact: true }));
    const actionError = "CoForge could not confirm this request. Check its result before trying again.";
    expect(await screen.findByText(actionError)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    listReply = async () => reply({}, 503);
    await act(async () => { poll(); });
    await act(async () => { window.dispatchEvent(new Event("online")); });
    expect(await screen.findByText("Reconnecting to CoForge…")).toBeTruthy();
    expect(screen.getByRole("button", { name: source("sophia").title })).toBeTruthy();
    rows = [...rows, shared("weiwei")];
    listReply = null;
    await act(async () => { window.dispatchEvent(new Event("online")); });
    expect(await screen.findByRole("button", { name: source("weiwei").title })).toBeTruthy();
    expect(screen.queryByText("Reconnecting to CoForge…")).toBeNull();
    expect(screen.getByText(actionError)).toBeTruthy();
    expect(shares()).toHaveLength(1);
  });
  it("lets the creator grant and revoke admin access without changing the owner", async () => {
    const user = await openSignedIn();
    await user.click(await screen.findByRole("button", { name: "Project settings" }));
    const dialog = within(screen.getByRole("dialog", { name: "Project settings" }));
    expect(dialog.getByText("Owner")).toBeTruthy();
    expect(dialog.getAllByRole("button", { name: "Make admin" })).toHaveLength(1);
    await user.click(dialog.getByRole("button", { name: "Make admin" }));
    expect(await dialog.findByText("Admin")).toBeTruthy();
    await user.click(dialog.getByRole("button", { name: "Remove admin role" }));
    expect(await dialog.findByText("Member")).toBeTruthy();
    expect(mutations(`/workspaces/${project.id}/members/sophia`).map(c => c.body)).toEqual([{ role: "admin" }, { role: "member" }]);
    expect(mutations(`/workspaces/${project.id}/members/weiwei`)).toHaveLength(0);
  });

  it("updates a teammate's permissions and requires confirmation before an admin deletes a project", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    projects = [project, anotherProject];
    const user = await openSignedIn("sophia");
    expect(screen.queryByRole("button", { name: "Project settings" })).toBeNull();
    members = [members[0], { ...members[1], role: "admin" }];
    await act(async () => { poll(); });
    await user.click(await screen.findByRole("button", { name: "Project settings" }));
    expect(screen.queryByRole("button", { name: "Remove admin role" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Delete project" }));
    const confirmation = within(screen.getByRole("dialog", { name: "Delete project?" }));
    expect(confirmation.getByText(project.name)).toBeTruthy();
    await user.click(confirmation.getByRole("button", { name: "Cancel" }));
    expect(mutations(`/workspaces/${project.id}`)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Delete project" }));
    await user.click(within(screen.getByRole("dialog", { name: "Delete project?" })).getByRole("button", { name: "Delete project" }));
    await screen.findByRole("heading", { name: "Projects" });
    expect(await screen.findByRole("button", { name: anotherProject.name })).toBeTruthy();
    expect(screen.queryByRole("button", { name: project.name })).toBeNull();
    expect(mutations(`/workspaces/${project.id}`)).toMatchObject([{ method: "DELETE", authorization: "Bearer test-token-sophia" }]);
  });

  it("keeps the project open and displays a rejected deletion", async () => {
    deleteError = "Admin access is required.";
    const user = await openSignedIn();
    await user.click(await screen.findByRole("button", { name: "Project settings" }));
    await user.click(screen.getByRole("button", { name: "Delete project" }));
    await user.click(within(screen.getByRole("dialog", { name: "Delete project?" })).getByRole("button", { name: "Delete project" }));
    expect((await screen.findByRole("alert")).textContent).toContain(deleteError);
    expect(projects).toEqual([project]);
  });

  it("returns an open teammate tab to Projects when the project is deleted elsewhere", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    projects = [project, anotherProject];
    await openSignedIn("sophia");
    projects = [anotherProject];
    await act(async () => { poll(); });
    await screen.findByRole("heading", { name: "Projects" });
    expect(await screen.findByRole("button", { name: anotherProject.name })).toBeTruthy();
    expect(window.location.hash).toBe("");
  });

  it("requires an actual login before discovering chats and removes the expo view controls", async () => {
    const user = userEvent.setup();
    render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(calls).toHaveLength(0);
    expect(screen.queryByText(/solo expo|two views|simulated teammate/i)).toBeNull();
    expect(screen.queryByLabelText("Demo view")).toBeNull();
    await user.type(screen.getByLabelText("Email"), "weiwei@coforge.local");
    await user.type(screen.getByLabelText("Password"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Sign in", exact: true }));
    expect(await screen.findByText("That email and password do not match.")).toBeTruthy();
    expect(calls.some(call => call.path.includes("device/chats"))).toBe(false);
    await user.clear(screen.getByLabelText("Password"));
    await signIn(user, "weiwei");
    expect(calls.some(call => call.path.startsWith("/workspaces/"))).toBe(false);
    await openProject(user);
    expect(calls.some(call => call.path.endsWith("/device/chats"))).toBe(false);
    expect(screen.queryByLabelText("Choose a chat")).toBeNull();
    await openSharing(user);
    expect(sessionStorage.getItem("context-token")).toBe("test-token-weiwei");
    expect(calls.some(call => call.path === "/auth/demo-session")).toBe(false);
    expect(calls.find(call => call.path.endsWith("/device/chats"))?.authorization).toBe("Bearer test-token-weiwei");
    expect(shares()).toHaveLength(0);
    expect(progressCalls()).toHaveLength(0);
  });

  it("offers sign-up on the regular sign-in page and starts server-code accounts with an empty project directory", async () => {
    const user = userEvent.setup();
    projects = [];
    intercept = (path, method) => path === "/auth/register" && method === "POST"
      ? reply({ user_id: "sophia", token: "test-token-sophia", name: "New member", workspace_id: null }, 201) : undefined;
    window.history.replaceState(null, "", "/#project/team-workspace");
    render(<Workspace />);
    await screen.findByRole("heading", { name: "Sign in" });
    await user.click(screen.getByRole("button", { name: "Sign up", exact: true }));
    await screen.findByRole("heading", { name: "Sign up" });
    await user.type(screen.getByLabelText("Name"), "New member");
    await user.type(screen.getByLabelText("Email"), "new@example.test");
    await user.type(screen.getByLabelText("Password"), "local-synthetic-password");
    await user.click(screen.getByRole("button", { name: "Use a server sign-up code" }));
    await user.type(screen.getByLabelText("Server sign-up code"), "synthetic-code");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText(/No projects yet/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "New Project" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: project.name })).toBeNull();
    expect(window.location.hash).toBe("");
    expect(mutations("/auth/register")).toMatchObject([{ authorization: null, body: {
      name: "New member", email: "new@example.test", password: "local-synthetic-password", signup_code: "synthetic-code",
    } }]);
    expect(mutations("/auth/register")[0].body).not.toHaveProperty("invite_code");
    expect(mutations("/invites/accept")).toHaveLength(0);
    expect(calls.find(call => call.path === "/workspaces")?.authorization).toBe("Bearer test-token-sophia");
  });

  it("opens a direct signup link and clears its signup marker when the visitor chooses to sign in", async () => {
    window.history.replaceState(null, "", "/?signup=1");
    const user = userEvent.setup();
    render(<Workspace />);
    await screen.findByRole("heading", { name: "Sign up" });
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Sign in" });
    await signIn(user, "weiwei");
    expect(new URLSearchParams(window.location.search).has("signup")).toBe(false);
    expect(mutations("/auth/register")).toHaveLength(0);
  });

  it("registers with an invitation once, opens its project, and removes the invitation from the address", async () => {
    const user = userEvent.setup();
    const code = "synthetic-project-invitation";
    projects = [anotherProject];
    intercept = path => path === "/auth/register" ? reply({
      user_id: "sophia", name: "Invited member", token: "test-token-sophia", workspace_id: anotherProject.id,
    }, 201) : undefined;
    window.history.replaceState(null, "", `/?signup=1&invite=${code}#project/${project.id}`);
    render(<Workspace />);
    await screen.findByRole("heading", { name: "Sign up" });
    expect((screen.getByLabelText("Invitation link or code") as HTMLInputElement).value).toBe(code);
    await user.type(screen.getByLabelText("Name"), "Invited member");
    await user.type(screen.getByLabelText("Email"), "guest@example.test");
    await user.type(screen.getByLabelText("Password"), "local-synthetic-password");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    await screen.findByRole("heading", { name: anotherProject.name });
    expect(mutations("/auth/register")).toMatchObject([{ body: { invite_code: code } }]);
    expect(mutations("/auth/register")[0].body).not.toHaveProperty("signup_code");
    expect(mutations("/invites/accept")).toEqual([]);
    expect(screen.queryByRole("dialog", { name: "Join project" })).toBeNull();
    expect(new URLSearchParams(window.location.search).has("invite")).toBe(false);
    expect(new URLSearchParams(window.location.search).has("signup")).toBe(false);
    expect(window.location.hash).toBe(`#project/${anotherProject.id}`);
  });

  it("keeps a rejected registration editable and lets existing users sign in and accept their invitation once", async () => {
    const user = userEvent.setup();
    const code = "synthetic-existing-invitation";
    intercept = path => {
      if (path === "/auth/register") return reply({ detail: "An account with this email already exists. Sign in instead." }, 409);
      if (path === "/invites/accept") return reply(project);
    };
    window.history.replaceState(null, "", "/?signup=1");
    render(<Workspace />);
    await screen.findByRole("heading", { name: "Sign up" });
    await user.type(screen.getByLabelText("Invitation link or code"), code);
    await user.type(screen.getByLabelText("Name"), "Existing member");
    await user.type(screen.getByLabelText("Email"), "sophia@coforge.local");
    await user.type(screen.getByLabelText("Password"), "synthetic-password");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect((await screen.findByRole("alert")).textContent).toContain("already exists");
    expect((screen.getByLabelText("Invitation link or code") as HTMLInputElement).value).toBe(code);
    expect(sessionStorage.getItem("context-token")).toBeNull();
    expect(mutations("/invites/accept")).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Sign in", exact: true }));
    await screen.findByRole("heading", { name: "Sign in" });
    await signIn(user, "sophia");
    const dialog = within(await screen.findByRole("dialog", { name: "Join project" }));
    expect((dialog.getByLabelText("Invitation link or code") as HTMLInputElement).value).toBe(code);
    expect(mutations("/invites/accept")).toEqual([]);
    await user.click(dialog.getByRole("button", { name: "Join project" }));
    await screen.findByRole("heading", { name: project.name });
    expect(mutations("/invites/accept")).toMatchObject([{ body: { code }, authorization: "Bearer test-token-sophia" }]);
    expect(mutations("/auth/register")).toHaveLength(1);
    expect(mutations("/auth/login")).toHaveLength(1);
  });

  it("restores the current tab's authenticated account through me without logging in again", async () => {
    const user = await openProjects("sophia");
    expect(calls[0]).toMatchObject({ path: "/me", authorization: "Bearer test-token-sophia" });
    expect(calls.some(call => call.path === "/auth/login")).toBe(false);
    expect(screen.getByText("Sophia Huang", { selector: ".cf-account span" })).toBeTruthy();
    expect(calls.some(call => call.path.startsWith("/workspaces/"))).toBe(false);
    await openProject(user);
    await openSharing(user, "sophia");
    expect(screen.queryByRole("button", { name: "Model settings" })).toBeNull();
    expect(calls.filter(call => call.path.includes("/device/")).every(call => call.authorization === "Bearer test-token-sophia")).toBe(true);
  });

  it("does not reuse Weiwei's inherited session on a named Sophia tab", async () => {
    window.history.replaceState(null, "", "/?account=sophia");
    sessionStorage.setItem("context-token", "test-token-weiwei");
    const user = userEvent.setup();
    render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect((screen.getByLabelText("Email") as HTMLInputElement).value).toBe("sophia@coforge.local");
    expect(sessionStorage.getItem("context-token")).toBeNull();
    expect(calls.map(call => call.path)).toEqual(["/me"]);
    await signIn(user, "sophia");
    await openProject(user);
    await openSharing(user, "sophia");
    expect(sessionStorage.getItem("context-token")).toBe("test-token-sophia");
    expect(calls.some(call => call.path === "/auth/logout")).toBe(false);
    expect(calls.filter(call => call.path.includes("/device/")).every(call => call.authorization === "Bearer test-token-sophia")).toBe(true);
  });

  it("creates a named project only on submission, opens the confirmed project, and returns to Projects", async () => {
    let finishCreate!: (response: Reply) => void;
    createReply = () => new Promise(resolve => { finishCreate = resolve; });
    const user = await openProjects();
    await user.click(screen.getByRole("button", { name: "New Project", exact: true }));
    const dialog = await screen.findByRole("dialog", { name: "New Project" });
    expect((within(dialog).getByRole("button", { name: "Create project" }) as HTMLButtonElement).disabled).toBe(true);
    await user.type(within(dialog).getByLabelText("Project name"), "  Demo project  ");
    expect(mutations("/workspaces")).toHaveLength(0);
    await user.dblClick(within(dialog).getByRole("button", { name: "Create project" }));
    expect(mutations("/workspaces")).toHaveLength(1);
    expect(mutations("/workspaces")[0]).toMatchObject({
      method: "POST", body: { name: "Demo project" }, authorization: "Bearer test-token-weiwei",
    });
    expect(screen.queryByRole("heading", { name: "Demo project" })).toBeNull();
    const created = { id: "created-project", name: "Demo project", description: "" };
    await act(async () => { projects = [...projects, created]; finishCreate(reply(created, 201)); });
    await screen.findByRole("heading", { name: created.name });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some(call => call.path === `/workspaces/${created.id}/conversations`)).toBe(true);
    expect(calls.some(call => call.path.endsWith("/device/chats"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Projects", exact: true }));
    await screen.findByRole("heading", { name: "Projects", exact: true });
    expect(await screen.findByRole("button", { name: created.name, exact: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: project.name, exact: true })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Shared chats" })).toBeNull();
  });

  it("keeps a failed creation in the form without opening or discovering a project", async () => {
    createReply = async () => reply({ detail: "Project could not be created." }, 503);
    const user = await openProjects();
    await user.click(screen.getByRole("button", { name: "New Project", exact: true }));
    await user.type(screen.getByLabelText("Project name"), "Retry project");
    await user.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText("Project could not be created.")).toBeTruthy();
    expect((screen.getByLabelText("Project name") as HTMLInputElement).value).toBe("Retry project");
    expect((screen.getByRole("button", { name: "Create project" }) as HTMLButtonElement).disabled).toBe(false);
    expect(calls.some(call => call.path.startsWith("/workspaces/"))).toBe(false);
  });

  it("isolates shared chats, derived reports and share destinations between projects", async () => {
    projects = [project, anotherProject];
    rows = [shared("weiwei")];
    otherRows[anotherProject.id] = [shared("sophia", anotherProject.id)];
    settings = { configured: true, provider: "openai", model: "synthetic-model", key_storage: "memory", mode: "provider" };
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    await screen.findByText("Synthetic project goal.");
    await user.click(screen.getByRole("button", { name: "Find decisions" }));
    await screen.findByRole("table", { name: "Decisions by topic" });
    await openSharing(user);
    await user.selectOptions(screen.getByLabelText("Choose a chat"), source("weiwei").id);
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await user.click(screen.getByRole("button", { name: "Projects", exact: true }));
    await openProject(user, anotherProject);
    const team = screen.getByRole("region", { name: "Shared chats" });
    expect(await within(team).findByRole("button", { name: source("sophia", anotherProject.id).title })).toBeTruthy();
    expect(within(team).queryByRole("button", { name: source("weiwei").title, exact: true })).toBeNull();
    expect(screen.queryByText("Synthetic project goal.")).toBeNull();
    expect(screen.queryByRole("table", { name: "Decisions by topic" })).toBeNull();
    expect(mutations(`/workspaces/${anotherProject.id}/decisions`)).toHaveLength(0);
    expect(screen.queryByLabelText("Choose a chat")).toBeNull();
    expect(calls.some(call => call.path === `/workspaces/${anotherProject.id}/device/chats`)).toBe(false);
    expect(mutations(`/workspaces/${anotherProject.id}/brief`)).toHaveLength(0);
    await openSharing(user, "weiwei", anotherProject);
    const chooser = screen.getByLabelText("Choose a chat") as HTMLSelectElement;
    expect(chooser.value).toBe("");
    expect(Array.from(chooser.options).map(option => option.value)).toEqual(["", source("weiwei", anotherProject.id).id]);
    await user.selectOptions(chooser, source("weiwei", anotherProject.id).id);
    await user.click(screen.getByRole("button", { name: "Connect this chat", exact: true }));
    await within(team).findByRole("button", { name: source("weiwei", anotherProject.id).title });
    expect(mutations(`/workspaces/${anotherProject.id}/device/share`)[0]).toMatchObject({
      body: { source_id: source("weiwei", anotherProject.id).id, share_with_project: true },
    });
    expect(shares()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Projects", exact: true }));
    await openProject(user);
    expect(await screen.findByRole("button", { name: source("weiwei").title, exact: true })).toBeTruthy();
    expect(screen.queryByRole("button", { name: source("weiwei", anotherProject.id).title })).toBeNull();
    expect(progressCalls()).toHaveLength(1);
  });

  it("ignores a previous project's delayed local-chat catalog after opening another project", async () => {
    projects = [project, anotherProject];
    let finishOldCatalog!: (response: Reply) => void;
    catalogReply = (uid, wid) => wid === project.id
      ? new Promise(resolve => { finishOldCatalog = resolve; })
      : Promise.resolve(reply({ connected: true, items: [source(uid, wid)] }));
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: "Connect a chat", exact: true }));
    await waitFor(() => expect(calls.some(call => call.path.endsWith("/device/chats"))).toBe(true));
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await user.click(screen.getByRole("button", { name: "Projects", exact: true }));
    await openProject(user, anotherProject);
    await openSharing(user, "weiwei", anotherProject);
    await act(async () => { finishOldCatalog(reply({ connected: true, items: [source("weiwei")] })); });
    const chooser = screen.getByLabelText("Choose a chat") as HTMLSelectElement;
    expect(Array.from(chooser.options).map(option => option.value)).toEqual(["", source("weiwei", anotherProject.id).id]);
    expect(calls.filter(call => call.path.endsWith("/device/share"))).toHaveLength(0);
  });

  it("shares only the chosen approved source and shows success only after its receipt", async () => {
    let finish!: (response: Reply) => void;
    shareReply = () => new Promise(resolve => { finish = resolve; });
    const user = await openSignedIn();
    await openSharing(user);
    const chooser = screen.getByLabelText("Choose a chat") as HTMLSelectElement;
    expect(Array.from(chooser.options).map(option => option.value)).toEqual(["", source("weiwei").id]);
    expect((screen.getByRole("button", { name: "Connect this chat", exact: true }) as HTMLButtonElement).disabled).toBe(true);
    expect(shares()).toHaveLength(0);
    await user.selectOptions(chooser, source("weiwei").id);
    expect(shares()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Connect this chat", exact: true }));
    expect(shares()).toHaveLength(1);
    expect(shares()[0]).toMatchObject({
      method: "POST", body: { source_id: source("weiwei").id, share_with_project: true, auto_sync: true }, authorization: "Bearer test-token-weiwei",
    });
    expect(screen.queryByText(`Connected “${source("weiwei").title}”.`)).toBeNull();
    await act(async () => { rows = [shared("weiwei")]; finish(reply(rows[0], 201)); });
    expect(await screen.findByText(`Connected “${source("weiwei").title}”.`)).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Shared chats" })).getByRole("button", { name: source("weiwei").title })).toBeTruthy();
    expect(progressCalls()).toHaveLength(0);
  });

  it("lets only the sharer switch automatic updates on a shared-chat row", async () => {
    const mine = shared("weiwei");
    const theirs = shared("sophia");
    theirs.last_event_at = "2026-12-06T16:00:00Z";
    rows = [mine, theirs];
    const user = await openSignedIn("weiwei");
    const team = screen.getByRole("region", { name: "Shared chats" });
    const teammateRow = within(team).getByRole("button", { name: theirs.title }).closest("article")!;
    expect(within(teammateRow).getByText("Last updated:").querySelector("time")?.dateTime).toBe(theirs.last_event_at);
    const toggle = within(team).getByRole("switch", { name: `Auto-sync for ${mine.title}` });
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    const teammateToggle = within(team).getByRole("switch", { name: `Auto-sync for ${theirs.title}` }) as HTMLButtonElement;
    expect(teammateToggle.disabled).toBe(true);
    expect(teammateToggle.getAttribute("aria-checked")).toBe("true");
    const ownerHint = document.getElementById(teammateToggle.getAttribute("aria-describedby")!);
    expect(ownerHint?.textContent).toContain(theirs.owner_name);
    await user.click(teammateToggle);
    vi.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Source is no longer shared." }), { status: 409 }));
    await user.click(toggle);
    expect((await screen.findByRole("alert")).textContent).toContain("Source is no longer shared.");
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    await user.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("false"));
    await user.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));
    expect(mutations(`/conversations/${mine.id}`).map(call => call.body)).toEqual([{ state: "paused" }, { state: "watching" }]);
    expect(mutations(`/conversations/${theirs.id}`)).toEqual([]);
    expect(shares()).toEqual([]);
  });

  it("shares once and manually syncs that chat without re-enabling auto-sync", async () => {
    const user = await openSignedIn();
    await openSharing(user);
    const dialog = screen.getByRole("dialog");
    await user.selectOptions(within(dialog).getByLabelText("Choose a chat"), source("weiwei").id);
    const toggle = within(dialog).getByRole("switch");
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    await user.click(toggle);
    expect(shares()).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Connect this chat", exact: true }));
    expect(shares()[0].body.auto_sync).toBe(false);
    const team = screen.getByRole("region", { name: "Shared chats" });
    expect(within(team).getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await user.click(within(team).getByRole("button", { name: `Sync latest for ${source("weiwei").title}` }));
    expect(shares()[1].body).toEqual({ source_id: source("weiwei").id, share_with_project: true, expected_share_id: shared("weiwei").id });
    expect(within(team).getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await openSharing(user);
    const chooser = screen.getByLabelText("Choose a chat");
    await user.selectOptions(chooser, source("weiwei").id);
    const reopened = screen.getByRole("dialog");
    expect(within(reopened).getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await user.click(within(reopened).getByRole("switch"));
    await user.selectOptions(chooser, "");
    await user.selectOptions(chooser, source("weiwei").id);
    expect(within(reopened).getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await user.click(within(reopened).getByRole("button", { name: "Sync latest", exact: true }));
    expect(shares()[2].body).toEqual(shares()[1].body);
  });

  it("connects two chats independently and removes only the selected chat from the project", async () => {
    const chats = [
      { ...source("sophia"), hosted: true },
      { ...source("sophia"), hosted: true, id: "another-source", external_id: "another-session", title: "Synthetic design review" },
    ];
    catalogReply = async () => reply({ hosted: true, connected: true, items: chats });
    shareReply = async () => {
      const request = shares().at(-1)!;
      const chat = chats.find(item => item.id === request.body.source_id)!;
      const receipt = { ...shared("sophia"), id: `receipt-${chat.id}`, external_id: chat.external_id,
        title: chat.title, state: request.body.auto_sync ? "watching" as const : "paused" as const, sync_pending: false };
      rows.push(receipt);
      return reply(receipt, 201);
    };
    const user = await openSignedIn("sophia");
    for (const chat of chats) {
      await user.click(screen.getByRole("button", { name: "Connect a chat" }));
      const dialog = within(screen.getByRole("dialog", { name: "Connect a chat" }));
      await user.selectOptions(await dialog.findByRole("combobox", { name: "Choose a chat" }), chat.id);
      if (chat === chats[0]) await user.click(dialog.getByRole("switch"));
      await user.click(dialog.getByRole("button", { name: "Connect this chat" }));
      await screen.findByRole("button", { name: chat.title });
    }
    expect(shares().map(call => [call.body.source_id, call.body.auto_sync])).toEqual([[chats[0].id, true], [chats[1].id, false]]);
    const team = within(screen.getByRole("region", { name: "Shared chats" }));
    const removedRow = team.getByRole("button", { name: chats[1].title }).closest("article")!;
    await user.click(within(removedRow).getByRole("button", { name: `Remove ${chats[1].title} from project` }));
    let confirm = within(screen.getByRole("dialog", { name: "Remove chat from project?" }));
    expect(confirm.getByText(chats[1].title, { exact: false })).toBeTruthy();
    await user.click(confirm.getByRole("button", { name: "Cancel" }));
    expect(mutations(`/conversations/receipt-${chats[1].id}`)).toEqual([]);
    await user.click(team.getByRole("button", { name: chats[1].title }));
    await screen.findByRole("region", { name: "Conversation transcript" });
    await user.click(screen.getByRole("button", { name: `Remove ${chats[1].title} from project` }));
    confirm = within(screen.getByRole("dialog", { name: "Remove chat from project?" }));
    await user.click(confirm.getByRole("button", { name: "Remove", exact: true }));
    const remaining = within(await screen.findByRole("region", { name: "Shared chats" }));
    expect(remaining.queryByRole("button", { name: chats[1].title })).toBeNull();
    expect(remaining.getByRole("switch", { name: `Auto-sync for ${chats[0].title}` }).getAttribute("aria-checked")).toBe("true");
    expect(mutations(`/conversations/receipt-${chats[1].id}`)).toMatchObject([{ method: "PATCH", body: { state: "detached" } }]);
    expect(mutations(`/conversations/receipt-${chats[0].id}`)).toEqual([]);
    await user.click(remaining.getByRole("button", { name: chats[0].title }));
    expect(await screen.findByRole("region", { name: "Conversation transcript" })).toBeTruthy();
  });

  it.each(["owner", "admin", "member"] as const)("shows teammate chat removal in the row and reader according to the viewer’s %s role", async role => {
    members = members.map(member => member.user_id === "sophia" ? { ...member, role } : member);
    const chat = shared("weiwei");
    rows = [chat];
    const user = await openSignedIn("sophia");
    const row = screen.getByRole("button", { name: chat.title }).closest("article")!;
    const allowed = role !== "member";
    expect(!!within(row).queryByRole("button", { name: `Remove ${chat.title} from project` })).toBe(allowed);
    await user.click(within(row).getByRole("button", { name: chat.title }));
    await screen.findByRole("region", { name: "Conversation transcript" });
    expect(!!screen.queryByRole("button", { name: `Remove ${chat.title} from project` })).toBe(allowed);
    expect(mutations(`/conversations/${chat.id}`)).toEqual([]);
  });

  it("receives a teammate's newly shared chat through polling without reloading or sharing it", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    rows = [shared("weiwei")];
    await openSignedIn("sophia");
    const team = screen.getByRole("region", { name: "Shared chats" });
    expect(within(team).getByRole("button", { name: source("weiwei").title })).toBeTruthy();
    rows = [...rows, shared("sophia")];
    await act(async () => { poll(); });
    expect(await within(team).findByRole("button", { name: source("sophia").title })).toBeTruthy();
    expect(shares()).toHaveLength(0);
    expect(progressCalls()).toHaveLength(0);
  });

  it("opens a shared title directly to the chronological transcript and preserves tool activity between turns", async () => {
    const chat = { ...shared("sophia"), event_count: 42, message_count: 40, tool_count: 1 };
    rows = [chat];
    const events: Message[] = Array.from({ length: 42 }, (_, i) => ({
      id: `e${i + 1}`, ordinal: i + 1, timestamp: chat.created_at, kind: "message",
      role: i % 2 ? "assistant" : "user", content: `Turn ${i + 1}`,
    }));
    events[1] = { ...events[1], kind: "tool_call", role: "assistant", call_id: "a", tool_name: "Read", content: "Read notes" };
    events[3] = { ...events[3], kind: "tool_result", role: "tool", call_id: "a", tool_name: "Read", content: "Saved notes" };
    intercept = path => {
      if (!path.startsWith(`/conversations/${chat.id}?`)) return;
      const query = new URLSearchParams(path.split("?")[1]);
      const offset = Number(query.get("offset"));
      const messages = events.slice(offset, offset + Number(query.get("limit")));
      return reply({ ...chat, messages, offset, total: events.length, has_more: offset + messages.length < events.length });
    };
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: chat.title }));
    const transcript = await screen.findByRole("region", { name: "Conversation transcript" });
    expect(calls.some(c => c.path.startsWith(`/conversations/${chat.id}?`) && c.path.includes("offset=0"))).toBe(true);
    expect(calls.some(c => c.path === `/conversations/${chat.id}/summary`)).toBe(false);
    expect(Array.from(transcript.children).slice(0, 4).map(node => node.getAttribute("data-ordinal"))).toEqual(["1", "2", "3", "4"]);
    expect(within(transcript).getByRole("article", { name: "Sophia Huang, message 1" }).textContent).toContain("Turn 1");
    expect(within(transcript).getByRole("article", { name: "Codex, message 6" }).textContent).toContain("Turn 6");
    const output = transcript.querySelector<HTMLDetailsElement>('details[data-ordinal="4"]')!;
    await user.click(output.querySelector("summary")!);
    expect(output.open).toBe(true);
    expect(within(output).getByText("Saved notes", { selector: "pre" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download chat (.txt)" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Turn 42")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("Turn 1")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Back to shared chats" }));
    expect(await screen.findByRole("button", { name: chat.title })).toBeTruthy();
  });

  it("filters by collaborator and keeps the full-project download independent of that filter", async () => {
    rows = [shared("sophia"), shared("weiwei")];
    const user = await openSignedIn();
    const collaborators = within(screen.getByRole("navigation", { name: "Collaborators" }));
    await user.click(collaborators.getByRole("button", { name: people.sophia.name }));
    expect(screen.getByRole("heading", { name: /Sophia Huang’s chats/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: source("sophia").title })).toBeTruthy();
    expect(screen.queryByRole("button", { name: source("weiwei").title })).toBeNull();
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { downloads.push(this.download); });
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL() { return "blob:coforge-test"; }
      static revokeObjectURL() {}
    });
    await user.click(screen.getByRole("button", { name: `Download ${source("sophia").title} as text` }));
    await screen.findByText("Chat downloaded.");
    await user.click(screen.getByRole("button", { name: "Download project context" }));
    await screen.findByText("Project context downloaded.");
    expect(calls.filter(call => call.path.endsWith("/history/export")).map(call => call.path)).toEqual([
      `/workspaces/${project.id}/conversations/${shared("sophia").id}/history/export`,
      `/workspaces/${project.id}/history/export`,
    ]);
    expect(downloads).toEqual([source("sophia").title + ".txt", "coforge-project-history.txt"]);
    await user.click(collaborators.getByRole("button", { name: people.weiwei.name }));
    expect(screen.getByRole("button", { name: source("weiwei").title })).toBeTruthy();
    expect(screen.queryByRole("button", { name: source("sophia").title })).toBeNull();
  });

  it("updates an already shared chat in place and shows a former collaborator’s retained context", async () => {
    rows = [shared("weiwei"), shared("sophia")];
    members = members.filter(member => member.user_id !== "sophia");
    const user = await openSignedIn();
    expect(screen.getByText("Former member")).toBeTruthy();
    await openSharing(user);
    await user.selectOptions(screen.getByLabelText("Choose a chat"), source("weiwei").id);
    shareReply = async () => {
      rows[0] = { ...rows[0], revision: 2, message_count: 3, event_count: 3 };
      return reply(rows[0]);
    };
    await user.click(screen.getByRole("button", { name: "Sync latest" }));
    expect(await screen.findByText(`Updated “${source("weiwei").title}”.`)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: source("weiwei").title, exact: true })).toHaveLength(1);
    expect(screen.getByText(/3 messages/)).toBeTruthy();
    expect(progressCalls()).toHaveLength(0);
  });

  it("does not let an earlier poll erase a successful new share", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    const user = await openSignedIn();
    await openSharing(user);
    let finishOldList!: (response: Reply) => void;
    listReply = () => new Promise(resolve => { finishOldList = resolve; });
    await act(async () => { poll(); });
    await user.selectOptions(screen.getByLabelText("Choose a chat"), source("weiwei").id);
    await user.click(screen.getByRole("button", { name: "Connect this chat", exact: true }));
    await within(screen.getByRole("region", { name: "Shared chats" })).findByRole("button", { name: source("weiwei").title });
    await act(async () => { finishOldList(reply([])); });
    expect(within(screen.getByRole("region", { name: "Shared chats" })).getByRole("button", { name: source("weiwei").title })).toBeTruthy();
  });

  it("requires a separate progress click after connecting OpenRouter", async () => {
    rows = [shared("weiwei")];
    const user = await openSignedIn();
    expect(progressCalls()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    expect(await screen.findByRole("dialog", { name: "Model settings" })).toBeTruthy();
    expect(progressCalls()).toHaveLength(0);
    await user.type(screen.getByLabelText("API key"), "old-test-key");
    await user.selectOptions(screen.getByLabelText("Provider"), "openrouter");
    expect((screen.getByLabelText("API key") as HTMLInputElement).value).toBe("");
    await user.type(screen.getByLabelText("Model", { exact: true }), "synthetic/test-model");
    await user.type(screen.getByLabelText("API key"), "synthetic-api-key-for-tests");
    await user.click(screen.getByRole("button", { name: "Connect model" }));
    expect(await screen.findByText("Model connected.")).toBeTruthy();
    expect(progressCalls()).toHaveLength(0);
    expect(mutations(`/workspaces/${project.id}/answering`)[0]).toMatchObject({
      method: "PUT", body: { provider: "openrouter", model: "synthetic/test-model", api_key: "synthetic-api-key-for-tests" },
      authorization: "Bearer test-token-weiwei",
    });
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    expect(await screen.findByText("Synthetic project goal.")).toBeTruthy();
    await user.click(screen.getByText("Sources and coverage"));
    expect(screen.getByText(/OpenRouter · synthetic\/test-model/)).toBeTruthy();
    expect(progressCalls()).toHaveLength(1);
  });

  it("lets a member use the starter project's summary model without general model settings", async () => {
    rows = [shared("weiwei")];
    settings = { ...unconfigured, brief_model: "synthetic/summary", brief_provider: "openrouter" };
    const user = await openSignedIn("sophia");
    expect(await screen.findByText("OpenRouter · synthetic/summary")).toBeTruthy();
    expect(progressCalls()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    expect(await screen.findByText("Synthetic project goal.")).toBeTruthy();
    expect(progressCalls()).toHaveLength(1);
    expect(mutations(`/workspaces/${project.id}/answering`)).toHaveLength(0);
  });

  it("connects from the empty hosted picker, shares just the selected title and waits for the upload receipt", async () => {
    let online = false;
    const selected = { ...source("sophia"), id: "device:first", hosted: true };
    const other = { ...selected, id: "device:second", title: "Another private title", external_id: "second" };
    catalogReply = async () => reply({ hosted: true, connected: online, offline: false, items: online ? [other, selected] : [] });
    intercept = (path, method) => path.endsWith("/agent-pairings") && method === "POST"
      ? reply({ code: "demo-code", expires_at: new Date(Date.now() + 600000).toISOString() }, 201) : undefined;
    let pollRows!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) pollRows = handler as () => void; return 1; });
    const user = await openSignedIn("sophia");
    await user.click(screen.getByRole("button", { name: "Connect a chat" }));
    const dialog = within(screen.getByRole("dialog", { name: "Connect a chat" }));
    await dialog.findByRole("heading", { name: "Connect this computer" });
    await user.click(dialog.getByRole("button", { name: "Copy setup prompt" }));
    expect(await navigator.clipboard.readText()).toContain("--enable-sharing");
    online = true;
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    const choose = await dialog.findByRole("combobox", { name: "Choose a chat" });
    await user.selectOptions(choose, selected.id);
    expect(dialog.getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await user.click(dialog.getByRole("switch"));
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    expect((choose as HTMLSelectElement).value).toBe(selected.id);
    expect(dialog.getByRole("switch").getAttribute("aria-checked")).toBe("true");
    expect(shares()).toHaveLength(0);
    shareReply = async () => {
      rows = [{ ...shared("sophia"), message_count: 0, event_count: 0, synced_at: null, sync_pending: true }];
      return reply(rows[0], 202);
    };
    await user.click(dialog.getByRole("button", { name: "Connect this chat", exact: true }));
    expect(shares()[0]).toMatchObject({ body: { source_id: selected.id, auto_sync: true, share_with_project: true } });
    const team = within(screen.getByRole("region", { name: "Shared chats" }));
    expect(await team.findByText(/waiting for.*computer to upload/i)).toBeTruthy();
    expect(team.queryByText(other.title)).toBeNull();
    expect(screen.queryByText(`Connected “${selected.title}”.`)).toBeNull();
    expect((team.getByRole("button", { name: selected.title, exact: true }) as HTMLButtonElement).disabled).toBe(true);
    rows = [{ ...shared("sophia"), sync_pending: false }];
    await act(async () => { pollRows(); });
    expect(team.queryByText(/waiting for.*computer to upload/i)).toBeNull();
    expect((team.getByRole("button", { name: selected.title, exact: true }) as HTMLButtonElement).disabled).toBe(false);
    await user.click(team.getByRole("button", { name: `Sync latest for ${selected.title}` }));
    expect(shares()[1].body).toEqual({ source_id: rows[0].id, expected_share_id: rows[0].id, share_with_project: true });
    rows = [{ ...rows[0], sync_pending: false, state: "paused", error: "The sharing computer could not read this chat." }];
    await act(async () => { pollRows(); });
    expect(team.getByText("The sharing computer could not read this chat.")).toBeTruthy();
    expect((team.getByRole("button", { name: `Sync latest for ${selected.title}` }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("returns to the picker when the first device comes online and keeps both assistants individually selectable", async () => {
    let items: LocalSource[] = [];
    catalogReply = async () => reply({ hosted: true, connected: items.length > 0, offline: false, items });
    intercept = path => path.endsWith("/agent-pairings")
      ? reply({ code: "setup-code", expires_at: new Date(Date.now() + 600000).toISOString() }, 201) : undefined;
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: "Connect this computer" }));
    await user.click(screen.getByRole("button", { name: "Copy setup prompt" }));
    await waitFor(() => expect(calls.some(call => call.path.endsWith("/device/chats"))).toBe(true));
    items = [
      { ...source("weiwei"), id: "computer-one:fiction", title: "Planning", provider: "claude", hosted: true },
      { ...source("sophia"), id: "computer-two:fiction", title: "Planning", provider: "codex", hosted: true },
    ];
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    const dialog = within(await screen.findByRole("dialog", { name: "Connect a chat" }));
    expect(await dialog.findByRole("option", { name: "Planning · Claude Code" })).toBeTruthy();
    await user.selectOptions(dialog.getByRole("combobox"), dialog.getByRole("option", { name: "Planning · Codex" }));
    await user.click(dialog.getByRole("button", { name: "Connect this chat", exact: true }));
    expect(shares().map(call => call.body)).toEqual([{ source_id: items[1].id, auto_sync: false, share_with_project: true }]);
  });

  it("shows a returning computer as offline and keeps a teammate’s hosted controls read-only", async () => {
    rows = [{ ...shared("sophia"), sync_pending: false }];
    catalogReply = async () => reply({ hosted: true, connected: false, offline: true, items: [] });
    const user = await openSignedIn();
    const team = within(screen.getByRole("region", { name: "Shared chats" }));
    expect((team.getByRole("switch") as HTMLButtonElement).disabled).toBe(true);
    expect(team.queryByRole("button", { name: /Sync latest/ })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Connect a chat" }));
    expect(await screen.findByText(/Your connected computer is offline/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copy setup prompt" })).toBeNull();
  });

  it.each(["weiwei", "sophia"] as const)("pairs %s only with the selected project and keeps device management available", async uid => {
    projects = [project, anotherProject];
    const target = `/workspaces/${anotherProject.id}/agent-pairings`;
    intercept = (path, method) => path === target && method === "POST"
      ? reply({ code: "short-test-code", expires_at: new Date(Date.now() + 600000).toISOString() }, 201) : undefined;
    devices[anotherProject.id] = [{ id: "existing", owner_id: uid, name: "Existing assistant", provider: "Codex",
      state: "active", can_capture: false, can_read_history: true, created_at: "", last_seen_at: null },
      { id: "paired", owner_id: uid, name: "Chat sharing", provider: "CoForge", state: "paused",
        can_share_selected_chats: true, can_capture: false, can_read_history: false, created_at: "", last_seen_at: null }];
    const user = await openProjects(uid);
    await openProject(user, anotherProject);
    await user.click(screen.getByRole("button", { name: "Connect this computer" }));
    const dialog = within(screen.getByRole("dialog", { name: "Connect this computer" }));
    expect(dialog.getByText(anotherProject.name)).toBeTruthy();
    expect(dialog.getByText(/expires in 10 minutes/)).toBeTruthy();
    expect(mutations(target)).toHaveLength(0);
    await user.dblClick(dialog.getByRole("button", { name: "Copy setup prompt" }));
    expect(await dialog.findByText(/Copied\. Paste the prompt/)).toBeTruthy();
    const text = await navigator.clipboard.readText();
    expect(text).toContain('/api/agent/setup.py');
    expect(text).toContain('python3 -I');
    expect(text).toContain("--assistant codex");
    expect(text).toContain("--assistant claude");
    expect(text).toContain("--enable-sharing");
    expect(text).toContain(`"--workspace","${anotherProject.id}","--account","${uid}"`);
    expect(text).toContain("short-test-code");
    expect(text).not.toContain(anotherProject.name);
    expect(text).not.toContain(`test-token-${uid}`);
    expect(mutations(target)).toMatchObject([{ authorization: `Bearer test-token-${uid}`, body: { share_device: true } }]);
    await user.click(dialog.getByRole("button", { name: "Manage connected devices" }));
    expect(await screen.findByRole("heading", { name: "Existing assistant" })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(2);
    expect(screen.getByText("Shares chats you select")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Resume" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Connect for reading only" }));
    const reading = within(screen.getByRole("dialog", { name: "Connect for reading only" }));
    await user.click(reading.getByRole("button", { name: "Copy setup prompt" }));
    expect(await reading.findByText(/Copied. Paste the prompt/)).toBeTruthy();
    expect(await navigator.clipboard.readText()).not.toContain("--enable-sharing");
    expect(mutations(target)[1].body).toEqual({});
    await user.click(reading.getByRole("button", { name: "Close dialog" }));
    expect(mutations(`/workspaces/${anotherProject.id}/connections`)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Back to Another project" }));
    expect(await screen.findByRole("heading", { name: anotherProject.name })).toBeTruthy();
  });

  it("finds project-wide decisions on demand with one collaborator selected and opens the other collaborator’s cited message", async () => {
    rows = [shared("weiwei"), shared("sophia")];
    settings = { ...unconfigured, brief_model: "synthetic/summary", brief_provider: "openrouter" };
    const user = await openSignedIn("sophia");
    await user.click(screen.getByRole("button", { name: "Sophia Huang", exact: true }));
    expect(decisionCalls()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Find decisions" }));
    const table = await screen.findByRole("table", { name: "Decisions by topic" });
    expect(within(table).getByRole("rowheader", { name: "Filling" })).toBeTruthy();
    expect(within(table).getByText("Use salmon.")).toBeTruthy();
    expect(decisionCalls()).toHaveLength(1);
    expect(decisionCalls()[0]).toMatchObject({ authorization: "Bearer test-token-sophia", body: {} });
    expect(progressCalls()).toHaveLength(0);
    await user.click(within(table).getByRole("button", { name: source("weiwei").title + " · #2" }));
    await waitFor(() => expect(calls.some(call => call.path.startsWith(`/conversations/${rows[0].id}?`) && call.path.includes("around=2"))).toBe(true));
    expect(await screen.findByText("Use salmon.")).toBeTruthy();
  });

  it("keeps an empty decision result distinct from an error and leaves the project summary in place", async () => {
    rows = [shared("weiwei")];
    settings = { ...unconfigured, brief_model: "synthetic/summary", brief_provider: "openrouter" };
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    await screen.findByText("Synthetic project goal.");
    decisionReply = () => reply({ detail: "Could not verify the decisions." }, 502);
    await user.click(screen.getByRole("button", { name: "Find decisions" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Could not verify the decisions.");
    expect(screen.queryByText(/No confirmed decisions/)).toBeNull();
    decisionReply = () => reply({ decisions: [], stale: false, source_conversations: [{ id: rows[0].id, revision: 1 }],
      generated_at: rows[0].created_at, model: "synthetic/summary", provider: "openrouter", coverage: "Two test messages." });
    await user.click(screen.getByRole("button", { name: "Find decisions" }));
    expect(await screen.findByText("No confirmed decisions found in the shared chats.")).toBeTruthy();
    expect(screen.getByText("Synthetic project goal.")).toBeTruthy();
    expect(progressCalls()).toHaveLength(1);
  });

  it("signs out only this tab's token and ignores its late private catalog after another login", async () => {
    let finishOldCatalog!: (response: Reply) => void;
    catalogReply = uid => uid === "weiwei"
      ? new Promise(resolve => { finishOldCatalog = resolve; })
      : Promise.resolve(reply({ connected: true, items: [source("sophia")] }));
    sessionStorage.setItem("context-token", "test-token-weiwei");
    const user = userEvent.setup();
    render(<Workspace />);
    await openProject(user);
    await user.click(screen.getByRole("button", { name: "Connect a chat", exact: true }));
    await waitFor(() => expect(calls.some(call => call.path.endsWith("/device/chats"))).toBe(true));
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Sign in" });
    expect(mutations("/auth/logout")).toHaveLength(1);
    expect(mutations("/auth/logout")[0].authorization).toBe("Bearer test-token-weiwei");
    expect(sessionStorage.getItem("context-token")).toBeNull();
    await signIn(user, "sophia");
    await openProject(user);
    await openSharing(user, "sophia");
    await act(async () => { finishOldCatalog(reply({ connected: true, items: [source("weiwei")] })); });
    expect(screen.queryByRole("option", { name: /Synthetic weiwei approved chat/ })).toBeNull();
    expect(screen.getByRole("option", { name: /Synthetic sophia approved chat/ })).toBeTruthy();
    expect(sessionStorage.getItem("context-token")).toBe("test-token-sophia");
  });

  it("does not start duplicate sign-outs while the first request is pending", async () => {
    let finishLogout!: (response: Reply) => void;
    logoutReply = () => new Promise(resolve => { finishLogout = resolve; });
    const user = await openSignedIn();
    await user.dblClick(screen.getByRole("button", { name: "Sign out" }));
    expect(mutations("/auth/logout")).toHaveLength(1);
    await act(async () => { finishLogout(reply({ status: "signed_out" })); });
    await screen.findByRole("heading", { name: "Sign in" });
    await signIn(user, "sophia");
    expect(sessionStorage.getItem("context-token")).toBe("test-token-sophia");
  });

  it.each(["unshared", "narrowed", "edited", "fewer events"])("hides project reports after a source is %s", async change => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler, delay) => { if (delay === 3000) poll = handler as () => void; return 1; });
    rows = [shared("weiwei")];
    settings = { configured: true, provider: "openai", model: "synthetic-model", key_storage: "memory", mode: "provider" };
    const user = await openSignedIn();
    await user.click(screen.getByRole("button", { name: "Summarize project" }));
    await screen.findByText("Synthetic project goal.");
    await waitFor(() => expect((screen.getByRole("button", { name: "Refresh summary" }) as HTMLButtonElement).disabled).toBe(false));
    await user.click(screen.getByRole("button", { name: "Find decisions" }));
    await screen.findByRole("table", { name: "Decisions by topic" });
    rows = change === "unshared" ? [] : [{ ...rows[0], revision: 2,
      ...(change === "narrowed" ? { detail: "messages" as const } : change === "fewer events" ? { event_count: 1, message_count: 1 } : {}),
    }];
    await act(async () => { poll(); });
    await waitFor(() => expect(screen.queryByText("Synthetic project goal.")).toBeNull());
    expect(progressCalls()).toHaveLength(1);
    expect(screen.queryByText("Use salmon.")).toBeNull();
    expect(decisionCalls()).toHaveLength(1);
  });
});
