import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
import {
  buildBookmarkletCode, parseCapture, captureRequest,
  handleCaptureMessage, queueCapture, peekQueuedCapture, takeQueuedCapture,
  clearQueuedCapture, rememberReturnPath, peekReturnPath, takeReturnPath,
  safeReturnPath, CAPTURE_SESSION_MAX_CHARS,
} from './lib/repair';
import {FieldCards} from './components/fields';
import {applyLang} from './lib/i18n';
import {useStore} from './lib/store';
// @ts-ignore raw source scan: receiver must sit before splash/auth routing
import appSrc from './App.tsx?raw';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => '',
  setToken: vi.fn(),
  getServerUrl: () => '',
  setServerUrl: vi.fn(),
  pollJob: vi.fn(async () => ({status: 'done'})),
}));

import App from './App';

const payload = {
  source_url: 'https://listing.example.com/p/1', title: 'Corner House',
  text: '5 marla corner house', image_urls: ['https://listing.example.com/a.jpg'],
  image_data: ['data:image/jpeg;base64,AA=='], photo_failures: [],
  captured_at: '2026-12-26T00:00:00Z',
};

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  clearQueuedCapture();
  apiMock.mockReset();
  useStore.setState({user: null, org: null, lang: 'en', online: true, toasts: []});
  window.matchMedia = window.matchMedia || ((q: string) => ({
    matches: false, media: q, addEventListener: vi.fn(),
    removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }) as any);
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); vi.unstubAllGlobals(); document.body.innerHTML = ''; });

describe('capture receiver queue (signed-out bookmarklet tab)', () => {
  it('acks immediately, queues, remembers return path and navigates to Create', () => {
    const source = {postMessage: vi.fn()};
    const navigate = vi.fn();
    const entry = handleCaptureMessage(
      {origin: 'https://listing.example.com', source,
       data: {type: 'brochure-capture', id: 'cap-1', payload}},
      {navigate});
    expect(source.postMessage).toHaveBeenCalledWith(
      {type: 'brochure-capture-ack', id: 'cap-1'}, 'https://listing.example.com');
    expect(entry?.stored).toBe('session');
    expect(peekQueuedCapture()?.id).toBe('cap-1');
    expect(peekReturnPath()).toBe('/create?mode=bookmarklet');
    expect(navigate).toHaveBeenCalledWith('/create?mode=bookmarklet');
    // Re-post of the same capture: ack again, still one queued copy.
    handleCaptureMessage(
      {origin: 'https://listing.example.com', source,
       data: {type: 'brochure-capture', id: 'cap-1', payload}},
      {navigate});
    expect(source.postMessage).toHaveBeenCalledTimes(2);
    expect(takeQueuedCapture()?.id).toBe('cap-1');
    expect(takeQueuedCapture()).toBeNull(); // imported exactly once
  });

  it('never acks an invalid or empty capture (bookmarklet keeps its file fallback)', () => {
    const source = {postMessage: vi.fn()};
    const navigate = vi.fn();
    // Origin does not match the claimed source site.
    expect(handleCaptureMessage(
      {origin: 'https://evil.example.com', source,
       data: {type: 'brochure-capture', id: 'x', payload}}, {navigate})).toBeNull();
    // Empty payload is not a capture worth acking.
    expect(handleCaptureMessage(
      {origin: 'https://listing.example.com', source,
       data: {type: 'brochure-capture', id: 'y',
              payload: {source_url: 'https://listing.example.com/p/1'}}},
      {navigate})).toBeNull();
    expect(source.postMessage).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(peekQueuedCapture()).toBeNull();
  });

  it('keeps an oversized capture in memory instead of losing it to storage quota', () => {
    const big = {...payload, text: 'x'.repeat(CAPTURE_SESSION_MAX_CHARS + 100)};
    const entry = queueCapture('cap-big', big);
    expect(entry.stored).toBe('memory');
    expect(sessionStorage.getItem('app_capture_queue_v1')).toBeNull();
    expect(peekQueuedCapture()?.id).toBe('cap-big');
    expect(takeQueuedCapture()?.id).toBe('cap-big');
    expect(peekQueuedCapture()).toBeNull();
  });

  it('falls back to memory when sessionStorage refuses the write', () => {
    const refusing = {
      getItem: () => null,
      setItem: () => { throw new Error('QuotaExceededError'); },
      removeItem: vi.fn(),
    };
    const entry = queueCapture('cap-q', payload, refusing as any);
    expect(entry.stored).toBe('memory');
    expect(peekQueuedCapture(refusing as any)?.id).toBe('cap-q');
    clearQueuedCapture(refusing as any);
  });

  it('return path only restores same-app paths, once', () => {
    expect(safeReturnPath('/create?mode=bookmarklet')).toBe('/create?mode=bookmarklet');
    expect(safeReturnPath('//evil.example.com')).toBe('');
    expect(safeReturnPath('https://evil.example.com')).toBe('');
    expect(safeReturnPath('/login')).toBe('');
    expect(safeReturnPath('/onboarding')).toBe('');
    expect(safeReturnPath('/')).toBe('');
    rememberReturnPath('/create?mode=bookmarklet');
    expect(takeReturnPath()).toBe('/create?mode=bookmarklet');
    expect(takeReturnPath()).toBe('');
  });

  it('App registers the receiver before splash and auth redirects', () => {
    expect(appSrc).toContain('handleCaptureMessage(e');
    expect(appSrc.indexOf('handleCaptureMessage(e'))
      .toBeLessThan(appSrc.indexOf('if(splash)'));
    expect(appSrc).toContain('rememberReturnPath(loc.pathname+loc.search)');
  });

  it('signed-out tab: capture acked during splash, survives sign-in, imports in Create', async () => {
    const property = {
      id: 'p1', source_url: payload.source_url, images: [], warnings: [],
      conflicts: [], features: [], amenities: [], nearby: [],
      fields: {title: {value: 'Corner House', confidence: 0.95, source: 'capture'}},
    };
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/auth/login') return {access_token: 'tok', user: {id: 1, email: 'a@b.com'}, organization: {}};
      if (path === '/profiles') return [{id: 1, name: 'My Company'}];
      if (path === '/templates') return [];
      if (path === '/extract/capture') return {property};
      return {};
    });
    const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/create?mode=bookmarklet']}><App /></MemoryRouter>
      </QueryClientProvider>);
    // Splash is showing and there is no login: the receiver must still ack.
    expect(screen.getByTestId('splash')).toBeInTheDocument();
    const source = {postMessage: vi.fn()};
    const event = new MessageEvent('message', {
      data: {type: 'brochure-capture', id: 'cap-pc', payload},
      origin: 'https://listing.example.com',
    });
    Object.defineProperty(event, 'source', {value: source});
    window.dispatchEvent(event);
    expect(source.postMessage).toHaveBeenCalledWith(
      {type: 'brochure-capture-ack', id: 'cap-pc'}, 'https://listing.example.com');
    expect(peekQueuedCapture()?.id).toBe('cap-pc');
    // Past the splash, the guard sends us to sign-in — capture waiting.
    fireEvent.click(screen.getByTestId('splash'));
    expect(await screen.findByText(/Your listing is saved in this tab/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Email/), {target: {value: 'a@b.com'}});
    fireEvent.change(screen.getByLabelText(/Password/), {target: {value: 'password123'}});
    fireEvent.click(screen.getByRole('button', {name: /Sign in/}));
    // After sign-in we land back in Create and the queued capture imports.
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(
      '/extract/capture', expect.objectContaining({method: 'POST'})), {timeout: 8000});
    await waitFor(() => expect(peekQueuedCapture()).toBeNull());
    expect(await screen.findByText(/Corner House/)).toBeInTheDocument();
  }, 20000);
});

