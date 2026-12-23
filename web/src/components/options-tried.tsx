"use client";

// A plan's options beside every plan code can try (docs/architecture.md, "The plan screen"): how
// each comes out as Kako proposed it, how it comes out once what a month leaves over goes on, and
// how many of the plans tried are better on every count. All of it is worked out by code, from
// GET /plans/{id}/tried.

import type { Loaded } from "@/components/app-shell";
import { usePlanRead } from "@/components/use-plan-read";
import { api } from "@/lib/api";
import { beatenBy, beatenWords, outcomeRows } from "@/lib/options-tried";
import { formatDay, optionParts } from "@/lib/text";
import type { OptionsTried as Tried, TriedOutcome } from "@/lib/types";

export function useOptionsTried(planId: string | null): Loaded<Tried> | null {
  return usePlanRead(planId, api.optionsTried, "Couldn't set these options beside every plan.");
}

export function OptionsTried({ state }: { state: Loaded<Tried> | null }) {
  if (state === null) return null;
  if (state.kind === "loading")
    return (
      <div aria-busy="true" aria-label="Trying every plan" className="panel space-y-3">
        <p className="text-[13.5px] text-muted">Trying every plan, month by month…</p>
        <div className="h-24 animate-pulse rounded-xl bg-raised motion-reduce:animate-none" />
      </div>
    );
  if (state.kind === "error")
    return (
      <p role="note" className="rounded-xl border border-line bg-surface px-3.5 py-2.5 text-[13.5px] text-muted">
        {state.message}
      </p>
    );
  const t = state.value;
  return (
    <section className="panel space-y-3 p-0 pt-4" aria-label="Beside every plan code can try">
      <div className="space-y-1 px-[18px]">
        <h3 className="display text-[16px]">Beside every plan code can try</h3>
        <p className="max-w-3xl text-[13px] text-muted">{t.words}</p>
      </div>
      <div className="overflow-x-auto border-t border-line">
        <table className="num w-full min-w-[600px] text-[13.5px]">
          <caption className="sr-only">
            Today&rsquo;s plan and each option: when everything is done, the interest, the bad months it
            comes up short in, and how many of the plans tried are better on every count
          </caption>
          <thead>
            <tr className="text-left text-[12.5px] text-muted">
              <th scope="col" className="sticky left-0 z-[1] bg-surface px-[18px] py-2 font-medium">
                <span className="sr-only">Plan</span>
              </th>
              <th scope="col" className="px-3 py-2 font-medium">All done</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Interest</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Short in bad months</th>
              <th scope="col" className="px-3 py-2 pr-[18px] text-right font-medium">Plans that beat it</th>
            </tr>
          </thead>
          <tbody>
            {outcomeRows(t).map((r) => (
              <tr key={r.key} className="border-t border-line align-top">
                <th
                  scope="row"
                  className={`sticky left-0 z-[1] w-[150px] bg-surface py-2.5 pl-[18px] pr-3 text-left sm:w-auto sm:max-w-[260px] ${
                    r.added ? "font-medium text-emerald" : "font-medium"
                  }`}
                >
                  {r.title}
                  {r.under && <span className="block text-[12px] font-normal text-muted">{r.under}</span>}
                </th>
                <Cells outcome={r.outcome} plans={t.plans} bad={t.bad} strong={r.added} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="divide-y divide-line border-t border-line">
        {t.options.map((o) => (
          <li key={o.label} className="space-y-1 px-[18px] py-3 text-[13.5px]">
            <p>
              <b className="font-semibold">{optionParts(o.label).letter ?? o.label}</b>
              {o.idle && ` · ${o.idle}`}
            </p>
            {o.gain && (
              <p>
                Say it goes on to the debts, then the emergency fund, then the goals:{" "}
                <span className="font-semibold">{o.gain}</span>
              </p>
            )}
            <p className="text-muted">{beatenWords(o)}</p>
          </li>
        ))}
      </ul>
      <p className="px-[18px] pb-4 text-[12.5px] text-muted">
        Month by month here, a paid-off debt&rsquo;s payment moves on to the next thing, so a day can differ
        from the table above. These count the bad months tried, not how likely one is.
      </p>
    </section>
  );
}

function Cells({
  outcome,
  plans,
  bad,
  strong,
}: {
  outcome: TriedOutcome;
  plans: number;
  bad: number;
  strong: boolean;
}) {
  const weight = strong ? "font-semibold" : "";
  return (
    <>
      <td className={`px-3 py-2.5 ${weight}`}>
        <span className="whitespace-nowrap">{outcome.on ? formatDay(outcome.on) : "never"}</span>
        {outcome.why_not && <span className="block text-[12px] font-normal text-muted">{outcome.why_not}</span>}
      </td>
      <td className={`px-3 py-2.5 text-right ${weight}`}>{outcome.interest}</td>
      <td className={`px-3 py-2.5 text-right ${weight}`}>
        {outcome.short} of {bad}
      </td>
      <td className={`px-3 py-2.5 pr-[18px] text-right ${weight}`}>{beatenBy(outcome, plans)}</td>
    </>
  );
}
