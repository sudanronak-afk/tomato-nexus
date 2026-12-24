"use client";
import { useEffect } from "react";
export default function Home() {
  useEffect(() => { location.replace("/overview"); }, []);
  return null;
}
