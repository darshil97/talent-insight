"use client";

import Link from "next/link";
import { ScreeningReportView } from "@/components/screening-report";
import { useCallback, useEffect, useState } from "react";
import { decideCallRequest, getCallReport, listCallRequests } from "@/lib/calls/actions";
import { callMessage, indiaTime, outcomeText, type AdminCallRequest, type AdminCalls as Calls, type CallStatus } from "@/lib/calls/contracts";
import type { ScreeningReport } from "@/lib/screenings";

type View = { state: "loading" } | { state: "failed"; code: string } | { state: "ready"; calls: Calls };
const labels: Record<CallStatus, string> = { requested: "Waiting", approved: "Approved", calling: "Calling now", completed: "Call finished", failed: "Not reached", declined: "Do not call", denied: "Denied", cancelled: "Cancelled by requester" };
const REFRESH_MS = 10_000;
const when = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export function AdminCalls() {
  const [view, setView] = useState<View>({ state: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [report, setReport] = useState<{ name: string; report: ScreeningReport } | null>(null);

  const refresh = useCallback(() => {
    listCallRequests().then(
      (result) => setView(result.ok ? { state: "ready", calls: result.data } : { state: "failed", code: result.code }),
      () => setView({ state: "failed", code: "service_unavailable" }),
    );
  }, []);
  useEffect(refresh, [refresh]);

  async function decide(row: AdminCallRequest, decision: "approve" | "deny") {
    setBusy(row.id);
    setError("");
    try {
      const result = await decideCallRequest(row.id, decision);
      if (!result.ok) setError(callMessage(result.code));
    } catch {
      setError(callMessage("service_unavailable"));
    }
    refresh();
    setBusy(null);
  }

  // The list changes by itself while a call is due or in progress.
  const live = view.state === "ready" && view.calls.requests.some((row) => row.status === "calling" || (row.status === "approved" && row.call_at !== null && Date.parse(row.call_at) <= Date.parse(row.decided_at ?? row.call_at) + 60_000));
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [live, refresh]);

  async function openReport(row: AdminCallRequest) {
    setBusy(row.id);
    setError("");
    setReport(null);
    try {
      const result = await getCallReport(row.id);
      if (result.ok) setReport({ name: row.name, report: result.data });
      else setError(callMessage(result.code));
    } catch {
      setError(callMessage("report_timeout"));
    }
    setBusy(null);
  }

  if (view.state === "loading") return <p role="status" className="mission-help">Loading call requests…</p>;
  if (view.state === "failed") return <div className="mission-screening-controls">
    <p role="alert" className="mission-error">{view.code === "forbidden" ? "This page is only for the admin account." : callMessage(view.code)}</p>
    {view.code === "authentication_required" ? <Link className="mission-outline-button" href="/sign-in">Sign in</Link> : view.code !== "forbidden" && <button type="button" className="mission-outline-button" onClick={refresh}>Try again</button>}
  </div>;

  const { requests: rows, calling } = view.calls;
  const waiting = rows.filter((row) => row.status === "requested").length;
  return <>
    <p className="mission-help">{calling ? "Approving a request calls the person straight away, between 9 am and 9 pm India time." : "Phone calling is not set up on this server. Approving only records your decision."}</p>
    {error && <p role="alert" className="mission-error">{error}</p>}
    <div className="mission-table-panel">
      <div className="mission-table-bar"><div><strong>Call requests</strong><small>{waiting} waiting</small></div><button type="button" className="mission-outline-button" disabled={busy !== null} onClick={() => { setError(""); refresh(); }}>Refresh</button></div>
      <div className="mission-table-scroll"><table className="mission-table mission-call-table"><thead><tr><th scope="col">Person</th><th scope="col">Role</th><th scope="col">Requested</th><th scope="col">Status</th><th scope="col">Decision</th></tr></thead><tbody>
        {rows.map((row) => <tr key={row.id}>
          <td><strong>{row.name}</strong><small className="mission-stated">{row.email}</small>{row.phone}</td>
          <td>{row.job_title}<small className="mission-stated">{row.candidate_kind === "upload" ? "Uploaded resume" : "Demo candidate"}</small></td>
          <td>{when(row.created_at)}</td>
          <td><span className="mission-tag">{labels[row.status]}</span>
            {row.status === "approved" && row.call_at && <small className="mission-stated">Call at {indiaTime(row.call_at)}</small>}
            {row.outcome && row.status !== "completed" && row.status !== "declined" && <small className="mission-stated">{outcomeText(row.outcome)}</small>}
            {row.attempts > 0 && <small className="mission-stated">{row.attempts} of 3 calls made</small>}
            {row.status === "requested" && !row.can_approve && <small className="mission-stated">Too old to call. Ask them to request again.</small>}</td>
          <td><div className="mission-call-actions">
            {row.can_approve && <button type="button" className="mission-button" disabled={busy !== null} aria-label={`Approve the call to ${row.name}`} onClick={() => void decide(row, "approve")}>{row.status === "approved" ? "Call now" : row.attempts > 0 ? "Call again" : "Approve"}</button>}
            {row.status === "requested" && <button type="button" className="mission-outline-button" disabled={busy !== null} aria-label={`Deny the call to ${row.name}`} onClick={() => void decide(row, "deny")}>Deny</button>}
            {row.has_report && <button type="button" className="mission-outline-button" disabled={busy !== null} aria-label={`Open the report for ${row.name}`} onClick={() => void openReport(row)}>{busy === row.id ? "Preparing…" : "Report"}</button>}
            {(row.status === "approved" || row.status === "calling") && <button type="button" className="mission-outline-button" disabled={busy !== null} aria-label={row.status === "calling" ? `End the call to ${row.name}` : `Withdraw approval for ${row.name}`} onClick={() => void decide(row, "deny")}>{row.status === "calling" ? "End call" : "Withdraw"}</button>}
          </div></td>
        </tr>)}
        {!rows.length && <tr><td colSpan={5}>No call requests yet.</td></tr>}
      </tbody></table></div>
      <div className="mission-table-foot"><span>Requests are deleted after 30 days. Reports last a day at most.</span></div>
    </div>
    {report && <section aria-label={`Report for ${report.name}`}><p className="mission-help">Phone call with {report.name}. Copy what you need: this report is not saved.</p><ScreeningReportView report={report.report} /></section>}
  </>;
}
