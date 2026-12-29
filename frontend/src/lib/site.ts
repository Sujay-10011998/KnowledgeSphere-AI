/** Project facts shown in page footers. */

/** Paste the repository URL here (and in backend/static/index.html). Empty: the icon shows, unlinked. */
export const GITHUB_REPO_URL = "https://github.com/Sujay-10011998/KnowledgeSphere-AI";

export const FIRST_YEAR = 2026;

/** "2026" in the first year, then "2026–2027" and so on. */
export function copyrightYears(now: Date = new Date()): string {
  const year = now.getFullYear();
  return year > FIRST_YEAR ? `${FIRST_YEAR}–${year}` : String(FIRST_YEAR);
}
