import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {SlideViewer, slideSrc} from './components/slides';
import {TemplatePicker} from './components/setup';
import {normalizeTemplates, TEMPLATE_ENRICHMENT, DEFAULT_TEMPLATE_ID} from './lib/setup';
import {applyLang} from './lib/i18n';
// @ts-ignore raw source scan: the gallery tap must re-render in-browser
import createSrc from './pages/Create.tsx?raw';

const NEW_IDS = [
  'minimal-editorial', 'bold-poster', 'corporate-grid', 'soft-rounded',
  'dark-tech', 'magazine-asymmetric', 'split-screen', 'retro-geometric',
  'swiss-grid', 'organic-handmade', 'cinematic-fullbleed', 'infographic-flow',
  'luxury-classic', 'neo-brutalist', 'sidebar-navigator',
];
const gallery = () => normalizeTemplates(NEW_IDS.map((id) => ({
  id, thumb_url: `https://example.com/${id}.png`, layouts: ['a4', 'digital'],
})));
const pages = [1, 2, 3].map((n) => ({image_url: `https://example.com/slide-${n}.png`}));

beforeEach(() => { applyLang('en'); localStorage.clear(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('template gallery (visual cards)', () => {
  it('shows all 15 new styles with real thumbnail, name and best-for', () => {
    const onChange = vi.fn();
    const {container} = render(
      <TemplatePicker templates={gallery()} value={DEFAULT_TEMPLATE_ID} onChange={onChange} />);
    expect(screen.getAllByRole('radio')).toHaveLength(15);
    expect(Object.keys(TEMPLATE_ENRICHMENT)).toEqual(NEW_IDS);
    expect(screen.getByText(/Best for apartments and calm/)).toBeInTheDocument();
    expect(container.querySelector('[data-template-id="dark-tech"] img'))
      .toHaveAttribute('src', 'https://example.com/dark-tech.png');
    fireEvent.click(screen.getByRole('radio', {name: 'Dark Tech'}));
    expect(onChange).toHaveBeenCalledWith('dark-tech');
  });

  it('Urdu gallery shows Urdu names and best-for, RTL', () => {
    applyLang('ur');
    expect(document.documentElement.dir).toBe('rtl');
    render(<TemplatePicker templates={gallery()} value="minimal-editorial" onChange={() => {}} />);
    expect(screen.getByRole('radio', {name: 'سادہ ادارتی'})).toBeInTheDocument();
    expect(screen.getByText(/اپارٹمنٹس اور پرسکون/)).toBeInTheDocument();
  });

  it('server best-for fields (EN + Urdu) are consumed as-is', () => {
    const list = normalizeTemplates([{
      id: 'bold-poster', name: 'Bold Poster', best_for: 'Server best-for',
      best_for_ur: 'سرور کی تفصیل', gallery_thumb_url: '/api/templates/bold-poster/gallery-thumb',
    }]);
    expect(list[0].description).toBe('Server best-for');
    expect(list[0].description_ur).toBe('سرور کی تفصیل');
    expect(list[0].gallery_thumb_url).toContain('gallery-thumb');
  });

  it('tapping a style clears stale slides and re-renders at once (Create wiring)', () => {
    // No stacked preview images, no style dropdown.
    expect(createSrc).not.toContain('preview-style');
    expect(createSrc).toContain('<SlideViewer pages={pages} cacheKey={previewVersion} warnings={slideWarnings}/>');
    expect(createSrc).toContain('onChange={chooseStyle}');
    // Stale slides cleared + immediate fresh render with the new style's
    // own colours/font; queued if another job is busy.
    expect(createSrc).toContain("setPages([]);renderedKeyRef.current=''");
    expect(createSrc).toContain('renderPreview(id,nextEdit)');
    expect(createSrc).toContain('pendingStyleRef.current={id,nextEdit}');
    expect(createSrc).toContain('DEFAULT_TEMPLATE_ID');
  });
});

describe('slide viewer', () => {
  it('one large slide, counter, prev/next and thumbnail rail', () => {
    render(<SlideViewer pages={pages} cacheKey={1} />);
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 1 of 3');
    expect(screen.getByRole('button', {name: 'Previous slide'})).toBeDisabled();
    fireEvent.click(screen.getByRole('button', {name: 'Next slide'}));
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    fireEvent.click(screen.getByRole('button', {name: 'Go to slide 3'}));
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 3 of 3');
    expect(screen.getByRole('button', {name: 'Next slide'})).toBeDisabled();
    fireEvent.click(screen.getByRole('button', {name: 'Previous slide'}));
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    // Rail is a bottom strip on phone, a column on desktop.
    expect(screen.getByTestId('slide-rail').className).toContain('md:flex-col');
    expect(screen.getByTestId('slide-rail').className).toContain('overflow-x-auto');
  });

  it('keyboard arrows, Home and End move between slides', () => {
    render(<SlideViewer pages={pages} cacheKey={1} />);
    const stage = screen.getByTestId('slide-stage');
    fireEvent.keyDown(stage, {key: 'ArrowRight'});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    fireEvent.keyDown(stage, {key: 'End'});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 3 of 3');
    fireEvent.keyDown(stage, {key: 'ArrowLeft'});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    fireEvent.keyDown(stage, {key: 'Home'});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 1 of 3');
  });

  it('touch swipe moves between slides', () => {
    render(<SlideViewer pages={pages} cacheKey={1} />);
    const stage = screen.getByTestId('slide-stage');
    fireEvent.touchStart(stage, {touches: [{clientX: 220}]});
    fireEvent.touchEnd(stage, {changedTouches: [{clientX: 120}]});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    fireEvent.touchStart(stage, {touches: [{clientX: 120}]});
    fireEvent.touchEnd(stage, {changedTouches: [{clientX: 220}]});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 1 of 3');
    // A tiny movement is not a swipe.
    fireEvent.touchStart(stage, {touches: [{clientX: 200}]});
    fireEvent.touchEnd(stage, {changedTouches: [{clientX: 190}]});
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 1 of 3');
  });

  it('fullscreen button requests fullscreen on the viewer', async () => {
    const request = vi.fn(async () => {});
    (HTMLElement.prototype as any).requestFullscreen = request;
    render(<SlideViewer pages={pages} cacheKey={1} />);
    fireEvent.click(screen.getByRole('button', {name: /Full screen/}));
    expect(request).toHaveBeenCalled();
    delete (HTMLElement.prototype as any).requestFullscreen;
  });

  it('a fresh render busts the image cache and restarts at slide 1', async () => {
    expect(slideSrc({image_url: '/api/brochures/1/preview/1'}, 7))
      .toBe('/api/brochures/1/preview/1?v=7');
    expect(slideSrc({image_url: '/api/x?a=1'}, 7)).toBe('/api/x?a=1&v=7');
    expect(slideSrc({image_url: 'data:image/png;base64,AAA'}, 7)).toBe('data:image/png;base64,AAA');
    const {rerender} = render(<SlideViewer pages={pages} cacheKey={1} />);
    fireEvent.click(screen.getByRole('button', {name: 'Next slide'}));
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 2 of 3');
    rerender(<SlideViewer pages={pages} cacheKey={2} />);
    expect(screen.getByTestId('slide-counter')).toHaveTextContent('Slide 1 of 3');
    await waitFor(() => {
      const stageImg = screen.getByTestId('slide-stage').querySelector('img');
      expect(stageImg?.getAttribute('src')).toContain('v=2');
    });
  });

  it('Urdu RTL: counter in Urdu and ArrowLeft goes to the next slide', () => {
    applyLang('ur');
    render(<SlideViewer pages={pages} cacheKey={1} />);
    expect(screen.getByTestId('slide-counter').textContent).toContain('سلائیڈ');
    fireEvent.keyDown(screen.getByTestId('slide-stage'), {key: 'ArrowLeft'});
    expect(screen.getByTestId('slide-counter').textContent).toMatch(/2|۲/);
    fireEvent.keyDown(screen.getByTestId('slide-stage'), {key: 'ArrowRight'});
    expect(screen.getByTestId('slide-counter').textContent).toMatch(/1|۱/);
  });
});

describe('print-time photo warnings wiring', () => {
  const warnings = [{code: 'watermark_still_present',
    message: 'A photo in this brochure still has a logo/watermark.'}];
  it('SlideViewer shows warnings as an alert before download/print', () => {
    render(<SlideViewer pages={pages} cacheKey={1} warnings={warnings} />);
    const banner = screen.getByTestId('brochure-photo-warnings');
    expect(banner).toHaveAttribute('role', 'alert');
    expect(banner.textContent).toContain('still has a logo/watermark');
  });
  it('no warnings -> no banner; warnings show even with no pages', () => {
    const {rerender} = render(<SlideViewer pages={pages} cacheKey={1} />);
    expect(screen.queryByTestId('brochure-photo-warnings')).toBeNull();
    rerender(<SlideViewer pages={[]} cacheKey={1} warnings={warnings} />);
    expect(screen.getByTestId('brochure-photo-warnings')).toBeInTheDocument();
  });
  it('Create passes API photo_warnings into both slide viewers', () => {
    // Preview response is the freshest source; property payload is the
    // pre-preview fallback. Both Choose-design and Download viewers
    // receive them, plus a banner when no preview pages exist yet.
    expect(createSrc).toContain('setPhotoWarnings(d.photo_warnings||[])');
    expect(createSrc).toContain('setPhotoWarnings(p.photo_warnings||[])');
    expect(createSrc).toContain(
      'const slideWarnings=photoWarnings??property?.photo_warnings??[]');
    expect(createSrc.split('warnings={slideWarnings}')).toHaveLength(3);
    expect(createSrc).toContain('photoWarningBanner');
  });
});
