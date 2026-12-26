"use client";

import { LoaderCircle, X } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { WordsBox } from "@/components/form-field";
import { WORDS_MAX } from "@/lib/accept";

/** A no, with why when they want to say it. Kako keeps the words with the no. */
export function WhyNot({
  action,
  busy,
  onNo,
  onBack,
}: {
  action: string; // what the button says: "Reject", "No"
  busy: boolean;
  onNo: (because: string) => void;
  onBack: () => void;
}) {
  const [because, setBecause] = useState("");
  const id = useId();
  const say = (event: FormEvent) => {
    event.preventDefault();
    if (!busy) onNo(because.trim());
  };
  return (
    <form onSubmit={say} className="w-full space-y-2.5">
      <label htmlFor={id} className="block text-[13.5px] font-semibold">
        Why not? <span className="font-normal text-muted">You can leave this empty.</span>
      </label>
      <WordsBox
        id={id}
        autoFocus
        maxLength={WORDS_MAX}
        value={because}
        onChange={(e) => setBecause(e.target.value)}
        placeholder="In your own words"
      />
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? (
            <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
          ) : (
            <X className="size-4" aria-hidden />
          )}
          {action}
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onBack}>
          Back
        </button>
      </div>
    </form>
  );
}
