"use client";

import { Check, LoaderCircle } from "lucide-react";
import { type FormEvent, useEffect, useId, useState } from "react";

import { useShell } from "@/components/app-shell";
import { TextBox, WordsBox } from "@/components/form-field";
import { WORDS_MAX } from "@/lib/accept";
import { api, ApiError } from "@/lib/api";
import { amountsAsProposed, isChanged, sideBySide } from "@/lib/change";
import type { ChangeLook } from "@/lib/types";

const PAUSE = 350; // ms after the last key before the engine is asked

/** On an option's card: its amounts, for the household to change. The engine works out their version as
 * they type, beside Kako's; saving it makes it their plan, with why, and keeps the option as Kako
 * proposed it. */
export function ChangeOption({
  planId,
  label,
  onDone,
  onCancel,
}: {
  planId: string;
  label: string;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { household, speakerId } = useShell();
  const [look, setLook] = useState<ChangeLook | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [words, setWords] = useState("");
  const [answered, setAnswered] = useState<string | null>(null); // the amounts `look` is about
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = useId();

  const things = look?.things ?? [];
  const changed = isChanged(things, typed);
  const asked = JSON.stringify(changed ? typed : {});
  const working = answered !== asked;

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(
      () => {
        api.changeOption(planId, label, JSON.parse(asked) as Record<string, string>, controller.signal).then(
          (found) => {
            setLook(found);
            setTyped((now) => (Object.keys(now).length ? now : amountsAsProposed(found.things)));
            setError(null);
            setAnswered(asked);
          },
          (e: unknown) => {
            if (controller.signal.aborted) return;
            if (!(e instanceof ApiError)) console.error("Working out the change failed", e);
            setError(e instanceof ApiError ? e.message : "Kako couldn't work out your version.");
            setLook((now) => now && { ...now, compared: null, refused: null });
            setAnswered(asked);
          },
        );
      },
      asked === "{}" ? 0 : PAUSE,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [planId, label, asked]);

  const people = household.kind === "ready" ? household.value.people : [];
  const speaker = people.find((p) => p.id === speakerId);
  const isAdult = speaker?.role === "adult";
  const said = words.trim();
  const fits = changed && !working && look?.compared != null;
  const rows = changed && look?.compared ? sideBySide(look.compared) : [];

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!speakerId || !said || !fits || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.acceptOption(planId, label, speakerId, said, false, typed);
      onDone();
    } catch (e) {
      if (!(e instanceof ApiError)) console.error("Saving the change failed", e);
      setError(e instanceof ApiError ? e.message : "Your version wasn't saved.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="space-y-3.5 border-t border-line pt-3" aria-label={`Change option ${label}`}>
      <fieldset className="space-y-2" disabled={busy}>
        <legend className="mb-2 text-[13.5px] font-semibold">Your amounts each month</legend>
        {look === null && !error && <div className="skeleton h-24" />}
        {things.map((t, n) => (
          <div key={t.entity_id} className="grid grid-cols-[minmax(0,1fr)_9.5rem] items-center gap-3">
            <label htmlFor={`${id}-${t.entity_id}`} className="text-[14px]">
              {t.name}
              {typed[t.entity_id] !== undefined && typed[t.entity_id] !== t.proposed && (
                <span className="num block text-[12.5px] text-muted">Kako said ₱{t.proposed}</span>
              )}
            </label>
            <TextBox
              id={`${id}-${t.entity_id}`}
              before="₱"
              inputMode="decimal"
              autoComplete="off"
              autoFocus={n === 0}
              maxLength={20}
              className="num text-right"
              value={typed[t.entity_id] ?? ""}
              onChange={(e) => setTyped({ ...typed, [t.entity_id]: e.target.value })}
            />
          </div>
        ))}
      </fieldset>

      <div aria-live="polite" className="space-y-2">
        {changed && look?.refused && !working && (
          <p className="text-[13.5px] text-rose">
            {look.refused.charAt(0).toUpperCase() + look.refused.slice(1)}.
          </p>
        )}
        {rows.length > 0 && (
          <table className={`num w-full text-[13.5px] ${working ? "opacity-60" : ""}`} aria-busy={working}>
            <caption className="small-title pb-1.5 text-left">What it does</caption>
            <thead>
              <tr className="text-right text-[12.5px] text-muted">
                <th scope="col" className="pb-1">
                  <span className="sr-only">Outcome</span>
                </th>
                <th scope="col" className="pb-1 pl-3 font-medium">Kako&rsquo;s</th>
                <th scope="col" className="pb-1 pl-3 font-medium text-fg">Yours</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className="border-t border-line align-top">
                  <th scope="row" className="py-1.5 text-left font-normal text-muted">
                    {r.label}
                  </th>
                  <td className="py-1.5 pl-3 text-right text-muted">{r.kako}</td>
                  <td className={`py-1.5 pl-3 text-right ${r.moved ? "font-semibold" : "text-muted"}`}>{r.yours}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {rows.length > 0 &&
          look?.breaks.map((words) => (
            <p key={words} className="text-[13.5px]">
              <span className="font-semibold">This doesn&rsquo;t keep your house rule:</span> {words}. You can still
              use it.
            </p>
          ))}
      </div>

      <div className="space-y-1.5">
        <label htmlFor={`${id}-why`} className="block text-[13.5px] font-semibold">
          Why did you change it?
        </label>
        <WordsBox
          id={`${id}-why`}
          maxLength={WORDS_MAX}
          value={words}
          onChange={(e) => setWords(e.target.value)}
          aria-describedby={`${id}-note`}
          placeholder="In your own words"
        />
        <p id={`${id}-note`} className="text-[12.5px] text-muted">
          This becomes the household&rsquo;s plan. Kako keeps its own version beside yours, with your reason.
        </p>
      </div>

      {error && (
        <p role="alert" className="text-[13px] text-rose">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="submit"
          className="btn btn-primary px-3.5 py-2 text-[13.5px]"
          disabled={!isAdult || !said || !fits || busy}
        >
          {busy ? (
            <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
          ) : (
            <Check className="size-4" aria-hidden />
          )}
          Use our version{speaker ? ` as ${speaker.display_name}` : ""}
        </button>
        <button type="button" className="btn btn-ghost px-3 py-2 text-[13.5px]" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
      {speaker && !isAdult && (
        <p className="text-[12.5px] text-muted">Only an adult can change the plan. Switch who is writing.</p>
      )}
    </form>
  );
}
