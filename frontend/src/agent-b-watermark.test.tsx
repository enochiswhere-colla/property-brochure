import {render, screen, fireEvent, waitFor, act} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {applyLang} from './lib/i18n';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  apiBase: () => '',
  errToast: vi.fn(),
  getToken: () => 'test-token',
  pollJob: vi.fn(),
}));

import {ImageCleanPanel, emptyCleanState} from './components/clean';

beforeEach(() => { applyLang('en'); localStorage.clear(); apiMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.useRealTimers(); vi.restoreAllMocks(); });

const base = {
  id: 7, url: '/api/images/7/file', thumb_url: '/api/images/7/thumb',
  width: 400, height: 300, clean_confidence: 0.9,
  cleaned_url: '/api/images/7/cleaned-file?v=abc123',
  working_url: '/api/images/7/working-file?v=def456',
  original_url: '/api/images/7/original-file?v=zzz',
  rights_status: 'own', rights_confirmed: true,
};
const panel = (img: any, onImageChange = vi.fn()) => render(
  <ImageCleanPanel img={img} lang="en" autoCleanAll
    state={emptyCleanState()} onState={vi.fn()} onImageChange={onImageChange} />);

describe('Agent B watermark UI', () => {
  it('before/after uses versioned working (same crop) + cleaned URLs', async () => {
    apiMock.mockResolvedValue(new Blob(['x'], {type: 'image/jpeg'}));
    panel({...base, clean_status: 'cleaned'});
    await waitFor(() => {
      const paths = apiMock.mock.calls.map((c) => String(c[0]));
      expect(paths).toContain('/images/7/working-file?v=def456');
      expect(paths).toContain('/images/7/cleaned-file?v=abc123');
      expect(paths.some((p) => p.includes('original-file'))).toBe(false);
    });
  });

  it('undo: cleaned offers Use original, kept_original offers Use cleaned', async () => {
    apiMock.mockResolvedValue({status: 'kept_original', image: {...base, clean_status: 'kept_original'}});
    const {unmount} = panel({...base, clean_status: 'cleaned'});
    fireEvent.click(screen.getByRole('button', {name: /Use original photo/}));
    await waitFor(() => expect(apiMock.mock.calls.some(
      (c) => String(c[0]).includes('/keep-original'))).toBe(true));
    unmount(); apiMock.mockReset();
    apiMock.mockResolvedValue({status: 'cleaned', image: {...base, clean_status: 'cleaned'}});
    panel({...base, clean_status: 'kept_original'});
    fireEvent.click(screen.getByRole('button', {name: /Use cleaned photo/}));
    await waitFor(() => expect(apiMock.mock.calls.some(
      (c) => String(c[0]).includes('/use-cleaned'))).toBe(true));
  });

  it('cancel button wired while cleaning', async () => {
    apiMock.mockImplementation((path: string) => {
      if (String(path).includes('/clean/cancel'))
        return Promise.resolve({status: 'none', image: {...base, clean_status: 'none', cleaned_url: null}});
      return Promise.resolve({status: 'pending', image: {...base, clean_status: 'pending'}});
    });
    panel({...base, clean_status: 'pending', clean_progress: 0.4});
    fireEvent.click(screen.getByRole('button', {name: /Cancel cleaning/}));
    await waitFor(() => expect(apiMock.mock.calls.some(
      (c) => String(c[0]).includes('/images/7/clean/cancel'))).toBe(true));
  });

  it('poll timeout stops polling and offers check again', async () => {
    vi.useFakeTimers();
    apiMock.mockResolvedValue({status: 'pending', progress: 0.4,
      image: {...base, clean_status: 'pending'}});
    panel({...base, clean_status: 'pending', clean_progress: 0.4});
    await act(async () => { await vi.advanceTimersByTimeAsync(130000); });
    expect(screen.getByText(/taking longer than usual/i)).toBeTruthy();
    const calls = apiMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(apiMock.mock.calls.length).toBe(calls);
    expect(screen.getByRole('button', {name: /Check cleaning again/})).toBeTruthy();
  });

  it('manual brush: paint strokes then apply hits clean-mask', async () => {
    apiMock.mockImplementation((path: string) => {
      if (String(path).includes('/clean-mask'))
        return Promise.resolve({status: 'flagged', image: {...base, clean_status: 'flagged'}});
      return Promise.resolve(new Blob(['x'], {type: 'image/jpeg'}));
    });
    panel({...base, clean_status: 'flagged', cleaned_url: null});
    fireEvent.click(screen.getByRole('button', {name: /Paint over a mark/}));
    const canvas = screen.getByLabelText(/Painting area/) as HTMLCanvasElement;
    canvas.parentElement!.getBoundingClientRect = () => ({left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => {}}) as DOMRect;
    fireEvent.pointerDown(canvas, {clientX: 300, clientY: 250, pointerId: 1});
    fireEvent.pointerMove(canvas, {clientX: 350, clientY: 270, pointerId: 1});
    fireEvent.pointerUp(canvas, {clientX: 350, clientY: 270, pointerId: 1});
    fireEvent.click(screen.getByRole('button', {name: /Clean painted area/}));
    await waitFor(() => {
      const call = apiMock.mock.calls.find((c) => String(c[0]).includes('/clean-mask'));
      expect(call).toBeTruthy();
      const body = JSON.parse(call![1].body);
      expect(body.strokes[0].points.length).toBeGreaterThan(1);
      expect(body.strokes[0].points[0].x).toBeCloseTo(0.75, 1);
    });
  });

  it('manual brush blocked without confirmed rights', () => {
    apiMock.mockResolvedValue(new Blob(['x'], {type: 'image/jpeg'}));
    panel({...base, clean_status: 'flagged', cleaned_url: null,
      rights_status: 'unknown', rights_confirmed: false});
    fireEvent.click(screen.getByRole('button', {name: /Paint over a mark/}));
    const apply = screen.getByRole('button', {name: /Clean painted area/});
    expect((apply as HTMLButtonElement).disabled).toBe(true);
  });
});
