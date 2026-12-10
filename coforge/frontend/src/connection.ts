import { useCallback, useState } from "react";
import { api, ApiError } from "./api";

function waitToReconnect(delay: number, signal: AbortSignal) {
  return new Promise<void>(resolve => {
    function finish() {
      window.clearTimeout(timer);
      window.removeEventListener("online", finish);
      signal.removeEventListener("abort", finish);
      resolve();
    }
    const timer = window.setTimeout(finish, delay);
    window.addEventListener("online", finish);
    signal.addEventListener("abort", finish, { once: true });
    if (signal.aborted) finish();
  });
}

// Only background GETs use this path. User actions, including model calls, go through api() once.
export function useConnectionReads() {
  const [waiting, setWaiting] = useState(0);
  const read = useCallback(async function read<T>(path: string, signal: AbortSignal): Promise<T> {
    let attempts = 0;
    let reported = false;
    try {
      while (!signal.aborted) {
        const request = new AbortController();
        const abort = () => request.abort();
        signal.addEventListener("abort", abort, { once: true });
        const timeout = window.setTimeout(abort, Math.min(15000 * (attempts + 1), 60000));
        try {
          return await api<T>(path, { signal: request.signal, cache: "no-store" });
        } catch (error) {
          if (signal.aborted || (!request.signal.aborted && !(error instanceof ApiError && error.reconnectable))) throw error;
        } finally {
          window.clearTimeout(timeout);
          signal.removeEventListener("abort", abort);
        }
        attempts++;
        if (!reported && (attempts >= 2 || request.signal.aborted)) {
          reported = true;
          setWaiting(count => count + 1);
        }
        await waitToReconnect(Math.min(1000 * 2 ** (attempts - 1), 10000), signal);
      }
      throw new DOMException("Read cancelled", "AbortError");
    } finally {
      if (reported) setWaiting(count => count - 1);
    }
  }, []);
  return { read, reconnecting: waiting > 0 };
}
