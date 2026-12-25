"use server";

import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { authMessage, readCode, readEmail, readName, readPassword } from "@/lib/auth/rules";
import { auth } from "@/lib/auth/server";

/** `email` and `name` refill the form; a password is never returned. */
export interface AuthState { step: "credentials" | "verify"; email: string; name: string; error: string | null; notice: string | null }

const state = (values: Partial<AuthState>): AuthState => ({ step: "credentials", email: "", name: "", error: null, notice: null, ...values });

export async function signUp(_previous: AuthState, form: FormData): Promise<AuthState> {
  const email = readEmail(form);
  const name = readName(form);
  const password = readPassword(form);
  const typed = { email: email ?? "", name: name ?? "" };
  if (!auth) return state({ ...typed, error: authMessage({ code: "not_configured" }) });
  if (!name) return state({ ...typed, error: authMessage({ code: "invalid_name" }) });
  if (!email) return state({ ...typed, error: authMessage({ code: "invalid_email" }) });
  if (!password) return state({ ...typed, error: authMessage({ code: "invalid_password" }) });
  const { error } = await auth.signUp.email({ email, name, password });
  if (error) return state({ ...typed, error: authMessage(error) });
  return state({ step: "verify", email });
}

export async function signIn(_previous: AuthState, form: FormData): Promise<AuthState> {
  const email = readEmail(form);
  const password = form.get("password");
  if (!auth) return state({ email: email ?? "", error: authMessage({ code: "not_configured" }) });
  if (!email) return state({ error: authMessage({ code: "invalid_email" }) });
  if (typeof password !== "string" || !password) return state({ email, error: authMessage({ code: "invalid_credentials" }) });
  const { error } = await auth.signIn.email({ email, password });
  // Neon Auth emails a new code when an unverified account signs in.
  if (error?.code === "email_not_confirmed") return state({ step: "verify", email });
  if (error) return state({ email, error: authMessage(error) });
  redirect("/");
}

/** Sends the browser to Google. Neon Auth refuses return addresses outside its trusted origins. */
export async function signInWithGoogle(): Promise<AuthState> {
  if (!auth) return state({ error: authMessage({ code: "not_configured" }) });
  const origin = (await headers()).get("origin");
  if (!origin) return state({ error: authMessage({ code: "google_failed" }) });
  const back = `${origin}/api/session/google`;
  const { data, error } = await auth.signIn.social({ provider: "google", callbackURL: back, errorCallbackURL: back });
  if (error || !data?.url) return state({ error: authMessage(error ?? { code: "google_failed" }) });
  redirect(data.url);
}

/** Checks the emailed code, or sends another when the form's `intent` is `resend`. */
export async function verifyEmail(previous: AuthState, form: FormData): Promise<AuthState> {
  const verify = { step: "verify", email: previous.email } as const;
  if (!auth) return state({ ...verify, error: authMessage({ code: "not_configured" }) });
  if (form.get("intent") === "resend") {
    const { error } = await auth.emailOtp.sendVerificationOtp({ email: previous.email, type: "email-verification" });
    return state({ ...verify, ...(error ? { error: authMessage(error) } : { notice: "A new code is on its way." }) });
  }
  const otp = readCode(form);
  if (!otp) return state({ ...verify, error: authMessage({ code: "invalid_code" }) });
  const { error } = await auth.emailOtp.verifyEmail({ email: previous.email, otp });
  if (error) return state({ ...verify, error: authMessage(error) });
  redirect("/");
}

export async function signOut(): Promise<void> {
  await auth?.signOut();
}
