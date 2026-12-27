import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {
  MAX_SCREENSHOTS, cleanOcrText, mergeScreenshotTexts, needsUrduRetry,
  ocrTextScore, screenshotFilesFromClipboard, screenshotProblem,
} from './lib/screenshots';
import {applyLang} from './lib/i18n';

const ocrMock = vi.fn();
vi.mock('./lib/ocr', () => ({ocrImage: (...a: any[]) => ocrMock(...a)}));

import {ScreenshotOcrPanel} from './components/ocr';

beforeEach(() => { applyLang('en'); localStorage.clear(); ocrMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

const shot = (name: string) => new File(['x'], name, {type: 'image/png'});

describe('mergeScreenshotTexts', () => {
  it('keeps order, drops repeated overlap lines once, never invents', () => {
    const merged = mergeScreenshotTexts([
      '5 Marla House for Sale\nPrice: PKR 1.5 Crore\n3 bedrooms',
      'Price: PKR 1.5 Crore\n3 bedrooms\nBathrooms: 2\nKitchen: 1',
      '',
      'Bathrooms: 2\nSolar system installed',
    ]);
    expect(merged.split('\n')).toEqual([
      '5 Marla House for Sale', 'Price: PKR 1.5 Crore', '3 bedrooms',
      'Bathrooms: 2', 'Kitchen: 1', 'Solar system installed',
    ]);
  });
  it('does not de-duplicate short spec-grid values', () => {
    const merged = mergeScreenshotTexts(['Bedrooms\n3', 'Bathrooms\n3']);
    expect(merged.split('\n')).toEqual(['Bedrooms', '3', 'Bathrooms', '3']);
  });
  it('handles Urdu lines and empty input', () => {
    expect(mergeScreenshotTexts([])).toBe('');
    expect(mergeScreenshotTexts(['قیمت: 1.5 کروڑ', 'قیمت: 1.5 کروڑ\nکمرے: 3']))
      .toBe('قیمت: 1.5 کروڑ\nکمرے: 3');
  });
});

describe('screenshotFilesFromClipboard', () => {
  it('extracts pasted image items', () => {
    const file = shot('image.png');
    const files = screenshotFilesFromClipboard({
      items: [{kind: 'file', type: 'image/png', getAsFile: () => file},
              {kind: 'string', type: 'text/plain', getAsFile: () => null}],
      files: [],
    });
    expect(files).toEqual([file]);
  });
  it('falls back to the files list and ignores text pastes', () => {
    const file = shot('a.jpg');
    expect(screenshotFilesFromClipboard({items: [], files: [file] as any})).toEqual([file]);
    expect(screenshotFilesFromClipboard({
      items: [{kind: 'string', type: 'text/plain', getAsFile: () => null}], files: [],
    })).toEqual([]);
    expect(screenshotFilesFromClipboard(null)).toEqual([]);
  });
});

describe('screenshotProblem', () => {
  it('flags non-images and oversized pictures, accepts normal screenshots', () => {
    expect(screenshotProblem(shot('a.png'))).toBeNull();
    expect(screenshotProblem(new File(['x'], 'notes.txt', {type: 'text/plain'}))).toBe('notImage');
    const big = new File(['x'], 'big.png', {type: 'image/png'});
    Object.defineProperty(big, 'size', {value: 16 * 1024 * 1024});
    expect(screenshotProblem(big)).toBe('tooLarge');
    expect(MAX_SCREENSHOTS).toBeGreaterThan(1);
  });
});

describe('multi-screenshot panel', () => {
  it('uploads several screenshots, OCRs each, removes one, hands over the rest in order', async () => {
    ocrMock.mockImplementation(async (file: File) =>
      file.name === 'one.png' ? 'House for sale, PKR 1.5 Crore' : 'Bathrooms: 2, Kitchen: 1');
    const onUseTexts = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={onUseTexts} />);
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [shot('one.png'), shot('two.png'), shot('three.png')]}});
    expect(await screen.findByText(/3 screenshot\(s\) added/)).toBeTruthy();
    await waitFor(() => expect(ocrMock).toHaveBeenCalledTimes(3));
    const boxes = await screen.findAllByLabelText(/Words we found in screenshot/);
    expect(boxes).toHaveLength(3);
    fireEvent.click(screen.getByRole('button', {name: /Remove screenshot 2/}));
    await waitFor(() => expect(screen.getByText(/2 screenshot\(s\) added/)).toBeTruthy());
    fireEvent.click(screen.getByRole('button', {name: /Use these words/}));
    expect(onUseTexts).toHaveBeenCalledWith([
      'House for sale, PKR 1.5 Crore', 'Bathrooms: 2, Kitchen: 1',
    ]);
  });

  it('pasting screenshots accumulates them one after another', async () => {
    ocrMock.mockImplementation(async (file: File) => `words from ${file.name}`);
    const onUseTexts = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={onUseTexts} />);
    const paste = (name: string) => {
      const file = shot(name);
      fireEvent.paste(window, {clipboardData: {
        items: [{kind: 'file', type: 'image/png', getAsFile: () => file}], files: [],
      }});
    };
    paste('first.png');
    expect(await screen.findByText(/1 screenshot\(s\) added/)).toBeTruthy();
    paste('second.png');
    expect(await screen.findByText(/2 screenshot\(s\) added/)).toBeTruthy();
    await waitFor(() => expect(ocrMock).toHaveBeenCalledTimes(2));
    await screen.findAllByLabelText(/Words we found in screenshot/);
    fireEvent.click(screen.getByRole('button', {name: /Use these words/}));
    expect(onUseTexts).toHaveBeenCalledWith(['words from first.png', 'words from second.png']);
  });

  it('a text paste is not hijacked', async () => {
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}} />);
    fireEvent.paste(window, {clipboardData: {
      items: [{kind: 'string', type: 'text/plain', getAsFile: () => null}], files: [],
    }});
    expect(screen.queryByText(/screenshot\(s\) added/)).toBeNull();
    expect(ocrMock).not.toHaveBeenCalled();
  });

  it('one unreadable screenshot is reported honestly and the rest still proceed', async () => {
    ocrMock.mockImplementation(async (file: File) => {
      if (file.name === 'bad.png') throw new Error('ocr failed');
      if (file.name === 'blank.png') return '';
      return '5 Marla house, PKR 1.5 Crore, 3 bedrooms';
    });
    const onUseTexts = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={onUseTexts} />);
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [shot('good.png'), shot('bad.png'), shot('blank.png')]}});
    expect(await screen.findByText(/could not be read\. Remove it/)).toBeTruthy();
    expect(await screen.findByText(/No words could be read from this screenshot/)).toBeTruthy();
    expect(await screen.findByText(/2 screenshot\(s\) could not be read\. You can continue/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {name: /Use these words/}));
    expect(onUseTexts).toHaveBeenCalledWith(['5 Marla house, PKR 1.5 Crore, 3 bedrooms']);
  });

  it('non-image files get a per-file error and are never OCRd', async () => {
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}} />);
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [new File(['x'], 'notes.txt', {type: 'text/plain'})]}});
    expect(await screen.findByText(/not a picture/)).toBeTruthy();
    expect(ocrMock).not.toHaveBeenCalled();
    expect((screen.getByRole('button', {name: /Use these words/}) as HTMLButtonElement).disabled)
      .toBe(true);
  });
});

