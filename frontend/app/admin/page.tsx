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

type ProviderDetail = {
  settings: {
    provider_mode: string;
    provider_mode_source: string;
    capabilities: Record<string, string>;
    gemini: {
      key_set: boolean;
      key_source: string | null;
      key_hint: string | null;
      models: Record<string, string>;
    };
    cloudflare: {
      configured: boolean;
      account_id: string;
      account_id_source: string;
      token_set: boolean;
      token_source: string | null;
      token_hint: string | null;
      model: string;
      model_source: string;
      text_model: string;
      text_model_source: string;
      vision_model: string;
      vision_model_source: string;
    };
    password: {from_dashboard: boolean; source: string};
  };
  providers: {mode: string; simulated: boolean; notice: string; vision_is_rule_based?: boolean};
  secrets: {path: string; exists: boolean};
};

type TestResult = {
  ok: boolean;
  reason: string;
  detail: string;
  hint?: string | null;
  latency_ms?: number;
  model?: string;
  models_seen?: string[];
};

type AuditEntry = {actor: string; action: string; detail: string; created_at: string};

export default function AdminPage() {
  const [cleanup, setCleanup] = useState<CleanupStatus | null>(null);
  const [storage, setStorage] = useState<StorageDetail | null>(null);
  const [config, setConfig] = useState<Config | null>(null);
  const [quota, setQuota] = useState<QuotaDetail | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [providers, setProviders] = useState<ProviderDetail | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [apiKey, setApiKey] = useState('');
  const [models, setModels] = useState<Record<string, string>>({});
  const [testResult, setTestResult] = useState<TestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [savingKey, setSavingKey] = useState(false);
  const [cfAccount, setCfAccount] = useState('');
  const [cfTextModel, setCfTextModel] = useState('');
  const [cfVisionModel, setCfVisionModel] = useState('');
  const [cfToken, setCfToken] = useState('');
  const [cfModel, setCfModel] = useState('');
  const [cfTest, setCfTest] = useState<TestResult | null>(null);
  const [cfTesting, setCfTesting] = useState(false);
  const [passwordForm, setPasswordForm] = useState({current: '', next: ''});
  const [passwordMessage, setPasswordMessage] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [cleanupData, storageData, configData, quotaData, providerData, auditData] =
        await Promise.all([
          api<CleanupStatus>('/admin/cleanup'),
          api<StorageDetail>('/admin/storage'),
          api<Config>('/config'),
          api<QuotaDetail>('/admin/quota'),
          api<ProviderDetail>('/admin/providers'),
          api<{entries: AuditEntry[]}>('/admin/audit'),
        ]);
      setCleanup(cleanupData);
      setStorage(storageData);
      setConfig(configData);
      setQuota(quotaData);
      setProviders(providerData);
      setAudit(auditData.entries);
      setModels(providerData.settings.gemini.models);
      setCfModel((current) => current || providerData.settings.cloudflare.model);
      setCfTextModel((current) => current || providerData.settings.cloudflare.text_model);
      setCfVisionModel((current) => current || providerData.settings.cloudflare.vision_model);
      setCfAccount((current) => current || providerData.settings.cloudflare.account_id);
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

  const saveProviders = async (payload: Record<string, unknown>) => {
    setSavingKey(true);
    setError(null);
    setMessage(null);
    try {
      const updated = await api<ProviderDetail>('/admin/providers', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      setProviders(updated);
      setModels(updated.settings.gemini.models);
      setApiKey('');
      setMessage(
        updated.settings.provider_mode === 'gemini'
          ? 'Saved. Run a connection test to confirm the key works before starting an episode.'
          : 'Saved. The studio is running the offline providers.',
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the settings');
    } finally {
      setSavingKey(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const result = await api<TestResult>('/admin/providers/test', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      setTestResult(result);
    } catch (err) {
      setTestResult({
        ok: false,
        reason: 'request_failed',
        detail: err instanceof Error ? err.message : 'The test request failed',
      });
    } finally {
      setTesting(false);
    }
  };

  const saveCloudflare = async (payload: Record<string, unknown>) => {
    setSavingKey(true);
    setError(null);
    setMessage(null);
    try {
      const updated = await api<ProviderDetail>('/admin/providers', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      setProviders(updated);
      setCfToken('');
      setMessage('Saved. Run the Workers AI test to confirm the account can draw.');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the Cloudflare settings');
    } finally {
      setSavingKey(false);
    }
  };

  const testCloudflare = async () => {
    setCfTesting(true);
    setCfTest(null);
    try {
      setCfTest(
        await api<TestResult>('/admin/providers/test', {
          method: 'POST',
          body: JSON.stringify({
            target: 'cloudflare',
            account_id: cfAccount.trim() || undefined,
            api_token: cfToken.trim() || undefined,
          }),
        }),
      );
    } catch (err) {
      setCfTest({
        ok: false,
        reason: 'request_failed',
        detail: err instanceof Error ? err.message : 'The test request failed',
      });
    } finally {
      setCfTesting(false);
    }
  };

  const changePassword = async (event: React.FormEvent) => {
    event.preventDefault();
    setPasswordMessage(null);
    setPasswordError(null);
    try {
      await api('/admin/password', {
        method: 'PUT',
        body: JSON.stringify({
          current_password: passwordForm.current,
          new_password: passwordForm.next,
        }),
      });
      setPasswordForm({current: '', next: ''});
      setPasswordMessage('Password changed. Any other signed-in browser has been signed out.');
      await load();
    } catch (err) {
      setPasswordError(err instanceof Error ? err.message : 'Could not change the password');
    }
  };

  const gemini = providers?.settings.gemini;
  const cloudflare = providers?.settings.cloudflare;
  const imageProvider = providers?.settings.capabilities.image ?? 'offline';
  const capability = (kind: string) => providers?.settings.capabilities[kind] ?? 'offline';
  const mode = providers?.settings.provider_mode ?? 'offline';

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

      <Card title="AI providers & credentials">
        <p className="text-xs text-navy/60">
          The studio runs on Gemini, or on the offline providers that need no key. A key you
          paste here is stored on the server only: it is never sent back to this page, and it
          is kept out of the database so a database copy cannot leak it.
        </p>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
            Mode
          </span>
          {(['gemini', 'offline'] as const).map((option) => (
            <button
              key={option}
              className={mode === option ? 'btn btn-primary' : 'btn btn-ghost'}
              disabled={savingKey}
              onClick={() => saveProviders({provider_mode: option})}
            >
              {option === 'gemini' ? 'Gemini' : 'Offline'}
            </button>
          ))}
          <span className="text-xs text-navy/50">
            currently {mode} (from {providers?.settings.provider_mode_source ?? 'environment'})
          </span>
        </div>

        <div className="mt-4 border-t border-navy/10 pt-4">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
              Gemini API key
            </span>
            <span className="text-xs text-navy/60">
              {gemini?.key_set
                ? `loaded ${gemini.key_hint} from ${gemini.key_source}`
                : 'no key configured'}
            </span>
          </div>
          <div className="mt-2 flex flex-col sm:flex-row gap-2">
            <input
              className="field flex-1"
              type="password"
              name="gemini-api-key"
              autoComplete="off"
              spellCheck={false}
              placeholder={gemini?.key_set ? 'Paste a new key to replace it' : 'Paste your API key'}
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
            />
            <button
              className="btn btn-primary"
              disabled={savingKey || apiKey.trim().length < 20}
              onClick={() => saveProviders({gemini_api_key: apiKey.trim(), provider_mode: 'gemini'})}
            >
              {savingKey ? 'Saving…' : 'Save key'}
            </button>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button className="btn btn-ghost" disabled={testing || !gemini?.key_set} onClick={testConnection}>
              {testing ? 'Testing…' : 'Test connection'}
            </button>
            {gemini?.key_set ? (
              <button
                className="btn btn-ghost"
                disabled={savingKey}
                onClick={() => saveProviders({clear_key: true})}
              >
                Remove key
              </button>
            ) : null}
          </div>
          <p className="text-xs text-navy/50 mt-2">
            Any Google AI Studio key works, in either format (<code>AIza…</code> or{' '}
            <code>AQ.…</code>). The test makes one real request, so a working key also proves
            the free-tier quota is not exhausted. Nothing is charged by the test.
          </p>
        </div>

        {testResult ? (
          <div className="mt-3">
            <Banner
              tone={testResult.ok ? 'info' : 'danger'}
              title={testResult.ok ? 'Connection works' : 'Connection failed'}
            >
              {testResult.detail}
              {testResult.hint ? <div className="mt-1">{testResult.hint}</div> : null}
            </Banner>
          </div>
        ) : null}

        <div className="mt-4 border-t border-navy/10 pt-4">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
              Illustrations
            </span>
            <span className="text-xs text-navy/60">drawing with {imageProvider}</span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {(
              [
                ['', 'Auto'],
                ['vector', 'Vector studio'],
                ['cloudflare', 'Cloudflare'],
                ['gemini', 'Gemini'],
              ] as const
            ).map(([value, label]) => (
              <button
                key={label}
                className={
                  (imageProvider === (value || mode) ? 'btn btn-primary' : 'btn btn-ghost')
                }
                disabled={savingKey}
                onClick={() => saveCloudflare({image_provider: value})}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="text-xs text-navy/50 mt-2">
            <strong>Vector studio</strong> draws the house style on this machine: free, instant and
            perfectly on-palette, but diagrams rather than painted scenes.{' '}
            <strong>Cloudflare</strong> paints real illustrations on Workers AI, which has a daily
            free allowance measured in Neurons. Nothing is charged beyond the free plan.
          </p>

          <div className="mt-4 rounded-md bg-cream/70 p-3">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
                Words &amp; inspection
              </span>
              <span className="text-xs text-navy/60">
                research with {capability('text')}, inspecting with {capability('vision')}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button
                className="btn btn-primary"
                disabled={savingKey}
                onClick={() =>
                  saveCloudflare({
                    text_provider: 'cloudflare',
                    vision_provider: 'cloudflare',
                    image_provider: 'cloudflare',
                    tts_provider: 'gemini',
                  })
                }
              >
                Cloudflare for words &amp; pictures, Gemini for voice
              </button>
            </div>
            <p className="text-xs text-navy/50 mt-2">
              Use this when a Gemini free tier is spent. Workers AI carries research, script,
              storyboard and image inspection on one daily Neuron allowance; narration stays on
              Gemini TTS, whose free tier is metered separately.
            </p>
            {(
              [
                ['text', 'Research'],
                ['vision', 'Inspection'],
                ['tts', 'Voice'],
              ] as const
            ).map(([capabilityKey, label]) => (
              <div key={capabilityKey} className="mt-2 flex flex-wrap items-center gap-2">
                <span className="text-xs text-navy/60 w-20">{label}</span>
                {(
                  [
                    ['', 'Auto'],
                    ['cloudflare', 'Cloudflare'],
                    ['gemini', 'Gemini'],
                  ] as const
                )
                  .filter(([value]) => value !== 'cloudflare' || capabilityKey !== 'tts')
                  .map(([value, buttonLabel]) => (
                    <button
                      key={buttonLabel}
                      className={
                        capability(capabilityKey) === (value || mode)
                          ? 'btn btn-primary'
                          : 'btn btn-ghost'
                      }
                      disabled={savingKey}
                      onClick={() => saveCloudflare({[`${capabilityKey}_provider`]: value})}
                    >
                      {buttonLabel}
                    </button>
                  ))}
              </div>
            ))}
          </div>

          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="block">
              <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">
                Account ID
              </span>
              <input
                className="field w-full mt-1"
                name="cloudflare-account-id"
                spellCheck={false}
                placeholder="32-character hex id"
                value={cfAccount}
                onChange={(event) => setCfAccount(event.target.value)}
              />
            </label>
            <label className="block">
              <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">
                API token
              </span>
              <input
                className="field w-full mt-1"
                type="password"
                name="cloudflare-token"
                autoComplete="off"
                spellCheck={false}
                placeholder={
                  cloudflare?.token_set ? 'Paste a new token to replace it' : 'Paste your token'
                }
                value={cfToken}
                onChange={(event) => setCfToken(event.target.value)}
              />
            </label>
          </div>
          <div className="mt-2 grid gap-2 sm:grid-cols-3">
            <label className="block">
              <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">
                Text model
              </span>
              <input
                className="field w-full mt-1"
                spellCheck={false}
                placeholder="@cf/openai/gpt-oss-120b"
                value={cfTextModel}
                onChange={(event) => setCfTextModel(event.target.value)}
              />
            </label>
            <label className="block">
              <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">
                Vision model
              </span>
              <input
                className="field w-full mt-1"
                spellCheck={false}
                placeholder="@cf/meta/llama-4-scout-17b-16e-instruct"
                value={cfVisionModel}
                onChange={(event) => setCfVisionModel(event.target.value)}
              />
            </label>
            <label className="block">
              <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">
                Image model
              </span>
              <input
                className="field w-full mt-1"
                spellCheck={false}
                placeholder="@cf/black-forest-labs/flux-1-schnell"
                value={cfModel}
                onChange={(event) => setCfModel(event.target.value)}
              />
            </label>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              className="btn btn-primary"
              disabled={
                savingKey ||
                (!cfToken.trim() && !cfAccount.trim() && !cfModel.trim())
              }
              onClick={() =>
                saveCloudflare({
                  cloudflare_account_id: cfAccount.trim(),
                  cloudflare_image_model: cfModel.trim(),
                  cloudflare_text_model: cfTextModel.trim(),
                  cloudflare_vision_model: cfVisionModel.trim(),
                  ...(cfToken.trim() ? {cloudflare_api_token: cfToken.trim()} : {}),
                  image_provider: 'cloudflare',
                })
              }
            >
              {savingKey ? 'Saving…' : 'Save & use Cloudflare'}
            </button>
            <button className="btn btn-ghost" disabled={cfTesting} onClick={testCloudflare}>
              {cfTesting ? 'Testing…' : 'Test Workers AI'}
            </button>
            {cloudflare?.token_set ? (
              <button
                className="btn btn-ghost"
                disabled={savingKey}
                onClick={() => saveCloudflare({clear_cloudflare_token: true})}
              >
                Remove token
              </button>
            ) : null}
          </div>
          <p className="text-xs text-navy/50 mt-2">
            {cloudflare?.token_set
              ? `token ${cloudflare.token_hint} from ${cloudflare.token_source}`
              : 'no token configured'}
            {cloudflare?.account_id ? ` · account ${cloudflare.account_id}` : ''}
            {' · '}The test checks the token and the account&apos;s Workers AI access without
            spending any of the free allowance.
          </p>
          {cfTest ? (
            <div className="mt-3">
              <Banner
                tone={cfTest.ok ? 'info' : 'danger'}
                title={cfTest.ok ? 'Workers AI is ready' : 'Workers AI test failed'}
              >
                {cfTest.detail}
                {cfTest.models_seen?.length ? (
                  <div className="mt-1 text-xs">models visible: {cfTest.models_seen.join(', ')}</div>
                ) : null}
              </Banner>
            </div>
          ) : null}
        </div>

        <details className="mt-4 border-t border-navy/10 pt-3">
          <summary className="cursor-pointer text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
            Model names
          </summary>
          <p className="text-xs text-navy/60 mt-2">
            Google renames and retires models. If a call fails with “model not found”, put the
            current name here instead of redeploying.
          </p>
          <div className="mt-2 grid sm:grid-cols-2 gap-2">
            {(
              [
                ['text', 'gemini_text_model'],
                ['vision', 'gemini_vision_model'],
                ['image', 'gemini_image_model'],
                ['tts', 'gemini_tts_model'],
                ['voice', 'gemini_tts_voice'],
              ] as const
            ).map(([label, field]) => (
              <label key={field} className="block">
                <span className="text-[0.62rem] uppercase tracking-[0.1em] text-navy/50">{label}</span>
                <input
                  className="field w-full mt-1"
                  value={models[label] ?? ''}
                  spellCheck={false}
                  onChange={(event) => setModels({...models, [label]: event.target.value})}
                />
              </label>
            ))}
          </div>
          <button
            className="btn btn-ghost mt-2"
            disabled={savingKey}
            onClick={() =>
              saveProviders({
                gemini_text_model: models.text,
                gemini_vision_model: models.vision,
                gemini_image_model: models.image,
                gemini_tts_model: models.tts,
                gemini_tts_voice: models.voice,
              })
            }
          >
            Save model names
          </button>
        </details>

        <div className="mt-4 border-t border-navy/10 pt-4">
          <div className="text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
            Dashboard password
          </div>
          <p className="text-xs text-navy/60 mt-1">
            Currently from {providers?.settings.password.source ?? 'environment'}. Changing it
            here wins over the deployment setting and signs out every other browser.
          </p>
          {passwordError ? (
            <div className="mt-2">
              <Banner tone="danger" title="Could not change the password">{passwordError}</Banner>
            </div>
          ) : null}
          {passwordMessage ? (
            <div className="mt-2">
              <Banner tone="info" title="Password">{passwordMessage}</Banner>
            </div>
          ) : null}
          <form className="mt-2 flex flex-col sm:flex-row gap-2" onSubmit={changePassword}>
            <input
              className="field flex-1"
              type="password"
              autoComplete="current-password"
              placeholder="Current password"
              value={passwordForm.current}
              onChange={(event) => setPasswordForm({...passwordForm, current: event.target.value})}
            />
            <input
              className="field flex-1"
              type="password"
              autoComplete="new-password"
              placeholder="New password (8+ characters)"
              value={passwordForm.next}
              onChange={(event) => setPasswordForm({...passwordForm, next: event.target.value})}
            />
            <button
              className="btn btn-primary"
              disabled={passwordForm.next.length < 8 || !passwordForm.current}
            >
              Change password
            </button>
          </form>
        </div>

        {audit.length ? (
          <details className="mt-4 border-t border-navy/10 pt-3">
            <summary className="cursor-pointer text-[0.65rem] font-bold uppercase tracking-[0.14em] text-navy/50">
              Recent settings changes
            </summary>
            <ul className="mt-2 text-xs text-navy/70 space-y-1">
              {audit.map((entry, index) => (
                <li key={`${entry.created_at}-${index}`} className="border-b border-navy/5 pb-1">
                  <span className="font-bold uppercase tracking-[0.08em] text-[0.6rem] text-navy/50">
                    {entry.action}
                  </span>{' '}
                  {entry.detail}
                  <div className="text-[0.65rem] text-navy/40">
                    {new Date(entry.created_at).toLocaleString()} · {entry.actor}
                  </div>
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </Card>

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
