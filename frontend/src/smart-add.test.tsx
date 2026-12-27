import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {
  blockedSiteForLink, classifySmartInput, classifySmartFile,
  extractImageLinksFromHtml, readRichClipboard, conflictChoices,
  photoFailureReasonKey,
} from './lib/repair';
import {SmartAddBox} from './components/smartadd';
import {PropertyLinkBox} from './components/setup';
import {ImportSummary} from './components/extraction';
import {FieldCards} from './components/fields';
import {applyLang, resources} from './lib/i18n';
import {useStore} from './lib/store';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  pollJob: vi.fn(async () => ({status: 'done', property_id: 'p1'})),
}));

import {CreatePage} from './pages/Create';

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset();
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

// --- B: instant blocked-link detection (pure) -------------------------------

describe('blockedSiteForLink', () => {
  it('matches the four policy-blocked sites and their subdomains', () => {
    expect(blockedSiteForLink('https://www.zameen.com/Property/x-1.html')?.label).toBe('Zameen');
    expect(blockedSiteForLink('https://media.zameen.com/a.jpg')?.label).toBe('Zameen');
    expect(blockedSiteForLink('www.graana.com/property/1')?.label).toBe('Graana');
    expect(blockedSiteForLink('https://www.olx.com.pk/item/1')?.label).toBe('OLX');
    expect(blockedSiteForLink('https://olx.com/item/1')?.label).toBe('OLX');
    expect(blockedSiteForLink('propertyonline.pk/listing/1')?.label).toBe('PropertyOnline');
  });
  it('never matches lookalike hosts or ordinary sites', () => {
    expect(blockedSiteForLink('https://notzameen.com/x')).toBeNull();
    expect(blockedSiteForLink('https://zameen.com.evil.example/x')).toBeNull();
    expect(blockedSiteForLink('https://www.ilaan.com/x')).toBeNull();
    expect(blockedSiteForLink('https://example.com/house')).toBeNull();
    expect(blockedSiteForLink('')).toBeNull();
    expect(blockedSiteForLink('just some words')).toBeNull();
  });
});

describe('classifySmartInput', () => {
  it('routes a lone link, and flags a blocked link at once', () => {
    expect(classifySmartInput('https://example.com/house/1'))
      .toMatchObject({kind: 'link', url: 'https://example.com/house/1'});
    expect(classifySmartInput('www.zameen.com/Property/x.html'))
      .toMatchObject({kind: 'blocked-link', site: 'Zameen'});
    expect(classifySmartInput('Check this https://www.olx.com.pk/item/9 please'))
      .toMatchObject({kind: 'blocked-link', site: 'OLX'});
  });
  it('keeps listing text as text, even with a blocked link inside it', () => {
    const text = '5 Marla house for sale in DHA Lahore\n'
      + 'Price 2.5 crore, 4 bedrooms, 3 bathrooms\n'
      + 'Full details: https://www.zameen.com/Property/x.html\nCall 0300-1234567';
    expect(classifySmartInput(text).kind).toBe('text');
    expect(classifySmartInput('2.5 crore only').kind).toBe('text');
    expect(classifySmartInput('Beautiful house, price 85 lakh').kind).toBe('text');
  });
  it('detects HTML with photo links and capture JSON', () => {
    const html = '<html><body><h1>House</h1>'
      + '<img src="https://cdn.example.com/1.jpg">'
      + '<img data-src="https://cdn.example.com/2.jpg"></body></html>';
    const d = classifySmartInput(html);
    expect(d.kind).toBe('html');
    expect(d.imageLinks).toEqual([
      'https://cdn.example.com/1.jpg', 'https://cdn.example.com/2.jpg']);
    expect(classifySmartInput(JSON.stringify({
      source_url: 'https://x.example/1', title: 'H', text: 'house',
      image_urls: []})).kind).toBe('capture-json');
    expect(classifySmartInput('   ').kind).toBe('empty');
  });
});

