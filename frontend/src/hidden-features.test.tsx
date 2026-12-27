import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {applyLang} from './lib/i18n';
import {useStore} from './lib/store';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  setToken: vi.fn(),
  apiBase: () => '/api',
  pollJob: vi.fn(async () => ({status: 'done', property_id: 'p1'})),
}));

import {SettingsPage, Dashboard, OldLogoCard} from './pages/Pages';
import {CreatePage} from './pages/Create';
import {AiCleanCard, ImageCleanPanel, emptyCleanState} from './components/clean';

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset();
  useStore.setState({user: {name: 'Owner', email: 'o@example.com'}, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

function wrap(el: React.ReactNode, route = '/') {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}>{el}</MemoryRouter>
    </QueryClientProvider>);
}

// No non-working feature is shown: optional AI text help is not configured
// for the user, so its settings section and polish button stay hidden
// unless the server settings explicitly enable it.
describe('hidden AI provider / polish', () => {
  it('Settings has no AI provider section even if settings carry ai config', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/settings') return {ai: {enabled: false, provider: 'ollama', model: '', base_url: ''}};
      if (path === '/dashboard') return {counts: {}, usage: {storage_bytes: 0}};
      if (path === '/watermark/ai-status') return {model_ready: true, engine_available: true};
      if (path === '/watermark/old-logo') return {engine_available: true, has_logo: false};
      return {};
    });
    wrap(<SettingsPage />, '/settings');
    expect(await screen.findByText('Appearance')).toBeInTheDocument();
    expect(screen.queryByText(/Ollama/)).toBeNull();
    expect(screen.queryByText(/Hugging Face/)).toBeNull();
    expect(screen.queryByText('AI (optional)')).toBeNull();
    expect(screen.queryByText('Provider')).toBeNull();
  });

  const property = {
    id: 'p1', source_url: '', images: [], warnings: [], conflicts: [],
    features: [], amenities: [], nearby: [],
    fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
  };
  async function renderCreateStep2(aiEnabled: boolean) {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/settings') return {ai: {enabled: aiEnabled}};
      if (path === '/extract/paste') return {property};
      return property;
    });
    wrap(<CreatePage />, '/create');
    fireEvent.change(screen.getByLabelText('Add a property'),
      {target: {value: '5 marla house for sale in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(await screen.findByTestId('import-summary')).toBeInTheDocument();
  }

  it('AI polish button is hidden by default (ai.enabled false)', async () => {
    await renderCreateStep2(false);
    await waitFor(() => expect(apiMock.mock.calls.some(([p]) => p === '/settings')).toBe(true));
    expect(screen.queryByRole('button', {name: /AI polish/})).toBeNull();
  });

  it('AI polish button appears only when ai.enabled is true', async () => {
    await renderCreateStep2(true);
    expect(await screen.findByRole('button', {name: /AI polish/})).toBeInTheDocument();
  });
});

describe('unavailable panels hide instead of advertising dead features', () => {
  it('clean unavailable: no cleaning header/toggle/message, rights gate stays', async () => {
    // Probe of a restored unavailable flag fails: panel stays unavailable.
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    const img = {id: 7, url: '/x.jpg', clean_status: 'none', rights_status: 'unknown'};
    render(<ImageCleanPanel img={img} lang="en" autoCleanAll
      state={{...emptyCleanState(), unavailable: true}}
      onState={vi.fn()} onImageChange={vi.fn()} />);
    expect(screen.queryByText(/not available on this server/)).toBeNull();
    expect(screen.queryByText('Photo cleaning')).toBeNull();
    expect(screen.queryByLabelText(/Clean this photo automatically/)).toBeNull();
    // Rights gate is a working control and must remain.
    expect(screen.getByLabelText(/Whose photo is this/)).toBeInTheDocument();
  });

  it('clean unavailable but flagged: Needs-review / Use cleaned choice stays', () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    const img = {id: 8, url: '/x.jpg', clean_status: 'flagged', clean_confidence: 0.5,
      cleaned_url: '/c.jpg', rights_status: 'own', rights_confirmed: true};
    render(<ImageCleanPanel img={img} lang="en" autoCleanAll
      state={{...emptyCleanState(), unavailable: true}}
      onState={vi.fn()} onImageChange={vi.fn()} />);
    expect(screen.getByRole('button', {name: /Use cleaned photo/})).toBeInTheDocument();
    expect(screen.getByRole('button', {name: /Use original photo/})).toBeInTheDocument();
    expect(screen.queryByText(/not available on this server/)).toBeNull();
  });

  it('AI clean card hides when the cleaning engine is missing', async () => {
    apiMock.mockResolvedValue({model_ready: false, engine_available: false});
    const {container} = wrap(<AiCleanCard />);
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    await waitFor(() => expect(container.querySelector('section')).toBeNull());
    expect(screen.queryByText(/not working in this copy/)).toBeNull();
  });

  it('old-logo card hides when the cleaning engine is missing', async () => {
    apiMock.mockResolvedValue({engine_available: false, has_logo: false});
    const {container} = wrap(<OldLogoCard />);
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    await waitFor(() => expect(container.querySelector('section')).toBeNull());
  });
});

describe('no demo/sample button on the dashboard', () => {
  it('Dashboard shows no Load demo data button', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/dashboard') return {counts: {}, recent_brochures: [], usage: {storage_bytes: 0}};
      if (path === '/profiles') return [];
      return {};
    });
    wrap(<Dashboard />);
    expect(await screen.findByText('Recent brochures')).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /Load demo data/})).toBeNull();
    expect(screen.queryByText(/sample company/)).toBeNull();
  });
});

describe('old-logo card hidden until proven seconds/photo', () => {
  it('Settings does not render OldLogoCard even when engine is ready', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/settings') return {ai: {enabled: false}};
      if (path === '/dashboard') return {counts: {}, usage: {storage_bytes: 0}};
      if (path === '/watermark/ai-status') return {model_ready: true, engine_available: true};
      if (path === '/watermark/old-logo') return {engine_available: true, has_logo: true, enabled: true};
      return {};
    });
    wrap(<SettingsPage />, '/settings');
    expect(await screen.findByText('Appearance')).toBeInTheDocument();
    // Batch clean measured 42s single / >900s batch here: not shipped.
    expect(screen.queryByText('Remove my old logo')).toBeNull();
    expect(screen.queryByRole('button', {name: /old logo/i})).toBeNull();
    expect(apiMock.mock.calls.some(([p]: any) => p === '/watermark/old-logo'))
      .toBe(false);
  });
});
