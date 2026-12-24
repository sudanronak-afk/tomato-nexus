"use client";
import { useCallback, useEffect, useRef, useState } from "react";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Any = any;

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T = Any>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path.startsWith("/api/") ? path : `/api/admin${path}`, {
      method: init.method ?? (init.body === undefined ? "GET" : "POST"),
      headers: { "X-Requested-With": "nexus", ...(init.body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new ApiError(0, "The control plane cannot be reached. Check your connection and try again.");
  }
  if (r.status === 401 && !path.startsWith("/login") && location.pathname !== "/login") {
    location.href = "/login";
  }
  const doc = await r.json().catch(() => null);
  if (!r.ok) {
    const d = doc?.detail;
    throw new ApiError(r.status, typeof d === "string" ? d : Array.isArray(d) ? d.map((x: Any) => `${x.loc?.slice(1).join(".")}: ${x.msg}`).join("; ") : `Request failed (${r.status}).`);
  }
  return doc as T;
}

/** Loads data, keeps the last good value while refreshing, and polls only while the tab is visible. */
export function useApi<T = Any>(path: string | null, pollMs = 0) {
  const [state, set] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!path) return;
    const n = ++seq.current;
    try {
      const data = await api<T>(path);
      if (n === seq.current) set({ data, loading: false });
    } catch (e) {
      if (n === seq.current) set((s) => ({ ...s, error: (e as Error).message, loading: false }));
    }
  }, [path]);
  useEffect(() => {
    set((s) => ({ ...s, loading: true }));
    load();
    if (!pollMs) return;
    const t = setInterval(() => document.visibilityState === "visible" && load(), pollMs);
    return () => clearInterval(t);
  }, [load, pollMs]);
  return { ...state, reload: load };
}

/** Reads `data:` events from a streamed response. */
export async function* events(r: Response): AsyncGenerator<string> {
  const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buf += value;
    const parts = buf.split("\n\n");
    buf = parts.pop()!;
    for (const p of parts) if (p.startsWith("data: ")) yield p.slice(6);
  }
}

const nf = (o: Intl.NumberFormatOptions) => new Intl.NumberFormat("en-IN", o);
export const int = (n?: number | null) => (n == null ? "–" : nf({ maximumFractionDigits: 0 }).format(n));
export const compact = (n?: number | null) => (n == null ? "–" : new Intl.NumberFormat("en", { notation: n >= 10000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(n));
/** Rupees with enough decimals to stay meaningful: single requests often cost well under one paisa. */
export const inr = (n?: number | null) => {
  if (n == null) return "–";
  const a = Math.abs(n);
  return "₹" + nf(a === 0 || a >= 1 ? { minimumFractionDigits: a === 0 ? 0 : 2, maximumFractionDigits: 2 } : { maximumSignificantDigits: 2, maximumFractionDigits: 6 }).format(n);
};
export const usd = (n: number) => `$${n.toFixed(2)}`;
export const pct = (n?: number | null, d = 1) => (n == null || Number.isNaN(n) ? "–" : `${n > 0 && n * 100 < 10 ** -d ? `<${10 ** -d}` : (n * 100).toFixed(d).replace(/\.0$/, "")}%`);
export const ms = (n?: number | null) => (n == null ? "–" : n >= 1000 ? `${(n / 1000).toFixed(2)} s` : n >= 10 || n === 0 ? `${n.toFixed(0)} ms` : `${n.toFixed(1)} ms`);
export const when = (s?: string | null) => (s ? new Date(s).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }) : "–");
export const ago = (s?: string | null) => {
  if (!s) return "–";
  const d = (Date.now() - +new Date(s)) / 1000;
  return d < 60 ? "just now" : d < 3600 ? `${Math.floor(d / 60)} min ago` : d < 86400 ? `${Math.floor(d / 3600)} h ago` : `${Math.floor(d / 86400)} d ago`;
};
export const div = (a?: number, b?: number) => (b ? (a ?? 0) / b : null);
