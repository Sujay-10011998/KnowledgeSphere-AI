/** A same-site path to continue to after signing in, or null if `value` isn't one (open-redirect guard). */
export function safeNextPath(value: string | null | undefined): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
  if (/^\/(login|register|forgot-password|reset-password)(\/|\?|$)/.test(value)) return null;
  return value;
}
