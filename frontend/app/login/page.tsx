"use client";
import { ArrowRight, ChevronDown } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import { Button, Field, Input } from "@/lib/ui";

const stages = ["Your application", "Tomato Nexus", "Any model"];
export default function Login() {
  const [busy, setBusy] = useState(""), [error, setError] = useState("");
  const go = async (what: string, path: string, body?: unknown) => {
    setBusy(what); setError("");
    try { await api(path, { method: "POST", body }); location.href = "/overview"; } catch (e) { setError((e as Error).message); setBusy(""); }
  };
  return (
    <main className="grid min-h-dvh lg:grid-cols-[1.15fr_1fr]">
      <section className="relative flex flex-col justify-between gap-12 overflow-hidden bg-[#141a19] p-8 text-[#e9eeec] sm:p-12">
        <div className="flex items-center gap-3 font-semibold tracking-wide"><img src="/icon.svg" alt="" className="size-8" />TOMATO NEXUS</div>
        <div>
          <h1 className="max-w-xl text-4xl leading-[1.08] font-semibold tracking-[-0.03em] text-balance sm:text-5xl">One gateway. Multiple models. Zero vendor dependency. Complete control.</h1>
          <p className="mt-5 max-w-md text-[#a0acaa]">Teams send their AI requests to one place. Tomato Nexus picks the model, switches when a provider fails, hides personal data and tracks every rupee spent.</p>
        </div>
        <ol className="flex flex-wrap items-center gap-3 font-mono text-xs text-[#a0acaa]">{stages.map((s, i) => <li key={s} className="flex items-center gap-3">{i > 0 && <ArrowRight className="size-3.5 text-[#ff6a4d]" />}{s}</li>)}</ol>
      </section>
      <section className="flex items-center justify-center p-8">
        <div className="w-full max-w-sm">
          <h2 className="text-xl font-semibold tracking-[-0.01em]">Try the live demo</h2>
          <p className="mt-1 text-muted">No email or password needed. You can send requests, try the refund agent and view every page. Settings are read-only.</p>
          <Button variant="primary" className="mt-4 w-full" busy={busy === "demo"} onClick={() => go("demo", "/demo")}>Open the demo<ArrowRight className="size-4" /></Button>
          {error && <p role="alert" className="mt-3 text-sm text-bad">{error}</p>}
          <details className="group mt-7 border-t pt-4">
            <summary className="flex cursor-pointer list-none items-center justify-between rounded-lg py-1 text-sm text-muted hover:text-ink [&::-webkit-details-marker]:hidden">Administrator login (project owner only)<ChevronDown className="size-4 transition-transform group-open:rotate-180" /></summary>
            <form className="space-y-3 pt-3" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); go("login", "/login", { email: f.get("email"), password: f.get("password") }); }}>
              <Field label="Email">{(id) => <Input id={id} name="email" type="email" autoComplete="username" required />}</Field>
              <Field label="Password">{(id) => <Input id={id} name="password" type="password" autoComplete="current-password" required />}</Field>
              <Button type="submit" className="w-full" busy={busy === "login"}>Sign in</Button>
            </form>
          </details>
        </div>
      </section>
    </main>
  );
}
