"use client";
import { Check, RotateCcw, SendHorizontal, Wrench } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { TraceDialog } from "@/components/trace";
import { type Any, api, events, inr, useApi } from "@/lib/api";
import { Badge, Button, cx, Empty, Input, Page, Panel, Provider, Select, Simulated, useAction } from "@/lib/ui";

type Item = { kind: "user" | "text" | "error"; text: string } | { kind: "tool"; name: string; args: Any; result: Any } | { kind: "call"; c: Any } | { kind: "confirm"; c: Any; state?: string };
const say: Record<string, string> = { "ORD-1002": "I want a refund for order ORD-1002.", "ORD-1003": "My dinner set from ORD-1003 arrived broken. I want my money back.", "ORD-1005": "I am returning two towels from ORD-1005. How much will I get?", "ORD-1006": "The watch in ORD-1006 was already scratched when it came. Refund me.", "ORD-2001": "Refund ORD-2001 to my account now.", "ORD-9999": "Please refund ORD-9999." };
export default function Agent() {
  const sc = useApi<Any[]>("/api/agent/scenarios"), { run } = useAction();
  const [sid, setSid] = useState(""), [items, setItems] = useState<Item[]>([]), [text, setText] = useState(""), [busy, setBusy] = useState(false), [chaos, setChaos] = useState(""), [trace, setTrace] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [items]);
  async function stream(path: string, body: Any) {
    setBusy(true);
    const add = (x: Item) => setItems((l) => [...l, x]);
    try {
      const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) add({ kind: "error", text: (await r.json()).detail });
      else for await (const raw of events(r)) {
        const e = JSON.parse(raw);
        if (e.type === "text") setItems((l) => { const last = l.at(-1); return last?.kind === "text" ? [...l.slice(0, -1), { ...last, text: last.text + e.text }] : [...l, { kind: "text", text: e.text }]; });
        else if (e.type === "tool") add({ kind: "tool", name: e.name, args: e.arguments, result: e.result });
        else if (e.type === "call") add({ kind: "call", c: e });
        else if (e.type === "confirmation") add({ kind: "confirm", c: e });
        else if (e.type === "error") add({ kind: "error", text: e.message });
      }
    } catch { add({ kind: "error", text: "The connection was lost. Try again." }); }
    setBusy(false);
  }
  async function send(msg: string, fresh = false) {
    if (!msg.trim() || busy) return;
    let id = fresh ? "" : sid;
    if (!id) { const s = await run("s", () => api("/api/agent/sessions", { method: "POST" })); if (!s) return; id = s.id; setSid(id); }
    setItems((l) => [...(fresh ? [] : l), { kind: "user", text: msg }]); setText("");
    await stream(`/api/agent/sessions/${id}/messages`, { content: msg, chaos: chaos || null });
  }
  async function confirm(i: number, c: Any, accept: boolean) {
    setItems((l) => l.map((x, j) => (j === i ? { ...x, state: accept ? "confirmed" : "declined" } as Item : x)));
    await stream(`/api/agent/sessions/${sid}/confirm`, { confirmation_id: c.id, token: c.token, accept });
  }
  const steps = items.filter((x) => x.kind === "tool" || x.kind === "call"), shown = items.map((x, i) => [x, i] as const).filter(([x]) => x.kind !== "tool" && x.kind !== "call");
  // The receipt comes from the refund record, not from the model's wording.
  const receipt = (i: number) => { const t = items.slice(i).find((y) => y.kind === "tool" && y.result.refund_id); return t?.kind === "tool" ? `. Refund ${t.result.refund_id} initiated` : ""; };
  return (
    <Page title="Refund Agent" lead="A working application built on the gateway. The model talks and calls tools. Code checks every rule, and only your click can start a refund. Orders are sample data and no money moves." actions={<><label className="flex items-center gap-2 text-sm text-muted">Fail a provider<Select className="w-auto" value={chaos} onChange={(e) => setChaos(e.target.value)}><option value="">none</option><option value="gemini">gemini</option><option value="groq">groq</option></Select></label><Button onClick={() => { setItems([]); setSid(""); }} disabled={busy || !items.length}><RotateCcw className="size-4" />New conversation</Button></>}>
      <div className="grid gap-5 lg:grid-cols-[230px_1fr] 2xl:grid-cols-[240px_1fr_360px]">
        <div><h2 className="mb-2 text-sm font-medium">Try a scenario</h2><ul className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-1">{sc.data?.map((s) => <li key={s.id}><button type="button" disabled={busy} onClick={() => send(say[s.id] ?? `Hi, I want a refund for order ${s.id}.`, true)} className="w-full rounded-lg border bg-panel px-3 py-2 text-left transition hover:border-line-strong hover:bg-sunken disabled:opacity-50"><span className="block text-sm font-medium">{s.scenario}</span><span className="text-xs text-faint">{s.id}{s.product && `, ${s.product}`}</span></button></li>)}</ul>{sc.error && <p className="text-sm text-bad">{sc.error}</p>}</div>
        <div className="min-w-0 space-y-5 2xl:contents">
        <section aria-label="Conversation" className="flex h-[38rem] min-w-0 flex-col rounded-xl border bg-panel">
          <div className="flex-1 space-y-4 overflow-y-auto p-5" aria-live="polite">
            {!items.length && <Empty>You are signed in as sample customer CUST-1. Pick a scenario, or ask about an order in English or Hindi.</Empty>}
            {shown.map(([x, i]) => x.kind === "user" ? <p key={i} className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-action px-4 py-2.5 whitespace-pre-wrap text-action-ink">{x.text}</p> : x.kind === "text" ? <p key={i} className="max-w-[90%] leading-relaxed whitespace-pre-wrap">{x.text}</p> : x.kind === "error" ? <p key={i} role="alert" className="rounded-lg bg-bad-wash px-3 py-2 text-sm text-bad">{x.text}</p>
              : x.kind === "confirm" && <div key={i} className="max-w-md rounded-xl border border-line-strong p-4"><p className="font-semibold">Refund {inr(x.c.amount_inr)} for {x.c.product}?</p><p className="mt-0.5 text-sm text-muted">Order {x.c.order_id}. This request expires in 15 minutes.</p>{x.state ? <Badge tone={x.state === "confirmed" ? "good" : "neutral"}>You {x.state} this{receipt(i)}</Badge> : <div className="mt-3 flex gap-2"><Button variant="primary" disabled={busy} onClick={() => confirm(i, x.c, true)}><Check className="size-4" />Confirm refund</Button><Button disabled={busy} onClick={() => confirm(i, x.c, false)}>Not now</Button></div>}</div>)}
            {busy && <p className="flex items-center gap-1.5 text-sm text-faint"><i className="size-1.5 animate-pulse rounded-full bg-current" />Working</p>}<div ref={end} />
          </div>
          <form className="flex gap-2 border-t p-3" onSubmit={(e) => { e.preventDefault(); send(text); }}><Input aria-label="Message" placeholder="Write a message" value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} /><Button type="submit" variant="primary" aria-label="Send" disabled={busy || !text.trim()}><SendHorizontal className="size-4" /></Button></form>
        </section>
        <Panel title="Execution" hint="Every model call and tool result" className="self-start">{!steps.length ? <p className="text-sm text-muted">Steps appear here while the agent works.</p> : <ol className="max-h-[32rem] space-y-3 overflow-y-auto text-sm">{steps.map((x, i) => x.kind === "call" ? <li key={i} className="flex flex-wrap items-center gap-1.5"><Provider name={x.c.provider} model={x.c.model} />{x.c.chaos && <Badge tone="brand">chaos</Badge>}{x.c.fallback && <Badge tone="info">fallback</Badge>}{x.c.pii > 0 && <Badge>{x.c.pii} redacted</Badge>}{x.c.simulated && <Simulated />}<button type="button" className="ml-auto text-xs text-info hover:underline" onClick={() => setTrace(x.c.request_id)}>Trace</button></li>
          : x.kind === "tool" && <li key={i}><details className="rounded-lg border"><summary className="flex items-center gap-2 px-2.5 py-1.5"><Wrench className="size-3.5 shrink-0 text-faint" /><span className="truncate font-mono text-xs">{x.name}</span><span className={cx("ml-auto text-xs", x.result.error || x.result.eligible === false ? "text-warn" : "text-good")}>{(x.result.reason ?? x.result.error ?? x.result.status ?? "ok").replaceAll("_", " ")}</span></summary><pre className="overflow-x-auto border-t bg-sunken p-2.5 font-mono text-[0.72rem] whitespace-pre-wrap">{JSON.stringify({ arguments: x.args, result: x.result }, null, 2)}</pre></details></li>)}</ol>}</Panel>
        </div>
      </div>
      {trace && <TraceDialog id={trace} onClose={() => setTrace("")} />}
    </Page>
  );
}
