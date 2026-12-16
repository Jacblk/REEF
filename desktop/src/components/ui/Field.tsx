import type { InputHTMLAttributes, ReactNode } from "react";

export const control = "w-full min-w-0 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--text-primary)] outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60";

export function Label({ title, children }: { title: string; children: ReactNode }) {
  return <label className="flex min-w-0 flex-col gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
    {title}{children}
  </label>;
}

export function Field({ label, onValue, ...props }: InputHTMLAttributes<HTMLInputElement> & {
  label: string; onValue: (value: string) => void;
}) {
  return <Label title={label}>
    <input className={control} onChange={event => onValue(event.target.value)} {...props} />
  </Label>;
}
