"use server";

import { callBackend } from "@/lib/calls/backend";
import { decodeAdminList, decodeAdminRequest, decodeMyCall, type AdminCallRequest, type AdminCalls, type CallRequestInput, type CallResult, type MyCall } from "@/lib/calls/contracts";
import { decodeReport, type ScreeningReport } from "@/lib/screenings";

// Server actions are public endpoints. FastAPI checks the person, their rights and every value.

export async function getMyCall(): Promise<CallResult<MyCall>> {
  return callBackend("/call-requests/mine", decodeMyCall);
}

export async function requestCall(input: CallRequestInput): Promise<CallResult<MyCall>> {
  return callBackend("/call-requests", decodeMyCall, { method: "POST", body: input });
}

export async function cancelCall(): Promise<CallResult<MyCall>> {
  return callBackend("/call-requests/mine/cancel", decodeMyCall, { method: "POST" });
}

export async function listCallRequests(): Promise<CallResult<AdminCalls>> {
  return callBackend("/admin/call-requests", decodeAdminList);
}

/** The backend keeps building after a timeout here, so asking again returns the finished report. */
export async function getCallReport(id: string): Promise<CallResult<ScreeningReport>> {
  if (typeof id !== "string" || !/^[0-9a-f]{32}$/.test(id)) return { ok: false, code: "not_found" };
  const result = await callBackend(`/admin/call-requests/${id}/report`, (value) => {
    const jobId = (value as { job_id?: unknown } | null)?.job_id;
    return typeof jobId === "string" ? decodeReport(value, jobId) : null;
  }, { method: "POST" });
  return !result.ok && result.code === "service_unavailable" ? { ok: false, code: "report_timeout" } : result;
}

export async function decideCallRequest(id: string, decision: "approve" | "deny"): Promise<CallResult<AdminCallRequest>> {
  if (typeof id !== "string" || !/^[0-9a-f]{32}$/.test(id) || (decision !== "approve" && decision !== "deny")) return { ok: false, code: "not_found" };
  return callBackend(`/admin/call-requests/${id}/${decision}`, decodeAdminRequest, { method: "POST" });
}
