import React, { useEffect, useState } from "react";
import { useDisplayLanguage } from "../../state/AppContext";
import { ChevronDown, ChevronRight, Copy, Check, X } from "lucide-react";

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
type ButtonSize = "sm" | "md";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
}

export const Button: React.FC<ButtonProps> = ({
  variant = "secondary",
  size = "md",
  loading = false,
  disabled,
  className = "",
  children,
  ...rest
}) => {
  const base =
    "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors " +
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/60 " +
    "disabled:opacity-45 disabled:pointer-events-none cursor-pointer select-none";
  const sizes = {
    sm: "text-xs px-2.5 py-1.5",
    md: "text-sm px-3.5 py-2",
  };
  const variants = {
    primary: "bg-indigo-600 text-white hover:bg-indigo-700 dark:bg-indigo-500 dark:hover:bg-indigo-400 shadow-xs",
    secondary:
      "bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-subtle)] " +
      "hover:bg-[var(--bg-hover)] shadow-2xs",
    ghost: "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]",
    danger:
      "bg-rose-600 text-white hover:bg-rose-700 dark:bg-rose-600 dark:hover:bg-rose-500 shadow-xs",
  };

  return (
    <button
      disabled={disabled || loading}
      className={`${base} ${sizes[size]} ${variants[variant]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
};

export type PillTone = "neutral" | "success" | "warning" | "danger" | "info";

export const StatusPill: React.FC<{
  tone?: PillTone;
  dot?: boolean;
  children: React.ReactNode;
  className?: string;
}> = ({ tone = "neutral", dot = false, children, className = "" }) => {
  const styles: Record<PillTone, string> = {
    neutral: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
    success: "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
    warning: "bg-amber-50 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
    danger: "bg-rose-50 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
    info: "bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
  };
  const dotColor: Record<PillTone, string> = {
    neutral: "bg-slate-400",
    success: "bg-emerald-500",
    warning: "bg-amber-500",
    danger: "bg-rose-500",
    info: "bg-indigo-500",
  };
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${styles[tone]} ${className}`}
    >
      {dot && <span className={`h-1.5 w-1.5 rounded-full ${dotColor[tone]}`} />}
      {children}
    </span>
  );
};

export const Avatar: React.FC<{
  name: string;
  size?: "sm" | "md" | "lg";
  group?: boolean;
  active?: boolean;
}> = ({ name, size = "md", group = false, active = false }) => {
  const initial = (name.trim()[0] || "?").toUpperCase();
  const dims = size === "sm" ? "h-7 w-7 text-xs" : size === "lg" ? "h-11 w-11 text-base" : "h-9 w-9 text-sm";
  const palette = group
    ? "bg-violet-100 text-violet-700 dark:bg-violet-500/20 dark:text-violet-300"
    : "bg-indigo-100 text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300";

  return (
    <div className={`relative shrink-0 inline-flex items-center justify-center rounded-xl font-semibold ${dims} ${palette}`}>
      {initial}
      {active && (
        <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-emerald-500 ring-2 ring-[var(--bg-surface)]" />
      )}
    </div>
  );
};

export const Card: React.FC<{
  className?: string;
  children: React.ReactNode;
}> = ({ className = "", children }) => (
  <div
    className={`rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-2xs ${className}`}
  >
    {children}
  </div>
);

export const Modal: React.FC<{
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  maxWidth?: string;
  children: React.ReactNode;
}> = ({ open, onClose, title, subtitle, maxWidth = "max-w-lg", children }) => {
  const zh = useDisplayLanguage() === "zh";
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 backdrop-blur-[2px] p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`w-full ${maxWidth} rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-2xl overflow-hidden`}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[var(--border-subtle)] px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-[var(--text-primary)]">{title}</h2>
            {subtitle && <p className="mt-0.5 text-xs text-[var(--text-muted)]">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={zh ? "关闭" : "Close"}
            className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="p-5 max-h-[78vh] overflow-y-auto">{children}</div>
      </div>
    </div>
  );
};

export const ConfirmDialog: React.FC<{
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  body: string;
  confirmLabel: string;
  cancelLabel: string;
  danger?: boolean;
  requirePhrase?: string;
  busy?: boolean;
}> = ({
  open,
  onClose,
  onConfirm,
  title,
  body,
  confirmLabel,
  cancelLabel,
  danger = false,
  requirePhrase,
  busy = false,
}) => {
  const zh = useDisplayLanguage() === "zh";
  const [typed, setTyped] = useState("");
  useEffect(() => {
    if (!open) setTyped("");
  }, [open]);

  const canConfirm = !requirePhrase || typed.trim() === requirePhrase;

  return (
    <Modal open={open} onClose={onClose} title={title} maxWidth="max-w-md">
      <p className="text-sm leading-relaxed text-[var(--text-secondary)]">{body}</p>
      {requirePhrase && (
        <div className="mt-4">
          <label className="block text-xs font-medium text-[var(--text-muted)] mb-1.5">
            {zh ? "输入 " : "Type "}<span className="font-mono font-semibold text-[var(--text-primary)]">{requirePhrase}</span>{zh ? " 确认" : " to confirm"}
          </label>
          <input
            type="text"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-subtle)] px-3 py-2 text-sm text-[var(--text-primary)] focus:outline-none focus:ring-2 focus:ring-rose-500/40"
            autoFocus
          />
        </div>
      )}
      <div className="mt-5 flex items-center justify-end gap-2">
        <Button variant="secondary" onClick={onClose} disabled={busy}>
          {cancelLabel}
        </Button>
        <Button
          variant={danger ? "danger" : "primary"}
          onClick={onConfirm}
          disabled={!canConfirm || busy}
          loading={busy}
        >
          {confirmLabel}
        </Button>
      </div>
    </Modal>
  );
};

export const TechnicalDetails: React.FC<{
  label: string;
  entries: Array<{ key: string; value: string | null | undefined }>;
  onCopy?: (val: string) => void;
}> = ({ label, entries, onCopy }) => {
  const [open, setOpen] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const visible = entries.filter((e) => e.value !== null && e.value !== undefined && e.value !== "");
  if (visible.length === 0) return null;

  return (
    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)]/60">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <span>{label}</span>
      </button>
      {open && (
        <div className="border-t border-[var(--border-subtle)] px-3 py-2.5 space-y-1.5">
          {visible.map((item) => (
            <div key={item.key} className="flex items-center justify-between gap-3 text-xs">
              <span className="text-[var(--text-muted)] shrink-0">{item.key}</span>
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="font-mono text-[11px] text-[var(--text-secondary)] truncate">
                  {item.value}
                </span>
                {onCopy && item.value && (
                  <button
                    type="button"
                    onClick={() => {
                      onCopy(item.value!);
                      setCopiedKey(item.key);
                      setTimeout(() => setCopiedKey(null), 1500);
                    }}
                    className="p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                    title="Copy"
                  >
                    {copiedKey === item.key ? (
                      <Check className="h-3 w-3 text-emerald-500" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export const EmptyState: React.FC<{
  icon?: React.ReactNode;
  title: string;
  body: string;
  action?: React.ReactNode;
}> = ({ icon, title, body, action }) => (
  <div className="flex flex-col items-center justify-center text-center px-6 py-12 max-w-sm mx-auto">
    {icon && (
      <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--bg-subtle)] text-[var(--text-muted)]">
        {icon}
      </div>
    )}
    <h3 className="text-sm font-semibold text-[var(--text-primary)]">{title}</h3>
    <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">{body}</p>
    {action && <div className="mt-4">{action}</div>}
  </div>
);
