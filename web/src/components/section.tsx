import type { ReactNode } from "react";

/** A part of a screen: its title, what it shows in a line, then the part itself. */
export function Section({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="space-y-1">
        <h2 className="text-[17px] font-semibold">{title}</h2>
        {note && <p className="max-w-3xl text-[13.5px] text-muted">{note}</p>}
      </div>
      {children}
    </section>
  );
}
