"use client";

import { ArrowRight, CircleAlert, CirclePause, CircleX, Play, RefreshCw } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { AcceptOption } from "@/components/accept-option";
import type { Loaded } from "@/components/app-shell";
import { AnswerLabels, CalculationCard, ScenarioCard, SourceChips } from "@/components/answer-parts";
import { ApprovalCard } from "@/components/approval-card";
import { BillCard } from "@/components/bill-ways";
import { BeforeAfter, ComparePanels, useCompare, useMonthsOpen } from "@/components/compare-view";
import { OptionsTried, useOptionsTried } from "@/components/options-tried";
import { PlansTriedCard } from "@/components/plans-tried";
import { LiveWorking, Working } from "@/components/working";
import { worthAsking } from "@/lib/options-tried";
import { blocks, bolded, optionParts, parseChange, splitLabel } from "@/lib/text";
import { goesOnFrom, whyItStopped } from "@/lib/turns";
import type {
  KeptTurn,
  Option,
  PlanSummary,
  Proposal,
  Replan,
  Resolution,
  Step,
  StoppedTurn,
  TurnAnswer,
} from "@/lib/types";
import { listOf } from "@/lib/working";
import { initials } from "@/lib/words";

/** The household's message: on the right, in a raised bubble, with who wrote it. */
export function PersonMessage({ name, text }: { name: string | null; text: string }) {
  return (
    <div className="ml-auto flex max-w-[85%] flex-col items-end gap-1.5">
      <p className="flex items-center gap-2 text-xs font-semibold text-muted">
        {name ?? "Someone in the household"}
        <span
          className="grid size-6 place-items-center rounded-full border border-line-strong bg-raised text-[11px] text-fg"
          aria-hidden
        >
          {name ? initials(name) : "?"}
        </span>
      </p>
      <div className="bubble-person whitespace-pre-wrap">{text}</div>
    </div>
  );
}

/** One line of a reply, with its `**bold**` as bold. */
function Line({ text }: { text: string }) {
  return bolded(text).map((part, i) =>
    part.bold ? <strong key={i} className="font-semibold">{part.text}</strong> : part.text,
  );
}

export function Text({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={`space-y-3 ${className}`}>
      {blocks(text).map((b, i) =>
        b.kind === "p" ? (
          <p key={i}><Line text={b.text} /></p>
        ) : (
          <ul key={i} className="list-disc space-y-1 pl-5 marker:text-muted">
            {b.items.map((item, j) => (
              <li key={j}><Line text={item} /></li>
            ))}
          </ul>
        ),
      )}
    </div>
  );
}

