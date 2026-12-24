"use client";
import { AlertTriangle, Check, CircleAlert, Copy, Inbox, Loader2, RotateCw, X } from "lucide-react";
import { type ButtonHTMLAttributes, createContext, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { ApiError } from "./api";

export const cx = (...a: (string | false | null | undefined)[]) => a.filter(Boolean).join(" ");

type Tone = "neutral" | "good" | "warn" | "bad" | "info" | "brand";
const tones: Record<Tone, string> = {
  neutral: "bg-sunken text-muted", good: "bg-good-wash text-good", warn: "bg-warn-wash text-warn", bad: "bg-bad-wash text-bad", info: "bg-info-wash text-info", brand: "bg-brand-wash text-brand",
};

export function Badge({ tone = "neutral", children, dot }: { tone?: Tone; children: ReactNode; dot?: boolean }) {
  return <span className={cx("inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs font-medium whitespace-nowrap", tones[tone])}>{dot && <i className="size-1.5 rounded-full bg-current" />}{children}</span>;
}

export function Simulated() {
  return <span className="inline-flex" title="This provider address is not the vendor's own server. The reply came from a local test server."><Badge tone="warn">Simulated</Badge></span>;
}

export function Provider({ name, model }: { name?: string | null; model?: string | null }) {
  if (!name) return <span className="text-faint">none</span>;
  return <span className="inline-flex min-w-0 items-center gap-1.5"><i className={cx("size-2 shrink-0 rounded-[3px]", name === "gemini" ? "bg-gemini" : name === "groq" ? "bg-groq" : "bg-faint")} /><span className="truncate">{model ?? name}</span></span>;
}

export function Page({ title, lead, actions, children }: { title: string; lead: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="mx-auto max-w-[1360px] animate-in px-4 py-6 sm:px-8">
      <header className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="max-w-2xl"><h1 className="text-[1.65rem] leading-tight font-semibold tracking-[-0.02em]">{title}</h1><p className="mt-1 text-muted">{lead}</p></div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      <div className="space-y-5">{children}</div>
    </div>
  );
}

export function Panel({ title, hint, actions, children, pad = true, className }: { title?: ReactNode; hint?: ReactNode; actions?: ReactNode; children: ReactNode; pad?: boolean; className?: string }) {
  return (
    <section className={cx("min-w-0 rounded-xl border bg-panel", className)}>
      {title && <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4 pb-3"><div className="min-w-0"><h2 className="font-semibold tracking-[-0.01em]">{title}</h2>{hint && <p className="text-sm text-muted">{hint}</p>}</div>{actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}</div>}
      <div className={pad ? cx("px-5 pb-5", !title && "pt-5") : ""}>{children}</div>
    </section>
  );
}

/** One row of headline numbers separated by hairlines, not a wall of cards. */
export function Stats({ items }: { items: { label: string; value: ReactNode; note?: ReactNode; tone?: "bad" | "good" }[] }) {
  return (
    <dl className={cx("grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-line [&>:last-child:nth-child(odd)]:max-md:col-span-2", items.length === 8 ? "md:grid-cols-4" : items.length === 6 ? "md:grid-cols-3 2xl:grid-cols-6" : "md:grid-cols-5")}>
      {items.map((x) => (
        <div key={x.label} className="bg-panel px-5 py-4">
          <dt className="text-sm text-muted">{x.label}</dt>
          <dd className={cx("num mt-1 text-2xl font-semibold tracking-[-0.02em]", x.tone === "bad" && "text-bad", x.tone === "good" && "text-good")}>{x.value}</dd>
          {x.note && <dd className="mt-0.5 text-xs text-faint">{x.note}</dd>}
        </div>
      ))}
    </dl>
  );
}

const variants = { primary: "bg-action text-action-ink hover:opacity-90", secondary: "border bg-panel hover:bg-sunken", ghost: "text-muted hover:bg-sunken hover:text-ink", danger: "border border-bad/40 text-bad hover:bg-bad-wash" };
export function Button({ variant = "secondary", busy, small, className, children, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof variants; busy?: boolean; small?: boolean }) {
  return (
    <button type="button" {...p} disabled={p.disabled || busy} className={cx("inline-flex items-center justify-center gap-1.5 rounded-lg font-medium whitespace-nowrap transition active:translate-y-px disabled:pointer-events-none disabled:opacity-45", small ? "h-8 px-2.5 text-sm" : "h-9 px-3.5", variants[variant], className)}>
      {busy && <Loader2 className="size-4 animate-spin" />}{children}
    </button>
  );
}

const width = (c?: string) => (c?.includes("w-auto") ? "" : "w-full");
const control = "rounded-lg border border-line-strong bg-panel px-3 text-ink placeholder:text-faint disabled:opacity-50";
export function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return <div className="min-w-0"><label htmlFor={id} className="mb-1 block text-sm font-medium">{label}</label>{children(id)}{hint && <p className="mt-1 text-xs text-faint">{hint}</p>}</div>;
}
export const Input = (p: InputHTMLAttributes<HTMLInputElement>) => <input {...p} className={cx(control, width(p.className), "h-9", p.className)} />;
export const Select = (p: SelectHTMLAttributes<HTMLSelectElement>) => <select {...p} className={cx(control, width(p.className), "h-9 pr-8", p.className)} />;
export const Textarea = (p: TextareaHTMLAttributes<HTMLTextAreaElement>) => <textarea {...p} className={cx(control, "w-full py-2 leading-relaxed", p.className)} />;
export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)} className={cx("relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-45", checked ? "bg-good" : "bg-line-strong")}>
      <i className={cx("absolute top-0.5 left-0.5 size-4 rounded-full bg-white shadow-sm transition-transform", checked && "translate-x-4")} />
    </button>
  );
}
export function Segmented<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex max-w-full overflow-x-auto rounded-lg border bg-sunken p-0.5">
      {options.map((o) => <button key={o.value} type="button" role="radio" aria-checked={value === o.value} onClick={() => onChange(o.value)} className={cx("h-7 rounded-md px-2.5 text-sm whitespace-nowrap transition", value === o.value ? "bg-raised font-medium shadow-sm" : "text-muted hover:text-ink")}>{o.label}</button>)}
    </div>
  );
}

