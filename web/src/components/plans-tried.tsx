import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { triedHref } from "@/lib/every-plan";
import { formatDay } from "@/lib/text";
import type { PlansTried, PlanTried } from "@/lib/types";

/** Every plan code tried for an answer: today's and the few worth speaking of, side by side. Nothing
 * is saved. The date screen shows them all, opened with the same bill and pause. */
export function PlansTriedCard({ tried, sessionId, seed }: { tried: PlansTried; sessionId: string; seed: string }) {
  return (
    <section className="panel space-y-3 p-0 pt-4" aria-label="Every plan code tried">
      <div className="space-y-1 px-[18px]">
        <h3 className="display text-[16px]">Every plan code tried</h3>
        <p className="max-w-3xl text-[13px] text-muted">{tried.words}</p>
        <p className="max-w-3xl text-[13.5px]">
          <span className="text-muted">Beside your plan today: </span>
          {tried.beaten}
        </p>
      </div>
      <div className="overflow-x-auto border-t border-line">
        <table className="num w-full min-w-[560px] text-[13.5px]">
          <caption className="sr-only">
            Each plan: the day it is done, the interest until then, and the bad months it comes up short in
          </caption>
          <thead>
            <tr className="text-left text-[12.5px] text-muted">
              <th scope="col" className="sticky left-0 z-[1] bg-surface px-[18px] py-2 font-medium">
                <span className="sr-only">Plan</span>
              </th>
              <th scope="col" className="px-3 py-2 font-medium">{tried.goal ?? "All done"}</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Interest</th>
              <th scope="col" className="px-3 py-2 pr-[18px] text-right font-medium">Short in bad months</th>
            </tr>
          </thead>
          <tbody>
            {tried.rows.map((row, i) => (
              <Row key={`${i} ${row.title}`} row={row} bad={tried.bad} />
            ))}
          </tbody>
        </table>
      </div>
      <p className="px-[18px] pb-4">
        <Link
          href={triedHref(sessionId, seed, tried.ref)}
          className="group inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-teal hover:underline"
        >
          Every plan, and each month that could go wrong
          <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
        </Link>
      </p>
    </section>
  );
}

function Row({ row, bad }: { row: PlanTried; bad: number }) {
  return (
    <tr className="border-t border-line align-top">
      <th
        scope="row"
        className="sticky left-0 z-[1] w-[170px] bg-surface py-2.5 pr-3 pl-[18px] text-left font-medium sm:w-auto sm:max-w-[320px]"
      >
        {row.title}
        {row.plan && <span className="block text-[13px] font-normal">{row.plan}</span>}
        {row.beside && <span className="mt-1 block text-[12.5px] font-normal text-muted">{row.beside}</span>}
        {row.how && (
          <details className="mt-1 text-[12.5px] font-normal">
            <summary className="cursor-pointer font-medium text-teal">How to follow it</summary>
            <span className="mt-1 block leading-5 text-muted">{row.how}</span>
          </details>
        )}
      </th>
      <td className="px-3 py-2.5">
        <span className="whitespace-nowrap">{row.on ? formatDay(row.on) : "never"}</span>
        {row.why_not && <span className="block text-[12px] text-muted">{row.why_not}</span>}
      </td>
      <td className="px-3 py-2.5 text-right">{row.interest}</td>
      <td className="px-3 py-2.5 pr-[18px] text-right">
        {row.short} of {bad}
      </td>
    </tr>
  );
}
