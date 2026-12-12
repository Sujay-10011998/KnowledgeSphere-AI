import { FileAudio, FileText, FileVideo } from "lucide-react";
import { mediaKind } from "@/lib/file-types";
import { cn, fileTypeStyle } from "@/lib/utils";

/** File icon tinted by file type, with a small extension tag. */
export function FileIcon({ filename, size = "md" }: { filename: string; size?: "sm" | "md" }) {
  const style = fileTypeStyle(filename);
  const media = mediaKind(filename);
  const Icon = media === "audio" ? FileAudio : media === "video" ? FileVideo : FileText;
  return (
    <span
      className={cn(
        "relative flex shrink-0 items-center justify-center rounded-xl",
        style.className,
        size === "sm" ? "h-9 w-9" : "h-11 w-11",
      )}
    >
      <Icon className={size === "sm" ? "h-4 w-4" : "h-5 w-5"} />
      <span className="absolute -bottom-1 -right-1 rounded-md bg-white px-1 text-[8px] font-bold leading-[14px] tracking-wide text-slate-600 shadow-sm ring-1 ring-slate-200 dark:bg-zinc-900 dark:text-zinc-300 dark:ring-white/10">
        {style.label}
      </span>
    </span>
  );
}
