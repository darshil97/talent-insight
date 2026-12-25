import { auth } from "@/lib/auth/server";

/** Who is signed in, for the top bar. It keeps pages static; it does not authorize anything. */
export async function GET() {
  const session = auth ? (await auth.getSession()).data : null;
  const user = session?.user ? { name: session.user.name, email: session.user.email } : null;
  return Response.json({ enabled: auth !== null, user }, { headers: { "Cache-Control": "no-store" } });
}
