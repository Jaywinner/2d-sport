import {type NextRequest} from 'next/server';
import {BACKEND_API_TOKEN, BACKEND_URL, SESSION_COOKIE} from '@/lib/backend';

export const dynamic = 'force-dynamic';

/**
 * Streams media (video, audio, images) from the backend. The browser only ever
 * sees this same-origin URL; the backend token stays on the server.
 */
export async function GET(request: NextRequest, context: {params: Promise<{key: string[]}>}) {
  const {key} = await context.params;
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  const headers: Record<string, string> = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;
  else if (BACKEND_API_TOKEN) headers['X-API-Token'] = BACKEND_API_TOKEN;
  const range = request.headers.get('range');
  if (range) headers['Range'] = range;

  const response = await fetch(`${BACKEND_URL}/api/media/${key.join('/')}`, {
    headers,
    cache: 'no-store',
    redirect: 'follow',
  });

  const passthrough: Record<string, string> = {
    'Content-Type': response.headers.get('content-type') ?? 'application/octet-stream',
    'Accept-Ranges': response.headers.get('accept-ranges') ?? 'bytes',
    'Cache-Control': 'private, max-age=60',
  };
  for (const header of ['content-range', 'content-length', 'content-disposition']) {
    const value = response.headers.get(header);
    if (value) passthrough[header] = value;
  }
  return new Response(response.body, {status: response.status, headers: passthrough});
}
