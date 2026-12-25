/** Call-back request contracts, checked where backend data enters the frontend. */
import type { ScreeningCandidate } from "../screenings.ts";

const STATUSES = ["requested", "approved", "calling", "completed", "failed", "declined", "denied", "cancelled"] as const;

export type CallStatus = (typeof STATUSES)[number];
/** The person's own latest request; the backend never returns the full number here. */
export interface MyCallRequest { id: string; job_id: string; job_title: string; status: CallStatus; created_at: string; phone_ending: string; call_at: string | null; outcome: string | null }
export interface MyCall { notice_version: string; notice_text: string; request: MyCallRequest | null }
export interface AdminCallRequest {
  id: string; name: string; email: string; phone: string; job_title: string; candidate_kind: "demo" | "upload";
  status: CallStatus; created_at: string; decided_at: string | null; call_at: string | null; called_at: string | null;
  attempts: number; outcome: string | null; can_approve: boolean; has_report: boolean;
}
/** `calling` is false while the backend has no phone setup: approving then only records the decision. */
export interface AdminCalls { requests: AdminCallRequest[]; calling: boolean }
export interface CallRequestInput { job_id: string; candidate: ScreeningCandidate; phone: string; consent: true; notice_version: string }
export type CallResult<T> = { ok: true; data: T } | { ok: false; code: string };

const messages: Record<string, string> = {
  authentication_required: "Sign in to continue.",
  forbidden: "Your account cannot do this.",
  not_found: "That request no longer exists.",
  conflict: "This request has changed. The latest state is shown.",
  validation_error: "Enter a 10-digit Indian mobile number, with or without +91.",
  invalid_screening_context: "This resume assessment has expired. Upload and assess the resume again, then request the call.",
  number_opted_out: "Someone at this number asked us not to call it again, so we cannot call it.",
  call_report_unavailable: "This call's conversation is no longer available. It is kept for a day at most, and lost if the server restarts.",
  report_timeout: "The report is still being prepared. Try again in a minute.",
  report_unavailable: "The report could not be prepared. Try again.",
  rate_limit_exceeded: "You have reached the limit of 3 call requests a day. Try again tomorrow.",
};

export const callMessage = (code: string): string =>
  Object.hasOwn(messages, code) ? messages[code] : "Call requests are unavailable right now. Try again shortly.";

/** Matches the backend's rule: Indian mobile numbers only. The +91 may be left out. */
export function readPhone(value: string): string | null {
  const number = value.replace(/[\s().-]/g, "");
  const local = /^(?:\+91|0)?([6-9][0-9]{9})$/.exec(number);
  return local ? `+91${local[1]}` : null;
}

export const isOpen = (request: MyCallRequest | null): request is MyCallRequest => request?.status === "requested" || request?.status === "approved" || request?.status === "calling";

/** Call times are agreed in India time, wherever the page is read. */
export const indiaTime = (value: string): string =>
  `${new Date(value).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })} India time`;

const outcomes: Record<string, string> = {
  completed: "Call finished", callback: "Asked for a call back", callback_unclear: "Wanted another time, but it was not clear when",
  no_answer: "No answer", busy: "Line was busy", cut_short: "Call ended before the screening was done", missed: "The call time passed before we could call",
  technical_problem: "The call failed for a technical reason", do_not_call: "Asked not to be called again",
};
export const outcomeText = (outcome: string | null): string => outcome !== null && Object.hasOwn(outcomes, outcome) ? outcomes[outcome] : "";

const object = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string" && value.length > 0;
const time = (value: unknown): value is string => typeof value === "string" && !Number.isNaN(Date.parse(value));
const status = (value: unknown): value is CallStatus => STATUSES.some((item) => item === value);
const optionalTime = (value: unknown): value is string | null => value === null || time(value);
const optionalText = (value: unknown): value is string | null => value === null || typeof value === "string";
const requestId = (value: unknown): value is string => typeof value === "string" && /^[0-9a-f]{32}$/.test(value);

export function decodeMyCall(value: unknown): MyCall | null {
  if (!object(value) || !text(value.notice_version) || !text(value.notice_text)) return null;
  const row = value.request;
  if (row !== null && !(object(row) && requestId(row.id) && text(row.job_id) && text(row.job_title) && status(row.status) &&
      time(row.created_at) && typeof row.phone_ending === "string" && /^\d{4}$/.test(row.phone_ending) && optionalTime(row.call_at) && optionalText(row.outcome))) return null;
  return value as unknown as MyCall;
}

export function decodeAdminRequest(value: unknown): AdminCallRequest | null {
  return object(value) && requestId(value.id) && text(value.name) && text(value.email) && text(value.phone) && text(value.job_title) &&
    (value.candidate_kind === "demo" || value.candidate_kind === "upload") && status(value.status) && time(value.created_at) &&
    optionalTime(value.decided_at) && optionalTime(value.call_at) && optionalTime(value.called_at) && typeof value.attempts === "number" &&
    optionalText(value.outcome) && typeof value.can_approve === "boolean" && typeof value.has_report === "boolean" ? value as unknown as AdminCallRequest : null;
}

export function decodeAdminList(value: unknown): AdminCalls | null {
  if (!object(value) || !Array.isArray(value.requests) || typeof value.calling !== "boolean") return null;
  const rows = value.requests.map(decodeAdminRequest);
  return rows.every((row) => row !== null) ? { requests: rows, calling: value.calling } : null;
}

export const decodeAccount = (value: unknown): { is_admin: boolean } | null =>
  object(value) && typeof value.is_admin === "boolean" ? { is_admin: value.is_admin } : null;
