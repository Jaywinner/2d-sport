import {NextResponse, type NextRequest} from 'next/server';
import {BACKEND_URL, SESSION_COOKIE} from '@/lib/backend';

export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => ({}));
  const password = typeof body.password === 'string' ? body.password : '';
  if (!password) {
    return NextResponse.json({detail: 'Password is required'}, {status: 400});
  }
  const response = await fetch(`${BACKEND_URL}/api/auth/login`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({password}),
    cache: 'no-store',
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    return NextResponse.json(data, {status: response.status});
  }
  const next = NextResponse.json({ok: true, email: data.email});
  next.cookies.set(SESSION_COOKIE, data.token, {
    httpOnly: true,
    sameSite: 'lax',
    secure: process.env.NODE_ENV === 'production',
    path: '/',
    maxAge: 60 * 60 * 24 * 14,
  });
  return next;
}
