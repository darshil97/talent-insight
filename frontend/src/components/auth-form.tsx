"use client";

import Link from "next/link";
import { useActionState } from "react";
import { signIn, signInWithGoogle, signUp, verifyEmail, type AuthState } from "@/lib/auth/actions";
import { authMessage, PASSWORD_MAX, PASSWORD_MIN } from "@/lib/auth/rules";

const start: AuthState = { step: "credentials", email: "", name: "", error: null, notice: null };

function Feedback({ state }: { state: AuthState }) {
  return <>
    {state.error && <p role="alert" className="mission-error">{state.error}</p>}
    {state.notice && <p role="status" className="mission-help">{state.notice}</p>}
  </>;
}

function VerifyForm({ email }: { email: string }) {
  const [state, action, pending] = useActionState<AuthState, FormData>(verifyEmail, { ...start, step: "verify", email });
  return <form action={action} className="mission-auth-form">
    <h2>Check your email</h2>
    <p className="mission-help">Enter the 6-digit code sent to {email}. It expires after 5 minutes. If you already have an account, no code is sent; sign in instead.</p>
    <Feedback state={state} />
    <label>Code<input name="code" inputMode="numeric" autoComplete="one-time-code" maxLength={12} autoFocus /></label>
    <button type="submit" className="mission-button" disabled={pending}>{pending ? "Please wait…" : "Verify email"}</button>
    <button type="submit" name="intent" value="resend" className="mission-outline-button" disabled={pending}>Send a new code</button>
  </form>;
}

/** Google's standard multicolour "G"; its branding rules do not allow recolouring it. */
function GoogleLogo() {
  return <svg viewBox="0 0 48 48" width="20" height="20" aria-hidden="true">
    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
  </svg>;
}

type GoogleError = "google_failed" | "google_cookie";

function GoogleForm({ problem }: { problem?: GoogleError }) {
  const [state, action, pending] = useActionState<AuthState>(signInWithGoogle, { ...start, error: problem ? authMessage({ code: problem }) : null });
  return <form action={action} className="mission-auth-form mission-auth-google">
    <Feedback state={state} />
    <button type="submit" className="mission-google-button" disabled={pending}><GoogleLogo />{pending ? "Please wait…" : "Continue with Google"}</button>
    <p className="mission-help">Or use your email:</p>
  </form>;
}

export function AuthForm({ mode, googleError }: { mode: "sign-in" | "sign-up"; googleError?: GoogleError }) {
  const joining = mode === "sign-up";
  const [state, action, pending] = useActionState(joining ? signUp : signIn, start);
  if (state.step === "verify") return <VerifyForm email={state.email} />;
  return <><GoogleForm problem={googleError} /><form action={action} className="mission-auth-form">
    <Feedback state={state} />
    {joining && <label>Name<input name="name" autoComplete="name" maxLength={80} required defaultValue={state.name} /></label>}
    <label>Email<input name="email" type="email" autoComplete="email" maxLength={254} required defaultValue={state.email} /></label>
    <label>Password<input name="password" type="password" required maxLength={PASSWORD_MAX}
      minLength={joining ? PASSWORD_MIN : undefined} autoComplete={joining ? "new-password" : "current-password"} /></label>
    {joining && <p className="mission-help">At least {PASSWORD_MIN} characters.</p>}
    <button type="submit" className="mission-button" disabled={pending}>{pending ? "Please wait…" : joining ? "Create account" : "Sign in"}</button>
    <p className="mission-help">{joining
      ? <>Already have an account? <Link href="/sign-in">Sign in</Link></>
      : <>New here? <Link href="/sign-up">Create an account</Link></>}</p>
  </form></>;
}
