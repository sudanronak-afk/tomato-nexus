"use client";
import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { ago, type Any, api, compact, int, ms, pct, usd, useApi } from "@/lib/api";
import { useAdmin } from "@/lib/session";
import { Badge, Button, Dialog, Empty, Field, health, Input, Load, Page, Panel, Provider, Simulated, Table, Toggle, useAction } from "@/lib/ui";

const caps: Record<string, string> = { tools: "tools", json_schema: "JSON schema", json_schema_with_tools: "schema with tools", vision: "images", reasoning_effort: "reasoning effort" };
export default function Providers() {
  const q = useApi("/providers", 5000), admin = useAdmin(), { busy, run } = useAction();
  const [edit, setEdit] = useState<Any>(null), [drill, setDrill] = useState<Any>(null);
  const patch = (id: string, body: Any, msg: string) => run(id, async () => { await api(`/providers/${id}`, { method: "PATCH", body }); await q.reload(); }, msg);
  return (
    <Page title="Provider Intelligence" lead="Live health, circuit state, quota use and prices for each registered model.">
      <Load q={q}>{(d) => <>
        <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">{(d.models as Any[]).map((m) => (
          <article key={m.id} className="rounded-xl border bg-panel p-5">
            <div className="flex items-start justify-between gap-3"><div className="min-w-0"><h2 className="font-semibold"><Provider name={m.provider} model={m.display_name} /></h2><p className="truncate font-mono text-xs text-faint">{m.id}</p></div><Toggle label={`Enable ${m.display_name}`} checked={m.enabled} disabled={!admin || !!busy} onChange={(v) => patch(m.id, { enabled: v }, v ? "Model enabled" : "Model disabled")} /></div>
            <div className="mt-3 flex flex-wrap gap-1.5"><Badge dot tone={health(m.status)}>{m.status}{m.cooldown_s > 0 && ` ${m.cooldown_s}s`}</Badge><Badge tone={m.circuit === "CLOSED" ? "neutral" : m.circuit === "OPEN" ? "bad" : "warn"}>circuit {m.circuit}</Badge>{m.simulated && <Simulated />}</div>
            <dl className="num mt-4 grid grid-cols-3 gap-x-3 gap-y-3 text-sm">{([["p50, 24 h", ms(m.p50_ms)], ["p95, 24 h", ms(m.p95_ms)], ["Success, 24 h", m.requests_24h ? pct(m.successes_24h / m.requests_24h) : "–"], ["Quality", `${(m.quality_measured ?? m.quality_prior).toFixed(2)}`], ["Input / M", usd(m.input_per_m_usd)], ["Output / M", usd(m.output_per_m_usd)]] as const).map(([k, v]) => <div key={k}><dt className="text-xs text-faint">{k}</dt><dd>{v}</dd></div>)}</dl>
            <p className="mt-3 text-xs text-faint">{m.quality_measured == null ? "Quality is a starting assumption until an evaluation measures it." : `Quality measured on ${m.quality_samples} evaluated items.`}</p>
            <p className="num mt-3 text-sm text-muted">Quota used: {int(m.rpm_used)}{m.rpm_limit != null && ` of ${m.rpm_limit}`} this minute, {int(m.rpd_used)}{m.rpd_limit != null && ` of ${m.rpd_limit}`} today</p>
            <p className="mt-3 text-xs text-muted">{compact(m.context_window)} token context. Supports {Object.keys(caps).filter((c) => m.capabilities[c]).map((c) => caps[c]).join(", ")}.</p>
            {admin && <div className="mt-4 flex gap-2"><Button small onClick={() => setEdit(m)}>Edit limits and price</Button><Button small variant="ghost" busy={busy === `r${m.id}`} onClick={() => run(`r${m.id}`, async () => { await api("/providers/reset", { body: { model_id: m.id } }); await q.reload(); }, "Circuit reset")}><RotateCcw className="size-3.5" />Reset circuit</Button></div>}
          </article>))}</div>
        <Panel title="Circuit drill" hint="Runs the production circuit breaker on a throwaway key. No provider is called and real health is not changed.">
          <Button busy={busy === "drill"} onClick={() => run("drill", async () => setDrill(await api("/providers/drill", { body: {} })))}>Run a circuit drill</Button>
          {drill && <>
            <p className="mt-4 text-sm text-muted">Opens when at least {drill.rules.min_requests} requests in {drill.rules.window_s} seconds were made and {pct(drill.rules.failure_threshold)} failed. Tries again after {drill.rules.open_s} seconds, one request at a time. Closes after {drill.rules.recovery_successes} successes. The drill skips the {drill.rules.open_s} second wait.</p>
            <ol className="mt-3 divide-y text-sm">{(drill.steps as Any[]).map((x, i) => <li key={i} className="flex items-center justify-between gap-3 py-2"><span><span className="num mr-2 text-faint">{i + 1}</span>{x.event}{x.admitted === false && ": not allowed"}</span><Badge tone={x.state === "CLOSED" ? "neutral" : x.state === "OPEN" ? "bad" : "warn"}>{x.state}</Badge></li>)}</ol>
          </>}
        </Panel>
        <div className="grid items-start gap-5 xl:grid-cols-2">
          <Panel title="Circuit history" pad={false}>{d.events.length ? <Table label="Circuit history" rows={d.events as Any[]} rowKey={(e) => e.created_at + e.model_id} empty="" cols={[{ head: "When", cell: (e) => ago(e.created_at) }, { head: "Model", cell: (e) => <Provider name={e.model_id.split(":")[0]} model={e.model_id.split(":")[1]} /> }, { head: "Change", cell: (e) => `${e.from_state} to ${e.to_state}` }, { head: "Reason", cell: (e) => e.reason }]} /> : <Empty>No circuit has opened. Injected chaos failures do not count.</Empty>}</Panel>
          <Panel title="Price versions" hint="Past ledger entries keep the price they were charged at." pad={false}><Table label="Prices" rows={d.prices as Any[]} rowKey={(p) => p.id} empty="No prices." cols={[{ head: "Model", cell: (p) => p.model_id }, { head: "In / out per M", right: true, cell: (p) => `${usd(p.input_per_m_usd)} / ${usd(p.output_per_m_usd)}` }, { head: "From", className: "whitespace-nowrap", cell: (p) => p.effective_from.slice(0, 10) }, { head: "Source", className: "max-w-56 truncate", cell: (p) => <span title={p.source}>{p.source}</span> }]} /></Panel>
        </div>
      </>}</Load>
      {edit && <Dialog title={edit.display_name} onClose={() => setEdit(null)}><form className="space-y-4" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget), n = (k: string) => (f.get(k) === "" ? null : Number(f.get(k)));
        run("save", async () => { await api(`/providers/${edit.id}`, { method: "PATCH", body: { rpm_limit: n("rpm"), rpd_limit: n("rpd"), quality_prior: n("q") } });
          if (n("in") !== edit.input_per_m_usd || n("out") !== edit.output_per_m_usd) await api("/finops/prices", { body: { model_id: edit.id, input_per_m_usd: n("in"), output_per_m_usd: n("out"), source: f.get("source") || "Entered by an administrator" } });
          await q.reload(); setEdit(null); }, "Saved"); }}>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Requests a minute" hint="Empty means no limit">{(id) => <Input id={id} name="rpm" type="number" min={0} defaultValue={edit.rpm_limit ?? ""} />}</Field><Field label="Requests a day" hint="Empty means no limit">{(id) => <Input id={id} name="rpd" type="number" min={0} defaultValue={edit.rpd_limit ?? ""} />}</Field>
          <Field label="Input price, USD per M tokens">{(id) => <Input id={id} name="in" type="number" step="any" min={0} required defaultValue={edit.input_per_m_usd} />}</Field><Field label="Output price, USD per M tokens">{(id) => <Input id={id} name="out" type="number" step="any" min={0} required defaultValue={edit.output_per_m_usd} />}</Field>
          <Field label="Starting quality, 0 to 1">{(id) => <Input id={id} name="q" type="number" step="0.01" min={0} max={1} required defaultValue={edit.quality_prior} />}</Field><Field label="Price source">{(id) => <Input id={id} name="source" placeholder="Link to the price page" />}</Field>
        </div><Button type="submit" variant="primary" busy={busy === "save"}>Save</Button></form></Dialog>}
    </Page>
  );
}