describe('photo_failures + aligned image_data through parseCapture/captureRequest', () => {
  it('carries failures through and keeps bytes aligned with their links', () => {
    const c = parseCapture({
      source_url: 'https://listing.example.com/p/1', text: 'house',
      image_urls: ['https://x.example/1.jpg', 'https://x.example/2.jpg', 'https://x.example/3.jpg'],
      image_data: ['data:image/jpeg;base64,AA==', '', 'data:image/jpeg;base64,BB=='],
      photo_failures: [
        {url: 'https://x.example/2.jpg', reason: 'canvas_blocked'},
        {url: 'not-a-url', reason: 'fetch_failed'},
        'junk',
      ],
    });
    expect(c.image_data).toEqual(['data:image/jpeg;base64,AA==', '', 'data:image/jpeg;base64,BB==']);
    expect(c.photo_failures).toEqual([{url: 'https://x.example/2.jpg', reason: 'canvas_blocked'}]);
    const req = captureRequest(c);
    expect(req.photo_failures).toEqual(c.photo_failures);
    expect(req.image_data).toEqual(c.image_data);
    expect(req.image_urls).toEqual(c.image_urls);
  });
});

describe('bookmarklet photo selection', () => {
  const decoded = decodeURIComponent(
    buildBookmarkletCode('https://app.example.com').replace(/^javascript:/, ''));

  it('code carries the selection rules, caps, canvas fallback and honest failures', () => {
    expect(decoded).toContain('MAX_PHOTOS=20');
    expect(decoded).toContain('MAX_PHOTO_BYTES=5000000');
    expect(decoded).toContain('MAX_TOTAL_BYTES=40000000');
    expect(decoded).toContain('MIN_PHOTO_WIDTH=400');
    expect(decoded).toContain('BAD_CONTEXT');
    expect(decoded).toContain('similar');
    expect(decoded).toContain('largestSrcsetUrl');
    expect(decoded).toContain('variantKey');
    expect(decoded).toContain("mode:'cors'");
    expect(decoded).toContain("img.crossOrigin='anonymous'");
    expect(decoded).toContain('canvasDataUrl');
    expect(decoded).toContain('photo_failures:photoFailures');
    expect(decoded).toContain("'too_large'");
    expect(decoded).toContain("'canvas_blocked'");
    expect(decoded).toContain("'total_limit'");
    expect(decoded).toContain("'timeout'");
  });

  it('runs in a page: only real gallery photos, largest variant, failures recorded', async () => {
    document.body.innerHTML = `
      <div class="property-gallery">
        <img id="main" src="https://listing.example.com/house1.jpg?w=400"
             srcset="https://listing.example.com/house1.jpg?w=400 400w, https://listing.example.com/house1.jpg?w=1600 1600w">
        <img id="dupe" src="https://listing.example.com/house1.jpg?w=800">
        <img id="lazy" data-large="https://listing.example.com/house2.jpg" src="https://listing.example.com/house2.jpg?w=200">
        <img id="big" src="https://listing.example.com/house3.jpg">
        <img id="logo" src="https://listing.example.com/company-logo.png">
        <img id="agent" src="https://listing.example.com/agent-avatar.jpg">
      </div>
      <div class="similar-listings"><img id="sim" src="https://listing.example.com/house9.jpg"></div>
      <img id="map" src="https://listing.example.com/location-map.jpg">
      <img id="icon" src="https://listing.example.com/bed-icon.png">
      <h1>Corner House</h1><p>5 marla</p>`;
    const size = (id: string, naturalW: number, clientW: number, clientH: number) => {
      const el = document.getElementById(id) as HTMLImageElement;
      Object.defineProperty(el, 'naturalWidth', {value: naturalW, configurable: true});
      Object.defineProperty(el, 'naturalHeight', {value: Math.round(naturalW * 0.75), configurable: true});
      el.getBoundingClientRect = () => ({width: clientW, height: clientH, top: 0, left: 0,
        right: clientW, bottom: clientH, x: 0, y: 0, toJSON: () => ({})}) as DOMRect;
    };
    size('main', 1600, 800, 600); size('dupe', 800, 400, 300);
    size('lazy', 0, 700, 500); size('big', 1200, 600, 450);
    size('logo', 800, 400, 100); size('agent', 600, 300, 300);
    size('sim', 1200, 600, 450); size('map', 1000, 800, 500); size('icon', 64, 24, 24);

    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes('house2')) throw new TypeError('CORS blocked');
      return {
        ok: true, status: 200,
        headers: {get: (h: string) => (h === 'content-length' && url.includes('house3') ? '6000000' : null)},
        blob: async () => new Blob(['jpeg-bytes'], {type: 'image/jpeg'}),
      };
    });
    vi.stubGlobal('fetch', fetchMock);
    // crossOrigin reload fails in this page too (canvas stays blocked).
    vi.stubGlobal('Image', class {
      crossOrigin = ''; onload: any = null; onerror: any = null;
      set src(_v: string) { setTimeout(() => this.onerror && this.onerror(), 0); }
    });
    let sent: any = null;
    const appWin: any = {closed: false, focus: vi.fn(),
      postMessage: (msg: any) => { sent = msg;
        window.dispatchEvent(new MessageEvent('message', {
          data: {type: 'brochure-capture-ack', id: msg.id},
          origin: 'https://app.example.com'})); }};
    vi.stubGlobal('open', vi.fn(() => appWin));
    (window as any).scrollTo = vi.fn();
    new Function(decoded)();
    const banner = document.getElementById('brochure-capture-banner');
    await waitFor(() => expect(banner?.textContent)
      .toContain('Listing sent to the app'), {timeout: 8000});
    expect(sent).not.toBeNull();
    const p = sent.payload;
    // Largest srcset variant of the main photo, no dupe/logo/agent/similar/map/icon.
    expect(p.image_urls).toContain('https://listing.example.com/house1.jpg?w=1600');
    expect(p.image_urls).not.toContain('https://listing.example.com/house1.jpg?w=800');
    expect(p.image_urls.join(' ')).not.toMatch(/logo|avatar|house9|map|icon/);
    expect(p.image_urls).toHaveLength(3);
    // image_data aligned: copied bytes only where the copy succeeded.
    expect(p.image_data).toHaveLength(p.image_urls.length);
    const byUrl = Object.fromEntries(p.image_urls.map((u: string, i: number) => [u, p.image_data[i]]));
    expect(byUrl['https://listing.example.com/house1.jpg?w=1600']).toMatch(/^data:image\/jpeg/);
    expect(byUrl['https://listing.example.com/house2.jpg']).toBe('');
    expect(byUrl['https://listing.example.com/house3.jpg']).toBe('');
    // Honest failures with reasons.
    expect(p.photo_failures).toEqual(expect.arrayContaining([
      {url: 'https://listing.example.com/house2.jpg', reason: 'canvas_blocked'},
      {url: 'https://listing.example.com/house3.jpg', reason: 'too_large'},
    ]));
    expect(banner?.textContent).toContain('could not be copied');
  }, 20000);
});

