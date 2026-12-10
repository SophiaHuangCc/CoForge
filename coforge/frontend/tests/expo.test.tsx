import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Expo from "../src/Expo";
import type { Conversation, Digest, LocalSource } from "../src/conversationTypes";

// Explicitly synthetic. These tests never read a computer's real chat catalog.
const source: LocalSource = {
  id: "synthetic-local-chat",
  provider: "codex",
  title: "Synthetic expo sharing chat",
  external_id: "synthetic-session",
  project: "/synthetic/coforge",
  updated_at: "2026-11-23T10:00:00Z",
};
const shared: Conversation = {
  id: "shared-chat",
  title: source.title,
  provider: source.provider,
  owner_id: "weiwei",
  owner_name: "Weiwei Wu",
  external_id: source.external_id,
  source_kind: "local",
  state: "watching",
  detail: "full",
  message_count: 2,
  event_count: 2,
  tool_count: 0,
  revision: 1,
  synced_at: "2026-11-23T10:00:00Z",
  checked_at: "2026-11-23T10:00:00Z",
  error: null,
  created_at: "2026-11-23T10:00:00Z",
};
const digest: Digest = {
  generator: "digest", source_revision: 1, through_ordinal: 2,
  counts: { human: 1, assistant: 1, tool_calls: 0, tool_results: 0, events: 0 },
  first_event_at: null, last_event_at: null, started_with: null,
  latest_request: { ordinal: 1, text: "Synthetic request: share only this chat." },
  latest_reply: { ordinal: 2, text: "Synthetic reply: keep the original evidence." },
  requests: [], requests_total: 1, tools: [], files: [], files_total: 0,
  commands: [], commands_total: 0, errors: [], errors_total: 0,
};
type Call = { path: string; method: string; body: Record<string, unknown>; authorization: string | null };
type Reply = { ok: boolean; status: number; json: () => Promise<unknown> };
const reply = (value: unknown, status = 200): Reply => ({ ok: status < 400, status, json: async () => value });
let calls: Call[];
let mode: "demo" | "accounts";
let conversations: Conversation[];
let shareReply: (() => Promise<Reply>) | null;
let listReply: (() => Promise<Reply>) | null;
let catalogReply: (() => Promise<Reply>) | null;

function shares() {
  return calls.filter((call) => call.path.endsWith("/conversations/attach"));
}

beforeEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, "", "/?expo=1");
  calls = [];
  mode = "demo";
  conversations = [];
  shareReply = null;
  listReply = null;
  catalogReply = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const path = String(input).replace(/^\/api/, "");
    const method = init.method || "GET";
    const body = init.body ? JSON.parse(String(init.body)) : {};
    const authorization = new Headers(init.headers).get("Authorization");
    calls.push({ path, method, body, authorization });
    if (path === "/auth/config") return reply({ mode });
    if (path === "/auth/demo-session") {
      const id = body.user_id;
      return reply({ user_id: id, name: id === "weiwei" ? "Weiwei Wu" : "Sophia Huang", token: `demo-${id}` });
    }
    if (path === "/workspaces") return reply([{ id: "expo-workspace", name: "CS146S team", description: "Synthetic test workspace" }]);
    if (path.startsWith("/workspaces/expo-workspace/local-conversations?")) return catalogReply ? catalogReply() : reply({ items: [source] });
    if (path === "/workspaces/expo-workspace/conversations") return listReply ? listReply() : reply([...conversations]);
    if (path === "/workspaces/expo-workspace/conversations/attach") {
      if (shareReply) return shareReply();
      conversations = [{ ...shared }];
      return reply(shared, 201);
    }
    if (path === `/conversations/${shared.id}/summary`) return reply({ digest, ai: null });
    if (path.startsWith(`/conversations/${shared.id}?`)) return reply({
      ...conversations[0], offset: 0, total: 2, has_more: false,
      messages: [
        { id: "synthetic-human", ordinal: 1, role: "user", kind: "message", content: digest.latest_request!.text, timestamp: shared.created_at },
        { id: "synthetic-assistant", ordinal: 2, role: "assistant", kind: "message", content: digest.latest_reply!.text, timestamp: shared.created_at },
      ],
    });
    if (path === `/conversations/${shared.id}` && method === "PATCH") {
      conversations = [{ ...conversations[0], state: body.state as Conversation["state"] }];
      return reply(conversations[0]);
    }
    throw new Error(`Unexpected expo request: ${method} ${path}`);
  }));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function openExpo() {
  const user = userEvent.setup();
  render(<Expo />);
  await screen.findByRole("button", { name: `Share ${source.title}` });
  return user;
}

