import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {SmartAddBox} from './components/smartadd';
import {PropertyLinkBox} from './components/setup';
import {applyLang, resources} from './lib/i18n';
import {useStore} from './lib/store';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  apiBase: () => '/api',
  getToken: () => 'test-token',
  pollJob: vi.fn(async () => ({status: 'done', property_id: 'p1'})),
}));

import {CreatePage} from './pages/Create';

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === '/profiles' || path === '/templates' || path === '/settings') return [];
    if (path === '/extract/url') {
      throw Object.assign(new Error('This site blocks direct reading'),
        {code: 'access_restricted'});
    }
    return {id: 'p1', images: [], warnings: [], conflicts: [],
      features: [], amenities: [], nearby: [],
      fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}}};
  });
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

function renderCreate(entry = '/create') {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[entry]}><CreatePage /></MemoryRouter>
    </QueryClientProvider>);
}

describe('Track C: one Add-property box, no duplicates under Other ways', () => {
  it('Other ways keeps only screenshot / upload / manual / Send open page', () => {
    renderCreate();
    expect(screen.getByTestId('smart-add')).toBeInTheDocument();
    expect(screen.getByRole('heading', {name: 'Other ways to add'})).toBeInTheDocument();
    // The smart box already takes a link and listing text: no second
    // link input and no second paste-text box underneath it.
    expect(screen.queryByRole('button', {name: 'Paste property link'})).toBeNull();
    expect(screen.queryByRole('button', {name: 'Paste listing text'})).toBeNull();
    expect(screen.queryByLabelText(/Paste property link/)).toBeNull();
    expect(document.querySelectorAll('textarea')).toHaveLength(1);
    for (const name of ['Screenshot', 'Upload saved page', 'Enter by hand', 'Send open page']) {
      expect(screen.getByRole('button', {name})).toBeInTheDocument();
    }
  });

  it('each kept method still opens its panel', async () => {
    renderCreate();
    fireEvent.click(screen.getByRole('button', {name: 'Screenshot'}));
    expect(await screen.findByText('Read screenshots')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Upload saved page'}));
    expect(screen.getByTestId('upload-dropzone')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Enter by hand'}));
    expect(screen.getByLabelText(/Title \*/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Send open page'}));
    expect(screen.getByText('Capture a listing from your browser')).toBeInTheDocument();
  });

  it('old ?mode=paste and ?mode=url links land on the smart box, not a duplicate', () => {
    const {unmount} = renderCreate('/create?mode=paste');
    expect(screen.getByLabelText('Add a property')).toBeInTheDocument();
    expect(document.querySelectorAll('textarea')).toHaveLength(1);
    unmount();
    renderCreate('/create?mode=url');
    expect(screen.getByLabelText('Add a property')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Paste property link/)).toBeNull();
  });

  it('blocked link: "Paste the listing text" returns to the smart box, link selected to paste over', async () => {
    renderCreate();
    const box = screen.getByLabelText('Add a property') as HTMLTextAreaElement;
    fireEvent.change(box, {target: {value: 'https://www.zameen.com/Property/x-1.html'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(await screen.findByTestId('searching-link-notice'))
      .toBeInTheDocument();
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    fireEvent.click([...notice.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Paste the listing text'))!);
    await waitFor(() => expect(document.activeElement).toBe(box));
    expect(box.selectionStart).toBe(0);
    expect(box.selectionEnd).toBe(box.value.length);
    expect(document.querySelectorAll('textarea')).toHaveLength(1);
    // Pasting the listing text over it routes through the smart box.
    fireEvent.change(box, {target: {value: '5 marla house in DHA, price 2.5 crore'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
  });
});

describe('Track C: clear link-check text (EN + Urdu)', () => {
  it('smart box says press Read, we search/check, one-click way if refused', () => {
    render(<SmartAddBox onRoute={vi.fn()} onFiles={vi.fn()} onAlternative={vi.fn()} />);
    const note = screen.getByTestId('link-refused-note');
    for (const site of ['Zameen', 'Graana', 'OLX', 'PropertyOnline']) {
      expect(note.textContent).toContain(site);
    }
    expect(note.textContent).toMatch(/search and check/i);
    expect(note.textContent).toMatch(/Send open page/);
    expect(note.textContent).toMatch(/one-click/i);
    // No refusal before searching.
    expect(note.textContent).not.toMatch(/refuse direct link reading —/i);
  });

  it('the standalone link box (dashboard / setup) carries the same clear text', () => {
    render(<PropertyLinkBox onStart={vi.fn()} onAlternative={vi.fn()} />);
    const note = screen.getByTestId('link-refused-note');
    expect(note.textContent).toContain('Zameen');
    expect(note.textContent).toMatch(/search and check/i);
    expect(note.textContent).toMatch(/Send open page/);
  });

  it('Urdu note names the sites and Send open page in Urdu', () => {
    applyLang('ur');
    useStore.setState({lang: 'ur'});
    render(<SmartAddBox onRoute={vi.fn()} onFiles={vi.fn()} onAlternative={vi.fn()} />);
    const note = screen.getByTestId('link-refused-note');
    expect(note.textContent).toContain('Zameen');
    expect(note.textContent).toContain('PropertyOnline');
    expect(note.textContent).toContain('کھلا صفحہ بھیجیں');
    expect(note.textContent).toContain('تلاش');
    expect(note.textContent).not.toContain('Send open page');
  });

  it('new strings exist in both languages and differ', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    for (const k of ['linkRefusedNote', 'searchingLinkTitle',
      'searchingLinkBody', 'searchingBtn', 'searchingLinkFailed']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k], k).not.toBe(en[k]);
    }
  });
});

describe('Track C: phone layout structure + Urdu RTL (jsdom structural evidence)', () => {
  it('steps fit one phone row, method buttons wrap, tap targets use 44px classes', () => {
    renderCreate();
    const steps = screen.getByRole('list', {name: 'Steps'});
    expect(steps.className).toContain('grid-cols-4');
    const group = screen.getByRole('group', {name: 'Other ways to add'});
    expect(group.className).toContain('flex-wrap');
    for (const b of group.querySelectorAll('button')) {
      expect(b.className).toMatch(/\bbtn2?\b/); // .btn/.btn2 are min-h-[44px] in index.css
    }
    // Smart box actions also wrap instead of overflowing a phone width.
    const read = screen.getByRole('button', {name: 'Read this'});
    expect(read.parentElement?.className).toContain('flex-wrap');
  });

  it('Urdu switches the document to RTL and back', () => {
    applyLang('ur');
    expect(document.documentElement.dir).toBe('rtl');
    expect(document.documentElement.lang).toBe('ur');
    applyLang('en');
    expect(document.documentElement.dir).toBe('ltr');
  });
});

describe('Track C: photo ops UI on Check details', () => {
  it('main / include / rotate / delete call the image API', async () => {
    const property = {id: 'p1', source_url: '', warnings: [], conflicts: [],
      features: [], amenities: [], nearby: [],
      fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
      images: [
        {id: 1, url: 'https://cdn.example.com/1.jpg', is_main: true, included: true},
        {id: 2, url: 'https://cdn.example.com/2.jpg', is_main: false, included: true},
      ]};
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates' || path === '/settings') return [];
      if (path === '/extract/paste') return {property};
      if (path === '/properties/p1') return property;
      return {};
    });
    vi.stubGlobal('confirm', vi.fn(() => true));
    renderCreate();
    const box = screen.getByLabelText('Add a property');
    fireEvent.change(box, {target: {value: '5 marla house in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    const mainBtns = await screen.findAllByRole('button', {name: /Main photo/});
    expect(mainBtns).toHaveLength(2);
    fireEvent.click(mainBtns[1]);
    await waitFor(() => expect(apiMock.mock.calls.some(([p, o]: any) =>
      p === '/images/2' && o?.method === 'PATCH'
      && JSON.parse(o.body).is_main === true)).toBe(true));
    const includes = screen.getAllByLabelText(/Include/);
    fireEvent.click(includes[1]);
    await waitFor(() => expect(apiMock.mock.calls.some(([p, o]: any) =>
      p === '/images/2' && o?.method === 'PATCH'
      && JSON.parse(o.body).included === false)).toBe(true));
    fireEvent.click(screen.getAllByRole('button', {name: 'Rotate'})[0]);
    await waitFor(() => expect(apiMock.mock.calls.some(([p, o]: any) =>
      p === '/images/1/transform' && JSON.parse(o.body).rotate === 90)).toBe(true));
    fireEvent.click(screen.getAllByRole('button', {name: 'Delete'})[1]);
    await waitFor(() => expect(apiMock.mock.calls.some(([p, o]: any) =>
      p === '/images/2' && o?.method === 'DELETE')).toBe(true));
    vi.unstubAllGlobals();
  });
});

describe('Track C: shared/dashboard link prefills the smart box', () => {
  it('initialValue link is in the box, ready to read; blocked one searches first', async () => {
    const {unmount} = render(<SmartAddBox initialValue="https://example.com/house/1"
      onRoute={vi.fn()} onFiles={vi.fn()} onAlternative={vi.fn()} />);
    expect((screen.getByLabelText('Add a property') as HTMLTextAreaElement).value)
      .toBe('https://example.com/house/1');
    expect(screen.getByRole('button', {name: 'Read this'})).toBeEnabled();
    unmount();
    render(<SmartAddBox initialValue="https://www.zameen.com/Property/x.html"
      onRoute={vi.fn()} onFiles={vi.fn()} onAlternative={vi.fn()} />);
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(await screen.findByTestId('searching-link-notice'))
      .toBeInTheDocument();
    expect(await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000})).toBeInTheDocument();
  });
});