describe('Step 2 field review (summary-first)', () => {
  const property = {
    fields: {
      title: {value: 'Corner House', confidence: 0.95, source: 'capture'},
      city: {value: 'Lahore', confidence: 0.9, source: 'capture'},
      price_amount: {value: '42500000', confidence: 0.4, source: 'capture'},
      bedrooms: {value: '5', confidence: 0.92, source: 'capture'},
    },
    images: [],
  };

  it('auto-accepts good details into a summary; only check/conflict get cards', () => {
    const onPatch = vi.fn();
    render(<FieldCards property={property} lang="en" onPatch={onPatch}
      conflicts={[{field: 'bedrooms', values: ['5', '4']}]} />);
    const auto = document.querySelector('[data-section="auto"]')!;
    expect(auto.textContent).toContain('already accepted');
    expect(auto.querySelector('[data-summary-field="title"]')?.textContent)
      .toContain('Corner House');
    expect(auto.querySelector('[data-summary-field="city"]')?.textContent)
      .toContain('Lahore');
    const attention = document.querySelector('[data-section="attention"]')!;
    expect(attention.querySelector('[data-field="price_amount"]')?.textContent)
      .toContain('Please check');
    const bed = attention.querySelector('[data-field="bedrooms"]')!;
    expect(bed.getAttribute('data-state')).toBe('conflict');
    expect(bed.textContent).toContain('Two values found');
    expect(bed.textContent).toContain('Also found: 4');
    // No Accept/Reject clicking anywhere by default.
    expect(screen.queryByRole('button', {name: /^Accept$/})).toBeNull();
    expect(screen.queryByRole('button', {name: /^Reject$/})).toBeNull();
    // Missing details collapse into one closed section.
    const missing = document.querySelector('[data-section="missing"]') as HTMLDetailsElement;
    expect(missing.tagName).toBe('DETAILS');
    expect(missing.open).toBe(false);
    expect(missing.textContent).toContain('details not found');
    expect(missing.querySelector('[data-field="bathrooms"]')).not.toBeNull();
  });

  it('expanded summary allows edit and clear; missing fill-in still works', () => {
    const onPatch = vi.fn();
    render(<FieldCards property={property} lang="en" onPatch={onPatch} />);
    const auto = document.querySelector('[data-section="auto"]')!;
    const details = auto.querySelector('details') as HTMLDetailsElement;
    fireEvent.click(details.querySelector('summary')!);
    const titleCard = auto.querySelector('[data-field="title"]')!;
    const input = titleCard.querySelector('input')!;
    fireEvent.change(input, {target: {value: 'Corner House DHA'}});
    fireEvent.blur(input);
    expect(onPatch).toHaveBeenCalledWith('title',
      expect.objectContaining({value: 'Corner House DHA', verified_by_user: true}));
    const clear = [...titleCard.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Clear'))!;
    fireEvent.click(clear);
    expect(onPatch).toHaveBeenCalledWith('title',
      expect.objectContaining({value: '', verified_by_user: true}));
    const missing = document.querySelector('[data-section="missing"]')!;
    const bath = missing.querySelector('[data-field="bathrooms"]')!;
    const bathInput = bath.querySelector('input')!;
    expect(bathInput.value).toBe('');
    fireEvent.change(bathInput, {target: {value: '3'}});
    fireEvent.click(bath.querySelector('button')!);
    expect(onPatch).toHaveBeenCalledWith('bathrooms',
      expect.objectContaining({value: '3', source: 'manual'}));
  });

  it('renders the summary in Urdu', () => {
    applyLang('ur');
    render(<FieldCards property={property} lang="ur" onPatch={vi.fn()} />);
    expect(screen.getByText(/پہلے سے قبول ہیں/)).toBeInTheDocument();
    expect(screen.getByText(/یہ تفصیلات دکھائیں اور بدلیں/)).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /^قبول$/})).toBeNull();
    expect(screen.queryByRole('button', {name: /^رد$/})).toBeNull();
  });
});
