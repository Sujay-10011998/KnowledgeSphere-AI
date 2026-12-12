import { Check } from "lucide-react";
import type { PasswordRule } from "@/lib/password";

export function PasswordRuleChips({ password, rules }: { password: string; rules: PasswordRule[] }) {
  return (
    <div className="mt-2.5 flex flex-wrap gap-1.5">
      {rules.map((rule) => {
        const passed = rule.test(password || "");
        return (
          <span
            key={rule.label}
            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition ${passed ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-300" : "border-white/10 text-slate-500"}`}
          >
            <Check className={`h-3 w-3 transition ${passed ? "opacity-100" : "opacity-30"}`} />
            {rule.label}
          </span>
        );
      })}
    </div>
  );
}
