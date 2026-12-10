import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConversationView } from "../src/history";
import type { AISummary, Conversation, Digest } from "../src/conversationTypes";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function syntheticHistory() {
  // Synthetic records; revision two represents a later upload, not a model call.
  const row: Conversation = {
    id: "synthetic-overview-chat",
    title: "Synthetic overview refresh",
    provider: "codex",
    owner_id: "weiwei",
    external_id: "synthetic-session",
    source_kind: "local",
    state: "watching",
    message_count: 2,
    event_count: 2,
    revision: 1,
    synced_at: "2026-11-23T10:00:00Z",
    checked_at: "2026-11-23T10:00:00Z",
    error: null,
    created_at: "2026-11-23T10:00:00Z",
  };
  const digest: Digest = {
    generator: "digest",
    source_revision: 1,
    through_ordinal: 2,
    counts: { human: 1, assistant: 1, tool_calls: 0, tool_results: 0, events: 0 },
    first_event_at: null,
    last_event_at: null,
    started_with: null,
    latest_request: null,
    latest_reply: { ordinal: 2, text: "Original reply from revision one." },
    requests: [],
    requests_total: 1,
    tools: [],
    files: [],
    files_total: 0,
    commands: [],
    commands_total: 0,
    errors: [],
    errors_total: 0,
  };
  return { row, digest };
}

it("keeps a failed expo overview refresh visibly stale and allows retrying it", async () => {
  let { row, digest } = syntheticHistory();
  let failSummary = false;
  const error = "The overview refresh could not reach storage.";
  const stale = "Newer shared history is available. This overview has not caught up yet.";
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input).replace(/^\/api/, "");
    const reply = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value });
    if (path === `/conversations/${row.id}/summary`) {
      return failSummary ? reply({ detail: error }, 503) : reply({ digest, ai: null });
    }
    if (path.startsWith(`/conversations/${row.id}?`)) {
      return reply({ ...row, messages: [], offset: 0, total: row.event_count, has_more: false });
    }
    throw new Error(`Unexpected overview request: ${path}`);
  }));
  const view = () => <ConversationView
    id={row.id}
    row={row}
    listLoaded={true}
    wid="expo-workspace"
    settings={{ configured: false, provider: null, model: null, key_storage: "", mode: "not_configured" }}
    canManage={false}
    isOwner={false}
    focus={null}
    presentation="expo"
    onBack={() => undefined}
    onGone={() => undefined}
    onManage={() => undefined}
    onAsk={() => undefined}
    onOpenModel={() => undefined}
  />;
  const user = userEvent.setup();
  const { rerender } = render(view());
  expect(await screen.findByText("Original reply from revision one.")).toBeTruthy();
  expect(screen.queryByText(stale)).toBeNull();

  failSummary = true;
  row = { ...row, revision: 2, message_count: 4, event_count: 4 };
  rerender(view());
  expect(await screen.findByText(error)).toBeTruthy();
  expect(screen.getByText(error).closest('[role="alert"]')).toBeTruthy();
  expect(screen.getByText(stale)).toBeTruthy();
  expect(screen.getByText("Original reply from revision one.")).toBeTruthy();
  expect(screen.queryByText(/always current/i)).toBeNull();

  failSummary = false;
  digest = { ...digest, source_revision: 2, through_ordinal: 4, latest_reply: { ordinal: 4, text: "Newer reply from revision two." } };
  await user.click(screen.getByRole("button", { name: "Retry overview" }));
  expect(await screen.findByText("Newer reply from revision two.")).toBeTruthy();
  await waitFor(() => {
    expect(screen.queryByText(error)).toBeNull();
    expect(screen.queryByText(stale)).toBeNull();
    expect(screen.queryByText("Original reply from revision one.")).toBeNull();
  });
});

it("keeps latest activity and cited AI context visible while the expo activity details are collapsed", async () => {
  let { row, digest } = syntheticHistory();
  digest = {
    ...digest,
    latest_request: { ordinal: 3, text: "Synthetic latest request." },
    requests: [{ id: "synthetic-request", ordinal: 1, text: "Synthetic earlier request." }],
    files: [{ path: "synthetic/example.ts", count: 1, ordinal: 2 }],
    files_total: 1,
  };
  let ai: AISummary | null = null;
  const paths: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input).replace(/^\/api/, "");
    paths.push(path);
    const reply = (value: unknown) => ({ ok: true, status: 200, json: async () => value });
    if (path === `/conversations/${row.id}/summary`) return reply({ digest, ai });
    if (path.startsWith(`/conversations/${row.id}?`)) return reply({ ...row, messages: [], offset: 0, total: 2, has_more: false });
    throw new Error(`Unexpected expo overview request: ${path}`);
  }));
  const view = () => <ConversationView
    id={row.id} row={row} listLoaded={true} wid="expo-workspace"
    settings={{ configured: false, provider: null, model: null, key_storage: "", mode: "not_configured" }}
    canManage={false} isOwner={false} focus={null} presentation="expo"
    onBack={() => undefined} onGone={() => undefined} onManage={() => undefined}
    onAsk={() => undefined} onOpenModel={() => undefined}
  />;
  const user = userEvent.setup();
  const { rerender } = render(view());
  const latest = await screen.findByText("Synthetic latest request.");
  expect(latest.closest("details")).toBeNull();
  expect(screen.getByText("Original reply from revision one.").closest("details")).toBeNull();
  expect(screen.getByRole("tab", { name: "Activity overview" })).toBeTruthy();
  const details = screen.getByText("Activity details").closest("details")!;
  expect(details.open).toBe(false);
  expect(details.contains(screen.getByText("Synthetic earlier request."))).toBe(true);
  expect(details.contains(screen.getByText("synthetic/example.ts"))).toBe(true);
  expect(details.contains(screen.getByText("human requests"))).toBe(true);
  await user.click(screen.getByText("Activity details"));
  expect(details.open).toBe(true);
  await user.click(screen.getByText("Activity details"));

  // This is a synthetic published-summary response, not a model invocation.
  ai = {
    id: "synthetic-summary", generator: "agent", provider: null, model: "Synthetic test model",
    created_by: "sophia", created_by_name: "Sophia", created_at: "2026-11-23T10:00:00Z",
    overview: "Synthetic summary of an earlier decision.", status: "Synthetic fixture.",
    coverage: "Synthetic test evidence only.", source_revision: 1, through_ordinal: 1,
    stale: true, new_events: 1, goals: [], discoveries: [], open_questions: [], assumptions: [], next_steps: [],
    decisions: [{ text: "Synthetic cited decision.", attribution: "human", citations: [{
      ordinal: 1, message_id: "synthetic-request", role: "user", kind: "message",
      quote: "Synthetic earlier request.", content_hash: "synthetic-hash",
    }] }],
  };
  row = { ...row, summary_id: ai.id };
  rerender(view());
  expect((await screen.findByText(ai.overview)).closest("details")).toBeNull();
  expect(screen.getByText(/1 new event since this summary/).closest("details")).toBeNull();
  expect(screen.getByText(/Written by Sophia's assistant/).closest("details")).toBeNull();
  expect(details.open).toBe(false);
  await user.click(screen.getByRole("button", { name: "#1" }));
  await waitFor(() => expect(paths.some(path => path.includes("around=1"))).toBe(true));
  expect(screen.getByRole("tab", { name: /Full history/ }).getAttribute("aria-selected")).toBe("true");
  expect(paths.filter(path => path.endsWith("/summary"))).toHaveLength(2);
});
