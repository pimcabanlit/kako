"use client";

import { X } from "lucide-react";
import { type FormEvent, type PointerEvent, useEffect, useState } from "react";

import { useWidth } from "@/components/chart-width";
import { Field, PickBox, TextBox } from "@/components/form-field";
import { Failed, failure } from "@/components/plan-view";
import { Section } from "@/components/section";
import { api } from "@/lib/api";
import {
  type Asked,
  holdsFrom,
  nearestDot,
  sameWords,
  type SpotDot,
  spotChart,
  stops,
  triedIn,
  typedBill,
  USUAL,
} from "@/lib/every-plan";
import { fullMonth } from "@/lib/goal-date";
import { formatDay } from "@/lib/text";
import type { EveryPlan, PlanSpot, TriedPlan } from "@/lib/types";
import { plural } from "@/lib/working";

/** A turn of a session whose answer tried every plan: where to read the bill and the pause. */
export type FromSession = { session: string; turn: string | null; tried: string | null };
type Found =
  | { kind: "loading" }
  | { kind: "ready"; value: EveryPlan }
  | { kind: "error"; message: string };

/** Every plan code can try, beside today's: the few worth reading, each month that could go wrong
 * under each of them, and all of them on one chart. Every date, amount and count is the engine's.
 * Opened from an answer in a session, it tries the bill and the pause that answer did. */
export function EveryPlanView({ goal, from }: { goal: string; from: FromSession | null }) {
  const [asked, setAsked] = useState<Asked | null>(from ? null : USUAL); // null: still reading the session
  const [attempt, setAttempt] = useState(0);
  const [found, setFound] = useState<Found>({ kind: "loading" });
  const [last, setLast] = useState<EveryPlan | null>(null); // stays while another bill is tried

  const [session, turn, tried] = [from?.session, from?.turn ?? null, from?.tried ?? null];
  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    api.turns(session, controller.signal).then(
      ({ turns }) => setAsked(triedIn(turns, turn, tried) ?? USUAL),
      () => {
        if (!controller.signal.aborted) setAsked(USUAL); // the screen still says what it tried
      },
    );
    return () => controller.abort();
  }, [session, turn, tried]);

  useEffect(() => {
    if (asked === null) return;
    const controller = new AbortController();
    api.everyPlan(asked.bill, asked.without, controller.signal).then(
      (value) => {
        setFound({ kind: "ready", value });
        setLast(value);
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setFound({ kind: "error", message: failure(error, "every plan") });
      },
    );
    return () => controller.abort();
  }, [asked, attempt]);

  const again = (next: Asked) => {
    setFound({ kind: "loading" });
    setAsked(next);
  };
  if (last === null) {
    if (found.kind === "error")
      return (
        <Failed
          message={found.message}
          onRetry={() => {
            setFound({ kind: "loading" });
            setAttempt((n) => n + 1);
          }}
        />
      );
    return (
      <div className="space-y-4" aria-busy="true" aria-label="Trying every plan">
        <p className="text-[14px] text-muted">Trying every plan, month by month…</p>
        <div className="skeleton h-24" />
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="skeleton h-60" />
          <div className="skeleton h-60" />
        </div>
      </div>
    );
  }
  const busy = found.kind === "loading";
  return (
    <div className="space-y-8">
      <Ask found={last} busy={busy} error={found.kind === "error" ? found.message : null} onAsk={again} />
      <div className={`space-y-8 transition-opacity ${busy ? "opacity-50" : ""}`} aria-busy={busy}>
        <Plans found={last} goal={goal} />
        <Months found={last} />
        <Chart found={last} goal={goal} />
        <p className="max-w-3xl text-[13px] text-muted">
          These are counts of the bad months tried, not how likely one is. A plan comes up short when
          the savings run out; a family that would borrow, or spend less that month, does better than
          this says.
        </p>
      </div>
    </div>
  );
}

// --- What to try ---------------------------------------------------------------------------------

