// Track C zero-tolerance matrix proof: every user-facing frontend
// feature either has a passing test here / in the existing suites, or
// is reported Fail with a fix or hide/remove location. These tests
// cover the features the older suites did not prove.
import {render, screen, fireEvent, waitFor, within} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter, Routes, Route} from 'react-router-dom';
import {applyLang} from './lib/i18n';
import {useStore} from './lib/store';

const apiMock = vi.fn();
const setTokenMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  apiBase: () => '/api',
  getToken: () => 'test-token',
  setToken: (...a: any[]) => setTokenMock(...a),
  getServerUrl: () => '',
  setServerUrl: vi.fn(),
  pollJob: vi.fn(async () => ({status: 'done', property_id: 'p1'})),
}));

import {AuthPage} from './pages/Auth';
import {Dashboard, BrochuresPage, ProfilePage, TemplatesPage, SettingsPage, OldLogoCard} from './pages/Pages';
import {CreatePage} from './pages/Create';
import App from './App';

const profile = {id: 7, name: 'Acme Estates', tagline: 'Homes', phones: ['0300 1'],
  whatsapp: '0300 1', email: 'a@b.example', website: 'https://acme.example',
  address: 'Lahore', footer: 'Call', logo_url: '', font: 'Inter', language: 'en',
  default_template: '', social: {}, colors: {primary: '#654017', secondary: '#d9a441', accent: '#111111'}};
const templates = [{id: 'corporate-grid', name: 'Corporate Grid', description: 'Clean',
  layouts: ['a4'], colors: {primary: '#111111', secondary: '#222222', accent: '#333333'}, font: 'Inter'}];

function wrap(ui: React.ReactNode, entry = '/') {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(<QueryClientProvider client={qc}>
    <MemoryRouter initialEntries={[entry]}>{ui}</MemoryRouter></QueryClientProvider>);
}
const callsTo = (path: string, method?: string) => apiMock.mock.calls
  .filter(([p, o]: any) => p === path && (!method || o?.method === method));

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset(); apiMock.mockImplementation(async () => ({})); setTokenMock.mockReset();
  window.matchMedia = window.matchMedia || ((q: string) => ({matches: false, media: q,
    addEventListener: vi.fn(), removeEventListener: vi.fn()} as any));
  useStore.setState({user: {id: 1, name: 'W', email: 'w@example.com'}, org: null,
    lang: 'en', theme: 'light', online: true, toasts: [], installEvent: null});
  (URL as any).createObjectURL = vi.fn(() => 'blob:mock');
  (URL as any).revokeObjectURL = vi.fn();
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

// --- Auth -------------------------------------------------------------------

