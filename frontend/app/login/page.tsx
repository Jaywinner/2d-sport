'use client';

import {useRouter} from 'next/navigation';
import {useState} from 'react';

export default function LoginPage() {
  const router = useRouter();
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({password}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail ?? 'Sign in failed');
      router.push('/');
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign in failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-dvh flex items-center justify-center px-4 py-10 bg-navy">
      <div className="w-full max-w-sm">
        <div className="flex items-center gap-3 mb-6 text-cream">
          <span className="inline-block h-3 w-3 bg-yellow" />
          <span className="font-serif text-xl">Football Story Studio</span>
        </div>
        <form onSubmit={submit} className="bg-cream p-6 border-t-4 border-yellow">
          <h1 className="font-serif text-2xl">Studio sign in</h1>
          <p className="mt-1 text-sm text-navy/60">
            Private dashboard. Everything here is behind your studio password.
          </p>
          <label className="label mt-5" htmlFor="password">
            Password
          </label>
          <input
            id="password"
            type="password"
            className="field"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
            required
          />
          {error ? <p className="mt-3 text-sm text-red-700">{error}</p> : null}
          <button type="submit" className="btn btn-primary w-full mt-5" disabled={busy}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </div>
    </div>
  );
}
