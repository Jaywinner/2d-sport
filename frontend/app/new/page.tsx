'use client';

import {useRouter} from 'next/navigation';
import {useState} from 'react';
import {api} from '@/lib/client';
import {Banner, Card} from '@/components/ui';

const PILOT_TOPIC = 'Why Does Everyone Want to Play Like Pep Guardiola?';

export default function NewEpisodePage() {
  const router = useRouter();
  const [topic, setTopic] = useState('');
  const [description, setDescription] = useState('');
  const [audience, setAudience] = useState('Football fans who watch regularly but do not study tactics deeply');
  const [tone, setTone] = useState('Informative, warm, curious');
  const [minutes, setMinutes] = useState(10);
  const [extra, setExtra] = useState('');
  const [pilot, setPilot] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api<{id: string}>('/episodes', {
        method: 'POST',
        body: JSON.stringify({
          topic,
          description: description || null,
          audience: audience || null,
          tone: tone || null,
          target_duration_sec: Math.round((pilot ? 0.75 : minutes) * 60),
          extra_instructions: extra || null,
          is_pilot: pilot,
        }),
      });
      router.push(`/episodes/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start the episode');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl px-4 sm:px-6 py-6 sm:py-10">
      <div className="eyebrow">New production</div>
      <h1 className="font-serif text-3xl sm:text-4xl leading-tight">Commission an episode</h1>
      <p className="mt-2 text-sm text-navy/65">
        The worker researches, scripts, storyboards, illustrates, inspects, narrates, renders and
        inspects the finished video. It keeps running after you close this tab.
      </p>

      {error ? (
        <div className="mt-4">
          <Banner tone="danger" title="Could not start">{error}</Banner>
        </div>
      ) : null}

      <form onSubmit={submit} className="mt-6 space-y-4">
        <Card title="The story">
          <label className="label" htmlFor="topic">Topic</label>
          <input
            id="topic"
            className="field"
            value={topic}
            onChange={(event) => setTopic(event.target.value)}
            placeholder="e.g. Why does everyone want to play like Pep Guardiola?"
            required
            minLength={4}
          />
          <button
            type="button"
            className="mt-2 text-xs font-bold uppercase tracking-[0.12em] text-navy/55 underline"
            onClick={() => {
              setTopic(PILOT_TOPIC);
              setPilot(true);
            }}
          >
            Use the pilot topic (short production test)
          </button>

          <label className="label mt-4" htmlFor="description">Angle or description (optional)</label>
          <textarea
            id="description"
            className="field min-h-24"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="What is the central question? What should the viewer understand by the end?"
          />
        </Card>

        <Card title="Editorial direction">
          <label className="label" htmlFor="audience">Intended audience</label>
          <input
            id="audience"
            className="field"
            value={audience}
            onChange={(event) => setAudience(event.target.value)}
          />
          <label className="label mt-4" htmlFor="tone">Desired tone</label>
          <input id="tone" className="field" value={tone} onChange={(event) => setTone(event.target.value)} />

          <div className="mt-4">
            <span className="label">Target duration</span>
            <div className="flex items-center gap-3">
              <input
                type="range"
                min={8}
                max={12}
                step={1}
                value={minutes}
                onChange={(event) => setMinutes(Number(event.target.value))}
                disabled={pilot}
                className="w-full accent-[#E1A94B]"
              />
              <span className="font-serif text-xl w-16 text-right">{minutes} min</span>
            </div>
            <p className="text-xs text-navy/55 mt-1">
              Primary output is 16:9, 1920×1080, 30 fps. The short test renders about 45 seconds.
            </p>
          </div>

          <label className="mt-4 flex items-start gap-3 text-sm">
            <input
              type="checkbox"
              checked={pilot}
              onChange={(event) => setPilot(event.target.checked)}
              className="mt-1 h-4 w-4 accent-[#1F3446]"
            />
            <span>
              <span className="font-bold">Short production test</span>
              <span className="block text-navy/60">
                About 45 seconds, three scenes. Use this to validate the pipeline before a full
                episode.
              </span>
            </span>
          </label>

          <label className="label mt-4" htmlFor="extra">Additional instructions (optional)</label>
          <textarea
            id="extra"
            className="field min-h-20"
            value={extra}
            onChange={(event) => setExtra(event.target.value)}
            placeholder="Anything the researcher and writer must respect."
          />
        </Card>

        <button type="submit" className="btn btn-primary w-full" disabled={busy || topic.trim().length < 4}>
          {busy ? 'Starting…' : 'Generate episode'}
        </button>
        <p className="text-xs text-navy/50">
          A job is queued immediately. Progress continues in the background worker, so you can
          close the browser.
        </p>
      </form>
    </div>
  );
}
