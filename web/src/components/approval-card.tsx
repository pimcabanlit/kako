"use client";

import { Check, LoaderCircle, X } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { type Loaded, useShell } from "@/components/app-shell";
import { WhyNot } from "@/components/why-not";
import { api, ApiError } from "@/lib/api";
import { billHref } from "@/lib/bill";
import { formatDay } from "@/lib/text";
import type { Change, Proposal } from "@/lib/types";
import { lifeEvent, proposalTitle } from "@/lib/words";

type CardState = "pending" | "approved" | "rejected" | "expired" | "mixed" | "unknown";

function stateOf(found: Proposal[]): CardState {
  if (found.length === 0) return "unknown";
  const statuses = new Set(found.map((p) => p.status));
  if (statuses.size > 1) return "mixed";
  const [only] = statuses;
  return only === "pending" || only === "approved" || only === "rejected" || only === "expired"
    ? only
    : "mixed";
}

function Row({ change, proposal }: { change: Change; proposal: Proposal | undefined }) {
  const event = proposal ? lifeEvent(proposal) : null;
  if (proposal?.change) {
    const c = proposal.change;
    return (
      <li className="space-y-1">
        <p className="text-sm font-semibold">{proposalTitle(proposal)}</p>
        <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {c.before && (
            <>
              <s className="num text-base text-muted decoration-[1.5px]">{c.before}</s>
              <span className="text-muted" aria-hidden>
                →
              </span>
            </>
          )}
          {c.after ? (
            <span className="display num text-[26px] leading-tight md:text-[30px]">{c.after}</span>
          ) : (
            <span className="text-sm text-rose">retracted</span>
          )}
          {c.from_day && <span className="text-[13px] text-muted">from {c.from_day}</span>}
        </p>
      </li>
    );
  }
  if (proposal && event) {
    return (
      <li className="flex flex-wrap items-center gap-2">
        <span className="chip chip-orange">{proposalTitle(proposal)}</span>
        <span className="text-sm">
          {event.description}, <span className="num text-muted">{formatDay(event.on)}</span>
        </span>
      </li>
    );
  }
  if (proposal?.kind === "lesson") {
    return <li className="text-[14px]">{proposal.explanation}</li>;
  }
  return <li className="text-sm">{proposal?.shown ?? change.shown}</li>;
}

/** The changes a turn held for the household's yes, inline in the conversation. Gold while
 * it waits; emerald and "Current" once approved; nothing is written before. The
 * changes of one turn are approved or rejected together: a life event goes with its facts. A lesson
 * somebody in the family shared has a card of its own. */
