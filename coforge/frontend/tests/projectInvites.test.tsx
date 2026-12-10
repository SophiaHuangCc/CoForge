import React from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { InviteTeammate, JoinProject } from "../src/ProjectInvites";

const code = "one_person_invitation_123";
const workspace = { id: "w1", name: "Team project", description: "Shared work" };
const invitation = { link: `/?invite=${code}`, expires_at: "2026-12-15T23:00:00Z" };
const response = (data: unknown, status = 200) => ({ ok: status < 400, status, json: async () => data });

beforeEach(() => {
  sessionStorage.clear();
  sessionStorage.setItem("context-token", "current-account-session");
  vi.stubGlobal("fetch", vi.fn(async () => response(invitation, 201)));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("creates an owner invitation only on request and copies the returned link", async () => {
  const user = userEvent.setup();
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  render(<InviteTeammate wid="project-a" onClose={vi.fn()} />);
  expect(fetch).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Create invitation link" }));
  expect(fetch).toHaveBeenCalledWith("/api/workspaces/project-a/invites", expect.objectContaining({
    method: "POST", headers: expect.objectContaining({ Authorization: "Bearer current-account-session" }),
  }));
  const link = screen.getByLabelText("Invitation link") as HTMLInputElement;
  expect(link.value).toBe(`${window.location.origin}/?invite=${code}`);
  expect(link.readOnly).toBe(true);
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  expect(copy).toHaveBeenCalledWith(link.value);
  expect(screen.getByRole("status").textContent).toBe("Link copied.");
});

it("keeps failed invitations retryable without claiming a link exists", async () => {
  const user = userEvent.setup();
  vi.mocked(fetch).mockResolvedValueOnce(response({ detail: "Only the project owner can invite teammates." }, 403) as Response);
  render(<InviteTeammate wid="project-a" onClose={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: "Create invitation link" }));
  expect(screen.getByRole("alert").textContent).toContain("Only the project owner");
  expect(screen.queryByLabelText("Invitation link")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Create invitation link" }));
  expect(screen.getByLabelText("Invitation link")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("selects the invitation for manual copy when clipboard access fails", async () => {
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("Clipboard denied"));
  render(<InviteTeammate wid="project-a" onClose={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: "Create invitation link" }));
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  const link = screen.getByLabelText("Invitation link") as HTMLInputElement;
  expect(document.activeElement).toBe(link);
  expect(link.selectionStart).toBe(0);
  expect(link.selectionEnd).toBe(link.value.length);
  expect(screen.getByRole("alert").textContent).toBe("Copy the selected link manually.");
  expect(screen.queryByRole("status")).toBeNull();
});

it("does not show a previous project's invitation after the project changes", async () => {
  let finish!: (value: unknown) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }) as Promise<Response>);
  const { rerender } = render(<InviteTeammate wid="project-a" onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Create invitation link" }));
  rerender(<InviteTeammate wid="project-b" onClose={vi.fn()} />);
  await act(async () => { finish(response(invitation, 201)); });
  expect(screen.queryByLabelText("Invitation link")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Create invitation link" }));
  expect(fetch).toHaveBeenLastCalledWith("/api/workspaces/project-b/invites", expect.anything());
});

it("requires explicit acceptance of an initial code and returns the full workspace", async () => {
  const user = userEvent.setup(), joined = vi.fn();
  vi.mocked(fetch).mockResolvedValue(response(workspace) as Response);
  render(<JoinProject initialCode={code} onJoined={joined} onClose={vi.fn()} />);
  expect(fetch).not.toHaveBeenCalled();
  expect((screen.getByLabelText("Invitation link or code") as HTMLInputElement).value).toBe(code);
  await user.click(screen.getByRole("button", { name: "Join project" }));
  expect(fetch).toHaveBeenCalledWith("/api/invites/accept", expect.objectContaining({ method: "POST", body: JSON.stringify({ code }) }));
  expect(joined).toHaveBeenCalledWith(workspace);
});

it("accepts a same-server invitation URL and leaves expired invitations editable", async () => {
  const user = userEvent.setup(), joined = vi.fn();
  vi.mocked(fetch).mockResolvedValueOnce(response({ detail: "This invitation has expired." }, 410) as Response)
    .mockResolvedValueOnce(response(workspace) as Response);
  render(<JoinProject onJoined={joined} onClose={vi.fn()} />);
  const field = screen.getByLabelText("Invitation link or code") as HTMLInputElement;
  await user.type(field, `${window.location.origin}/?invite=${code}`);
  await user.click(screen.getByRole("button", { name: "Join project" }));
  expect(screen.getByRole("alert").textContent).toContain("expired");
  expect(joined).not.toHaveBeenCalled();
  expect(field.disabled).toBe(false);
  await user.clear(field);
  await user.type(field, "fresh_invitation_code");
  await user.click(screen.getByRole("button", { name: "Join project" }));
  expect(fetch).toHaveBeenLastCalledWith("/api/invites/accept", expect.objectContaining({ body: JSON.stringify({ code: "fresh_invitation_code" }) }));
  expect(joined).toHaveBeenCalledWith(workspace);
});

it.each(["not a code", "https://another.example/?invite=one_person_invitation_123"])("rejects invalid or different-server invitations locally: %s", async value => {
  const user = userEvent.setup(), joined = vi.fn();
  render(<JoinProject initialCode={value} onJoined={joined} onClose={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: "Join project" }));
  expect(screen.getByRole("alert")).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
  expect(joined).not.toHaveBeenCalled();
});

it("prevents duplicate acceptance and accidental close while a join is pending", async () => {
  let finish!: (value: unknown) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }) as Promise<Response>);
  const joined = vi.fn(), close = vi.fn();
  render(<JoinProject initialCode={code} onJoined={joined} onClose={close} />);
  const form = screen.getByRole("button", { name: "Join project" }).closest("form")!;
  fireEvent.submit(form);
  fireEvent.submit(form);
  fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
  fireEvent.keyDown(document, { key: "Escape" });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(close).not.toHaveBeenCalled();
  await act(async () => { finish(response(workspace)); });
  expect(joined).toHaveBeenCalledTimes(1);
  fireEvent.keyDown(document, { key: "Escape" });
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
});
