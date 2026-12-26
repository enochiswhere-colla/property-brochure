import {render, screen, fireEvent} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {MemoryRouter} from 'react-router-dom';
import {
  validatePropertyLink, summarizePastedText, profileCompleteness,
  needsSetup, emptyProfile, normalizeTemplates,
} from './lib/setup';
import {
  PropertyLinkBox, PasteTextSummary, TemplatePicker, PropertyStylePreview,
  ProfileCompleteness, DemoDataButton,
} from './components/setup';
import {SetupWizardView} from './pages/Setup';
import {applyLang, resources} from './lib/i18n';
// @ts-ignore raw source scan for hardcoded demo data
import pagesSrc from './pages/Pages.tsx?raw';
// @ts-ignore
import createSrc from './pages/Create.tsx?raw';
// @ts-ignore
import setupPageSrc from './pages/Setup.tsx?raw';
// @ts-ignore
import setupLibSrc from './lib/setup.ts?raw';
// @ts-ignore
import appSrc from './App.tsx?raw';

beforeEach(() => { applyLang('en'); localStorage.clear(); sessionStorage.clear(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('paste-link validation', () => {
  it('accepts a full https link', () => {
    expect(validatePropertyLink('https://example.com/listing/123'))
      .toEqual({ok: true, url: 'https://example.com/listing/123'});
  });
  it('adds https to www / bare domain links', () => {
    expect(validatePropertyLink('www.example.com/a')).toMatchObject({ok: true, url: 'https://www.example.com/a'});
    expect(validatePropertyLink('example.com/a?x=1')).toMatchObject({ok: true});
  });
  it('finds a link inside copied chat text and trims punctuation', () => {
    expect(validatePropertyLink('look at this https://example.com/house/9.'))
      .toEqual({ok: true, url: 'https://example.com/house/9'});
  });
  it('rejects empty, nonsense and non-web links with friendly codes', () => {
    expect(validatePropertyLink('  ')).toEqual({ok: false, error: 'empty'});
    expect(validatePropertyLink('not a link')).toEqual({ok: false, error: 'invalid'});
    expect(validatePropertyLink('hello')).toEqual({ok: false, error: 'invalid'});
    expect(validatePropertyLink('ftp://example.com/x')).toEqual({ok: false, error: 'notHttp'});
    expect(validatePropertyLink('javascript:alert(1)')).toEqual({ok: false, error: 'notHttp'});
  });
});

describe('PropertyLinkBox', () => {
  it('shows a friendly error for a bad link and does not start', () => {
    const onStart = vi.fn();
    render(<PropertyLinkBox onStart={onStart} onAlternative={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Paste property link/), {target: {value: 'hello'}});
    fireEvent.click(screen.getByRole('button', {name: /Start/}));
    expect(screen.getByRole('alert')).toHaveTextContent(/does not look like a property link/);
    expect(onStart).not.toHaveBeenCalled();
  });
  it('starts with the normalized link, and Clear empties the box', () => {
    const onStart = vi.fn();
    render(<PropertyLinkBox onStart={onStart} />);
    const input = screen.getByLabelText(/Paste property link/) as HTMLInputElement;
    fireEvent.change(input, {target: {value: 'www.example.com/house/1'}});
    expect(screen.getByText(/Link looks good/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Start/}));
    expect(onStart).toHaveBeenCalledWith('https://www.example.com/house/1');
    fireEvent.click(screen.getByRole('button', {name: /Clear/}));
    expect(input.value).toBe('');
  });
  it('Paste button reads the clipboard where allowed', async () => {
    Object.assign(navigator, {clipboard: {readText: vi.fn().mockResolvedValue('https://example.com/p/2')}});
    render(<PropertyLinkBox onStart={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', {name: /^Paste$/}));
    expect(await screen.findByDisplayValue('https://example.com/p/2')).toBeInTheDocument();
  });
  it('Paste button falls back with guidance when clipboard is denied', async () => {
    Object.assign(navigator, {clipboard: {readText: vi.fn().mockRejectedValue(new Error('denied'))}});
    render(<PropertyLinkBox onStart={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', {name: /^Paste$/}));
    expect(await screen.findByText(/did not allow reading the clipboard/)).toBeInTheDocument();
  });
  it('alternatives are wired', () => {
    const onAlternative = vi.fn();
    render(<PropertyLinkBox onStart={vi.fn()} onAlternative={onAlternative} />);
    fireEvent.click(screen.getByRole('button', {name: /Link blocked\? Paste the listing text/}));
    fireEvent.click(screen.getByRole('button', {name: /Upload a saved page/}));
    fireEvent.click(screen.getByRole('button', {name: /Enter details by hand/}));
    expect(onAlternative.mock.calls.map((c) => c[0])).toEqual(['paste', 'upload', 'manual']);
  });
  it('validation errors are in Urdu when Urdu is selected', () => {
    applyLang('ur');
    render(<PropertyLinkBox onStart={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/پراپرٹی کا لنک لگائیں/), {target: {value: 'hello'}});
    fireEvent.click(screen.getByRole('button', {name: /شروع کریں/}));
    expect(screen.getByRole('alert')).toHaveTextContent(/پراپرٹی کا لنک نہیں لگتا/);
    expect(document.documentElement.dir).toBe('rtl');
  });
});

describe('paste listing text summary', () => {
  const text = 'Beautiful 5 Marla House in DHA\nPrice: PKR 2.5 Crore\n4 Bedrooms, 3 Bathrooms\nCall 0300-1234567';
  it('reports only details present in the text', () => {
    const s = summarizePastedText(text);
    const keys = s.found.map((f) => f.key);
    expect(keys).toContain('price');
    expect(keys).toContain('bedrooms');
    expect(keys).toContain('bathrooms');
    expect(keys).toContain('area');
    expect(keys).toContain('phone');
    expect(s.words).toBeGreaterThan(10);
  });
  it('renders the found-details summary', () => {
    render(<PasteTextSummary text={text} />);
    expect(screen.getByText(/Found in your text/)).toBeInTheDocument();
    expect(screen.getByText(/PKR 2\.5 Crore/)).toBeInTheDocument();
  });
  it('says nothing is recognised for unrelated text', () => {
    render(<PasteTextSummary text="hello world this is nothing" />);
    expect(screen.getByText(/Nothing recognised yet/)).toBeInTheDocument();
  });
});

describe('profile completeness and setup detection', () => {
  it('blank profile is 0% and needs setup', () => {
    expect(profileCompleteness(emptyProfile()).percent).toBe(0);
    expect(needsSetup([])).toBe(true);
    expect(needsSetup([{name: '  '}])).toBe(true);
    expect(needsSetup([{name: 'My Company'}])).toBe(false);
  });
  it('counts filled fields and names the gaps', () => {
    const c = profileCompleteness({name: 'My Company', phones: ['0300'], logo_url: '/l.png'});
    expect(c.percent).toBe(38);
    expect(c.missing).toContain('whatsapp');
    expect(c.missing).not.toContain('logo');
  });
  it('indicator shows percent and a gentle logo/phone reminder', () => {
    render(<MemoryRouter><ProfileCompleteness profile={{name: 'My Company'}} /></MemoryRouter>);
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '13');
    expect(screen.getByText(/adding your logo and phone number/)).toBeInTheDocument();
  });
});

const tenTemplates = () => normalizeTemplates(
  Array.from({length: 10}, (_, i) => ({
    id: `style-${i + 1}`, name: `Style ${i + 1}`,
    description: `Description for style ${i + 1}.`,
    thumb_url: `https://example.com/thumb-${i + 1}.png`,
    layouts: ['a4', 'digital'],
    colors: {primary: '#111111', secondary: '#eeeeee', accent: '#c9a227'},
  })));

describe('templates normalization (10 styles)', () => {
  it('returns no styles when the API returns nothing (no silent fallback)', () => {
    expect(normalizeTemplates(null)).toEqual([]);
    expect(normalizeTemplates([])).toEqual([]);
    expect(normalizeTemplates({templates: []})).toEqual([]);
  });
  it('handles ten API styles, wrapped objects and duplicates', () => {
    expect(tenTemplates()).toHaveLength(10);
    expect(normalizeTemplates({templates: tenTemplates()})).toHaveLength(10);
    const dup = normalizeTemplates([{id: 'a'}, {id: 'a'}, {id: 'b'}]);
    expect(dup.map((x) => x.id)).toEqual(['a', 'b']);
    expect(dup[0].name).toBe('A');
    expect(dup[0].thumb_url).toBe('/api/templates/a/thumb');
    expect(dup[0].colors.primary).toBeTruthy();
  });
});

describe('templates rendering and live preview', () => {
  it('renders 10 styles with descriptions, default badge and set-default', () => {
    const onChange = vi.fn(); const onSetDefault = vi.fn();
    render(<TemplatePicker templates={tenTemplates()} value="style-2" defaultId="style-1"
      onChange={onChange} onSetDefault={onSetDefault} />);
    expect(screen.getAllByRole('radio')).toHaveLength(10);
    expect(screen.getByText('Description for style 7.')).toBeInTheDocument();
    expect(screen.getByText('Default')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', {name: 'Style 3'}));
    expect(onChange).toHaveBeenCalledWith('style-3');
    fireEvent.click(screen.getAllByRole('button', {name: 'Set as default'})[0]);
    expect(onSetDefault).toHaveBeenCalled();
  });
  it('live preview uses the user property and changes with the style', () => {
    const property = {fields: {
      title: {value: 'My Own House'}, price_currency: {value: 'PKR'},
      price_amount: {value: '100'}, city: {value: 'Lahore'}, bedrooms: {value: '4'},
    }, images: []};
    const list = tenTemplates();
    const {rerender} = render(<PropertyStylePreview property={property} tpl={list[0]} companyName="My Company" />);
    expect(screen.getByText('My Own House')).toBeInTheDocument();
    expect(screen.getByText('Style 1')).toBeInTheDocument();
    rerender(<PropertyStylePreview property={property} tpl={list[4]} companyName="My Company" />);
    expect(screen.getByText('Style 5')).toBeInTheDocument();
    expect(screen.getByText(/does not fetch the listing again/)).toBeInTheDocument();
  });
  it('preview without a property explains itself', () => {
    render(<PropertyStylePreview property={null} tpl={tenTemplates()[0]} />);
    expect(screen.getByText(/Add a property first/)).toBeInTheDocument();
  });
});

describe('setup wizard', () => {
  const callbacks = () => ({
    onSaveProfile: vi.fn(async (p: any) => ({...p, id: 'p1'})),
    onUploadLogo: vi.fn(async () => ({logo_url: '/logo.png'})),
    onStartLink: vi.fn(), onAlternative: vi.fn(), onFinish: vi.fn(), onSkip: vi.fn(),
  });

  it('only the company name is required; walks all three steps', async () => {
    const cb = callbacks();
    render(<SetupWizardView templates={tenTemplates()} callbacks={cb} />);
    expect(screen.getByText(/Step 1 of 3/)).toBeInTheDocument();
    // Empty name blocks with a friendly error, nothing saved.
    fireEvent.click(screen.getByRole('button', {name: /Save and continue/}));
    expect(await screen.findByRole('alert')).toHaveTextContent(/company name/);
    expect(cb.onSaveProfile).not.toHaveBeenCalled();
    // Name only is enough.
    fireEvent.change(screen.getByLabelText(/Company name/), {target: {value: 'My Company'}});
    fireEvent.click(screen.getByRole('button', {name: /Save and continue/}));
    expect(await screen.findByText(/Choose your default brochure style/)).toBeInTheDocument();
    expect(cb.onSaveProfile).toHaveBeenCalledWith(expect.objectContaining({name: 'My Company'}));
    expect(screen.getAllByRole('radio')).toHaveLength(10);
    fireEvent.click(screen.getByRole('radio', {name: 'Style 4'}));
    fireEvent.click(screen.getByRole('button', {name: /Save and continue/}));
    expect(await screen.findByText(/Add your first property/)).toBeInTheDocument();
    expect(cb.onSaveProfile).toHaveBeenLastCalledWith(
      expect.objectContaining({name: 'My Company', default_template: 'style-4'}));
    // Step 3: paste link + alternatives.
    fireEvent.change(screen.getByLabelText(/Paste property link/),
      {target: {value: 'https://example.com/house/1'}});
    fireEvent.click(screen.getByRole('button', {name: /Start/}));
    expect(cb.onStartLink).toHaveBeenCalledWith('https://example.com/house/1');
    fireEvent.click(screen.getByRole('button', {name: /Enter details by hand/}));
    expect(cb.onAlternative).toHaveBeenCalledWith('manual');
    fireEvent.click(screen.getByRole('button', {name: /Finish/}));
    expect(cb.onFinish).toHaveBeenCalled();
  });

  it('prefills an existing company name and can be skipped', () => {
    const cb = callbacks();
    render(<SetupWizardView initialProfile={{id: 'p9', name: 'Existing Co'}}
      templates={tenTemplates()} callbacks={cb} />);
    expect(screen.getByDisplayValue('Existing Co')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Skip for now/}));
    expect(cb.onSkip).toHaveBeenCalled();
  });

  it('shows completeness and the edit-later note', () => {
    render(<SetupWizardView templates={tenTemplates()} callbacks={callbacks()} />);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.getAllByText(/change all of this later in Company Profile/).length).toBeGreaterThan(0);
    expect(screen.getByText(/adding your logo and phone number/)).toBeInTheDocument();
  });
});

describe('no hardcoded demo/sample company data', () => {
  it('a new profile starts completely blank', () => {
    const p = emptyProfile();
    expect(p.name).toBe(''); expect(p.tagline).toBe(''); expect(p.whatsapp).toBe('');
    expect(p.email).toBe(''); expect(p.website).toBe(''); expect(p.address).toBe('');
    expect(p.phones).toEqual(['']); expect(p.social).toEqual({}); expect(p.logo_url).toBe('');
  });
  it('production frontend source has no sample company baked in', () => {
    for (const src of [pagesSrc, createSrc, setupPageSrc, setupLibSrc, appSrc]) {
      expect(src).not.toMatch(/sunrise/i);
      expect(src).not.toMatch(/fictional sample/i);
    }
  });
  it('demo data loads only on explicit, confirmed request', async () => {
    const onLoad = vi.fn(async () => ({}));
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    const {rerender} = render(<DemoDataButton onLoad={onLoad} />);
    expect(screen.getByText(/clearly labelled sample/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Load demo data'}));
    expect(onLoad).not.toHaveBeenCalled();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    rerender(<DemoDataButton onLoad={onLoad} />);
    fireEvent.click(screen.getByRole('button', {name: 'Load demo data'}));
    await vi.waitFor(() => expect(onLoad).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(screen.getByRole('button', {name: 'Load demo data'})).not.toBeDisabled());
  });
});

describe('i18n coverage for new strings', () => {
  it('Urdu covers every English key including setup/paste/templates', () => {
    const en = resources.en.translation as any;
    const ur = resources.ur.translation as any;
    Object.keys(en).forEach((k) => expect(ur[k], k).toBeTruthy());
    for (const k of ['pasteLinkTitle', 'setupTitle', 'altBlocked', 'loadDemo', 'livePreview']) {
      expect(en[k]).toBeTruthy(); expect(ur[k]).toBeTruthy(); expect(ur[k]).not.toBe(en[k]);
    }
  });
});
