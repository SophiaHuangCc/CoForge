import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App";
import { Dialog } from "../src/components";

let active = "sophia";
let commentCount = 0;
let postedComments: string[] = [];
let captured: any[] = [];
let connections: any[] = [];
let removedMember = false;
const decision = {
  revision: 0,
  id: "k1",
  category: "decision",
  content: "Keep the original source.",
  quote: "Decision: Keep the original source.",
  status: "proposed",
  session_id: "s1",
  thread_id: "t1",
  thread_title: "Designing authentication",
  edited_by: null,
  updated_at: "2026-11-03T07:00:00Z",
};
let item: any;
let humanItems: any[] = [];
const baseThread = {
  id: "t1",
  title: "Designing authentication",
  owner_id: "sophia",
  status: "open",
  coverage: "published_updates",
  agent_name: "Sophia’s agent",
  provider: "Common client",
  connection_id: "c1",
  connection_state: "active",
  last_seen_at: "2026-11-03T07:00:00Z",
  updated_at: "2026-11-03T07:00:00Z",
  created_at: "2026-11-03T06:00:00Z",
  update_count: 1,
  comment_count: 0,
};
let thread: any;

beforeEach(() => {
  sessionStorage.clear();
  active = "sophia";
  commentCount = 0;
  postedComments = [];
  captured = [];
  connections = [];
  removedMember = false;
  item = { ...decision };
  humanItems = [];
  thread = { ...baseThread };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: any, init: any = {}) => {
      const path = String(input).replace("/api", "");
      const data = init.body ? JSON.parse(init.body) : {};
      captured.push({ path, data, method: init.method || "GET" });
      let result: any;
      if (path === "/auth/demo-session") {
        active = data.user_id;
        result = {
          user_id: active,
          name: active === "sophia" ? "Sophia Huang" : "Weiwei Wu",
          token: active + "-token",
        };
      } else if (path === "/me")
        result = {
          id: active,
          name: active === "sophia" ? "Sophia Huang" : "Weiwei Wu",
        };
      else if (path === "/workspaces" && init.method === "POST")
        result = {
          id: "new-project",
          name: data.name,
          description: data.description,
        };
      else if (path === "/workspaces")
        result = [{ id: "w1", name: "Test project", description: "Synthetic" }];
      else if (path.includes("/connections") && init.method === "POST") {
        result = {
          id: "c2",
          name: data.name,
          provider: data.provider,
          owner_id: active,
          state: "active",
          sync_status: "awaiting_first_update",
          read_context: data.read_context,
          token: "test-credential-shown-once",
        };
        connections.push(result);
      } else if (path.includes("/connections"))
        result = connections.map(({ token, ...safe }) => safe);
      else if (path.includes("/members/weiwei") && init.method === "DELETE") {
        removedMember = true;
        result = { status: "removed" };
      } else if (path.includes("/members"))
        result = [
          { user_id: "sophia", name: "Sophia Huang", role: "owner" },
          { user_id: "weiwei", name: "Weiwei Wu", role: "member" },
        ].filter((member) => !removedMember || member.user_id !== "weiwei");
      else if (path.startsWith("/workspaces/") && path.includes("/threads?"))
        result = [{ ...thread, comment_count: commentCount }];
      else if (path.startsWith("/workspaces/") && path.includes("/knowledge"))
        result = [{ ...item }, ...humanItems];
      else if (path === "/threads/t1/comments" && init.method === "POST") {
        commentCount++;
        postedComments.push(data.content);
        result = {
          id: "comment" + commentCount,
          user_id: active,
          content: data.content,
        };
      } else if (path === "/threads/t1" && init.method === "PATCH") {
        thread.status = data.status;
        result = { ...thread };
      } else if (path === "/threads/t1")
        result = {
          ...thread,
          updates: [
            {
              id: "u1",
              session_id: "s1",
              content: "Decision: Keep the original source.",
              summary: "Keep the original source.",
              status: "completed",
              error: null,
              agent_name: "Sophia’s agent",
              provider: "Common client",
              owner_id: "sophia",
              created_at: "2026-11-03T07:00:00Z",
            },
          ],
          comments: postedComments.map((content, i) => ({
            id: "comment" + i,
            user_id: active,
            content,
            kind: "comment",
            created_at: "2026-11-03T07:01:00Z",
          })),
          knowledge: [{ ...item }, ...humanItems],
        };
      else if (path === "/comments/comment0/knowledge") {
        result = { ...decision, ...data, id: "human-k1", status: "proposed" };
        humanItems.push(result);
      } else if (path === "/knowledge/k1" && init.method === "PATCH") {
        if (
          data.expected_revision !== undefined &&
          data.expected_revision !== item.revision
        ) {
          return {
            ok: false,
            json: async () => ({
              detail:
                "Another person updated this item. Load the latest content and review it before saving again.",
            }),
          } as Response;
        }
        item = {
          ...item,
          ...data,
          revision: item.revision + 1,
          edited_by: active,
        };
        result = item;
      } else if (path === "/knowledge/k1") result = { ...item };
      else if (path === "/knowledge/k1/history") result = [];
      else if (path === "/sessions/s1")
        result = {
          id: "s1",
          title: "Original source",
          transcript: "Decision: Keep the original source.",
          source: "Sophia’s agent",
          status: "completed",
          user_id: "sophia",
          created_at: "2026-11-03T07:00:00Z",
        };
      else throw new Error("Unhandled mocked endpoint " + path);
      return { ok: true, json: async () => result };
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
async function enter(options: Parameters<typeof userEvent.setup>[0] = {}) {
  const user = userEvent.setup(options);
  render(<App />);
  await user.click(
    await screen.findByRole("button", { name: "Continue as Sophia Huang" }),
  );
  await screen.findByRole("button", { name: /Designing authentication/ });
  return user;
}

describe("collaborative workspace", () => {
  it("requires an explicit local identity and displays persistent threads", async () => {
    await enter();
    expect(sessionStorage.getItem("context-token")).toBe("sophia-token");
    expect(screen.getByText("Selected updates")).toBeTruthy();
    expect(screen.getByLabelText("LOCAL DEMO IDENTITY")).toBeTruthy();
  });
  it("lets a human comment, confirm context and resolve a connected thread", async () => {
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: /Designing authentication/ }),
    );
    await screen.findByText("Conversation & updates");
    await user.type(
      screen.getByLabelText("Add your perspective"),
      "Agreed. Keep the source.",
    );
    await user.click(screen.getByRole("button", { name: /Post comment/ }));
    expect(await screen.findByText("Agreed. Keep the source.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(item.status).toBe("confirmed"));
    await user.click(screen.getByRole("button", { name: "Resolve thread" }));
    await screen.findByRole("button", { name: "Reopen thread" });
    expect(
      captured.some(
        (c) =>
          c.path === "/threads/t1/comments" &&
          c.data.content === "Agreed. Keep the source.",
      ),
    ).toBe(true);
  });
  it("preserves a human comment as a source-backed knowledge proposal", async () => {
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: /Designing authentication/ }),
    );
    await screen.findByText("Conversation & updates");
    await user.type(
      screen.getByLabelText("Add your perspective"),
      "We should keep source evidence with every decision.",
    );
    await user.click(screen.getByRole("button", { name: /Post comment/ }));
    await user.click(
      await screen.findByRole("button", { name: "Save as project context" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Save human insight as project context",
    });
    expect(
      (
        within(dialog).getByLabelText(
          "Exact supporting quote",
        ) as HTMLTextAreaElement
      ).value,
    ).toBe("We should keep source evidence with every decision.");
    await user.click(
      within(dialog).getByRole("button", { name: "Save proposal" }),
    );
    await waitFor(() => expect(humanItems.length).toBe(1));
    expect(humanItems[0].status).toBe("proposed");
    expect(
      captured.some(
        (c) =>
          c.path === "/comments/comment0/knowledge" &&
          c.data.quote ===
            "We should keep source evidence with every decision.",
      ),
    ).toBe(true);
  });
  it("shows original evidence and preserves it when knowledge is corrected", async () => {
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: "Shared knowledge 1" }),
    );
    await user.click(screen.getByRole("button", { name: "Correct" }));
    const dialog = screen.getByRole("dialog");
    const text = within(dialog).getByLabelText("Shared knowledge");
    await user.clear(text);
    await user.type(text, "Preserve the original evidence for human review.");
    await user.click(
      within(dialog).getByRole("button", { name: "Save correction" }),
    );
    await waitFor(() =>
      expect(item.content).toBe(
        "Preserve the original evidence for human review.",
      ),
    );
    expect(item.quote).toBe("Decision: Keep the original source.");
    await user.click(
      screen.getByRole("button", { name: "Designing authentication" }),
    );
    expect(
      await screen.findByRole("dialog", { name: "Original source" }),
    ).toBeTruthy();
  });
  it("preserves a conflicting draft and lets the human deliberately reload", async () => {
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: "Shared knowledge 1" }),
    );
    await user.click(screen.getByRole("button", { name: "Correct" }));
    const dialog = screen.getByRole("dialog");
    const field = within(dialog).getByLabelText("Shared knowledge");
    await user.clear(field);
    await user.type(field, "My unsaved correction.");
    item = { ...item, revision: 1, content: "A teammate’s newer correction." };
    await user.click(
      within(dialog).getByRole("button", { name: "Save correction" }),
    );
    expect(
      (await screen.findAllByText(/Another person updated this item/)).length,
    ).toBeGreaterThan(0);
    expect((field as HTMLTextAreaElement).value).toBe("My unsaved correction.");
    await user.click(
      within(dialog).getByRole("button", {
        name: "Load latest content (replaces this draft)",
      }),
    );
    await waitFor(() =>
      expect((field as HTMLTextAreaElement).value).toBe(
        "A teammate’s newer correction.",
      ),
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Save correction" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(item.revision).toBe(2);
  });
  it("creates a connection and shows the private credential only in setup", async () => {
    const user = await enter();
    await user.click(screen.getByRole("button", { name: "Connect an agent" }));
    await user.type(
      screen.getByLabelText("Agent display name"),
      "My project agent",
    );
    await user.click(screen.getByRole("button", { name: "Create connection" }));
    expect(
      await screen.findByText("test-credential-shown-once", {
        selector: "code",
      }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(
      screen.queryByText("test-credential-shown-once", { selector: "code" }),
    ).toBeNull();
    expect(
      await screen.findByText("My project agent", { selector: "h3" }),
    ).toBeTruthy();
  });
  it("lets the project owner deliberately remove a teammate’s access", async () => {
    const user = await enter();
    await user.click(screen.getByRole("button", { name: "People" }));
    await user.click(
      screen.getByRole("button", { name: "Remove Weiwei Wu's project access" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Remove this person’s project access?",
    });
    await user.click(
      within(dialog).getByRole("button", { name: "Remove project access" }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("button", {
          name: "Remove Weiwei Wu's project access",
        }),
      ).toBeNull(),
    );
    expect(removedMember).toBe(true);
  });
  it("switches between distinct demo identities", async () => {
    const user = await enter();
    await user.selectOptions(
      screen.getByLabelText("LOCAL DEMO IDENTITY"),
      "weiwei",
    );
    await waitFor(() =>
      expect(sessionStorage.getItem("context-token")).toBe("weiwei-token"),
    );
    expect(
      (screen.getByLabelText("LOCAL DEMO IDENTITY") as HTMLSelectElement).value,
    ).toBe("weiwei");
  });
  it("filters knowledge and communicates an empty result", async () => {
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: "Shared knowledge 1" }),
    );
    await user.type(
      screen.getByLabelText("Search shared knowledge"),
      "no matching claim",
    );
    expect(await screen.findByText("No matching knowledge")).toBeTruthy();
  });
  it("keeps server errors visible in a form", async () => {
    const user = await enter();
    await user.click(screen.getByRole("button", { name: "Connect an agent" }));
    vi.mocked(fetch).mockResolvedValueOnce({
      ok: false,
      json: async () => ({ detail: "Workspace access denied" }),
    } as Response);
    await user.type(
      screen.getByLabelText("Agent display name"),
      "Denied agent",
    );
    await user.click(screen.getByRole("button", { name: "Create connection" }));
    expect(
      (await screen.findAllByText("Workspace access denied")).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

describe("update delivery and source safety", () => {
  it("waits for slow polls instead of continually invalidating their response", async () => {
    let tick: (() => void) | undefined;
    const interval = globalThis.setInterval;
    const spy = vi.spyOn(globalThis, "setInterval").mockImplementation(((
      callback: any,
      delay: any,
      ...args: any[]
    ) => {
      if (delay === 3000) tick = callback;
      return interval(callback, delay, ...args);
    }) as typeof setInterval);
    try {
      await enter();
      const original = vi.mocked(fetch).getMockImplementation()!;
      let release: ((value: Response) => void) | undefined;
      let threadRequests = 0;
      vi.mocked(fetch).mockImplementation((input, init) => {
        if (String(input).includes("/threads?")) {
          threadRequests++;
          return new Promise<Response>((resolve) => {
            release = resolve;
          });
        }
        return original(input, init);
      });
      await act(async () => {
        tick!();
      });
      await act(async () => {
        tick!();
        tick!();
        tick!();
      });
      expect(threadRequests).toBe(1);
      await act(async () => {
        release!({
          ok: true,
          json: async () => [
            { ...baseThread, title: "A newly arrived remote update" },
          ],
        } as Response);
      });
      expect(
        screen.getByRole("button", { name: "A newly arrived remote update" }),
      ).toBeTruthy();
    } finally {
      spy.mockRestore();
    }
  });
  it("renders hostile source content as text", async () => {
    item.content = '<img src=x onerror="alert(1)">';
    const user = await enter();
    await user.click(
      screen.getByRole("button", { name: "Shared knowledge 1" }),
    );
    expect(screen.getByText('<img src=x onerror="alert(1)">')).toBeTruthy();
    expect(document.querySelector("img[onerror]")).toBeNull();
  });
});

describe("dialog accessibility", () => {
  it("retains input focus across edits and handles Escape", async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    const Test = () => {
      const [value, setValue] = React.useState("");
      return (
        <Dialog title="Focus test" onClose={() => close()}>
          <label>
            Value
            <input value={value} onChange={(e) => setValue(e.target.value)} />
          </label>
        </Dialog>
      );
    };
    render(<Test />);
    const input = screen.getByLabelText("Value");
    await user.type(input, "continuous typing");
    expect((input as HTMLInputElement).value).toBe("continuous typing");
    expect(document.activeElement).toBe(input);
    await user.keyboard("{Escape}");
    expect(close).toHaveBeenCalledOnce();
  });
});
