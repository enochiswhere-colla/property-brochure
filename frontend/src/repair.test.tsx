import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {
  normalizeExtraction, failureMeta, parseCapture, captureRequest,
  buildBookmarkletCode, validateCaptureMessage, canGoToStep, draftKeyFor, initialEditColorsFont,
  detectPasteKind, parseImageUploadResult,
} from './lib/repair';
import {ExtractionResultPanel, BookmarkletPanel, CaptureImport} from './components/extraction';
import {AuthImg, fetchAuthImageUrl, needsAuth} from './components/authimg';
import {applyLang, resources} from './lib/i18n';
// @ts-ignore raw source scan: no javascript: href rendered through React
import createSrc from './pages/Create.tsx?raw';
// @ts-ignore
import extractionSrc from './components/extraction.tsx?raw';

beforeEach(() => { applyLang('en'); localStorage.clear(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

const fullProperty = {
  source_url: 'https://example.com/listing/1', completeness: 0.95, conflicts: [],
  warnings: [], images: [{id: 1}, {id: 2}],
  fields: Object.fromEntries(
    ['title', 'category', 'purpose', 'price_amount', 'price_currency', 'city',
     'area_name', 'address', 'area_value', 'area_unit', 'bedrooms', 'bathrooms',
     'kitchens', 'lounges', 'drawing_rooms', 'servant_rooms', 'floors',
     'parking', 'description_clean'].map((k) => [k, {value: 'x', confidence: 0.9}])),
};

describe('extraction metadata normalization (defensive)', () => {
  it('uses backend metadata when present', () => {
    const m = normalizeExtraction({
      property: fullProperty,
      extraction: {site: 'example.com', adapter: 'generic', method: 'url',
        status: 'partial', fields_count: 9, photos_count: 3,
        missing: ['city'], conflicts: [{field: 'price_amount', values: [1, 2]}],
        error_code: '', error_message: ''},
    });
    expect(m).toMatchObject({site: 'example.com', adapter: 'generic', method: 'url',
      status: 'partial', fields_count: 9, photos_count: 3, missing: ['city']});
    expect(m.conflicts).toHaveLength(1);
  });
  it('derives status/counts/missing when metadata is absent', () => {
    const m = normalizeExtraction({property: fullProperty}, 'url');
    expect(m.status).toBe('successful');
    expect(m.site).toBe('example.com');
    expect(m.fields_count).toBe(19);
    expect(m.photos_count).toBe(2);
    expect(m.missing).toEqual([]);
  });
  it('derives partial for missing core fields and manual_review for conflicts', () => {
    const partial = normalizeExtraction({property: {
      source_url: 'https://x.example/a', images: [],
      fields: {title: {value: 'House', confidence: 0.9}}}});
    expect(partial.status).toBe('partial');
    expect(partial.missing).toContain('price_amount');
    const review = normalizeExtraction({property: {...fullProperty,
      conflicts: [{field: 'city', values: ['A', 'B']}]}});
    expect(review.status).toBe('manual_review');
    expect(normalizeExtraction({property: {fields: {}, images: []}}).status).toBe('failed');
  });
  it('classifies failures: restricted / invalid / unsupported / failed', () => {
    expect(failureMeta({code: 'blocked', message: '403'}, 'url', 'https://z.example/a').status)
      .toBe('access_restricted');
    expect(failureMeta({code: 'bad_url', message: 'no'}, 'url').status).toBe('invalid_url');
    expect(failureMeta({code: 'unsupported_site', message: ''}, 'url').status).toBe('unsupported');
    expect(failureMeta(new Error('boom'), 'paste').status).toBe('failed');
  });
});

describe('extraction result screen', () => {
  it.each([
    ['successful', 'Successful'], ['partial', 'Partly successful'],
    ['manual_review', 'Manual review required'], ['access_restricted', 'Access restricted'],
    ['unsupported', 'Unsupported website'], ['invalid_url', 'Invalid link'],
    ['failed', 'Extraction failed'],
  ])('renders status %s with site/method/counts/missing', (status, label) => {
    render(<ExtractionResultPanel meta={{
      site: 'example.com', adapter: 'generic', method: 'url',
      status: status as any, fields_count: 7, photos_count: 2,
      missing: ['bedrooms'], conflicts: [], error_code: '', error_message: '',
      warnings: [],
    }} onAlternative={vi.fn()} />);
    expect(screen.getByText(new RegExp(label))).toBeInTheDocument();
    expect(screen.getByText('example.com')).toBeInTheDocument();
    expect(screen.getByText(/Listing link/)).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText('Bedrooms')).toBeInTheDocument();
  });
  it('failure shows plain why and same-screen alternatives that fire', () => {
    const onAlt = vi.fn();
    render(<ExtractionResultPanel meta={failureMeta(
      {code: 'blocked', message: 'Site blocked automated access'}, 'url',
      'https://blocked.example/x')} onAlternative={onAlt} />);
    expect(screen.getByTestId('restriction-why').textContent)
      .toMatch(/do not bypass/i);
    for (const [name, kind] of [
      [/One-click capture/, 'bookmarklet'],
      [/Paste the listing text/, 'paste'],
      [/saved page/i, 'upload'],
      [/screenshot/i, 'screenshot'],
      [/Enter details by hand/, 'manual'],
    ] as const) {
      fireEvent.click(screen.getByRole('button', {name}));
      expect(onAlt).toHaveBeenCalledWith(kind);
    }
  });
  it.each([
    ['paste_text', 'Pasted text'], ['paste_html', 'Pasted page code (HTML)'],
    ['bookmarklet_capture', 'Browser capture'],
  ])('labels backend method %s in English, not raw', (method, label) => {
    render(<ExtractionResultPanel meta={{
      site: 'example.com', adapter: 'generic', method,
      status: 'partial', fields_count: 3, photos_count: 0,
      missing: [], conflicts: [], error_code: '', error_message: '', warnings: [],
    }} />);
    expect(screen.getByText(new RegExp(label.replace(/[()]/g, '\\$&')))).toBeInTheDocument();
    expect(screen.queryByText(method)).not.toBeInTheDocument();
  });
  it.each([
    ['paste_text', 'چسپاں متن'], ['paste_html', 'چسپاں صفحہ کوڈ'],
    ['bookmarklet_capture', 'براؤزر کیپچر'],
  ])('labels backend method %s in Urdu, not raw', (method, label) => {
    applyLang('ur');
    render(<ExtractionResultPanel meta={{
      site: 'example.com', adapter: 'generic', method,
      status: 'partial', fields_count: 3, photos_count: 0,
      missing: [], conflicts: [], error_code: '', error_message: '', warnings: [],
    }} />);
    expect(screen.getByText(new RegExp(label))).toBeInTheDocument();
    expect(screen.queryByText(method)).not.toBeInTheDocument();
  });
  it('renders in Urdu', () => {
    applyLang('ur');
    render(<ExtractionResultPanel meta={{
      site: 'example.com', adapter: '', method: 'capture', status: 'partial',
      fields_count: 3, photos_count: 1, missing: ['city'], conflicts: [],
      error_code: '', error_message: '', warnings: [],
    }} />);
    expect(screen.getByText(/جزوی کامیاب/)).toBeInTheDocument();
    expect(screen.getByText(/براؤزر کیپچر فائل/)).toBeInTheDocument();
  });
});

describe('bookmarklet code generation', () => {
  const code = buildBookmarkletCode('https://app.example.com');
  const decoded = decodeURIComponent(code.replace(/^javascript:/, ''));
  it('is a one-click bookmarklet: expands, collects, hands to app tab, file only as fallback', () => {
    expect(code.startsWith('javascript:')).toBe(true);
    expect(decoded).toContain('listing-capture.json');
    expect(decoded).toContain('source_url:location.href');
    expect(decoded).toContain('image_urls');
    expect(decoded).toContain('image_data');
    expect(decoded).toContain('captured_at');
    expect(decoded).toContain('read more');
    expect(decoded).toContain('postMessage');
    expect(decoded).toContain('brochure-capture');
    // App-tab handoff is attempted before any file download fallback.
    expect(decoded.indexOf('postMessage')).toBeLessThan(decoded.indexOf('a.click()'));
    expect(decoded).not.toContain('/api/extract/capture');
  });
  it('re-posts until the app tab acks; file fallback only after no ack', () => {
    expect(decoded).toContain('brochure-capture-ack');
    expect(decoded).toContain('capture_id');
    expect(decoded).toContain('acked=true');
    // No false success after the first postMessage.
    expect(decoded).not.toContain('sent=true');
    expect(decoded).toContain('var sent=acked');
    // Ack listener checks the app origin; fallback stays after the loop.
    expect(decoded).toContain('e.origin==="https://app.example.com"');
    expect(decoded.indexOf('brochure-capture-ack'))
      .toBeLessThan(decoded.indexOf('a.click()'));
    // App side: origin-checked listener + ack + dedupe of re-posts.
    expect(createSrc).toContain('validateCaptureMessage(e)');
    expect(createSrc).toContain('brochure-capture-ack');
    expect(createSrc).toContain('captureIdsRef');
  });
  it('validateCaptureMessage requires matching http(s) origins', () => {
    const payload = {source_url: 'https://listing.example.com/p/1', text: 'x'};
    expect(validateCaptureMessage({origin: 'https://listing.example.com',
      data: {type: 'brochure-capture', id: 'c1', payload}}))
      .toEqual({id: 'c1', payload});
    // A page cannot claim a capture from another site.
    expect(validateCaptureMessage({origin: 'https://evil.example.com',
      data: {type: 'brochure-capture', id: 'c1', payload}})).toBeNull();
    expect(validateCaptureMessage({origin: 'null',
      data: {type: 'brochure-capture', payload}})).toBeNull();
    expect(validateCaptureMessage({origin: 'https://listing.example.com',
      data: {type: 'something-else', payload}})).toBeNull();
  });
  it('never stores or sends a token and never touches localStorage', () => {
    expect(decoded.toLowerCase()).not.toContain('token');
    expect(decoded).not.toContain('localStorage');
    expect(decoded).not.toContain('Authorization');
    expect(decoded).not.toContain('prompt(');
  });
  it('panel sets href via ref, not a React javascript: href, and shows copy + guide', () => {
    expect(createSrc).not.toMatch(/href=\{bookmarklet\}/);
    expect(extractionSrc).toMatch(/setAttribute\('href', code\)/);
    expect(extractionSrc).not.toMatch(/href=\{code\}/);
    render(<BookmarkletPanel onImport={vi.fn()} appOrigin="https://app.example.com" />);
    const drag = screen.getByText('Send page to Brochures') as HTMLAnchorElement;
    expect(drag.getAttribute('href')).toContain('javascript:');
    expect(drag.getAttribute('href')).not.toContain('React has blocked');
    expect(screen.getByRole('button', {name: /Copy bookmarklet code/})).toBeInTheDocument();
    expect((screen.getByLabelText(/Bookmarklet code/) as HTMLTextAreaElement).value)
      .toContain('javascript:');
    expect(screen.getAllByText(/bookmarks bar/).length).toBeGreaterThan(0);
    expect(screen.getByText(/never stores your app login/)).toBeInTheDocument();
    expect(screen.getByText(/delete the old/)).toBeInTheDocument();
    expect(screen.getByText(/no banner at all/)).toBeInTheDocument();
  });
  it('shows a banner and opens the app tab synchronously, before any await (popup-blocker fix)', () => {
    // Regression: window.open used to run only after expand/scroll/image
    // fetches, so Edge silently blocked it and nothing visibly happened.
    expect(decoded).toContain('brochure-capture-banner');
    expect(decoded.indexOf('appendChild(banner)')).toBeLessThan(decoded.indexOf('await'));
    expect(decoded.indexOf('window.open')).toBeLessThan(decoded.indexOf('await'));
    expect(decoded).toContain('pop-up blocker');
    expect(decoded).toContain("say(L.popupBlocked,'#7f1d1d')");
    // Image fetches are timed/batched so one hanging photo cannot stall it.
    expect(decoded).toContain('AbortController');
    expect(decoded).toContain('ctl.abort()');
    // Failure is never silent: red alert banner + automatic download +
    // a clickable download link in the banner if that is blocked too.
    expect(decoded).toContain("a.download='listing-capture.json'");
    expect(decoded).toContain('banner.appendChild(a)');
    expect(decoded).toContain("banner.setAttribute('role','alert')");
    expect(decoded).toContain('downloadCapture(L.downloadReady)');
    // Regex escapes survive the template literal (old code emitted a
    // backspace char and plain "s", so Read-More
    // expansion never matched).
    expect(decoded).toContain(String.raw`)\b/i`);
    expect(decoded).toContain(String.raw`/\s+/`);
  });
  it('embeds caller labels (Urdu banner) and panel passes the chosen language', () => {
    const ur = decodeURIComponent(buildBookmarkletCode('https://app.example.com',
      {working: 'کام جاری ہے'}).replace(/^javascript:/, ''));
    expect(ur).toContain('کام جاری ہے');
    applyLang('ur');
    render(<BookmarkletPanel onImport={vi.fn()} appOrigin="https://app.example.com" />);
    const drag = screen.getByText('صفحہ بروشرز کو بھیجیں') as HTMLAnchorElement;
    expect(decodeURIComponent(drag.getAttribute('href') || '')).toContain('کام جاری ہے');
    expect(screen.getByText(/پرانا/)).toBeInTheDocument();
  });
  it('runs in a page: banner at once, popup blocked -> red banner + download link', async () => {
    document.body.innerHTML = '<h1>House</h1><p>5 marla</p>';
    const openMock = vi.fn(() => null);
    vi.stubGlobal('open', openMock);
    (window as any).scrollTo = vi.fn();
    (URL as any).createObjectURL = vi.fn(() => 'blob:capture');
    (URL as any).revokeObjectURL = vi.fn();
    new Function(decoded)();
    // Synchronous feedback, before any collection finishes.
    const banner = document.getElementById('brochure-capture-banner');
    expect(banner).not.toBeNull();
    expect(banner?.textContent).toContain('pop-up blocker');
    expect(openMock).toHaveBeenCalledWith(
      'https://app.example.com/create?mode=bookmarklet', 'brochureCapture');
    const link = await waitFor(() => {
      const a = banner?.querySelector('a[download="listing-capture.json"]');
      expect(a).not.toBeNull(); return a as HTMLAnchorElement;
    }, {timeout: 8000});
    expect(link.textContent).toContain('Download listing-capture.json');
    expect(banner?.getAttribute('role')).toBe('alert');
    expect(banner?.textContent).toContain('did not confirm receipt');
    document.body.innerHTML = '';
    vi.unstubAllGlobals();
  }, 15000);
  it('runs in a page: app ack -> sent banner, no file download', async () => {
    document.body.innerHTML = '<h1>House</h1><p>5 marla</p>';
    const appWin: any = {closed: false, focus: vi.fn(),
      postMessage: (msg: any) => window.dispatchEvent(new MessageEvent('message', {
        data: {type: 'brochure-capture-ack', id: msg.id},
        origin: 'https://app.example.com'}))};
    vi.stubGlobal('open', vi.fn(() => appWin));
    (window as any).scrollTo = vi.fn();
    new Function(decoded)();
    const banner = document.getElementById('brochure-capture-banner');
    expect(banner?.textContent).toContain('app tab opened');
    await waitFor(() => expect(banner?.textContent)
      .toContain('Listing sent to the app'), {timeout: 5000});
    expect(banner?.querySelector('a[download]')).toBeNull();
    document.body.innerHTML = '';
    vi.unstubAllGlobals();
  }, 15000);
});

describe('capture import', () => {
  const capture = {
    source_url: 'https://example.com/l/1', title: 'Nice house',
    text: '5 marla house', html: '<html><body>5 marla</body></html>',
    image_urls: ['https://example.com/a.jpg', 'not-a-url'],
    captured_at: '2026-12-18T00:00:00Z',
  };
  it('parses and validates capture JSON', () => {
    const c = parseCapture(JSON.stringify(capture));
    expect(c.image_urls).toEqual(['https://example.com/a.jpg']);
    expect(captureRequest(c)).toMatchObject({source_url: capture.source_url, title: 'Nice house'});
    expect(() => parseCapture('not json')).toThrow('captureInvalidJson');
    expect(() => parseCapture('{"title":"x"}')).toThrow('captureEmpty');
    expect(parseCapture({url: 'https://e.example', text: 'hi'}).source_url)
      .toBe('https://e.example');
  });
  it('paste -> editable preview -> import', async () => {
    const onImport = vi.fn();
    render(<CaptureImport onImport={onImport} />);
    fireEvent.change(screen.getByLabelText(/paste capture file contents/i),
      {target: {value: JSON.stringify(capture)}});
    fireEvent.click(screen.getByRole('button', {name: /Capture preview/}));
    const title = await screen.findByDisplayValue('Nice house');
    fireEvent.change(title, {target: {value: 'Edited house'}});
    fireEvent.click(screen.getByRole('button', {name: /Import capture/}));
    expect(onImport).toHaveBeenCalledWith(expect.objectContaining({title: 'Edited house'}));
  });
  it('shows a friendly error for a bad capture', () => {
    render(<CaptureImport onImport={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/paste capture file contents/i),
      {target: {value: '{"nope":1}'}});
    fireEvent.click(screen.getByRole('button', {name: /Capture preview/}));
    expect(screen.getByRole('alert')).toHaveTextContent(/no listing text/);
  });
});

describe('authenticated image previews', () => {
  it('only /api URLs need auth; blob fetch goes through the API client', async () => {
    expect(needsAuth('/api/images/1/thumb')).toBe(true);
    expect(needsAuth('https://example.com/a.jpg')).toBe(false);
    expect(needsAuth('blob:http://localhost/x')).toBe(false);
    const fetcher = vi.fn(async () => new Blob(['x'], {type: 'image/png'}));
    (URL as any).createObjectURL = vi.fn(() => 'blob:mock-1');
    await expect(fetchAuthImageUrl('/api/images/9/thumb', fetcher)).resolves.toBe('blob:mock-1');
    expect(fetcher).toHaveBeenCalledWith('/images/9/thumb');
    await expect(fetchAuthImageUrl('https://example.com/a.jpg', fetcher))
      .resolves.toBe('https://example.com/a.jpg');
  });
  it('AuthImg renders the blob URL, sending the Authorization header', async () => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:mock-2');
    localStorage.setItem('app_token', 'test-token');
    const {setToken} = await import('./lib/api');
    setToken('test-token');
    const fetchMock = vi.fn(async () => new Response(new Blob(['x'], {type: 'image/png'}),
      {status: 200, headers: {'Content-Type': 'image/png'}}));
    vi.stubGlobal('fetch', fetchMock);
    const {container} = render(<AuthImg src="/api/profiles/1/logo-file" alt="Logo" />);
    // Generous waitFor: the blob fetch + re-render is async, and under
    // parallel-suite load it can exceed waitFor's 1s default even
    // though nothing is wrong (isolated, this resolves in ~ms).
    await waitFor(() => expect(container.querySelector('img')?.getAttribute('src'))
      .toBe('blob:mock-2'), {timeout: 10000});
    const headers = new Headers((fetchMock.mock.calls[0] as any)[1].headers);
    expect(headers.get('Authorization')).toBe('Bearer test-token');
    setToken('');
    vi.unstubAllGlobals();
  });
});

describe('attestation gate, drafts, edit init, paste/upload helpers', () => {
  it('4-step stepper cannot jump past Check details without attestation', () => {
    expect(canGoToStep(0, false, false)).toBe(true);
    expect(canGoToStep(1, true, false)).toBe(true);
    expect(canGoToStep(2, true, false)).toBe(false);
    expect(canGoToStep(3, true, false)).toBe(false);
    expect(canGoToStep(3, true, true)).toBe(true);
    expect(canGoToStep(3, false, true)).toBe(false);
    expect(canGoToStep(4, true, true)).toBe(false);
  });
  it('draft key is user-scoped', () => {
    expect(draftKeyFor({id: 1})).not.toBe(draftKeyFor({id: 2}));
    expect(draftKeyFor({email: 'a@b.example'})).toContain('a_b_example');
  });
  it('edit colours/font initialise from template first so designs keep their identity', () => {
    const tpl = {colors: {primary: '#111111', secondary: '#222222', accent: '#333333'}, font: 'Poppins'};
    expect(initialEditColorsFont(tpl, null).colors.primary).toBe('#111111');
    expect(initialEditColorsFont(tpl, null).font).toBe('Poppins');
    const prof = {colors: {primary: '#aa0000'}, font: 'Inter'};
    expect(initialEditColorsFont(tpl, prof).colors.primary).toBe('#111111');
    expect(initialEditColorsFont(tpl, prof).colors.secondary).toBe('#222222');
  });
  it('paste kind auto-detects HTML vs text', () => {
    expect(detectPasteKind('<html><body><h1>House</h1></body></html>')).toBe('html');
    expect(detectPasteKind('5 marla house for sale')).toBe('text');
  });
  it('per-file upload errors are surfaced, not swallowed', () => {
    const r = parseImageUploadResult({images: [{id: 1}],
      errors: [{filename: 'a.gif', error: 'Unsupported type'}, 'b.jpg: too large']});
    expect(r.images).toHaveLength(1);
    expect(r.errors).toEqual(['a.gif: Unsupported type', 'b.jpg: too large']);
  });
  it('EN/Urdu repair strings have full key parity', () => {
    const en = Object.keys(resources.en.translation);
    const ur = Object.keys(resources.ur.translation);
    expect(en.filter((k) => !ur.includes(k))).toEqual([]);
    expect(ur.filter((k) => !en.includes(k))).toEqual([]);
  });
});
