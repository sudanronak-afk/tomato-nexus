"use client";
import { createContext, useContext } from "react";
export const Session = createContext<{ email: string; role: "admin" | "viewer" }>({ email: "", role: "viewer" });
export const useAdmin = () => useContext(Session).role === "admin";

export interface Filters { range: string; start: string; end: string; team: string; provider: string }
export const FilterCtx = createContext<{ f: Filters; set: (f: Partial<Filters>) => void }>({ f: { range: "7", start: "", end: "", team: "", provider: "" }, set: () => {} });
export const useFilters = () => useContext(FilterCtx);
/** Dates are calendar days in the billing time zone, India Standard Time. */
export const istDay = (back = 0) => new Date(Date.now() - back * 864e5).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
export function query(f: Filters, keys: ("team" | "provider")[] = [], extra: Record<string, string> = {}) {
  const p = new URLSearchParams();
  const start = f.range === "custom" ? f.start : istDay(Number(f.range) - 1);
  if (start) p.set("start", start);
  if (f.range === "custom" && f.end) p.set("end", f.end);
  if (keys.includes("team") && f.team) p.set("team_id", f.team);
  if (keys.includes("provider") && f.provider) p.set("provider", f.provider);
  for (const [k, v] of Object.entries(extra)) if (v) p.set(k, v);
  return `?${p}`;
}