function Ask({
  found,
  busy,
  error,
  onAsk,
}: {
  found: EveryPlan;
  busy: boolean;
  error: string | null;
  onAsk: (asked: Asked) => void;
}) {
  const [bill, setBill] = useState(typedBill(found.bill));
  const [without, setWithout] = useState(found.without);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onAsk({ bill, without });
  };
  return (
    <div className="space-y-4">
      <p className="max-w-3xl text-[14.5px] leading-6">{found.words}</p>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <Field label="A bill nobody planned" className="w-44">
          <TextBox
            before="₱"
            inputMode="decimal"
            maxLength={20}
            value={bill}
            onChange={(e) => setBill(e.target.value)}
            className="num"
          />
        </Field>
        {found.pay && (
          <Field label={`${found.pay} stops for`} className="w-44">
            <PickBox value={without} onChange={(e) => setWithout(Number(e.target.value))}>
              {stops(found.without).map((n) => (
                <option key={n} value={n}>
                  {n === 0 ? "It never stops" : plural(n, "month")}
                </option>
              ))}
            </PickBox>
          </Field>
        )}
        <button type="submit" className="btn h-10" disabled={busy}>
          {busy ? "Trying…" : "Try every plan again"}
        </button>
      </form>
      {error && (
        <p role="alert" className="text-[13.5px] text-rose">
          {error}
        </p>
      )}
    </div>
  );
}

// --- The plans worth reading ---------------------------------------------------------------------

function Plans({ found, goal }: { found: EveryPlan; goal: string }) {
  return (
    <Section title="Today's plan, and the best of the rest" note={found.beaten}>
      <ul className={`grid gap-4 ${found.shown.length > 2 ? "lg:grid-cols-3" : "lg:grid-cols-2"}`}>
        {found.shown.map((p) => (
          <PlanCard key={p.title} plan={p} bad={found.bad} goal={goal} />
        ))}
      </ul>
    </Section>
  );
}

function PlanCard({ plan, bad, goal }: { plan: TriedPlan; bad: number; goal: string }) {
  return (
    <li className={`panel flex flex-col gap-4 p-6 ${plan.plan === null ? "edge edge-emerald" : ""}`}>
      <div className="space-y-1.5">
        <p className="eyebrow">{plan.title}</p>
        <p className="text-[16px] leading-6 font-semibold">{plan.plan ?? "What the household agreed"}</p>
      </div>
      <div>
        <p className="display text-[30px] leading-tight">
          {plan.short} <span className="text-[17px] text-muted">of {bad}</span>
        </p>
        <p className="text-[13.5px] text-muted">bad months in which the savings run out</p>
      </div>
      <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1.5 text-[14px]">
        <dt className="text-muted">{goal}</dt>
        <dd className="num text-right font-medium">{plan.on ? formatDay(plan.on) : "Never"}</dd>
        <dt className="text-muted">Interest until then</dt>
        <dd className="num text-right font-medium">{plan.interest}</dd>
        {plan.latest && (
          <>
            <dt className="text-muted">At the latest, after a bad month it gets through</dt>
            <dd className="num text-right font-medium">{formatDay(plan.latest)}</dd>
          </>
        )}
      </dl>
      {plan.why_not && <p className="text-[13.5px] text-rose">{plan.why_not}</p>}
      {plan.beside && (
        <p className="text-[14px]">
          <span className="text-muted">Beside today&apos;s plan: </span>
          {plan.beside}
        </p>
      )}
      {plan.how && (
        <details className="mt-auto text-[13.5px]">
          <summary className="cursor-pointer font-medium text-teal">How to follow it</summary>
          <p className="mt-2 leading-6 text-muted">{plan.how}</p>
        </details>
      )}
    </li>
  );
}

// --- Each month that could go wrong --------------------------------------------------------------

/** One row a plan under each way a month can go wrong, one square a month: whether the savings hold
 * if it comes then. */
