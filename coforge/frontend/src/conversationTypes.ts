export type Conversation = {
  id: string;
  title: string;
  provider: string;
  owner_id: string;
  owner_name?: string;
  external_id: string | null;
  source_kind: "local" | "export" | "example" | "connector";
  state: "watching" | "paused" | "snapshot" | "unavailable" | "detached";
  message_count: number;
  event_count?: number;
  tool_count?: number;
  source_event_total?: number | null;
  device_name?: string | null;
  project_label?: string | null;
  detail?: "full" | "messages";
  headline?: string;
  headline_kind?: "summary" | "first_request";
  summary_id?: string | null;
  last_event_at?: string | null;
  revision: number;
  synced_at: string | null;
  sync_pending?: boolean;
  checked_at: string | null;
  error: string | null;
  created_at: string;
};
export type EventKind = "message" | "tool_call" | "tool_result" | "event";
export type Message = {
  id?: string;
  external_id?: string;
  ordinal?: number;
  role: "user" | "assistant" | "tool" | "system";
  kind?: EventKind;
  content: string;
  timestamp: string;
  content_hash?: string;
  active?: boolean;
  tool_name?: string | null;
  call_id?: string | null;
  meta?: {
    command?: string;
    file_path?: string;
    description?: string;
    files?: string[];
    is_error?: boolean;
    failed_inside?: string;
    phase?: string;
    author?: string;
    recipient?: string;
  };
  truncated?: boolean;
  full_chars?: number | null;
  clipped?: boolean;
  content_chars?: number;
};
export type ConversationDetail = Conversation & {
  messages: Message[];
  has_more: boolean;
  offset: number;
  total?: number;
};
export type Jump = { ordinal: number; text?: string };
export type Digest = {
  generator: "digest";
  source_revision: number;
  through_ordinal: number;
  counts: {
    human: number;
    assistant: number;
    tool_calls: number;
    tool_results: number;
    events: number;
  };
  first_event_at: string | null;
  last_event_at: string | null;
  started_with: (Jump & { timestamp?: string }) | null;
  latest_request: (Jump & { timestamp?: string }) | null;
  latest_reply: Jump | null;
  requests: (Jump & { id: string; timestamp?: string })[];
  requests_total: number;
  tools: { name: string; count: number }[];
  files: { path: string; count: number; failed?: number; ordinal: number }[];
  files_total: number;
  files_edited?: number;
  commands: Jump[];
  commands_total: number;
  errors: (Jump & { tool?: string | null })[];
  errors_total: number;
};
export type SummaryCitation = {
  ordinal: number;
  message_id: string;
  role: string;
  kind: string;
  quote: string;
  content_hash: string;
};
export type SummaryItem = {
  text: string;
  attribution: "human" | "assistant" | "tool" | "unclear";
  citations: SummaryCitation[];
};
export const SUMMARY_SECTIONS = [
  ["goals", "Goals"],
  ["decisions", "Decisions"],
  ["discoveries", "Discoveries"],
  ["open_questions", "Open questions"],
  ["assumptions", "Assumptions"],
  ["next_steps", "Next steps"],
] as const;
export type AISummary = {
  id: string;
  generator: "model" | "agent";
  provider: string | null;
  model: string | null;
  created_by: string;
  created_by_name: string;
  overview: string;
  status: string;
  coverage: string;
  created_at: string;
  source_revision: number;
  through_ordinal: number;
  stale: boolean;
  new_events: number;
} & Record<(typeof SUMMARY_SECTIONS)[number][0], SummaryItem[]>;
export type SummaryPayload = { digest: Digest; ai: AISummary | null };
export type SearchResult = {
  id: string;
  conversation_id: string;
  ordinal: number;
  role: string;
  kind: EventKind;
  tool_name?: string | null;
  title: string;
  provider: string;
  owner_id: string;
  owner_name: string;
  snippet: string;
};
export type DeviceConnection = {
  id: string;
  owner_id: string;
  name: string;
  provider: string;
  state: "active" | "paused" | "revoked";
  read_context?: boolean;
  can_capture: boolean;
  can_share_selected_chats?: boolean;
  can_read_history: boolean;
  last_seen_at: string | null;
  created_at: string;
  sync_status?: string;
  token?: string;
};
export type LocalSource = {
  id: string;
  hosted?: boolean;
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
  event_count?: number;
  tool_count?: number;
  has_more: boolean;
  offset: number;
  redaction: string;
};
export type AnswerSettings = {
  configured: boolean;
  provider: string | null;
  model: string | null;
  brief_provider?: string | null;
  brief_model?: string | null;
  key_storage: string;
  mode: string;
};
export const MODEL_PROVIDERS = new Map([
  ["openai", "OpenAI"],
  ["anthropic", "Anthropic"],
  ["openrouter", "OpenRouter"],
]);
export function modelProviderLabel(provider: string | null) {
  return provider ? MODEL_PROVIDERS.get(provider) ?? provider : "Unknown provider";
}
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
  user_name?: string;
  id: string;
  user_id: string;
  question: string;
  answer: string;
  citations: Citation[];
  scope: string[];
  used_conversations?: string[];
  provider: string;
  model: string;
  insufficient_evidence: boolean;
  coverage: string;
  created_at: string;
};
