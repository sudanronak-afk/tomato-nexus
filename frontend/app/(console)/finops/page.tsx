"use client";
import { type Any, api, inr, int, pct, useApi } from "@/lib/api";
import { Meter, Ranked, TimeChart } from "@/lib/charts";
import { query, useAdmin, useFilters } from "@/lib/session";
import { Badge, Button, Empty, Field, Input, Load, Page, Panel, Stats, Table, useAction } from "@/lib/ui";

const alertText: Record<string, string> = { exhausted: "budget used up", critical: "over 90% used", warning: "over 75% used", forecast: "forecast to exceed budget" };
export default function FinOps() {
  const { f } = useFilters(), q = useApi(`/finops${query(f)}`, 15000), admin = useAdmin(), { busy, run } = useAction();
  const sum = (rows: Any[], k: string) => rows.reduce((a, r) => a + r[k], 0);
  return (
    <Page title="Budgets & Spend" lead="Actual usage, metered at each provider's published price. Free provider tiers bill nothing, so these figures show what the traffic would cost on paid plans.">
      <Load q={q} height="h-96">{(d) => { const b = d.budgets as Any[]; const spent = sum(b, "spent_inr"), reserved = sum(b, "reserved_inr"), known = b.filter((x) => x.projected_month_inr != null); return <>
        <Stats items={[{ label: "Spend, selected dates", value: inr(sum(d.by_team, "cost_inr")), note: "actual" }, { label: "Spend, this month", value: inr(spent), note: "actual" }, { label: "Reserved now", value: inr(reserved), note: "estimated, for requests in progress" }, { label: "Month-end projection", value: known.length ? inr(sum(known, "projected_month_inr")) : "–", note: known.length ? "straight line from this month" : "needs one full day of data" }, { label: "Saved by cache", value: inr(sum(d.by_team, "cache_saved_inr")), note: "estimated" }, { label: "Saved by routing", value: inr(sum(d.by_team, "routing_saved_inr")), note: "estimated, against the priciest eligible model" }]} />
        {d.alerts.length > 0 && <Panel title="Budget alerts"><ul className="flex flex-wrap gap-2">{d.alerts.map((a: Any) => <li key={a.team_id}><Badge dot tone={a.alert === "exhausted" || a.alert === "critical" ? "bad" : "warn"}>{a.name}: {alertText[a.alert]}</Badge></li>)}</ul></Panel>}
        <div className="grid gap-5 xl:grid-cols-2">
          <TimeChart title="Daily spend" kind="bar" rows={d.daily} x="day" fmt={inr} series={[{ key: "cost_inr", label: "Spend", color: "var(--series)" }]} />
          <TimeChart title="Daily savings" hint="Estimated" kind="bar" rows={d.daily} x="day" fmt={inr} series={[{ key: "routing_saved_inr", label: "Routing", color: "var(--gemini)" }, { key: "cache_saved_inr", label: "Cache", color: "var(--groq)" }]} />
          <Panel title="Spend by team" className="self-start"><Ranked fmt={inr} empty="No spend in this period." rows={d.by_team.slice(0, 10).map((r: Any) => ({ name: r.name, value: r.cost_inr, note: `${int(r.requests)} requests, ${int(r.tokens)} tokens` }))} /></Panel>
          <div className="space-y-5"><Panel title="Spend by provider"><Ranked fmt={inr} empty="No spend in this period." rows={d.by_provider.map((r: Any) => ({ name: r.name, value: r.cost_inr, color: `var(--${r.name})`, note: `${int(r.requests)} calls` }))} /></Panel><Panel title="Spend by model"><Ranked fmt={inr} empty="No spend in this period." rows={d.by_model.map((r: Any) => ({ name: r.name, value: r.cost_inr, color: `var(--${r.provider})`, note: `${int(r.input_tokens)} in, ${int(r.output_tokens)} out` }))} /></Panel></div>
        </div>
        <Panel title="Budget use this month" pad={false}><Table label="Budgets" rows={b.filter((x) => x.origin !== "evaluator" || x.spent_inr > 0).slice(0, 60)} rowKey={(x) => x.team_id} empty="No active teams." cols={[{ head: "Team", cell: (x) => x.name }, { head: "Used", className: "min-w-40", cell: (x) => <Meter label={`${x.name} budget`} value={x.utilisation} /> }, { head: "", right: true, cell: (x) => pct(x.utilisation) }, { head: "Spent", right: true, cell: (x) => inr(x.spent_inr) }, { head: "Today", right: true, cell: (x) => inr(x.spent_today_inr) }, { head: "Reserved", right: true, cell: (x) => inr(x.reserved_inr) }, { head: "Budget", right: true, cell: (x) => inr(x.monthly_budget_inr) }, { head: "Projected", right: true, cell: (x) => inr(x.projected_month_inr) }, { head: "Tokens", right: true, cell: (x) => `${int(x.tokens_spent)}${x.monthly_token_limit ? ` of ${int(x.monthly_token_limit)}` : ""}` }]} /></Panel>
        <div className="grid gap-5 xl:grid-cols-2">
          <Panel title="Monthly spend">{d.monthly.length ? <Ranked fmt={inr} empty="" rows={d.monthly.map((m: Any) => ({ name: m.month, value: m.cost_inr }))} /> : <Empty>No spend recorded yet.</Empty>}</Panel>
          <Panel title="Exchange rate" hint={`₹${d.fx[0]?.usd_inr} per US dollar. ${d.fx[0]?.source}`}>{admin ? <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); const x = new FormData(e.currentTarget); run("fx", async () => { await api("/finops/fx", { body: { usd_inr: Number(x.get("r")), source: x.get("s") } }); await q.reload(); }, "New rate applies to future requests"); }}><Field label="INR per USD">{(id) => <Input id={id} name="r" type="number" step="any" min={1.01} defaultValue={d.fx[0]?.usd_inr} required />}</Field><Field label="Source">{(id) => <Input id={id} name="s" required minLength={2} placeholder="RBI reference rate, date" />}</Field><Button type="submit" busy={busy === "fx"}>Save rate</Button></form> : <p className="text-sm text-muted">Past entries keep the rate they were recorded with.</p>}</Panel>
        </div></>; }}</Load>
    </Page>
  );
}
