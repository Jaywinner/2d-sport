'use client';

import {useCallback, useEffect, useState} from 'react';
import {api, formatBytes} from '@/lib/client';
import {Banner, Card, Empty} from '@/components/ui';

type CleanupRun = {
  id: number;
  started_at: string;
  finished_at: string | null;
  deleted_count: number;
  failed_count: number;
  bytes_freed: number;
  status: string;
  details: {deleted?: string[]; failures?: {key: string; error: string}[]; dry_run?: boolean} | null;
};

type CleanupStatus = {
  runs: CleanupRun[];
  pending_expired: {objects: number; bytes: number};
  delete_failures: {key: string; delete_attempts: number; last_error: string | null}[];
};

type StorageDetail = {
  usage: {
    backend: string;
    used_bytes: number;
    quota_bytes: number | null;
    quota_used_pct: number | null;
    objects: number;
    by_kind: {kind: string; objects: number; bytes: number}[];
  };
  objects: {
    key: string;
    kind: string;
    size_bytes: number;
    created_at: string;
    expires_at: string | null;
    deleted_at: string | null;
    delete_attempts: number;
    last_error: string | null;
  }[];
};

type Config = {
  env: string;
  providers: {
    mode: string;
    simulated: boolean;
    notice: string;
    models: Record<string, string>;
    providers?: Record<string, string | boolean>;
  };
  storage: {backend: string; quota_bytes: number};
  retention_days: number;
  failed_retention_hours: number;
  quality: {image_score_threshold: number; max_image_attempts: number; max_video_corrections: number};
  video: {width: number; height: number; fps: number};
  warnings: string[];
  youtube: {configured: boolean; default_privacy: string};
};

type QuotaDetail = {
  day: string;
  usage: {kind: string; spent: number; cap: number; remaining: number}[];
  reset_at: string;
};

