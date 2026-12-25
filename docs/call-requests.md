# Call requests and phone calls

A signed-in person asks for a phone call, an admin approves it, and an AI assistant calls them through Plivo. One real call was completed from a local run through a temporary tunnel (2026-12-25), with its report. Do-not-call, call-backs and calls from Render are tested only against a simulated phone line.

## Flow

1. In a screening panel, a signed-in person opens **Request a call**, enters an Indian mobile number and agrees to the notice. The page confirms that a call back will come soon, and the status survives a refresh.
2. The admin sees the request on `/admin/calls` and picks **Approve** or **Deny**. Approving calls the person straight away, or at 9 am if it is outside calling hours.
3. The assistant says it is an AI, why it is calling, and asks whether now is a good time.
   - **Yes:** the normal screening runs, up to 10 minutes.
   - **Not now:** it asks when, repeats the day and time, and ends. The backend calls again at that time.
   - **Do not call me:** it apologises and ends. That number is refused from then on.
4. When the call finishes, the resume facts are erased. The admin can open the report for up to 24 hours, or until the backend restarts.

## Statuses

| Status | Meaning | Resume facts |
| --- | --- | --- |
| `requested` | Waiting for the admin, including after an unanswered, busy, dropped or failed call (`outcome` says which) | Kept |
| `approved` | Will be called at `call_at`. Without a `call_at` it is never called | Kept |
| `calling` | Call in progress | Kept |
| `completed`, `failed`, `declined`, `denied`, `cancelled` | Finished, not reached after 3 calls, do not call, refused by the admin, cancelled by the person | Erased |

An unanswered call is never retried by itself: the admin chooses **Call again**.

## Limits

- **Who:** only a verified email in `ADMIN_EMAILS` can approve, checked by FastAPI on every admin request. One open request per person and 3 requests per person in 24 hours. The number is not verified as the person's own, so the greeting never speaks the requester's name.
- **When:** 9 am to 9 pm India time (our own choice). A call more than 2 hours late goes back to the admin. A request older than 7 days cannot be approved; a call-back can be at most 7 days ahead.
- **How many:** one call at a time, 3 per request and about 20 a day. A phone call also uses a [voice screening](voice-sessions.md) slot, so a browser screening in progress postpones it by a minute.
- **How long:** Plivo ends a call after 11.5 minutes; 45 seconds without speech ends it sooner.

## How a call works

- `app/calls/dialer.py` waits for the next due request in memory instead of polling, so Neon can suspend. Only one process can claim a request. A restart returns an interrupted call to the admin.
- `app/calls/plivo.py` places the call. Plivo then calls `POST /phone/calls/{token}/answer`, opens the WebSocket `/phone/calls/{token}/audio` and reports `POST /phone/calls/{token}/hangup`. Each needs the call's random token and a valid Plivo V3 signature.
- `app/calls/bridge.py` passes 8 kHz mu-law audio between Plivo and Deepgram. Deepgram asks the backend for each reply, as in a browser screening. If the person talks over the assistant, queued speech is dropped.
- The interviewer ends a call with a hidden marker (`[[CALLBACK 2026-12-29 18:30]]`, `[[DO_NOT_CALL]]`, `[[NO_PERSON]]` or `[[END]]`). The backend removes it from speech and checks the time itself; an unusable time goes to the admin.

## Routes

| Route | Who |
| --- | --- |
| `GET /account` | Signed in: whether they are an admin |
| `GET /call-requests/mine`, `POST /call-requests`, `POST /call-requests/mine/cancel` | Signed in, own request only. Cancelling during a call hangs up |
| `GET /admin/call-requests`, `POST /admin/call-requests/{id}/approve`, `/deny` or `/report` | Admin |

The Next.js server gets a short-lived Neon Auth JWT for these; the browser never receives it (`backend/app/auth.py` checks it). An uploaded resume reaches the route only as the backend's signed 30-minute context.

## Turning it on

Calling is on only with `PLIVO_AUTH_ID`, `PLIVO_AUTH_TOKEN`, `PLIVO_FROM_NUMBER`, `VOICE_MODE=deepgram`, a Deepgram key and an HTTPS `VOICE_PUBLIC_API_URL`; otherwise approving only records the decision. Without `NEON_AUTH_BASE_URL` all request routes answer 503. It needs migrations `0005_call_requests` and `0006_phone_calls`. Stored data: [data retention](data-retention.md#call-requests). India rules: [provider research](provider-research.md#outbound-phone-calls).
