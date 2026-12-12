// Shown instantly when switching sections, while the next page's code and
// data load. Without it the old page stays on screen until the new one is
// ready, which makes navigation feel unresponsive.
export default function DashboardLoading() {
  return (
    <div className="mx-auto w-full max-w-[1600px] animate-fade-in px-4 py-6 sm:px-6 lg:px-8 lg:py-8" aria-busy="true" aria-label="Loading">
      <div className="mb-7 space-y-2.5">
        <div className="skeleton h-3.5 w-24" />
        <div className="skeleton h-8 w-64" />
        <div className="skeleton h-4 w-80 max-w-full" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <div key={index} className="skeleton h-32 rounded-2xl" />
        ))}
      </div>
      <div className="skeleton mt-6 h-72 rounded-2xl" />
    </div>
  );
}
