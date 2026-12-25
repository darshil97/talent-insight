# Accounts

Google, or email and password, accounts from Neon Auth (managed Better Auth). The demo stays public; accounts are needed only to [request a phone call](call-requests.md) and for the admin page.

## Flow

1. `/sign-up` takes a name, email and password (8 to 128 characters). Neon Auth emails a 6-digit code that expires after 5 minutes.
2. Entering the code verifies the email, signs the person in and opens the overview.
3. `/sign-in` signs in a verified account. An unverified one gets a new code and the code step.
4. **Continue with Google** on either page goes to Google, then through Neon Auth to `/api/session/google`, which sets the session and opens the overview. A failure returns to `/sign-in` with a message.
5. The top bar shows **Sign in**, or the person's name and **Sign out**.

## Code

- `src/lib/auth/server.ts`: the Neon Auth instance, or null when its variables are missing.
- `src/lib/auth/actions.ts`: server actions. The browser never talks to Neon Auth directly, and passwords are never returned or logged by the app.
- `src/lib/auth/rules.ts`: input rules and fixed error messages; provider text is not shown.
- `/api/session/google` exchanges the one-time verifier from Neon Auth for the session. It only works with the challenge cookie set when that browser started.
- `/api/session` returns the signed-in name and email for the top bar, so pages stay static. It authorizes nothing.

Sessions are secure HTTP-only cookies. Session data is cached in a signed cookie for up to 5 minutes, so a revoked session can look valid for that long.

## Neon settings

Enabled on the `production` branch, which local and hosted runs share. Tables are in the `neon_auth` schema, outside Alembic.

- Email verification by code is required. The trusted origin is the Vercel production URL, so preview deployments cannot sign in.
- Localhost stays allowed because there is one shared branch. Neon advises turning it off in production.
- Google uses Neon's shared keys, which Neon allows **for development only**; the consent screen names Neon Auth. Before real users sign in with Google, replace them with our own Google OAuth client whose redirect URI is `{NEON_AUTH_BASE_URL}/callback/google`.
- Emails come from Neon's shared, rate-limited sender (`auth@mail.myneon.app`). Real use needs a custom SMTP sender.

Variables: [configuration](configuration.md#frontend). Use `http://localhost:3000` locally, in Chrome or Firefox: session cookies are `Secure`, and Safari does not keep those on plain-HTTP localhost, so neither sign-in method works there.

## Limits

- Anyone can sign up. **Being signed in is not permission to place a call.**
- There is no password reset or account deletion in the app, and no bot check on sign-up.
