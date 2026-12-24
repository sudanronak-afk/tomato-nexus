"use client";
import { KeyRound, Plus } from "lucide-react";
import { useState } from "react";
import { ago, type Any, api, inr, useApi } from "@/lib/api";
import { Meter } from "@/lib/charts";
import { useAdmin } from "@/lib/session";
import { Badge, Button, CopyButton, Dialog, Field, Input, Load, Page, Panel, Segmented, Select, Table, Textarea, Toggle, useAction } from "@/lib/ui";

const num = (v: FormDataEntryValue | null) => (v === "" || v === null ? null : Number(v));
const topics = (v: FormDataEntryValue | null) => String(v ?? "").split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
export default function Teams() {
  const q = useApi<Any[]>("/teams", 10000), admin = useAdmin(), { busy, run } = useAction();
  const [open, setOpen] = useState<Any>(null), [adding, setAdding] = useState(false), [key, setKey] = useState(""), [show, setShow] = useState("teams");
  return (
    <Page title="Teams & API Keys" lead="Each team has its own keys, budget, limits, blocked topics and routing policy." actions={admin && <Button variant="primary" onClick={() => setAdding(true)}><Plus className="size-4" />New team</Button>}>
      <Load q={q}>{(all) => { const rows = all.filter((t) => (show === "evaluator") === (t.origin === "evaluator")); return <>
        <Segmented label="Team type" value={show} onChange={setShow} options={[{ value: "teams", label: "Teams" }, { value: "evaluator", label: "Created by evaluator API" }]} />
        <Panel pad={false}><Table label="Teams" rows={rows} rowKey={(t) => t.id} onRow={setOpen} empty="No teams here yet." cols={[
          { head: "Team", cell: (t) => <span className="flex items-center gap-2 font-medium">{t.name}{t.status !== "active" && <Badge tone="bad">suspended</Badge>}{t.origin === "system" && <Badge>system</Badge>}{t.origin === "demo" && <Badge tone="info">demo</Badge>}</span> }, { head: "Policy", cell: (t) => <>{t.routing_policy}{t.routing_weights && " (custom)"}</> },
          { head: "Budget this month", className: "min-w-44", cell: (t) => <div><p className="num mb-1 text-xs text-muted">{inr(t.spent_inr)} of {inr(t.monthly_budget_inr)}</p><Meter label={`${t.name} budget used`} value={t.monthly_budget_inr ? t.spent_inr / t.monthly_budget_inr : 0} /></div> },
          { head: "Requests a minute", right: true, cell: (t) => t.rpm_limit }, { head: "Active keys", right: true, cell: (t) => t.active_keys }, { head: "Blocked topics", cell: (t) => t.blocked_topics.length ? t.blocked_topics.join(", ") : <span className="text-faint">none</span> }, { head: "Created", cell: (t) => ago(t.created_at) }]} /></Panel></>; }}</Load>
      {adding && <Dialog title="New team" onClose={() => setAdding(false)}><form className="space-y-4" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); run("new", async () => { const r = await api("/teams", { body: { name: f.get("name"), rpm_limit: num(f.get("rpm")), monthly_budget_inr: num(f.get("budget")), routing_policy: f.get("policy"), blocked_topics: topics(f.get("topics")) } }); setAdding(false); setKey(r.api_key); await q.reload(); }, "Team created"); }}>
        <Field label="Name">{(id) => <Input id={id} name="name" required minLength={2} />}</Field><div className="grid grid-cols-2 gap-3"><Field label="Monthly budget, INR">{(id) => <Input id={id} name="budget" type="number" step="any" min={0} defaultValue={500} required />}</Field><Field label="Requests a minute">{(id) => <Input id={id} name="rpm" type="number" min={0} defaultValue={60} required />}</Field></div>
        <Policy /><Field label="Blocked topics" hint="One per line">{(id) => <Textarea id={id} name="topics" rows={2} />}</Field><Button type="submit" variant="primary" busy={busy === "new"}>Create team</Button></form></Dialog>}
      {open && <TeamDialog t={open} admin={admin} onClose={() => setOpen(null)} onSaved={q.reload} onKey={(k) => { setOpen(null); setKey(k); }} />}
      {key && <Dialog title="Copy this API key now" onClose={() => setKey("")}><p className="mb-3 text-muted">Only a hash is stored, so this key cannot be shown again.</p><div className="flex items-center gap-2 rounded-lg border bg-sunken p-3"><code className="min-w-0 flex-1 font-mono text-sm break-all">{key}</code><CopyButton text={key} /></div></Dialog>}
    </Page>
  );
}
const Policy = ({ value = "BALANCED" }: { value?: string }) => <Field label="Routing policy">{(id) => <Select id={id} name="policy" defaultValue={value}>{["BALANCED", "CHEAPEST", "FASTEST", "BEST_QUALITY"].map((p) => <option key={p}>{p}</option>)}</Select>}</Field>;

