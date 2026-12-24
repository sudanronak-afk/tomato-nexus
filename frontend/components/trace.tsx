"use client";
import { type Any, inr, int, ms, useApi, when } from "@/lib/api";
import { Badge, Dialog, Load, Provider, Simulated, Table } from "@/lib/ui";

const names: Record<string, string> = { authentication: "Authentication", rate_limit: "Rate limit", prompt_resolution: "Prompt resolution", pii_redaction: "PII redaction", content_policy: "Content policy", cache_lookup: "Cache lookup", routing: "Routing", budget_reservation: "Budget reservation", provider_call: "Provider call", usage_reconciliation: "Usage reconciliation", trace_enqueue: "Trace enqueue", schema_validation: "Schema validation", json_repair: "JSON repair" };

export function Status({ code, error }: { code: number; error?: string | null }) {
  return <Badge dot tone={code < 400 ? "good" : code < 499 ? "warn" : "bad"}>{code}{error ? ` ${error}` : ""}</Badge>;
}

/** Where the time of one request went. Bars share one time axis; every value is printed. */
export function Timeline({ spans, total, attempts }: { spans: Any[]; total: number; attempts: Any[] }) {
  const end = Math.max(total, ...spans.map((s) => s.start_ms + s.ms), 0.01);
  return (
    <ol className="space-y-1.5 text-sm">
      {spans.map((s, i) => (
        <li key={i} className="grid grid-cols-[9.5rem_1fr_4.5rem] items-center gap-3">
          <span className="truncate">{names[s.name] ?? s.name.replace(/^provider:/, "Provider: ").replaceAll("_", " ")}</span>
          <span className="relative h-2.5 rounded bg-sunken"><i className="absolute inset-y-0 min-w-[3px] rounded" style={{ left: `${Math.min(99, (s.start_ms / end) * 100)}%`, width: `${(s.ms / end) * 100}%`, background: s.name.startsWith("provider") ? "var(--series)" : "var(--faint)" }} /></span>
          <span className="num text-right text-muted">{s.ms < 0.1 ? "<0.1 ms" : ms(s.ms)}</span>
        </li>
      ))}
      {attempts.length > 0 && <li className="pt-2"><p className="mb-1.5 text-xs text-faint">Provider attempts, in order</p><ul className="space-y-1.5">{attempts.map((a, i) => <li key={i} className="flex flex-wrap items-center gap-2"><Provider name={a.provider} model={a.model} /><Badge tone={a.outcome === "success" ? "good" : "bad"}>{a.outcome.replaceAll("_", " ")}</Badge><span className="num text-muted">{ms(a.ms)}</span></li>)}</ul></li>}
    </ol>
  );
}

const part = [["quality", "Quality"], ["reliability", "Reliability"], ["cost", "Cost penalty"], ["latency", "Latency penalty"], ["suitability", "Headroom"]];
/** Why a model won: score parts of every eligible model, and the hard rule that removed each of the others. */
export function RoutingPanel({ d, served }: { d: Any; served?: string | null }) {
  if (!d?.policy) return <p className="text-sm text-muted">This request stopped before routing.</p>;
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">Policy <b className="font-medium text-ink">{d.policy}</b>. Each part runs from 0 to 1 and is multiplied by its weight. Quality, reliability and headroom add to the score. Cost and latency penalties subtract, so 0 is best.{d.pinned && " The request named a model, so that model goes first."}{d.experiment && ` Experiment group: ${d.experiment.variant}.`}</p>
      <div className="-mx-5"><Table label="Eligible models" rows={d.ranked as Any[]} rowKey={(r) => r.id} empty="No model could serve this request." cols={[
        { head: "Eligible model", cell: (r) => <span className="flex items-center gap-2"><Provider name={r.provider} model={r.model} />{(served ? served === r.id : d.ranked[0].id === r.id) && <Badge tone="good">Selected</Badge>}</span> },
        ...part.map(([k, l]) => ({ head: `${l} ×${d.weights[k]}`, right: true, cell: (r: Any) => r.parts[k]?.toFixed(2) })),
        { head: "Score", right: true, cell: (r) => <b className="font-semibold">{r.score.toFixed(3)}</b> }, { head: "Est. cost", right: true, cell: (r) => inr(r.est_cost_inr) }, { head: "Latency", right: true, cell: (r) => ms(r.latency_ms) },
      ]} /></div>
      {d.rejected.length > 0 && <div><h3 className="mb-1.5 text-sm font-medium">Rejected before scoring</h3><ul className="space-y-1 text-sm">{d.rejected.map((r: Any, i: number) => <li key={i} className="flex flex-wrap gap-x-2"><Provider name={r.provider} model={r.model} /><span className="text-muted">{r.reason}</span></li>)}</ul></div>}
    </div>
  );
}

