import "server-only";
import { auth } from "@/lib/auth/server";
import { apiBaseUrl } from "@/lib/catalog";
import type { CallResult } from "@/lib/calls/contracts";

// A sleeping backend host can take most of a minute to answer.
const TIMEOUT_MS = 55_000;

/** Calls FastAPI as the signed-in person. The short-lived token stays on this server; FastAPI verifies it and decides. */
export async function callBackend<T>(path: string, decode: (value: unknown) => T | null, init: { method?: "GET" | "POST"; body?: unknown } = {}): Promise<CallResult<T>> {
  if (!auth) return { ok: false, code: "service_unavailable" };
  const { data, error } = await auth.token();
  const token: unknown = data?.token;
  if (typeof token !== "string" || !token) return { ok: false, code: !error || error.status === 401 ? "authentication_required" : "service_unavailable" };
  try {
    const response = await fetch(`${apiBaseUrl()}${path}`, {
      method: init.method ?? "GET",
      headers: { Authorization: `Bearer ${token}`, ...(init.body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store", redirect: "error", signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const value: unknown = await response.json();
    if (!response.ok) {
      const code = (value as { error?: { code?: unknown } } | null)?.error?.code;
      return { ok: false, code: typeof code === "string" ? code : "service_unavailable" };
    }
    const decoded = decode(value);
    return decoded === null ? { ok: false, code: "service_unavailable" } : { ok: true, data: decoded };
  } catch {
    return { ok: false, code: "service_unavailable" };
  }
}
