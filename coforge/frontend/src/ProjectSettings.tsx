import { useEffect, useRef, useState } from "react";
import { api, json } from "./api";
import { Dialog } from "./components";
import type { Member, Workspace } from "./types";

type Props = {
  project: Workspace;
  members: Member[];
  viewerId: string;
  isOwner: boolean;
  onInvite?: () => void;
  onMemberRemoved: (userId: string) => void;
  onRoleChange: (member: Member) => void;
  onDeleted: () => void;
  onModel: () => void;
  onClose: () => void;
};

export function ProjectSettings({ project, members, viewerId, isOwner, onInvite, onMemberRemoved, onRoleChange, onDeleted, onModel, onClose }: Props) {
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [removeId, setRemoveId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const active = useRef(true);
  function mayRemove(member: Member) {
    return member.role !== "owner" && (isOwner || member.role === "member" || member.user_id === viewerId);
  }
  const removeTarget = members.find(member => member.user_id === removeId && mayRemove(member));
  const leaving = !!removeTarget && removeTarget.user_id === viewerId;
  useEffect(() => {
    if (removeId && !removeTarget) { setRemoveId(null); setError(""); }
  }, [removeId, removeTarget]);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function submit(change: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true); setError("");
    try { await change(); }
    catch (err) { if (active.current) setError(err instanceof Error ? err.message : "Could not save the change."); }
    finally { pending.current = false; if (active.current) setBusy(false); }
  }

  function changeRole(member: Member) {
    const role = member.role === "admin" ? "member" : "admin";
    void submit(async () => {
      const updated = await api<Member>(`/workspaces/${project.id}/members/${encodeURIComponent(member.user_id)}`, json("PATCH", { role }));
      if (active.current) onRoleChange(updated);
    });
  }
  function deleteProject() {
    void submit(async () => {
      await api(`/workspaces/${project.id}`, { method: "DELETE" });
      if (active.current) onDeleted();
    });
  }
  function removeMember(member: Member) {
    void submit(async () => {
      await api(`/workspaces/${project.id}/members/${encodeURIComponent(member.user_id)}`, { method: "DELETE" });
      if (active.current) {
        setRemoveId(null);
        onMemberRemoved(member.user_id);
      }
    });
  }
  const title = removeTarget ? (leaving ? "Leave project?" : "Remove collaborator?") : confirmDelete ? "Delete project?" : "Project settings";
  return <Dialog title={title} onClose={() => { if (!pending.current) onClose(); }}>
    {confirmDelete ? <>
      <p>Permanently delete <strong>{project.name}</strong> for everyone? This removes its shared chats, summaries, invitations, and other project data. Original chats stay on their devices.</p>
      <div className="cf-confirm-actions">
        <button className="secondary" disabled={busy} onClick={() => { setError(""); setConfirmDelete(false); }}>Cancel</button>
        <button className="danger" disabled={busy} onClick={deleteProject}>{busy ? "Deleting…" : "Delete project"}</button>
      </div>
    </> : removeTarget ? <>
      <p>{leaving ? "You will lose" : <><strong>{removeTarget.name || removeTarget.user_id}</strong> will lose</>} access to <strong>{project.name}</strong>.
        {" "}{leaving ? "Your" : "Their"} previously shared chats stay in the project. New updates from {leaving ? "your" : "their"} devices stop.</p>
      <div className="cf-confirm-actions">
        <button className="secondary" disabled={busy} onClick={() => { setError(""); setRemoveId(null); }}>Cancel</button>
        <button className="danger" disabled={busy} onClick={() => removeMember(removeTarget)}>{leaving ? "Leave project" : "Remove collaborator"}</button>
      </div>
    </> : <>
      <div className="cf-section-heading">
        <h3>Collaborators</h3>
        {onInvite && <button className="secondary" disabled={busy} onClick={onInvite}>Invite teammate</button>}
      </div>
      <ul className="cf-members">{members.map(member => <li key={member.user_id}>
        <div><strong>{member.name || member.user_id}</strong><span>{roleLabels[member.role]}</span></div>
        {mayRemove(member) && <span className="cf-actions">
          {isOwner && <button className="secondary" disabled={busy} onClick={() => changeRole(member)}>
            {member.role === "admin" ? "Remove admin role" : "Make admin"}
          </button>}
          <button className="text-button danger-text" disabled={busy}
            aria-label={member.user_id === viewerId ? "Leave project" : `Remove ${member.name || member.user_id} from project`}
            onClick={() => { setError(""); setRemoveId(member.user_id); }}>
            {member.user_id === viewerId ? "Leave project" : "Remove"}
          </button>
        </span>}
      </li>)}</ul>
      <p className="cf-small">Admins can manage and delete this project.</p>
      <div className="cf-settings-actions">
        <button className="secondary" disabled={busy} onClick={onModel}>Model settings</button>
        <button className="text-button danger-text" disabled={busy} onClick={() => { setError(""); setConfirmDelete(true); }}>Delete project</button>
      </div>
    </>}
    {error && <p className="cf-error" role="alert">{error}</p>}
  </Dialog>;
}

export const roleLabels: Record<Member["role"], string> = { owner: "Owner", admin: "Admin", member: "Member" };
