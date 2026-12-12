import { Compass } from "lucide-react";
import Link from "next/link";

export default function NotFound() {
  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="surface-card w-full max-w-md animate-fade-up p-8 text-center">
        <div className="empty-state-icon mx-auto"><Compass className="h-6 w-6" /></div>
        <p className="page-eyebrow justify-center">404</p>
        <h1 className="mt-2 text-xl font-semibold tracking-tight">This page doesn&apos;t exist</h1>
        <p className="muted mt-2">The link may be broken, or the page may have moved.</p>
        <Link href="/dashboard" className="primary-button mt-6">Go to the dashboard</Link>
      </div>
    </div>
  );
}
