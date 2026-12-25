"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { cancelCall, getMyCall, requestCall } from "@/lib/calls/actions";
import { callMessage, indiaTime, isOpen, outcomeText, readPhone, type CallResult, type MyCall, type MyCallRequest } from "@/lib/calls/contracts";
import type { ScreeningCandidate } from "@/lib/screenings";

type View = { state: "loading" | "off" | "signed_out" } | { state: "failed"; code: string } | { state: "ready"; mine: MyCall };

/** Whether accounts are on and someone is signed in; the backend is only asked once that is known. */
async function load(): Promise<View> {
  const session = await fetch("/api/session", { cache: "no-store" }).then((response) => response.json()) as { enabled?: boolean; user?: unknown };
  if (!session.enabled) return { state: "off" };
  if (!session.user) return { state: "signed_out" };
  const result = await getMyCall();
  if (result.ok) return { state: "ready", mine: result.data };
  return result.code === "authentication_required" ? { state: "signed_out" } : { state: "failed", code: result.code };
}

/** What the person sees for an open request: a heading and the next step. */
function progress(request: MyCallRequest): [string, string] {
  if (request.status === "calling") return ["We are calling you now.", "Please answer your phone."];
  if (request.status === "approved" && request.outcome === "callback" && request.call_at) return [`We'll call you back on ${indiaTime(request.call_at)}.`, "That is the time you agreed on the call."];
  if (request.status === "approved") return ["Your request is approved. You'll get a call back soon.", request.call_at ? `We call between 9 am and 9 pm India time. Planned: ${indiaTime(request.call_at)}.` : "Keep your phone nearby and answer when we call."];
  if (request.outcome) return ["We'll try to reach you again.", `Last call: ${outcomeText(request.outcome).toLowerCase() || "not finished"}. We review the request before calling again.`];
  return ["Request received. You'll get a call back soon.", "We review each request first, then call you."];
}

/** Why the last request ended, before a new one can be made. */
const ended = (request: MyCallRequest | null): string => {
  if (request?.status === "denied") return `Your last request, for ${request.job_title}, was not approved. `;
  if (request?.status === "completed") return `Your call about ${request.job_title} is finished. A recruiter reviews it. `;
  if (request?.status === "failed") return `We could not reach you about ${request.job_title}. `;
  return "";
};

/** Asks for a phone call instead of a browser screening. An admin approves each request before any call. */
export function CallRequest({ jobId, jobTitle, candidate }: { jobId: string; jobTitle: string; candidate: ScreeningCandidate }) {
  const [view, setView] = useState<View>({ state: "loading" });
  const [open, setOpen] = useState(false);
  const [phone, setPhone] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(() => {
    load().then(setView, () => setView({ state: "failed", code: "service_unavailable" }));
  }, []);
  useEffect(refresh, [refresh]);

  // Sign-in opens in another tab, so an uploaded resume on this page is not lost.
  const signedOut = view.state === "signed_out";
  useEffect(() => {
    if (!signedOut) return;
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [signedOut, refresh]);

  async function run(action: () => Promise<CallResult<MyCall>>) {
    setBusy(true);
    setError("");
    try {
      const result = await action();
      if (result.ok) {
        setView({ state: "ready", mine: result.data });
        setOpen(false);
        setPhone("");
        setConsent(false);
      } else {
        setError(callMessage(result.code));
        if (result.code === "conflict" || result.code === "authentication_required") refresh();
      }
    } catch {
      setError(callMessage("service_unavailable"));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent, mine: MyCall) {
    event.preventDefault();
    const number = readPhone(phone);
    if (!number) { setError(callMessage("validation_error")); return; }
    void run(() => requestCall({ job_id: jobId, candidate, phone: number, consent: true, notice_version: mine.notice_version }));
  }

  if (view.state === "off" || view.state === "loading") return null;
  const mine = view.state === "ready" ? view.mine : null;
  const request = mine?.request ?? null;
  const active = isOpen(request) ? request : null;
  return <section aria-labelledby="call-request-heading" className="mission-call">
    <h3 id="call-request-heading">Prefer a phone call?</h3>
    {view.state === "signed_out" && <p className="mission-help"><a href="/sign-in" target="_blank" rel="noopener">Sign in</a> to request a call. It opens in a new tab, so this page keeps your place.</p>}
    {view.state === "failed" && <div className="mission-screening-controls"><p role="alert" className="mission-error">{callMessage(view.code)}</p><button type="button" className="mission-outline-button" onClick={refresh}>Try again</button></div>}
    {active && <div role="status" className="mission-call-status">
      <strong>{progress(active)[0]}</strong>
      <p>{progress(active)[1]} Role: {active.job_title}. Number ending in {active.phone_ending}.</p>
      <button type="button" className="mission-outline-button" disabled={busy} onClick={() => void run(cancelCall)}>{busy ? "Please wait…" : "Cancel request"}</button>
    </div>}
    {mine && !active && !open && <div className="mission-screening-controls">
      <p className="mission-help">{ended(request)}Request a call from the AI interviewer about {jobTitle}.</p>
      <button type="button" className="mission-outline-button" onClick={() => setOpen(true)}>Request a call</button>
    </div>}
    {mine && !active && open && <form className="mission-screening-consent" onSubmit={(event) => submit(event, mine)}>
      <p className="mission-screening-notice">{mine.notice_text}</p>
      <label className="mission-call-phone">Your Indian mobile number<input type="tel" autoComplete="tel" placeholder="+91 98765 43210" required maxLength={32} value={phone} onChange={(event) => setPhone(event.target.value)} /></label>
      <label className="mission-choice"><input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />This is my own number. I agree to an AI phone call and to this information being stored as described above.</label>
      <div className="mission-screening-controls">
        <button type="submit" className="mission-button" disabled={busy || !consent || !phone.trim()}>{busy ? "Sending…" : "Request call"}</button>
        <button type="button" className="mission-outline-button" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>Not now</button>
      </div>
    </form>}
    {error && <p role="alert" className="mission-error">{error}</p>}
  </section>;
}