function TeamDialog({ t, admin, onClose, onSaved, onKey }: { t: Any; admin: boolean; onClose: () => void; onSaved: () => Promise<void>; onKey: (k: string) => void }) {
  const keys = useApi<Any[]>(admin ? `/teams/${t.id}/keys` : null), { busy, run } = useAction();
  const [cache, setCache] = useState(t.cache_enabled), [active, setActive] = useState(t.status === "active");
  return (
    <Dialog side title={t.name} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); run("save", async () => { await api(`/teams/${t.id}`, { method: "PATCH", body: { name: f.get("name"), rpm_limit: num(f.get("rpm")), monthly_budget_inr: num(f.get("budget")), daily_budget_inr: num(f.get("daily")), monthly_token_limit: num(f.get("tokens")), routing_policy: f.get("policy"), ...(f.get("policy") !== t.routing_policy ? { routing_weights: null } : {}), blocked_topics: topics(f.get("topics")), cache_enabled: cache, cache_ttl_s: num(f.get("ttl")), cache_threshold: num(f.get("threshold")), status: active ? "active" : "suspended" } }); await onSaved(); }, "Saved. The next request uses the new settings."); }}>
        <fieldset disabled={!admin} className="space-y-4">
          <Field label="Name">{(id) => <Input id={id} name="name" defaultValue={t.name} required />}</Field>
          <div className="grid gap-3 sm:grid-cols-2"><Field label="Monthly budget, INR">{(id) => <Input id={id} name="budget" type="number" step="any" min={0} required defaultValue={t.monthly_budget_inr} />}</Field><Field label="Daily budget, INR" hint="Empty means no daily limit">{(id) => <Input id={id} name="daily" type="number" step="any" min={0} defaultValue={t.daily_budget_inr ?? ""} />}</Field>
            <Field label="Requests a minute">{(id) => <Input id={id} name="rpm" type="number" min={0} required defaultValue={t.rpm_limit} />}</Field><Field label="Tokens a month" hint="Empty means no limit">{(id) => <Input id={id} name="tokens" type="number" min={0} defaultValue={t.monthly_token_limit ?? ""} />}</Field></div>
          <Policy value={t.routing_policy} /><Field label="Blocked topics" hint="One per line. Close matches in meaning are blocked too.">{(id) => <Textarea id={id} name="topics" rows={3} defaultValue={t.blocked_topics.join("\n")} />}</Field>
          <div className="grid gap-3 sm:grid-cols-2"><Field label="Cache similarity threshold" hint="Higher is stricter">{(id) => <Input id={id} name="threshold" type="number" step="0.01" min={0.5} max={1} required defaultValue={t.cache_threshold} />}</Field><Field label="Cache lifetime, seconds">{(id) => <Input id={id} name="ttl" type="number" min={10} max={604800} required defaultValue={t.cache_ttl_s} />}</Field></div>
          <div className="flex flex-wrap gap-6 text-sm"><span className="flex items-center gap-2"><Toggle label="Cache enabled" disabled={!admin} checked={cache} onChange={setCache} />Cache enabled</span><span className="flex items-center gap-2"><Toggle label="Team active" disabled={!admin} checked={active} onChange={setActive} />Team active</span></div>
          {admin && <Button type="submit" variant="primary" busy={busy === "save"}>Save changes</Button>}
        </fieldset>
      </form>
      <section className="mt-8 border-t pt-6"><h3 className="mb-3 flex items-center gap-2 font-semibold"><KeyRound className="size-4" />API keys</h3>
        {!admin ? <p className="text-sm text-muted">Only administrators can see and manage keys.</p> : <Load q={keys} height="h-24">{(ks) => <><div className="-mx-5"><Table label="API keys" rows={ks} rowKey={(k) => k.id} empty="No keys." cols={[{ head: "Name", cell: (k) => k.name }, { head: "Key", cell: (k) => <code className="font-mono text-xs">{k.prefix}</code> }, { head: "Last used", cell: (k) => (k.last_used_at ? ago(k.last_used_at) : "never") }, { head: "", right: true, cell: (k) => k.revoked_at ? <Badge tone="bad">revoked</Badge> : <Button small variant="danger" busy={busy === k.id} onClick={() => confirmRevoke(k.name) && run(k.id, async () => { await api(`/keys/${k.id}`, { method: "DELETE" }); await keys.reload(); await onSaved(); }, "Key revoked")}>Revoke</Button> }]} /></div>
          <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); const name = new FormData(e.currentTarget).get("name"); run("key", async () => { const r = await api(`/teams/${t.id}/keys`, { body: { name } }); await onSaved(); onKey(r.api_key); }); }}><Input name="name" aria-label="New key name" placeholder="New key name, such as production" required /><Button type="submit" busy={busy === "key"}>Create key</Button></form></>}</Load>}
      </section>
    </Dialog>
  );
}
const confirmRevoke = (name: string) => window.confirm(`Revoke "${name}"? Applications using it stop working at once, and this cannot be undone.`);
