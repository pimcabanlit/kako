import { Suspense } from "react";

import { GoalDateSkeleton, GoalDateView } from "@/components/goal-date-view";

// The view is in the address (?view=), read on the client: the screen waits for it.
export default function DatePage() {
  return (
    <Suspense fallback={<GoalDateSkeleton />}>
      <GoalDateView />
    </Suspense>
  );
}
