import type { Metadata } from "next";
import { AdminCalls } from "@/components/admin-calls";

export const metadata: Metadata = { title: "Call requests", robots: { index: false } };

export default function AdminCallsPage() {
  return <>
    <section className="mission-admin-heading">
      <p className="mission-kicker">ADMIN</p>
      <h1>Call requests<span>.</span></h1>
      <p>Only people you approve are called. An AI assistant makes the call and asks first whether it is a good time.</p>
    </section>
    <AdminCalls />
  </>;
}
