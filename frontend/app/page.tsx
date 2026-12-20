'use client';

import Link from 'next/link';
import {useCallback, useEffect, useState} from 'react';
import {api, formatBytes, remainingLabel} from '@/lib/client';
import {Banner, Card, Empty, Progress, Stat, StatusPill} from '@/components/ui';

type EpisodeSummary = {
  id: string;
  title: string;
  status: string;
  stage_detail: string | null;
  progress: number;
  created_at: string;
  expires_at: string | null;
  remaining_seconds: number | null;
  qa_verdict: string | null;
  approval_status: string;
  video_size: number | null;
  video_duration_sec: number | null;
  storage_bytes: number;
  provider_mode: string;
  is_pilot: boolean;
  error: string | null;
};

type Dashboard = {
  totals: {
    episodes: number;
    active: number;
    awaiting_approval: number;
    approved: number;
    failed: number;
  };
  recent: EpisodeSummary[];
  activity: {id: number; level: string; message: string; created_at: string; episode_id: string | null}[];
  storage: {
    backend: string;
    used_bytes: number;
    quota_bytes: number | null;
    quota_used_pct: number | null;
    objects: number;
    by_kind: {kind: string; objects: number; bytes: number}[];
  };
  providers: {mode: string; simulated: boolean; notice: string; gemini_key_configured?: boolean};
  warnings: string[];
};

export default function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<Dashboard>('/dashboard'));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the dashboard');
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 6000);
    return () => clearInterval(timer);
  }, [load]);

  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6 py-6 sm:py-10 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
        <div>
          <div className="eyebrow">Production desk</div>
          <h1 className="font-serif text-3xl sm:text-4xl leading-tight">Your studio today</h1>
        </div>
        <Link href="/new" className="btn btn-accent w-full sm:w-auto">
          New episode
        </Link>
      </div>

      {error ? <Banner tone="danger" title="Connection problem">{error}</Banner> : null}
      {data && !data.providers.gemini_key_configured ? (
        <Banner tone="warn" title="Add your Gemini key">
          The studio is running the offline providers, so research, illustrations and narration
          are stand-ins rather than real AI output.{' '}
          <Link href="/admin" className="font-bold underline">
            Paste your Gemini API key
          </Link>{' '}
          to switch the pipeline to Gemini.
        </Banner>
      ) : data?.providers.simulated ? (
        <Banner tone="warn" title="Dry run mode">{data.providers.notice}</Banner>
      ) : null}
      {data?.warnings?.map((warning) => (
        <Banner key={warning} tone="warn" title="Configuration warning">
          {warning}
        </Banner>
      ))}

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
        <Stat label="Episodes" value={data?.totals.episodes ?? '—'} />
        <Stat label="In production" value={data?.totals.active ?? '—'} />
        <Stat label="Awaiting approval" value={data?.totals.awaiting_approval ?? '—'} />
        <Stat label="Approved" value={data?.totals.approved ?? '—'} />
        <Stat label="Failed / blocked" value={data?.totals.failed ?? '—'} />
      </div>

      <div className="grid lg:grid-cols-3 gap-4">
        <Card title="Temporary media workspace" className="lg:col-span-1">
          <div className="font-serif text-2xl">{formatBytes(data?.storage.used_bytes)}</div>
          <p className="text-xs text-navy/60 mt-1">
            {data?.storage.backend === 'r2' ? 'Cloudflare R2' : 'Local disk (development)'} ·{' '}
            {data?.storage.objects ?? 0} objects
          </p>
          {data?.storage.quota_bytes ? (
            <div className="mt-3">
              <Progress
                value={data.storage.used_bytes / data.storage.quota_bytes}
                label={`${data.storage.quota_used_pct ?? 0}% of ${formatBytes(data.storage.quota_bytes)} quota`}
              />
            </div>
          ) : null}
          <ul className="mt-4 space-y-1 text-xs text-navy/70">
            {(data?.storage.by_kind ?? []).slice(0, 6).map((row) => (
              <li key={row.kind} className="flex justify-between border-b border-navy/5 pb-1">
                <span className="uppercase tracking-[0.1em] text-[0.65rem]">{row.kind}</span>
                <span>{formatBytes(row.bytes)}</span>
              </li>
            ))}
          </ul>
        </Card>

        <Card
          title="Episodes"
          className="lg:col-span-2"
          action={<span className="text-xs text-navy/50">Auto-refreshing</span>}
        >
          {data && data.recent.length === 0 ? (
            <Empty>No episodes yet. Start with the pilot topic on the New episode screen.</Empty>
          ) : null}
          <ul className="divide-y divide-navy/10">
            {(data?.recent ?? []).map((episode) => (
              <li key={episode.id} className="py-3 first:pt-0 last:pb-0">
                <Link href={`/episodes/${episode.id}`} className="block group">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-serif text-lg leading-snug group-hover:text-navy-soft truncate">
                        {episode.title}
                      </div>
                      <div className="mt-1 text-xs text-navy/55">
                        {episode.stage_detail ?? 'Queued'} · {remainingLabel(episode.remaining_seconds)}
                        {episode.is_pilot ? ' · pilot test' : ''}
                      </div>
                    </div>
                    <StatusPill status={episode.status} />
                  </div>
                  <div className="mt-2">
                    <Progress value={episode.progress} />
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Card title="Recent production activity">
        {data && data.activity.length === 0 ? <Empty>No activity recorded yet.</Empty> : null}
        <ol className="space-y-2">
          {(data?.activity ?? []).slice(0, 12).map((event) => (
            <li key={event.id} className="flex gap-3 text-sm">
              <span
                className={`mt-1.5 h-2 w-2 shrink-0 ${
                  event.level === 'error' ? 'bg-red-600' : event.level === 'warn' ? 'bg-yellow' : 'bg-teal'
                }`}
              />
              <div>
                <div className="text-navy/85">{event.message}</div>
                <div className="text-[0.68rem] text-navy/45">
                  {new Date(event.created_at).toLocaleString()}
                  {event.episode_id ? ` · ${event.episode_id}` : ''}
                </div>
              </div>
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}