export function TraceView({ t }: { t: Any }) {
  const facts: [string, React.ReactNode][] = [
    ["Team", t.team], ["API key", <code key="k" className="font-mono text-xs">{t.key_prefix}</code>], ["Requested model", t.requested_model], ["Served by", <Provider key="p" name={t.provider} model={t.model} />], ["Input tokens", int(t.input_tokens)], ["Output tokens", int(t.output_tokens)],
    ["Cost at list price", inr(t.cost_inr)], ["Total time", ms(t.latency_ms)], ["Gateway overhead", ms(t.overhead_ms)], ["First token", ms(t.ttft_ms)], ["Cache", `${t.cache}${t.decision?.cache?.note ? ` (${t.decision.cache.note})` : ""}`], ["Identifiers redacted", t.pii_count ? Object.entries(t.pii_types).map(([k, v]) => `${v} ${k}`).join(", ") : "0"],
    ["Guardrail", t.guardrail?.replaceAll("_", " ")], ["Schema check", t.schema_result ?? "not requested"], ["Prompt", t.prompt_name ? `${t.prompt_name} v${t.prompt_version}` : "none"], ["Fallback", t.fallback_used ? "used" : "not used"],
  ];
  return (
    <div className="space-y-7">
      <div className="flex flex-wrap items-center gap-2"><Status code={t.status} error={t.error_code} />{t.traffic !== "live" && <Badge tone="info">{t.traffic} traffic</Badge>}{t.chaos_injected && <Badge tone="brand">Chaos: {t.chaos_target} failed on purpose</Badge>}{t.simulated && <Simulated />}<span className="text-sm text-muted">{when(t.created_at)}</span></div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-4">{facts.map(([k, v]) => <div key={k} className="min-w-0"><dt className="text-xs text-faint">{k}</dt><dd className="num mt-0.5 break-words">{v}</dd></div>)}</dl>
      <section><h3 className="mb-3 font-semibold">Execution timeline</h3><Timeline spans={t.spans} total={t.latency_ms} attempts={t.attempts} /></section>
      <section><h3 className="mb-3 font-semibold">Routing decision</h3><RoutingPanel d={t.decision} served={t.model && `${t.provider}:${t.model}`} /></section>
      {t.ledger.length > 0 && <section><h3 className="mb-2 font-semibold">Ledger</h3><div className="-mx-5"><Table label="Ledger" rows={t.ledger as Any[]} rowKey={(r) => r.seq} empty="" cols={[{ head: "Entry", cell: (r) => r.kind }, { head: "Model", cell: (r) => <Provider name={r.provider} model={r.model} /> }, { head: "Tokens in / out", right: true, cell: (r) => `${r.input_tokens} / ${r.output_tokens}` }, { head: "Usage source", cell: (r) => r.usage_source }, { head: "Cost", right: true, cell: (r) => inr(r.cost_inr) }]} /></div></section>}
      <p className="text-xs text-faint">Traces hold no prompt or reply text.</p>
    </div>
  );
}

export function TraceDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useApi(`/traces/${id}`);
  return <Dialog side title={<span className="font-mono text-sm">{id}</span>} onClose={onClose}><Load q={q}>{(t) => <TraceView t={t} />}</Load></Dialog>;
}
