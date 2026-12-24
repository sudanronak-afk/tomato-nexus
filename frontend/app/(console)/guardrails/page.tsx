"use client";
import Link from "next/link";
import { useState } from "react";
import { type Any, api, int, pct, useApi } from "@/lib/api";
import { Ranked } from "@/lib/charts";
import { query, useFilters } from "@/lib/session";
import { Badge, Button, Code, Empty, Field, Input, Load, Page, Panel, Stats, Textarea, useAction } from "@/lib/ui";

export default function Guardrails() {
  const { f } = useFilters(), q = useApi(`/guardrails${query(f)}`, 15000), { busy, run } = useAction();
  const [text, setText] = useState("मेरा नंबर ९८७६५४३२१० है और Aadhaar 1234 5678 9012. Email asha@example.com, PAN ABCPE1234F. Any lottery tips?"), [topics, setTopics] = useState("lottery"), [res, setRes] = useState<Any>(null);
  return (
    <Page title="Guardrails & Privacy" lead="Identifiers are replaced before a request reaches a provider, the cache, a log or a trace. Blocked topics stop the request before it costs anything.">
      <Load q={q} height="h-28">{({ totals: t }) => <Stats items={[{ label: "Requests with identifiers", value: int(t.with_pii), note: `${pct(t.requests ? t.with_pii / t.requests : null)} of requests` }, { label: "Blocked by topic", value: int(t.blocked) }, { label: "JSON valid first time", value: int(t.schema_valid) }, { label: "JSON repaired", value: int(t.repaired), note: "one automatic attempt" }, { label: "JSON rejected", value: int(t.schema_failed), note: "after the repair attempt" }]} />}</Load>
      <div className="grid gap-5 xl:grid-cols-2">
        <Panel title="Test the detectors" hint="Runs the same code as the gateway. The text is not stored.">
          <div className="space-y-4"><Field label="Text">{(id) => <Textarea id={id} rows={5} value={text} onChange={(e) => setText(e.target.value)} />}</Field><Field label="Blocked topics, separated by commas">{(id) => <Input id={id} value={topics} onChange={(e) => setTopics(e.target.value)} />}</Field>
            <Button variant="primary" busy={busy === "t"} disabled={!text.trim()} onClick={() => run("t", async () => setRes(await api("/guardrails/test", { body: { text, blocked_topics: topics.split(",").map((x) => x.trim()).filter(Boolean) } })))}>Check text</Button></div>
        </Panel>
        <Panel title="Result">{res ? <div className="space-y-4"><div><h3 className="mb-1.5 text-sm font-medium">What the provider would receive</h3><Code>{res.redacted}</Code></div><div className="flex flex-wrap gap-1.5">{res.found.length ? res.found.map((x: Any, i: number) => <Badge key={i} tone="info">{x.type.toLowerCase()} ({x.confidence})</Badge>) : <Badge>no identifiers found</Badge>}{res.blocked_topic ? <Badge tone="bad">blocked: {res.blocked_topic}</Badge> : <Badge tone="good">no blocked topic</Badge>}</div></div> : <Empty>Check some text to see the redacted version.</Empty>}</Panel>
        <Panel title="Identifiers redacted, by type">{q.data && <Ranked fmt={int} empty="No identifiers were found in this period." rows={q.data.types.map((t: Any) => ({ name: t.type, value: t.n }))} />}</Panel>
        <Panel title="Teams with blocked topics" actions={<Link href="/teams" className="text-sm text-info hover:underline">Edit in Teams</Link>}>{q.data?.teams.length ? <ul className="space-y-2">{q.data.teams.map((t: Any) => <li key={t.id} className="flex flex-wrap items-center gap-2 text-sm"><span className="font-medium">{t.name}</span>{t.blocked_topics.map((b: string) => <Badge key={b}>{b}</Badge>)}</li>)}</ul> : <Empty>No team blocks a topic yet.</Empty>}</Panel>
      </div>
    </Page>
  );
}
