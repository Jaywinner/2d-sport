import {NextResponse, type NextRequest} from 'next/server';
import {BACKEND_URL, SESSION_COOKIE} from '@/lib/backend';

export const dynamic = 'force-dynamic';

/**
 * Server-side proxy for the dashboard. The backend API token never reaches the
 * browser: the browser authenticates with an httpOnly session cookie and this
 * handler exchanges it for an authenticated backend call.
 */
async function forward(request: NextRequest, path: string[]) {
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  if (!token) {
    return NextResponse.json({detail: 'Authentication required'}, {status: 401});
  }
  const search = request.nextUrl.search || '';
  const target = `${BACKEND_URL}/api/${path.join('/')}${search}`;
  const init: RequestInit = {
    method: request.method,
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': request.headers.get('content-type') ?? 'application/json',
    },
    cache: 'no-store',
  };
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    init.body = await request.text();
  }
  const response = await fetch(target, init);
  // Read as bytes: download endpoints return MP4/ZIP payloads that UTF-8
  // decoding would corrupt.
  const body = await response.arrayBuffer();
  const headers: Record<string, string> = {
    'Content-Type': response.headers.get('content-type') ?? 'application/json',
    'Cache-Control': 'no-store',
  };
  const disposition = response.headers.get('content-disposition');
  if (disposition) headers['Content-Disposition'] = disposition;
  return new NextResponse(body, {status: response.status, headers});
}

type Context = {params: Promise<{path: string[]}>};

export async function GET(request: NextRequest, context: Context) {
  const {path} = await context.params;
  return forward(request, path);
}

export async function POST(request: NextRequest, context: Context) {
  const {path} = await context.params;
  return forward(request, path);
}

export async function DELETE(request: NextRequest, context: Context) {
  const {path} = await context.params;
  return forward(request, path);
}

export async function PUT(request: NextRequest, context: Context) {
  const {path} = await context.params;
  return forward(request, path);
}

export async function PATCH(request: NextRequest, context: Context) {
  const {path} = await context.params;
  return forward(request, path);
}
