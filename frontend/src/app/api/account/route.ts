import { callBackend } from "@/lib/calls/backend";
import { decodeAccount } from "@/lib/calls/contracts";

/** Whether to show the admin link. FastAPI checks admin rights again on every admin request. */
export async function GET() {
  const result = await callBackend("/account", decodeAccount);
  return Response.json({ is_admin: result.ok && result.data.is_admin }, { headers: { "Cache-Control": "no-store" } });
}
