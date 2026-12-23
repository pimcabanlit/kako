"use client";

import { Check, Lightbulb, LoaderCircle, Plus, RefreshCw } from "lucide-react";
import Link from "next/link";
import { type FormEvent, type ReactNode, useState } from "react";

import { type Loaded, useShell } from "@/components/app-shell";
import { Field, PickBox, TextBox, WordsBox } from "@/components/form-field";
import { failure } from "@/components/plan-view";
import { TermsFields } from "@/components/terms-fields";
import { api } from "@/lib/api";
import {
  ASK_FOR_MAX,
  canTell,
  KINDS,
  NO_TERMS,
  plainRefusal,
  PLACE_MAX,
  reliedHref,
  reliedWords,
  sharingWords,
  typedTerms,
} from "@/lib/bill";
import { fullMonth } from "@/lib/goal-date";
import { formatDay } from "@/lib/text";
import type { BillKind, CheckedLessons, Lesson, Lessons, Relied, TriedLesson, TypedTerms } from "@/lib/types";

const TEXT_MAX = 1000; // facts/proposals.py, MAX_TEXT

/** What the household learned about the places it pays, its own and what others in the family shared:
 * how each went, what rests on it, and the few things that can happen to it. */
export function LessonsView({ lessons, onChange }: { lessons: Loaded<Lessons>; onChange: () => void }) {
  const [learning, setLearning] = useState(false);
  if (lessons.kind === "loading") return <div className="skeleton h-56" aria-busy="true" aria-label="Loading the lessons" />;
  if (lessons.kind === "error")
    return (
      <p role="alert" className="panel text-[14px] text-rose">
        {lessons.message}
      </p>
    );
  const { sharing, lessons: kept } = lessons.value;
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between md:gap-8">
        <p className="min-w-0 text-[14px] text-muted">
          A lesson is what to ask for at one place, and nothing else. It is set beside the other ways to pay whenever
          a bill comes from there.
        </p>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {sharing && kept.length > 0 && <CheckFamily onChange={onChange} />}
          {!learning && (
            <button type="button" className="btn" onClick={() => setLearning(true)}>
              <Plus className="size-4" aria-hidden />
              Keep something you learned
            </button>
          )}
        </div>
      </div>
      {learning && (
        <LearnForm
          onDone={() => {
            setLearning(false);
            onChange();
          }}
          onCancel={() => setLearning(false)}
        />
      )}
      {kept.length === 0 && !learning && (
        <div className="panel flex items-start gap-3 text-[14px]">
          <Lightbulb className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <p>
            No lessons yet.{" "}
            <span className="text-muted">
              When a desk tells you about a way to pay you didn&rsquo;t know, keep it here for the next bill.
            </span>
          </p>
        </div>
      )}
      <ul className="space-y-4">
        {kept.map((l) => (
          <li key={l.id}>
            <LessonCard lesson={l} sharing={sharing} onChange={onChange} />
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- One lesson ----------------------------------------------------------------------------------

type Open = "held" | "failed" | "try" | "withdraw" | null;

function LessonCard({ lesson: l, sharing, onChange }: { lesson: Lesson; sharing: boolean; onChange: () => void }) {
  const [open, setOpen] = useState<Open>(null);
  const [tried, setTried] = useState<TriedLesson | null>(null);
  const ended = l.withdrawn_on !== null;
  const events = l.events.filter((e) => e.kind !== "used"); // what used it is named below, with links
  const share = sharingWords(l, sharing);
  const done = () => {
    setOpen(null);
    onChange();
  };
  const toggle = (what: Exclude<Open, null>) => setOpen(open === what ? null : what);
  const action = (what: Exclude<Open, null>, label: string) => (
    <button
      type="button"
      className={`btn px-3 py-1.5 text-[13.5px] ${open === what ? "border-teal" : ""}`}
      aria-expanded={open === what}
      onClick={() => toggle(what)}
    >
      {label}
    </button>
  );
  return (
    <article className={`panel space-y-4 ${ended && l.relied.length > 0 ? "edge edge-orange" : ""}`} data-lesson={l.id}>
      <div className="space-y-1.5">
        <p className="flex flex-wrap items-center gap-2">
          <span className={`chip chip-dot ${ended ? "chip-rose" : l.own ? "" : "chip-gold"}`}>
            {ended ? "Withdrawn" : l.own ? "Yours" : `From ${l.shared_by}`}
          </span>
          <span className="num text-[13px] text-muted">
            {ended ? `on ${formatDay(l.withdrawn_on!)}` : l.went}
          </span>
        </p>
        <h3 className={`text-[17px] leading-snug font-semibold ${ended ? "text-muted" : ""}`}>{l.title}</h3>
        <p className="num text-[14px] text-muted">{l.terms}</p>
      </div>

      {(events.length > 0 || share) && (
        <ul className="num space-y-1 border-l-2 border-line-strong pl-3 text-[13.5px] text-muted">
          {events.map((e, i) => (
            <li key={i}>{e.words}</li>
          ))}
          {share && (
            <li className="font-medium text-fg">
              {share}
              {l.offer === "pending" && !l.shared && (
                <>
                  {" "}
                  <Link href="/noticed" className="font-semibold text-teal hover:underline">
                    Read what would be shared
                  </Link>
                </>
              )}
            </li>
          )}
        </ul>
      )}

      {l.relied.length > 0 && <Rests relied={l.relied} ended={ended} />}

      {!ended && (
        <div className="flex flex-wrap gap-2 border-t border-line pt-4">
          {action("held", "It worked")}
          {action("failed", "It didn\u2019t")}
          {action("try", "Try it on a bill you paid")}
          {action("withdraw", l.own ? "Take it back" : "Stop using it")}
        </div>
      )}
      {(open === "held" || open === "failed") && (
        <WentForm key={open} lesson={l} outcome={open} tell={canTell(l, sharing)} onDone={done} />
      )}
      {open === "withdraw" && <WithdrawForm lesson={l} onDone={done} />}
      {open === "try" && (
        <TryForm
          lesson={l}
          onTried={(result) => {
            setTried(result);
            onChange();
          }}
        />
      )}
      {open === "try" && tried && <Tried tried={tried} />}
    </article>
  );
}

/** The plans and decisions that used it, named: all that a withdrawal puts in question. */
function Rests({ relied, ended }: { relied: Relied[]; ended: boolean }) {
  return (
    <div className="space-y-1 text-[14px]">
      <p className={ended ? "font-semibold text-orange" : "text-muted"}>
        {reliedWords(relied)}
        {ended && ". Worth another look"}
      </p>
      <ul className="space-y-0.5">
        {relied.map((r) => (
          <li key={r.id}>
            <Link href={reliedHref(r)} className="font-semibold text-teal hover:underline">
              {r.words}
            </Link>
            <span className="num text-muted"> · {formatDay(r.on)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- The forms -----------------------------------------------------------------------------------

/** A form that saves one thing: what it shows while saving, and why it couldn't. */
function useSaving() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async (what: string, work: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(plainRefusal(failure(e, what)));
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, save };
}

/** Who is writing, and whether they may decide. */
function useAdult(): string | null {
  const { household, speakerId } = useShell();
  if (household.kind !== "ready") return null;
  return household.value.people.find((p) => p.id === speakerId)?.role === "adult" ? speakerId : null;
}

function Foot({
  busy,
  error,
  ready,
  label,
  note,
  children,
}: {
  busy: boolean;
  error: string | null;
  ready: boolean;
  label: string;
  note?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      {error && (
        <p role="alert" className="text-[13.5px] text-rose">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <button type="submit" className="btn btn-primary" disabled={!ready || busy}>
          {busy ? (
            <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
          ) : (
            <Check className="size-4" aria-hidden />
          )}
          {label}
        </button>
        {children}
        {note && <span className="text-[13px] text-muted">{note}</span>}
      </div>
    </>
  );
}

function WentForm({
  lesson,
  outcome,
  tell,
  onDone,
}: {
  lesson: Lesson;
  outcome: "held" | "failed";
  tell: boolean;
  onDone: () => void;
}) {
  const adult = useAdult();
  const [words, setWords] = useState("");
  const [others, setOthers] = useState(false);
  const { busy, error, save } = useSaving();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!adult) return;
    void save("how it went", async () => {
      await api.lessonWent(lesson.id, outcome, words.trim(), tell && others, adult);
      onDone();
    });
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <Field label={outcome === "held" ? "What did they say yes to?" : "What did they say?"}>
        <WordsBox autoFocus maxLength={TEXT_MAX} value={words} onChange={(e) => setWords(e.target.value)} />
      </Field>
      {tell && (
        <label className="flex items-start gap-2.5 text-[14px]">
          <input type="checkbox" className="mt-1 size-4 accent-teal" checked={others} onChange={(e) => setOthers(e.target.checked)} />
          <span>
            Tell the family it {outcome === "held" ? "worked" : "didn\u2019t work"}
            <span className="block text-[13px] text-muted">Only that, the place and the day. Your words stay here.</span>
          </span>
        </label>
      )}
      <Foot busy={busy} error={error} ready={adult !== null && words.trim() !== ""} label="Save" />
    </form>
  );
}

function WithdrawForm({ lesson, onDone }: { lesson: Lesson; onDone: () => void }) {
  const adult = useAdult();
  const [words, setWords] = useState("");
  const { busy, error, save } = useSaving();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!adult) return;
    void save("that", async () => {
      await api.withdrawLesson(lesson.id, words.trim(), adult);
      onDone();
    });
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <Field
        label="What changed?"
        hint={
          lesson.own && lesson.shared
            ? "It stops counting for everyone who kept it, the next time their Kako checks. What they already read can't be unread."
            : "It stops counting in this household. Every choice made on it is named, so you can look again."
        }
      >
        <WordsBox autoFocus maxLength={TEXT_MAX} value={words} onChange={(e) => setWords(e.target.value)} />
      </Field>
      <Foot
        busy={busy}
        error={error}
        ready={adult !== null && words.trim() !== ""}
        label={lesson.own ? "Take it back" : "Stop using it"}
      />
    </form>
  );
}

function TryForm({ lesson, onTried }: { lesson: Lesson; onTried: (tried: TriedLesson) => void }) {
  const [bill, setBill] = useState("");
  const [on, setOn] = useState("");
  const [paid, setPaid] = useState<TypedTerms>(NO_TERMS);
  const { busy, error, save } = useSaving();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void save("that bill", async () => onTried(await api.tryLesson(lesson.id, bill.trim(), typedTerms(paid), on)));
  };
  return (
    <form onSubmit={submit} className="space-y-4">
      <p className="text-[14px] text-muted">
        A bill you already paid, and how you paid it. Kako works out both from what it knew the evening before.
      </p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6 md:items-end">
        <Field label="The bill">
          <TextBox before="₱" className="num" inputMode="decimal" placeholder="60,000" value={bill} onChange={(e) => setBill(e.target.value)} />
        </Field>
        <Field label="Paid on">
          <TextBox type="date" className="num" value={on} onChange={(e) => setOn(e.target.value)} />
        </Field>
        <TermsFields terms={paid} onChange={(change) => setPaid({ ...paid, ...change })} />
      </div>
      <Foot busy={busy} error={error} ready={bill.trim() !== "" && on !== "" && paid.months.trim() !== ""} label="Compare" />
    </form>
  );
}

function Tried({ tried: t }: { tried: TriedLesson }) {
  const side = (title: string, way: TriedLesson["paid"]) => (
    <div className="space-y-0.5 rounded-xl border border-line px-4 py-3">
      <p className="text-[13px] font-semibold text-muted">{title}</p>
      <p className="num text-[15px] font-semibold">{way.cost} over the bill</p>
      <p className="text-[13.5px] text-muted">
        {way.when.on ? fullMonth(way.when.on) : way.when.why_not}
        {" · "}
        {way.terms}
      </p>
    </div>
  );
  return (
    <div className="space-y-3" role="status">
      <p className="text-[15px] font-semibold">The lesson&rsquo;s way: {t.words}</p>
      <div className="grid gap-3 md:grid-cols-2">
        {side("How you paid", t.paid)}
        {side("What the lesson says", t.lesson)}
      </div>
    </div>
  );
}

function LearnForm({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const adult = useAdult();
  const [place, setPlace] = useState("");
  const [kind, setKind] = useState<BillKind>("hospital");
  const [askFor, setAskFor] = useState("");
  const [terms, setTerms] = useState<TypedTerms>(NO_TERMS);
  const [words, setWords] = useState("");
  const { busy, error, save } = useSaving();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!adult) return;
    void save("the lesson", async () => {
      await api.learn(
        { place: place.trim(), kind, ask_for: askFor.trim(), terms: typedTerms(terms), words: words.trim() },
        adult,
      );
      onDone();
    });
  };
  const ready = adult !== null && [place, askFor, terms.months, words].every((t) => t.trim() !== "");
  return (
    <form onSubmit={submit} className="panel space-y-4">
      <div className="grid gap-4 md:grid-cols-[1.4fr_1fr_1.8fr]">
        <Field label="Where">
          <TextBox autoFocus maxLength={PLACE_MAX} placeholder="San Roque Hospital" value={place} onChange={(e) => setPlace(e.target.value)} />
        </Field>
        <Field label="What kind of bill">
          <PickBox value={kind} onChange={(e) => setKind(e.target.value as BillKind)}>
            {KINDS.map((k) => (
              <option key={k.id} value={k.id}>
                {k.label}
              </option>
            ))}
          </PickBox>
        </Field>
        <Field label="What to ask for">
          <TextBox maxLength={ASK_FOR_MAX} placeholder="a promissory note at the billing desk" value={askFor} onChange={(e) => setAskFor(e.target.value)} />
        </Field>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <TermsFields terms={terms} onChange={(change) => setTerms({ ...terms, ...change })} />
      </div>
      <Field
        label="How you know"
        hint="In your own words, with the numbers in them. These words stay in this household, even if you share the lesson."
      >
        <WordsBox
          maxLength={TEXT_MAX}
          placeholder="The nurse said they take 30% now and the rest in 6 months, no interest."
          value={words}
          onChange={(e) => setWords(e.target.value)}
        />
      </Field>
      <Foot busy={busy} error={error} ready={ready} label="Keep it">
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </Foot>
    </form>
  );
}

// --- The family's side ---------------------------------------------------------------------------

/** Whether anyone took a lesson back since. */
function CheckFamily({ onChange }: { onChange: () => void }) {
  const [checked, setChecked] = useState<CheckedLessons | null>(null);
  const { busy, error, save } = useSaving();
  const check = () =>
    save("the family's lessons", async () => {
      setChecked(await api.checkLessons());
      onChange();
    });
  const said =
    error ??
    checked?.problems[0] ??
    (checked &&
      (checked.ended.length > 0
        ? checked.ended.map((e) => `${e.shared_by} took back a lesson`).join(". ")
        : checked.waiting > 0
          ? "Not everything could be checked yet. Check again later."
          : "Nothing was taken back."));
  return (
    <div className="flex flex-wrap items-center gap-2">
      {said && (
        <span role="status" className={`text-[13.5px] ${error ? "text-rose" : "text-muted"}`}>
          {said}
        </span>
      )}
      <button type="button" className="btn btn-ghost" disabled={busy} onClick={check}>
        <RefreshCw className={`size-4 ${busy ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden />
        Check the family&rsquo;s lessons
      </button>
    </div>
  );
}
