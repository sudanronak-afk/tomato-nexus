"use client";
import Link from "next/link";
import { useState } from "react";
import { Status, TraceDialog } from "@/components/trace";
import { ago, type Any, compact, div, inr, int, ms, pct, useApi } from "@/lib/api";
import { Ranked, TimeChart } from "@/lib/charts";
import { query, useFilters } from "@/lib/session";
import { Badge, Empty, health, Load, Page, Panel, Provider, Simulated, Skeleton, Stats, Table } from "@/lib/ui";

export default function Overview() {
  const { f } = useFilters();
  const q = useApi(`/overview${query(f, ["team", "provider"])}`, 10000);
  const spend = useApi(`/finops${query(f)}`, 30000), prov = useApi("/providers", 10000), traces = useApi<Any[]>(`/traces${query(f, ["team", "provider"], { limit: "8" })}`, 5000);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Page title="Overview" lead="Live traffic, cost and provider health, computed from stored traces and the spend ledger.">
      <Load q={q} height="h-96">{({ totals: t, series, errors }) => <>
        {t.simulated > 0 && <p className="flex flex-wrap items-center gap-2 text-sm text-muted"><Simulated />{int(t.simulated)} of {int(t.requests)} requests in this view were answered by a local test server, not by Gemini or Groq.</p>}
        <Stats items={[
          { label: "Requests", value: compact(t.requests), note: `${int(t.successes)} succeeded` }, { label: "Error rate", value: pct(div(t.failures, t.requests)), tone: t.failures / (t.requests || 1) > 0.05 ? "bad" : undefined, note: `${int(t.rejected)} rejected by policy or limits` },
          { label: "Latency p50", value: ms(t.p50_ms), note: `p95 ${ms(t.p95_ms)}` }, { label: "Gateway overhead p95", value: ms(t.overhead_p95_ms), note: "excluding provider time" },
          { label: "Spend", value: inr(t.cost_inr), note: "metered at list price" }, { label: "Tokens", value: compact(t.tokens), note: "input and output" },
          { label: "Cache hit rate", value: pct(div(t.cache_hits, t.cache_eligible)), note: `${int(t.cache_eligible)} eligible requests` }, { label: "Fallback rate", value: pct(div(t.fallbacks, t.requests)), note: `${int(t.pii_redacted)} identifiers redacted` },
        ]} />
        <div className="grid gap-5 xl:grid-cols-2">
          <TimeChart title="Requests" kind="bar" rows={series.map((s: Any) => ({ ...s, ok: s.requests - s.errors - s.rejected }))} x="at" fmt={int} series={[{ key: "ok", label: "Succeeded", color: "var(--series)" }, { key: "rejected", label: "Rejected", color: "var(--line-strong)" }, { key: "errors", label: "Failed", color: "var(--bad)" }]} />
          <TimeChart title="Latency of successful requests" rows={series} x="at" fmt={ms} series={[{ key: "p50_ms", label: "p50", color: "var(--gemini)" }, { key: "p95_ms", label: "p95", color: "var(--groq)" }]} />
        </div>
        {errors.length > 0 && <Panel title="Why requests did not succeed"><ul className="flex flex-wrap gap-2">{errors.map((e: Any) => <li key={e.code}><Badge tone="warn">{e.code.replaceAll("_", " ")} <b className="num">{e.n}</b></Badge></li>)}</ul></Panel>}
      </>}</Load>
      <div className="grid gap-5 xl:grid-cols-[1fr_1fr_1.2fr]">
        <Panel title="Spend by team" hint="All providers, selected dates">{spend.data ? <Ranked fmt={inr} empty="No spend in this period." rows={spend.data.by_team.slice(0, 6).map((r: Any) => ({ name: r.name, value: r.cost_inr }))} /> : <Skeleton className="h-40" />}</Panel>
        <Panel title="Spend by provider" hint="All teams, selected dates">{spend.data ? <Ranked fmt={inr} empty="No spend in this period." rows={spend.data.by_provider.map((r: Any) => ({ name: r.name, value: r.cost_inr, color: `var(--${r.name})` }))} /> : <Skeleton className="h-40" />}</Panel>
        <Panel title="Provider health" pad={false} actions={<Link href="/providers" className="text-sm text-info hover:underline">Details</Link>}>{prov.data ? <Table label="Provider health" rows={prov.data.models as Any[]} rowKey={(m) => m.id} empty="No models." cols={[{ head: "Model", cell: (m) => <Provider name={m.provider} model={m.display_name} /> }, { head: "Status", cell: (m) => <Badge dot tone={health(m.status)}>{m.status}</Badge> }, { head: "Circuit", cell: (m) => m.circuit }]} /> : <Skeleton className="m-5 h-40" />}</Panel>
      </div>
      <Panel title="Recent requests" pad={false} actions={<Link href="/traces" className="text-sm text-info hover:underline">All traces</Link>}>
        {traces.data ? <Table label="Recent requests" onRow={(r) => setOpen(r.request_id)} rows={traces.data} rowKey={(r) => r.request_id} empty={<>No requests yet. <Link href="/gateway" className="text-info underline">Send one from the Gateway Explorer</Link>.</>} cols={[{ head: "Time", cell: (r) => ago(r.created_at) }, { head: "Team", cell: (r) => r.team }, { head: "Served by", cell: (r) => <Provider name={r.provider} model={r.model} /> }, { head: "Status", cell: (r) => <Status code={r.status} error={r.error_code} /> }, { head: "Latency", right: true, cell: (r) => ms(r.latency_ms) }, { head: "Cost", right: true, cell: (r) => inr(r.cost_inr) }]} /> : <Empty>Loading requests</Empty>}
      </Panel>
      {open && <TraceDialog id={open} onClose={() => setOpen(null)} />}
    </Page>
  );
}