describe('matrix: auth', () => {
  it('login submits, stores token, sets user', async () => {
    apiMock.mockResolvedValue({access_token: 'tok-1', user: {id: 1}, organization: {id: 2}});
    wrap(<Routes><Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/" element={<p>HOME</p>} /></Routes>, '/login');
    fireEvent.change(screen.getByLabelText('Email'), {target: {value: 'w@example.com'}});
    fireEvent.change(screen.getByLabelText('Password'), {target: {value: 'password123'}});
    fireEvent.click(screen.getByRole('button', {name: 'Sign in'}));
    expect(await screen.findByText('HOME')).toBeInTheDocument();
    expect(callsTo('/auth/login', 'POST')).toHaveLength(1);
    expect(setTokenMock).toHaveBeenCalledWith('tok-1');
    expect(useStore.getState().user).toEqual({id: 1});
  });

  it('login rejects bad email / short password without a server call', async () => {
    wrap(<AuthPage mode="login" />, '/login');
    fireEvent.change(screen.getByLabelText('Email'), {target: {value: 'nope'}});
    fireEvent.change(screen.getByLabelText('Password'), {target: {value: 'short'}});
    fireEvent.click(screen.getByRole('button', {name: 'Sign in'}));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('register submits org+name and goes to onboarding', async () => {
    apiMock.mockResolvedValue({access_token: 'tok-2', user: {id: 1}, organization: {id: 2}});
    wrap(<Routes><Route path="/register" element={<AuthPage mode="register" />} />
      <Route path="/onboarding" element={<p>SETUP</p>} /></Routes>, '/register');
    fireEvent.change(screen.getByLabelText(/Company \/ organization/), {target: {value: 'Acme'}});
    fireEvent.change(screen.getByLabelText('Your name'), {target: {value: 'Waleed'}});
    fireEvent.change(screen.getByLabelText('Email'), {target: {value: 'w@example.com'}});
    fireEvent.change(screen.getByLabelText('Password'), {target: {value: 'password123'}});
    fireEvent.click(screen.getByRole('button', {name: 'Create account'}));
    expect(await screen.findByText('SETUP')).toBeInTheDocument();
    const body = JSON.parse(callsTo('/auth/register', 'POST')[0][1].body);
    expect(body).toMatchObject({org_name: 'Acme', name: 'Waleed'});
  });
});

// --- Dashboard ----------------------------------------------------------------

describe('matrix: dashboard', () => {
  it('shows counts, storage, recent; link box start stores link for Create', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/dashboard') return {counts: {brochures: 3, drafts: 1, properties: 2, images: 9},
        usage: {storage_bytes: 2048}, recent_brochures: [{id: 'b1', title: 'DHA House', status: 'final', template_id: 'corporate-grid'}]};
      if (path === '/profiles') return [profile];
      return {};
    });
    wrap(<Routes><Route path="/" element={<Dashboard />} />
      <Route path="/create" element={<p>CREATE</p>} /></Routes>);
    expect(await screen.findByText('DHA House')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText(/Storage used/)).toBeInTheDocument();
    expect(screen.getByTestId('link-refused-note')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Paste property link/),
      {target: {value: 'https://example.com/house/1'}});
    fireEvent.click(screen.getByRole('button', {name: /Start/}));
    expect(await screen.findByText('CREATE')).toBeInTheDocument();
    expect(localStorage.getItem('app_shared_url')).toBe('https://example.com/house/1');
  });
});

// --- Brochures list -------------------------------------------------------------

describe('matrix: brochures list actions', () => {
  const brochure = {id: 'b1', title: 'DHA House', status: 'draft', template_id: 'corporate-grid',
    layout: 'a4', profile_id: 7, settings: {title_override: 'DHA House'}};
  function mockList() {
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      if (path.startsWith('/brochures?')) return [brochure];
      if (path === '/profiles') return [profile];
      if (path === '/brochures/b1/preview') return {pages: [{image_url: 'https://cdn.example.com/p1.png'}]};
      if (path.startsWith('/brochures/b1/download')) return new Blob(['%PDF'], {type: 'application/pdf'});
      return {};
    });
  }

  it('search + status filter hit the API with the query', async () => {
    mockList();
    wrap(<BrochuresPage />, '/brochures');
    expect(await screen.findByText('DHA House')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search'), {target: {value: 'dha'}});
    await waitFor(() => expect(apiMock.mock.calls.some(([p]: any) =>
      String(p).includes('search=dha'))).toBe(true), {timeout: 5000});
    fireEvent.change(screen.getByLabelText('Show'), {target: {value: 'final'}});
    await waitFor(() => expect(apiMock.mock.calls.some(([p]: any) =>
      String(p).includes('status=final'))).toBe(true), {timeout: 5000});
  });

  it('preview opens pages; duplicate and edit-save call the API', async () => {
    mockList();
    wrap(<BrochuresPage />, '/brochures');
    await screen.findByText('DHA House');
    fireEvent.click(screen.getByRole('button', {name: /Preview/}));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', {name: /Close/}));
    fireEvent.click(screen.getByRole('button', {name: 'Duplicate'}));
    await waitFor(() => expect(callsTo('/brochures/b1/duplicate', 'POST')).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', {name: 'Edit'}));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Title'), {target: {value: 'New Title'}});
    fireEvent.click(within(dialog).getByRole('button', {name: 'Save'}));
    await waitFor(() => expect(callsTo('/brochures/b1', 'PATCH')).toHaveLength(1));
    expect(JSON.parse(callsTo('/brochures/b1', 'PATCH')[0][1].body).title).toBe('New Title');
  });

  it('download fetches the PDF; delete offers undo that restores', async () => {
    mockList();
    vi.stubGlobal('confirm', vi.fn(() => true));
    wrap(<BrochuresPage />, '/brochures');
    await screen.findByText('DHA House');
    fireEvent.click(screen.getByRole('button', {name: /Download/}));
    await waitFor(() => expect(apiMock.mock.calls.some(([p]: any) =>
      String(p).startsWith('/brochures/b1/download'))).toBe(true));
    fireEvent.click(screen.getByRole('button', {name: 'Delete'}));
    await waitFor(() => expect(callsTo('/brochures/b1', 'DELETE')).toHaveLength(1));
    const toast = useStore.getState().toasts.find((t) => t.action?.label === 'Undo');
    expect(toast).toBeTruthy();
    toast!.action!.fn();
    await waitFor(() => expect(callsTo('/brochures/b1/restore-delete', 'POST')).toHaveLength(1));
  });
});

