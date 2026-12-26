import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {
  parseManualPrice, parseManualPositive, parseManualCount, splitManualList,
} from './lib/repair';
import {ExtractionResultPanel} from './components/extraction';
import {applyLang, resources} from './lib/i18n';
import {useStore} from './lib/store';

const apiMock = vi.fn();
const errToastMock = vi.fn();
const pollJobMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: (...a: any[]) => errToastMock(...a),
  getToken: () => 'test-token',
  pollJob: (...a: any[]) => pollJobMock(...a),
}));

import {CreatePage} from './pages/Create';

const property = {
  id: 'p1', source_url: '', images: [], warnings: [], conflicts: [],
  features: [], amenities: [], nearby: [],
  fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
};

function renderCreate(route = '/create') {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}><CreatePage /></MemoryRouter>
    </QueryClientProvider>);
}

beforeEach(() => {
  applyLang('en');
  localStorage.clear();
  apiMock.mockReset(); errToastMock.mockReset(); pollJobMock.mockReset();
  pollJobMock.mockResolvedValue({status: 'done'});
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
  apiMock.mockImplementation(async (path: string) => {
    if (path === '/profiles') return [];
    if (path === '/templates') return [];
    if (path === '/properties/p1') return property;
    return property;
  });
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('manual value parsing (pure)', () => {
  it('price accepts plain, crore and lakh writing, rejects the rest', () => {
    expect(parseManualPrice('25000000')).toBe(25000000);
    expect(parseManualPrice('25,000,000')).toBe(25000000);
    expect(parseManualPrice('2.5 crore')).toBe(25000000);
    expect(parseManualPrice('85 lakh')).toBe(8500000);
    expect(parseManualPrice('85 lacs')).toBe(8500000);
    expect(parseManualPrice('2.5 کروڑ')).toBe(25000000);
    for (const bad of ['', '0', '-5', 'abc', '2.5 million', 'crore', '1.2.3']) {
      expect(parseManualPrice(bad), bad).toBeNull();
    }
  });
  it('area must be positive; counts whole and non-negative', () => {
    expect(parseManualPositive('5.5')).toBe(5.5);
    expect(parseManualPositive('0')).toBeNull();
    expect(parseManualPositive('-1')).toBeNull();
    expect(parseManualCount('0')).toBe(0);
    expect(parseManualCount('4')).toBe(4);
    expect(parseManualCount('2.5')).toBeNull();
    expect(parseManualCount('-1')).toBeNull();
    expect(parseManualCount('1001')).toBeNull();
  });
  it('lists split on lines/commas and dedupe', () => {
    expect(splitManualList('Garden, Car Porch\nTerrace\ngarden'))
      .toEqual(['Garden', 'Car Porch', 'Terrace']);
    expect(splitManualList('')).toEqual([]);
  });
});

describe('screenshot_ocr method label', () => {
  const meta: any = {
    site: '', adapter: '', method: 'screenshot_ocr', status: 'partial',
    fields_count: 3, photos_count: 0, missing: [], conflicts: [],
    error_code: '', error_message: '', warnings: [],
  };
  it('shows a translated label in English and Urdu, never the raw code', () => {
    const {unmount} = render(<ExtractionResultPanel meta={meta} />);
    expect(screen.getByText('Screenshot reading')).toBeInTheDocument();
    expect(screen.queryByText('screenshot_ocr')).not.toBeInTheDocument();
    unmount();
    applyLang('ur');
    render(<ExtractionResultPanel meta={meta} />);
    expect(screen.getByText('اسکرین شاٹ سے پڑھائی')).toBeInTheDocument();
    expect(screen.queryByText('screenshot_ocr')).not.toBeInTheDocument();
  });
  it('new audit keys exist in both languages', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    for (const k of ['methodScreenshotOcr', 'manualTitleTooShort',
      'manualPriceInvalid', 'manualPositiveNumber', 'manualWholeNumber',
      'manualListHelp', 'pricePerMonth', 'pricePerYear', 'uploadDropHere',
      'uploadOneFileOnly', 'pasteKindChosen']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
    }
    expect(en.uploadGuide).toContain('.mht');
    expect(ur.uploadGuide).toContain('.mht');
  });
});

describe('manual form validation + new inputs', () => {
  it('inline errors block submit; valid crore price and lists are sent', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/extract/manual') return {property};
      return property;
    });
    renderCreate('/create?mode=manual');
    fireEvent.change(screen.getByLabelText(/Title/), {target: {value: ' ab '}});
    fireEvent.change(screen.getByLabelText(/Price amount/),
      {target: {value: '2.5 million'}});
    fireEvent.change(screen.getByLabelText(/Bedrooms/), {target: {value: '2.5'}});
    fireEvent.change(screen.getByLabelText(/Area value/), {target: {value: '0'}});
    fireEvent.click(screen.getByRole('button', {name: 'Continue'}));
    expect(await screen.findByText(/at least 3 letters/)).toBeInTheDocument();
    expect(screen.getByText(/2\.5 crore or 85 lakh/)).toBeInTheDocument();
    expect(screen.getByText(/whole number/)).toBeInTheDocument();
    expect(screen.getByText('Write a number more than 0, for example 5 or 5.5.')).toBeInTheDocument();
    expect(apiMock.mock.calls.some(([p]) => p === '/extract/manual')).toBe(false);

    fireEvent.change(screen.getByLabelText(/Title/),
      {target: {value: 'Corner House'}});
    fireEvent.change(screen.getByLabelText(/Price amount/),
      {target: {value: '2.5 crore'}});
    fireEvent.change(screen.getByLabelText(/Bedrooms/), {target: {value: '4'}});
    fireEvent.change(screen.getByLabelText(/Area value/), {target: {value: '10'}});
    fireEvent.change(screen.getByLabelText(/Covered area$/),
      {target: {value: '1800'}});
    fireEvent.change(screen.getByLabelText(/Covered area unit/),
      {target: {value: 'sqft'}});
    fireEvent.change(screen.getByLabelText(/Price period/),
      {target: {value: 'month'}});
    fireEvent.change(screen.getByLabelText('Features'),
      {target: {value: 'Garden, Car Porch\nTerrace'}});
    fireEvent.change(screen.getByLabelText('Amenities'),
      {target: {value: 'Gym'}});
    fireEvent.change(screen.getByLabelText('Nearby'),
      {target: {value: 'Park, School'}});
    fireEvent.click(screen.getByRole('button', {name: 'Continue'}));
    await waitFor(() => expect(apiMock.mock.calls
      .some(([p]) => p === '/extract/manual')).toBe(true));
    const call = apiMock.mock.calls.find(([p]) => p === '/extract/manual')!;
    const body = JSON.parse(call[1].body);
    expect(body.fields).toMatchObject({
      title: 'Corner House', price_amount: 25000000, price_period: 'month',
      area_value: 10, covered_area: 1800, covered_area_unit: 'sqft',
      bedrooms: 4,
    });
    expect(body.features).toEqual(['Garden', 'Car Porch', 'Terrace']);
    expect(body.amenities).toEqual(['Gym']);
    expect(body.nearby).toEqual(['Park', 'School']);
  });
});

