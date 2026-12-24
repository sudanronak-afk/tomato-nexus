"use client";
import { Play, Square } from "lucide-react";
import { useRef, useState } from "react";
import { TraceView } from "@/components/trace";
import { type Any, api, events, useApi } from "@/lib/api";
import { Badge, Button, Code, CopyButton, Empty, Field, Page, Panel, Provider, Select, Simulated, Skeleton, Textarea, Toggle } from "@/lib/ui";

const samples: Record<string, { text: string; schema?: string }> = {
  "Simple question": { text: "Explain a circuit breaker to a new engineer in two sentences." },
  "Personal data": { text: "Write a polite reply to Asha. Her phone is 98765 43210, email asha@example.com and PAN ABCPE1234F." },
  "JSON output": { text: "Extract the dish and the rating from this review: The paneer tikka was excellent, 5 stars.", schema: JSON.stringify({ type: "object", properties: { dish: { type: "string" }, rating: { type: "integer" } }, required: ["dish", "rating"], additionalProperties: false }, null, 2) },
  "Cacheable question": { text: "What is a semantic cache?" },
};
export default function Gateway() {
  const models = useApi("/providers");
  const [text, setText] = useState(samples["Simple question"].text), [schema, setSchema] = useState(""), [model, setModel] = useState("auto"), [chaos, setChaos] = useState(""), [stream, setStream] = useState(true), [noCache, setNoCache] = useState(false);
  const [out, setOut] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false), [head, setHead] = useState<Any>(null), [trace, setTrace] = useState<Any>(null);
  const abort = useRef<AbortController>(null);
  async function send() {
    setBusy(true); setOut(""); setError(""); setHead(null); setTrace(null);
    let id: string | null = null;
    try {
      const json_schema = schema.trim() ? JSON.parse(schema) : null;
      abort.current = new AbortController();
      const r = await fetch("/api/admin/playground", { method: "POST", signal: abort.current.signal, headers: { "Content-Type": "application/json", "X-Requested-With": "nexus" }, body: JSON.stringify({ messages: [{ role: "user", content: text }], model, stream, chaos: chaos || null, no_cache: noCache, json_schema }) });
      const h = r.headers; id = h.get("x-request-id");
      setHead({ provider: h.get("x-tomato-provider"), model: h.get("x-tomato-model"), cache: h.get("x-tomato-cache"), fallback: h.get("x-tomato-fallback") === "true", pii: h.get("x-tomato-pii-redacted"), sim: h.get("x-tomato-simulated-upstream") === "true" });
      if (!r.ok) { const d = await r.json(); setError(d.error?.message ?? d.detail ?? "The request failed."); }
      else if (stream) for await (const e of events(r)) { if (e === "[DONE]") break; const d = JSON.parse(e); if (d.error) setError(d.error.message); else setOut((o) => o + (d.choices[0]?.delta?.content ?? "")); }
      else setOut((await r.json()).choices[0].message.content ?? "");
    } catch (e) { setError(e instanceof SyntaxError ? "The JSON schema is not valid JSON." : (e as Error).name === "AbortError" ? "Stopped." : "The gateway cannot be reached."); }
    setBusy(false);
    // The trace is written by a separate worker, so it can arrive a moment after the reply.
    for (let i = 0; id && i < 12; i++) { try { setTrace(await api(`/traces/${id}`)); return; } catch { await new Promise((ok) => setTimeout(ok, 400)); } }
  }
  const esc = text.replaceAll("'", "'\\''").replaceAll("\n", " ");
  const curl = `curl -N $NEXUS_URL/v1/chat/completions \\\n  -H "Authorization: Bearer $NEXUS_API_KEY" \\\n  -H "Content-Type: application/json" \\\n${chaos ? `  -H "X-Tomato-Chaos: fail-provider=${chaos}" \\\n` : ""}  -d '${JSON.stringify({ model, stream, messages: [{ role: "user", content: "%%" }] }).replace("%%", JSON.stringify(esc).slice(1, -1))}'`;
  return (
    <Page title="Gateway Explorer" lead="Send a real request through the gateway and see exactly how it was handled. Requests use the demo team's budget and the providers' free quota.">
      <div className="grid gap-5 xl:grid-cols-2">
        <Panel title="Request" actions={<div className="flex flex-wrap gap-1.5">{Object.entries(samples).map(([k, v]) => <Button key={k} small variant="ghost" onClick={() => { setText(v.text); setSchema(v.schema ?? ""); }}>{k}</Button>)}</div>}>
          <div className="space-y-4">
            <Field label="Message">{(id) => <Textarea id={id} rows={5} value={text} onChange={(e) => setText(e.target.value)} />}</Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Model" hint="auto follows the team's routing policy">{(id) => <Select id={id} value={model} onChange={(e) => setModel(e.target.value)}><option value="auto">auto</option>{models.data?.models.map((m: Any) => <option key={m.id} value={m.model}>{m.display_name}</option>)}</Select>}</Field>
              <Field label="Chaos test" hint="Fails a provider for this request only">{(id) => <Select id={id} value={chaos} onChange={(e) => setChaos(e.target.value)}><option value="">Off</option><option value="gemini">Fail gemini</option><option value="groq">Fail groq</option></Select>}</Field>
            </div>
            <Field label="JSON schema" hint="Optional. The gateway validates the reply and repairs it once if needed.">{(id) => <Textarea id={id} rows={schema ? 7 : 2} className="font-mono text-xs" value={schema} onChange={(e) => setSchema(e.target.value)} />}</Field>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-3"><span className="flex items-center gap-2 text-sm"><Toggle label="Stream the reply" checked={stream} onChange={setStream} />Stream</span><span className="flex items-center gap-2 text-sm"><Toggle label="Skip the cache" checked={noCache} onChange={setNoCache} />Skip cache</span>
              <div className="ml-auto flex gap-2">{busy && <Button onClick={() => abort.current?.abort()}><Square className="size-3.5" />Stop</Button>}<Button variant="primary" busy={busy} disabled={!text.trim()} onClick={send}>{!busy && <Play className="size-4" />}Send request</Button></div></div>
          </div>
        </Panel>
        <Panel title="Response" actions={head && <div className="flex flex-wrap items-center gap-1.5 text-sm"><Provider name={head.provider} model={head.model} />{head.fallback && <Badge tone="info">fallback used</Badge>}{head.cache !== "bypass" && head.cache && <Badge tone={head.cache === "miss" ? "neutral" : "good"}>cache {head.cache}</Badge>}{head.pii > 0 && <Badge>{head.pii} redacted</Badge>}{head.sim && <Simulated />}</div>}>
          <div aria-live="polite" className="min-h-40">{error && <p role="alert" className="mb-3 rounded-lg bg-bad-wash px-3 py-2 text-sm text-bad">{error}</p>}{out ? <p className="leading-relaxed whitespace-pre-wrap">{out}{busy && <i className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-ink align-text-bottom" />}</p> : busy ? <div className="space-y-2"><Skeleton className="h-4 w-4/5" /><Skeleton className="h-4 w-3/5" /></div> : !error && <Empty>The reply appears here as it streams.</Empty>}</div>
          <div className="mt-5 border-t pt-4"><div className="mb-2 flex items-center justify-between"><h3 className="text-sm font-medium">Same request with your own key</h3><CopyButton text={curl} /></div><Code>{curl}</Code></div>
        </Panel>
      </div>
      {(trace || (head && !busy)) && <Panel title="What the gateway did">{trace ? <TraceView t={trace} /> : <Skeleton className="h-48" />}</Panel>}
    </Page>
  );
}