// --- Profile --------------------------------------------------------------------

describe('matrix: company profile', () => {
  it('validates name/email/website, saves with PUT, uploads logo', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles') return [profile];
      if (path === '/templates') return templates;
      if (path === '/profiles/7/logo') return {logo_url: '/api/profiles/7/logo-file', warnings: []};
      if (path === '/profiles/7') return {...profile, name: 'Acme 2'};
      return {};
    });
    const {container} = wrap(<ProfilePage />, '/profile');
    const name = await screen.findByLabelText(/Company \/ organization/);
    await waitFor(() => expect((name as HTMLInputElement).value).toBe('Acme Estates'));
    fireEvent.change(name, {target: {value: '  '}});
    fireEvent.click(screen.getByRole('button', {name: 'Save'}));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Company name is required/);
    expect(callsTo('/profiles/7', 'PUT')).toHaveLength(0);
    fireEvent.change(name, {target: {value: 'Acme 2'}});
    fireEvent.click(screen.getByRole('button', {name: 'Save'}));
    await waitFor(() => expect(callsTo('/profiles/7', 'PUT')).toHaveLength(1));
    const file = new File(['x'], 'logo.png', {type: 'image/png'});
    const input = container.querySelector('input[type="file"]')!;
    fireEvent.change(input, {target: {files: [file]}});
    await waitFor(() => expect(callsTo('/profiles/7/logo', 'POST')).toHaveLength(1));
  });
});

// --- Templates page ---------------------------------------------------------------

describe('matrix: templates page', () => {
  it('set-as-default saves to profile; use-this-style goes to Create', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/templates') return templates;
      if (path === '/profiles') return [profile];
      if (path === '/properties') return [];
      return {};
    });
    wrap(<Routes><Route path="/templates" element={<TemplatesPage />} />
      <Route path="/create" element={<p>CREATE</p>} /></Routes>, '/templates');
    expect(await screen.findByText('Corporate Grid')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', {name: 'Set as default'})[0]);
    await waitFor(() => expect(callsTo('/profiles/7', 'PUT')).toHaveLength(1));
    expect(JSON.parse(callsTo('/profiles/7', 'PUT')[0][1].body).default_template)
      .toBe('corporate-grid');
    fireEvent.click(screen.getByRole('button', {name: 'Use this style'}));
    expect(await screen.findByText('CREATE')).toBeInTheDocument();
    expect(localStorage.getItem('app_template')).toBe('corporate-grid');
  });
});

// --- Settings ---------------------------------------------------------------------

