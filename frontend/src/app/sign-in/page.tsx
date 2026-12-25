import type { Metadata } from "next";
import { AuthForm } from "@/components/auth-form";

export const metadata: Metadata = { title: "Sign in" };

export default async function SignInPage({ searchParams }: PageProps<"/sign-in">) {
  const { google } = await searchParams;
  return <section className="mission-auth">
    <p className="mission-kicker">ACCOUNT</p>
    <h1>Sign in<span>.</span></h1>
    <p>The demo jobs, candidates and assessments stay open without an account.</p>
    <AuthForm mode="sign-in" googleError={google === "failed" ? "google_failed" : google === "cookie" ? "google_cookie" : undefined} />
  </section>;
}
