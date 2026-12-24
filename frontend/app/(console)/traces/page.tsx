"use client";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Status, TraceDialog } from "@/components/trace";
import { type Any, api, inr, ms, useApi, when } from "@/lib/api";
import { query, useFilters } from "@/lib/session";
import { Badge, Button, Input, Load, Page, Panel, Provider, Select, Table, useAction } from "@/lib/ui";

export default function Traces() {
  const { f } = useFilters(), { busy, run } = useAction();
  const [x, setX] = useState({ status: "", flag: "", traffic: "", search: "" }), [text, setText] = useState(""), [older, setOlder] = useState<Any[]>([]), [open, setOpen] = useState<string | null>(null);
  const path = `/traces${query(f, ["team", "provider"], x)}`;
  const q = useApi<Any[]>(path, older.length ? 0 : 5000);
  useEffect(() => { setOlder([]); }, [path]);
  useEffect(() => { const t = setTimeout(() => setX((o) => ({ ...o, search: text.trim() })), 300); return () => clearTimeout(t); }, [text]);
  const pick = (k: "status" | "flag" | "traffic", label: string, options: Record<string, string>) => <Select aria-label={label} className="w-auto" value={x[k]} onChange={(e) => setX({ ...x, [k]: e.target.value })}><option value="">{label}</option>{Object.entries(options).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select>;
  return (
    <Page title="Trace Explorer" lead="Every gateway request, with its timeline, routing decision and cost. New requests appear within a few seconds.">
      <div className="flex flex-wrap gap-2">
        <div className="relative min-w-64 flex-1"><Search className="absolute top-2.5 left-3 size-4 text-faint" /><Input aria-label="Search traces" placeholder="Request ID, model, team or error code" className="pl-9" value={text} onChange={(e) => setText(e.target.value)} /></div>
        {pick("status", "Any result", { ok: "Succeeded", rejected: "Rejected", error: "Failed" })}{pick("flag", "Any event", { fallback: "Fallback used", chaos: "Chaos test", cache: "Cache hit", pii: "PII redacted", repair: "JSON repair" })}{pick("traffic", "Any traffic", { live: "Live", eval: "Evaluation", shadow: "Shadow" })}
      </div>
      <Load q={q}>{(first) => { const rows = [...first, ...older]; return (
        <Panel pad={false}>
          <Table label="Traces" rows={rows} rowKey={(r) => r.request_id} onRow={(r) => setOpen(r.request_id)} empty="No requests match these filters." cols={[
            { head: "Time", cell: (r) => <span className="num whitespace-nowrap">{when(r.created_at)}</span> }, { head: "Request", cell: (r) => <code className="font-mono text-xs">{r.request_id.slice(0, 16)}</code> }, { head: "Team", cell: (r) => r.team }, { head: "Served by", cell: (r) => <Provider name={r.provider} model={r.model} /> }, { head: "Status", cell: (r) => <Status code={r.status} error={r.error_code} /> },
            { head: "Events", cell: (r) => <span className="flex flex-wrap gap-1">{r.chaos_injected && <Badge tone="brand">chaos</Badge>}{r.fallback_used && <Badge tone="info">fallback</Badge>}{["exact", "semantic"].includes(r.cache) && <Badge tone="good">{r.cache} cache</Badge>}{r.pii_count > 0 && <Badge>{r.pii_count} redacted</Badge>}{r.schema_result === "repaired" && <Badge>JSON repaired</Badge>}{r.traffic !== "live" && <Badge>{r.traffic}</Badge>}{r.simulated && <Badge tone="warn">simulated</Badge>}</span> },
            { head: "Tokens", right: true, cell: (r) => r.input_tokens + r.output_tokens }, { head: "Latency", right: true, cell: (r) => ms(r.latency_ms) }, { head: "Cost", right: true, cell: (r) => inr(r.cost_inr) },
          ]} />
          {first.length === 50 && <div className="border-t p-3 text-center"><Button busy={busy === "more"} onClick={() => run("more", async () => { const more = await api<Any[]>(`${path}&before=${rows.at(-1)!.request_id}`); setOlder([...older, ...more]); if (!more.length) throw new Error(); })}>Load older requests</Button></div>}
        </Panel>); }}</Load>
      {open && <TraceDialog id={open} onClose={() => setOpen(null)} />}
    </Page>
  );
}
