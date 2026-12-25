import assert from "node:assert/strict";
import { test } from "node:test";
import { callMessage, decodeAccount, decodeAdminList, decodeMyCall, indiaTime, isOpen, outcomeText, readPhone } from "../src/lib/calls/contracts.ts";

const id = "a".repeat(32);
const mine = { id, job_id: "demo_ds", job_title: "Data Scientist", status: "requested", created_at: "2026-12-25T10:00:00Z", phone_ending: "0143", call_at: null, outcome: null };
const row = { id, name: "Pat", email: "pat@example.com", phone: "+919876500143", job_title: "Data Scientist", candidate_kind: "upload", status: "requested", created_at: "2026-12-25T10:00:00Z", decided_at: null, call_at: null, called_at: null, attempts: 0, outcome: null, can_approve: true, has_report: false };

test("only Indian mobile numbers are accepted, with or without the country code", () => {
  for (const value of ["+91 98765-00143", "9876500143", "098765 00143"]) assert.equal(readPhone(value), "+919876500143");
  for (const value of ["", "+12025550143", "1234567890", "+9198765", "+91987650014x", "919876500143"]) assert.equal(readPhone(value), null);
});

test("backend call data is checked before use", () => {
  const value = { notice_version: "1", notice_text: "Notice", request: mine };
  assert.deepEqual(decodeMyCall(value), value);
  assert.ok(decodeMyCall({ ...value, request: null }));
  for (const request of [undefined, {}, { ...mine, status: "ringing" }, { ...mine, call_at: "soon" }, { ...mine, id: "../x" }, { ...mine, phone_ending: "+919876500143" }]) assert.equal(decodeMyCall({ ...value, request }), null);
  assert.deepEqual(decodeAdminList({ requests: [row], calling: true }), { requests: [row], calling: true });
  for (const requests of [null, [{ ...row, can_approve: "yes" }], [{ ...row, id: "x" }], [{ ...row, created_at: "soon" }]]) assert.equal(decodeAdminList({ requests, calling: true }), null);
  assert.equal(decodeAccount({ is_admin: "true" }), null);
});

test("waiting, approved and calling requests are open", () => {
  assert.equal(isOpen(null), false);
  for (const [status, open] of [["requested", true], ["approved", true], ["calling", true], ["completed", false], ["failed", false], ["declined", false], ["denied", false], ["cancelled", false]] as const) assert.equal(isOpen({ ...mine, status }), open);
});

test("unknown codes get a general message", () => {
  assert.match(callMessage("rate_limit_exceeded"), /3 call requests/);
  for (const code of ["internal_error", "toString"]) assert.match(callMessage(code), /unavailable/);
});

test("agreed times are shown in India time and outcomes in words", () => {
  assert.match(indiaTime("2026-12-29T13:00:00Z"), /29 Dec.*6:30.*India time/);
  assert.equal(outcomeText("busy"), "Line was busy");
  for (const code of [null, "toString", "new_code"]) assert.equal(outcomeText(code), "");
});
