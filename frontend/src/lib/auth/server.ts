import "server-only";
import { createNeonAuth } from "@neon/auth/next/server";

function create() {
  const baseUrl = process.env.NEON_AUTH_BASE_URL;
  const secret = process.env.NEON_AUTH_COOKIE_SECRET;
  // Without both values accounts are off, and the public demo still builds and runs.
  return baseUrl && secret ? createNeonAuth({ baseUrl, cookies: { secret } }) : null;
}

/** Neon Auth for server actions and route handlers; null when accounts are not configured. */
export const auth = create();