describe('paste TEXT/HTML toggle', () => {
  it('auto-detects until the user chooses, then never overrides', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/extract/paste') return {property};
      return property;
    });
    renderCreate('/create?mode=paste');
    const box = screen.getByLabelText('Paste the listing text', {selector: 'textarea'});
    fireEvent.change(box, {target: {value: '<div><h1>House</h1></div>'}});
    expect(screen.getByRole('button', {name: 'HTML'}))
      .toHaveAttribute('aria-pressed', 'true');
    // User explicitly chooses TEXT; typing more HTML must not flip it back.
    fireEvent.click(screen.getByRole('button', {name: 'TEXT'}));
    fireEvent.change(box, {target: {value: '<div>more</div>'}});
    expect(screen.getByRole('button', {name: 'TEXT'}))
      .toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText(/You chose TEXT/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Continue'}));
    await waitFor(() => expect(apiMock.mock.calls
      .some(([p]) => p === '/extract/paste')).toBe(true));
    const call = apiMock.mock.calls.find(([p]) => p === '/extract/paste')!;
    expect(JSON.parse(call[1].body).kind).toBe('text');
  });
});

describe('upload tab', () => {
  it('accepts .mht, shows drag state, toasts on multi-file drop, reads first', async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/extract/upload-html') return {property};
      return property;
    });
    renderCreate('/create?mode=upload');
    const input = document.querySelector('input[type="file"]')!;
    expect(input.getAttribute('accept')).toContain('.mht');
    expect(screen.getByText(/\.mht/)).toBeInTheDocument();
    const zone = screen.getByTestId('upload-dropzone');
    fireEvent.dragOver(zone, {dataTransfer: {types: ['Files'], files: []}});
    expect(zone.className).toContain('border-brand-600');
    fireEvent.dragLeave(zone, {relatedTarget: document.body});
    expect(zone.className).not.toContain('border-brand-600');
    const f1 = new File(['<html>one</html>'], 'one.mht', {type: 'text/html'});
    const f2 = new File(['<html>two</html>'], 'two.html', {type: 'text/html'});
    fireEvent.drop(zone, {dataTransfer: {types: ['Files'], files: [f1, f2]}});
    await waitFor(() => expect(apiMock.mock.calls
      .some(([p]) => p === '/extract/upload-html')).toBe(true));
    const uploads = apiMock.mock.calls.filter(([p]) => p === '/extract/upload-html');
    expect(uploads).toHaveLength(1);
    expect((uploads[0][1].body as FormData).get('file')).toBe(f1);
    expect(useStore.getState().toasts.map((x) => x.msg))
      .toContain('Only one file can be read at a time — using the first file only.');
  });

  it('capture-JSON errors are translated, not raw keys', async () => {
    renderCreate('/create?mode=upload');
    const zone = screen.getByTestId('upload-dropzone');
    const bad = new File(['not json'], 'listing-capture.json',
      {type: 'application/json'});
    fireEvent.drop(zone, {dataTransfer: {types: ['Files'], files: [bad]}});
    await waitFor(() => expect(errToastMock).toHaveBeenCalled());
    const err = errToastMock.mock.calls[0][0];
    expect(err.message).toMatch(/not a valid capture file/);
    expect(err.message).not.toBe('captureInvalidJson');
  });

  it('window drop guard stops the browser navigating to a dropped file', () => {
    renderCreate('/create?mode=upload');
    const notPrevented = fireEvent.drop(window,
      {dataTransfer: {types: ['Files'], files: []}});
    expect(notPrevented).toBe(false);
  });
});

