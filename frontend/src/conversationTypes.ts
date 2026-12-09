export type Conversation = {
  id: string;
  title: string;
  provider: string;
  owner_id: string;
  external_id: string | null;
  source_kind: "local" | "export" | "example" | "device";
  state: "watching" | "paused" | "snapshot" | "unavailable" | "detached";
  message_count: number;
  revision: number;
  synced_at: string | null;
  checked_at: string | null;
  error: string | null;
  created_at: string;
  project?: string;
  files_touched?: string;
  last_activity_at?: string | null;
};
export type Message = {
  id?: string;
  external_id?: string;
  ordinal?: number;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  content_hash?: string;
  active?: boolean;
};
export type ConversationDetail = Conversation & {
  messages: Message[];
  has_more: boolean;
  offset: number;
};
export type LocalSource = {
  id: string;
  provider: string;
  title: string;
  external_id: string;
  project: string;
  updated_at: string;
};
export type Preview = {
  source: LocalSource;
  messages: Message[];
  message_count: number;
  has_more: boolean;
  offset: number;
  redaction: string;
};
export type AnswerSettings = {
  configured: boolean;
  provider: string | null;
  model: string | null;
  key_storage: string;
  mode: string;
  source?: "server" | "project" | "own_agent" | null;
  /** The asker's own connected Claude Code answers (their subscription, no API key). */
  own_agent?: boolean;
};
export type Citation = {
  source_id: string;
  conversation_id: string;
  message_id: string;
  title: string;
  provider: string;
  owner_id: string;
  role: string;
  ordinal: number;
  timestamp: string;
  content_hash: string;
  source_revision: number;
  quote: string;
};
export type Question = {
  id: string;
  user_id: string;
  question: string;
  answer: string;
  citations: Citation[];
  scope: string[];
  provider: string;
  model: string;
  insufficient_evidence: boolean;
  coverage: string;
  created_at: string;
};

export type SummaryItem = {
  text: string;
  message: number;
  message_id: string;
  quote: string;
  decided_by?: "human" | "assistant" | "agreed";
  to?: string;
  topic?: string;
  why?: string;
};
export type Summary = {
  kind: "ai" | "activity";
  revision: number;
  model: string | null;
  error: string | null;
  generated_at: string;
  headline: string;
  recap?: string;
  status: "in_progress" | "done" | "blocked" | "exploring";
  decisions: SummaryItem[];
  changes: SummaryItem[];
  open_questions: SummaryItem[];
  handoffs: SummaryItem[];
  next_steps: string[];
  latest_request?: { text: string; message: number; message_id: string } | null;
  latest_reply?: { text: string; message: number; message_id: string } | null;
  coverage: { messages: number; omitted: number; unsupported_items_dropped?: number };
};
export type SummaryResponse = {
  summary: Summary | null;
  current_revision: number;
  files_touched: string[];
};
type BriefRef = {
  conversation_id: string;
  title: string;
  owner_id: string;
  owner_name: string;
  at: string;
};
export type BriefItem = BriefRef & SummaryItem;
export type BriefPerson = {
  user_id: string;
  name: string;
  conversations: (BriefRef & {
    provider: string;
    headline: string;
    recap?: string;
    summary_stale?: boolean;
    updates?: number;
    status: Summary["status"];
    summary_kind: Summary["kind"] | null;
    decisions: number;
    message_count: number;
    changes: string[];
    project: string;
  })[];
  commits: { sha: string; subject: string; author: string; committed_at: string; files: string[]; branch: string }[];
  files: string[];
};
export type Brief = {
  since: string;
  generated_at: string;
  last_seen_at: string | null;
  ai: boolean;
  me: string;
  needs_you: BriefItem[];
  people: BriefPerson[];
  decisions: BriefItem[];
  open_questions: BriefItem[];
  counts: { conversations: number; commits: number; decisions: number; people: number };
};
export type Device = {
  id: string;
  user_id: string;
  user_name: string;
  name: string;
  folder: string;
  created_at: string;
  last_seen_at: string | null;
  last_sync_at: string | null;
  shared_conversations?: number;
  /** Checked in within the last minute to summarize and answer with its owner's Claude Code. */
  claude_code?: boolean;
};

export type TimelineEntry = {
  at: string;
  from_message: number;
  to_message: number;
  update: string;
  headline: string;
  status: Summary["status"];
  decisions: SummaryItem[];
  model: string | null;
};
export type Timeline = { title: string; message_count: number; last_seen_at: string | null; entries: TimelineEntry[] };
