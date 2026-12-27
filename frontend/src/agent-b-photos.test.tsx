import {render, screen, fireEvent, waitFor} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {applyLang, resources} from './lib/i18n';
import {ROOM_LABELS, roomLabelKey} from './lib/photos';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  pollJob: vi.fn(),
}));
const ocrMock = vi.fn();
vi.mock('./lib/ocr', () => ({
  ocrImage: (...a: any[]) => ocrMock(...a),
  ocrImageDetailed: async (...a: any[]) => ({
    text: await ocrMock(...a),
    boxes: [{x: 10, y: 10, w: 80, h: 20, text: 'House'}],
  }),
}));

import {ScreenshotOcrPanel} from './components/ocr';
import {RoomLabelSelect} from './components/photos';

beforeEach(() => { applyLang('en'); localStorage.clear(); apiMock.mockReset(); ocrMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); });

describe('room labels EN/Urdu', () => {
  it('every label has an English and an Urdu name', () => {
    for (const label of ROOM_LABELS) {
      const key = roomLabelKey(label);
      expect((resources.en.translation as any)[key]).toBeTruthy();
      expect((resources.ur.translation as any)[key]).toBeTruthy();
      expect((resources.ur.translation as any)[key])
        .not.toBe((resources.en.translation as any)[key]);
    }
  });

  it('relabel dropdown offers all labels and reports the choice', () => {
    const onChange = vi.fn();
    render(<RoomLabelSelect value="other" onChange={onChange} />);
    const select = screen.getByLabelText(/Room label/) as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual([...ROOM_LABELS]);
    fireEvent.change(select, {target: {value: 'kitchen'}});
    expect(onChange).toHaveBeenCalledWith('kitchen');
  });

  it('dropdown labels switch to Urdu', () => {
    applyLang('ur');
    render(<RoomLabelSelect value="front" onChange={() => {}} />);
    expect(screen.getByRole('option', {name: /سامنے/})).toBeTruthy();
  });
});

describe('screenshot photo review grid', () => {
  it('detects photos, lets the user reject one, sends files + kept crops', async () => {
    ocrMock.mockResolvedValue('5 Marla House, PKR 1.5 Crore, 3 bedrooms');
    apiMock.mockImplementation(async (path: string) => {
      if (path === '/extract/screenshot-photos/detect') {
        return {screenshots: [{index: 0, width: 1280, height: 900, candidates: [
          {bbox: {x: 24, y: 90, w: 760, h: 560}, confidence: 0.91,
           suggested: true, thumb_data_url: 'data:image/jpeg;base64,AA=='},
          {bbox: {x: 800, y: 90, w: 300, h: 220}, confidence: 0.62,
           suggested: true, thumb_data_url: 'data:image/jpeg;base64,AA=='},
          {bbox: {x: 800, y: 540, w: 300, h: 70}, confidence: 0.4,
           suggested: false, thumb_data_url: 'data:image/jpeg;base64,AA=='},
        ]}]};
      }
      throw new Error('unexpected ' + path);
    });
    const onUseScreenshots = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}}
      onUseScreenshots={onUseScreenshots} />);
    const file = new File(['x'], 'listing.png', {type: 'image/png'});
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [file]}});
    // Review grid: 3 candidates, suggested ones pre-kept, junk unchecked.
    const keeps = await screen.findAllByLabelText(/Keep this photo/);
    expect(keeps).toHaveLength(3);
    expect((keeps[0] as HTMLInputElement).checked).toBe(true);
    expect((keeps[2] as HTMLInputElement).checked).toBe(false);
    expect(screen.getByText(/91%/)).toBeTruthy();
    // Reject the thumbnail too, keep only the hero.
    fireEvent.click(screen.getAllByRole('button', {name: /Reject photo/})[1]);
    await waitFor(() =>
      expect((screen.getAllByLabelText(/Keep this photo/)[1] as HTMLInputElement)
        .checked).toBe(false));
    fireEvent.click(screen.getByRole('button', {name: /Use these words/}));
    expect(onUseScreenshots).toHaveBeenCalledTimes(1);
    const payload = onUseScreenshots.mock.calls[0][0];
    expect(payload).toHaveLength(1);
    expect(payload[0].file).toBe(file);
    expect(payload[0].text).toContain('PKR 1.5 Crore');
    expect(payload[0].acceptedCrops).toEqual([
      {bbox: {x: 24, y: 90, w: 760, h: 560}, confidence: 0.91}]);
  });

  it('gallery screenshot with no words can still be used for its photos', async () => {
    ocrMock.mockResolvedValue('');
    apiMock.mockResolvedValue({screenshots: [{index: 0, width: 800, height: 600,
      candidates: [{bbox: {x: 0, y: 0, w: 800, h: 600}, confidence: 0.88,
        suggested: true, thumb_data_url: 'data:image/jpeg;base64,AA=='}]}]});
    const onUseScreenshots = vi.fn();
    render(<ScreenshotOcrPanel busy={false} onUseTexts={() => {}}
      onUseScreenshots={onUseScreenshots} />);
    fireEvent.change(screen.getByLabelText(/Choose screenshots/),
      {target: {files: [new File(['x'], 'gallery.png', {type: 'image/png'})]}});
    await screen.findAllByLabelText(/Keep this photo/);
    const use = screen.getByRole('button', {name: /Use these/});
    expect((use as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(use);
    expect(onUseScreenshots.mock.calls[0][0][0].acceptedCrops).toHaveLength(1);
  });
});