describe('classifySmartFile', () => {
  it('routes saved pages, capture JSON, images; rejects the rest', () => {
    expect(classifySmartFile({name: 'page.html', type: 'text/html'})).toBe('saved-page');
    expect(classifySmartFile({name: 'page.mhtml', type: ''})).toBe('saved-page');
    expect(classifySmartFile({name: 'page.mht', type: 'multipart/related'})).toBe('saved-page');
    expect(classifySmartFile({name: 'listing-capture.json', type: 'application/json'})).toBe('capture-json');
    expect(classifySmartFile({name: 'shot.png', type: 'image/png'})).toBe('image');
    expect(classifySmartFile({name: 'notes.txt', type: 'text/plain'})).toBe('unknown');
    expect(classifySmartFile({name: 'setup.exe', type: ''})).toBe('unknown');
  });
});

describe('extractImageLinksFromHtml', () => {
  it('collects og:image, src, data-src and largest srcset, de-duplicated', () => {
    const html = '<meta property="og:image" content="https://cdn.example.com/main.jpg">'
      + '<img src="https://cdn.example.com/main.jpg">'
      + '<img srcset="https://cdn.example.com/s.jpg 400w, https://cdn.example.com/l.jpg 1200w">'
      + '<img data-src="/photos/3.jpg">';
    expect(extractImageLinksFromHtml(html, 'https://site.example/listing/1'))
      .toEqual(['https://cdn.example.com/main.jpg',
        'https://cdn.example.com/l.jpg',
        'https://site.example/photos/3.jpg']);
  });
  it('resolves relative links against canonical when present', () => {
    const html = '<link rel="canonical" href="https://www.zameen.com/Property/x.html">'
      + '<img src="/images/1.jpg">';
    expect(extractImageLinksFromHtml(html))
      .toEqual(['https://www.zameen.com/images/1.jpg']);
  });
});

// --- Rich clipboard ----------------------------------------------------------

describe('readRichClipboard', () => {
  it('prefers text/html so photo links survive', async () => {
    Object.assign(navigator, {clipboard: {read: vi.fn(async () => [{
      types: ['text/html', 'text/plain'],
      getType: async (type: string) => new Blob(
        [type === 'text/html'
          ? '<div><img src="https://cdn.example.com/1.jpg">House</div>'
          : 'House'], {type}),
    }])}});
    const rich = await readRichClipboard();
    expect(rich.html).toContain('cdn.example.com/1.jpg');
    expect(rich.text).toBe('House');
  });
  it('falls back to readText, and reports denial/empty honestly', async () => {
    Object.assign(navigator, {clipboard: {
      readText: vi.fn(async () => 'https://example.com/1')}});
    await expect(readRichClipboard())
      .resolves.toMatchObject({text: 'https://example.com/1'});
    Object.assign(navigator, {clipboard: {
      read: vi.fn(async () => { throw new Error('denied'); })}});
    await expect(readRichClipboard()).rejects.toThrow('clipboardDenied');
    Object.assign(navigator, {clipboard: {readText: vi.fn(async () => '  ')}});
    await expect(readRichClipboard()).rejects.toThrow('clipboardEmpty');
  });
});

// --- Smart box UI ------------------------------------------------------------

function renderSmart() {
  const onRoute = vi.fn(); const onFiles = vi.fn();
  const onAlternative = vi.fn(); const onBlockedLink = vi.fn();
  render(<SmartAddBox onRoute={onRoute} onFiles={onFiles}
    onAlternative={onAlternative} onBlockedLink={onBlockedLink} />);
  const box = screen.getByLabelText('Add a property') as HTMLTextAreaElement;
  return {onRoute, onFiles, onAlternative, onBlockedLink, box};
}

