"use client";

import { Check, LoaderCircle, PencilLine } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { useShell } from "@/components/app-shell";
import { ChangeOption } from "@/components/change-option";
import { acceptState, WORDS_MAX } from "@/lib/accept";
import { api, ApiError } from "@/lib/api";
import { GOES_ON } from "@/lib/options-tried";
import { formatDay } from "@/lib/text";
import type { PlanSummary } from "@/lib/types";

/** On an option's card: accept it and say why, or who accepted it and their words. The choice is
 * saved as the household's decision, in the words typed here; only an adult can make it. "Change it"
 * opens the option's amounts, for a version of their own. When the
 * option says nothing of what a month leaves over and it would help, a box to tick says it too. */
export function AcceptOption({
  plan,
  label,
  gain,
  onAccepted,
}: {
  plan: PlanSummary | undefined; // undefined until the household's plans are read
  label: string;
  gain: string | null; // what it changes when what a month leaves over goes on, if it does
  onAccepted: () => void;
}) {
  const { household, speakerId, noteChange } = useShell();
  const [asking, setAsking] = useState(false);
  const [changing, setChanging] = useState(false);
  const [words, setWords] = useState("");
  const [goesOn, setGoesOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = useId();
  if (!plan) return null;

  const state = acceptState(plan, label);
  if (state === "chosen" || state === "was_chosen") {
    const a = plan.accepted!;
    return (
      <div className="space-y-2 border-t border-line pt-3">
        <p className="flex flex-wrap items-center gap-2 text-[13px]">
          <span className={`chip ${state === "chosen" ? "chip-emerald" : ""}`}>
            {a.changed_from ? "Accepted with changes" : "Accepted"}
            {state === "chosen" ? "" : ", replaced since"}
          </span>
          <span className="num text-muted">
            {a.by ? `${a.by}, ` : ""}from {formatDay(a.on)}
          </span>
        </p>
        {a.amounts.length > 0 && (
          <table className="num w-full text-[14px]">
            <caption className="small-title pb-1.5 text-left">Your version, each month</caption>
            <tbody>
              {a.amounts.map((m) => (
                <tr key={m.entity_id} className="border-t border-line">
                  <th scope="row" className="py-1.5 pr-3 text-left font-normal text-muted">
                    {m.name}
                  </th>
                  <td className="py-1.5 text-right font-semibold">{m.shown}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="quote text-[13.5px]">
          <q className="text-fg">{a.words}</q>
        </p>
        {a.goes_on && <p className="text-[13px] text-muted">{GOES_ON}</p>}
      </div>
    );
  }
  if (state === "closed") return null; // the household chose another option of this plan

  const people = household.kind === "ready" ? household.value.people : [];
  const speaker = people.find((p) => p.id === speakerId);
  const isAdult = speaker?.role === "adult";
  const said = words.trim();

  const accept = async (event: FormEvent) => {
    event.preventDefault();
    if (!speakerId || !said || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.acceptOption(plan.id, label, speakerId, said, goesOn && gain !== null);
      setAsking(false);
      onAccepted();
      noteChange();
    } catch (e) {
      if (!(e instanceof ApiError)) console.error("Accepting the option failed", e);
      setError(e instanceof ApiError ? e.message : "The choice wasn't saved.");
    } finally {
      setBusy(false);
    }
  };

  if (changing)
    return (
      <ChangeOption
        planId={plan.id}
        label={label}
        onCancel={() => setChanging(false)}
        onDone={() => {
          setChanging(false);
          onAccepted();
          noteChange();
        }}
      />
    );
  if (!asking)
    return (
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn px-3.5 py-2 text-[13.5px]" onClick={() => setAsking(true)}>
          <Check className="size-4" aria-hidden />
          Accept this option
        </button>
        <button type="button" className="btn btn-ghost px-3 py-2 text-[13.5px]" onClick={() => setChanging(true)}>
          <PencilLine className="size-4" aria-hidden />
          Change it
        </button>
      </div>
    );
  return (
    <form onSubmit={accept} className="space-y-2.5 border-t border-line pt-3">
      <label htmlFor={`${id}-why`} className="block text-[13.5px] font-semibold">
        Why this one?
      </label>
      <textarea
        id={`${id}-why`}
        rows={2}
        autoFocus
        maxLength={WORDS_MAX}
        value={words}
        onChange={(e) => setWords(e.target.value)}
        aria-describedby={`${id}-note`}
        placeholder="In your own words"
        className="block w-full resize-y rounded-xl border border-line-strong bg-raised px-3 py-2 text-[14px] leading-6 text-fg placeholder:text-muted"
      />
      <p id={`${id}-note`} className="text-[12.5px] text-muted">
        Kako saves your choice and your reason, and makes this the household&rsquo;s plan.
      </p>
      {gain !== null && (
        <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-line bg-raised/60 px-3 py-2.5 text-[13.5px]">
          <input
            type="checkbox"
            checked={goesOn}
            onChange={(e) => setGoesOn(e.target.checked)}
            className="mt-1 size-4 shrink-0 accent-[var(--emerald)]"
          />
          <span>
            {GOES_ON} <span className="block text-muted">{gain}</span>
          </span>
        </label>
      )}
      {error && (
        <p role="alert" className="text-[13px] text-rose">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="btn btn-primary px-3.5 py-2 text-[13.5px]" disabled={!isAdult || !said || busy}>
          {busy ? (
            <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
          ) : (
            <Check className="size-4" aria-hidden />
          )}
          Accept{speaker ? ` as ${speaker.display_name}` : ""}
        </button>
        <button type="button" className="btn btn-ghost px-3 py-2 text-[13.5px]" disabled={busy} onClick={() => setAsking(false)}>
          Cancel
        </button>
      </div>
      {speaker && !isAdult && (
        <p className="text-[12.5px] text-muted">Only an adult can accept an option. Switch who is writing.</p>
      )}
    </form>
  );
}
