import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProjectSettings } from "../src/ProjectSettings";
import type { Member } from "../src/types";

const project = { id: "sample-project", name: "Sample project", description: "" };
const members: Member[] = [
  { user_id: "owner", name: "Project creator", role: "owner" },
  { user_id: "admin", name: "First admin", role: "admin" },
  { user_id: "second-admin", name: "Second admin", role: "admin" },
  { user_id: "member", name: "Project teammate", role: "member" },
];
function show(viewerId = "owner") {
  const props = {
    project, members, viewerId, isOwner: viewerId === "owner",
    onInvite: vi.fn(), onMemberRemoved: vi.fn(), onRoleChange: vi.fn(),
    onDeleted: vi.fn(), onClose: vi.fn(), onModel: vi.fn(),
  };
  const view = render(<ProjectSettings {...props} />);
  return { props, view, user: userEvent.setup() };
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("opens invitations and requires confirmation for each specific removal", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ status: "removed" }) });
  vi.stubGlobal("fetch", fetch);
  const { props, user } = show();
  await user.click(screen.getByRole("button", { name: "Invite teammate" }));
  expect(props.onInvite).toHaveBeenCalledOnce();
  expect(screen.queryByRole("button", { name: "Remove Project creator from project" })).toBeNull();
  const open = () => user.click(screen.getByRole("button", { name: "Remove First admin from project" }));
  await open();
  const confirmation = within(screen.getByRole("dialog", { name: "Remove collaborator?" }));
  expect(confirmation.getByText("First admin")).toBeTruthy();
  expect(confirmation.getByText("Sample project")).toBeTruthy();
  expect(confirmation.getByText(/previously shared chats stay in the project/)).toBeTruthy();
  await user.click(confirmation.getByRole("button", { name: "Cancel" }));
  expect(fetch).not.toHaveBeenCalled();
  await open();
  await user.click(screen.getByRole("button", { name: "Remove collaborator" }));
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("/api/workspaces/sample-project/members/admin", expect.objectContaining({ method: "DELETE" }));
  expect(props.onMemberRemoved).toHaveBeenCalledWith("admin");
});

it("lets admins remove a member or leave, and keeps protected accounts out of the removal flow", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({ detail: "Only the owner can remove another admin." }) });
  vi.stubGlobal("fetch", fetch);
  const { props, user } = show("admin");
  expect(screen.queryByRole("button", { name: "Remove Project creator from project" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Remove Second admin from project" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Leave project" }));
  expect(screen.getByRole("dialog", { name: "Leave project?" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("button", { name: "Remove Project teammate from project" }));
  await user.click(screen.getByRole("button", { name: "Remove collaborator" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Only the owner");
  expect(props.onMemberRemoved).not.toHaveBeenCalled();
});

it("dismisses removal if a teammate becomes a protected admin before confirmation", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const { props, user, view } = show("admin");
  await user.click(screen.getByRole("button", { name: "Remove Project teammate from project" }));
  view.rerender(<ProjectSettings {...props} members={members.map(person => person.user_id === "member" ? { ...person, role: "admin" } : person)} />);
  expect(screen.getByRole("dialog", { name: "Project settings" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Remove Project teammate from project" })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});
