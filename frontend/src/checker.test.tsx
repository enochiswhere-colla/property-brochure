import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {
  deriveCheckerState, checkerCounts, filterImages, filterCounts,
  replaceMatchVerdict,
} from './lib/checker';
import {applyLang} from './lib/i18n';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  pollJob: vi.fn(),
}));

import {CheckerSection, CheckerStatusChip, ReplaceOriginalPanel, TeachLogoPanel} from './components/checker';

beforeEach(() => { applyLang('en'); localStorage.clear(); apiMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

const cleanImg = {id: 1, url: '/api/images/1/file', thumb_url: '/api/images/1/thumb',
  clean_status: 'none', clean_checked: true, clean_error_code: 'none_found'};
const cleanedImg = {id: 2, url: '/api/images/2/file', thumb_url: '/api/images/2/thumb',
  clean_status: 'cleaned', clean_confidence: 0.9, cleaned_url: '/api/images/2/cleaned-file', logo_found: true};
const flaggedImg = {id: 3, url: '/api/images/3/file', thumb_url: '/api/images/3/thumb',
  clean_status: 'flagged', clean_confidence: 0.4, cleaned_url: '/api/images/3/cleaned-file', logo_found: true};
const pendingImg = {id: 4, url: '/api/images/4/file', clean_status: 'cleaning', clean_progress: 0.5};
const freshImg = {id: 5, url: '/api/images/5/file', clean_status: 'none'};
const ownImg = {id: 6, url: '/api/images/6/file', clean_status: 'none',
  wm_status: 'watermarked', wm_class: 'own_branding', wm_confidence: 0.95};
const platformImg = {id: 7, url: '/api/images/7/file', clean_status: 'cleaned',
  wm_status: 'watermarked', wm_class: 'platform', wm_confidence: 0.88,
  replacement: {available: true, candidate_id: 'c9', match_confidence: 0.93}};

describe('checker state derivation', () => {
  it('derives states from existing clean fields when wm_* are absent', () => {
    expect(deriveCheckerState(cleanImg).status).toBe('clean');
    expect(deriveCheckerState(cleanedImg).status).toBe('watermarked_cleaned');
    expect(deriveCheckerState(flaggedImg).status).toBe('manual_review');
    expect(deriveCheckerState(flaggedImg).needsReplacement).toBe(true);
    expect(deriveCheckerState(pendingImg).status).toBe('processing');
    expect(deriveCheckerState(freshImg).status).toBe('unchecked');
  });
  it('prefers backend wm_* fields and keeps own branding', () => {
    const s = deriveCheckerState(ownImg);
    expect(s.status).toBe('own_branding');
    expect(s.bucket).toBe('clean');
    expect(s.needsReplacement).toBe(false);
    expect(deriveCheckerState(platformImg).status).toBe('watermarked_cleaned');
    expect(deriveCheckerState(platformImg).wmClass).toBe('platform');
    expect(deriveCheckerState(platformImg).matchConfidencePct).toBe(93);
    expect(deriveCheckerState({...flaggedImg, wm_class: 'uncertain'}).status).toBe('manual_review');
    expect(deriveCheckerState({...flaggedImg, replaced: true}).status).toBe('replaced');
  });
  it('counts derive correctly', () => {
    const c = checkerCounts([cleanImg, cleanedImg, flaggedImg, pendingImg, freshImg, ownImg]);
    expect(c.total).toBe(6);
    expect(c.clean).toBe(2); // clean + own branding kept
    expect(c.watermarked).toBe(2); // cleaned + flagged
    expect(c.replacementNeeded).toBe(1);
    expect(c.needsReview).toBe(1);
    expect(c.processing).toBe(1);
    expect(c.done).toBe(4);
  });
  it('filter buckets and counts', () => {
    const imgs = [cleanImg, cleanedImg, flaggedImg, freshImg, ownImg];
    expect(filterImages(imgs, 'all')).toHaveLength(5);
    expect(filterImages(imgs, 'clean').map((i: any) => i.id)).toEqual([1, 6]);
    expect(filterImages(imgs, 'watermarked').map((i: any) => i.id)).toEqual([2]);
    expect(filterImages(imgs, 'manual_review').map((i: any) => i.id)).toEqual([3]);
    expect(filterCounts(imgs)).toEqual({all: 5, clean: 2, watermarked: 1, manual_review: 1});
  });
  it('replace match verdict uses the threshold', () => {
    expect(replaceMatchVerdict(0.93)).toBe('ok');
    expect(replaceMatchVerdict(0.3)).toBe('low');
    expect(replaceMatchVerdict(null)).toBe('unknown');
    expect(replaceMatchVerdict(85)).toBe('ok');
  });
});

describe('checker UI', () => {
  it('renders stat chips, progress and filter tabs', () => {
    const onFilter = vi.fn();
    render(<CheckerSection images={[cleanImg, cleanedImg, flaggedImg, pendingImg]} lang="en"
      filter="all" onFilter={onFilter} enhance={false} onEnhance={() => {}} />);
    expect(screen.getByText('Image Quality & Watermark Checker')).toBeTruthy();
    expect(screen.getByText(/Total photos/)).toBeTruthy();
    expect(screen.getByText(/Replacement needed/)).toBeTruthy();
    expect(screen.getByRole('progressbar')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {name: /Manual review/}));
    expect(onFilter).toHaveBeenCalledWith('manual_review');
  });
  it('enhancement toggle fires and shows a before/after preview', async () => {
    const onEnhance = vi.fn();
    const {rerender} = render(<CheckerSection images={[cleanImg]} lang="en" filter="all"
      onFilter={() => {}} enhance={false} onEnhance={onEnhance} />);
    fireEvent.click(screen.getByLabelText(/Enhance photos/));
    expect(onEnhance).toHaveBeenCalledWith(true);
    apiMock.mockResolvedValue(new Blob(['x'], {type: 'image/png'}));
    (URL as any).createObjectURL = vi.fn(() => 'blob:fake');
    rerender(<CheckerSection images={[cleanImg]} lang="en" filter="all"
      onFilter={() => {}} enhance onEnhance={onEnhance} />);
    expect(screen.getByText(/Preview only/)).toBeTruthy();
    expect(await screen.findByAltText('After')).toBeTruthy();
  });
  it('status chips map from fields', () => {
    const {rerender} = render(<CheckerStatusChip img={cleanImg} lang="en" />);
    expect(screen.getByText(/Clean ✓/)).toBeTruthy();
    rerender(<CheckerStatusChip img={flaggedImg} lang="en" />);
    expect(screen.getByText(/Watermarked — needs review/)).toBeTruthy();
    rerender(<CheckerStatusChip img={ownImg} lang="en" />);
    expect(screen.getByText(/Own branding — kept/)).toBeTruthy();
    rerender(<CheckerStatusChip img={{...cleanImg, enhanced: true}} lang="en" />);
    expect(screen.getByText('Enhanced')).toBeTruthy();
  });
  it('renders Urdu labels', () => {
    applyLang('ur');
    render(<CheckerSection images={[cleanImg]} lang="ur" filter="all"
      onFilter={() => {}} enhance={false} onEnhance={() => {}} />);
    expect(screen.getByText('تصاویر کا معیار اور واٹر مارک جانچ')).toBeTruthy();
  });
});

describe('replace original flow', () => {
  it('replaces via suggested candidate and reports Clean (replaced)', async () => {
    apiMock.mockResolvedValue({image: {...flaggedImg, replaced: true}, match_confidence: 0.93});
    const onChange = vi.fn();
    const img = {...flaggedImg, replacement: {available: true, candidate_id: 'c9', match_confidence: 0.93}};
    render(<ReplaceOriginalPanel img={img} lang="en" onImageChange={onChange} />);
    expect(screen.getByText(/Match: 93%/)).toBeTruthy();
    fireEvent.click(screen.getByText('Use suggested original'));
    await waitFor(() => expect(screen.getByText(/Original replaced/)).toBeTruthy());
    expect(apiMock).toHaveBeenCalledWith('/images/3/replace-original',
      expect.objectContaining({method: 'POST'}));
    expect(onChange.mock.calls[0][0].replaced).toBe(true);
  });
  it('shows the honest low-match error and replaces nothing', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('low'), {status: 422, code: 'low_match'}));
    const onChange = vi.fn();
    const img = {...flaggedImg, replacement: {available: true, candidate_id: 'c9'}};
    render(<ReplaceOriginalPanel img={img} lang="en" onImageChange={onChange} />);
    fireEvent.click(screen.getByText('Use suggested original'));
    await waitFor(() => expect(screen.getByText(/does not look like the same photo/)).toBeTruthy());
    expect(onChange).not.toHaveBeenCalled();
  });
  it('hides itself when the server has no replace endpoint (no dead panel)', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    const img = {...flaggedImg, replacement: {available: true, candidate_id: 'c9'}};
    const {container} = render(<ReplaceOriginalPanel img={img} lang="en" onImageChange={() => {}} />);
    fireEvent.click(screen.getByText('Use suggested original'));
    await waitFor(() => expect(container.querySelector('[data-testid="replace-panel"]')).toBeNull());
    expect(screen.queryByText(/not available on this server/)).toBeNull();
  });
  it('hides itself for photos that need no replacement', () => {
    const {container} = render(<ReplaceOriginalPanel img={cleanImg} lang="en" onImageChange={() => {}} />);
    expect(container.querySelector('[data-testid="replace-panel"]')).toBeNull();
  });
});

describe('teach this logo', () => {
  it('remove-teaching uses the existing old-logo extract endpoint', async () => {
    apiMock.mockResolvedValue({has_logo: true});
    render(<TeachLogoPanel img={flaggedImg} onImageChange={() => {}} />);
    fireEvent.click(screen.getByText('Always remove this logo'));
    await waitFor(() => expect(screen.getByText(/Logo saved as one to remove/)).toBeTruthy());
    expect(apiMock.mock.calls[0][0]).toBe('/watermark/old-logo/extract');
  });
  it('keep-teaching marks locally and says so if the server cannot store it', async () => {
    apiMock.mockResolvedValue({...flaggedImg}); // server stores nothing
    const onChange = vi.fn();
    const {container} = render(<TeachLogoPanel img={flaggedImg} onImageChange={onChange} />);
    fireEvent.click(screen.getByText(/my own branding/));
    await waitFor(() => expect(screen.getByText(/Saved on this device/)).toBeTruthy());
    expect(onChange.mock.calls[0][0].wm_class).toBe('own_branding');
    expect(screen.queryByText(/not available/)).toBeNull();
  });
});