describe('SmartAddBox', () => {
  it('searches first, then shows the blocked notice for each blocked site', async () => {
    apiMock.mockRejectedValue(Object.assign(
      new Error('This site blocks direct reading'),
      {code: 'access_restricted'}));
    const {box, onRoute, onAlternative, onBlockedLink} = renderSmart();
    for (const [link, site] of [
      ['https://www.zameen.com/Property/x.html', 'Zameen'],
      ['https://www.graana.com/property/1', 'Graana'],
      ['https://www.olx.com.pk/item/1', 'OLX'],
      ['https://propertyonline.pk/listing/1', 'PropertyOnline'],
    ]) {
      fireEvent.change(box, {target: {value: link}});
      // No refusal before searching; Read is pressable.
      expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
      const read = screen.getByRole('button', {name: 'Read this'});
      expect(read).not.toBeDisabled();
      fireEvent.click(read);
      const searching = await screen.findByTestId('searching-link-notice');
      expect(searching.textContent).toContain('Searching');
      expect(searching.textContent).toContain(site);
      expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
      const notice = await screen.findByTestId('blocked-link-notice',
        {}, {timeout: 4000});
      expect(notice.textContent).toContain(`${site} blocks direct reading`);
      expect(notice.textContent).toContain('We searched and checked');
    }
    expect(onRoute).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', {name: /Send the open page/}));
    expect(onAlternative).toHaveBeenCalledWith('bookmarklet');
    expect(onBlockedLink).toHaveBeenCalledWith('https://propertyonline.pk/listing/1');
    fireEvent.click(screen.getByRole('button', {name: /Paste the listing text/}));
    expect(onAlternative).toHaveBeenCalledWith('paste');
    fireEvent.click(screen.getByRole('button', {name: /Upload the saved page/}));
    expect(onAlternative).toHaveBeenCalledWith('upload');
    fireEvent.click(screen.getByRole('button', {name: /Use a screenshot/}));
    expect(onAlternative).toHaveBeenCalledWith('screenshot');
  });

  it('routes a normal link, listing text and HTML correctly', () => {
    const {box, onRoute} = renderSmart();
    fireEvent.change(box, {target: {value: 'https://example.com/house/1'}});
    expect(screen.getByText(/Looks like a property link/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(onRoute).toHaveBeenCalledWith(
      {kind: 'link', url: 'https://example.com/house/1'});

    fireEvent.change(box, {target: {value: '5 marla house, 2.5 crore, DHA'}});
    expect(screen.getByText(/Looks like listing text/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(onRoute).toHaveBeenCalledWith(
      {kind: 'text', content: '5 marla house, 2.5 crore, DHA'});

    const html = '<div><h1>House</h1><img src="https://cdn.example.com/1.jpg"></div>';
    fireEvent.change(box, {target: {value: html}});
    expect(screen.getByText(/web page \(HTML\) with 1 photo link/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(onRoute).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'html', imageLinks: ['https://cdn.example.com/1.jpg']}));
  });

  it('rich paste event keeps HTML + photo links; image paste routes to files', () => {
    const {box, onFiles} = renderSmart();
    const html = '<div>House<img src="https://cdn.example.com/9.jpg"></div>';
    fireEvent.paste(box, {clipboardData: {
      files: [], getData: (type: string) => type === 'text/html' ? html : 'House'}});
    expect(box.value).toBe(html);
    expect(screen.getByText(/Pasted with photos: 1 photo link/)).toBeInTheDocument();

    const img = new File(['x'], 'shot.png', {type: 'image/png'});
    fireEvent.paste(box, {clipboardData: {files: [img], getData: () => ''}});
    expect(onFiles).toHaveBeenCalledWith([img]);
  });

  it('Paste button reads rich clipboard; denial gives honest Ctrl+V guidance', async () => {
    const {box} = renderSmart();
    Object.assign(navigator, {clipboard: {read: vi.fn(async () => [{
      types: ['text/html'],
      getType: async () => new Blob(
        ['<div>House<img src="https://cdn.example.com/2.jpg"></div>'],
        {type: 'text/html'}),
    }])}});
    fireEvent.click(screen.getByRole('button', {name: /^Paste$/}));
    await waitFor(() => expect(box.value).toContain('cdn.example.com/2.jpg'));
    expect(screen.getByText(/Pasted with photos/)).toBeInTheDocument();

    Object.assign(navigator, {clipboard: {
      read: vi.fn(async () => { throw new Error('denied'); })}});
    fireEvent.click(screen.getByRole('button', {name: /^Paste$/}));
    expect(await screen.findByText(/did not allow the Paste button/))
      .toBeInTheDocument();
    expect(screen.getByText(/Ctrl\+V/)).toBeInTheDocument();
  });

  it('dropped files route by type; unknown files are explained', () => {
    const {box, onFiles} = renderSmart();
    const dropZone = box.closest('div')!;
    const page = new File(['<html></html>'], 'listing.mhtml', {type: ''});
    fireEvent.drop(dropZone, {dataTransfer: {files: [page]}});
    expect(onFiles).toHaveBeenCalledWith([page]);
    const shot = new File(['x'], 'shot.jpg', {type: 'image/jpeg'});
    fireEvent.drop(dropZone, {dataTransfer: {files: [shot]}});
    expect(onFiles).toHaveBeenCalledWith([shot]);
    const bad = new File(['x'], 'notes.txt', {type: 'text/plain'});
    fireEvent.drop(dropZone, {dataTransfer: {files: [bad]}});
    expect(screen.getByText(/cannot be read here/)).toBeInTheDocument();
  });

  it('searching then blocked notice, in Urdu when Urdu is selected', async () => {
    apiMock.mockRejectedValue(Object.assign(
      new Error('This site blocks direct reading'),
      {code: 'access_restricted'}));
    applyLang('ur');
    useStore.setState({lang: 'ur'});
    render(<SmartAddBox onRoute={vi.fn()} onFiles={vi.fn()}
      onAlternative={vi.fn()} />);
    const box = screen.getByLabelText('پراپرٹی شامل کریں');
    fireEvent.change(box, {target: {value: 'https://www.zameen.com/Property/x.html'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'یہ پڑھیں'}));
    expect((await screen.findByTestId('searching-link-notice')).textContent)
      .toContain('تلاش');
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    expect(notice.textContent).toContain('براہ راست پڑھنے نہیں دیتا');
    expect(screen.getByRole('button', {name: /کھلا صفحہ بھیجیں/})).toBeInTheDocument();
  });
});

describe('PropertyLinkBox blocked link', () => {
  it('Start searches first, then blocked notice, one-tap jumps work', async () => {
    apiMock.mockRejectedValue(Object.assign(
      new Error('This site blocks direct reading'),
      {code: 'access_restricted'}));
    const onStart = vi.fn(); const onAlternative = vi.fn();
    render(<PropertyLinkBox onStart={onStart} onAlternative={onAlternative} />);
    const input = screen.getByLabelText(/Paste property link/);
    fireEvent.change(input, {target: {value: 'https://www.graana.com/property/1'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    expect(screen.queryByText(/Link looks good/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', {name: /Start/})).not.toBeDisabled();
    fireEvent.keyDown(input, {key: 'Enter'});
    const searching = await screen.findByTestId('searching-link-notice');
    expect(searching.textContent).toContain('Searching');
    expect(searching.textContent).toContain('Graana');
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    expect(notice.textContent).toContain('Graana blocks direct reading');
    expect(onStart).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', {name: /Send the open page/}));
    expect(onAlternative).toHaveBeenCalledWith('bookmarklet');
  });
});

// --- Import summary ----------------------------------------------------------

describe('ImportSummary', () => {
  const property = {
    fields: {
      title: {value: 'Corner House', confidence: 0.95, source: 'capture'},
      city: {value: 'Lahore', confidence: 0.9, source: 'capture'},
      price_amount: {value: '42500000', confidence: 0.4, source: 'capture'},
      bedrooms: {value: '5', confidence: 0.92, source: 'capture'},
    },
    images: [{id: 1}, {id: 2}, {id: 3}],
    warnings: ['Some values conflict between sources — please verify.'],
  };
  const meta: any = {
    site: 'zameen.com', adapter: 'zameen', method: 'capture',
    status: 'manual_review', fields_count: 4, photos_count: 3,
    missing: ['bathrooms', 'area_value'],
    conflicts: [{field: 'bedrooms', values: ['5', '4']}],
    error_code: '', error_message: '',
    warnings: ['The capture could not collect 2 photo(s) from the page.'],
    photo_failures: [
      {url: 'https://cdn.example.com/a.jpg', reason: 'canvas_blocked'},
      {url: 'https://cdn.example.com/b.jpg', reason: 'too_large'},
    ],
  };

  it('shows found/missing/photos saved+failed with plain reasons, one fix each', () => {
    const onFix = vi.fn();
    render(<ImportSummary meta={meta} property={property} onFix={onFix} />);
    const summary = screen.getByTestId('import-summary');
    expect(summary.textContent).toContain('4 details found');
    expect(summary.textContent).toContain('2 details missing');
    expect(summary.textContent).toContain('3 photos saved');
    expect(summary.textContent).toContain('2 photos could not be brought in');
    expect(summary.textContent).toContain('the browser would not copy them');
    expect(summary.textContent).toContain('they were too large');
    expect(summary.textContent).not.toContain('canvas_blocked');
    // Duplicate generic warnings are grouped away, not repeated.
    expect(summary.textContent).not.toContain('could not collect 2 photo');
    expect(summary.textContent).not.toContain('values conflict between sources');
    fireEvent.click(screen.getByRole('button', {name: 'Fill in missing details'}));
    fireEvent.click(screen.getByRole('button', {name: 'Choose the correct values'}));
    fireEvent.click(screen.getByRole('button', {name: 'Check these details'}));
    fireEvent.click(screen.getByRole('button', {name: 'Add photos'}));
    expect(onFix.mock.calls.map((c) => c[0]))
      .toEqual(['missing', 'conflicts', 'check', 'photos']);
  });

  it('merges capture photo_failures, de-duplicated by URL', () => {
    render(<ImportSummary meta={{...meta, conflicts: [], missing: [],
      warnings: []}} property={{...property, warnings: []}}
      photoFailures={[
        {url: 'https://cdn.example.com/a.jpg', reason: 'canvas_blocked'},
        {url: 'https://cdn.example.com/c.jpg', reason: 'fetch_failed'},
      ]} />);
    expect(screen.getByTestId('import-summary').textContent)
      .toContain('3 photos could not be brought in');
  });

  it('says all-good with no problem groups when complete', () => {
    render(<ImportSummary
      meta={{...meta, missing: [], conflicts: [], warnings: [],
        photo_failures: [], fields_count: 4}}
      property={{fields: {title: {value: 'H', confidence: 1}},
        images: [{id: 1}], warnings: []}} />);
    expect(screen.getByText(/Everything looks complete/)).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Add photos'})).toBeNull();
  });

  it('photoFailureReasonKey buckets raw codes', () => {
    expect(photoFailureReasonKey('canvas_blocked')).toBe('photoReasonCanvas');
    expect(photoFailureReasonKey('http_404')).toBe('photoReasonHttp');
    expect(photoFailureReasonKey('timeout')).toBe('photoReasonTimeout');
    expect(photoFailureReasonKey('something_new')).toBe('photoReasonOther');
  });
});

// --- One-tap conflict pick ---------------------------------------------------

describe('conflict one-tap pick', () => {
  const property = {
    fields: {
      title: {value: 'Corner House', confidence: 0.95, source: 'capture'},
      bedrooms: {value: '5', confidence: 0.92, source: 'structured data'},
    },
    images: [],
  };

  it('shows both values with source labels; tapping one patches verified', () => {
    const onPatch = vi.fn();
    render(<FieldCards property={property} lang="en" onPatch={onPatch}
      conflicts={[{field: 'bedrooms', values: [
        {value: '5', source: 'structured data'},
        {value: '4', source: 'details table'}]}]} />);
    const pick = document.querySelector('[data-conflict-pick="bedrooms"]')!;
    expect(pick.textContent).toContain('tap the correct one');
    expect(pick.textContent).toContain('structured data');
    expect(pick.textContent).toContain('details table');
    fireEvent.click(screen.getByRole('button', {name: 'Use this: 4'}));
    expect(onPatch).toHaveBeenCalledWith('bedrooms',
      {value: '4', verified_by_user: true});
    // Other value dismissed at once.
    expect(document.querySelector('[data-conflict-pick="bedrooms"]')).toBeNull();
    expect(screen.queryByText(/Also found/)).toBeNull();
  });

  it('plain string values get honest source labels', () => {
    expect(conflictChoices(
      {value: '5', source: 'capture'},
      {field: 'bedrooms', values: ['5', '4']}))
      .toEqual([
        {value: '5', source: 'capture', current: true},
        {value: '4', source: '', current: false}]);
    render(<FieldCards property={property} lang="en" onPatch={vi.fn()}
      conflicts={[{field: 'bedrooms', values: ['5', '4']}]} />);
    const pick = document.querySelector('[data-conflict-pick="bedrooms"]')!;
    expect(pick.textContent).toContain('also found on the page');
  });
});

// --- Create page integration -------------------------------------------------

describe('Create page smart box integration', () => {
  const property = {
    id: 'p1', source_url: '', images: [], warnings: [], conflicts: [],
    features: [], amenities: [], nearby: [],
    fields: {title: {value: 'Nice House', confidence: 1, source: 'manual'}},
  };
  function renderCreate() {
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/profiles' || path === '/templates') return [];
      if (path === '/extract/paste') return {property};
      if (path === '/extract/url') {
        throw Object.assign(new Error('This site blocks direct reading'),
          {code: 'access_restricted'});
      }
      return property;
    });
    const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
    return render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/create']}><CreatePage /></MemoryRouter>
      </QueryClientProvider>);
  }

  it('blocked link: searching first, then notice; paste-text jump returns to the smart box', async () => {
    renderCreate();
    const box = screen.getByLabelText('Add a property') as HTMLTextAreaElement;
    fireEvent.change(box,
      {target: {value: 'https://www.zameen.com/Property/x-1.html'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    expect(await screen.findByTestId('searching-link-notice'))
      .toBeInTheDocument();
    expect(apiMock.mock.calls.some(([p]) => p === '/extract/url')).toBe(true);
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    fireEvent.click([...notice.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Paste the listing text'))!);
    // No duplicate paste box underneath: the same smart box is focused
    // with the blocked link selected, ready to paste the text over it.
    // The blocked link stays recorded as the source for the paste route.
    await waitFor(() => expect(document.activeElement).toBe(box));
    expect(box.selectionEnd).toBe(box.value.length);
    expect(document.querySelectorAll('textarea')).toHaveLength(1);
  });

  it('listing text in the smart box routes to paste extraction', async () => {
    renderCreate();
    const box = screen.getByLabelText('Add a property');
    fireEvent.change(box,
      {target: {value: '5 marla house for sale in DHA, price 2.5 crore'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    await waitFor(() => expect(apiMock.mock.calls
      .some(([p]) => p === '/extract/paste')).toBe(true));
    const call = apiMock.mock.calls.find(([p]) => p === '/extract/paste');
    expect(JSON.parse(call![1].body)).toMatchObject({kind: 'text'});
    // Step 2 import summary is on top after import.
    expect(await screen.findByTestId('import-summary')).toBeInTheDocument();
  });
});

// --- i18n completeness -------------------------------------------------------

describe('smart i18n keys', () => {
  it('every new key exists in English and Urdu', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    for (const k of ['blockedLinkTitle', 'blockedLinkBody', 'searchingLinkTitle',
      'searchingLinkBody', 'searchingBtn', 'searchingLinkFailed',
      'blockedUseSendOpen',
      'blockedUsePasteText', 'blockedUseUpload', 'blockedUseScreenshot',
      'smartTitle', 'smartHelp', 'smartPlaceholder', 'smartDetectedLink',
      'smartDetectedText', 'smartDetectedHtml', 'smartDetectedCapture',
      'smartDropHere', 'smartContinue', 'smartChooseFile', 'smartUnknownFile',
      'smartImageRouted', 'smartRichPaste', 'smartRichNoPhotos',
      'smartClipboardDenied', 'smartClipboardEmpty', 'otherWaysTitle',
      'importSummaryTitle', 'importDetailsFound', 'importMissing',
      'importPhotosSaved', 'importPhotosFailed', 'importAllGood',
      'importProblemMissing', 'importFixMissing', 'importProblemConflicts',
      'importFixConflicts', 'importProblemCheck', 'importFixCheck',
      'importProblemPhotos', 'importFixPhotos', 'importProblemWarnings',
      'importFixWarnings', 'photoReasonCanvas', 'photoReasonFetch',
      'photoReasonTooLarge', 'photoReasonTimeout', 'photoReasonHttp',
      'photoReasonOther', 'conflictPickTitle', 'conflictFromSaved',
      'conflictFromPage', 'conflictUseThis', 'conflictPicked']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k], k).not.toBe(en[k]);
    }
  });
});
