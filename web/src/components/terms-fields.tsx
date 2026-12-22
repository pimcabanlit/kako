import { Field, TextBox } from "@/components/form-field";
import type { TypedTerms } from "@/lib/types";

/** The four numbers that say how something is paid. */
export function TermsFields({ terms, onChange }: { terms: TypedTerms; onChange: (change: Partial<TypedTerms>) => void }) {
  const box = (key: keyof TypedTerms, label: string, placeholder: string, after?: string) => (
    <Field label={label}>
      <TextBox
        inputMode="decimal"
        className="num"
        placeholder={placeholder}
        after={after}
        value={terms[key]}
        onChange={(e) => onChange({ [key]: e.target.value })}
      />
    </Field>
  );
  return (
    <>
      {box("down", "Paid now", "0", "%")}
      {box("months", "Monthly payments", "6")}
      {box("monthly", "Added a month", "0", "%")}
      {box("kept", "Kept by lender", "0", "%")}
    </>
  );
}
