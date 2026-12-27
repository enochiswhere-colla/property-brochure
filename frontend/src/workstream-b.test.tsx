import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {
  fieldCheckState, missingFieldCards, fieldStateCounts, mapLegacyStep,
  cleanStatusOf, cleanDisplayUrl, flaggedCount, CREATE_STEPS,
} from './lib/repair';
import {normalizeTemplates, TEMPLATE_ENRICHMENT} from './lib/setup';
import {FieldCards} from './components/fields';
import {TemplatePicker} from './components/setup';
import {applyLang} from './lib/i18n';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  pollJob: vi.fn(),
}));
const ocrMock = vi.fn();
vi.mock('./lib/ocr', () => ({ocrImage: (...a: any[]) => ocrMock(...a)}));

import {ImageCleanPanel, BrochureCleanToggle, emptyCleanState} from './components/clean';
import {ScreenshotOcrPanel} from './components/ocr';

beforeEach(() => { applyLang('en'); localStorage.clear(); apiMock.mockReset(); ocrMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('4-step flow helpers', () => {
  it('has exactly four plain steps', () => {
    expect(CREATE_STEPS).toEqual(['stepAddProperty', 'stepCheckDetails', 'stepChooseDesign', 'downloadStep']);
  });
  it('maps old 7-step drafts onto the 4-step flow', () => {
    expect([0, 1, 2, 3, 4, 5, 6].map(mapLegacyStep)).toEqual([0, 1, 1, 1, 2, 2, 3]);
    expect(mapLegacyStep(99)).toBe(3);
  });
});

describe('missing-field marks (Check details)', () => {
  const property = {
    fields: {
      title: {value: 'Corner House', confidence: 0.95, source: 'url'},
      price_amount: {value: '42500000', confidence: 0.4, source: 'url'},
      city: {value: 'Lahore', confidence: 0.9, source: 'url', verified_by_user: true},
    },
    images: [],
  };
  it('classifies missing / check / ok without inventing values', () => {
    expect(fieldCheckState(undefined)).toBe('missing');
    expect(fieldCheckState({value: ''})).toBe('missing');
    expect(fieldCheckState(property.fields.price_amount)).toBe('check');
    expect(fieldCheckState(property.fields.title)).toBe('ok');
    expect(fieldCheckState(property.fields.city)).toBe('ok');
    expect(missingFieldCards(property)).toContain('bathrooms');
    expect(missingFieldCards(property)).not.toContain('title');
    const c = fieldStateCounts(property);
    expect(c.check).toBe(1); expect(c.ok).toBe(2); expect(c.missing).toBeGreaterThan(10);
  });
  it('renders missing cards empty and saves only what the user types', () => {
    const onPatch = vi.fn();
    render(<FieldCards property={property} lang="en" onPatch={onPatch} />);
    const bath = document.querySelector('[data-field="bathrooms"]')!;
    expect(bath.getAttribute('data-state')).toBe('missing');
    expect(bath.textContent).toContain('Not found');
    const input = bath.querySelector('input')!;
    expect(input.value).toBe(''); // never prefilled with an invented value
    fireEvent.change(input, {target: {value: '3'}});
    fireEvent.click(bath.querySelector('button')!);
    expect(onPatch).toHaveBeenCalledWith('bathrooms',
      expect.objectContaining({value: '3', source: 'manual', verified_by_user: true}));
    const price = document.querySelector('[data-field="price_amount"]')!;
    expect(price.getAttribute('data-state')).toBe('check');
    expect(price.textContent).toContain('Please check');
  });
});

describe('template picker includes the new templates', () => {
  it('enriches server entries that arrive without colours or descriptions', () => {
    const ids = Object.keys(TEMPLATE_ENRICHMENT);
    expect(ids).toHaveLength(15);
    const list = normalizeTemplates(ids.map((id) => ({
      id, name: id.replace(/-/g, ' '), description: '', colors: {},
      thumb_url: `/api/templates/${id}/thumb`, layouts: ['a4', 'digital'],
    })));
    expect(list).toHaveLength(15);
    for (const id of ['minimal-editorial', 'bold-poster', 'dark-tech', 'cinematic-fullbleed', 'sidebar-navigator']) {
      const t = list.find((x) => x.id === id)!;
      expect(t.description).toMatch(/^Best for/);
      expect(t.colors.primary).toMatch(/^#/);
      expect(t.paper).toBeTruthy(); expect(t.ink).toBeTruthy();
    }
    expect(list.find((x) => x.id === 'minimal-editorial')!.name).toBe('Minimal Editorial');
    expect(list.every((x) => x.description_ur && x.name_ur)).toBe(true);
  });
  it('renders the fifteen new designs in the picker', () => {
    apiMock.mockResolvedValue(new Blob(['x'], {type: 'image/png'}));
    const list = normalizeTemplates(Object.keys(TEMPLATE_ENRICHMENT).map((id) => ({id})));
    render(<TemplatePicker templates={list} value="minimal-editorial" onChange={() => {}} />);
    expect(screen.getAllByRole('radio')).toHaveLength(15);
    for (const name of ['Minimal Editorial', 'Bold Poster', 'Dark Tech', 'Cinematic Full-Bleed', 'Sidebar Navigator']) {
      expect(screen.getByRole('radio', {name})).toBeTruthy();
    }
    expect(screen.getByRole('radio', {name: 'Minimal Editorial'}).getAttribute('aria-checked')).toBe('true');
  });
});

describe('photo cleaning (watermark) UI', () => {
  const flaggedImg = {
    id: 7, url: '/api/images/7/file', thumb_url: '/api/images/7/thumb',
    clean_status: 'flagged', clean_confidence: 0.54,
    cleaned_url: '/api/images/7/cleaned', original_url: '/api/images/7/file',
    rights_status: 'unknown',
  };
  it('flagged photos ask the user to choose, and the choice hits the right endpoint', async () => {
    apiMock.mockResolvedValue({});
    const onState = vi.fn(); const onImageChange = vi.fn();
    render(<ImageCleanPanel img={flaggedImg} lang="en" autoCleanAll
      state={emptyCleanState()} onState={onState} onImageChange={onImageChange} />);
    expect(screen.getAllByText(/Cleaned, but please check/).length).toBeGreaterThan(0);
    expect(screen.getByText(/54% sure/)).toBeTruthy();
    expect(screen.getByLabelText(/Compare before and after/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {name: /Use original photo/}));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7/keep-original', expect.anything()));
    expect(onState).toHaveBeenCalledWith(expect.objectContaining({
      choices: expect.objectContaining({'7': 'original'}),
    }));
    fireEvent.click(screen.getByLabelText(/I own this photo or have permission/));
    fireEvent.click(screen.getByRole('button', {name: /Use cleaned photo/}));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7/use-cleaned', expect.anything()));
  });
  it('rights selector patches rights_status', async () => {
    apiMock.mockResolvedValue({});
    render(<ImageCleanPanel img={flaggedImg} lang="en" autoCleanAll
      state={emptyCleanState()} onState={vi.fn()} onImageChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Whose photo is this/), {target: {value: 'own'}});
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7',
      expect.objectContaining({method: 'PATCH', body: JSON.stringify({rights_status: 'own'})})));
  });
  it('falls back plainly when the server has no cleaning endpoints', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    const onState = vi.fn();
    const img = {...flaggedImg, clean_status: 'none', cleaned_url: undefined};
    render(<ImageCleanPanel img={img} lang="en" autoCleanAll
      state={emptyCleanState()} onState={onState} onImageChange={vi.fn()} />);
    fireEvent.click(screen.getByLabelText(/I own this photo or have permission/));
    fireEvent.click(screen.getByRole('button', {name: /Clean this photo/}));
    await waitFor(() => expect(onState).toHaveBeenCalledWith(
      expect.objectContaining({unavailable: true})));
  });
  it('a 404 from patching one photo does NOT brand cleaning unavailable', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    const onState = vi.fn();
    render(<ImageCleanPanel img={flaggedImg} lang="en" autoCleanAll
      state={emptyCleanState()} onState={onState} onImageChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Whose photo is this/), {target: {value: 'own'}});
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    expect(onState).not.toHaveBeenCalledWith(
      expect.objectContaining({unavailable: true}));
  });
  it('a restored unavailable flag clears when the server answers the probe', async () => {
    apiMock.mockResolvedValue({status: 'none', image: {...flaggedImg, clean_status: 'none'}});
    const onState = vi.fn();
    render(<ImageCleanPanel img={{...flaggedImg, clean_status: 'none', cleaned_url: undefined}}
      lang="en" autoCleanAll
      state={{...emptyCleanState(), unavailable: true}} onState={onState} onImageChange={vi.fn()} />);
    await waitFor(() => expect(onState).toHaveBeenCalledWith(
      expect.objectContaining({unavailable: false})));
  });
  it('failed cleaning shows the plain reason, checked-clean shows no-logo-found', () => {
    const failed = {...flaggedImg, clean_status: 'failed', cleaned_url: undefined,
      clean_error_code: 'engine_missing', clean_error: 'raw server text'};
    const {rerender} = render(<ImageCleanPanel img={failed} lang="en" autoCleanAll
      state={emptyCleanState()} onState={vi.fn()} onImageChange={vi.fn()} />);
    expect(screen.getByText(/not working in this copy/)).toBeTruthy();
    const noneFound = {...flaggedImg, clean_status: 'none', cleaned_url: undefined,
      clean_error_code: 'none_found', clean_checked: true};
    rerender(<ImageCleanPanel img={noneFound} lang="en" autoCleanAll
      state={emptyCleanState()} onState={vi.fn()} onImageChange={vi.fn()} />);
    expect(screen.getByText(/No logo found/)).toBeTruthy();
  });
  it('clean helpers pick the right file to show', () => {
    expect(cleanStatusOf({})).toBe('none');
    expect(cleanDisplayUrl(flaggedImg)).toBe('/api/images/7/file'); // flagged: original until user chooses
    expect(cleanDisplayUrl(flaggedImg, 'cleaned')).toBe('/api/images/7/cleaned');
    expect(cleanDisplayUrl({...flaggedImg, clean_status: 'cleaned'})).toBe('/api/images/7/cleaned');
    expect(flaggedCount([flaggedImg, {clean_status: 'cleaned'}])).toBe(1);
  });
  it('brochure-level toggle defaults on and warns about flagged photos', () => {
    render(<BrochureCleanToggle enabled onChange={() => {}} flagged={2} lang="en" />);
    expect((screen.getByLabelText(/Clean logos automatically/) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText(/2 photo\(s\) need your check/)).toBeTruthy();
    expect(screen.getByText(/permission to reuse/)).toBeTruthy();
  });
});

