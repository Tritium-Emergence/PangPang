// Single HTTP boundary. Mirrors the old app.js api(): same-origin credentials,
// Idempotency-Key on mutations, 401 surfaces as a typed error so the shell can show
// login. The server is the only reality source; this module never caches domain truth.

export class ApiError extends Error {
  status: number;
  code: string;
  advice: string;
  constructor(code: string, status: number, advice = '') {
    super(code);
    this.code = code;
    this.advice = advice;
    this.status = status;
  }
}

// An unreadable success leaves a mutation unconfirmed. Keep it distinct from
// an explicit HTTP rejection (notably for calendar and command idempotency).
export class InvalidResponse extends Error {
  constructor() { super('invalid_response'); }
}

export async function api<T = any>(path: string, body?: unknown, requestKey?: string): Promise<T> {
  const options: RequestInit = {credentials: 'same-origin', headers: {}};
  if (body !== undefined) {
    options.method = 'POST';
    options.headers = {
      'Content-Type': 'application/json',
      'Idempotency-Key': requestKey || crypto.randomUUID(),
    };
    options.body = JSON.stringify(body);
  }
  const r = await fetch('/api/v1/' + path, options);
  let value;
  try { value = await r.json(); }
  catch {
    if (r.ok) throw new InvalidResponse();
    throw new ApiError(r.statusText || 'http_error', r.status);
  }
  if (!r.ok) {
    const code = typeof value?.code === 'string' && value.code ? value.code : r.statusText;
    const advice = typeof value?.advice === 'string' ? value.advice.trim() : '';
    throw new ApiError(code, r.status, advice);
  }
  if (value === null || typeof value !== 'object') throw new InvalidResponse();
  return value as T;
}
