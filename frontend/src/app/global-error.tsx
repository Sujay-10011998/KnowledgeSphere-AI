"use client";

/** Last-resort boundary: replaces the root layout, so it can't rely on app styles or providers. */
export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ margin: 0, minHeight: "100vh", display: "grid", placeItems: "center", background: "#07080f", color: "#f4f5fb", fontFamily: "system-ui, sans-serif" }}>
        <main style={{ maxWidth: 420, padding: 32, textAlign: "center" }}>
          <h1 style={{ fontSize: 22, margin: 0 }}>KnowledgeSphere AI hit an unexpected error</h1>
          <p style={{ color: "#9ca3b8", fontSize: 14, lineHeight: 1.6 }}>Reload the page to continue. If this keeps happening, contact your administrator.</p>
          {error.digest && <p style={{ color: "#64748b", fontSize: 11, fontFamily: "monospace" }}>Reference: {error.digest}</p>}
          <button onClick={reset} style={{ marginTop: 12, padding: "10px 18px", borderRadius: 12, border: 0, background: "#5b3fee", color: "white", fontWeight: 600, cursor: "pointer" }}>
            Try again
          </button>
        </main>
      </body>
    </html>
  );
}
