// Agent B: live preview = export, export progress/cancel state machine,
// checker progress/cancel consistency.
import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {applyLang} from './lib/i18n';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  apiBase: () => '/api',
  getToken: () => 'test-token',
  setToken: vi.fn(),
  getServerUrl: () => '',
  setServerUrl: vi.fn(),
  pollJob: vi.fn(),
}));

import {
  LiveStylePreview, ExportProgress, nextExportState, clampProgress,
} from './pages/Pages';
import {CheckerSection, progressPercent} from './components/checker';

const property = {id: 'p1', fields: {title: {value: 'House'}}};
const tplA = {id: 'minimal-editorial', name: 'Minimal Editorial'};
const tplB = {id: 'dark-tech', name: 'Dark Tech'};

beforeEach(() => {
  applyLang('en'); localStorage.clear(); apiMock.mockReset();
  (URL as any).createObjectURL = vi.fn(() => 'blob:mock');
  (URL as any).revokeObjectURL = vi.fn();
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('export progress/cancel state machine', () => {
  it('progress is monotonic and clamped, terminal states immutable', () => {
    let s: any = {status: 'queued', progress: 0};
    s = nextExportState(s, {id: 'j1', status: 'running', progress: 50});
    expect(s.progress).toBe(50);
    s = nextExportState(s, {status: 'running', progress: 20});
    expect(s.progress).toBe(50); // never backwards
    s = nextExportState(s, {status: 'running', progress: 999});
    expect(s.progress).toBe(100);
    s = nextExportState(s, {status: 'done', progress: 100});
    expect(nextExportState(s, {status: 'running', progress: 1})).toBe(s);
    expect(nextExportState(s, {type: 'cancel'})).toBe(s);
    expect(clampProgress('x', 7)).toBe(7);
  });

  it('cancel: queued cancels at once, running goes cancelling then cancelled', () => {
    expect(nextExportState({status: 'queued', progress: 0}, {type: 'cancel'}).status)
      .toBe('cancelled');
    let s: any = {id: 'j1', status: 'running', progress: 40};
    s = nextExportState(s, {type: 'cancel'});
    expect(s.status).toBe('cancelling');
    s = nextExportState(s, {status: 'running', progress: 60});
    expect(s.status).toBe('cancelling'); // server has not stopped yet
    s = nextExportState(s, {status: 'cancelled', progress: 60});
    expect(s.status).toBe('cancelled');
  });

  it('progress bar shows percent and a working cancel button', () => {
    const onCancel = vi.fn();
    render(<ExportProgress job={{id: 'j1', status: 'running', progress: 42,
      message: 'Making PDF…'}} onCancel={onCancel} />);
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '42');
    fireEvent.click(screen.getByRole('button', {name: /cancel/i}));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('terminal/idle jobs show no progress UI', () => {
    const {container} = render(<ExportProgress job={{status: 'done', progress: 100}} />);
    expect(container.querySelector('[data-testid="export-progress"]')).toBeNull();
  });
});

describe('PowerPoint-style live preview = export HTML', () => {
  it('clicking a style fetches full preview HTML and shows scrollable pages', async () => {
    apiMock.mockImplementation(async (path: string, opts: any) => {
      expect(path).toBe('/templates/preview-html');
      const body = JSON.parse(opts.body);
      return {html: `<html><body data-template="${body.template_id}">` +
        `<div class="page">House PKR 2.5 Crore Test Estates</div></body></html>`};
    });
    const {rerender} = render(<LiveStylePreview property={property}
      tpl={tplA} companyName="Test Estates" lang="en" />);
    await waitFor(() => expect(screen.getByTestId('live-preview-scroll')).toBeTruthy());
    let frame = document.querySelector('iframe')!;
    expect(frame.getAttribute('srcdoc')).toContain('minimal-editorial');
    expect(frame.getAttribute('srcdoc')).toContain('Test Estates');
    // Click another style: preview re-renders with that template, same data.
    rerender(<LiveStylePreview property={property} tpl={tplB}
      companyName="Test Estates" lang="en" />);
    await waitFor(() => {
      frame = document.querySelector('iframe')!;
      expect(frame.getAttribute('srcdoc')).toContain('dark-tech');
    });
    expect(apiMock.mock.calls.length).toBeGreaterThanOrEqual(2);
    const lastBody = JSON.parse(apiMock.mock.calls.at(-1)![1].body);
    expect(lastBody).toMatchObject({property_id: 'p1', template_id: 'dark-tech'});
  });

  it('falls back to thumbnail preview when endpoint not wired yet (404)', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    render(<LiveStylePreview property={property} tpl={tplA}
      companyName="Test Estates" lang="en" />);
    await waitFor(() => expect(screen.getAllByText(/House|Test Estates/).length).toBeGreaterThan(0));
    expect(document.querySelector('iframe')).toBeNull();
  });

  it('cancel button aborts a slow preview request', async () => {
    apiMock.mockImplementation((_p: string, opts: any) =>
      new Promise((_res, rej) => {
        opts.signal.addEventListener('abort', () =>
          rej(Object.assign(new Error('aborted'), {name: 'AbortError'})));
      }));
    render(<LiveStylePreview property={property} tpl={tplA} lang="en" />);
    const btn = await screen.findByRole('button', {name: /cancel/i});
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByRole('button', {name: /try again/i})).toBeTruthy());
  });
});

describe('checker progress/cancel consistency', () => {
  it('progressPercent clamps and never NaNs', () => {
    expect(progressPercent(1, 4)).toBe(25);
    expect(progressPercent(9, 4)).toBe(100);
    expect(progressPercent(0, 0)).toBe(0);
    expect(progressPercent(-1, 4)).toBe(0);
  });

  it('processing photos show progress bar and cancel when handler given', () => {
    const onCancel = vi.fn();
    const images = [
      {id: 1, clean_status: 'none', clean_checked: true},
      {id: 2, clean_status: 'cleaning', clean_progress: 0.5},
    ];
    render(<CheckerSection images={images} lang="en" filter="all"
      onFilter={() => {}} enhance={false} onEnhance={() => {}}
      onCancel={onCancel} />);
    expect(screen.getByRole('progressbar')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {name: /cancel/i}));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
