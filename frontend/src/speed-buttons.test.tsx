import {render, screen, fireEvent, waitFor, act} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {applyLang, resources} from './lib/i18n';
import {useStore} from './lib/store';

// Agent B SPEED+BUTTONS frontend: real upload progress (XHR), honest
// indeterminate bars (no fake 45%/35%), queue position, clean/OCR cancel,
// clickable stat cards, properties list/delete, Add-profile always,
// busy guards (discard/tabs/photo actions), preview/download race guard.

const apiMock = vi.fn();
const pollJobMock = vi.fn();
const uploadMock = vi.fn();
vi.mock('./lib/api', async (importOriginal: any) => {
  const actual = await importOriginal();
  return {
    ...actual,
    api: (...a: any[]) => apiMock(...a),
    errToast: vi.fn(),
    pollJob: (...a: any[]) => pollJobMock(...a),
    uploadWithProgress: (...a: any[]) => uploadMock(...a),
  };
});

import {Dashboard, ProfilePage, PropertiesPage, SettingsPage} from './pages/Pages';
import {CreatePage, BusyBanner} from './pages/Create';
import {ImageCleanPanel, AiCleanCard, emptyCleanState} from './components/clean';
import {ScreenshotOcrPanel} from './components/ocr';

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset(); pollJobMock.mockReset(); uploadMock.mockReset();
  pollJobMock.mockResolvedValue({status: 'done', property_id: 'p1', result: {}});
  useStore.setState({user: {id: 'u1', name: 'Owner', email: 'o@example.com'},
    lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function wrap(el: React.ReactNode, route = '/') {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}>{el}</MemoryRouter>
    </QueryClientProvider>);
}

describe('honest progress banner', () => {
  it('no fake 45%: without real progress the bar is indeterminate', () => {
    wrap(<BusyBanner label="Working…" job={null} />);
    const bar = screen.getByRole('progressbar');
    expect(bar.getAttribute('aria-valuenow')).toBeNull();
    const fill = bar.firstElementChild as HTMLElement;
    expect(fill.style.width).not.toBe('45%');
  });

  it('shows real percent and queue position from the job', () => {
    wrap(<BusyBanner label="Reading…" job={{id: 'j1', progress: 62,
      message: 'Saving property and photos…', status: 'queued',
      queue_position: 3}} onCancel={() => {}} />);
    expect(screen.getByText(/62%/)).toBeInTheDocument();
    expect(screen.getByText(/position 3|3 in line|number 3/i)).toBeInTheDocument();
    expect(screen.getByRole('button', {name: /cancel/i})).toBeInTheDocument();
  });

  it('shows real upload percent', () => {
    wrap(<BusyBanner label="Adding photos…" job={null} uploadPct={40} />);
    expect(screen.getAllByText(/40%/).length).toBeGreaterThan(0);
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow'))
      .toBe('40');
  });
});

describe('dashboard stat cards + properties page', () => {
  it('properties card is a link; images card is clearly not clickable', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/dashboard') return {counts: {brochures: 2, drafts: 1,
        properties: 3, images: 9}, usage: {storage_bytes: 10},
        recent_brochures: []};
      if (path === '/profiles') return [];
      return {};
    });
    wrap(<Dashboard />);
    const props = await screen.findByText('Properties');
    expect(props.closest('a')?.getAttribute('href')).toBe('/properties');
    const images = screen.getByText('Images');
    expect(images.closest('a')).toBeNull();
    expect(images.closest('button')).toBeNull();
  });

  it('properties list shows title/photos and delete removes it', async () => {
    let deleted = false;
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      if (path === '/properties') return deleted ? [] : [{
        id: 'p1', status: 'ready', images: [{id: 'i1'}, {id: 'i2'}],
        fields: {title: {value: 'Lake House'}, city: {value: 'Lahore'},
          price_amount: {value: 25000000}}, conflicts: [], warnings: []}];
      if (path === '/properties/p1' && opts.method === 'DELETE') {
        deleted = true; return {message: 'deleted'};
      }
      return {};
    });
    vi.stubGlobal('confirm', () => true);
    wrap(<PropertiesPage />, '/properties');
    expect(await screen.findByText('Lake House')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /delete/i}));
    await waitFor(() => expect(deleted).toBe(true));
    await waitFor(() =>
      expect(screen.queryByText('Lake House')).toBeNull());
  });
});

