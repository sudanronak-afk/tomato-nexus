"use client";
import { useEffect, useState } from "react";
import { RoutingPanel } from "@/components/trace";
import { ago, type Any, api, inr, ms, pct, useApi } from "@/lib/api";
import { useAdmin } from "@/lib/session";
import { Badge, Button, cx, Dialog, Empty, Field, Input, Load, Page, Panel, Provider, Segmented, Select, Skeleton, Table, Toggle, useAction } from "@/lib/ui";

const about: Record<string, string> = { CHEAPEST: "Lowest estimated cost wins.", FASTEST: "Lowest expected latency wins.", BEST_QUALITY: "Highest evaluated quality wins.", BALANCED: "Weighs quality, reliability, cost and speed." };
const dims = ["quality", "reliability", "cost", "latency", "suitability"], names: Record<string, string> = { quality: "Quality", reliability: "Reliability", cost: "Cost", latency: "Speed", suitability: "Headroom" };
export default function Routing() {
  const admin = useAdmin(), { busy, run } = useAction();
  const meta = useApi("/routing"), teams = useApi<Any[]>("/teams"), exps = useApi<Any[]>("/experiments", 8000), models = useApi("/providers");
  const [team, setTeam] = useState(""), [policy, setPolicy] = useState("BALANCED"), [o, setO] = useState({ tools: false, json_schema: false, fail: "", inp: 500, out: 500 }), [w, setW] = useState<Record<string, number> | null>(null), [res, setRes] = useState<Any>(null), [err, setErr] = useState(""), [adding, setAdding] = useState(false);
  const tid = team || teams.data?.[0]?.id, t = teams.data?.find((x) => x.id === tid);
  useEffect(() => { if (t) { setPolicy(t.routing_policy); setW(t.routing_weights); } }, [t?.id]); // eslint-disable-line
  const weights = { ...(meta.data?.policies[policy] ?? {}), ...(w ?? {}) };
  useEffect(() => {
    if (!tid) return;
    const h = setTimeout(async () => { try { setRes(await api("/routing/preview", { body: { team_id: tid, policy, input_tokens: o.inp || 1, max_output_tokens: o.out || 1, tools: o.tools, json_schema: o.json_schema, fail_provider: o.fail || null, weights: w } })); setErr(""); } catch (e) { setErr((e as Error).message); } }, 250);
    return () => clearTimeout(h);
  }, [tid, policy, o, w]);
  return (
    <Page title="Routing Policies" lead="Hard limits remove models that cannot serve a request. The policy then scores the rest. This page runs the live engine without calling a provider.">
      <div className="grid items-start gap-5 xl:grid-cols-[380px_1fr]">
        <Panel title="Request to route">
          <div className="space-y-4">
            <Field label="Team">{(id) => <Select id={id} value={tid ?? ""} onChange={(e) => setTeam(e.target.value)}>{teams.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select>}</Field>
            <div><p className="mb-1 text-sm font-medium">Policy</p><div className="grid grid-cols-2 gap-1.5">{Object.keys(about).map((p) => <button key={p} type="button" aria-pressed={policy === p} onClick={() => { setPolicy(p); setW(null); }} className={cx("rounded-lg border p-2.5 text-left transition", policy === p ? "border-ink bg-sunken" : "hover:bg-sunken")}><b className="block text-xs font-semibold">{p}</b><span className="text-xs text-muted">{about[p]}</span></button>)}</div></div>
            <div className="space-y-2">{dims.map((d) => <label key={d} className="grid grid-cols-[6rem_1fr_2.5rem] items-center gap-3 text-sm"><span>{names[d]}</span><input type="range" min={0} max={1} step={0.05} value={weights[d] ?? 0} onChange={(e) => setW({ ...weights, [d]: Number(e.target.value) })} className="w-full accent-[var(--ink)]" /><span className="num text-right text-muted">{(weights[d] ?? 0).toFixed(2)}</span></label>)}</div>
            <div className="grid grid-cols-2 gap-3"><Field label="Input tokens">{(id) => <Input id={id} type="number" min={1} value={o.inp} onChange={(e) => setO({ ...o, inp: Number(e.target.value) })} />}</Field><Field label="Max output tokens">{(id) => <Input id={id} type="number" min={1} max={65536} value={o.out} onChange={(e) => setO({ ...o, out: Number(e.target.value) })} />}</Field></div>
            <div className="flex flex-wrap gap-4 text-sm"><span className="flex items-center gap-2"><Toggle label="Needs tools" checked={o.tools} onChange={(tools) => setO({ ...o, tools })} />Tools</span><span className="flex items-center gap-2"><Toggle label="Needs JSON schema" checked={o.json_schema} onChange={(json_schema) => setO({ ...o, json_schema })} />JSON schema</span></div>
            <Field label="Failed provider">{(id) => <Select id={id} value={o.fail} onChange={(e) => setO({ ...o, fail: e.target.value })}><option value="">None</option><option value="gemini">gemini</option><option value="groq">groq</option></Select>}</Field>
            {admin && t && <Button variant="primary" className="w-full" busy={busy === "save"} onClick={() => run("save", async () => { await api(`/teams/${tid}`, { method: "PATCH", body: { routing_policy: policy, routing_weights: w } }); await teams.reload(); }, `${t.name} now uses this policy`)}>Apply to {t.name}</Button>}
          </div>
        </Panel>
        <Panel title="Decision" hint={res && `${inr(res.budget_left_inr)} left in this team's budget`}>{err ? <p role="alert" className="text-sm text-bad">{err}</p> : res ? <RoutingPanel d={res} /> : <Skeleton className="h-64" />}</Panel>
      </div>
      <Panel title="Experiments" hint="A/B tests split live traffic. Shadow tests copy requests in the background and never run tools or change the reply." actions={admin && <Button onClick={() => setAdding(true)}>New experiment</Button>}>
        <Load q={exps} height="h-32">{(list) => list.length === 0 ? <Empty>No experiments yet. An A/B test compares two models on real traffic. A shadow test compares them without affecting users.</Empty> : <ul className="divide-y">{list.map((e) => <li key={e.id} className="py-4 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-2"><b className="font-medium">{e.name}</b><Badge tone="info">{e.kind === "ab" ? "A/B" : "Shadow"}</Badge><Badge dot tone={e.status === "running" ? "good" : "neutral"}>{e.status}</Badge><span className="text-sm text-muted">{e.traffic_pct}% of {e.team ?? "all teams"}, started {ago(e.created_at)}</span>{admin && e.status === "running" && <Button small className="ml-auto" busy={busy === e.id} onClick={() => run(e.id, async () => { await api(`/experiments/${e.id}/stop`, { method: "POST" }); await exps.reload(); }, "Experiment stopped")}>Stop</Button>}</div>
          <div className="mt-3 -mx-5">{e.kind === "ab" ? <Table label="A/B report" rows={e.report as Any[]} rowKey={(r) => r.variant} empty="No requests have entered this experiment yet." cols={[{ head: "Group", cell: (r) => r.variant }, { head: "Model", cell: (r) => (r.variant === "candidate" ? e.candidate_model : e.control_model ?? "team policy") }, { head: "Requests", right: true, cell: (r) => r.requests }, { head: "Success", right: true, cell: (r) => pct(r.success_rate) }, { head: "p50", right: true, cell: (r) => ms(r.p50_ms) }, { head: "p95", right: true, cell: (r) => ms(r.p95_ms) }, { head: "Avg cost", right: true, cell: (r) => inr(r.avg_cost_inr) }, { head: "Fallback", right: true, cell: (r) => pct(r.fallback_rate) }]} />
            : <Table label="Shadow report" rows={(e.report ? [e.report] : []) as Any[]} rowKey={(r) => r.id} empty="No requests have been copied yet." cols={[{ head: "Candidate", cell: () => <Provider name={e.candidate_model.split(":")[0]} model={e.candidate_model.split(":")[1]} /> }, { head: "Compared", right: true, cell: (r) => `${r.ok} of ${r.comparisons}` }, { head: "Answer similarity", right: true, cell: (r) => pct(r.avg_similarity) }, { head: "Same tool calls", right: true, cell: (r) => pct(r.tool_match_rate) }, { head: "Latency, live / shadow", right: true, cell: (r) => `${ms(r.primary_ms)} / ${ms(r.candidate_ms)}` }, { head: "Cost, live / shadow", right: true, cell: (r) => `${inr(r.primary_cost_inr)} / ${inr(r.candidate_cost_inr)}` }]} />}</div>
        </li>)}</ul>}</Load>
      </Panel>
      <Panel title="Adaptive quality updates" hint="An evaluation can move a model's quality by at most 0.10 per run. Every change is recorded here." pad={false}>{meta.data && <Table label="Quality updates" rows={meta.data.audit as Any[]} rowKey={(a) => a.created_at + a.target_id} empty="No evaluation has changed routing yet." cols={[{ head: "When", cell: (a) => ago(a.created_at) }, { head: "Model", cell: (a) => a.target_id }, { head: "Quality", right: true, cell: (a) => `${a.detail.from} to ${a.detail.to}` }, { head: "Measured accuracy", right: true, cell: (a) => pct(a.detail.observed_accuracy) }, { head: "Items", right: true, cell: (a) => a.detail.items }]} />}</Panel>
      {adding && <NewExperiment teams={teams.data ?? []} models={models.data?.models ?? []} busy={busy === "new"} onClose={() => setAdding(false)} onSave={(b) => run("new", async () => { await api("/experiments", { body: b }); await exps.reload(); setAdding(false); }, "Experiment started")} />}
    </Page>
  );
}
function NewExperiment({ teams, models, busy, onClose, onSave }: { teams: Any[]; models: Any[]; busy: boolean; onClose: () => void; onSave: (b: Any) => void }) {
  const [kind, setKind] = useState<"ab" | "shadow">("ab");
  const opts = models.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>);
  return <Dialog title="New experiment" onClose={onClose}><form className="space-y-4" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); onSave({ name: f.get("name"), kind, team_id: f.get("team") || null, control_model: f.get("control") || null, candidate_model: f.get("candidate"), traffic_pct: Number(f.get("pct")) }); }}>
    <Segmented label="Type" value={kind} onChange={setKind} options={[{ value: "ab", label: "A/B test" }, { value: "shadow", label: "Shadow traffic" }]} />
    <Field label="Name">{(id) => <Input id={id} name="name" required minLength={2} />}</Field><Field label="Team">{(id) => <Select id={id} name="team"><option value="">All teams</option>{teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</Select>}</Field>
    {kind === "ab" && <Field label="Control">{(id) => <Select id={id} name="control"><option value="">The team&apos;s routing policy</option>{opts}</Select>}</Field>}<Field label="Candidate">{(id) => <Select id={id} name="candidate">{opts}</Select>}</Field>
    <Field label="Traffic, percent" hint={kind === "shadow" ? "Copied requests use provider quota too." : "Share of traffic sent to the candidate."}>{(id) => <Input id={id} name="pct" type="number" min={1} max={100} defaultValue={kind === "ab" ? 50 : 10} required />}</Field>
    <Button type="submit" variant="primary" busy={busy}>Start experiment</Button></form></Dialog>;
}
