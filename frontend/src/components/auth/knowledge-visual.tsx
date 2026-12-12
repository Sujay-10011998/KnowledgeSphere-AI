import {
  FileSpreadsheet, FileText, FileType2, Mic, Presentation, Quote, ScanSearch, Sparkles, Table2,
} from "lucide-react";
import { cn } from "@/lib/utils";

// Documents orbiting an AI core, connected by flowing data lines.
// Pure SVG + CSS animations: no runtime JS and no animation library.
const CENTER = 200;
const RADIUS = 148;
const nodes = [
  { icon: FileText, label: "PDF", angle: -90, tint: "from-rose-400/30 to-rose-500/10 text-rose-200" },
  { icon: FileType2, label: "DOCX", angle: -30, tint: "from-sky-400/30 to-sky-500/10 text-sky-200" },
  { icon: FileSpreadsheet, label: "XLSX", angle: 30, tint: "from-emerald-400/30 to-emerald-500/10 text-emerald-200" },
  { icon: Presentation, label: "PPTX", angle: 90, tint: "from-amber-400/30 to-amber-500/10 text-amber-200" },
  { icon: Mic, label: "Audio", angle: 150, tint: "from-fuchsia-400/30 to-fuchsia-500/10 text-fuchsia-200" },
  { icon: Table2, label: "CSV", angle: 210, tint: "from-cyan-400/30 to-cyan-500/10 text-cyan-200" },
].map((node) => {
  const radians = (node.angle * Math.PI) / 180;
  return { ...node, x: CENTER + RADIUS * Math.cos(radians), y: CENTER + RADIUS * Math.sin(radians) };
});

export function KnowledgeVisual({ className = "" }: { className?: string }) {
  return (
    <div className={cn("relative aspect-square w-full max-w-[440px] shrink-0", className)} aria-hidden="true">
      {/* Glow */}
      <div className="absolute inset-[18%] rounded-full bg-brand-500/30 blur-3xl" />
      <div className="absolute inset-[30%] rounded-full bg-cyan-400/20 blur-2xl" />

      {/* Orbits */}
      <div className="absolute inset-[6%] animate-spin-slow rounded-full border border-dashed border-white/10" />
      <div className="absolute inset-[22%] animate-spin-slower rounded-full border border-white/[0.07]" />
      <div className="absolute inset-[22%] animate-spin-slower">
        <span className="absolute -top-1 left-1/2 h-2 w-2 -translate-x-1/2 rounded-full bg-cyan-300 shadow-[0_0_12px_4px_rgba(103,232,249,.6)]" />
      </div>
      <div className="absolute inset-[6%] animate-spin-slow">
        <span className="absolute left-[14%] top-[14%] h-1.5 w-1.5 rounded-full bg-fuchsia-300 shadow-[0_0_10px_3px_rgba(240,171,252,.6)]" />
      </div>

      {/* Data lines */}
      <svg viewBox="0 0 400 400" className="absolute inset-0 h-full w-full">
        <defs>
          <linearGradient id="kv-line" x1="0" x2="1" y1="0" y2="1">
            <stop offset="0" stopColor="#a5b4fc" stopOpacity=".9" />
            <stop offset="1" stopColor="#67e8f9" stopOpacity=".5" />
          </linearGradient>
        </defs>
        {nodes.map((node, index) => (
          <g key={node.label}>
            <line x1={node.x} y1={node.y} x2={CENTER} y2={CENTER} stroke="rgba(165,180,252,.12)" strokeWidth="1" />
            <line
              x1={node.x}
              y1={node.y}
              x2={CENTER}
              y2={CENTER}
              stroke="url(#kv-line)"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeDasharray="4 20"
              className="animate-flow"
              style={{ animationDelay: `${index * -0.27}s` }}
            />
          </g>
        ))}
      </svg>

      {/* AI core */}
      <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2">
        <span className="absolute inset-0 animate-pulse-ring rounded-full bg-brand-400/40" />
        <span className="absolute inset-0 animate-pulse-ring rounded-full bg-cyan-400/30 [animation-delay:1.2s]" />
        <div className="relative flex h-24 w-24 items-center justify-center rounded-full bg-gradient-to-br from-brand-400 via-violet-500 to-cyan-400 p-[2px] shadow-glow-lg">
          <div className="flex h-full w-full items-center justify-center rounded-full bg-[#0c0b2a]/80 backdrop-blur">
            <Sparkles className="h-9 w-9 text-white drop-shadow-[0_0_12px_rgba(165,180,252,.9)]" />
          </div>
        </div>
      </div>

      {/* Document nodes */}
      {nodes.map((node, index) => {
        const Icon = node.icon;
        return (
          <div
            key={node.label}
            className="absolute -translate-x-1/2 -translate-y-1/2"
            style={{ left: `${(node.x / 400) * 100}%`, top: `${(node.y / 400) * 100}%` }}
          >
            <div
              className={`flex animate-float flex-col items-center gap-1 rounded-2xl border border-white/10 bg-gradient-to-br ${node.tint} px-3 py-2 shadow-lg shadow-black/30 backdrop-blur-md`}
              style={{ animationDelay: `${index * -1.1}s` }}
            >
              <Icon className="h-5 w-5" />
              <span className="text-[10px] font-semibold tracking-wide text-white/80">{node.label}</span>
            </div>
          </div>
        );
      })}

      {/* Floating insight cards */}
      <div className="absolute -right-10 top-[2%] hidden animate-float-slow items-center gap-2 rounded-xl border border-white/10 bg-white/[0.06] px-3 py-2 text-xs text-white/90 shadow-xl backdrop-blur-md xl:flex">
        <Quote className="h-3.5 w-3.5 text-cyan-300" />
        Answers cite their sources
      </div>
      <div className="absolute -right-14 top-[46%] hidden animate-float-slow items-center gap-2 rounded-xl border border-white/10 bg-white/[0.06] px-3 py-2 text-xs text-white/90 shadow-xl backdrop-blur-md [animation-delay:-4s] xl:flex">
        <ScanSearch className="h-3.5 w-3.5 text-brand-300" />
        Semantic + keyword search
      </div>
    </div>
  );
}