function OptionCard({
  option,
  compared,
  accept,
}: {
  option: Option;
  compared?: ReactNode;
  accept?: ReactNode;
}) {
  const { letter, words } = optionParts(option.label);
  return (
    <article className="panel flex min-w-0 flex-col gap-3.5" aria-label={`Option ${option.label}`}>
      <header className="flex items-start gap-3">
        {letter && (
          <span className="display grid size-8 shrink-0 place-items-center rounded-lg border border-line-strong bg-raised text-[15px]">
            {letter}
          </span>
        )}
        <div className="min-w-0 flex-1">
          <h3 className="display text-[16px] leading-snug">{words}</h3>
          {option.recommended && (
            <span className="chip chip-emerald chip-dot mt-1.5">Recommended</span>
          )}
        </div>
      </header>
      <p className="text-[14px] text-fg/90">{option.summary}</p>
      {option.allocations.length > 0 && (
        <table className="num w-full text-[14px]">
          <caption className="eyebrow pb-1.5 text-left">Each month</caption>
          <tbody>
            {option.allocations.map((a) => (
              <tr key={a.entity} className="border-t border-line">
                <th scope="row" className="py-1.5 pr-3 text-left font-normal text-muted">
                  {a.name}
                </th>
                <td className="py-1.5 text-right font-semibold">{a.shown}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {compared}
      <SourceChips sources={option.sources} />
      {option.specialists.length > 0 && (
        <p className="mt-auto text-xs text-muted">
          From the {listOf(option.specialists)}{" "}
          {option.specialists.length === 1 ? "specialist" : "specialists"}
        </p>
      )}
      {accept}
    </article>
  );
}

function ResolutionPanel({ resolution }: { resolution: Resolution }) {
  return (
    <section className="panel space-y-3 text-[14px]" aria-label="How the proposals were reconciled">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="display text-[16px]">How Kako weighed the proposals</h3>
        {resolution.conflicts.map((c) => (
          <span key={c} className="chip chip-rose chip-dot">
            {c}
          </span>
        ))}
      </div>
      {resolution.described.length > 0 && (
        <ul className="list-disc space-y-1 pl-5 text-muted marker:text-muted">
          {resolution.described.map((d, i) => (
            <li key={i}>{d}</li>
          ))}
        </ul>
      )}
      {resolution.splits.length > 0 && (
        <div>
          <p className="eyebrow mb-1.5">Splits tried on the engine</p>
          <ul className="flex flex-wrap gap-1.5">
            {resolution.splits.map((s) => {
              const fits = s.endsWith(": fits");
              return (
                <li key={s} className={`chip chip-dot font-mono text-[12px] ${fits ? "chip-emerald" : "chip-rose"}`}>
                  {s}
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {(resolution.chosen || resolution.rejected) && (
        <p className="flex flex-wrap items-center gap-2">
          {resolution.chosen && <span className="chip chip-emerald chip-dot">Chosen: {resolution.chosen}</span>}
          {resolution.rejected && <span className="chip chip-rose chip-dot">Rejected: {resolution.rejected}</span>}
        </p>
      )}
      <p>{resolution.reason}</p>
    </section>
  );
}

function ReplanPanel({ replan }: { replan: Replan }) {
  const revisit = replan.because.map(splitLabel).filter((l) => l.label === "To revisit");
  const facts = replan.because.map(splitLabel).filter((l) => l.label === null);
  return (
    <section className="panel edge edge-orange space-y-4 text-[14px]" aria-label="What changed">
      <div>
        <h3 className="display text-[16px]">What changed</h3>
        <p className="mt-0.5 text-[13px] text-muted">Since {replan.since}</p>
      </div>
      <ul className="space-y-1.5">
        {replan.what_changed.map((line, i) => {
          const parts = parseChange(line);
          return (
            <li key={i} className="num flex flex-wrap items-baseline gap-x-2">
              <span className="size-1.5 translate-y-[-2px] rounded-full bg-orange" aria-hidden />
              {parts ? (
                <>
                  <span className="text-muted">{parts.label}:</span>
                  <s className="text-muted decoration-[1.5px]">{parts.before}</s>
                  <span className="text-muted" aria-hidden>
                    →
                  </span>
                  <span className="font-semibold">{parts.after}</span>
                </>
              ) : (
                <span>{line}</span>
              )}
            </li>
          );
        })}
      </ul>
      {replan.why && (
        <div>
          <h4 className="eyebrow mb-1">Why</h4>
          <p>{replan.why}</p>
        </div>
      )}
      {revisit.length > 0 && (
        <div className="space-y-2">
          <h4 className="eyebrow">Decisions to revisit</h4>
          <ul className="space-y-1.5">
            {revisit.map((r, i) => (
              <li key={i} className="flex flex-col items-start gap-1 sm:flex-row sm:gap-2">
                <span className="chip chip-gold chip-dot shrink-0">To revisit</span>
                <span className="min-w-0">{r.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {facts.length > 0 && (
        <details className="text-[13px]">
          <summary className="cursor-pointer text-muted hover:text-fg">
            The facts behind it ({facts.length})
          </summary>
          <ul className="num mt-2 space-y-1 text-muted">
            {facts.map((f, i) => (
              <li key={i}>{f.text}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

/** Kako's answer: unboxed text with its labels, then any scenario or sum it worked out, options, how a conflict ended, what changed, the changes
 * waiting for a yes, what it rests on, and "show the working". Every number in it came from the engine and passed
 * the number check; any the check couldn't match is flagged where it is shown. */
export function KakoAnswer({
  answer,
  steps,
  proposals,
  plans,
  onDecided,
}: {
  answer: TurnAnswer;
  steps: Step[];
  proposals: Loaded<Proposal[]>;
  plans: PlanSummary[];
  onDecided: () => void;
}) {
  // Each option beside today's plan, worked out by the engine for the plan this turn proposed.
  const planId = answer.options.length > 0 ? (answer.plan?.id ?? null) : null;
  const compared = useCompare(planId);
  const tried = useOptionsTried(planId);
  const months = useMonthsOpen();
  const plan = plans.find((p) => p.id === answer.plan?.id);
  return (
    <div className="flex">
      <div className="min-w-0 flex-1 space-y-4">
        {/* No avatar or name over an answer, as in ChatGPT (Pim, Nov 25): said for screen readers only. */}
        <p className="sr-only">Kako:</p>
        <Text text={answer.reply} className="text-[15px] leading-7" />
        <AnswerLabels labels={answer.labels ?? []} />
        {answer.flagged.length > 0 && (
          <div role="note" className="flex gap-2 rounded-xl border border-rose/40 bg-rose-soft px-3 py-2 text-[13.5px] text-rose">
            <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            <p>
              The number check couldn&rsquo;t match{" "}
              {answer.flagged.map((f, i) => (
                <span key={i}>
                  {i > 0 && ", "}
                  <b className="num">{f.text}</b> ({f.where})
                </span>
              ))}{" "}
              to any figure, fact or amount you said. Treat {answer.flagged.length === 1 ? "it" : "them"} with care.
            </p>
          </div>
        )}
        {(answer.scenarios ?? []).map((sc) => (
          <ScenarioCard key={sc.what_if} scenario={sc} />
        ))}
        {(answer.calculations ?? []).length > 0 && (
          <div className="grid gap-3 sm:grid-cols-2">
            {(answer.calculations ?? []).map((c) => (
              <CalculationCard key={c.ref} calculation={c} />
            ))}
          </div>
        )}
        {(answer.bills ?? []).map((bill) => (
          <BillCard key={bill.ref} bill={bill} sessionId={answer.session_id} seed={answer.seed} />
        ))}
        {(answer.tries ?? []).map((t) => (
          <PlansTriedCard key={t.ref} tried={t} sessionId={answer.session_id} seed={answer.seed} />
        ))}
        {answer.options.length > 0 && (
          <div className={`grid gap-3 ${answer.options.length > 1 ? "lg:grid-cols-2" : ""}`}>
            {answer.options.map((o) => (
              <OptionCard
                key={o.label}
                option={o}
                compared={<BeforeAfter state={compared} label={o.label} months={months} />}
                accept={
                  <AcceptOption
                    plan={plan}
                    label={o.label}
                    gain={tried?.kind === "ready" ? worthAsking(tried.value, o.label) : null}
                    onAccepted={onDecided}
                  />
                }
              />
            ))}
          </div>
        )}
        <ComparePanels state={compared} months={months} />
        {compared?.kind !== "error" && <OptionsTried state={tried} />}
        {answer.plan && (
          <Link
            href={`/plans/${answer.plan.id}`}
            className="group inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-teal hover:underline"
          >
            Plan v{answer.plan.version}: why, down to the facts, and the number check
            <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
          </Link>
        )}
        {answer.replan && <ReplanPanel replan={answer.replan} />}
        {answer.resolution && <ResolutionPanel resolution={answer.resolution} />}
        {[
          answer.changes.filter((c) => c.kind !== "lesson"),
          ...answer.changes.filter((c) => c.kind === "lesson").map((c) => [c]),
        ].map(
          (changes) =>
            changes.length > 0 && (
              <ApprovalCard
                key={changes[0].proposal_id}
                changes={changes}
                proposals={proposals}
                onDecided={onDecided}
              />
            ),
        )}
        {answer.not_proposed.length > 0 && (
          <div role="note" className="rounded-xl border border-rose/40 bg-rose-soft px-3 py-2 text-[13.5px] text-rose">
            <p className="font-semibold">Kako couldn&rsquo;t hold these for your yes:</p>
            <ul className="mt-1 list-disc pl-5">
              {answer.not_proposed.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          </div>
        )}
        <SourceChips sources={answer.sources ?? []} title="What this answer rests on" />
        <Working steps={steps} answer={answer} />
      </div>
    </div>
  );
}

export function KeptTurnView({
  turn,
  proposals,
  plans,
  onDecided,
}: {
  turn: KeptTurn;
  proposals: Loaded<Proposal[]>;
  plans: PlanSummary[];
  onDecided: () => void;
}) {
  return (
    <div className="space-y-6">
      <PersonMessage name={turn.said_by?.display_name ?? null} text={turn.message} />
      <KakoAnswer
        answer={turn.answer}
        steps={turn.steps}
        proposals={proposals}
        plans={plans}
        onDecided={onDecided}
      />
    </div>
  );
}

/** A turn that stopped before it was answered: why, what it can go on from, and going on. */
export function StoppedTurnView({
  name,
  stopped,
  onFinish,
}: {
  name: string | null;
  stopped: StoppedTurn;
  onFinish: () => void;
}) {
  return (
    <div className="space-y-6">
      <PersonMessage name={name} text={stopped.message} />
      <section className="panel edge edge-gold space-y-3 text-sm" aria-label="A turn that stopped">
        <h3 className="display flex items-center gap-2 text-[16px]">
          <CirclePause className="size-4 shrink-0 text-gold" aria-hidden />
          Kako stopped before it could answer
        </h3>
        <p className="text-muted">{whyItStopped(stopped)}</p>
        <p>{goesOnFrom(stopped)}</p>
        {stopped.can_finish && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <button type="button" className="btn btn-primary px-3 py-1.5 text-sm" onClick={onFinish}>
              <Play className="size-3.5" aria-hidden />
              Finish this answer
            </button>
            <span className="text-xs text-muted">Or send another message, and Kako leaves this one.</span>
          </div>
        )}
      </section>
    </div>
  );
}

/** A turn on its way: the message, then the agents' steps as they come, or why it stopped. */
export function PendingTurnView({
  name,
  message,
  steps,
  away,
  error,
  onRetry,
  onDismiss,
}: {
  name: string | null;
  message: string;
  steps: Step[];
  away?: boolean;
  error?: string;
  onRetry: () => void;
  onDismiss: () => void;
}) {
  return (
    <div className="space-y-6">
      <PersonMessage name={name} text={message} />
      <div className="flex">
        <div className="min-w-0 flex-1 space-y-3">
          <p className="sr-only">Kako:</p>
          {error ? (
            <div role="alert" className="panel edge edge-rose space-y-3 text-sm">
              <p className="flex items-start gap-2 text-rose">
                <CircleX className="mt-0.5 size-4 shrink-0" aria-hidden />
                {error}
              </p>
              <div className="flex gap-2">
                <button type="button" className="btn px-3 py-1.5 text-sm" onClick={onRetry}>
                  <RefreshCw className="size-3.5" aria-hidden />
                  Try again
                </button>
                <button type="button" className="btn btn-ghost px-3 py-1.5 text-sm" onClick={onDismiss}>
                  Dismiss
                </button>
              </div>
            </div>
          ) : (
            <LiveWorking steps={steps} away={away} />
          )}
        </div>
      </div>
    </div>
  );
}
