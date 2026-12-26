"use client";

import { ArrowUpRight, Check, LoaderCircle, Moon, Share2, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { useShell } from "@/components/app-shell";
import { Disclaimer } from "@/components/composer";
import { PageHeader } from "@/components/page-header";
import { Failed } from "@/components/plan-view";
import { TopBar } from "@/components/top-bar";
import { usePlanRead } from "@/components/use-plan-read";
import { WhyNot } from "@/components/why-not";
import { api, ApiError } from "@/lib/api";
import {
  decidedDay,
  isLessonShare,
  kindLabel,
  monthsBehind,
  noticed,
  noticedKind,
  pageShared,
  said,
  statement,
  whatYesDoes,
} from "@/lib/noticed";
import { formatDay } from "@/lib/text";
import type { Proposal } from "@/lib/types";

/** What Kako noticed when it looked back at the household's sessions: each one in a sentence, with
 * the household's own words behind it, for an adult to keep or turn down. */
export function NoticedView() {
  const { proposals, reloadProposals } = useShell();

  // Dreaming runs in the background, so what waits is read again each time the screen opens.
  useEffect(() => reloadProposals(), [reloadProposals]);

  if (proposals.kind === "loading") return <NoticedSkeleton />;
  if (proposals.kind === "error")
    return <Failed message={proposals.message} onRetry={reloadProposals} />;

  const all = proposals.value;
  const { waiting, decided } = noticed(all);
  return (
    <>
      <TopBar phoneOnly />
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl space-y-8 px-4 pt-8 pb-10 md:px-8 md:pt-12">
          <PageHeader
            title="What Kako noticed"
            note="After a session, Kako looks back at what the household said and chose. Nothing here counts until an adult says yes."
          />

          <section aria-labelledby="waiting" className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="waiting" className="display text-[18px]">
                Waiting for your yes
              </h2>
              {waiting.length > 0 && <DecidingAs />}
            </div>
            {waiting.length === 0 ? (
              <div className="panel flex items-start gap-3 text-[14px]">
                <Moon className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
                <p>
                  Nothing is waiting.{" "}
                  <span className="text-muted">
                    When a session ends, Kako reads it again and shows here what it noticed.
                  </span>
                </p>
              </div>
            ) : (
              <ul className="space-y-4">
                {waiting.map((p) => (
                  <li key={p.id}>
                    <WaitingCard proposal={p} all={all} />
                  </li>
                ))}
              </ul>
            )}
          </section>

          {decided.length > 0 && (
            <section aria-labelledby="decided" className="space-y-4">
              <h2 id="decided" className="display text-[18px]">
                Already decided
              </h2>
              <ul className="divide-y divide-line border-y border-line">
                {decided.map((p) => (
                  <DecidedRow key={p.id} proposal={p} all={all} />
                ))}
              </ul>
            </section>
          )}
          <Disclaimer />
        </div>
      </main>
    </>
  );
}

/** Which adult is deciding, the same person as "Writing as" in a session. */
export function DecidingAs() {
  const { household, speakerId, setSpeakerId } = useShell();
  const adults =
    household.kind === "ready" ? household.value.people.filter((p) => p.role === "adult") : [];
  if (adults.length < 2) return null;
  return (
    <div role="group" aria-label="Deciding as" className="flex items-center gap-1.5 text-[13px]">
      <span className="mr-1 text-muted">Deciding as</span>
      {adults.map((p) => {
        const on = p.id === speakerId;
        return (
          <button
            key={p.id}
            type="button"
            aria-pressed={on}
            onClick={() => setSpeakerId(p.id)}
            className={`rounded-full border px-3 py-1 font-semibold transition-colors ${
              on
                ? "border-line-strong bg-raised text-fg"
                : "border-transparent text-muted hover:bg-raised/60 hover:text-fg"
            }`}
          >
            {p.display_name}
          </button>
        );
      })}
    </div>
  );
}

/** Each real month as a bar from zero, with a dashed line at the number Kako has now. */
function MonthsPicture({ months, now }: NonNullable<ReturnType<typeof monthsBehind>>) {
  return (
    <div className="overflow-x-auto pb-1">
      <div className="min-w-[30rem]">
        <ul className="relative flex h-28 items-end gap-3 border-b border-line">
          {months.map((m) => (
            <li key={m.month} className="h-full flex-1">
              <span className="sr-only">
                {m.month}: {m.amount}
              </span>
              <span aria-hidden className="flex h-full items-end">
                <span
                  className="block w-full rounded-t-md bg-line-strong"
                  style={{ height: `${m.share * 100}%` }}
                />
              </span>
            </li>
          ))}
          <li
            className="pointer-events-none absolute inset-x-0 border-t-2 border-dashed border-emerald"
            style={{ bottom: `${now.share * 100}%` }}
          >
            <span className="num absolute top-1 left-1.5 rounded bg-surface px-1.5 py-0.5 text-[12px] font-semibold text-emerald">
              Kako has {now.amount}
            </span>
          </li>
        </ul>
        <ul aria-hidden className="num mt-1.5 flex gap-3 text-center text-[12px] text-muted">
          {months.map((m) => (
            <li key={m.month} className="flex-1">
              <span className="block font-semibold text-fg">{m.amount}</span>
              {m.month}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** What keeping a house rule changes in the plan Kako proposed, from GET /proposals/{id}/price. */
function RulePrice({ id }: { id: string }) {
  const state = usePlanRead(id, api.rulePrice, "Couldn't work out what this rule costs.");
  if (state === null || state.kind === "loading")
    return <div className="skeleton h-36" aria-busy="true" aria-label="Working out what this rule costs" />;
  if (state.kind === "error") return <p className="text-[13.5px] text-muted">{state.message}</p>;
  const { rows, amount_from } = state.value;
  return (
    <div className="space-y-2">
      <p className="text-[13px] font-semibold text-muted">What it would change in the plan Kako proposed</p>
      <div className="overflow-x-auto">
        <table className="num w-full text-[13.5px] sm:text-[14px]">
          <thead>
            <tr className="text-left text-[12.5px] text-muted">
              <th scope="col" className="py-1.5 pr-3 font-medium">
                <span className="sr-only">What changes</span>
              </th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium sm:px-3">Kako&rsquo;s plan</th>
              <th scope="col" className="py-1.5 pl-2 text-right font-medium sm:pl-3">With this rule</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.title} className="border-t border-line">
                <th scope="row" className="py-2 pr-3 text-left font-normal">{r.title}</th>
                <td className="px-2 py-2 text-right whitespace-nowrap text-muted sm:px-3">{r.without}</td>
                <td
                  className={`py-2 pl-2 text-right font-semibold whitespace-nowrap sm:pl-3 ${
                    r.better === null ? "" : r.better ? "text-emerald" : "text-rose"
                  }`}
                >
                  {r.kept}
                  <span className="sr-only">{r.better === null ? ", the same" : r.better ? ", better" : ", worse"}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[13px] text-muted">{amount_from}</p>
    </div>
  );
}

function WaitingCard({ proposal: p, all }: { proposal: Proposal; all: Proposal[] }) {
  const { household, speakerId, noteChange } = useShell();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [refusing, setRefusing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const titleId = useId();

  const people = household.kind === "ready" ? household.value.people : [];
  const speaker = people.find((x) => x.id === speakerId);
  const isAdult = speaker?.role === "adult";
  const share = noticedKind(p) === "share";
  const doubt = noticedKind(p) === "doubt" || noticedKind(p) === "broken";
  const words = said(p);
  const months = monthsBehind(p);
  const page = pageShared(p);

  const decide = async (action: "approve" | "reject", because = "") => {
    if (!speakerId || busy) return;
    setBusy(action);
    setError(null);
    try {
      await api.decide(action, [p.id], speakerId, share && action === "approve", because);
      noteChange();
    } catch (e) {
      if (!(e instanceof ApiError)) console.error("Deciding failed", e);
      setError(e instanceof ApiError ? e.message : "The decision wasn't saved.");
      setBusy(null);
    }
  };

  return (
    <section aria-labelledby={titleId} className="panel edge-gold space-y-4" data-kind={noticedKind(p)}>
      <div className="space-y-2">
        <p className="flex flex-wrap items-center gap-2">
          <span className="chip chip-gold">{kindLabel(p)}</span>
          {p.change?.from_day && !share && (
            <span className="num text-[13px] text-muted">from {p.change.from_day}</span>
          )}
        </p>
        <h3 id={titleId} className="text-[19px] leading-snug font-semibold text-balance md:text-[21px]">
          {statement(p, all)}
        </h3>
        {p.change?.rule && p.change.before && p.change.after && (
          <p className="num text-[14px] text-muted">
            Today the rule says {p.change.before}. A yes makes it {p.change.after}.
          </p>
        )}
      </div>

      {words.length > 0 && (
        <div className="space-y-2.5">
          <p className="text-[13px] font-semibold text-muted">
            {words.length === 1 ? "What you said" : `What you said, ${words.length} times`}
          </p>
          <ul className="space-y-3">
            {words.map((w, n) => (
              <li key={n} className="quote">
                <q className="block text-[14px] text-fg">{w.words}</q>
                <span className="num mt-0.5 flex flex-wrap items-center gap-x-1.5">
                  {[w.by, w.where, w.on && formatDay(w.on)].filter(Boolean).join(" · ")}
                  {w.href && (
                    <Link
                      href={w.href}
                      className="inline-flex items-center gap-0.5 font-semibold text-teal hover:underline"
                      aria-label={`Open where ${w.by ?? "someone"} said it${w.where ? `, ${w.where}` : ""}`}
                    >
                      Open
                      <ArrowUpRight className="size-3.5" aria-hidden />
                    </Link>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {months && (
        <div className="space-y-4">
          <MonthsPicture {...months} />
          <p className="text-[14px]">{p.explanation}</p>
        </div>
      )}

      {noticedKind(p) === "rule" && <RulePrice id={p.id} />}

      {page && (
        <div className="space-y-2">
          <p className="text-[13px] font-semibold text-muted">What would be shared, word for word</p>
          <pre className="num max-h-[30rem] overflow-auto rounded-xl border border-line bg-raised px-4 py-3 font-sans text-[13.5px] leading-6 whitespace-pre-wrap">
            {page}
          </pre>
        </div>
      )}

      <p className="text-[13px] text-muted">{whatYesDoes(p)}</p>
      {error && (
        <p role="alert" className="text-sm text-rose">
          {error}
        </p>
      )}
      {refusing ? (
        <WhyNot
          action={doubt ? "No, keep it" : "No"}
          busy={busy !== null}
          onNo={(why) => decide("reject", why)}
          onBack={() => setRefusing(false)}
        />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {share && !confirming ? (
            <button type="button" className="btn" disabled={!isAdult || busy !== null} onClick={() => setConfirming(true)}>
              <Share2 className="size-4" aria-hidden />
              Share it
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!isAdult || busy !== null}
              onClick={() => decide("approve")}
            >
              {busy === "approve" ? (
                <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
              ) : (
                <Check className="size-4" aria-hidden />
              )}
              {page ? "Yes, share this page" : share ? "Yes, share it for good" : doubt ? "Yes, it's over" : months ? "Yes, use it" : "Yes, keep it"}
            </button>
          )}
          <button type="button" className="btn" disabled={!isAdult || busy !== null} onClick={() => setRefusing(true)}>
            <X className="size-4" aria-hidden />
            {doubt ? "No, keep it" : "No"}
          </button>
          {speaker && !isAdult && (
            <span className="text-[13px] text-muted">Only an adult can decide. Choose who is deciding above.</span>
          )}
        </div>
      )}
    </section>
  );
}

function DecidedRow({ proposal: p, all }: { proposal: Proposal; all: Proposal[] }) {
  const share = noticedKind(p) === "share";
  const yes = p.status === "approved";
  const doubt = noticedKind(p) === "doubt" || noticedKind(p) === "broken";
  const label = doubt && p.status !== "expired" ? (yes ? "Ended" : "Kept") : yes ? (share ? "Shared" : "Kept") : p.status === "rejected" ? "Turned down" : "Expired";
  return (
    <li className="flex flex-col gap-1.5 py-3.5 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
      <div className="min-w-0">
        <p className={`text-[14px] ${yes ? "" : "text-muted"}`}>{statement(p, all)}</p>
        <p className="num text-[13px] text-muted">
          {[isLessonShare(p) ? "With the family" : share ? "With every agent" : kindLabel(p), p.decided_by, p.decided_at && decidedDay(p.decided_at)].filter(Boolean).join(" · ")}
        </p>
        {p.rejected_because && <q className="quote mt-1.5 block text-[13.5px] text-fg">{p.rejected_because}</q>}
      </div>
      <span className={`chip shrink-0 ${yes ? "chip-emerald" : p.status === "rejected" && !doubt ? "chip-rose" : ""}`}>
        {label}
      </span>
    </li>
  );
}

function NoticedSkeleton() {
  return (
    <>
      <TopBar phoneOnly />
      <main className="min-h-0 flex-1 overflow-y-auto" aria-busy="true" aria-label="Loading what Kako noticed">
        <div className="mx-auto w-full max-w-3xl space-y-6 px-4 pt-8 md:px-8 md:pt-12">
          <div className="skeleton h-10 w-72 max-w-full" />
          <div className="skeleton h-56" />
          <div className="skeleton h-40" />
        </div>
      </main>
    </>
  );
}
