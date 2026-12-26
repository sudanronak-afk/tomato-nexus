"use client";
import { type ReactNode, useState } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Any } from "./api";
import { Button, Empty, Panel, Table } from "./ui";

export interface Series { key: string; label: string; color: string }
const tick = { fill: "var(--faint)", fontSize: 12 };
const label = (s: string) => {
  const d = new Date(s.length === 7 ? `${s}-01T00:00` : s.includes("T") ? s : `${s}T00:00`);
  return s.length === 7 ? d.toLocaleDateString("en-IN", { month: "short", year: "numeric" }) : s.includes("T") && !s.endsWith("T00:00") ? d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }) : d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
};

function Tip({ active, payload, label: l, series, fmt }: Any) {
  if (!active || !payload?.length) return null;
  return <div className="rounded-lg border bg-raised px-3 py-2 text-sm shadow-lg"><p className="mb-1 text-xs text-faint">{label(String(l))}</p>{series.map((s: Series) => { const v = payload[0].payload[s.key]; return <p key={s.key} className="flex items-center gap-2"><i className="h-0.5 w-3 rounded" style={{ background: s.color }} /><span className="text-muted">{s.label}</span><b className="num ml-auto pl-4 font-medium">{fmt(v)}</b></p>; })}</div>;
}

/** Time series with a legend, hover values and a table alternative. */
export function TimeChart({ title, hint, rows, x, series, fmt, kind = "line", height = 230 }: { title: string; hint?: ReactNode; rows: Any[]; x: string; series: Series[]; fmt: (n?: number | null) => string; kind?: "line" | "area" | "bar"; height?: number }) {
  const [table, set] = useState(false);
  const common = <><CartesianGrid stroke="var(--grid)" vertical={false} /><XAxis dataKey={x} tickFormatter={label} tick={tick} tickLine={false} axisLine={{ stroke: "var(--line-strong)" }} minTickGap={28} /><YAxis tick={tick} tickLine={false} axisLine={false} width={62} tickFormatter={(v) => fmt(v)} tickCount={4} /><Tooltip content={<Tip series={series} fmt={fmt} />} cursor={kind === "bar" ? { fill: "var(--sunken)" } : { stroke: "var(--line-strong)" }} isAnimationActive={false} /></>;
  const margin = { top: 8, right: 8, left: 0, bottom: 0 };
  // One point draws no line, so markers appear when the series is short.
  const dot = (s: Series) => (rows.length < 3 ? { r: 4, fill: s.color, stroke: "var(--panel)", strokeWidth: 2 } : false);
  return (
    <Panel title={title} hint={hint} actions={rows.length > 0 && <Button small variant="ghost" onClick={() => set(!table)}>{table ? "Show chart" : "Show table"}</Button>}>
      {series.length > 1 && !table && <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">{series.map((s) => <li key={s.key} className="flex items-center gap-1.5"><i className={kind === "line" ? "h-0.5 w-3.5 rounded" : "size-2.5 rounded-[3px]"} style={{ background: s.color }} />{s.label}</li>)}</ul>}
      {!rows.length ? <Empty>No requests in this period. Send one on the Try the Gateway page.</Empty> : table ? <div className="-mx-5 max-h-72 overflow-auto"><Table label={title} rows={rows} rowKey={(r) => r[x]} empty="" cols={[{ head: "Time", cell: (r) => label(r[x]) }, ...series.map((s) => ({ head: s.label, right: true, cell: (r: Any) => fmt(r[s.key]) }))]} /></div> : (
        <div style={{ height }} role="img" aria-label={`${title}. Use Show table for exact values.`}>
          <ResponsiveContainer width="100%" height="100%">
            {kind === "bar" ? <BarChart data={rows} margin={margin}>{common}{series.map((s, i) => <Bar key={s.key} dataKey={s.key} stackId="a" fill={s.color} stroke="var(--panel)" strokeWidth={series.length > 1 ? 1 : 0} maxBarSize={24} radius={i === series.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} />)}</BarChart>
              : kind === "area" ? <AreaChart data={rows} margin={margin}>{common}{series.map((s) => <Area key={s.key} dataKey={s.key} stroke={s.color} strokeWidth={2} fill={s.color} fillOpacity={0.1} dot={dot(s)} isAnimationActive={false} />)}</AreaChart>
              : <LineChart data={rows} margin={margin}>{common}{series.map((s) => <Line key={s.key} dataKey={s.key} stroke={s.color} strokeWidth={2} dot={dot(s)} connectNulls isAnimationActive={false} />)}</LineChart>}
          </ResponsiveContainer>
        </div>
      )}
    </Panel>
  );
}

/** Ranked horizontal bars. Values are printed, so colour is never the only cue. */
export function Ranked({ rows, fmt, empty }: { rows: { name: string; value: number; color?: string; note?: string }[]; fmt: (n: number) => string; empty: string }) {
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (!rows.length) return <Empty>{empty}</Empty>;
  return <ul className="space-y-3">{rows.map((r) => <li key={r.name} title={r.note}><div className="mb-1 flex items-baseline justify-between gap-3 text-sm"><span className="truncate">{r.name}</span><span className="num shrink-0 font-medium">{fmt(r.value)}</span></div><div className="h-2 rounded-r"><div className="h-full min-w-0.5 rounded-r" style={{ width: `${max ? (r.value / max) * 100 : 0}%`, background: r.color ?? "var(--series)" }} /></div></li>)}</ul>;
}

export function Meter({ value, label: l }: { value: number; label: string }) {
  const c = value >= 0.9 ? "var(--bad)" : value >= 0.75 ? "var(--warn)" : "var(--series)";
  return <div role="meter" aria-label={l} aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100} className="h-1.5 w-full min-w-20 rounded-full" style={{ background: `color-mix(in oklab, ${c} 18%, transparent)` }}><div className="h-full rounded-full" style={{ width: `${Math.min(100, value * 100)}%`, background: c }} /></div>;
}
export const providerColor = (p?: string | null) => (p === "gemini" ? "var(--gemini)" : p === "groq" ? "var(--groq)" : "var(--faint)");