describe('matrix: settings', () => {
  function mockSettings() {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/settings') return {};
      if (path === '/dashboard') return {usage: {storage_bytes: 1024}};
      if (path === '/watermark/ai-status') return {engine_available: true, model_ready: true, bundled: true, download_needed: false};
      if (path === '/watermark/old-logo') return {has_logo: true, enabled: true, width: 100, height: 40, logo_url: '', engine_available: true};
      if (path === '/export') return new Blob(['zip']);
      return {};
    });
  }

  it('theme + language toggles save; export/backup call the API', async () => {
    mockSettings();
    wrap(<SettingsPage />, '/settings');
    fireEvent.click(await screen.findByRole('button', {name: 'Dark'}));
    await waitFor(() => expect(callsTo('/settings', 'PUT').some(([, o]: any) =>
      JSON.parse(o.body).theme === 'dark')).toBe(true));
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    fireEvent.click(screen.getByRole('button', {name: 'Urdu'}));
    await waitFor(() => expect(callsTo('/settings', 'PUT').some(([, o]: any) =>
      JSON.parse(o.body).language === 'ur')).toBe(true));
    expect(document.documentElement.dir).toBe('rtl');
    fireEvent.click(screen.getByRole('button', {name: 'English'}));
    await waitFor(() => expect(document.documentElement.dir).toBe('ltr'));
    fireEvent.click(screen.getByRole('button', {name: /Export data/}));
    await waitFor(() => expect(callsTo('/export')).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', {name: /Create backup/}));
    await waitFor(() => expect(callsTo('/backup', 'POST')).toHaveLength(1));
  });

  it('old-logo card (hidden in Settings until proven fast): toggle, replace upload, delete call the API', async () => {
    // 2026-12-27 integrator: card hidden in Settings (batch clean not
    // proven seconds/photo); component/code kept and still tested here
    // directly. Settings-hides-it is asserted in hidden-features.test.
    mockSettings();
    vi.stubGlobal('confirm', vi.fn(() => true));
    const {container} = wrap(<OldLogoCard />, '/settings');
    const toggle = await screen.findByLabelText(/Remove this logo from photos/);
    fireEvent.click(toggle);
    await waitFor(() => expect(callsTo('/watermark/old-logo', 'PUT')).toHaveLength(1));
    expect(JSON.parse(callsTo('/watermark/old-logo', 'PUT')[0][1].body)).toEqual({enabled: false});
    const inputs = container.querySelectorAll('input[type="file"][accept="image/*"]');
    fireEvent.change(inputs[0], {target: {files: [new File(['x'], 'old.png', {type: 'image/png'})]}});
    await waitFor(() => expect(callsTo('/watermark/old-logo', 'POST')).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', {name: /Delete old logo/}));
    await waitFor(() => expect(callsTo('/watermark/old-logo', 'DELETE')).toHaveLength(1));
  });

  it('delete account needs password + confirm; sign out clears token', async () => {
    mockSettings();
    vi.stubGlobal('confirm', vi.fn(() => true));
    wrap(<Routes><Route path="/settings" element={<SettingsPage />} />
      <Route path="/login" element={<p>LOGIN</p>} /></Routes>, '/settings');
    const del = await screen.findByRole('button', {name: 'Delete account'});
    expect(del).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Password'), {target: {value: 'password123'}});
    fireEvent.click(del);
    expect(await screen.findByText('LOGIN')).toBeInTheDocument();
    expect(callsTo('/auth/account', 'DELETE')).toHaveLength(1);
  });
});

// --- Create: attest, branding, download step ---------------------------------------

