"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { signOut } from "@/lib/auth/actions";

interface Account { enabled: boolean; user: { name: string; email: string } | null }

export function AccountMenu() {
  const pathname = usePathname();
  const [account, setAccount] = useState<Account | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [admin, setAdmin] = useState<string | null>(null);

  // The top bar outlives page changes, so signing in is picked up on the next navigation.
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/session", { cache: "no-store", signal: controller.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: Account | null) => setAccount(value))
      .catch(() => {});
    return () => controller.abort();
  }, [pathname]);

  // Asked once per person, not per page: it reaches the backend, which may be asleep.
  const email = account?.user?.email;
  useEffect(() => {
    if (!email) return;
    const controller = new AbortController();
    fetch("/api/account", { cache: "no-store", signal: controller.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: { is_admin?: boolean } | null) => { if (value?.is_admin === true) setAdmin(email); })
      .catch(() => {});
    return () => controller.abort();
  }, [email]);

  if (!account?.enabled) return null;
  if (!account.user) return <Link href="/sign-in">Sign in</Link>;

  async function leave() {
    setLeaving(true);
    try {
      await signOut();
      setAccount({ enabled: true, user: null });
    } catch {
      // Still signed in; the button can be used again.
    } finally {
      setLeaving(false);
    }
  }
  return <>
    {admin === account.user.email && <Link href="/admin/calls">Call requests</Link>}
    <span className="mission-account" title={account.user.email}>{account.user.name || account.user.email}</span>
    <button type="button" className="mission-outline-button" onClick={leave} disabled={leaving}>Sign out</button>
  </>;
}
