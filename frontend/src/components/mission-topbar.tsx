"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { AccountMenu } from "@/components/account-menu";

export function MissionTopbar() {
  const pathname = usePathname();
  const section = pathname === "/" ? "OVERVIEW" : pathname === "/jobs" ? "JOBS" : pathname === "/guide" ? "HOW IT WORKS" : pathname === "/admin/calls" ? "ADMIN" : pathname === "/sign-in" || pathname === "/sign-up" ? "ACCOUNT" : pathname.endsWith("/candidates") ? "CANDIDATES" : pathname.includes("/candidates/") ? "CANDIDATE PROFILE" : "JOB DETAILS";
  return <header className="mission-topbar">
    <p>TALENT INSIGHT <span>/</span> {section}</p>
    <div className="mission-topbar-actions"><Link href="/guide">How it works ↗</Link><AccountMenu /></div>
  </header>;
}
