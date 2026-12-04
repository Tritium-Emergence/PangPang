import {artifactFileName} from './pure.ts';

export function fileType(file: {name?: string; path?: string; rel?: string}): string {
  const ext = artifactFileName(file).split('.').pop() || '';
  return /^[a-z0-9]{1,12}$/i.test(ext) ? ext.toUpperCase() : 'FILE';
}

// Version probe output may include a launcher, URLs and flags. Only a version
// token belongs in the collapsed card; the original remains in its details.
export function shortVersion(value: unknown): string {
  const text = String(value || '').replace(/https?:\/\/\S+/gi, '');
  return text.match(/(?:^|[^\w.])v?(\d+\.\d+(?:\.\d+){0,2}(?:[-+][a-zA-Z0-9.-]+)?)(?![\w.])/i)?.[1] || '';
}

export function checkpointSummary(value: Record<string, unknown> | undefined): string {
  if (!value) return '';
  for (const key of ['summary', 'phase', 'blocked_on', 'next_actions', 'completed']) {
    const field = value[key];
    if (typeof field === 'string' && field.trim()) return field.trim().replace(/\s+/g, ' ').slice(0, 140);
    if (Array.isArray(field) && typeof field[0] === 'string') return field[0].replace(/\s+/g, ' ').slice(0, 140);
  }
  return '';
}
