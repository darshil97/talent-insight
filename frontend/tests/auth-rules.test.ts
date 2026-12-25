import assert from "node:assert/strict";
import { test } from "node:test";
import { authMessage, readCode, readEmail, readName, readPassword } from "../src/lib/auth/rules.ts";

const form = (values: Record<string, string>) => {
  const data = new FormData();
  for (const [key, value] of Object.entries(values)) data.set(key, value);
  return data;
};

test("account fields are normalized or refused", () => {
  assert.equal(readEmail(form({ email: "  Pat@Example.COM " })), "pat@example.com");
  for (const email of ["", "pat", "pat@example", "p at@example.com", `${"a".repeat(250)}@example.com`]) assert.equal(readEmail(form({ email })), null);
  assert.equal(readName(form({ name: " Pat " })), "Pat");
  assert.equal(readName(form({ name: "  " })), null);
  assert.equal(readPassword(form({ password: " spaced pw " })), " spaced pw ");
  for (const password of ["", "1234567", "x".repeat(129)]) assert.equal(readPassword(form({ password })), null);
  assert.equal(readCode(form({ code: "123 456" })), "123456");
  for (const code of ["", "12345", "1234567", "abcdef"]) assert.equal(readCode(form({ code })), null);
});

test("provider errors map to fixed messages, never provider text", () => {
  assert.equal(authMessage({ code: "invalid_credentials", status: 401 }), "Wrong email or password.");
  assert.match(authMessage({ code: "validation_failed", status: 429 }), /Too many attempts/);
  assert.match(authMessage({ code: "validation_failed", status: 400, message: "Invalid OTP" }), /not correct/);
  assert.match(authMessage({ code: "validation_failed", status: 400, message: "OTP expired" }), /expired/);
  assert.match(authMessage({ code: "validation_failed", status: 422, message: "User already exists. Use another email." }), /already exists/);
  assert.match(authMessage({ code: "validation_failed", message: "<b>provider text</b>" }), /unavailable/);
  for (const code of ["SOMETHING_NEW", "toString", undefined]) assert.match(authMessage({ code }), /unavailable/);
});