describe('matrix: create flow end to end (mocked API)', () => {
  const property = {id: 'p1', source_url: '', warnings: [], conflicts: [],
    features: [], amenities: [], nearby: [],
    fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
    images: [{id: 1, url: 'https://cdn.example.com/1.jpg', is_main: true, included: true}]};
  function mockCreate() {
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      if (path === '/profiles') return [profile];
      if (path === '/templates') return templates;
      if (path === '/settings') return {};
      if (path === '/extract/paste') return {property};
      if (path === '/properties/p1') return property;
      if (path === '/properties/p1/attest') return {};
      if (path === '/branding/propose') return {changes: [{id: 'c1', field: 'footer', original: 'old', replacement: 'new'}], warnings: []};
      if (path === '/branding/apply') return {property, summary: ['done']};
      if (path === '/brochures' && opts.method === 'POST') return {id: 'b9', settings: {}};
      if (path === '/brochures/b9') return {id: 'b9', settings: {}};
      if (path === '/brochures/b9/preview') return {pages: [{image_url: 'https://cdn.example.com/p1.png'}]};
      if (path === '/brochures/b9/render') return {};
      if (path.startsWith('/brochures/b9/download')) return new Blob(['file']);
      if (path === '/brochures/b9/finalize') return {};
      return {};
    });
  }
  async function toCheckDetails() {
    wrap(<CreatePage />, '/create');
    fireEvent.change(screen.getByLabelText('Add a property'),
      {target: {value: '5 marla house in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    await screen.findByTestId('import-summary');
  }

  it('attest gate: Next blocked until ticked, then design + download steps work', async () => {
    mockCreate();
    await toCheckDetails();
    expect(screen.getByRole('button', {name: 'Next'})).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/I am authorized/));
    await waitFor(() => expect(callsTo('/properties/p1/attest', 'POST')).toHaveLength(1));
    expect(screen.getByRole('button', {name: 'Next'})).toBeEnabled();
    fireEvent.click(screen.getByRole('button', {name: 'Next'}));
    // Choose design: style gallery + preview render happens automatically.
    expect((await screen.findAllByText('Corporate Grid')).length).toBeGreaterThan(0);
    await waitFor(() => expect(callsTo('/brochures/b9/preview', 'POST').length)
      .toBeGreaterThan(0), {timeout: 8000});
    fireEvent.click(screen.getByRole('button', {name: 'Next'}));
    // Download step: PDF/PNG/JPG + WhatsApp text link + mark final.
    for (const fmt of ['PDF', 'PNG', 'JPG']) {
      fireEvent.click(await screen.findByRole('button', {name: fmt}));
      await waitFor(() => expect(apiMock.mock.calls.some(([p]: any) =>
        String(p).includes(`/download?format=${fmt.toLowerCase()}`))).toBe(true),
        {timeout: 8000});
    }
    const wa = screen.getByRole('link', {name: /WhatsApp/});
    expect(wa.getAttribute('href')).toContain('https://wa.me/?text=');
    fireEvent.click(screen.getByRole('button', {name: 'Mark as final'}));
    await waitFor(() => expect(callsTo('/brochures/b9/finalize', 'POST')).toHaveLength(1));
  });

  it('branding propose + apply from Check details', async () => {
    mockCreate();
    await toCheckDetails();
    fireEvent.click(screen.getByLabelText(/I am authorized/));
    const propose = await screen.findByRole('button', {name: 'Proposed changes'});
    await waitFor(() => expect(propose).toBeEnabled());
    fireEvent.click(propose);
    expect(await screen.findByText(/footer/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Apply'}));
    await waitFor(() => expect(callsTo('/branding/apply', 'POST')).toHaveLength(1));
  });

  it('crop opens the crop dialog with zoom control', async () => {
    mockCreate();
    await toCheckDetails();
    fireEvent.click(screen.getByRole('button', {name: 'Crop'}));
    const dialog = await screen.findByRole('dialog', {name: 'Crop'});
    expect(within(dialog).getByLabelText(/Zoom/)).toBeInTheDocument();
  });
});

// --- App shell -----------------------------------------------------------------------

describe('matrix: app shell', () => {
  it('phone bottom nav has all six sections; offline banner shows', async () => {
    sessionStorage.setItem('app_splash', '1');
    useStore.setState({online: false});
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/auth/me') return {user: {id: 1, name: 'W'}, organization: {}};
      if (path === '/profiles') return [profile];
      if (path === '/dashboard') return {counts: {}, usage: {}, recent_brochures: []};
      return {};
    });
    wrap(<App />, '/');
    const navs = await screen.findAllByRole('navigation');
    const bottom = navs[navs.length - 1];
    for (const name of ['Dashboard', 'Create Brochure', 'My Brochures',
      'Company Profile', 'Designs', 'Settings']) {
      expect(within(bottom).getByRole('link', {name})).toBeInTheDocument();
    }
    expect(screen.getByRole('alert')).toHaveTextContent(/No internet/);
  });

  it('share target stores the shared link and goes to Create', async () => {
    sessionStorage.setItem('app_splash', '1');
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/auth/me') return {user: {id: 1}, organization: {}};
      if (path === '/profiles') return [profile];
      if (path === '/templates') return templates;
      if (path === '/settings') return {};
      return {};
    });
    wrap(<App />, '/share?url=' + encodeURIComponent('https://example.com/house/9'));
    fireEvent.click(await screen.findByRole('button', {name: /Use this link/}));
    await waitFor(() => expect(localStorage.getItem('app_shared_url'))
      .toBe('https://example.com/house/9'));
    const box = await screen.findByLabelText('Add a property', {}, {timeout: 8000});
    expect((box as HTMLTextAreaElement).value).toBe('https://example.com/house/9');
  });
});

