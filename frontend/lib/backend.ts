export const BACKEND_URL = process.env.BACKEND_URL ?? 'http://127.0.0.1:8000';
export const BACKEND_API_TOKEN = process.env.BACKEND_API_TOKEN ?? '';
export const SESSION_COOKIE = 'fss_session';

export function backendHeaders(sessionToken?: string): HeadersInit {
  const headers: Record<string, string> = {'Content-Type': 'application/json'};
  if (sessionToken) headers['Authorization'] = `Bearer ${sessionToken}`;
  else if (BACKEND_API_TOKEN) headers['X-API-Token'] = BACKEND_API_TOKEN;
  return headers;
}

export async function backendFetch(
  path: string,
  init: RequestInit & {sessionToken?: string} = {},
): Promise<Response> {
  const {sessionToken, headers, ...rest} = init;
  const url = `${BACKEND_URL}${path.startsWith('/') ? path : `/${path}`}`;
  return fetch(url, {
    ...rest,
    headers: {...backendHeaders(sessionToken), ...(headers as Record<string, string> | undefined)},
    cache: 'no-store',
  });
}
