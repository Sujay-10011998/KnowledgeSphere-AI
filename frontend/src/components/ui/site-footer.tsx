import { GITHUB_REPO_URL, copyrightYears } from "@/lib/site";
import { cn } from "@/lib/utils";

function GitHubMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" className={className}>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

/** © years, tagline and the GitHub link; the same footer as the API overview page. */
export function SiteFooter({ className }: { className?: string }) {
  const iconClass = "flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-500 transition dark:border-white/10 dark:text-zinc-400";
  return (
    <footer className={cn("flex w-full flex-wrap items-center justify-between gap-3 text-xs text-slate-600 dark:text-zinc-400", className)}>
      {/* The year comes from the visitor's clock; a page built in an earlier year may differ. */}
      <span suppressHydrationWarning>
        © {copyrightYears()} KnowledgeSphere AI · Secure document intelligence for your organization
      </span>
      {GITHUB_REPO_URL ? (
        <a
          href={GITHUB_REPO_URL}
          target="_blank"
          rel="noopener noreferrer"
          aria-label="KnowledgeSphere AI on GitHub"
          title="GitHub repository"
          className={cn(iconClass, "hover:border-slate-300 hover:text-slate-900 dark:hover:border-white/25 dark:hover:text-white")}
        >
          <GitHubMark className="h-4 w-4" />
        </a>
      ) : (
        <span className={cn(iconClass, "opacity-60")} title="GitHub repository" aria-label="GitHub repository (link coming soon)" role="img">
          <GitHubMark className="h-4 w-4" />
        </span>
      )}
    </footer>
  );
}
