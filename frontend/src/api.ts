const TOKEN = "context-token";

export function getToken() {
  return localStorage.getItem(TOKEN) || sessionStorage.getItem(TOKEN);
}
export function setToken(token: string | null) {
  sessionStorage.removeItem(TOKEN);
  if (token) localStorage.setItem(TOKEN, token);
  else localStorage.removeItem(TOKEN);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const response = await fetch("/api" + path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...init.headers,
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : `Request failed (${response.status}). Check the input and try again.`,
    );
  }
  return response.json();
}
export function json(method: string, body: unknown): RequestInit {
  return { method, body: JSON.stringify(body) };
}

/** Display names, filled from project members as they load. */
export const people: Record<string, string> = {
  sophia: "Sophia Huang",
  weiwei: "Weiwei Wu",
};
export function registerPeople(list: { user_id: string; name: string }[]) {
  for (const p of list) people[p.user_id] = p.name;
}
export function person(id: string) {
  return people[id] || id;
}
export function initials(id: string) {
  const words = person(id)
    .split(/\s+/)
    .filter((w) => /^\p{L}/u.test(w));
  return (
    (words[0]?.[0] || "?") + (words.length > 1 ? words[words.length - 1][0] : "")
  ).toUpperCase();
}
export function time(value: string | null) {
  return value
    ? new Date(value).toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })
    : "No updates yet";
}
export function ago(value: string | null) {
  if (!value) return "never";
  const seconds = (Date.now() - new Date(value).getTime()) / 1000;
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

/** A person's own Claude API key, kept only in this browser and sent with requests they make (never saved on the server). */
const PERSONAL_KEY = "cotaste-anthropic-key";
const PERSONAL_MODEL = "cotaste-anthropic-model";
export const PERSONAL_MODELS = [
  { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 (balanced, recommended)" },
  { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 (cheapest)" },
  { id: "claude-opus-5-5", label: "Claude Opus 5.5 (most capable)" },
];
export function personalKey() {
  return {
    key: localStorage.getItem(PERSONAL_KEY) || "",
    model: localStorage.getItem(PERSONAL_MODEL) || "claude-sonnet-5-5",
  };
}
export function setPersonalKey(key: string, model: string) {
  if (key) localStorage.setItem(PERSONAL_KEY, key);
  else localStorage.removeItem(PERSONAL_KEY);
  localStorage.setItem(PERSONAL_MODEL, model);
  window.dispatchEvent(new Event("cotaste-tour"));
}
export function personalHeaders(): Record<string, string> {
  const { key, model } = personalKey();
  return key ? { "X-CoTaste-Provider-Key": key, "X-CoTaste-Model": model } : {};
}