describe('share + profile switch on an existing brochure', () => {
  it('PATCH sends profile_id; share renders+polls before downloading', async () => {
    localStorage.setItem('app_create_draft_anon', JSON.stringify({
      property: {id: 'p1'}, step: 6, attested: true,
      profileId: 'prof2', brochureId: 'b1',
    }));
    const order: string[] = [];
    apiMock.mockImplementation(async (path: string, opts: any = {}) => {
      order.push(`${opts.method || 'GET'} ${path}`);
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/properties/p1') return property;
      if (path === '/brochures/b1') return {id: 'b1'};
      if (path === '/brochures/b1/render') return {job_id: 'j1'};
      if (path.startsWith('/brochures/b1/download')) {
        return new Blob(['%PDF'], {type: 'application/pdf'});
      }
      return property;
    });
    const shareMock = vi.fn(async (_arg: any) => {});
    Object.defineProperty(navigator, 'canShare',
      {value: () => true, configurable: true});
    Object.defineProperty(navigator, 'share',
      {value: shareMock, configurable: true});
    renderCreate('/create');
    const shareBtn = await screen.findByRole('button', {name: /Share/});
    fireEvent.click(shareBtn);
    await waitFor(() => expect(shareMock).toHaveBeenCalled());
    const patch = apiMock.mock.calls.find(
      ([p, o]) => p === '/brochures/b1' && o?.method === 'PATCH')!;
    expect(JSON.parse(patch[1].body).profile_id).toBe('prof2');
    expect(pollJobMock).toHaveBeenCalledWith('j1', expect.anything());
    const renderAt = order.indexOf('POST /brochures/b1/render');
    const downloadAt = order.findIndex((x) => x.includes('/download'));
    expect(renderAt).toBeGreaterThan(-1);
    expect(downloadAt).toBeGreaterThan(renderAt);
    const shared = shareMock.mock.calls[0][0];
    expect(shared.files[0].name).toBe('brochure.pdf');
    expect(shared.files[0].type).toBe('application/pdf');
  });
});
