"use client";
import { ArrowRight } from "lucide-react";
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
          <p className="mt-5 max-w-md text-[#a0acaa]">Every team calls one OpenAI-compatible endpoint. Nexus picks the model, survives provider outages, removes personal data and accounts for every rupee.</p>
        </div>
        <ol className="flex flex-wrap items-center gap-3 font-mono text-xs text-[#a0acaa]">{stages.map((s, i) => <li key={s} className="flex items-center gap-3">{i > 0 && <ArrowRight className="size-3.5 text-[#ff6a4d]" />}{s}</li>)}</ol>
      </section>
      <section className="flex items-center justify-center p-8">
        <div className="w-full max-w-sm">
          <h2 className="text-xl font-semibold tracking-[-0.01em]">Explore the live console</h2>
          <p className="mt-1 text-muted">The demo is read-only. You can send requests and try the refund agent, but not change settings.</p>
          <Button variant="primary" className="mt-4 w-full" busy={busy === "demo"} onClick={() => go("demo", "/demo")}>Open the demo<ArrowRight className="size-4" /></Button>
          <div className="my-7 border-t" />
          <h2 className="font-semibold">Administrator sign-in</h2>
          <form className="mt-3 space-y-3" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); go("login", "/login", { email: f.get("email"), password: f.get("password") }); }}>
            <Field label="Email">{(id) => <Input id={id} name="email" type="email" autoComplete="username" required />}</Field>
            <Field label="Password">{(id) => <Input id={id} name="password" type="password" autoComplete="current-password" required />}</Field>
            {error && <p role="alert" className="text-sm text-bad">{error}</p>}
            <Button type="submit" className="w-full" busy={busy === "login"}>Sign in</Button>
          </form>
        </div>
      </section>
    </main>
  );
}
