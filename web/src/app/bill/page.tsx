import { Suspense } from "react";

import { BillSkeleton, BillView } from "@/components/bill-view";

// The view is in the address (?view=), read on the client: the screen waits for it.
export default function BillPage() {
  return (
    <Suspense fallback={<BillSkeleton />}>
      <BillView />
    </Suspense>
  );
}
