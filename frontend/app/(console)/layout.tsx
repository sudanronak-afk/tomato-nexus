"use client";
import { Activity, BadgeIndianRupee, Blocks, Bot, Database, FlaskConical, KeyRound, LayoutDashboard, LogOut, Menu, Moon, Network, Route, ScrollText, Settings, ShieldCheck, Sun, Terminal, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { type Any, api, useApi } from "@/lib/api";
import { FilterCtx, type Filters, Session } from "@/lib/session";
import { Badge, Button, cx, Input, Segmented, Select } from "@/lib/ui";

const nav = [
  { group: "Monitor", items: [["/overview", "Overview", LayoutDashboard], ["/gateway", "Try the Gateway", Terminal], ["/traces", "Request Traces", Activity], ["/providers", "Provider Health", Network], ["/routing", "Model Routing", Route]] },
  { group: "Control", items: [["/teams", "Teams & API Keys", KeyRound], ["/finops", "Budgets & Spend", BadgeIndianRupee], ["/cache", "Semantic Cache", Database], ["/guardrails", "Guardrails & Privacy", ShieldCheck]] },
  { group: "Improve", items: [["/prompts", "Prompt Registry", ScrollText], ["/evals", "Prompt & Model Tests", FlaskConical]] },
  { group: "Apps & system", items: [["/agent", "Refund Agent", Bot], ["/intelligence", "MCP Server", Blocks], ["/settings", "System Status", Settings]] },
] as const;
const filtered: Record<string, ("team" | "provider")[]> = { "/overview": ["team", "provider"], "/traces": ["team", "provider"], "/finops": [], "/cache": [], "/guardrails": [] };

export default function Console({ children }: { children: ReactNode }) {
  const path = usePathname().replace(/\/$/, "");
  const me = useApi("/me");
  const teams = useApi<Any[]>(path in filtered ? "/teams" : null);
  const [open, setOpen] = useState(false), [dark, setDark] = useState(false);
  const [f, setF] = useState<Filters>({ range: "7", start: "", end: "", team: "", provider: "" });
  useEffect(() => { setDark(document.documentElement.dataset.theme === "dark"); }, []);
  useEffect(() => { setOpen(false); }, [path]);
  const title = nav.flatMap((g) => [...g.items] as (readonly [string, string, unknown])[]).find((i) => i[0] === path)?.[1];
  useEffect(() => { if (title) document.title = `${title} · Tomato Nexus`; }, [title]);
  const ctx = useMemo(() => ({ f, set: (x: Partial<Filters>) => setF((o) => ({ ...o, ...x })) }), [f]);
  const flip = () => { const t = dark ? "light" : "dark"; document.documentElement.dataset.theme = t; localStorage.theme = t; setDark(!dark); };
  if (!me.data) return <div className="grid min-h-dvh place-items-center text-muted">{me.error ?? "Loading"}</div>;
  const on = filtered[path];
  return (
    <Session value={me.data}><FilterCtx value={ctx}>
      <div className="lg:grid lg:grid-cols-[236px_1fr]">
        <div className="sticky top-0 z-30 flex h-14 items-center justify-between border-b bg-panel px-4 lg:hidden"><Brand /><Button variant="ghost" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <X className="size-5" /> : <Menu className="size-5" />}</Button></div>
        <aside className={cx("z-20 flex-col border-r bg-panel lg:sticky lg:top-0 lg:flex lg:h-dvh", open ? "fixed inset-x-0 top-14 bottom-0 flex" : "hidden")}>
          <div className="hidden px-5 pt-5 pb-4 lg:block"><Brand /></div>
          <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 pb-4">
            {nav.map((g) => (
              <div key={g.group} className="mt-4 first:mt-1"><p className="px-2 pb-1 text-xs font-medium text-faint">{g.group}</p>
                {g.items.map(([href, label, Icon]) => <Link key={href} href={href} prefetch={false} aria-current={path === href ? "page" : undefined} className={cx("relative flex h-8 items-center gap-2.5 rounded-lg px-2 text-[0.93rem] transition-colors", path === href ? "bg-sunken font-medium before:absolute before:-left-3 before:h-5 before:w-[3px] before:rounded-r before:bg-brand" : "text-muted hover:bg-sunken hover:text-ink")}><Icon className="size-4 shrink-0" strokeWidth={1.8} />{label}</Link>)}
              </div>
            ))}
          </nav>
          <div className="flex items-center justify-between gap-2 border-t px-4 py-3"><div className="min-w-0"><p className="truncate text-sm">{me.data.email}</p><Badge tone={me.data.role === "admin" ? "good" : "info"}>{me.data.role === "admin" ? "Administrator" : "Read-only demo"}</Badge></div>
            <div className="flex"><Button variant="ghost" small aria-label={dark ? "Use light theme" : "Use dark theme"} onClick={flip}>{dark ? <Sun className="size-4" /> : <Moon className="size-4" />}</Button><Button variant="ghost" small aria-label="Sign out" onClick={async () => { await api("/logout", { method: "POST" }); location.href = "/login"; }}><LogOut className="size-4" /></Button></div></div>
        </aside>
        <main className="min-w-0">
          {on && (
            <div className="flex flex-wrap items-center gap-2 border-b bg-panel px-4 py-2.5 sm:px-8 lg:sticky lg:top-0 lg:z-10">
              <Segmented label="Date range" value={f.range} onChange={(range) => ctx.set({ range })} options={[{ value: "1", label: "Today" }, { value: "7", label: "7 days" }, { value: "30", label: "30 days" }, { value: "custom", label: "Custom" }]} />
              {f.range === "custom" && <><Input type="date" aria-label="From" className="w-auto" value={f.start} max={f.end || undefined} onChange={(e) => ctx.set({ start: e.target.value })} /><Input type="date" aria-label="To" className="w-auto" value={f.end} min={f.start || undefined} onChange={(e) => ctx.set({ end: e.target.value })} /></>}
              {on.includes("team") && <Select aria-label="Team" className="w-auto max-w-56" value={f.team} onChange={(e) => ctx.set({ team: e.target.value })}><option value="">All teams</option>{teams.data?.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</Select>}
              {on.includes("provider") && <Select aria-label="Provider" className="w-auto" value={f.provider} onChange={(e) => ctx.set({ provider: e.target.value })}><option value="">All providers</option><option value="gemini">gemini</option><option value="groq">groq</option></Select>}
              <span className="ml-auto text-xs text-faint">Days in India Standard Time</span>
            </div>
          )}
          {children}
        </main>
      </div>
    </FilterCtx></Session>
  );
}
const Brand = () => <Link href="/overview" className="flex items-center gap-2.5 font-semibold tracking-[0.04em]"><img src="/icon.svg" alt="" className="size-7" />TOMATO NEXUS</Link>;
