import {render, screen, fireEvent} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {ExtractionResultPanel} from './components/extraction';
import {classifyErrorCode, failureMeta, jobStageKey} from './lib/repair';
import {applyLang, resources} from './lib/i18n';
import {useStore} from './lib/store';

// Track A additional scope: permitted-URL progress stages (localized),
// honest classification (fetch/render problems are not "blocked"),
// restricted sites: plain why + same-screen options (capture /
// screenshot / saved page / manual).
beforeEach(() => {
  applyLang('en');
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); });

describe('job progress stages', () => {
  it('maps backend progress messages to localized stage keys', () => {
    expect(jobStageKey('Searching… checking the site…', 5)).toBe('stageSearching');
    expect(jobStageKey('Fetching the public listing page…', 15)).toBe('stageFetching');
    expect(jobStageKey('Downloading the public listing page…', 15)).toBe('stageFetching');
    expect(jobStageKey('Opening the listing page in a browser…', 30)).toBe('stageRendering');
    expect(jobStageKey('Opening “Read more” sections…', 45)).toBe('stageRendering');
    expect(jobStageKey('Scrolling to load all photos…', 58)).toBe('stageCollecting');
    expect(jobStageKey('Collecting photos, map and details…', 68)).toBe('stageCollecting');
    expect(jobStageKey('Reading the listing details…', 25)).toBe('stageReading');
    expect(jobStageKey('Checking values for conflicts…', 88)).toBe('stageChecking');
    expect(jobStageKey('Saving property and photos…', 90)).toBe('stageSaving');
    expect(jobStageKey('Details ready — please check…', 92)).toBe('stageSaving');
    expect(jobStageKey('', 0)).toBe('stageSearching');
  });

  it('stage + restricted-why strings exist in English and Urdu', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    for (const k of ['stageSearching', 'stageFetching', 'stageRendering',
      'stageCollecting', 'stageReading', 'stageChecking', 'stageSaving',
      'whySiteTerms', 'whyRobots', 'whyBotWall', 'whyLoginWall',
      'whyRateLimit', 'whyHttpBlock', 'whyFetchFailed', 'whyRestrictedGeneric']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k], k).not.toBe(en[k]);
    }
  });
});

describe('honest failure classification', () => {
  it('fetch/render/server problems are failed, never access_restricted', () => {
    expect(classifyErrorCode('fetch_timeout', 'website did not answer'))
      .toBe('failed');
    expect(classifyErrorCode('fetch_failed', 'connection failed'))
      .toBe('failed');
    expect(classifyErrorCode('render_failed', 'browser rendering failed'))
      .toBe('failed');
    expect(classifyErrorCode('http_503', 'website returned HTTP 503'))
      .toBe('failed');
    expect(classifyErrorCode('http_404', 'website returned HTTP 404'))
      .toBe('failed');
    expect(classifyErrorCode('access_restricted', 'terms do not allow'))
      .toBe('access_restricted');
  });

  it('failureMeta keeps block_type and honest status', () => {
    const meta = failureMeta({
      code: 'access_restricted', message: 'terms',
      extraction: {site: 'zameen.com', adapter: 'zameen', method: 'url',
        status: 'access_restricted', block_type: 'site_terms',
        error_code: 'access_restricted', error_message: 'terms',
        fields_count: 0, photos_count: 0, missing: [], conflicts: []},
    }, 'url', 'https://www.zameen.com/Property/x.html');
    expect(meta.status).toBe('access_restricted');
    expect((meta as any).block_type).toBe('site_terms');

    const fetchMeta = failureMeta(
      {code: 'fetch_timeout', message: 'The website did not answer in time.'},
      'url', 'https://example.com/listing/1');
    expect(fetchMeta.status).toBe('failed');
  });
});

function meta(over: any = {}) {
  return {
    site: 'zameen.com', adapter: 'zameen', method: 'url',
    status: 'access_restricted', block_type: 'site_terms',
    fields_count: 0, photos_count: 0, missing: [], conflicts: [],
    error_code: 'access_restricted',
    error_message: 'This website\'s terms do not allow automated reading.',
    warnings: [], ...over,
  };
}

describe('restricted site: plain why + same-screen options', () => {
  it('shows why in plain words and capture/screenshot/saved/manual options', () => {
    const onAlternative = vi.fn();
    render(<ExtractionResultPanel meta={meta() as any}
      onAlternative={onAlternative} />);
    const why = screen.getByTestId('restriction-why');
    expect(why.textContent).toMatch(/terms/i);
    expect(why.textContent).toMatch(/do not bypass|not bypass/i);
    for (const [name, kind] of [
      [/One-click capture/, 'bookmarklet'],
      [/screenshot/i, 'screenshot'],
      [/saved page/i, 'upload'],
      [/by hand/i, 'manual'],
    ] as const) {
      fireEvent.click(screen.getByRole('button', {name}));
      expect(onAlternative).toHaveBeenCalledWith(kind);
    }
  });

  it('fetch failure why does not claim the site blocked us', () => {
    render(<ExtractionResultPanel meta={meta({
      status: 'failed', block_type: '', site: 'example.com',
      error_code: 'fetch_timeout',
      error_message: 'The website did not answer in time.',
    }) as any} onAlternative={vi.fn()} />);
    const why = screen.getByTestId('restriction-why');
    expect(why.textContent).toMatch(/reading problem|did not answer/i);
    expect(why.textContent).toMatch(/not necessarily|does not mean/i);
    expect(screen.getByRole('button', {name: /One-click capture/}))
      .toBeInTheDocument();
    expect(screen.getByRole('button', {name: /by hand/i})).toBeInTheDocument();
  });

  it('why is in Urdu when Urdu is selected', () => {
    applyLang('ur');
    useStore.setState({lang: 'ur'});
    render(<ExtractionResultPanel meta={meta() as any}
      onAlternative={vi.fn()} />);
    const why = screen.getByTestId('restriction-why');
    expect(why.textContent).toContain('شرائط');
    expect(why.textContent).not.toContain('terms do not allow');
  });
});
