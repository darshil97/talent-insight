import type { Metadata } from "next";
import { AuthForm } from "@/components/auth-form";

export const metadata: Metadata = { title: "Create an account" };

export default function SignUpPage() {
  return <section className="mission-auth">
    <p className="mission-kicker">ACCOUNT</p>
    <h1>Create an account<span>.</span></h1>
    <p>The demo jobs, candidates and assessments stay open without an account.</p>
    <AuthForm mode="sign-up" />
  </section>;
}
