/** Account form rules and messages. Neon Auth enforces the same limits; provider text is never shown. */
export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 128;

const messages: Record<string, string> = {
  not_configured: "Accounts are not set up on this site yet.",
  invalid_email: "Enter a valid email address.",
  invalid_name: "Enter your name, up to 80 characters.",
  invalid_password: `Use a password of ${PASSWORD_MIN} to ${PASSWORD_MAX} characters.`,
  invalid_code: "Enter the 6-digit code from the email.",
  google_cookie: "Your browser did not keep the sign-in cookie. Allow cookies for this site and try again. Safari cannot sign in on localhost; use Chrome there.",
  google_failed: "Google sign-in did not finish. Try again, or use your email.",
  // Codes from here on are the SDK's own; it replaces the Better Auth ones.
  invalid_credentials: "Wrong email or password.",
  user_already_exists: "An account with this email already exists. Sign in instead.",
  email_address_invalid: "Enter a valid email address.",
  weak_password: `Use a password of ${PASSWORD_MIN} to ${PASSWORD_MAX} characters.`,
};

/** Errors the SDK reduces to a general code, told apart only by the provider's text. */
const byText: [RegExp, string][] = [
  [/^user already exists/i, messages.user_already_exists],
  [/^invalid otp/i, "That code is not correct. Check the latest email and try again."],
  [/^otp expired/i, "That code has expired. Request a new one."],
  [/^too many attempts/i, "Too many wrong codes. Request a new one."],
];

export function authMessage(error: { code?: string; status?: number; message?: string }): string {
  if (error.status === 429) return "Too many attempts. Wait a minute and try again.";
  if (error.code && Object.hasOwn(messages, error.code)) return messages[error.code];
  return byText.find(([pattern]) => pattern.test(error.message ?? ""))?.[1] ?? "The account service is unavailable. Try again shortly.";
}

const field = (form: FormData, name: string) => {
  const value = form.get(name);
  return typeof value === "string" ? value : "";
};

/** Trimmed, lower-case email, or null when it cannot be an address. */
export function readEmail(form: FormData): string | null {
  const email = field(form, "email").trim().toLowerCase();
  return email.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) ? email : null;
}

export function readName(form: FormData): string | null {
  const name = field(form, "name").trim();
  return name.length > 0 && name.length <= 80 ? name : null;
}

/** Passwords are used exactly as typed. */
export function readPassword(form: FormData): string | null {
  const password = field(form, "password");
  return password.length >= PASSWORD_MIN && password.length <= PASSWORD_MAX ? password : null;
}

export function readCode(form: FormData): string | null {
  const code = field(form, "code").replace(/\s/g, "");
  return /^\d{6}$/.test(code) ? code : null;
}