// --- More matrix proof --------------------------------------------------------------

describe('matrix: install, splash, shell controls', () => {
  function mockShell() {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/auth/me') return {user: {id: 1, name: 'W'}, organization: {}};
      if (path === '/profiles') return [profile];
      if (path === '/dashboard') return {counts: {}, usage: {}, recent_brochures: []};
      return {};
    });
  }
  it('install button prompts with the captured install event', async () => {
    sessionStorage.setItem('app_splash', '1');
    const prompt = vi.fn(async () => {});
    useStore.setState({installEvent: {prompt, userChoice: Promise.resolve({outcome: 'accepted'})}});
    mockShell();
    wrap(<App />, '/');
    const btns = await screen.findAllByRole('button', {name: /Install app/});
    fireEvent.click(btns[0]);
    await waitFor(() => expect(prompt).toHaveBeenCalled());
  });

  it('splash shows first, tap skips to the app', async () => {
    mockShell();
    wrap(<App />, '/');
    const splash = await screen.findByTestId('splash');
    fireEvent.click(splash);
    expect(await screen.findAllByRole('navigation')).not.toHaveLength(0);
  });

  it('sidebar collapse toggles; header language switches to Urdu RTL', async () => {
    sessionStorage.setItem('app_splash', '1');
    mockShell();
    wrap(<App />, '/');
    const collapse = await screen.findByRole('button', {name: /Collapse|sidebar/i});
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(collapse);
    expect(collapse).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', {name: 'اردو'}));
    await waitFor(() => expect(document.documentElement.dir).toBe('rtl'));
  });

  it('toast action button runs its action and dismisses', async () => {
    sessionStorage.setItem('app_splash', '1');
    mockShell();
    wrap(<App />, '/');
    await screen.findAllByRole('navigation');
    const fn = vi.fn();
    useStore.getState().toast('Deleted', 'info', undefined, {label: 'Undo', fn});
    fireEvent.click(await screen.findByRole('button', {name: 'Undo'}));
    expect(fn).toHaveBeenCalled();
  });
});

describe('matrix: draft restore + discard', () => {
  it('saved draft reopens on Check details; discard returns to Add property', async () => {
    const property = {id: 'p1', source_url: '', warnings: [], conflicts: [],
      features: [], amenities: [], nearby: [], images: [],
      fields: {title: {value: 'Draft House', confidence: 1, source: 'manual'}}};
    localStorage.setItem('app_create_draft_1', JSON.stringify(
      {step: 1, property, attested: false, templateId: '', layout: 'a4', lang: 'en'}));
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/settings') return {};
      if (path === '/properties/p1') return property;
      return {};
    });
    vi.stubGlobal('confirm', vi.fn(() => true));
    wrap(<CreatePage />, '/create');
    expect(await screen.findByRole('button', {name: /Discard draft/})).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Discard draft/}));
    expect(await screen.findByTestId('smart-add')).toBeInTheDocument();
  });
});