export interface Col<T> { head: string; cell: (r: T) => ReactNode; right?: boolean; className?: string }
export function Table<T>({ rows, cols, rowKey, onRow, empty, label }: { rows: T[]; cols: Col<T>[]; rowKey: (r: T) => string; onRow?: (r: T) => void; empty: ReactNode; label: string }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full text-sm">
        <thead><tr className="border-b text-left text-xs text-faint">{cols.map((c) => <th key={c.head} scope="col" className={cx("px-3 py-2 font-medium whitespace-nowrap first:pl-5 last:pr-5", c.right && "text-right")}>{c.head}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={rowKey(r)} onClick={onRow && (() => onRow(r))} onKeyDown={onRow && ((e) => e.key === "Enter" && e.target === e.currentTarget && onRow(r))} tabIndex={onRow ? 0 : undefined} className={cx("border-b last:border-0", onRow && "cursor-pointer hover:bg-sunken")}>
              {cols.map((c) => <td key={c.head} className={cx("px-3 py-2.5 first:pl-5 last:pr-5", c.right && "num text-right whitespace-nowrap", c.className)}>{c.cell(r)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex flex-col items-center gap-2 px-6 py-10 text-center text-sm text-muted"><Inbox className="size-5 text-faint" /><div className="max-w-md">{children}</div></div>;
}
export const Skeleton = ({ className }: { className?: string }) => <div className={cx("animate-pulse rounded-lg bg-line", className)} />;

/** Renders loading, error or content. A refresh failure keeps the old data on screen and says so. */
export function Load<T>({ q, children, height = "h-64" }: { q: { data?: T; error?: string; reload: () => void }; children: (d: T) => ReactNode; height?: string }) {
  if (q.data === undefined) return q.error ? <div role="alert" className="flex flex-col items-center gap-3 rounded-xl border bg-panel px-6 py-12 text-center"><CircleAlert className="size-5 text-bad" /><p>{q.error}</p><Button onClick={q.reload}><RotateCw className="size-4" />Try again</Button></div> : <Skeleton className={height} />;
  return <>{q.error && <p role="alert" className="flex items-center gap-2 rounded-lg bg-warn-wash px-3 py-2 text-sm text-warn"><AlertTriangle className="size-4" />Could not refresh. Showing the last data received.</p>}{children(q.data)}</>;
}

/** Native dialog: focus trap, Escape and inert background come from the browser. */
export function Dialog({ title, onClose, children, side }: { title: ReactNode; onClose: () => void; children: ReactNode; side?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current!; if (!d.open) d.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} onClick={(e) => e.target === ref.current && ref.current?.close()} className={cx("bg-panel text-ink backdrop:bg-black/45", side ? "m-0 ml-auto h-dvh max-h-dvh w-full max-w-3xl animate-slide border-l" : "m-auto w-[calc(100%-2rem)] max-w-lg animate-in rounded-xl border")}>
      <div className="flex min-h-full flex-col">
        <div className="sticky top-0 z-10 flex items-center justify-between gap-4 border-b bg-panel px-5 py-3"><h2 className="min-w-0 font-semibold">{title}</h2><Button variant="ghost" small aria-label="Close" onClick={() => ref.current?.close()}><X className="size-4" /></Button></div>
        <div className="flex-1 p-5">{children}</div>
      </div>
    </dialog>
  );
}

export function CopyButton({ text }: { text: string }) {
  const [ok, set] = useState(false);
  return <Button small aria-label="Copy" onClick={async () => { await navigator.clipboard.writeText(text); set(true); setTimeout(() => set(false), 1500); }}>{ok ? <Check className="size-4 text-good" /> : <Copy className="size-4" />}{ok ? "Copied" : "Copy"}</Button>;
}
export const Code = ({ children }: { children: ReactNode }) => <pre className="overflow-x-auto rounded-lg border bg-sunken p-3 font-mono text-[0.8rem] leading-relaxed break-words whitespace-pre-wrap">{children}</pre>;

const Toasts = createContext<(m: string, bad?: boolean) => void>(() => {});
export function ToastHost({ children }: { children: ReactNode }) {
  const [list, set] = useState<{ id: number; m: string; bad?: boolean }[]>([]);
  const push = useCallback((m: string, bad?: boolean) => { const id = Date.now() + Math.random(); set((l) => [...l.slice(-2), { id, m, bad }]); setTimeout(() => set((l) => l.filter((x) => x.id !== id)), bad ? 7000 : 3500); }, []);
  return <Toasts value={push}>{children}<div aria-live="polite" className="fixed right-4 bottom-4 z-50 space-y-2">{list.map((t) => <div key={t.id} className="flex max-w-sm animate-in items-start gap-2 rounded-lg border bg-raised px-3.5 py-2.5 text-sm shadow-lg">{t.bad ? <CircleAlert className="mt-0.5 size-4 shrink-0 text-bad" /> : <Check className="mt-0.5 size-4 shrink-0 text-good" />}{t.m}</div>)}</div></Toasts>;
}

/** Runs a mutation, reports the result and tracks which action is busy. */
export function useAction() {
  const toast = useContext(Toasts);
  const [busy, set] = useState<string | null>(null);
  const run = useCallback(async <T,>(name: string, fn: () => Promise<T>, done?: string): Promise<T | undefined> => {
    set(name);
    try { const r = await fn(); if (done) toast(done); return r; } catch (e) { toast(e instanceof ApiError ? e.message : "Something went wrong.", true); } finally { set(null); }
  }, [toast]);
  return { busy, run };
}

export const health = (s: string) => (s === "healthy" ? "good" : s === "down" ? "bad" : s === "no credential" || s === "disabled" ? "neutral" : "warn") as Tone;
