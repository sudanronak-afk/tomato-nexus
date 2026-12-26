"use client";
import { ago, type Any, api, inr, int, ms, pct, useApi } from "@/lib/api";
import { TimeChart } from "@/lib/charts";
import { query, useAdmin, useFilters } from "@/lib/session";
import { Button, Load, Page, Panel, Provider, Stats, Table, useAction } from "@/lib/ui";

export default function Cache() {
  const { f } = useFilters(), q = useApi(`/cache${query(f)}`, 8000), admin = useAdmin(), { busy, run } = useAction();
  const purge = (id: string, body: Any) => run(id, async () => { await api("/cache/invalidate", { body }); await q.reload(); }, "Cache entries removed");
  return (
    <Page title="Semantic Cache" lead="Reuses answers to policy and FAQ questions that mean the same thing. Personal, tool-based and time-sensitive requests are never cached, and teams never share entries." actions={admin && <Button variant="danger" busy={busy === "all"} onClick={() => window.confirm("Remove every cached answer for all teams?") && purge("all", { everything: true })}>Clear all</Button>}>
      <Load q={q} height="h-96">{(d) => { const s = d.stats, hits = s.exact + s.semantic; return <>
        <Stats items={[{ label: "Hit rate", value: pct(hits + s.miss ? hits / (hits + s.miss) : null), note: `of ${int(hits + s.miss)} eligible requests` }, { label: "Exact hits", value: int(s.exact) }, { label: "Semantic hits", value: int(s.semantic) }, { label: "Not cacheable", value: int(s.bypass), note: "by safety policy" }, { label: "Saved", value: inr(d.saved_inr), note: "estimated" }, { label: "Hit latency p50", value: ms(s.hit_p50_ms), note: `miss ${ms(s.miss_p50_ms)}` }]} />
        <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]"><TimeChart title="Eligible requests" kind="bar" rows={d.daily} x="day" fmt={int} series={[{ key: "hits", label: "Hits", color: "var(--groq)" }, { key: "misses", label: "Misses", color: "var(--line-strong)" }]} />
          <Panel title="Why requests were not cached" pad={false}><Table label="Reasons" rows={d.reasons as Any[]} rowKey={(r) => r.reason} empty="Nothing was excluded in this period." cols={[{ head: "Reason", cell: (r) => r.reason }, { head: "Requests", right: true, cell: (r) => int(r.n) }]} /></Panel></div>
        <Panel title="Live entries" hint="Questions are stored after redaction." pad={false}><Table label="Cache entries" rows={d.entries as Any[]} rowKey={(e) => e.id} empty="The cache is empty. Ask the same policy question twice on the Try the Gateway page." cols={[{ head: "Question", className: "max-w-md truncate", cell: (e) => e.query_preview }, { head: "Team", cell: (e) => e.team }, { head: "Model", cell: (e) => <Provider name={e.model?.startsWith("gemini") ? "gemini" : "groq"} model={e.model} /> }, { head: "Hits", right: true, cell: (e) => int(e.hits) }, { head: "Saves per hit", right: true, cell: (e) => inr(e.cost_inr) }, { head: "Stored", cell: (e) => ago(e.created_at) }, ...(admin ? [{ head: "", right: true, cell: (e: Any) => <Button small variant="ghost" busy={busy === e.id} onClick={() => purge(e.id, { entry_id: e.id })}>Remove</Button> }] : [])]} /></Panel></>; }}</Load>
    </Page>
  );
}