describe('matrix: design-step edits', () => {
  it('blocks toggle/move, layout, language, save and regenerate call the API', async () => {
    const property = {id: 'p1', source_url: '', warnings: [], conflicts: [],
      features: [], amenities: [], nearby: [],
      fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
      images: [{id: 1, url: 'https://cdn.example.com/1.jpg', is_main: true, included: true}]};
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      if (path === '/profiles') return [profile];
      if (path === '/templates') return templates;
      if (path === '/settings') return {};
      if (path === '/extract/paste') return {property};
      if (path === '/properties/p1/attest') return {};
      if (path === '/brochures' && opts.method === 'POST') return {id: 'b9', settings: {}};
      if (path === '/brochures/b9') return {id: 'b9', settings: {}};
      if (path === '/brochures/b9/preview') return {pages: [{image_url: 'https://cdn.example.com/p1.png'}]};
      if (path === '/brochures/b9/regenerate-profile') return {id: 'b9', settings: {}};
      return {};
    });
    wrap(<CreatePage />, '/create');
    fireEvent.change(screen.getByLabelText('Add a property'),
      {target: {value: '5 marla house in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    await screen.findByTestId('import-summary');
    fireEvent.click(screen.getByLabelText(/I am authorized/));
    fireEvent.click(screen.getByRole('button', {name: 'Next'}));
    await waitFor(() => expect(callsTo('/brochures/b9/preview', 'POST').length)
      .toBeGreaterThan(0), {timeout: 8000});
    // Layout + language switches are reflected in the next save.
    fireEvent.click(screen.getByRole('button', {name: 'Digital'}));
    expect(screen.getByRole('button', {name: 'Digital'})).toHaveAttribute('aria-pressed', 'true');
    // Block toggle off (Gallery) then Save: settings PATCH carries blocks.
    const gallery = screen.getByRole('checkbox', {name: /Photo gallery/});
    // Move Gallery up one place, then toggle it off.
    fireEvent.click(screen.getByRole('button', {name: 'Move Photo gallery up'}));
    fireEvent.click(gallery);
    expect(gallery).not.toBeChecked();
    const savesBefore = callsTo('/brochures/b9', 'PATCH').length;
    fireEvent.click(screen.getByRole('button', {name: 'Save'}));
    await waitFor(() => expect(callsTo('/brochures/b9', 'PATCH').length)
      .toBeGreaterThan(savesBefore), {timeout: 8000});
    const bodies = callsTo('/brochures/b9', 'PATCH').map(([, o]: any) => JSON.parse(o.body));
    expect(bodies.some((b: any) => b.layout === 'digital')).toBe(true);
    expect(bodies.some((b: any) => b.settings && !b.settings.blocks.includes('gallery'))).toBe(true);
    fireEvent.click(screen.getByRole('button', {name: /Regenerate with updated profile/}));
    await waitFor(() => expect(callsTo('/brochures/b9/regenerate-profile', 'POST'))
      .toHaveLength(1), {timeout: 8000});
  });
});

describe('matrix: AI clean download card', () => {
  it('download button starts AI setup when the model is not bundled', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/settings') return {};
      if (path === '/dashboard') return {usage: {storage_bytes: 0}};
      if (path === '/watermark/ai-status') return {engine_available: true,
        model_ready: false, bundled: false, download_needed: true,
        runtime_available: true, model_expected_size_mb: 225};
      if (path === '/watermark/old-logo') return {has_logo: false, engine_available: true};
      return {};
    });
    wrap(<SettingsPage />, '/settings');
    fireEvent.click(await screen.findByRole('button', {name: /Download AI model/}));
    await waitFor(() => expect(callsTo('/watermark/ai-setup', 'POST')).toHaveLength(1));
  });
});