export function ApprovalCard({
  changes,
  proposals,
  onDecided,
}: {
  changes: Change[];
  proposals: Loaded<Proposal[]>;
  onDecided: () => void;
}) {
  const { household, speakerId, noteChange } = useShell();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [refusing, setRefusing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const titleId = useId();

  const all = proposals.kind === "ready" ? proposals.value : [];
  const byId = new Map(all.map((p) => [p.id, p]));
  const found = changes.map((c) => byId.get(c.proposal_id)).filter((p): p is Proposal => !!p);
  const state = proposals.kind === "ready" ? stateOf(found) : "unknown";
  const lesson = changes.every((c) => c.kind === "lesson");
  // A lesson's evidence is the page somebody shared, already said in the row.
  const evidence = found.flatMap((p) => p.evidence).find((e) => e.quote && e.kind !== "lesson");
  const decidedBy = found.find((p) => p.decided_by)?.decided_by;
  const because = found.find((p) => p.rejected_because)?.rejected_because;
  const people = household.kind === "ready" ? household.value.people : [];
  const speaker = people.find((p) => p.id === speakerId);
  const isAdult = speaker?.role === "adult";
  const waiting = found.filter((p) => p.status === "pending").map((p) => p.id);

  const decide = async (action: "approve" | "reject", because = "") => {
    if (!speakerId || waiting.length === 0) return;
    setBusy(action);
    setError(null);
    try {
      await api.decide(action, waiting, speakerId, false, because);
      setRefusing(false);
      onDecided();
      noteChange();
    } catch (e) {
      if (!(e instanceof ApiError)) console.error("Deciding failed", e);
      setError(e instanceof ApiError ? e.message : "The decision wasn't saved.");
    } finally {
      setBusy(null);
    }
  };

  // The glow means state: none when the card's proposals are unread, expired or not found.
  const edge =
    state === "approved"
      ? "edge-emerald"
      : state === "rejected"
        ? "edge-rose"
        : state === "pending" || state === "mixed"
          ? "edge-gold"
          : "";
  return (
    <section
      aria-labelledby={titleId}
      className={`panel ${edge} space-y-3.5`}
      data-state={state}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={titleId} className="display text-[17px]">
          {lesson
            ? "A lesson from your family"
            : changes.length === 1
              ? "A change to approve"
              : "Changes to approve together"}
        </h3>
        {state === "approved" && (
          <span className="chip chip-emerald">{lesson ? "You keep it" : "Current"}</span>
        )}
        {state === "rejected" && <span className="chip chip-rose">Rejected</span>}
        {state === "expired" && <span className="chip">Expired</span>}
        {(state === "pending" || state === "mixed") && (
          <span className="chip chip-gold">Waiting for your yes</span>
        )}
      </div>

      {proposals.kind === "loading" && <div className="skeleton h-12" />}
      <ul className="space-y-3">
        {changes.map((c) => (
          <Row key={c.proposal_id} change={c} proposal={byId.get(c.proposal_id)} />
        ))}
      </ul>

      {evidence && (
        <p className="quote">
          {evidence.said_by && <span>{evidence.said_by}: </span>}
          <q className="text-fg">{evidence.quote}</q>
        </p>
      )}

      {proposals.kind === "error" && <p className="text-sm text-rose">{proposals.message}</p>}
      {error && (
        <p role="alert" className="text-sm text-rose">
          {error}
        </p>
      )}

      {state === "approved" && (
        <p className="text-[13px] font-semibold text-emerald">
          Approved{decidedBy ? ` by ${decidedBy}` : ""}.{" "}
          {lesson ? (
            <>
              It is in <Link href={billHref("lessons")} className="underline">your lessons</Link>, where you can
              say how it went.
            </>
          ) : (
            <>Kako replans from it in this session&rsquo;s next turn.</>
          )}
        </p>
      )}
      {state === "rejected" && (
        <p className="text-[13px] text-muted">
          Rejected{decidedBy ? ` by ${decidedBy}` : ""}. Nothing was written.
          {lesson && " Kako won't bring it up again in your sessions."}
          {because && (
            <q className="quote mt-1.5 block text-fg">{because}</q>
          )}
        </p>
      )}
      {state === "expired" && (
        <p className="text-[13px] text-muted">Expired before anyone decided. Nothing was written.</p>
      )}
      {waiting.length > 0 && refusing && (
        <WhyNot
          action={lesson ? "Not for us" : "Reject"}
          busy={busy !== null}
          onNo={(why) => decide("reject", why)}
          onBack={() => setRefusing(false)}
        />
      )}
      {waiting.length > 0 && !refusing && (
        <div className="flex flex-wrap items-center gap-2">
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
            {lesson ? "Keep it" : "Approve"}
            {speaker ? ` as ${speaker.display_name}` : ""}
          </button>
          <button
            type="button"
            className="btn"
            disabled={!isAdult || busy !== null}
            onClick={() => setRefusing(true)}
          >
            <X className="size-4" aria-hidden />
            {lesson ? "Not for us" : "Reject"}
          </button>
          {speaker && !isAdult && (
            <span className="text-[13px] text-muted">
              Only an adult can approve. Switch who is writing below.
            </span>
          )}
        </div>
      )}
    </section>
  );
}
