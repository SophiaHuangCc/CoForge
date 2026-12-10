export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number, readonly reconnectable = false) {
    super(message);
    this.status = status;
  }
}
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = sessionStorage.getItem("context-token");
  let response: Response;
  try {
    response = await fetch("/api" + path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: "Bearer " + token } : {}),
        ...init.headers,
      },
    });
  } catch (e) {
    if (init.signal?.aborted || (e instanceof DOMException && e.name === "AbortError")) throw e;
    throw interrupted(init.method);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = typeof body?.detail === "string" ? body.detail : "";
    // Keep application errors, such as a failed model or storage operation, visible.
    const gateway = [502, 503, 504].includes(response.status) &&
      (!detail || /^(bad gateway|service (temporarily )?unavailable|gateway time[- ]?out)\.?$/i.test(detail.trim()));
    if (gateway && init.method && init.method.toUpperCase() !== "GET") {
      throw interrupted(init.method, response.status);
    }
    throw new ApiError(
      detail || (response.status >= 500
          ? `The server could not finish this (${response.status}). Try again in a moment.`
          : `Request failed (${response.status}). Check the input and try again.`),
      response.status, gateway,
    );
  }
  try {
    return await response.json();
  } catch (e) {
    if (init.signal?.aborted) throw e;
    if (e instanceof TypeError) throw interrupted(init.method);
    throw new ApiError("CoForge returned an unreadable response.", response.status);
  }
}
function interrupted(method = "GET", status?: number) {
  return new ApiError(method.toUpperCase() === "GET"
    ? "The connection was interrupted."
    : "CoForge could not confirm this request. Check its result before trying again.", status, true);
}
/** crypto.randomUUID exists only over HTTPS or on localhost, and a team may use plain HTTP on a private network. */
export function requestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
export function json(method: string, body: unknown): RequestInit {
  return { method, body: JSON.stringify(body) };
}
export const people: Record<string, string> = {
  sophia: "Sophia Huang",
  weiwei: "Weiwei Wu",
};
export function rememberPeople(rows: { user_id: string; name?: string | null }[]) {
  for (const row of rows) if (row.name) people[row.user_id] = row.name;
}
export function person(id: string) {
  return people[id] || id;
}
export function initials(id: string) {
  const words = person(id).trim().split(/\s+/);
  return (words[0]?.[0] || "?").toUpperCase() + (words[1]?.[0] || "").toUpperCase();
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
export function ago(value: string | null | undefined, now = Date.now()) {
  if (!value) return "never";
  const seconds = Math.max(0, Math.round((now - new Date(value).getTime()) / 1000));
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return time(value);
}
export function count(value: number, one: string, many = one + "s") {
  return `${value.toLocaleString()} ${value === 1 ? one : many}`;
}
/** The address a connector should use. In development the site and API differ. */
export function serverAddress() {
  const { origin, port, protocol, hostname } = window.location;
  return port === "5173" ? `${protocol}//${hostname}:8010` : origin;
}
export function isLocalAddress() {
  return ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
}