describe('screenshot reading (OCR)', () => {
  it('reads a screenshot, shows the words for checking, then hands them to extraction', async () => {
    ocrMock.mockResolvedValue('5 Marla house for sale in DHA, PKR 1.8 Crore, 3 bedrooms');
    const onUseTexts = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={onUseTexts} />);
    const file = new File(['x'], 'shot.png', {type: 'image/png'});
    fireEvent.change(screen.getByLabelText(/Choose screenshot/), {target: {files: [file]}});
    const box = await screen.findByLabelText(/Words we found/);
    expect((box as HTMLTextAreaElement).value).toContain('5 Marla house');
    expect(ocrMock).toHaveBeenCalledWith(file, 'eng', expect.any(Function), expect.any(AbortSignal)); // English first; Urdu only when selected/detected
    fireEvent.click(screen.getByRole('button', {name: /Use these words/}));
    expect(onUseTexts).toHaveBeenCalledWith([expect.stringContaining('PKR 1.8 Crore')]);
  });
  it('says plainly when no words could be read', async () => {
    ocrMock.mockResolvedValue('');
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}} />);
    fireEvent.change(screen.getByLabelText(/Choose screenshot/),
      {target: {files: [new File(['x'], 'shot.png', {type: 'image/png'})]}});
    expect(await screen.findByText(/No words could be read/)).toBeTruthy();
  });
});
