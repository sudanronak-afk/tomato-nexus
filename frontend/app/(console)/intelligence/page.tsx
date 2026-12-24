"use client";
import { useState } from "react";
import { type Any, api, useApi } from "@/lib/api";
import { Badge, Button, Code, CopyButton, Empty, Field, Input, Load, Page, Panel, Select, Simulated, useAction } from "@/lib/ui";

const ideas = ["Which team spent the most today?", "Are all providers healthy?", "What were the most expensive requests yesterday?", "What is our cache hit rate this week?"];
export default function Mcp() {
  const tools = useApi<Any[]>("/mcp/tools"), teams = useApi<Any[]>("/teams"), { busy, run } = useAction();
  const [question, setQ] = useState(ideas[0]), [ans, setAns] = useState<Any>(null), [name, setName] = useState("get_team_spending"), [args, setArgs] = useState<Record<string, string>>({}), [out, setOut] = useState<Any>(null);
  const origin = typeof location === "undefined" ? "" : location.origin, cfg = JSON.stringify({ mcpServers: { "tomato-nexus": { type: "http", url: `${origin}/mcp/`, headers: { Authorization: "Bearer YOUR_MCP_TOKEN" } } } }, null, 2);
  const ask = (x: string) => run("ask", async () => { setAns(null); setAns(await api("/mcp/ask", { body: { question: x } })); });
  return (
    <Page title="MCP Intelligence" lead="Five read-only tools expose platform data to any MCP client. They return usage and cost figures, never prompts, replies or keys.">
      <div className="grid gap-5 xl:grid-cols-2">
        <Panel title="Ask about the platform" hint="A model answers through the gateway, using these tools for every fact.">
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(question); }}><Input aria-label="Question" value={question} minLength={3} maxLength={500} required onChange={(e) => setQ(e.target.value)} /><Button type="submit" variant="primary" busy={busy === "ask"}>Ask</Button></form>
          <div className="mt-2 flex flex-wrap gap-1">{ideas.map((i) => <Button key={i} small variant="ghost" disabled={!!busy} onClick={() => { setQ(i); ask(i); }}>{i}</Button>)}</div>
          <div className="mt-4 min-h-28 border-t pt-4" aria-live="polite">{ans ? <><p className="leading-relaxed whitespace-pre-wrap">{ans.answer}</p><div className="mt-3 flex flex-wrap gap-1.5">{ans.tools_used.map((t: Any, i: number) => <Badge key={i} tone="info">{t.name}({t.arguments === "{}" ? "" : t.arguments})</Badge>)}{!ans.tools_used.length && <Badge tone="warn">answered without using a tool</Badge>}{ans.simulated && <Simulated />}</div></> : <p className="text-sm text-muted">{busy === "ask" ? "Looking up the figures" : "The answer appears here with the tools it used."}</p>}</div>
        </Panel>
        <Panel title="Run a tool"><Load q={tools} height="h-40">{(ts) => { const t = ts.find((x) => x.name === name)!, props = Object.keys(t.input_schema.properties ?? {}); return <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); run("call", async () => setOut(await api("/mcp/call", { body: { name, arguments: Object.fromEntries(props.filter((p) => args[p]).map((p) => [p, args[p]])) } }))); }}>
          <Field label="Tool" hint={t.description}>{(id) => <Select id={id} value={name} onChange={(e) => { setName(e.target.value); setOut(null); }}>{ts.map((x) => <option key={x.name}>{x.name}</option>)}</Select>}</Field>
          {props.map((p) => <Field key={p} label={p === "team_id" ? "Team" : "Date"}>{(id) => p === "team_id" ? <Select id={id} value={args[p] ?? ""} required={t.input_schema.required?.includes(p)} onChange={(e) => setArgs({ ...args, [p]: e.target.value })}><option value="">{t.input_schema.required?.includes(p) ? "Choose a team" : "All teams"}</option>{teams.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select> : <Input id={id} type="date" value={args[p] ?? ""} onChange={(e) => setArgs({ ...args, [p]: e.target.value })} />}</Field>)}
          <Button type="submit" busy={busy === "call"}>Run tool</Button>{out ? <div className="max-h-72 overflow-auto"><Code>{JSON.stringify(out, null, 2)}</Code></div> : <Empty>The raw result appears here.</Empty>}</form>; }}</Load></Panel>
      </div>
      <Panel title="Connect an MCP client" hint="Ask an administrator for the token. It gives read access only." actions={<CopyButton text={cfg} />}><Code>{cfg}</Code></Panel>
    </Page>
  );
}
