"use client";
import { GitCompare, History, Plus, Undo2 } from "lucide-react";
import { useMemo, useState } from "react";
import { ago, type Any, api, pct, useApi } from "@/lib/api";
import { useAdmin } from "@/lib/session";
import { Badge, Button, cx, Dialog, Field, Input, Load, Page, Panel, Select, Simulated, Textarea, Toggle, useAction } from "@/lib/ui";

const tone = { active: "good", candidate: "info", draft: "neutral", archived: "neutral" } as const;
/** Line diff by longest common subsequence. Prompts are short, so the quadratic table is fine. */
function diff(a: string[], b: string[]) {
  const t = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
  const out: [string, string][] = [];
  let i = 0, j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { out.push([" ", a[i]]); i++; j++; } else if (j >= b.length || (i < a.length && t[i + 1][j] >= t[i][j + 1])) out.push(["-", a[i++]]); else out.push(["+", b[j++]]);
  }
  return out;
}
export default function Prompts() {
  const q = useApi<Any[]>("/prompts"), teams = useApi<Any[]>("/teams"), admin = useAdmin(), { busy, run } = useAction();
  const [pid, setPid] = useState(""), [vid, setVid] = useState(""), [cmp, setCmp] = useState(""), [draft, setDraft] = useState<string | null>(null), [adding, setAdding] = useState(false);
  const act = (n: string, path: string, init: Any, msg: string) => run(n, async () => { const r = await api(path, init); await q.reload(); return r ?? {}; }, msg);
  const p = q.data?.find((x) => x.id === pid) ?? q.data?.[0], v = p?.versions.find((x: Any) => x.id === vid) ?? p?.versions.find((x: Any) => x.status === "active") ?? p?.versions[0], other = p?.versions.find((x: Any) => x.id === cmp);
  const lines = useMemo(() => (v && other ? diff(other.content.split("\n"), v.content.split("\n")) : []), [v, other]);
  return (
    <Page title="Prompt Registry" lead="Versions never change once saved. Promoting a version takes effect on the next request, without a deployment." actions={admin && <Button variant="primary" onClick={() => setAdding(true)}><Plus className="size-4" />New prompt</Button>}>
      <Load q={q} height="h-96">{(all) => !p ? null : <div className="grid gap-5 lg:grid-cols-[250px_1fr]">
        <div className="space-y-5"><nav aria-label="Prompts" className="space-y-1">{all.map((x) => <button key={x.id} type="button" aria-current={x.id === p.id} onClick={() => { setPid(x.id); setVid(""); setCmp(""); setDraft(null); }} className={cx("block w-full rounded-lg px-3 py-2 text-left", x.id === p.id ? "border bg-panel" : "border border-transparent text-muted hover:bg-panel")}><span className="block truncate font-mono text-sm">{x.name}</span><span className="text-xs text-faint">{x.versions.length} {x.versions.length === 1 ? "version" : "versions"}</span></button>)}</nav>
          <div><h2 className="mb-2 flex items-center gap-1.5 text-sm font-medium"><History className="size-4" />Release history</h2><ol className="space-y-2 border-l pl-3 text-sm">{p.history.map((h: Any, i: number) => <li key={i}>v{h.version} {h.action === "promote" ? "promoted" : "restored by rollback"}<span className="block text-xs text-faint">{ago(h.created_at)}, {h.actor}</span></li>)}{!p.history.length && <li className="text-faint">Nothing promoted yet</li>}</ol></div></div>
        <div className="min-w-0 space-y-5">
          <Panel title={<span className="flex flex-wrap items-center gap-2"><span className="font-mono">{p.name}</span>v{v.version}<Badge dot tone={tone[v.status as "active"]}>{v.status}</Badge></span>} hint={p.description} actions={admin && <>
            {v.status !== "active" && v.status !== "candidate" && <Button small busy={busy === "cand"} onClick={() => act("cand", `/prompt-versions/${v.id}`, { method: "PATCH", body: { status: "candidate" } }, "Marked as candidate")}>Mark as candidate</Button>}
            {v.status !== "active" && <Button small variant="primary" busy={busy === "promote"} onClick={() => act("promote", `/prompt-versions/${v.id}/promote`, { method: "POST" }, `v${v.version} is live`)}>Promote v{v.version}</Button>}
            {p.history[0]?.previous && <Button small busy={busy === "rb"} onClick={() => act("rb", `/prompts/${p.id}/rollback`, { method: "POST" }, `Rolled back to v${p.history[0].previous}`).then((r) => r && setVid(""))}><Undo2 className="size-3.5" />Roll back to v{p.history[0].previous}</Button>}</>}>
            <div className="mb-4 flex flex-wrap items-center gap-2">{p.versions.map((x: Any) => <button key={x.id} type="button" aria-pressed={x.id === v.id} onClick={() => { setVid(x.id); setDraft(null); }} className={cx("flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-sm", x.id === v.id ? "border-ink" : "text-muted hover:bg-sunken")}>v{x.version}<i className={cx("size-1.5 rounded-full", x.status === "active" ? "bg-good" : x.status === "candidate" ? "bg-info" : "bg-line-strong")} /></button>)}
              {p.versions.length > 1 && <label className="ml-auto flex items-center gap-2 text-sm text-muted"><GitCompare className="size-4" />Compare with<Select className="w-auto" value={cmp} onChange={(e) => setCmp(e.target.value)}><option value="">nothing</option>{p.versions.filter((x: Any) => x.id !== v.id).map((x: Any) => <option key={x.id} value={x.id}>v{x.version}</option>)}</Select></label>}</div>
            {draft !== null ? <div className="space-y-3"><Textarea aria-label="Prompt text" rows={16} className="font-mono text-[0.82rem]" value={draft} onChange={(e) => setDraft(e.target.value)} /><p className="text-xs text-faint">Write variables as {"{{name}}"}. Saving creates a new draft version.</p><div className="flex gap-2"><Button variant="primary" busy={busy === "ver"} disabled={!draft.trim() || draft === v.content} onClick={async () => { const r = await act("ver", `/prompts/${p.id}/versions`, { body: { content: draft } }, "New draft version saved"); if (r) { setDraft(null); setVid(""); } }}>Save as new version</Button><Button variant="ghost" onClick={() => setDraft(null)}>Discard</Button></div></div>
              : other ? <div className="overflow-x-auto rounded-lg border font-mono text-[0.82rem] leading-relaxed">{lines.map(([k, l], i) => <div key={i} className={cx("grid grid-cols-[1.5rem_1fr] whitespace-pre-wrap", k === "+" && "bg-good-wash", k === "-" && "bg-bad-wash")}><span className="text-center text-faint select-none">{k}</span><span className="pr-3">{l || " "}</span></div>)}</div>
              : <><pre className="overflow-x-auto rounded-lg border bg-sunken p-4 font-mono text-[0.82rem] leading-relaxed whitespace-pre-wrap">{v.content}</pre>{admin && <Button className="mt-3" onClick={() => setDraft(v.content)}>Edit as new version</Button>}</>}
            <dl className="mt-5 grid grid-cols-2 gap-4 border-t pt-4 text-sm sm:grid-cols-4">{([["Variables", v.variables.join(", ") || "none"], ["Created by", v.created_by], ["Created", ago(v.created_at)], ["Content hash", <code key="h" className="font-mono text-xs" title={v.content_hash}>{v.content_hash.slice(0, 12)}</code>]] as [string, React.ReactNode][]).map(([k, x]) => <div key={k} className="min-w-0"><dt className="text-xs text-faint">{k}</dt><dd className="break-words">{x}</dd></div>)}</dl>
          </Panel>
          <div className="grid gap-5 xl:grid-cols-2">
            <Panel title={`Evaluations of v${v.version}`}>{v.evaluations.length ? <ul className="space-y-2 text-sm">{v.evaluations.map((e: Any, i: number) => <li key={i} className="flex flex-wrap items-center justify-between gap-2"><span>{e.run}<span className="block text-xs text-faint">{e.model ?? e.status}</span></span><span className="flex items-center gap-2">{e.simulated && <Simulated />}<b className="num font-medium">{e.accuracy == null ? e.status : `${pct(e.accuracy)} accurate`}</b></span></li>)}</ul> : <p className="text-sm text-muted">Not evaluated yet. Run this version in Prompt & Model Tests before promoting it.</p>}</Panel>
            <Access key={p.id} p={p} teams={teams.data ?? []} admin={admin} busy={busy === "acc"} save={(b) => act("acc", `/prompts/${p.id}/access`, { method: "PUT", body: b }, "Access saved")} />
          </div>
        </div></div>}</Load>
      {adding && <Dialog title="New prompt" onClose={() => setAdding(false)}><form className="space-y-4" onSubmit={async (e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const r = await act("new", "/prompts", { body: { name: f.get("name"), description: f.get("d"), content: f.get("c") } }, "Prompt created as a draft"); if (r) { setPid(r.id); setAdding(false); } }}><Field label="Name" hint="Lowercase letters, numbers and underscores. Applications use this name.">{(id) => <Input id={id} name="name" required pattern="[a-z][a-z0-9_]+" />}</Field><Field label="Description">{(id) => <Input id={id} name="d" />}</Field><Field label="Prompt" hint="Write variables as {{name}}">{(id) => <Textarea id={id} name="c" rows={8} required className="font-mono text-sm" />}</Field><Button type="submit" variant="primary" busy={busy === "new"}>Create prompt</Button></form></Dialog>}
    </Page>
  );
}
function Access({ p, teams, admin, busy, save }: { p: Any; teams: Any[]; admin: boolean; busy: boolean; save: (b: Any) => void }) {
  const [on, setOn] = useState(p.restricted), [ids, setIds] = useState<string[]>(p.teams.map((t: Any) => t.id));
  return <Panel title="Who can use this prompt"><div className="space-y-3 text-sm"><span className="flex items-center gap-2"><Toggle label="Limit to chosen teams" checked={on} disabled={!admin} onChange={setOn} />Limit to chosen teams</span>{on && <div className="max-h-40 space-y-1 overflow-y-auto">{teams.filter((t) => t.origin !== "evaluator").map((t) => <label key={t.id} className="flex items-center gap-2"><input type="checkbox" disabled={!admin} checked={ids.includes(t.id)} onChange={(e) => setIds(e.target.checked ? [...ids, t.id] : ids.filter((x) => x !== t.id))} />{t.name}</label>)}</div>}{admin && <Button small busy={busy} onClick={() => save({ restricted: on, team_ids: on ? ids : [] })}>Save access</Button>}</div></Panel>;
}