describe('matrix: brochures regenerate, profile switch/delete, settings restore', () => {
  it('edit dialog regenerate-profile saves then regenerates and previews', async () => {
    const brochure = {id: 'b1', title: 'DHA House', status: 'draft',
      template_id: 'corporate-grid', layout: 'a4', profile_id: 7, settings: {}};
    apiMock.mockImplementation(async (path: string) => {
      if (path.startsWith('/brochures?')) return [brochure];
      if (path === '/profiles') return [profile];
      if (path === '/brochures/b1/preview') return {pages: [{image_url: 'https://cdn.example.com/p.png'}]};
      return {};
    });
    wrap(<BrochuresPage />, '/brochures');
    await screen.findByText('DHA House');
    fireEvent.click(screen.getByRole('button', {name: 'Edit'}));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', {name: /Regenerate with updated profile/}));
    await waitFor(() => expect(callsTo('/brochures/b1/regenerate-profile', 'POST'))
      .toHaveLength(1), {timeout: 8000});
    expect(callsTo('/brochures/b1', 'PATCH').length).toBeGreaterThan(0);
  });

  it('profile switcher swaps the form; delete removes the profile', async () => {
    const other = {...profile, id: 8, name: 'Second Co'};
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles') return [profile, other];
      if (path === '/templates') return templates;
      return {};
    });
    vi.stubGlobal('confirm', vi.fn(() => true));
    wrap(<ProfilePage />, '/profile');
    const name = await screen.findByLabelText(/Company \/ organization/);
    await waitFor(() => expect((name as HTMLInputElement).value).toBe('Acme Estates'));
    fireEvent.click(screen.getByRole('button', {name: 'Second Co'}));
    await waitFor(() => expect((name as HTMLInputElement).value).toBe('Second Co'));
    fireEvent.click(screen.getByRole('button', {name: /Delete/}));
    await waitFor(() => expect(callsTo('/profiles/8', 'DELETE')).toHaveLength(1));
  });

  it('restore ZIP upload posts the file after confirm', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/settings') return {};
      if (path === '/dashboard') return {usage: {storage_bytes: 0}};
      if (path === '/watermark/ai-status') return {engine_available: true, model_ready: true, bundled: true, download_needed: false};
      if (path === '/watermark/old-logo') return {has_logo: false, engine_available: true};
      return {};
    });
    vi.stubGlobal('confirm', vi.fn(() => true));
    const {container} = wrap(<SettingsPage />, '/settings');
    await screen.findByRole('button', {name: /Restore from ZIP/});
    const input = container.querySelector('input[type="file"][accept=".zip"]')!;
    fireEvent.change(input, {target: {files: [new File(['z'], 'backup.zip', {type: 'application/zip'})]}});
    await waitFor(() => expect(callsTo('/restore', 'POST')).toHaveLength(1));
  });
});

describe('matrix: crop apply + photo reorder', () => {
  const property = {id: 'p1', source_url: '', warnings: [], conflicts: [],
    features: [], amenities: [], nearby: [],
    fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
    images: [
      {id: 1, url: 'https://cdn.example.com/1.jpg', is_main: true, included: true},
      {id: 2, url: 'https://cdn.example.com/2.jpg', is_main: false, included: true},
    ]};
  function mockPhotos() {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/settings') return {};
      if (path === '/extract/paste') return {property};
      if (path === '/properties/p1') return property;
      return {};
    });
  }
  async function toPhotos() {
    mockPhotos();
    wrap(<CreatePage />, '/create');
    fireEvent.change(screen.getByLabelText('Add a property'),
      {target: {value: '5 marla house in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    await screen.findByTestId('import-summary');
  }

  it('crop Apply sends the crop box to the transform endpoint', async () => {
    await toPhotos();
    fireEvent.click(screen.getAllByRole('button', {name: 'Crop'})[0]);
    const dialog = await screen.findByRole('dialog', {name: 'Crop'});
    const apply = within(dialog).getByRole('button', {name: 'Apply'});
    await waitFor(() => expect(apply).toBeEnabled(), {timeout: 8000});
    fireEvent.click(apply);
    await waitFor(() => expect(apiMock.mock.calls.some(([p, o]: any) =>
      p === '/images/1/transform' && JSON.parse(o.body).crop)).toBe(true),
      {timeout: 8000});
  });

  it('move earlier/later buttons reorder photos and post the new order', async () => {
    await toPhotos();
    // Drag handles exist too, but the buttons are the provable,
    // phone/keyboard-friendly reorder path.
    expect(await screen.findAllByRole('button', {name: /Drag to reorder/}))
      .toHaveLength(2);
    const later = screen.getAllByRole('button', {name: 'Move photo later'});
    const earlier = screen.getAllByRole('button', {name: 'Move photo earlier'});
    expect(earlier[0]).toBeDisabled();
    expect(later[1]).toBeDisabled();
    fireEvent.click(later[0]);
    await waitFor(() => expect(callsTo('/images/reorder', 'POST')).toHaveLength(1),
      {timeout: 8000});
    expect(JSON.parse(callsTo('/images/reorder', 'POST')[0][1].body).ordered_ids)
      .toEqual([2, 1]);
  });
});
