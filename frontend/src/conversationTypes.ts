export type Conversation = {
  id: string;
  title: string;
  provider: string;
  owner_id: string;
  external_id: string | null;
  source_kind: "local" | "export" | "example";
  state: "watching" | "paused" | "snapshot" | "unavailable" | "detached";
  message_count: number;
  revision: number;
  synced_at: string | null;
  checked_at: string | null;
  error: string | null;
  created_at: string;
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