describe("solo expo sharing", () => {
  it("discovers local metadata without reading or sharing any conversation automatically", async () => {
    await openExpo();
    expect(calls.some((call) => call.path.includes("local-conversations?"))).toBe(true);
    expect(calls.some((call) => call.path.includes("/preview"))).toBe(false);
    expect(shares()).toHaveLength(0);
    expect(calls.some((call) => call.path.startsWith("/conversations/"))).toBe(false);
  });

  it("shares exactly the selected chat with one click and waits for the storage receipt", async () => {
    let finish!: (response: Reply) => void;
    shareReply = () => new Promise((resolve) => { finish = resolve; });
    const user = await openExpo();
    const shareButton = screen.getByRole("button", { name: `Share ${source.title}` });
    const row = shareButton.closest("article")!;
    await user.click(shareButton);
    await waitFor(() => expect(shares()).toHaveLength(1));
    expect(shares()[0]).toMatchObject({
      method: "POST",
      body: { source_id: source.id, title: source.title, share_with_project: true },
      authorization: "Bearer demo-weiwei",
    });
    expect(within(row).queryByText(/^Shared/)).toBeNull();
    expect((shareButton as HTMLButtonElement).disabled).toBe(true);
    expect(calls.some((call) => call.path.includes("/preview"))).toBe(false);
    conversations = [{ ...shared }];
    await act(async () => { finish(reply(shared, 201)); });
    await waitFor(() => expect(within(row).getByText(/^Shared/)).toBeTruthy());
    expect(shares()).toHaveLength(1);
  });

  it("keeps a failed share retryable and never reports it as shared", async () => {
    shareReply = async () => reply({ detail: "The source could not be read. Try again." }, 422);
    const user = await openExpo();
    const row = screen.getByRole("button", { name: `Share ${source.title}` }).closest("article")!;
    await user.click(within(row).getByRole("button", { name: `Share ${source.title}` }));
    expect(await screen.findByText("The source could not be read. Try again.")).toBeTruthy();
    expect(within(row).queryByText(/^Shared/)).toBeNull();
    expect((within(row).getByRole("button", { name: `Share ${source.title}` }) as HTMLButtonElement).disabled).toBe(false);
    shareReply = null;
    await user.click(within(row).getByRole("button", { name: `Share ${source.title}` }));
    await waitFor(() => expect(within(row).getByText(/^Shared/)).toBeTruthy());
    expect(shares()).toHaveLength(2);
  });

  it("does not let an older team-list response erase a newly stored share", async () => {
    let poll!: () => void;
    vi.spyOn(window, "setInterval").mockImplementation((handler) => {
      poll = handler as () => void;
      return 1;
    });
    const user = await openExpo();
    let finishOldList!: (response: Reply) => void;
    listReply = () => new Promise((resolve) => { finishOldList = resolve; });
    const before = calls.filter(call => call.path === "/workspaces/expo-workspace/conversations").length;
    await act(async () => { poll(); });
    expect(calls.filter(call => call.path === "/workspaces/expo-workspace/conversations")).toHaveLength(before + 1);
    const row = screen.getByRole("button", { name: `Share ${source.title}` }).closest("article")!;
    await user.click(within(row).getByRole("button", { name: `Share ${source.title}` }));
    await waitFor(() => expect(within(row).getByText(/^Shared/)).toBeTruthy());
    // This response began before sharing and contains the then-empty team list.
    await act(async () => { finishOldList(reply([])); });
    expect(within(row).getByText(/^Shared/)).toBeTruthy();
    expect(within(row).queryByRole("button", { name: `Share ${source.title}` })).toBeNull();
  });

  it("shows Sophia the stored team copy without discovering Weiwei's private catalog again", async () => {
    const user = await openExpo();
    await user.click(screen.getByRole("button", { name: `Share ${source.title}` }));
    await waitFor(() => expect(conversations).toHaveLength(1));
    const before = calls.length;
    await user.selectOptions(screen.getByLabelText("Demo view"), "sophia");
    await waitFor(() => expect(calls.slice(before).some((call) => call.path === "/workspaces/expo-workspace/conversations" && call.authorization === "Bearer demo-sophia")).toBe(true));
    expect(await screen.findByText(source.title)).toBeTruthy();
    expect(screen.queryByRole("button", { name: `Share ${source.title}` })).toBeNull();
    expect(calls.slice(before).some((call) => call.path.includes("local-conversations"))).toBe(false);
    expect(sessionStorage.getItem("context-token")).toBe("demo-sophia");
    expect(screen.getByRole("option", { name: /Sophia.*simulated/i })).toBeTruthy();
  });

  it("hands the exact selected chat to Sophia, opens its evidence, and returns to owner controls", async () => {
    const user = await openExpo();
    await user.click(screen.getByRole("button", { name: `Share ${source.title}` }));
    const before = calls.length;
    await user.click(await screen.findByRole("button", { name: "View as Sophia" }));
    expect(await screen.findByRole("heading", { name: source.title })).toBeTruthy();
    expect(await screen.findByRole("button", { name: /Synthetic reply: keep the original evidence/ })).toBeTruthy();
    expect(calls.slice(before).some(call => call.path === `/conversations/${shared.id}/summary` && call.authorization === "Bearer demo-sophia")).toBe(true);
    expect(calls.slice(before).some(call => call.path.includes("local-conversations"))).toBe(false);
    await user.click(screen.getByRole("button", { name: /Synthetic reply: keep the original evidence/ }));
    await waitFor(() => expect(calls.some(call => call.path.includes(`/conversations/${shared.id}?`) && call.path.includes("around=2") && call.authorization === "Bearer demo-sophia")).toBe(true));
    expect(screen.getByRole("tab", { name: /Full history/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.queryByRole("button", { name: "Pause updates" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Return to Weiwei" }));
    await user.click(await screen.findByRole("button", { name: "Pause updates" }));
    expect(await screen.findByText("Updates paused. The shared history remains available.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Resume updates" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "View as Sophia" }));
    expect(await screen.findByRole("heading", { name: source.title })).toBeTruthy();
    expect(shares()).toHaveLength(1);
  });

  it("opens the shared workspace while discovery is pending and ignores late private results after switching views", async () => {
    let finishCatalog!: (response: Reply) => void;
    catalogReply = () => new Promise(resolve => { finishCatalog = resolve; });
    conversations = [{ ...shared }];
    const user = userEvent.setup();
    render(<Expo />);
    expect(await screen.findByText("Finding your local chats…")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Team conversations/ }));
    await user.click(await screen.findByRole("button", { name: "Open conversation" }));
    expect(await screen.findByRole("heading", { name: source.title })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "View as Sophia" }));
    await screen.findByRole("button", { name: "Return to Weiwei" });
    await act(async () => { finishCatalog(reply({ items: [source] })); });
    expect(screen.queryByRole("button", { name: /My conversations/ })).toBeNull();
    expect(screen.queryByRole("button", { name: `Share ${source.title}` })).toBeNull();
    expect(sessionStorage.getItem("context-token")).toBe("demo-sophia");
  });

  it("keeps a failed catalog separate from shared history and supports retry", async () => {
    catalogReply = async () => reply({ detail: "Local catalog is unavailable." }, 503);
    conversations = [{ ...shared }];
    const user = userEvent.setup();
    render(<Expo />);
    expect(await screen.findByText(/Local catalog is unavailable/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Team conversations/ }));
    expect(await screen.findByRole("button", { name: "Open conversation" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /My conversations/ }));
    catalogReply = null;
    await user.click(screen.getByRole("button", { name: "Retry finding chats" }));
    expect(await screen.findByRole("button", { name: "Open" })).toBeTruthy();
    expect(screen.queryByText(/Local catalog is unavailable/)).toBeNull();
    expect(shares()).toHaveLength(0);
  });

  it("reuses the pending scan when returning to Weiwei during cold discovery", async () => {
    let finishCatalog!: (response: Reply) => void;
    catalogReply = () => new Promise(resolve => { finishCatalog = resolve; });
    const user = userEvent.setup();
    render(<Expo />);
    await screen.findByText("Finding your local chats…");
    await user.selectOptions(screen.getByLabelText("Demo view"), "sophia");
    await screen.findByRole("button", { name: "Switch to Weiwei" });
    await user.selectOptions(screen.getByLabelText("Demo view"), "weiwei");
    await screen.findByText("Finding your local chats…");
    expect(calls.filter(call => call.path.includes("local-conversations?"))).toHaveLength(1);
    await act(async () => { finishCatalog(reply({ items: [source] })); });
    expect(await screen.findByRole("button", { name: `Share ${source.title}` })).toBeTruthy();
    expect(shares()).toHaveLength(0);
  });

  it("refuses the demo on an accounts server before requesting a demo identity or local history", async () => {
    mode = "accounts";
    await act(async () => { render(<Expo />); });
    await waitFor(() => expect(calls.some((call) => call.path === "/auth/config")).toBe(true));
    expect(calls.some((call) => call.path === "/auth/demo-session")).toBe(false);
    expect(calls.some((call) => call.path.includes("local-conversations"))).toBe(false);
    expect(calls.some((call) => call.path === "/workspaces")).toBe(false);
    expect(screen.queryByRole("button", { name: `Share ${source.title}` })).toBeNull();
    expect(sessionStorage.getItem("context-token")).toBeNull();
  });
});
