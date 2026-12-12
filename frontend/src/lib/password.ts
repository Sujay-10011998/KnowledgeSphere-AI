/** Password rules, mirroring the backend's checks (8+ chars, upper, lower, digit). */
export type PasswordRule = { label: string; test: (value: string) => boolean };

export const passwordRules: PasswordRule[] = [
  { label: "8+ characters", test: (value) => value.length >= 8 },
  { label: "Uppercase", test: (value) => /[A-Z]/.test(value) },
  { label: "Lowercase", test: (value) => /[a-z]/.test(value) },
  { label: "Number", test: (value) => /[0-9]/.test(value) },
];

/** The first rule a password breaks, as a sentence, or null when it passes. */
export function passwordProblem(value: string): string | null {
  if (value.length < 8) return "Use at least 8 characters.";
  if (value.length > 128) return "Use at most 128 characters.";
  if (!/[A-Z]/.test(value)) return "Include an uppercase letter.";
  if (!/[a-z]/.test(value)) return "Include a lowercase letter.";
  if (!/[0-9]/.test(value)) return "Include a number.";
  return null;
}
