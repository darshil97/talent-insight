import { NextRequest } from "next/server";
import { auth } from "@/lib/auth/server";

const go = (location: string, cookies: string[] = []) => {
  const headers = new Headers({ Location: location, "Cache-Control": "no-store" });
  for (const cookie of cookies) headers.append("Set-Cookie", cookie);
  return new Response(null, { status: 303, headers });
};

/**
 * Where Neon Auth returns after Google. The SDK's middleware swaps the one-time verifier, together with the
 * challenge cookie set when sign-in started, for the session cookies.
 */
export async function GET(request: NextRequest) {
  if (!auth) return go("/sign-in");
  if (!request.cookies.has("__Secure-neon-auth.session_challenge")) {
    console.warn("Google sign-in failed: the browser did not send the challenge cookie");
    return go("/sign-in?google=cookie");
  }
  // Without a referer (Google's, here) the SDK reports this site as the origin.
  const headers = new Headers(request.headers);
  headers.delete("referer");
  const result = await auth.middleware({ loginUrl: "/sign-in" })(new NextRequest(request.url, { headers }));
  const cookies = result.headers.getSetCookie();
  if (cookies.some((cookie) => /^__Secure-neon-auth\.session_token=[^;]/.test(cookie))) return go("/", cookies);
  // Only the reason is logged, never the verifier or the profile.
  const reason = new URL(result.headers.get("location") ?? "/", request.url).searchParams.get("error");
  console.warn("Google sign-in failed:", reason?.replace(/[^\w-]/g, "").slice(0, 60) || "no session returned");
  return go("/sign-in?google=failed");
}