export default function AdminPage() {
  const [cleanup, setCleanup] = useState<CleanupStatus | null>(null);
  const [storage, setStorage] = useState<StorageDetail | null>(null);
  const [config, setConfig] = useState<Config | null>(null);
  const [quota, setQuota] = useState<QuotaDetail | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [cleanupData, storageData, configData, quotaData] = await Promise.all([
        api<CleanupStatus>('/admin/cleanup'),
        api<StorageDetail>('/admin/storage'),
        api<Config>('/config'),
        api<QuotaDetail>('/admin/quota'),
      ]);
      setCleanup(cleanupData);
      setStorage(storageData);
      setConfig(configData);
      setQuota(quotaData);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load system data');
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const runCleanup = async (dryRun: boolean) => {
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      const result = await api<{deleted: number; failed: number; bytes_freed: number; status: string}>(
        `/admin/cleanup?dry_run=${dryRun ? 'true' : 'false'}`,
        {method: 'POST'},
      );
      setMessage(
        `${dryRun ? 'Dry run' : 'Cleanup'} finished: ${result.deleted} object(s), ${formatBytes(result.bytes_freed)}, ${result.failed} failure(s) — ${result.status}`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cleanup failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6 py-6 sm:py-8 space-y-5">
      <div>
        <div className="eyebrow">Operations</div>
        <h1 className="font-serif text-3xl sm:text-4xl">Storage &amp; system</h1>
        <p className="text-sm text-navy/60 mt-1">
          Retention policy: completed episodes expire {config?.retention_days ?? 7} days after QA
          passes. Failed or abandoned runs are cleared after {config?.failed_retention_hours ?? 48} hours.
        </p>
      </div>

      {error ? <Banner tone="danger" title="Problem">{error}</Banner> : null}
      {message ? <Banner tone="info" title="Cleanup">{message}</Banner> : null}
      {config?.providers.simulated ? (
        <Banner tone="warn" title="Dry run mode">{config.providers.notice}</Banner>
      ) : null}
      {config?.warnings?.map((warning) => (
        <Banner key={warning} tone="warn" title="Configuration warning">{warning}</Banner>
      ))}

      <Card title="Daily AI budget">
        <p className="text-xs text-navy/60">
          Every metered call is counted here before it is sent. When a cap is reached the
          episode waits for the reset instead of failing, and the reply cache means the
          resumed run does not pay again for scenes it already has.
        </p>
        <ul className="mt-3 text-xs text-navy/70">
          {(quota?.usage ?? []).map((row) => (
            <li key={row.kind} className="border-b border-navy/5 py-1.5">
              <div className="flex justify-between">
                <span className="uppercase tracking-[0.1em] text-[0.65rem]">{row.kind}</span>
                <span>
                  {row.spent} / {row.cap || '∞'} used · {row.cap ? `${row.remaining} left` : 'uncapped'}
                </span>
              </div>
              <div className="mt-1 h-1.5 bg-navy/10">
                <div
                  className="h-full bg-amber"
                  style={{width: `${row.cap ? Math.min(100, (row.spent / row.cap) * 100) : 0}%`}}
                />
              </div>
            </li>
          ))}
        </ul>
        <p className="text-xs text-navy/50 mt-2">
          {quota ? `Counters reset ${new Date(quota.reset_at).toLocaleString()}.` : ''}
        </p>
      </Card>

      <div className="grid lg:grid-cols-2 gap-4">
        <Card title="Temporary media workspace">
          <div className="font-serif text-3xl">{formatBytes(storage?.usage.used_bytes)}</div>
          <p className="text-xs text-navy/60 mt-1">
            {storage?.usage.backend === 'r2' ? 'Cloudflare R2' : 'Local disk (development)'} ·{' '}
            {storage?.usage.objects ?? 0} objects
            {storage?.usage.quota_bytes
              ? ` · ${storage.usage.quota_used_pct ?? 0}% of ${formatBytes(storage.usage.quota_bytes)}`
              : ''}
          </p>
          <ul className="mt-3 text-xs text-navy/70">
            {(storage?.usage.by_kind ?? []).map((row) => (
              <li key={row.kind} className="flex justify-between border-b border-navy/5 py-1">
                <span className="uppercase tracking-[0.1em] text-[0.65rem]">
                  {row.kind} ({row.objects})
                </span>
                <span>{formatBytes(row.bytes)}</span>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2 mt-4">
            <button className="btn btn-ghost" disabled={busy} onClick={() => runCleanup(true)}>
              Preview cleanup
            </button>
            <button className="btn btn-primary" disabled={busy} onClick={() => runCleanup(false)}>
              Run cleanup now
            </button>
          </div>
          <p className="text-xs text-navy/50 mt-2">
            Pending expiry: {cleanup?.pending_expired.objects ?? 0} object(s),{' '}
            {formatBytes(cleanup?.pending_expired.bytes)}.
          </p>
        </Card>

        <Card title="Providers and quality gates">
          <dl className="text-sm space-y-2">
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">Provider mode</dt>
              <dd className="font-bold">{config?.providers.mode}</dd>
            </div>
            {['text', 'vision', 'image', 'tts'].map((capability) => (
              <div key={capability} className="flex justify-between gap-3">
                <dt className="text-navy/60">{capability} provider</dt>
                <dd className="font-mono text-xs">
                  {String(config?.providers.providers?.[capability] ?? '—')}
                </dd>
              </div>
            ))}
            {Object.entries(config?.providers.models ?? {}).map(([key, value]) => (
              <div key={key} className="flex justify-between gap-3">
                <dt className="text-navy/60">{key} model</dt>
                <dd className="font-mono text-xs">{value}</dd>
              </div>
            ))}
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">Image pass mark</dt>
              <dd>{config?.quality.image_score_threshold}/100</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">Max image attempts</dt>
              <dd>{config?.quality.max_image_attempts}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">Max video corrections</dt>
              <dd>{config?.quality.max_video_corrections}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">Video output</dt>
              <dd>
                {config?.video.width}×{config?.video.height} @ {config?.video.fps}fps
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-navy/60">YouTube publishing</dt>
              <dd>
                {config?.youtube.configured
                  ? `configured (default: ${config.youtube.default_privacy})`
                  : 'not configured'}
              </dd>
            </div>
          </dl>
        </Card>
      </div>

      <Card title="Cleanup runs">
        {cleanup && cleanup.runs.length === 0 ? <Empty>No cleanup has run yet.</Empty> : null}
        <ul className="space-y-3">
          {(cleanup?.runs ?? []).map((run) => (
            <li key={run.id} className="border-b border-navy/5 pb-2 text-sm">
              <div className="flex flex-wrap justify-between gap-2">
                <span>{new Date(run.started_at).toLocaleString()}</span>
                <span className="text-navy/60">
                  {run.deleted_count} deleted · {formatBytes(run.bytes_freed)} · {run.failed_count} failed ·{' '}
                  {run.status}
                </span>
              </div>
              {run.details?.failures?.length ? (
                <p className="text-xs text-red-700 mt-1">
                  {run.details.failures.map((failure) => `${failure.key}: ${failure.error}`).join(' | ')}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      </Card>

      {cleanup?.delete_failures.length ? (
        <Card title="Deletion retries pending">
          <ul className="text-xs space-y-1">
            {cleanup.delete_failures.map((failure) => (
              <li key={failure.key} className="border-b border-navy/5 py-1">
                <span className="font-mono break-all">{failure.key}</span> · attempts {failure.delete_attempts} ·{' '}
                {failure.last_error}
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      <Card title="Objects">
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-navy/50 uppercase tracking-[0.1em]">
              <tr>
                <th className="py-1">Key</th>
                <th className="py-1">Kind</th>
                <th className="py-1">Size</th>
                <th className="py-1">Expires</th>
              </tr>
            </thead>
            <tbody>
              {(storage?.objects ?? []).slice(0, 100).map((object) => (
                <tr key={object.key} className="border-t border-navy/5">
                  <td className="py-1 font-mono break-all">{object.key}</td>
                  <td className="py-1">{object.kind}</td>
                  <td className="py-1">{formatBytes(object.size_bytes)}</td>
                  <td className="py-1">
                    {object.deleted_at
                      ? 'deleted'
                      : object.expires_at
                        ? new Date(object.expires_at).toLocaleDateString()
                        : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
