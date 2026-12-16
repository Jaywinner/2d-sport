'use client';

import Link from 'next/link';
import {useParams} from 'next/navigation';
import {useCallback, useEffect, useState} from 'react';
import {api, formatBytes, formatDuration, remainingLabel} from '@/lib/client';
import {Banner, Card, Empty, Progress, StatusPill} from '@/components/ui';

type Episode = {
  id: string;
  title: string;
  topic: string;
  status: string;
  stage_detail: string | null;
  progress: number;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
  remaining_seconds: number | null;
  qa_verdict: string | null;
  qa_score: number | null;
  approval_status: string;
  video_key: string | null;
  video_size: number | null;
  video_duration_sec: number | null;
  storage_bytes: number;
  provider_mode: string;
  providers: {mode: string; images: string[]; narration: string[]; simulated: boolean};
  is_pilot: boolean;
  error: string | null;
  deleted_at: string | null;
};

type Illustration = {
  id: string;
  scene_id: string;
  attempt: number;
  status: string;
  score: number | null;
  feedback: string | null;
  critical_defects: string[];
  storage_key: string | null;
  url: string | null;
  provider: string | null;
  model: string | null;
  reviewed_by: string | null;
  review_note: string | null;
  override: number;
};

type Scene = {
  scene_id: string;
  title: string;
  narration: string;
  duration_sec: number;
  visual_description: string;
  animation: string;
  camera: string;
  on_screen_text: string | null;
  image_qa_status: string;
  tactical_diagram: {type: string; labels: string[]} | null;
};

type Detail = {
  episode: Episode;
  research: {
    central_question: string;
    thesis: string;
    audience: string;
    key_facts: {claim: string; confidence: string}[];
    competing_views: string[];
    narrative_outline: string[];
    notice?: string | null;
  } | null;
  script: {
    title: string;
    sections: {heading: string; kind: string; narration: string}[];
    word_count: number;
    estimated_duration_sec: number;
  } | null;
  storyboard: {scenes: Scene[]; total_duration_sec: number} | null;
  sources: {
    claim: string;
    source_title: string;
    url: string | null;
    publisher: string | null;
    published_at: string | null;
    confidence: string;
  }[];
  illustrations: Illustration[];
  narration: {
    scene_id: string;
    duration_sec: number | null;
    storage_key: string | null;
    voice: string | null;
    provider: string | null;
    qa: {ok?: boolean; issues?: string[]; checks?: {name: string; status: string; detail: string}[]} | null;
  }[];
  qa_reports: {id: string; kind: string; verdict: string; score: number | null; payload: Record<string, unknown>; created_at: string}[];
  jobs: {id: string; status: string; stage: string; attempts: number; error: string | null}[];
  events: {id: number; level: string; message: string; created_at: string; data: unknown}[];
  objects: {key: string; kind: string; size_bytes: number; created_at: string; expires_at: string | null; deleted_at: string | null}[];
  video_url: string | null;
};

const ACTIVE = new Set([
  'QUEUED',
  'RESEARCHING',
  'SCRIPTING',
  'STORYBOARDING',
  'GENERATING_IMAGES',
  'INSPECTING_IMAGES',
  'GENERATING_NARRATION',
  'RENDERING',
  'INSPECTING_VIDEO',
]);

