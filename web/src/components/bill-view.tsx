"use client";

import { Check, Lightbulb, LoaderCircle, Plus, Trash2, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { type Loaded, useShell } from "@/components/app-shell";
import { Disclaimer } from "@/components/composer";
import { Field, PickBox, TextBox, WordsBox } from "@/components/form-field";
import { LessonsView } from "@/components/lessons-view";
import { Dot, Ticks } from "@/components/month-line";
import { DecidingAs } from "@/components/noticed-view";
import { PageHeader, ViewChips } from "@/components/page-header";
import { failure } from "@/components/plan-view";
import { TermsFields } from "@/components/terms-fields";
import { TopBar } from "@/components/top-bar";
import { WORDS_MAX } from "@/lib/accept";
import { api, ApiError } from "@/lib/api";
import {
  asked,
  BILL_VIEWS,
  type BillForm,
  billHref,
  billViewOf,
  EMPTY,
  example,
  foundWords,
  KINDS,
  laterWords,
  lessonWords,
  missing,
  NAME_MAX,
  NO_TERMS,
  type OfferRow,
  OFFERS_MAX,
  paysWords,
  PLACE_MAX,
  sameBill,
  trackOfBill,
} from "@/lib/bill";
import { fullMonth, type Track } from "@/lib/goal-date";
import { bookHref } from "@/lib/shelf";
import { formatDay } from "@/lib/text";
import type { BillAsked, BillKind, BillScreen, BillWay, FoundLesson, Lessons } from "@/lib/types";

/** A bill that can't wait: each way to pay it, set beside the others by what it costs and the day it
 * brings the goal that waits, and the lessons the household keeps about the places it pays. */
export function BillView() {
  const router = useRouter();
  const view = billViewOf(useSearchParams().get("view"));
  const [lessons, setLessons] = useState<Loaded<Lessons>>({ kind: "loading" });
  const [form, setForm] = useState<BillForm>(EMPTY);
  const [shown, setShown] = useState<Shown | null>(null);

  const readLessons = useCallback(() => {
    const controller = new AbortController();
    api.lessons(controller.signal).then(
      (value) => setLessons({ kind: "ready", value }),
      (error: unknown) => {
        if (!controller.signal.aborted) setLessons({ kind: "error", message: failure(error, "the lessons") });
      },
    );
    return () => controller.abort();
  }, []);
  useEffect(() => readLessons(), [readLessons]);

  return (
    <>
      <TopBar phoneOnly />
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-5xl space-y-7 px-4 pt-8 pb-10 md:px-8 md:pt-12">
          <PageHeader
            title="A bill that can't wait"
            note="Every way to pay it, worked out month by month by Kako's engine. Looking saves nothing."
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <ViewChips
                label="Bill views"
                views={BILL_VIEWS}
                chosen={view}
                onChoose={(v) => router.replace(billHref(v), { scroll: false })}
              />
              <DecidingAs />
            </div>
          </PageHeader>
          <section role="tabpanel" id={`panel-${view}`} aria-labelledby={`tab-${view}`} className="space-y-8">
            {view === "pay" ? (
              <Compare
                form={form}
                setForm={setForm}
                shown={shown}
                setShown={setShown}
                sharing={lessons.kind === "ready" && lessons.value.sharing}
                onLessons={readLessons}
              />
            ) : (
              <LessonsView lessons={lessons} onChange={readLessons} />
            )}
          </section>
          <Disclaimer />
        </div>
      </main>
    </>
  );
}

/** What was asked, and the answer to exactly that. */
type Shown = { asked: BillAsked; screen: BillScreen };

// --- The form ------------------------------------------------------------------------------------

function Compare({
  form,
  setForm,
  shown,
  setShown,
  sharing,
  onLessons,
}: {
  form: BillForm;
  setForm: (form: BillForm) => void;
  shown: Shown | null;
  setShown: (shown: Shown) => void;
  sharing: boolean;
  onLessons: () => void;
}) {
  const { household } = useShell();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const compare = async (what: BillAsked) => {
    setBusy(true);
    setError(null);
    try {
      setShown({ asked: what, screen: await api.bill(what) });
    } catch (e) {
      setError(failure(e, "the ways to pay"));
    } finally {
      setBusy(false);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const gap = missing(form);
    if (gap) setError(gap);
    else void compare(asked(form));
  };
  const tryExample = () => {
    if (household.kind !== "ready") return;
    const first = example(household.value.as_of_date);
    setForm(first);
    void compare(asked(first));
  };

  const set = (change: Partial<BillForm>) => setForm({ ...form, ...change });
  const setOffer = (key: number, change: Partial<OfferRow>) =>
    set({ offers: form.offers.map((o) => (o.key === key ? { ...o, ...change } : o)) });
  const addOffer = () =>
    set({ offers: [...form.offers, { key: Math.max(0, ...form.offers.map((o) => o.key)) + 1, name: "", ...NO_TERMS }] });
  const stale = shown !== null && !sameBill(shown.asked, asked(form));

  return (
    <>
      <form onSubmit={submit} className="panel space-y-5">
        <div className="grid grid-cols-2 gap-4 md:grid-cols-[1fr_1fr_1fr_1.6fr]">
          <Field label="How much">
            <TextBox
              before="₱"
              inputMode="decimal"
              placeholder="70,000"
              className="num"
              value={form.amount}
              onChange={(e) => set({ amount: e.target.value })}
            />
          </Field>
          <Field label="When">
            <TextBox type="date" className="num" value={form.on} onChange={(e) => set({ on: e.target.value })} />
          </Field>
          <Field label="What for">
            <PickBox value={form.kind} onChange={(e) => set({ kind: e.target.value as BillKind })}>
              {KINDS.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.label}
                </option>
              ))}
            </PickBox>
          </Field>
          <Field label="Where">
            <TextBox
              placeholder="The hospital, school or company"
              maxLength={PLACE_MAX}
              value={form.place}
              onChange={(e) => set({ place: e.target.value })}
            />
          </Field>
        </div>

        <fieldset className="space-y-3">
          <legend className="text-[13px] font-semibold text-muted">What you were offered</legend>
          {form.offers.map((o) => (
            <div
              key={o.key}
              className="relative grid grid-cols-2 gap-3 rounded-xl border border-line p-3.5 md:grid-cols-[1.6fr_repeat(4,1fr)_auto] md:items-end md:border-0 md:p-0"
            >
              <Field label="Name" className="col-span-2 pr-10 md:col-span-1 md:pr-0">
                <TextBox
                  placeholder="Lending app"
                  maxLength={NAME_MAX}
                  value={o.name}
                  onChange={(e) => setOffer(o.key, { name: e.target.value })}
                />
              </Field>
              <TermsFields terms={o} onChange={(change) => setOffer(o.key, change)} />
              <button
                type="button"
                className="btn btn-ghost absolute top-3 right-3 h-10 px-2.5 text-muted md:static"
                aria-label={`Remove ${o.name.trim() || "this way"}`}
                onClick={() => set({ offers: form.offers.filter((x) => x.key !== o.key) })}
              >
                <Trash2 className="size-4" aria-hidden />
              </button>
            </div>
          ))}
          {form.offers.length < OFFERS_MAX && (
            <button type="button" className="btn btn-ghost -ml-2 px-2.5 text-teal" onClick={addOffer}>
              <Plus className="size-4" aria-hidden />
              Add a way to pay
            </button>
          )}
        </fieldset>

        {error && (
          <p role="alert" className="text-[13.5px] text-rose">
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line pt-4">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy && <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />}
            Compare
          </button>
          {shown === null && (
            <button type="button" className="btn btn-ghost" disabled={busy || household.kind !== "ready"} onClick={tryExample}>
              Try an example
            </button>
          )}
          <p className="text-[13px] text-muted">
            Paying all of it now is always compared, with any lesson you keep about the place.
          </p>
        </div>
      </form>

      {shown && (
        <Ways
          key={JSON.stringify(shown.asked)}
          shown={shown}
          stale={stale}
          sharing={sharing}
          onKept={() => {
            onLessons();
            void compare(shown.asked);
          }}
        />
      )}
    </>
  );
}

// --- The ways ------------------------------------------------------------------------------------

const ROW = "grid gap-x-6 gap-y-2 px-5 py-4 md:grid-cols-[minmax(0,1.35fr)_8.5rem_minmax(0,1.2fr)_6.5rem] md:items-center";

function Ways({
  shown,
  stale,
  sharing,
  onKept,
}: {
  shown: Shown;
  stale: boolean;
  sharing: boolean;
  onKept: () => void;
}) {
  const { screen } = shown;
  const [choosing, setChoosing] = useState<string | null>(null);
  const [decision, setDecision] = useState<{ way: string; id: string } | null>(null);
  const track = trackOfBill(screen);
  return (
    <section className="space-y-4" aria-label="The ways to pay">
      <div className="space-y-1">
        <h2 className="text-[17px] font-semibold">
          <span className="num">{screen.amount}</span>
          {shown.asked.place && ` at ${shown.asked.place}`}
          <span className="num font-normal text-muted">, {formatDay(screen.on)}</span>
        </h2>
        {screen.apart && <p className="text-[14px] text-muted">{screen.apart}.</p>}
        {screen.first && <p className="max-w-[70ch] text-[14px] text-muted">{screen.first}</p>}
        {stale && (
          <p className="text-[13.5px] text-orange">The bill above has changed since. Compare again to see it.</p>
        )}
      </div>

      <div className={`panel p-0 ${stale ? "opacity-60" : ""}`}>
        {track && (
          <div className={`${ROW} hidden border-b border-line pt-4 pb-1 text-[12.5px] text-muted md:grid`} aria-hidden>
            <span>Way to pay</span>
            <span>Costs, over the bill</span>
            <Ticks track={track} target={screen.target} />
          </div>
        )}
        <ul className="divide-y divide-line">
          {screen.without && track && (
            <li className={ROW}>
              <p className="text-[14px] text-muted">With no bill</p>
              <span className="hidden md:block" />
              <Day track={track} target={screen.target} when={screen.without} tone="var(--muted)" />
            </li>
          )}
          {screen.ways.map((way) => (
            <li key={way.name}>
              <WayRow
                way={way}
                track={track}
                target={screen.target}
                chosen={decision?.way === way.name}
                canChoose={decision === null && !stale}
                open={choosing === way.name}
                onOpen={() => setChoosing(choosing === way.name ? null : way.name)}
              />
              {choosing === way.name && decision === null && (
                <ChooseForm
                  asked={shown.asked}
                  way={way}
                  onDone={(id) => {
                    setDecision({ way: way.name, id });
                    setChoosing(null);
                  }}
                  onCancel={() => setChoosing(null)}
                />
              )}
            </li>
          ))}
        </ul>
      </div>
      {decision && (
        <div className="space-y-1.5 text-[14px]" role="status">
          <p className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span className="chip chip-emerald chip-dot">Decided</span>
            Kept with your reason and what the others would have cost.
            <Link href={bookHref(decision.id)} className="font-semibold text-teal hover:underline">
              Open the decision
            </Link>
          </p>
          <p className="text-muted">
            Your plan stays as it is until the loan is real. Tell Kako in a session once you sign.
          </p>
        </div>
      )}
      {sharing && shown.asked.place && <FromFamily place={shown.asked.place} kind={shown.asked.kind} onKept={onKept} />}
    </section>
  );
}

function WayRow({
  way,
  track,
  target,
  chosen,
  canChoose,
  open,
  onOpen,
}: {
  way: BillWay;
  track: Track | null;
  target: string | null;
  chosen: boolean;
  canChoose: boolean;
  open: boolean;
  onOpen: () => void;
}) {
  return (
    <div className={ROW} data-way={way.name}>
      <div className="min-w-0 space-y-1">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className={`text-[15px] font-semibold ${way.doable ? "" : "text-muted"}`}>{way.name}</span>
          {chosen && <span className="chip chip-emerald chip-dot">Your choice</span>}
          {way.cheapest && <span className="chip">Costs least</span>}
          {way.soonest && <span className="chip">Soonest</span>}
        </p>
        {way.doable && <p className="num text-[13.5px] text-muted">{paysWords(way)}</p>}
        {way.lesson && (
          <p className="flex items-start gap-1.5 text-[13px] text-muted">
            <Lightbulb className="mt-0.5 size-3.5 shrink-0 text-gold" aria-hidden />
            <span>
              <Link href={billHref("lessons")} className="font-semibold text-fg hover:underline">
                {lessonWords(way.lesson)}
              </Link>
              , {way.lesson.went}
            </span>
          </p>
        )}
      </div>
      {way.doable ? (
        <p className={`num text-[16px] font-semibold ${way.free ? "text-muted" : ""}`}>
          {way.free ? "Nothing" : way.cost}
          <span className="ml-1.5 text-[13px] font-normal text-muted md:hidden">over the bill</span>
        </p>
      ) : (
        <span className="hidden md:block" />
      )}
      {track && way.when.on ? (
        <Day track={track} target={target} when={way.when} tone="var(--emerald)" note={laterWords(way)} />
      ) : (
        <p className={`text-[13.5px] ${way.doable ? "text-muted" : "text-rose"}`}>
          {way.when.why_not ? `${way.doable ? "No month" : "Can't be done"}: ${way.when.why_not}` : ""}
        </p>
      )}
      <div className="md:text-right">
        {way.doable && canChoose && (
          <button type="button" className="btn px-3 py-1.5 text-[13.5px]" aria-expanded={open} onClick={onOpen}>
            Choose
            <span className="sr-only"> {way.name}</span>
          </button>
        )}
      </div>
    </div>
  );
}

function Day({
  track,
  target,
  when,
  tone,
  note = null,
}: {
  track: Track;
  target: string | null;
  when: BillWay["when"];
  tone: string;
  note?: string | null;
}) {
  if (!when.on) return null;
  return (
    <div className="space-y-1">
      <Dot track={track} when={when} target={target} tone={tone} tight />
      <p className="text-[13.5px]">
        <span className="font-semibold">{fullMonth(when.on)}</span>
        {note && <span className="text-muted">, {note}</span>}
      </p>
    </div>
  );
}

function ChooseForm({
  asked: what,
  way,
  onDone,
  onCancel,
}: {
  asked: BillAsked;
  way: BillWay;
  onDone: (decisionId: string) => void;
  onCancel: () => void;
}) {
  const { household, speakerId, noteChange } = useShell();
  const [words, setWords] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const speaker = household.kind === "ready" ? household.value.people.find((p) => p.id === speakerId) : undefined;
  const isAdult = speaker?.role === "adult";
  const said = words.trim();

  const choose = async (event: FormEvent) => {
    event.preventDefault();
    if (!speakerId || !said || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { decision_id } = await api.chooseWay(what, way.name, speakerId, said);
      noteChange();
      onDone(decision_id);
    } catch (e) {
      setError(failure(e, "your choice"));
      setBusy(false);
    }
  };
  return (
    <form onSubmit={choose} className="space-y-3 px-5 pb-5">
      <Field label="Why this one?" hint="Kako keeps your choice in your own words, with what the engine says of the others.">
        <WordsBox
          autoFocus
          maxLength={WORDS_MAX}
          placeholder="In your own words"
          value={words}
          onChange={(e) => setWords(e.target.value)}
        />
      </Field>
      {error && (
        <p role="alert" className="text-[13.5px] text-rose">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="btn btn-primary" disabled={!isAdult || !said || busy}>
          {busy ? (
            <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
          ) : (
            <Check className="size-4" aria-hidden />
          )}
          We&rsquo;ll pay this way
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        {speaker && !isAdult && <span className="text-[13px] text-muted">Only an adult can decide.</span>}
      </div>
    </form>
  );
}

// --- What the family learned there ---------------------------------------------------------------

/** Asked for, never by itself: looking uses a few calls to the family's shared memory. */
function FromFamily({ place, kind, onKept }: { place: string; kind: BillKind; onKept: () => void }) {
  const { household, speakerId } = useShell();
  const [found, setFound] = useState<FoundLesson[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isAdult =
    household.kind === "ready" && household.value.people.find((p) => p.id === speakerId)?.role === "adult";

  const look = async () => {
    setBusy("look");
    setError(null);
    try {
      setFound(await api.findLessons(place, kind));
    } catch (e) {
      setError(failure(e, "the family's lessons"));
    } finally {
      setBusy(null);
    }
  };
  const keep = async (lesson: FoundLesson) => {
    if (!speakerId) return;
    setBusy(lesson.ref);
    setError(null);
    try {
      await api.keepLesson(lesson, place, kind, speakerId);
      onKept();
      setFound((now) => (now ?? []).map((f) => (f.ref === lesson.ref ? { ...f, kept: true } : f)));
    } catch (e) {
      // It says something else now, or nobody shares it any more: read it again before a yes.
      if (e instanceof ApiError && (e.status === 409 || e.status === 404)) setFound(null);
      setError(failure(e, "the lesson"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="panel space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-start gap-3">
          <Users className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <p className="text-[14px]">
            {found ? foundWords(found, place) : <>Has someone in the family paid a bill at {place} before?</>}
          </p>
        </div>
        {!found && (
          <button type="button" className="btn" disabled={busy !== null} onClick={look}>
            {busy === "look" && <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />}
            See what they learned
          </button>
        )}
      </div>
      {found && found.length > 0 && (
        <ul className="divide-y divide-line border-t border-line">
          {found.map((f) => (
            <li key={f.ref} className="flex flex-wrap items-center justify-between gap-3 pt-4 not-last:pb-4">
              <div className="min-w-0 space-y-0.5">
                <p className="text-[15px] font-semibold">Ask for {f.ask_for}</p>
                <p className="num text-[13.5px] text-muted">{f.terms}</p>
                <p className="num text-[13.5px] text-muted">
                  {f.shared_by} shared it · {f.standing}
                </p>
              </div>
              {f.kept ? (
                <span className="chip chip-emerald chip-dot">You keep it</span>
              ) : (
                <button type="button" className="btn" disabled={!isAdult || busy !== null} onClick={() => keep(f)}>
                  {busy === f.ref ? (
                    <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
                  ) : (
                    <Plus className="size-4" aria-hidden />
                  )}
                  Keep it
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-[13.5px] text-rose">
          {error}
        </p>
      )}
    </div>
  );
}

export function BillSkeleton() {
  return (
    <>
      <TopBar phoneOnly />
      <main className="min-h-0 flex-1 overflow-y-auto" aria-busy="true" aria-label="Loading the bill screen">
        <div className="mx-auto w-full max-w-5xl space-y-6 px-4 pt-8 md:px-8 md:pt-12">
          <div className="skeleton h-10 w-72 max-w-full" />
          <div className="skeleton h-64" />
        </div>
      </main>
    </>
  );
}
