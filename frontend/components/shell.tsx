'use client';

import Link from 'next/link';
import {usePathname, useRouter} from 'next/navigation';
import {useEffect, useState} from 'react';

const NAV = [
  {href: '/', label: 'Studio'},
  {href: '/new', label: 'New episode'},
  {href: '/admin', label: 'Storage & system'},
];

export function Shell({children}: {children: React.ReactNode}) {
  const pathname = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    setReady(true);
  }, []);

  if (pathname === '/login') {
    return <main className="min-h-dvh">{children}</main>;
  }

  const logout = async () => {
    await fetch('/api/auth/logout', {method: 'POST'});
    router.push('/login');
  };

  return (
    <div className="min-h-dvh flex flex-col">
      <header className="bg-navy text-cream sticky top-0 z-30">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <div className="flex items-center justify-between h-16">
            <Link href="/" className="flex items-center gap-3">
              <span className="inline-block h-3 w-3 bg-yellow" />
              <span className="font-serif text-lg sm:text-xl tracking-tight">
                Football Story Studio
              </span>
            </Link>
            <nav className="hidden sm:flex items-center gap-1">
              {NAV.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`px-3 py-2 text-xs font-bold uppercase tracking-[0.14em] border-b-2 ${
                    pathname === item.href
                      ? 'border-yellow text-cream'
                      : 'border-transparent text-cream/70 hover:text-cream'
                  }`}
                >
                  {item.label}
                </Link>
              ))}
              <button
                onClick={logout}
                className="ml-3 text-xs font-bold uppercase tracking-[0.14em] text-cream/60 hover:text-cream"
              >
                Sign out
              </button>
            </nav>
            <button
              className="sm:hidden p-2 border border-cream/30 text-xs font-bold uppercase tracking-[0.14em]"
              onClick={() => setOpen((value) => !value)}
              aria-expanded={open}
              aria-label="Toggle navigation"
            >
              Menu
            </button>
          </div>
        </div>
        {open ? (
          <div className="sm:hidden border-t border-cream/20 bg-navy px-4 pb-4">
            {NAV.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setOpen(false)}
                className="block py-3 text-sm font-bold uppercase tracking-[0.12em] border-b border-cream/10"
              >
                {item.label}
              </Link>
            ))}
            <button
              onClick={logout}
              className="mt-3 w-full btn btn-ghost border-cream/30 text-cream"
            >
              Sign out
            </button>
          </div>
        ) : null}
      </header>
      <main className={`flex-1 ${ready ? '' : 'opacity-0'}`}>{children}</main>
      <footer className="border-t border-navy/10 px-4 py-6 text-xs text-navy/50">
        <div className="mx-auto max-w-6xl flex flex-col sm:flex-row gap-2 justify-between">
          <span>Temporary media is deleted after the retention window. Download before it expires.</span>
          <span>Human approval required before publishing.</span>
        </div>
      </footer>
    </div>
  );
}
