import { House } from "lucide-react";

import type { BrokenRule } from "@/lib/types";

/** On an option's card: each house rule it doesn't keep, and the household's words that set it aside. */
export function BrokenRules({ rules }: { rules: BrokenRule[] | undefined }) {
  if (!rules?.length) return null;
  return (
    <ul className="space-y-2" aria-label="House rules this option doesn't keep">
      {rules.map((r) => (
        <li key={r.words} className="flex gap-2.5 rounded-xl border border-line-strong bg-raised px-3 py-2.5 text-[13.5px]">
          <House className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <div className="min-w-0 space-y-0.5">
            <p className="font-semibold">
              {r.said ? "Sets aside your house rule" : "Breaks your house rule"}
            </p>
            <p>{r.words}</p>
            {r.said && <p className="text-muted">You said: &ldquo;{r.said}&rdquo;</p>}
          </div>
        </li>
      ))}
    </ul>
  );
}
