import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {MemoryRouter} from 'react-router-dom';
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

const baseProperty = {
  id: 'p1', images: [], warnings: [], conflicts: [],
  features: [], amenities: [], nearby: [], completeness: 0.5,
  fields: {title: {value: '5 Marla House', confidence: 1, source: 'manual'},
           price_amount: {value: 27500000, confidence: 1, source: 'manual'}},
  extraction: {method: 'manual', missing: ['bedrooms'], conflicts: [],
               fields_count: 2, photos_count: 0},
};

beforeEach(() => {
  applyLang('en');
  localStorage.clear(); sessionStorage.clear();
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === '/profiles' || path === '/templates' || path === '/settings')
      return [];
    if (path === '/extract/manual') return {property: baseProperty};
    if (path === '/extract/paste') return {property: {
      ...baseProperty,
      fields: {...baseProperty.fields,
               bedrooms: {value: 6, confidence: 0.9, source: 'text'}},
      merge_report: {added_fields: ['bedrooms'], kept_fields: ['price_amount'],
                     conflict_fields: [], added_images: 0,
                     duplicate_images: 0, missing: []},
    }};
    return baseProperty;
  });
  useStore.setState({user: null, lang: 'en', online: true, toasts: []});
});
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

function renderCreate() {
  const qc = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/create']}><CreatePage /></MemoryRouter>
    </QueryClientProvider>);
}

describe('Add more details to this property (merge wiring)', () => {
  it('manual -> Add more -> pasted text merges into same property with report', async () => {
    renderCreate();
    fireEvent.click(screen.getByRole('button', {name: 'Enter by hand'}));
    fireEvent.change(screen.getByLabelText(/Title \*/),
                     {target: {value: '5 Marla House'}});
    fireEvent.click(screen.getByRole('button', {name: 'Continue'}));
    const addMore = await screen.findByRole(
      'button', {name: 'Add more details to this property'});
    fireEvent.click(addMore);
    expect(await screen.findByTestId('merge-active')).toBeInTheDocument();
    const box = screen.getByLabelText('Add a property');
    fireEvent.change(box, {target: {
      value: '5 Marla House Education Town Lahore PKR 2.75 Crore 6 Beds 5 Baths'}});
    fireEvent.click(screen.getByRole('button', {name: 'Read this'}));
    const report = await screen.findByTestId('merge-report');
    expect(report.textContent).toMatch(/Details added to this property/);
    expect(report.textContent).toMatch(/bedrooms/);
    expect(report.textContent).toMatch(/Nothing important is missing/);
    const pasteCall = apiMock.mock.calls.find(([p]) => p === '/extract/paste');
    expect(pasteCall).toBeTruthy();
    expect(JSON.parse(pasteCall![1].body).merge_into_property_id).toBe('p1');
    await waitFor(() =>
      expect(screen.queryByTestId('merge-active')).toBeNull());
  });

  it('merge strings exist in English and Urdu', () => {
    const en: any = (resources as any).en.translation;
    const ur: any = (resources as any).ur.translation;
    for (const k of ['addMoreDetails', 'addMoreHelp', 'addMoreActive',
                     'mergeDone', 'mergeAdded', 'mergeConflicts',
                     'mergeMissing']) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k]).not.toBe(en[k]);
    }
  });
});