function Months({ found }: { found: EveryPlan }) {
  const ways = found.shown[0]?.strips ?? [];
  if (ways.length === 0 || found.months.length === 0) return null; // everything is done already
  return (
    <Section
      title="If it went wrong that month"
      note="One square for each month it could come in. Each is worked out on its own, from today to the end."
    >
      <div className="panel space-y-7">
        <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-[13px] text-muted">
          <li className="flex items-center gap-2">
            <Square short label="" /> The savings run out
          </li>
          <li className="flex items-center gap-2">
            <Square short={false} label="" /> They hold
          </li>
        </ul>
        {ways.map((way, i) => (
          <div key={way.title} className="space-y-3">
            <h3 className="text-[14.5px] font-semibold">{way.title}</h3>
            <ul className="space-y-3">
              {found.shown.map((p) => {
                const strip = p.strips[i];
                if (!strip) return null;
                return (
                  <li key={p.title} className="grid items-center gap-x-5 gap-y-1.5 md:grid-cols-[11rem_minmax(0,1fr)_12rem]">
                    <p className="text-[13.5px] text-muted">{p.title}</p>
                    <div className="flex gap-[3px]" role="img" aria-label={`${p.title}: short in ${strip.short.filter(Boolean).length} of ${strip.short.length} months. ${holdsFrom(strip, found.months)}.`}>
                      {strip.short.map((short, m) => (
                        <Square
                          key={found.months[m]}
                          short={short}
                          label={`${fullMonth(found.months[m] ?? "")}: ${short ? "the savings run out" : "they hold"}`}
                          wide
                        />
                      ))}
                    </div>
                    <p className="text-[13.5px]">{holdsFrom(strip, found.months)}</p>
                  </li>
                );
              })}
            </ul>
            <div className="hidden gap-x-5 md:grid md:grid-cols-[11rem_minmax(0,1fr)_12rem]" aria-hidden>
              <span />
              <div className="num flex justify-between text-[12px] text-muted">
                <span>{fullMonth(found.months[0] ?? "")}</span>
                <span>{fullMonth(found.months[found.months.length - 1] ?? "")}</span>
              </div>
              <span />
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

function Square({ short, label, wide = false }: { short: boolean; label: string; wide?: boolean }) {
  return (
    <span
      title={label || undefined}
      className={`flex h-6 items-center justify-center rounded-[5px] border ${wide ? "min-w-0 flex-1" : "w-6 shrink-0"} ${
        short ? "border-rose bg-rose-soft text-rose" : "border-emerald/30 bg-emerald-soft"
      }`}
    >
      {short && <X className="size-3.5 shrink-0" strokeWidth={2.5} aria-hidden />}
    </span>
  );
}

// --- All of them ---------------------------------------------------------------------------------

const HEIGHT = 340;
const PAD = { left: 44, right: 20, top: 18, bottom: 46 };

function toneOf(dot: PlanSpot): string {
  if (dot.today) return "var(--emerald)";
  return dot.picked ? "var(--fg)" : "var(--chart-unplanned)";
}

function Chart({ found, goal }: { found: EveryPlan; goal: string }) {
  const [box, width] = useWidth();
  const [over, setOver] = useState<SpotDot | null>(null);
  const chart =
    width > 0
      ? spotChart(found.spots, { left: PAD.left, right: width - PAD.right, top: PAD.top, bottom: HEIGHT - PAD.bottom })
      : null;
  if (found.spots.length === 0) return null;
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const at = event.currentTarget.getBoundingClientRect();
    if (chart) setOver(nearestDot(chart, event.clientX - at.left, event.clientY - at.top));
  };
  const named = chart?.dots.filter((d) => d.today || d.picked) ?? [];
  return (
    <Section title={`All ${found.plans} plans`} note={`${found.days} Further left costs less interest; lower comes up short in fewer bad months.`}>
      <div className="panel space-y-3">
        <ul className="flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted">
          <Key colour="var(--emerald)" label="Your plan today" />
          <Key colour="var(--fg)" label="The plans above" />
          <Key colour="var(--chart-unplanned)" label="Every other plan; a larger dot is more plans that come out the same" />
        </ul>
        <div ref={box} className="relative w-full" style={{ height: HEIGHT }}>
          {chart && (
            <svg
              width={width}
              height={HEIGHT}
              role="img"
              aria-label={`Every plan by the interest it pays and the bad months it comes up short in, out of ${found.bad}. All of them are in the table below.`}
              className="block touch-pan-y overflow-visible"
              onPointerMove={move}
              onPointerLeave={() => setOver(null)}
            >
              {chart.yTicks.map((t) => (
                <g key={t.at}>
                  <line x1={PAD.left} x2={width - PAD.right} y1={t.at} y2={t.at} stroke="var(--line)" />
                  <text x={PAD.left - 10} y={t.at + 4} textAnchor="end" className="num fill-muted text-[11.5px]">
                    {t.label}
                  </text>
                </g>
              ))}
              {chart.xTicks.map((t) => (
                <text key={t.label} x={t.at} y={HEIGHT - PAD.bottom + 18} textAnchor="middle" className="num fill-muted text-[11.5px]">
                  {t.label}
                </text>
              ))}
              <text x={PAD.left} y={HEIGHT - 6} className="fill-muted text-[12px]">
                Interest until it is done
              </text>
              <text x={0} y={8} className="fill-muted text-[12px]">
                Bad months short, of {found.bad}
              </text>
              {chart.dots.map((d) => (
                <circle
                  key={`${d.today}-${d.interest}-${d.short}-${d.on}`}
                  cx={d.x}
                  cy={d.y}
                  r={d.r}
                  fill={toneOf(d)}
                  stroke="var(--surface)"
                  strokeWidth={2}
                />
              ))}
              {named.map((d) => (
                <DotName key={`${d.today}-${d.x}-${d.y}`} dot={d} width={width} />
              ))}
              {over && (
                <circle cx={over.x} cy={over.y} r={over.r + 3} fill="none" stroke="var(--fg)" strokeWidth={1.5} pointerEvents="none" />
              )}
            </svg>
          )}
          {chart && over && <Tip dot={over} width={width} bad={found.bad} goal={goal} />}
        </div>
        <Table found={found} goal={goal} />
      </div>
    </Section>
  );
}

/** A plan's name to the left of its dot, where a cheaper plan just as steady would be and none is;
 * under it when there is no room. */
function DotName({ dot, width }: { dot: SpotDot; width: number }) {
  const name = dot.today ? "Today" : (dot.picked ?? "");
  const wide = name.length * 7;
  const fits = dot.x - dot.r - 7 - wide > PAD.left;
  return (
    <text
      x={fits ? dot.x - dot.r - 7 : Math.max(Math.min(dot.x - dot.r, width - wide), 0)}
      y={fits ? dot.y + 4 : dot.y + dot.r + 16}
      textAnchor={fits ? "end" : "start"}
      className="fill-fg text-[12px] font-semibold"
      style={{ paintOrder: "stroke", stroke: "var(--surface)", strokeWidth: 5, strokeLinejoin: "round" }}
    >
      {name}
    </text>
  );
}

function Tip({ dot, width, bad, goal }: { dot: SpotDot; width: number; bad: number; goal: string }) {
  const same = sameWords(dot);
  return (
    <div
      className="pointer-events-none absolute z-[1] w-64 rounded-xl border border-line-strong bg-surface px-3 py-2 text-[13px] shadow-lg"
      style={{
        top: Math.min(dot.y + 14, HEIGHT - 130),
        ...(dot.x > width / 2 ? { right: width - dot.x + 12 } : { left: dot.x + 12 }),
      }}
    >
      <p className="font-semibold">{dot.plan}</p>
      {same && <p className="text-[12px] text-muted">{same}</p>}
      <p className="num mt-1">
        <strong className="font-semibold">{dot.interest_text}</strong> <span className="text-muted">interest</span>
      </p>
      <p className="num">
        <strong className="font-semibold">
          {dot.short} of {bad}
        </strong>{" "}
        <span className="text-muted">bad months short</span>
      </p>
      <p className="num">
        <strong className="font-semibold">{formatDay(dot.on)}</strong> <span className="text-muted">{goal}</span>
      </p>
    </div>
  );
}

/** The chart as a table: every place on it, the soonest first. */
function Table({ found, goal }: { found: EveryPlan; goal: string }) {
  const rows = [...found.spots.filter((s) => s.today), ...found.spots.filter((s) => !s.today)];
  return (
    <details className="text-[13.5px]">
      <summary className="cursor-pointer font-medium text-teal">Every plan in a table</summary>
      <div className="mt-3 max-h-96 overflow-auto rounded-xl border border-line">
        <table className="num w-full min-w-[640px] text-[13.5px]">
          <thead className="sticky top-0 bg-surface">
            <tr className="text-left text-[12.5px] text-muted">
              <th scope="col" className="px-4 py-2 font-medium">Plan</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Plans like it</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">{goal}</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Interest</th>
              <th scope="col" className="px-4 py-2 text-right font-medium">Short, of {found.bad}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={`${s.today}-${s.interest}-${s.short}-${s.on}`} className="border-t border-line">
                <th scope="row" className="px-4 py-1.5 text-left font-medium">
                  {s.plan}
                </th>
                <td className="px-3 py-1.5 text-right">{s.today ? "" : s.plans}</td>
                <td className="px-3 py-1.5 text-right whitespace-nowrap">{formatDay(s.on)}</td>
                <td className="px-3 py-1.5 text-right">{s.interest_text}</td>
                <td className="px-4 py-1.5 text-right">{s.short}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Key({ colour, label }: { colour: string; label: string }) {
  return (
    <li className="flex items-center gap-2">
      <span className="inline-block size-2.5 shrink-0 rounded-full" style={{ background: colour }} aria-hidden />
      {label}
    </li>
  );
}
