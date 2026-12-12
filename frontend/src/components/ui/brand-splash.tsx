import { Sparkles } from "lucide-react";

const NAME = "KnowledgeSphere";

/** Animated aurora + grid background. Loops forever; fills its positioned parent. */
export function BrandBackdrop() {
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0">
      {/* Centering and the aurora animation both use `transform`, so they live on separate elements. */}
      <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2">
        <div className="h-[28rem] w-[28rem] max-w-[100vw] animate-aurora rounded-full bg-brand-500/15 blur-3xl" />
      </div>
      <div className="absolute left-1/2 top-1/2 -translate-y-1/3 translate-x-[-10%]">
        <div className="h-72 w-72 animate-aurora-slow rounded-full bg-cyan-400/15 blur-3xl" />
      </div>
      <div className="bg-grid absolute inset-0 opacity-40 [mask-image:radial-gradient(circle_at_center,black,transparent_65%)]" />
    </div>
  );
}

/** Pulsing, floating logo with the product name rising in letter by letter. */
export function BrandMark({ as: Heading = "h1" }: { as?: "h1" | "p" }) {
  return (
    <>
      <div aria-hidden="true" className="relative h-16 w-16 animate-scale-in">
        <span className="absolute inset-0 animate-pulse-ring rounded-2xl bg-brand-500/30" />
        <span className="absolute inset-0 animate-pulse-ring rounded-2xl bg-cyan-400/20 [animation-delay:1.2s]" />
        <div className="relative flex h-16 w-16 animate-float items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 shadow-glow-lg">
          <Sparkles className="h-8 w-8 text-white" />
        </div>
      </div>

      <Heading aria-label="KnowledgeSphere AI" className="mt-8 flex items-baseline text-3xl font-semibold tracking-tight [perspective:600px] sm:text-4xl">
        {NAME.split("").map((letter, index) => (
          <span
            key={index}
            aria-hidden="true"
            className="inline-block animate-letter-rise text-slate-900 dark:text-white"
            style={{ animationDelay: `${150 + index * 45}ms` }}
          >
            {letter}
          </span>
        ))}
        <span
          aria-hidden="true"
          className="ml-2 inline-block animate-letter-rise"
          style={{ animationDelay: `${150 + NAME.length * 45 + 80}ms` }}
        >
          <span className="animate-gradient-x bg-gradient-to-r from-brand-500 via-fuchsia-500 to-cyan-400 bg-[length:200%_auto] bg-clip-text text-transparent">
            AI
          </span>
        </span>
      </Heading>

      <p className="mt-3 animate-fade-up text-center text-sm text-slate-500 [animation-delay:1s] dark:text-zinc-400">
        Your organization&apos;s knowledge, one question away
      </p>
    </>
  );
}

/** Full-screen branded loading screen shown while the app restores the session. */
export function BrandSplash({ message = "Preparing your workspace" }: { message?: string }) {
  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden" role="status" aria-live="polite">
      <span className="sr-only">KnowledgeSphere AI is loading. {message}.</span>
      <BrandBackdrop />

      <div aria-hidden="true" className="relative flex flex-col items-center">
        <BrandMark as="p" />

        {/* Indeterminate progress */}
        <div className="mt-7 h-1 w-48 animate-fade-in overflow-hidden rounded-full bg-slate-200/80 [animation-delay:1.1s] dark:bg-white/10">
          <div className="h-full w-2/5 animate-loader-bar rounded-full bg-gradient-to-r from-brand-500 via-violet-500 to-cyan-400" />
        </div>
        <p className="mt-3 animate-fade-in text-xs text-slate-600 [animation-delay:1.2s] dark:text-zinc-400">{message}…</p>
      </div>
    </div>
  );
}
