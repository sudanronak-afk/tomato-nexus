"use client";
import { ago, type Any, int, useApi } from "@/lib/api";
import { useAdmin } from "@/lib/session";
import { Badge, Load, Page, Panel, Stats, Table } from "@/lib/ui";

export default function SettingsPage() {
  const q = useApi("/system", 8000), admin = useAdmin();
  return (
    <Page title="System Settings" lead="Service health, the trace pipeline and the running configuration. Environment settings change with a redeploy; everything else changes on its own page.">
      <Load q={q} height="h-96">{(d) => { const m = d.gateway_metrics; return <>
        <Panel title="Services"><ul className="flex flex-wrap gap-2">{Object.entries(d.services).map(([k, ok]) => <li key={k}><Badge dot tone={ok ? "good" : "bad"}>{k} {ok ? "running" : "not responding"}</Badge></li>)}</ul></Panel>
        <Stats items={[{ label: "Requests since gateway start", value: int(m.requests) }, { label: "Open streams", value: int(m.inflight_streams) }, { label: "Trace events sent", value: int(m.trace_events_sent) }, { label: "Trace events dropped", value: int(m.trace_events_dropped), tone: m.trace_events_dropped ? "bad" : undefined, note: "queue full or Redis down" }, { label: "Waiting for the worker", value: int(d.trace_stream.pending) }, { label: "Dead letters", value: int(d.dead_letters), tone: d.dead_letters ? "bad" : undefined, note: "events that could not be stored" }]} />
        <div className="grid gap-5 xl:grid-cols-2">
          <Panel title="Configuration" pad={false}><Table label="Configuration" rows={Object.entries(d.config)} rowKey={(r) => r[0]} empty="" cols={[{ head: "Setting", cell: (r) => r[0] }, { head: "Value", right: true, cell: (r) => (typeof r[1] === "boolean" ? (r[1] ? "on" : "off") : String(r[1])) }]} /></Panel>
          <div className="space-y-5"><Panel title="Provider credentials" hint="Read from the server's environment. Values are never sent to the browser."><ul className="space-y-2">{Object.entries(d.credentials).map(([k, ok]) => <li key={k} className="flex items-center justify-between gap-3 text-sm"><code className="font-mono">{k}</code><Badge tone={ok ? "good" : "bad"}>{ok ? "configured" : "missing"}</Badge></li>)}</ul></Panel>
            <Panel title="Audit log" pad={false}>{admin ? <div className="max-h-96 overflow-y-auto"><Table label="Audit log" rows={d.audit as Any[]} rowKey={(a) => String(a.id)} empty="No changes recorded yet." cols={[{ head: "When", cell: (a) => ago(a.created_at) }, { head: "Who", cell: (a) => a.actor }, { head: "Action", cell: (a) => a.action }, { head: "Target", className: "max-w-44 truncate font-mono text-xs", cell: (a) => a.target_id }]} /></div> : <p className="px-5 pb-5 text-sm text-muted">Only administrators can read the audit log.</p>}</Panel></div>
        </div></>; }}</Load>
    </Page>
  );
}