export default function EpisodePage() {
  const params = useParams<{id: string}>();
  const id = params.id;
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [tab, setTab] = useState<'review' | 'story' | 'sources' | 'system'>('review');
  const [note, setNote] = useState('');
  const [override, setOverride] = useState(false);

  const load = useCallback(async () => {
    try {
      setDetail(await api<Detail>(`/episodes/${id}`));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the episode');
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!detail) return;
    if (!ACTIVE.has(detail.episode.status)) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [detail, load]);

  const act = async (label: string, path: string, body?: unknown) => {
    setBusy(label);
    setError(null);
    try {
      await api(path, {method: 'POST', body: body ? JSON.stringify(body) : '{}'});
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusy(null);
    }
  };

  if (!detail) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-10">
        {error ? <Banner tone="danger" title="Could not load episode">{error}</Banner> : <Empty>Loading…</Empty>}
      </div>
    );
  }

  const episode = detail.episode;
  const scenes = detail.storyboard?.scenes ?? [];
  const illustrationsByScene = detail.illustrations.reduce<Record<string, Illustration[]>>((acc, item) => {
    acc[item.scene_id] = [...(acc[item.scene_id] ?? []), item];
    return acc;
  }, {});
  const videoQa = detail.qa_reports.filter((report) => report.kind === 'video').slice(-1)[0];
  const canApprove = episode.status === 'AWAITING_APPROVAL' && ['PASS', 'PASS_WITH_WARNINGS'].includes(episode.qa_verdict ?? '');
  const videoSrc = episode.video_key ? `/api/media/${episode.video_key}` : null;
  const mediaGone = Boolean(episode.deleted_at);

  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6 py-6 sm:py-8 space-y-5">
      <div className="flex items-center justify-between gap-3">
        <Link href="/" className="text-xs font-bold uppercase tracking-[0.12em] text-navy/55">
          ← Studio
        </Link>
        <StatusPill status={episode.status} />
      </div>

      <header>
        <div className="eyebrow">
          {episode.is_pilot ? 'Pilot production test' : 'Episode'} · {episode.id}
        </div>
        <h1 className="font-serif text-2xl sm:text-4xl leading-tight mt-1">{episode.title}</h1>
        <p className="text-sm text-navy/60 mt-1">{episode.stage_detail ?? 'Queued'}</p>
        <div className="mt-3 max-w-xl">
          <Progress value={episode.progress} />
        </div>
      </header>

      {episode.providers?.simulated ? (
        <Banner tone="warn" title="Produced in dry-run mode">
          Some or all of this episode came from offline providers
          {episode.providers.images.length ? ` (images: ${episode.providers.images.join(', ')})` : ''}
          {episode.providers.narration.length
            ? ` (narration: ${episode.providers.narration.join(', ')})`
            : ''}
          . Research and artwork are simulated, not generated. Set PROVIDER_MODE=gemini and
          IMAGE_PROVIDER=cloudflare with real credentials for production output.
        </Banner>
      ) : (
        <p className="text-xs uppercase tracking-[0.18em] text-navy/45">
          Illustrations: {episode.providers?.images.join(', ') || '—'} · Narration:{' '}
          {episode.providers?.narration.join(', ') || '—'}
        </p>
      )}
      {error ? <Banner tone="danger" title="Problem">{error}</Banner> : null}
      {episode.error ? <Banner tone="danger" title="Pipeline reported">{episode.error}</Banner> : null}

      {canApprove ? (
        <Card title="Human approval required" className="border-yellow">
          <p className="text-sm text-navy/75">
            Video QA verdict: <strong>{episode.qa_verdict}</strong> (score {episode.qa_score ?? '—'}).
            Nothing is published automatically. Review the video and QA report, then approve.
          </p>
          <textarea
            className="field mt-3 min-h-16"
            placeholder="Optional approval note (stored in the audit log)"
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
          <div className="mt-3 flex flex-col sm:flex-row gap-2">
            <button
              className="btn btn-accent flex-1"
              disabled={busy !== null}
              onClick={() => act('approve', `/episodes/${id}/approve`, {note: note || null})}
            >
              {busy === 'approve' ? 'Approving…' : 'Approve episode'}
            </button>
            <button
              className="btn btn-ghost flex-1"
              disabled={busy !== null}
              onClick={() => act('reject', `/episodes/${id}/reject`, {note: note || null})}
            >
              Reject and block
            </button>
          </div>
        </Card>
      ) : null}

      {['FAILED', 'BLOCKED'].includes(episode.status) ? (
        <div className="flex flex-wrap gap-2">
          <button
            className="btn btn-primary"
            disabled={busy !== null}
            onClick={() => act('retry', `/episodes/${id}/retry`)}
          >
            {busy === 'retry' ? 'Queuing…' : 'Retry pipeline'}
          </button>
        </div>
      ) : null}

      <div className="flex gap-1 border-b border-navy/15 overflow-x-auto">
        {([
          ['review', 'Review'],
          ['story', 'Script & storyboard'],
          ['sources', 'Sources'],
          ['system', 'System log'],
        ] as const).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`px-3 py-2 text-xs font-bold uppercase tracking-[0.12em] whitespace-nowrap border-b-2 -mb-px ${
              tab === key ? 'border-yellow text-navy' : 'border-transparent text-navy/50'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'review' ? (
        <div className="space-y-5">
          <Card title="Final video">
            {videoSrc ? (
              <div className="space-y-3">
                <video
                  key={videoSrc}
                  controls
                  playsInline
                  preload="metadata"
                  className="w-full bg-black aspect-video"
                  src={videoSrc}
                />
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm">
                  <div>
                    <div className="eyebrow">Duration</div>
                    <div>{formatDuration(episode.video_duration_sec)}</div>
                  </div>
                  <div>
                    <div className="eyebrow">File size</div>
                    <div>{formatBytes(episode.video_size)}</div>
                  </div>
                  <div>
                    <div className="eyebrow">QA verdict</div>
                    <div>{episode.qa_verdict ?? 'pending'}</div>
                  </div>
                  <div>
                    <div className="eyebrow">Expires</div>
                    <div>{episode.expires_at ? new Date(episode.expires_at).toLocaleString() : '—'}</div>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 pt-1">
                  <a className="btn btn-primary" href={`/api/bff/episodes/${id}/download`}>Download MP4</a>
                  <a className="btn btn-ghost" href={`/api/bff/episodes/${id}/bundle`}>Asset bundle</a>
                  <button
                    className="btn btn-danger"
                    disabled={busy !== null}
                    onClick={() => {
                      if (confirm('Delete all media for this episode now? This cannot be undone.')) {
                        act('delete', `/episodes/${id}/delete-now`);
                      }
                    }}
                  >
                    {busy === 'delete' ? 'Deleting…' : 'Delete now'}
                  </button>
                </div>
                <p className="text-xs text-navy/55">
                  {remainingLabel(episode.remaining_seconds)} · retention starts when QA passes, not
                  when you submit a topic.
                </p>
              </div>
            ) : (
              <Empty>
                {mediaGone
                  ? 'The media for this episode has been deleted. Nothing can be downloaded any more.'
                  : `No rendered video yet. The worker is at “${episode.stage_detail ?? episode.status}”.`}
              </Empty>
            )}
          </Card>

          {videoQa ? (
            <Card title={`Video QA · ${videoQa.verdict}`}>
              <p className="text-sm text-navy/75">{String(videoQa.payload.summary ?? '')}</p>
              <ul className="mt-3 space-y-1 text-sm">
                {(videoQa.payload.checks as {name: string; status: string; detail: string}[] | undefined)?.map(
                  (check) => (
                    <li key={check.name} className="flex flex-wrap gap-x-3 gap-y-1 border-b border-navy/5 py-1">
                      <span
                        className={`mt-1.5 h-2 w-2 shrink-0 ${
                          check.status === 'pass' ? 'bg-emerald-600' : check.status === 'warn' ? 'bg-yellow' : 'bg-red-600'
                        }`}
                      />
                      <span className="font-mono text-xs uppercase tracking-wide sm:w-40 shrink-0">{check.name}</span>
                      <span className="text-navy/70 break-words min-w-0 flex-1">{check.detail}</span>
                    </li>
                  ),
                )}
              </ul>
              {(videoQa.payload.issues as string[] | undefined)?.length ? (
                <div className="mt-3">
                  <div className="eyebrow">Issues</div>
                  <ul className="list-disc pl-5 text-sm text-navy/75">
                    {(videoQa.payload.issues as string[]).map((issue) => (
                      <li key={issue}>{issue}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </Card>
          ) : null}

          <Card title={`Illustrations (${detail.illustrations.filter((i) => ['APPROVED', 'MANUAL_APPROVED'].includes(i.status)).length}/${scenes.length} approved)`}>
            {detail.illustrations.length === 0 ? <Empty>No illustrations generated yet.</Empty> : null}
            <div className="space-y-5">
              {scenes.map((scene) => {
                const items = illustrationsByScene[scene.scene_id] ?? [];
                return (
                  <div key={scene.scene_id} className="border-t border-navy/10 pt-3 first:border-0 first:pt-0">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <div>
                        <span className="eyebrow">{scene.scene_id}</span>
                        <h3 className="font-serif text-lg leading-snug">{scene.title}</h3>
                      </div>
                      <span className="text-xs uppercase tracking-[0.1em] text-navy/50">
                        image QA: {scene.image_qa_status}
                      </span>
                    </div>
                    <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      {items.map((illustration) => (
                        <figure key={illustration.id} className="border border-navy/10 bg-cream">
                          {illustration.storage_key ? (
                            <img
                              src={`/api/media/${illustration.storage_key}`}
                              alt={`${scene.title} attempt ${illustration.attempt}`}
                              className="w-full aspect-video object-cover"
                              loading="lazy"
                              onError={(event) => {
                                event.currentTarget.style.display = 'none';
                              }}
                            />
                          ) : (
                            <div className="flex aspect-video items-center justify-center bg-navy/5 text-xs text-navy/45">
                              File no longer stored
                            </div>
                          )}
                          <figcaption className="p-2 text-xs space-y-1">
                            <div className="flex items-center justify-between">
                              <span className="font-bold uppercase tracking-[0.1em]">
                                Attempt {illustration.attempt}
                              </span>
                              <span
                                className={
                                  illustration.status === 'REJECTED' || illustration.status === 'BLOCKED'
                                    ? 'text-red-700 font-bold'
                                    : 'text-emerald-700 font-bold'
                                }
                              >
                                {illustration.status}
                              </span>
                            </div>
                            <div className="text-navy/65">Score {illustration.score ?? '—'}/100</div>
                            {illustration.critical_defects.length ? (
                              <div className="text-red-700">
                                Critical: {illustration.critical_defects.join(', ')}
                              </div>
                            ) : null}
                            {illustration.feedback ? (
                              <p className="text-navy/60 line-clamp-3">{illustration.feedback}</p>
                            ) : null}
                            {illustration.override ? (
                              <p className="text-yellow-800">
                                Override by {illustration.reviewed_by}: {illustration.review_note}
                              </p>
                            ) : null}
                            <div className="flex flex-wrap gap-1 pt-1">
                              {mediaGone ? (
                                <span className="text-navy/50">Media deleted</span>
                              ) : null}
                              {!mediaGone && !['APPROVED', 'MANUAL_APPROVED'].includes(illustration.status) ? (
                                <button
                                  className="btn btn-ghost !min-h-8 !py-1 !px-2 !text-[0.6rem]"
                                  disabled={busy !== null}
                                  onClick={() =>
                                    act('review', `/episodes/${id}/illustrations/${illustration.id}/review`, {
                                      action: 'approve',
                                      note: note || null,
                                      allow_override: override,
                                    })
                                  }
                                >
                                  Approve
                                </button>
                              ) : null}
                              {!mediaGone ? (
                                <>
                                  <button
                                    className="btn btn-ghost !min-h-8 !py-1 !px-2 !text-[0.6rem]"
                                    disabled={busy !== null}
                                    onClick={() =>
                                      act('review', `/episodes/${id}/illustrations/${illustration.id}/review`, {
                                        action: 'regenerate',
                                        note: note || null,
                                      })
                                    }
                                  >
                                    Regenerate
                                  </button>
                                  <a
                                    className="btn btn-ghost !min-h-8 !py-1 !px-2 !text-[0.6rem]"
                                    href={`/api/media/${illustration.storage_key}`}
                                    download
                                  >
                                    Save
                                  </a>
                                </>
                              ) : null}
                            </div>
                          </figcaption>
                        </figure>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="mt-4 border-t border-navy/10 pt-3">
              <label className="label" htmlFor="review-note">Review note (used for approvals and overrides)</label>
              <input
                id="review-note"
                className="field"
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="Why is this acceptable?"
              />
              <label className="mt-2 flex items-center gap-2 text-xs text-navy/70">
                <input
                  type="checkbox"
                  checked={override}
                  onChange={(event) => setOverride(event.target.checked)}
                  className="h-4 w-4 accent-[#1C1C1C]"
                />
                Allow override of a critical defect (recorded against your account)
              </label>
            </div>
          </Card>

          <Card title={`Narration (${detail.narration.length} segments)`}>
            {detail.narration.length === 0 ? <Empty>No narration generated yet.</Empty> : null}
            <ul className="space-y-3">
              {detail.narration.map((segment) => (
                <li key={segment.scene_id} className="border-b border-navy/5 pb-2 last:border-0">
                  <div className="flex flex-wrap justify-between gap-2 text-sm">
                    <span className="font-bold uppercase tracking-[0.1em] text-xs">{segment.scene_id}</span>
                    <span className="text-navy/60">
                      {formatDuration(segment.duration_sec)} · {segment.voice ?? 'voice'} ·{' '}
                      {segment.provider ?? 'provider'}
                    </span>
                  </div>
                  {segment.storage_key ? (
                    <audio className="w-full mt-1" controls preload="none" src={`/api/media/${segment.storage_key}`} />
                  ) : null}
                  {segment.qa?.issues?.length ? (
                    <p className="text-xs text-yellow-800 mt-1">QA: {segment.qa.issues.join('; ')}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      ) : null}

      {tab === 'story' ? (
        <div className="space-y-5">
          <Card title="Script">
            {detail.script ? (
              <>
                <div className="text-xs text-navy/55">
                  {detail.script.word_count} words · about {Math.round(detail.script.estimated_duration_sec / 60)} minutes
                </div>
                <ol className="mt-3 space-y-4">
                  {detail.script.sections.map((section, index) => (
                    <li key={`${section.heading}-${index}`}>
                      <div className="eyebrow">{section.kind}</div>
                      <h3 className="font-serif text-lg">{section.heading}</h3>
                      <p className="text-sm text-navy/80 leading-relaxed mt-1">{section.narration}</p>
                    </li>
                  ))}
                </ol>
              </>
            ) : (
              <Empty>Script not generated yet.</Empty>
            )}
          </Card>

          <Card title={`Storyboard (${scenes.length} scenes · ${formatDuration(detail.storyboard?.total_duration_sec)})`}>
            {scenes.length === 0 ? <Empty>Storyboard not generated yet.</Empty> : null}
            <ul className="space-y-3">
              {scenes.map((scene) => (
                <li key={scene.scene_id} className="border border-navy/10 p-3">
                  <div className="flex flex-wrap justify-between gap-2">
                    <div className="font-serif text-lg">
                      <span className="eyebrow mr-2">{scene.scene_id}</span>
                      {scene.title}
                    </div>
                    <div className="text-xs text-navy/55">
                      {formatDuration(scene.duration_sec)} · {scene.animation} · {scene.camera}
                    </div>
                  </div>
                  <p className="text-sm text-navy/75 mt-1">{scene.narration}</p>
                  <p className="text-xs text-navy/55 mt-1">{scene.visual_description}</p>
                  {scene.tactical_diagram ? (
                    <p className="text-xs text-navy/60 mt-1">
                      Diagram: {scene.tactical_diagram.type} ({scene.tactical_diagram.labels.join(', ')})
                    </p>
                  ) : null}
                  {scene.on_screen_text ? (
                    <p className="text-xs text-navy/60 mt-1">On-screen: {scene.on_screen_text}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      ) : null}

      {tab === 'sources' ? (
        <div className="space-y-5">
          <Card title="Research brief">
            {detail.research ? (
              <>
                {detail.research.notice ? (
                  <Banner tone="warn" title="Notice">{detail.research.notice}</Banner>
                ) : null}
                <div className="mt-3">
                  <div className="eyebrow">Central question</div>
                  <p className="font-serif text-xl">{detail.research.central_question}</p>
                </div>
                <div className="mt-3">
                  <div className="eyebrow">Thesis</div>
                  <p className="text-sm text-navy/80">{detail.research.thesis}</p>
                </div>
                <div className="mt-3">
                  <div className="eyebrow">Competing interpretations</div>
                  <ul className="list-disc pl-5 text-sm text-navy/80">
                    {detail.research.competing_views.map((view) => (
                      <li key={view}>{view}</li>
                    ))}
                  </ul>
                </div>
              </>
            ) : (
              <Empty>Research not generated yet.</Empty>
            )}
          </Card>

          <Card title={`Sourced claims (${detail.sources.length})`}>
            {detail.sources.length === 0 ? <Empty>No sources recorded.</Empty> : null}
            <ul className="space-y-3">
              {detail.sources.map((source, index) => (
                <li key={`${source.claim}-${index}`} className="border-b border-navy/5 pb-2 last:border-0">
                  <p className="text-sm text-navy/85">{source.claim}</p>
                  <p className="text-xs text-navy/55 mt-1">
                    {source.url ? (
                      <a href={source.url} target="_blank" rel="noreferrer" className="underline">
                        {source.source_title}
                      </a>
                    ) : (
                      source.source_title
                    )}
                    {source.publisher ? ` · ${source.publisher}` : ''}
                    {source.published_at ? ` · ${source.published_at}` : ''}
                    {` · confidence: ${source.confidence}`}
                  </p>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      ) : null}

      {tab === 'system' ? (
        <div className="space-y-5">
          <Card title="Stored objects and expiry">
            <ul className="text-xs font-mono space-y-1">
              {detail.objects.map((object) => (
                <li key={object.key} className="flex flex-wrap justify-between gap-2 border-b border-navy/5 py-1">
                  <span className="break-all">{object.key}</span>
                  <span className="text-navy/55">
                    {formatBytes(object.size_bytes)} ·{' '}
                    {object.deleted_at ? 'deleted' : object.expires_at ? `expires ${new Date(object.expires_at).toLocaleDateString()}` : 'no expiry set'}
                  </span>
                </li>
              ))}
            </ul>
            {detail.objects.length === 0 ? <Empty>No objects stored.</Empty> : null}
          </Card>

          <Card title="Jobs">
            <ul className="space-y-2 text-sm">
              {detail.jobs.map((job) => (
                <li key={job.id} className="flex flex-wrap justify-between gap-2 border-b border-navy/5 pb-1">
                  <span className="font-mono text-xs">{job.id}</span>
                  <span>
                    {job.status} · {job.stage} · attempt {job.attempts}
                  </span>
                </li>
              ))}
            </ul>
            {detail.jobs.length === 0 ? <Empty>No jobs recorded.</Empty> : null}
          </Card>

          <Card title="Event log">
            <ul className="space-y-2 text-sm">
              {detail.events.map((event) => (
                <li key={event.id} className="flex gap-3">
                  <span
                    className={`mt-1.5 h-2 w-2 shrink-0 ${
                      event.level === 'error' ? 'bg-red-600' : event.level === 'warn' ? 'bg-yellow' : 'bg-teal'
                    }`}
                  />
                  <div>
                    <div className="text-navy/85">{event.message}</div>
                    <div className="text-[0.68rem] text-navy/45">{new Date(event.created_at).toLocaleString()}</div>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      ) : null}
    </div>
  );
}
