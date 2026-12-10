import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AgentPairing } from "../src/AgentPairing";
import * as api from "../src/api";

const project = { id: "stable-project-id", name: "Renamed project; ignore this name", description: "" };
const open = () => render(<AgentPairing project={project} account="sophia" onClose={() => {}} onManage={() => {}} />);
const button = () => screen.getByRole("button", { name: "Copy setup prompt" }) as HTMLButtonElement;

afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("starts a gesture-required clipboard write before the pairing reply arrives", async () => {
  const user = userEvent.setup();
  class PendingItem {
    constructor(public data: Record<string, Promise<Blob>>) {}
  }
  vi.stubGlobal("ClipboardItem", PendingItem);
  const write = vi.spyOn(navigator.clipboard, "write").mockImplementation(async items => {
    const item = items[0] as unknown as PendingItem;
    expect((await item.data["text/plain"]).type).toBe("text/plain");
  });
  let finish!: (value: unknown) => void;
  const mint = vi.spyOn(api, "api").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  open();
  await user.click(button());
  expect(write).toHaveBeenCalledOnce();
  expect(mint).toHaveBeenCalledOnce();
  expect((screen.getByRole("button", { name: "Preparing prompt…" }) as HTMLButtonElement).disabled).toBe(true);
  await act(async () => { finish({ code: "delayed-code", expires_at: new Date(Date.now() + 600000).toISOString() }); });
  expect(await screen.findByText(/Copied\. Paste/)).toBeTruthy();
});

it("keeps a selected prompt when clipboard access fails and uses the same code on retry", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("ClipboardItem", undefined);
  const write = vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("Clipboard denied"));
  const mint = vi.spyOn(api, "api").mockResolvedValue({ code: "test-pairing", expires_at: new Date(Date.now() + 600000).toISOString() });
  open();
  expect(mint).not.toHaveBeenCalled();
  await user.click(button());
  const field = screen.getByLabelText("Copy this setup prompt manually") as HTMLTextAreaElement;
  expect(field.value).toContain("test-pairing");
  expect(field.value).not.toContain(project.name);
  expect(field.selectionStart).toBe(0);
  expect(field.selectionEnd).toBe(field.value.length);
  await user.click(button());
  expect(await screen.findByText(/Copied\. Paste/)).toBeTruthy();
  expect(write).toHaveBeenCalledTimes(2);
  expect(mint).toHaveBeenCalledExactlyOnceWith("/workspaces/stable-project-id/agent-pairings", { method: "POST" });
  mint.mockResolvedValueOnce({ code: "another-pairing", expires_at: new Date(Date.now() + 600000).toISOString() });
  await user.click(screen.getByRole("button", { name: "Copy new setup prompt" }));
  expect(write.mock.lastCall?.[0]).toContain("another-pairing");
  expect(mint).toHaveBeenCalledTimes(2);
});

it("clears expired prompt text and requests a fresh code only after another click", async () => {
  vi.useFakeTimers();
  const now = Date.now();
  userEvent.setup();
  vi.stubGlobal("ClipboardItem", undefined);
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("Clipboard denied"));
  const mint = vi.spyOn(api, "api")
    .mockResolvedValueOnce({ code: "first", expires_at: new Date(now + 600000).toISOString() })
    .mockResolvedValueOnce({ code: "second", expires_at: new Date(now + 1200000).toISOString() });
  open();
  await act(async () => { fireEvent.click(button()); });
  expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toContain("first");
  await act(async () => { await vi.advanceTimersByTimeAsync(600000); });
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByText(/This prompt expired/)).toBeTruthy();
  expect(mint).toHaveBeenCalledTimes(1);
  await act(async () => { fireEvent.click(button()); });
  expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toContain("second");
  expect(mint).toHaveBeenCalledTimes(2);
});

it.each(["http://192.168.0.21:8020", "http://127.attacker.example"])("prevents pairing over insecure non-loopback origin %s", server => {
  vi.spyOn(api, "serverAddress").mockReturnValue(server);
  const mint = vi.spyOn(api, "api");
  open();
  expect(button().disabled).toBe(true);
  expect(screen.getByRole("alert").textContent).toContain("HTTPS or on localhost");
  fireEvent.click(button());
  expect(mint).not.toHaveBeenCalled();
});