describe('add profile always available', () => {
  it('shows Add with exactly one profile', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles') return [{id: 'pr1', name: 'Only Co',
        colors: {primary: '#111111', secondary: '#222222', accent: '#333333'},
        phones: [], social: {}}];
      if (path === '/templates') return [];
      return {};
    });
    wrap(<ProfilePage />, '/profile');
    expect(await screen.findByRole('button', {name: /add/i}))
      .toBeInTheDocument();
  });
});

describe('clean cancel + honest bar', () => {
  const img = {id: 'i1', clean_status: 'pending', clean_progress: 0,
    rights_status: 'own', rights_confirmed: true, auto_clean: true,
    clean_job_id: 'job9', clean_queue_position: 2};

  it('pending clean shows queue position, cancel button, no fake 35%', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path.includes('clean-status')) return {status: 'pending',
        progress: 0, job_id: 'job9', queue_position: 2, image: img};
      if (path === '/jobs/job9/cancel') return {status: 'cancelled'};
      return {};
    });
    wrap(<ImageCleanPanel img={img} lang="en" autoCleanAll
      state={emptyCleanState()} onState={() => {}} onImageChange={() => {}} />);
    const bar = await screen.findByRole('progressbar');
    expect((bar.firstElementChild as HTMLElement).style.width).not.toBe('35%');
    expect(screen.getByText(/position 2|2 in line|number 2/i))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /cancel/i}));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(
      '/jobs/job9/cancel', expect.objectContaining({method: 'POST'})));
  });

  it('AI download can be cancelled', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/watermark/ai-status') return {model_ready: false,
        engine_available: true, download_needed: true, bundled: false,
        runtime_available: true, setup_status: 'running',
        setup_progress: 0.4, setup_job_id: 'aijob1',
        model_expected_size_mb: 225};
      if (path === '/jobs/aijob1/cancel') return {status: 'cancelled'};
      return {};
    });
    wrap(<AiCleanCard />);
    const btn = await screen.findByRole('button', {name: /cancel/i});
    fireEvent.click(btn);
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(
      '/jobs/aijob1/cancel', expect.objectContaining({method: 'POST'})));
  });
});

describe('OCR cancel + queue position', () => {
  it('waiting screenshots show position and reading one can be cancelled', async () => {
    const files = [new File(['x'], 'a.png', {type: 'image/png'}),
      new File(['y'], 'b.png', {type: 'image/png'})];
    wrap(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}}
      initialFiles={files} />);
    // Second screenshot waits behind the first: position is shown.
    expect(await screen.findByText(/position 1|1 in line|number 1/i))
      .toBeInTheDocument();
    const cancel = screen.getAllByRole('button', {name: /cancel reading/i})[0];
    fireEvent.click(cancel);
    // Cancelled screenshot is marked, not stuck "reading" forever.
    expect(await screen.findByText(/cancelled/i)).toBeInTheDocument();
  });
});

describe('settings quick wins', () => {
  it('watermark prefs + backups list are visible and save', async () => {
    const puts: any[] = [];
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      if (path === '/settings' && opts.method === 'PUT') {
        puts.push(JSON.parse(opts.body)); return {};
      }
      if (path === '/settings') return {watermark: {auto_clean: true,
        prefer: 'auto'}, ai: {enabled: false}};
      if (path === '/dashboard') return {counts: {}, usage: {storage_bytes: 5}};
      if (path === '/backups') return [{id: 'b1', bytes: 2048,
        created_at: '2026-12-27T10:00:00Z'}];
      if (path === '/watermark/ai-status') return {model_ready: true,
        engine_available: true};
      return {};
    });
    wrap(<SettingsPage />, '/settings');
    const toggle = await screen.findByLabelText(/clean logos automatically/i);
    fireEvent.click(toggle);
    await waitFor(() => expect(puts.some(p =>
      p.watermark?.auto_clean === false)).toBe(true));
    expect(await screen.findByText(/2026/)).toBeInTheDocument();
  });
});

describe('i18n for new strings', () => {
  it('queue/cancel/upload/properties strings exist in EN and Urdu', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    for (const k of ['queuePosition', 'uploadingPercent', 'cancelledJob',
      'propertiesTitle', 'openProperty', 'confirmDeleteProperty',
      'screenshotQueuePosition', 'screenshotCancelled', 'cancelReading',
      'cleanQueuePosition', 'cancelClean', 'cancelDownload',
      'backupsList', 'noBackupsYet', 'cleanPrefTitle', 'cleanPrefHelp',
      'preferAuto', 'preferFast', 'preferAi']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k], k).not.toBe(en[k]);
    }
  });
});
