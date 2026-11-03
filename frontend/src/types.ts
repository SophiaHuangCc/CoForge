export type Person = { id: string; name: string };
export type Workspace = { id: string; name: string; description: string };
export type Member = {
  user_id: string;
  name: string;
  role: "owner" | "member";
};
export type Connection = {
  id: string;
  name: string;
  provider: string;
  owner_id: string;
  state: "active" | "paused" | "revoked";
  sync_status: string;
  last_seen_at: string | null;
  read_context: boolean;
  token?: string;
};
export type Thread = {
  id: string;
  title: string;
  owner_id: string;
  status: "open" | "resolved";
  coverage: string;
  agent_name: string | null;
  provider: string | null;
  connection_id: string | null;
  connection_state: string | null;
  last_seen_at: string | null;
  updated_at: string;
  created_at: string;
  update_count: number;
  comment_count: number;
};
export type Knowledge = {
  revision: number;
  id: string;
  category: string;
  content: string;
  quote: string;
  status: "proposed" | "confirmed" | "dismissed";
  session_id: string;
  session_title?: string;
  thread_id?: string;
  thread_title?: string;
  edited_by: string | null;
  updated_at: string;
};
export type Update = {
  id: string;
  session_id: string;
  content: string;
  summary: string | null;
  status: string;
  error: string | null;
  agent_name: string;
  provider: string;
  owner_id: string;
  created_at: string;
};
export type Comment = {
  id: string;
  content: string;
  user_id: string;
  kind: "comment" | "status";
  created_at: string;
};
export type ThreadDetail = Thread & {
  updates: Update[];
  comments: Comment[];
  knowledge: Knowledge[];
};
export type Session = {
  id: string;
  title: string;
  transcript: string;
  source: string;
  status: string;
  user_id: string;
  created_at: string;
};
export type Edit = {
  id: number;
  user_id: string;
  old_content: string;
  new_content: string;
  old_status: string;
  new_status: string;
  created_at: string;
};
