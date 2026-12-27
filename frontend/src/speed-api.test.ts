import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {pollJob, uploadWithProgress, ApiError} from './lib/api';

// SPEED: uploads report real byte progress via XHR; a user-cancelled job
// is its own code so the UI never shows it as an error/failure panel.

beforeEach(() => { localStorage.clear(); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function jsonResponse(status: number, body: any) {
  return {ok: status >= 200 && status < 300, status,
    headers: {get: () => 'application/json'}, json: async () => body};
}

describe('pollJob cancel', () => {
  it('cancelled job throws code=cancelled', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(200, {
      id: 'j1', status: 'cancelled', message: 'Cancelled'})));
    const err = await pollJob('j1').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe('cancelled');
  });
});

describe('uploadWithProgress', () => {
  it('reports byte progress and resolves parsed JSON', async () => {
    const seen: number[] = [];
    class FakeXHR {
      upload: any = {};
      status = 200;
      responseText = JSON.stringify({job_id: 'j9'});
      headers: Record<string, string> = {};
      open() {}
      setRequestHeader(k: string, v: string) { this.headers[k] = v; }
      getResponseHeader() { return 'application/json'; }
      send() {
        this.upload.onprogress?.({lengthComputable: true, loaded: 25, total: 100});
        this.upload.onprogress?.({lengthComputable: true, loaded: 100, total: 100});
        (this as any).onload?.();
      }
    }
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const fd = new FormData();
    fd.append('file', new Blob(['x']), 'a.html');
    const out = await uploadWithProgress('/extract/upload-html', fd,
      (pct) => seen.push(pct));
    expect(out).toEqual({job_id: 'j9'});
    expect(seen).toEqual([25, 100]);
  });

  it('rejects with ApiError carrying server detail/code', async () => {
    class FakeXHR {
      upload: any = {};
      status = 413;
      responseText = JSON.stringify({detail: 'File is too large.',
        code: 'too_large', fix: 'Use a smaller file.'});
      open() {}
      setRequestHeader() {}
      getResponseHeader() { return 'application/json'; }
      send() { (this as any).onload?.(); }
    }
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const err = await uploadWithProgress('/extract/upload-html',
      new FormData()).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe('too_large');
    expect(err.status).toBe(413);
  });
});
