import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {api, pollJob, ApiError} from './lib/api';
import {failureMeta} from './lib/repair';

// Audit fix: extraction metadata from the server (error body / failed job)
// must survive ApiError + pollJob and reach the failure panel.
const extraction = {
  site: 'zameen.com', adapter: 'zameen', method: 'url',
  status: 'access_restricted', fields_count: 0, photos_count: 0,
  missing: ['title', 'price_amount'], conflicts: [],
  error_code: 'blocked', error_message: 'Site blocked automated access',
  warnings: ['robots.txt disallows this path'],
};

function jsonResponse(status: number, body: any) {
  return {
    ok: status >= 200 && status < 300, status,
    headers: {get: () => 'application/json'},
    json: async () => body,
  };
}

beforeEach(() => { localStorage.clear(); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('extraction metadata propagation', () => {
  it('api() keeps extraction from an error body on ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(422, {
      detail: 'Site blocked automated access', code: 'blocked',
      fix: 'Use paste instead.', extraction,
    })));
    const err = await api('/extract/url', {method: 'POST', body: '{}'})
      .catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.extraction).toEqual(extraction);
    const meta = failureMeta(err, 'url', 'https://www.zameen.com/x');
    expect(meta).toMatchObject({
      site: 'zameen.com', adapter: 'zameen', method: 'url',
      status: 'access_restricted', error_code: 'blocked',
      missing: ['title', 'price_amount'],
    });
    expect(meta.warnings).toEqual(['robots.txt disallows this path']);
    expect(meta.error_message).toContain('Site blocked');
    expect(meta.error_message).toContain('Use paste instead.');
  });

  it('pollJob keeps extraction from a failed/blocked job', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(200, {
      id: 'j1', status: 'blocked', error: 'Blocked by site',
      fix: 'Use capture instead.', extraction,
      result: {extraction},
    })));
    const err = await pollJob('j1').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.extraction).toEqual(extraction);
    expect(err.code).toBe('blocked');
    const meta = failureMeta(err, 'url', 'https://www.zameen.com/x');
    expect(meta.status).toBe('access_restricted');
    expect(meta.adapter).toBe('zameen');
  });

  it('failureMeta still derives a panel when no metadata arrived', () => {
    const meta = failureMeta(new ApiError('boom', 500), 'paste');
    expect(meta.status).toBe('failed');
    expect(meta.method).toBe('paste');
    expect(meta.missing.length).toBeGreaterThan(0);
  });
});
