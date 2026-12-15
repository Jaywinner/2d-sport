import {NextResponse, type NextRequest} from 'next/server';
import {BACKEND_URL, SESSION_COOKIE} from '@/lib/backend';

export async function POST(request: NextRequest) {
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  if (token) {
    await fetch(`${BACKEND_URL}/api/auth/logout`, {
      method: 'POST',
      headers: {Authorization: `Bearer ${token}`},
      cache: 'no-store',
    }).catch(() => undefined);
  }
  const response = NextResponse.json({ok: true});
  response.cookies.delete(SESSION_COOKIE);
  return response;
}
