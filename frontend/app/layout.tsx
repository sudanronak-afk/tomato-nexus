import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { ToastHost } from "@/lib/ui";
import "./globals.css";

export const metadata: Metadata = { title: { default: "Tomato Nexus", template: "%s · Tomato Nexus" }, description: "One gateway. Multiple models. Zero vendor dependency. Complete control.", icons: "/icon.svg" };
export const viewport: Viewport = { themeColor: [{ media: "(prefers-color-scheme: light)", color: "#f4f6f5" }, { media: "(prefers-color-scheme: dark)", color: "#0d1111" }] };

const theme = `try{var t=localStorage.theme;document.documentElement.dataset.theme=t||(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light")}catch(e){}`;

export default function Root({ children }: { children: ReactNode }) {
  return <html lang="en" suppressHydrationWarning><head><script dangerouslySetInnerHTML={{ __html: theme }} /></head><body><ToastHost>{children}</ToastHost></body></html>;
}