describe('cleanOcrText / English-first policy', () => {
  // Exact old eng+urd OCR of Waleed's Zameen screenshot (2026-12-27).
  const garbage = [
    '٠د MARLA HOUSE FOR SALE IN THE HEART OF LAHORE! J ©',
    '۔_۔-۔۱۱٭ب٢:۱۱ٹکجج چو و و وو ہبؤ سے PIE =',
    'CF ےآ PKR 2.75 Crore',
    '۱ کے 1 ۳۴ A © Education Town, Lahore >',
    'TERM CL 3',
    'نون 3 | nS PKR273Lakh/mo  PKR8250Lakh',
    'i J 14 E Bi ۱ | تچ 85 68٥:  5دا8دامنح 585۱۷۵۷۰',
    'نچ ھت چا کے : 0 7 <£ =n cp CBSDeveloper',
    'Nr i 3 5 فان کس A Samee Ullah',
    'داد 2 Report this property © Safety tips',
  ].join('\n');
  it('rejects Urdu-script garbage, loan figures and chrome from English shots', () => {
    const cleaned = cleanOcrText(garbage);
    expect(cleaned).toContain('PKR 2.75 Crore');
    expect(cleaned).toContain('Education Town, Lahore');
    expect(cleaned).toContain('CBS Developer');
    expect(cleaned).toContain('Samee Ullah');
    expect(cleaned).not.toContain('Lakh/mo');
    expect(cleaned).not.toContain('TERM CL');
    expect(cleaned).not.toContain('Report this property');
    expect(/[\u0600-\u06FF]/.test(cleaned)).toBe(false);
  });
  it('photo-gallery garbage cleans to honestly empty', () => {
    const gallery = '| Ch yy LL ] y ro.\n- pli = . Bi ow i jo 0 | h\n= x. dat | 7 | | i 3 We Poe MW';
    expect(cleanOcrText(gallery)).toBe('');
    expect(ocrTextScore(gallery)).toBe(0);
    expect(needsUrduRetry(gallery)).toBe(true);
  });
  it('keeps real Urdu and does not retry readable English', () => {
    const urdu = 'قیمت: 2.75 کروڑ\n5 مرلہ مکان برائے فروخت لاہور';
    expect(cleanOcrText(urdu)).toContain('کروڑ');
    expect(needsUrduRetry(urdu)).toBe(false);
    const english = 'Details\nBedrooms 6 Beds Bathrooms 5 Baths\nArea 5 Marla';
    expect(cleanOcrText(english)).toContain('Bedrooms 6 Beds');
    expect(needsUrduRetry(english)).toBe(false);
  });
  it('icon digits do not become bedroom counts', () => {
    expect(cleanOcrText('2 Bedrooms 6 Beds #5 Bathrooms 5 Baths'))
      .toBe('Bedrooms 6 Beds Bathrooms 5 Baths');
    expect(cleanOcrText('Bedrooms: 6 Bathrooms: 5')).toContain('Bedrooms: 6');
  });
});

describe('screenshot language default', () => {
  it('reads English first by default; Urdu only when selected', async () => {
    ocrMock.mockImplementation(async () => '5 Marla house, PKR 1.5 Crore');
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}} />);
    const english = screen.getByRole('button', {name: 'English'});
    expect(english.getAttribute('aria-pressed')).toBe('true');
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [shot('en.png')]}});
    await waitFor(() => expect(ocrMock).toHaveBeenCalled());
    expect(ocrMock.mock.calls[0][1]).toBe('eng');
    fireEvent.click(screen.getByRole('button', {name: 'Urdu'}));
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [shot('ur.png')]}});
    await waitFor(() => expect(ocrMock).toHaveBeenCalledTimes(2));
    expect(ocrMock.mock.calls[1][1]).toBe('urd');
  });
});
