import { Download, MessageSquare, Unlink, Users } from "lucide-react";
import { useId } from "react";
import { count, time } from "./api";
import { State, toolLabel } from "./history";
import { roleLabels } from "./ProjectSettings";
import type { Conversation } from "./conversationTypes";
import type { Member } from "./types";

export function AutoSync({ title, enabled, disabled, ownerName, onChange }: {
  title: string; enabled: boolean; disabled?: boolean; ownerName?: string; onChange?: (enabled: boolean) => void;
}) {
  const ownerHint = useId();
  return <div className="cf-auto-sync-control">
    <button type="button" role="switch" aria-checked={enabled} aria-label={`Auto-sync for ${title}`}
      aria-describedby={onChange ? undefined : ownerHint}
      className="cf-auto-sync" disabled={disabled || !onChange} onClick={() => onChange?.(!enabled)}>
      <span className="cf-switch-track" aria-hidden="true"><span /></span>
      <span>Auto-sync</span><span className="cf-switch-value">{enabled ? "On" : "Off"}</span>
    </button>
    {!onChange && <span className="cf-sync-owner" id={ownerHint}>Controlled by {ownerName || "the chat owner"}</span>}
  </div>;
}

export function supportsAutoSync(row: Conversation) {
  return (row.source_kind === "local" || row.source_kind === "connector") &&
    (row.state === "watching" || row.state === "paused" || row.state === "unavailable");
}

export function RemoveChatButton({ title, disabled, onClick }: { title: string; disabled: boolean; onClick: () => void }) {
  return <button className="cf-icon" disabled={disabled} aria-label={`Remove ${title} from project`} title="Remove from project" onClick={onClick}>
    <Unlink size={16} aria-hidden="true" />
  </button>;
}

type Props = {
  viewerId: string;
  members: Member[];
  rows: Conversation[];
  loaded: boolean;
  selected: string | null;
  busy: boolean;
  onSelect: (id: string | null) => void;
  onOpen: (id: string) => void;
  onDownload: (chat: Conversation) => void;
  canRemove: (chat: Conversation) => boolean;
  onRemove: (chat: Conversation) => void;
  onAutoSync: (chat: Conversation, enabled: boolean) => void;
  canSyncNow: (chat: Conversation) => boolean;
  onSyncNow: (chat: Conversation) => void;
};

export function CollaboratorChats({ viewerId, members, rows, loaded, selected, busy, onSelect, onOpen, onDownload, canRemove, onRemove, onAutoSync, canSyncNow, onSyncNow }: Props) {
  const people = new Map<string, { name: string; role?: Member["role"]; chats: Conversation[] }>();
  for (const member of members) people.set(member.user_id, { name: member.name || member.user_id, role: member.role, chats: [] });
  for (const row of rows) {
    let person = people.get(row.owner_id);
    if (!person) {
      person = { name: row.owner_name || row.owner_id, chats: [] };
      people.set(row.owner_id, person);
    }
    person.chats.push(row);
  }
  const person = selected ? people.get(selected) : undefined;
  const visible = person ? person.chats : rows;
  return <div className="cf-context-browser">
    <nav className="cf-people-nav" aria-label="Collaborators">
      <h2>Collaborators</h2>
      <button className="cf-person-filter" aria-pressed={!person} onClick={() => onSelect(null)}>
        <span className="cf-person-icon"><Users size={16} aria-hidden="true" /></span>
        <span>Everyone</span><span className="cf-person-count">{rows.length}</span>
      </button>
      {Array.from(people, ([id, entry]) => <button key={id} className="cf-person-filter" aria-label={entry.name}
        aria-pressed={id === selected} onClick={() => onSelect(id)}>
        <span className="cf-person-icon" aria-hidden="true">{entry.name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join("")}</span>
        <span className="cf-person-name">{entry.name}<small>{entry.role ? roleLabels[entry.role] : "Former member"}</small></span>
        <span className="cf-person-count">{entry.chats.length}</span>
      </button>)}
    </nav>
    <section className="cf-team-panel" aria-label="Shared chats">
      <div className="cf-section-heading"><h2>{person ? person.name + "’s chats" : "Shared chats"} <span className="cf-count">{visible.length}</span></h2></div>
      {!loaded && <p className="cf-muted" role="status">Loading chats…</p>}
      {loaded && !visible.length && <p className="cf-empty">{person ? person.name + " hasn’t shared any chats here yet." : "No shared chats yet."}</p>}
      {visible.map(row => {
        const hosted = typeof row.sync_pending === "boolean";
        const hasHistory = !hosted || !!row.synced_at || (row.event_count ?? row.message_count) > 0;
        const updated = row.last_event_at || row.synced_at || (!hosted && row.created_at);
        return <article className="cf-chat" key={row.id}>
          <MessageSquare size={18} aria-hidden="true" />
          <div><button className="cf-chat-title" disabled={!hasHistory} onClick={() => onOpen(row.id)}>{row.title}</button>
            <p>{!person && <>{row.owner_name || row.owner_id} · </>}{toolLabel(row.provider)} · {count(row.message_count, "message")}
              {updated && <> · <span>Last updated: <time dateTime={updated} title={new Date(updated).toLocaleString()}>{time(updated)}</time></span></>}
            </p>
            <div className="cf-row-sync">
              {supportsAutoSync(row) && <AutoSync title={row.title} enabled={row.state !== "paused"} disabled={busy} ownerName={row.owner_name || row.owner_id}
                onChange={row.owner_id === viewerId ? enabled => onAutoSync(row, enabled) : undefined} />}
              {canSyncNow(row) && <button className="text-button" disabled={busy || row.sync_pending} aria-label={`Sync latest for ${row.title}`}
                onClick={() => onSyncNow(row)}>Sync latest</button>}
              {row.sync_pending ? <span className="cf-small" role="status">Waiting for the chat owner’s computer to upload.</span>
                : hosted && row.error ? <span className="cf-small" role="status">{row.error}</span>
                : !hasHistory ? <span className="cf-small">No messages uploaded yet.</span>
                : row.state !== "paused" && <State conversation={row} />}
            </div>
          </div>
          <div className="cf-chat-actions">
            <button className="cf-icon" disabled={busy || !hasHistory} aria-label={`Download ${row.title} as text`} title="Download chat (.txt)" onClick={() => onDownload(row)}><Download size={16} /></button>
            {canRemove(row) && <RemoveChatButton title={row.title} disabled={busy} onClick={() => onRemove(row)} />}
          </div>
        </article>;
      })}
    </section>
  </div>;
}
