import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";

const BOX =
  "w-full rounded-[10px] border border-line-strong bg-raised text-[14px] text-fg placeholder:text-muted";

/** A label over its control. Extra words for the label go under the control. */
export function Field({
  label,
  hint,
  className = "",
  children,
}: {
  label: string;
  hint?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <label className={`block min-w-0 space-y-1 ${className}`}>
      <span className="block text-[13px] font-semibold text-muted">{label}</span>
      {children}
      {hint && <span className="block text-[12.5px] text-muted">{hint}</span>}
    </label>
  );
}

/** A line of text, with a sign inside the box: ₱ before it, % after it. */
export function TextBox({
  before,
  after,
  className = "",
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { before?: string; after?: string }) {
  return (
    <span className="relative block">
      {before && (
        <span aria-hidden className="absolute inset-y-0 left-3 flex items-center text-[14px] text-muted">
          {before}
        </span>
      )}
      <input {...props} className={`${BOX} h-10 px-3 ${before ? "pl-7" : ""} ${after ? "pr-8" : ""} ${className}`} />
      {after && (
        <span aria-hidden className="absolute inset-y-0 right-3 flex items-center text-[14px] text-muted">
          {after}
        </span>
      )}
    </span>
  );
}

export function PickBox({ className = "", ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={`${BOX} h-10 px-2.5 ${className}`} />;
}

export function WordsBox({ className = "", ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={2} {...props} className={`${BOX} block resize-y px-3 py-2 leading-6 ${className}`} />;
}
