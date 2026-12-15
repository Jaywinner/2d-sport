'use client';

import {statusLabels} from '@/lib/client';

const TONES: Record<string, string> = {
  QUEUED: 'bg-navy/8 text-navy border-navy/20',
  RESEARCHING: 'bg-teal/20 text-navy border-teal/50',
  SCRIPTING: 'bg-teal/20 text-navy border-teal/50',
  STORYBOARDING: 'bg-teal/20 text-navy border-teal/50',
  GENERATING_IMAGES: 'bg-teal/20 text-navy border-teal/50',
  INSPECTING_IMAGES: 'bg-teal/20 text-navy border-teal/50',
  GENERATING_NARRATION: 'bg-teal/20 text-navy border-teal/50',
  RENDERING: 'bg-teal/20 text-navy border-teal/50',
  INSPECTING_VIDEO: 'bg-teal/20 text-navy border-teal/50',
  AWAITING_APPROVAL: 'bg-yellow/25 text-navy border-yellow',
  APPROVED: 'bg-emerald-100 text-emerald-900 border-emerald-300',
  COMPLETED: 'bg-emerald-100 text-emerald-900 border-emerald-300',
  FAILED: 'bg-red-100 text-red-900 border-red-300',
  BLOCKED: 'bg-red-100 text-red-900 border-red-300',
};

export function StatusPill({status}: {status: string}) {
  const tone = TONES[status] ?? 'bg-navy/5 text-navy border-navy/20';
  return (
    <span
      className={`inline-flex items-center border px-2.5 py-1 text-[0.62rem] font-bold uppercase tracking-[0.14em] ${tone}`}
    >
      {statusLabels[status] ?? status}
    </span>
  );
}

export function Progress({value, label}: {value: number; label?: string}) {
  const percent = Math.max(0, Math.min(100, Math.round(value * 100)));
  return (
    <div className="w-full">
      <div className="h-2 w-full bg-navy/10 overflow-hidden">
        <div
          className="h-full bg-yellow transition-[width] duration-500"
          style={{width: `${percent}%`}}
        />
      </div>
      {label ? <div className="mt-1 text-xs text-navy/60">{label}</div> : null}
    </div>
  );
}

export function Card({
  children,
  className = '',
  title,
  action,
}: {
  children: React.ReactNode;
  className?: string;
  title?: string;
  action?: React.ReactNode;
}) {
  return (
    <section className={`card ${className}`}>
      {title ? (
        <header className="flex items-center justify-between gap-3 border-b border-navy/10 px-4 py-3">
          <h2 className="eyebrow">{title}</h2>
          {action}
        </header>
      ) : null}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({label, value, hint}: {label: string; value: string | number; hint?: string}) {
  return (
    <div className="card-flat px-3 py-3">
      <div className="eyebrow">{label}</div>
      <div className="mt-1 font-serif text-2xl leading-none">{value}</div>
      {hint ? <div className="mt-1 text-[0.68rem] text-navy/55">{hint}</div> : null}
    </div>
  );
}

export function Banner({
  tone = 'info',
  title,
  children,
}: {
  tone?: 'info' | 'warn' | 'danger';
  title: string;
  children?: React.ReactNode;
}) {
  const tones = {
    info: 'border-teal/50 bg-teal/10',
    warn: 'border-yellow bg-yellow/15',
    danger: 'border-red-300 bg-red-50',
  } as const;
  return (
    <div className={`border-l-4 px-3 py-2 text-sm ${tones[tone]}`}>
      <div className="font-bold uppercase tracking-[0.12em] text-[0.68rem]">{title}</div>
      {children ? <div className="mt-1 text-navy/80">{children}</div> : null}
    </div>
  );
}

export function Empty({children}: {children: React.ReactNode}) {
  return <p className="text-sm text-navy/55">{children}</p>;
}
