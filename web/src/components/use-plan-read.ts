"use client";

import { useEffect, useState } from "react";

import type { Loaded } from "@/components/app-shell";
import { ApiError } from "@/lib/api";

/** Something the backend works out for one plan, read when the plan is shown; null with no plan.
 * `read` is one of the calls in `api`, and `failed` what to say when it fails with no reason. */
export function usePlanRead<T>(
  planId: string | null,
  read: (planId: string, signal: AbortSignal) => Promise<T>,
  failed: string,
): Loaded<T> | null {
  const [state, setState] = useState<Loaded<T>>({ kind: "loading" });
  const [shown, setShown] = useState(planId);
  if (shown !== planId) {
    // A different plan: start again before the next read (React's "adjust state on a prop change").
    setShown(planId);
    setState({ kind: "loading" });
  }
  useEffect(() => {
    if (!planId) return;
    const controller = new AbortController();
    read(planId, controller.signal).then(
      (value) => setState({ kind: "ready", value }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (!(error instanceof ApiError)) console.error("Reading a plan failed", error);
        setState({ kind: "error", message: error instanceof ApiError ? error.message : failed });
      },
    );
    return () => controller.abort();
  }, [planId, read, failed]);
  return planId ? state : null;
}
