import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {SmartAddBox} from './components/smartadd';
import {PropertyLinkBox} from './components/setup';
import {applyLang} from './lib/i18n';
import {useStore} from './lib/store';

// Track A (PC test 2026-12-27): pasting a Zameen/Graana/OLX/
// PropertyOnline link must NOT show "blocked" before searching.
// Pressing Start/Read shows an honest Searching attempt first (the
// app really submits the link; the server checks whether direct
// reading is allowed and never fetches a terms-blocked site), then
// the blocked message with the one-click route.
const apiMock = vi.fn();
const pollJobMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  pollJob: (...a: any[]) => pollJobMock(...a),
}));

const BLOCKED_SITES: [string, string][] = [
  ['https://www.zameen.com/Property/x-55038956.html', 'Zameen'],
  ['https://www.graana.com/property/1', 'Graana'],
  ['https://www.olx.com.pk/item/1', 'OLX'],
  ['https://propertyonline.pk/listing/1', 'PropertyOnline'],
];

function mockBlockedAttempt() {
  apiMock.mockResolvedValue({job_id: 'job-1'});
  let rejectJob: (e: any) => void = () => {};
  pollJobMock.mockImplementation((_id: string, onProgress?: (j: any) => void) => {
    onProgress?.({id: 'job-1', status: 'running', progress: 5,
      message: 'Searching… checking whether direct reading is allowed…'});
    return new Promise((_resolve, reject) => { rejectJob = reject; });
  });
  return () => rejectJob(Object.assign(
    new Error('This site blocks direct reading'), {code: 'access_restricted'}));
}

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset(); pollJobMock.mockReset();
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('SmartAddBox blocked link: searching first, then blocked', () => {
  it.each(BLOCKED_SITES)('%s searches before refusing', async (link, site) => {
    const finishAttempt = mockBlockedAttempt();
    const onRoute = vi.fn(); const onAlternative = vi.fn();
    const onBlockedLink = vi.fn();
    render(<SmartAddBox onRoute={onRoute} onFiles={vi.fn()}
      onAlternative={onAlternative} onBlockedLink={onBlockedLink} />);
    const box = screen.getByLabelText('Add a property');
    fireEvent.change(box, {target: {value: link}});
    // Not blocked before searching: no refusal yet, Read is pressable.
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    const read = screen.getByRole('button', {name: 'Read this'});
    expect(read).not.toBeDisabled();
    fireEvent.click(read);
    // Searching attempt state first, naming the site; still no refusal.
    const searching = await screen.findByTestId('searching-link-notice');
    expect(searching.textContent).toContain('Searching');
    expect(searching.textContent).toContain(site);
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    // The attempt really went to the server (allowed-read check).
    expect(apiMock).toHaveBeenCalledWith('/extract/url',
      expect.objectContaining({method: 'POST'}));
    expect(onRoute).not.toHaveBeenCalled();
    finishAttempt();
    // Then the clear blocked message with the one-click route.
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    expect(notice.textContent).toContain(`${site} blocks direct reading`);
    expect(screen.queryByTestId('searching-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: /Send the open page/}));
    expect(onAlternative).toHaveBeenCalledWith('bookmarklet');
    expect(onBlockedLink).toHaveBeenCalledWith(link);
  });

  it('searching then blocked, in Urdu', async () => {
    applyLang('ur');
    useStore.setState({lang: 'ur'});
    const finishAttempt = mockBlockedAttempt();
    render(<SmartAddBox onRoute={vi.fn()} onFiles={vi.fn()}
      onAlternative={vi.fn()} />);
    const box = screen.getByLabelText('پراپرٹی شامل کریں');
    fireEvent.change(box,
      {target: {value: 'https://www.zameen.com/Property/x.html'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'یہ پڑھیں'}));
    const searching = await screen.findByTestId('searching-link-notice');
    expect(searching.textContent).toContain('تلاش');
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    finishAttempt();
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    expect(notice.textContent).toContain('براہ راست پڑھنے نہیں دیتا');
    expect(screen.getByRole('button', {name: /کھلا صفحہ بھیجیں/}))
      .toBeInTheDocument();
  });
});

describe('PropertyLinkBox blocked link: searching first, then blocked', () => {
  it('Start searches before refusing; onStart never fires for it', async () => {
    const finishAttempt = mockBlockedAttempt();
    const onStart = vi.fn(); const onAlternative = vi.fn();
    render(<PropertyLinkBox onStart={onStart} onAlternative={onAlternative} />);
    const input = screen.getByLabelText(/Paste property link/);
    fireEvent.change(input,
      {target: {value: 'https://www.zameen.com/Property/x-55038956.html'}});
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    const start = screen.getByRole('button', {name: /Start/});
    expect(start).not.toBeDisabled();
    fireEvent.click(start);
    const searching = await screen.findByTestId('searching-link-notice');
    expect(searching.textContent).toContain('Searching');
    expect(searching.textContent).toContain('Zameen');
    expect(screen.queryByTestId('blocked-link-notice')).toBeNull();
    expect(apiMock).toHaveBeenCalledWith('/extract/url',
      expect.objectContaining({method: 'POST'}));
    finishAttempt();
    const notice = await screen.findByTestId('blocked-link-notice',
      {}, {timeout: 4000});
    expect(notice.textContent).toContain('Zameen blocks direct reading');
    expect(onStart).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', {name: /Send the open page/}));
    expect(onAlternative).toHaveBeenCalledWith('bookmarklet');
    await waitFor(() =>
      expect(screen.queryByTestId('searching-link-notice')).toBeNull());
  });
});
