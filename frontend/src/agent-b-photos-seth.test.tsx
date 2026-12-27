import {render, screen, fireEvent, waitFor, act} from '@testing-library/react';
import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest';
import {useState} from 'react';
import {applyLang} from './lib/i18n';
import {
  PHOTO_LABELS, findDuplicateGroups, movePhoto, normalizeCover,
  removeDuplicates, removePhoto, reorderPhoto, setCoverPhoto,
  setPhotoIncluded, setPhotoLabel, type ArrangePhoto,
} from './lib/photo-arrange';
import {detectPhotoRegions, extractScreenshotPhotos} from './lib/screenshots';

const apiMock = vi.fn();
vi.mock('./lib/api', () => ({
  api: (...a: any[]) => apiMock(...a),
  errToast: vi.fn(),
  getToken: () => 'test-token',
  apiBase: () => '/api',
  getServerUrl: () => '',
  pollJob: vi.fn(),
}));

import {PhotoArrangePanel} from './components/photo-arrange';
import {ScreenshotPhotosPanel} from './components/screenshot-photos';
import {BrushMaskEditor, BrochureCleanToggle, ImageCleanPanel, emptyCleanState} from './components/clean';

beforeEach(() => { applyLang('en'); localStorage.clear(); apiMock.mockReset(); });
afterEach(() => { applyLang('en'); vi.restoreAllMocks(); vi.useRealTimers(); });

const photos = (): ArrangePhoto[] => [
  {id: 1, url: '/a.jpg', is_main: true, included: true, label: 'front', content_hash: 'aaa'},
  {id: 2, url: '/b.jpg', included: true, content_hash: 'bbb'},
  {id: 3, url: '/c.jpg', included: true, content_hash: 'ccc'},
];
const covers = (list: ArrangePhoto[]) => list.filter((p) => p.is_main).map((p) => p.id);

describe('photo arrange logic', () => {
  it('exactly one cover: repairs none/multiple/excluded covers', () => {
    expect(covers(normalizeCover(photos().map((p) => ({...p, is_main: false}))))).toEqual([1]);
    expect(covers(normalizeCover(photos().map((p) => ({...p, is_main: true}))))).toEqual([1]);
    const excludedCover = photos();
    excludedCover[0].included = false;
    expect(covers(normalizeCover(excludedCover))).toEqual([2]);
    expect(normalizeCover([])).toEqual([]);
  });

  it('deleting the cover promotes the next included photo', () => {
    expect(covers(removePhoto(photos(), 1))).toEqual([2]);
    const list = photos();
    list[1].included = false;
    expect(covers(removePhoto(list, 1))).toEqual([3]);
    expect(removePhoto(photos(), 99)).toHaveLength(3);
  });

  it('excluding the cover promotes next; setting cover includes it', () => {
    expect(covers(setPhotoIncluded(photos(), 1, false))).toEqual([2]);
    const list = setPhotoIncluded(photos(), 3, false);
    const covered = setCoverPhoto(list, 3);
    expect(covers(covered)).toEqual([3]);
    expect(covered.find((p) => p.id === 3)?.included).toBe(true);
  });

  it('move and drag-reorder keep sort_order and cover', () => {
    const moved = movePhoto(photos(), 3, -1);
    expect(moved.map((p) => p.id)).toEqual([1, 3, 2]);
    expect(moved.map((p) => p.sort_order)).toEqual([0, 1, 2]);
    expect(movePhoto(photos(), 1, -1).map((p) => p.id)).toEqual([1, 2, 3]);
    expect(reorderPhoto(photos(), 1, 3).map((p) => p.id)).toEqual([2, 3, 1]);
    expect(covers(reorderPhoto(photos(), 1, 3))).toEqual([1]);
  });

  it('labels: all eleven rooms, clearing works, caption untouched', () => {
    expect(PHOTO_LABELS).toEqual(['front', 'lounge', 'bedroom', 'kitchen', 'bathroom',
      'dining', 'study', 'terrace', 'garden', 'parking', 'other']);
    const list = photos();
    list[1].caption = 'Sunny corner';
    const labelled = setPhotoLabel(list, 2, 'kitchen');
    expect(labelled[1].label).toBe('kitchen');
    expect(labelled[1].caption).toBe('Sunny corner');
    expect(setPhotoLabel(labelled, 2, '')[1].label).toBeUndefined();
  });

  it('duplicates by hash, resized link and near phash; removal keeps cover copy', () => {
    const list: ArrangePhoto[] = [
      {id: 1, url: 'https://x.pk/p.jpg?w=800', included: true, content_hash: 'same'},
      {id: 2, url: '/other.jpg', is_main: true, included: true, content_hash: 'same'},
      {id: 3, url: 'https://x.pk/p.jpg?w=1600&utm_source=a', included: true, content_hash: 'diff'},
      {id: 4, url: '/d.jpg', included: true, phash: 'ffffffffffffffff'},
      {id: 5, url: '/e.jpg', included: true, phash: 'fffffffffffffffe'},
      {id: 6, url: '/f.jpg', included: true, phash: '0000000000000000'},
    ];
    const groups = findDuplicateGroups(list);
    const dupIds = groups.flatMap((g) => g.duplicates.map((p) => p.id)).sort();
    expect(dupIds).toContain(5);
    expect(dupIds).not.toContain(6);
    expect(dupIds).not.toContain(2); // cover copy is kept
    const cleaned = removeDuplicates(list);
    expect(cleaned.map((p) => p.id)).toContain(2);
    expect(covers(cleaned)).toEqual([2]);
    expect(cleaned).toHaveLength(list.length - dupIds.length);
  });
});

function ArrangeHarness({initial, onPatch, onDelete}: any) {
  const [list, setList] = useState<ArrangePhoto[]>(initial);
  return <PhotoArrangePanel photos={list} onChange={setList}
    onPatch={onPatch} onDelete={onDelete} />;
}

describe('PhotoArrangePanel', () => {
  it('move buttons, cover, label, include and delete-with-promotion work', () => {
    const onPatch = vi.fn(); const onDelete = vi.fn();
    render(<ArrangeHarness initial={photos()} onPatch={onPatch} onDelete={onDelete} />);
    expect(screen.getByText('Cover photo')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', {name: /Move Photo 3 earlier/}));
    const order = [...document.querySelectorAll('[data-photo-id]')]
      .map((el) => el.getAttribute('data-photo-id'));
    expect(order).toEqual(['1', '3', '2']);

    // After the move, photo id 2 sits in position 3.
    fireEvent.change(screen.getByLabelText(/Label for Photo 3/), {target: {value: 'bedroom'}});
    expect(onPatch).toHaveBeenCalledWith(expect.objectContaining({id: 2}), {label: 'bedroom'});

    fireEvent.click(screen.getByRole('button', {name: /Make Bedroom the cover photo/}));
    expect(screen.getByRole('button', {name: /Make Bedroom the cover photo/}))
      .toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByLabelText(/Include Bedroom in the brochure/));
    // Cover was excluded -> next included photo (front) is cover again.
    expect(screen.getByRole('button', {name: /Make Front the cover photo/}))
      .toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', {name: /Delete Front/}));
    expect(onDelete).toHaveBeenCalledWith(expect.objectContaining({id: 1}), expect.any(Array));
    expect(document.querySelectorAll('[data-photo-id]')).toHaveLength(2);
    expect(screen.getByText(/next photo is now the cover/)).toBeInTheDocument();
  });

  it('drag reorder moves the dragged photo', () => {
    render(<ArrangeHarness initial={photos()} />);
    const items = document.querySelectorAll('[data-photo-id]');
    const dt = {setData: vi.fn(), getData: () => '3', effectAllowed: ''};
    fireEvent.dragStart(items[2], {dataTransfer: dt});
    fireEvent.dragOver(items[0], {dataTransfer: dt});
    fireEvent.drop(items[0], {dataTransfer: dt});
    const order = [...document.querySelectorAll('[data-photo-id]')]
      .map((el) => el.getAttribute('data-photo-id'));
    expect(order).toEqual(['3', '1', '2']);
  });

  it('duplicate warning and one-tap removal', () => {
    const list = photos();
    list.push({id: 4, url: '/a2.jpg', included: true, content_hash: 'aaa'});
    render(<ArrangeHarness initial={list} />);
    expect(screen.getByText(/duplicate photo\(s\) found/)).toBeInTheDocument();
    expect(screen.getByText('Duplicate')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Remove duplicates'}));
    expect(document.querySelectorAll('[data-photo-id]')).toHaveLength(3);
    expect(screen.queryByText(/duplicate photo\(s\) found/)).toBeNull();
  });
});

// --- Screenshot photos -----------------------------------------------------

function pixelsWithPhoto() {
  const width = 200, height = 200;
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const o = (y * width + x) * 4;
      const inPhoto = x >= 20 && x < 180 && y >= 40 && y < 140;
      if (inPhoto) { // colourful, varied "photo"
        data[o] = (x * 7) % 255; data[o + 1] = (y * 5) % 255; data[o + 2] = ((x + y) * 3) % 255;
      } else { // flat white page
        data[o] = data[o + 1] = data[o + 2] = 250;
      }
      data[o + 3] = 255;
    }
  }
  return {data, width, height};
}

describe('screenshot photo regions', () => {
  it('finds the large photo area, ignores flat page background', () => {
    const regions = detectPhotoRegions(pixelsWithPhoto());
    expect(regions).toHaveLength(1);
    expect(regions[0].x).toBeCloseTo(0.1, 1);
    expect(regions[0].y).toBeCloseTo(0.2, 1);
    expect(regions[0].w).toBeGreaterThan(0.7);
    expect(regions[0].h).toBeGreaterThan(0.4);
  });

  it('flat screenshot yields no regions (honest empty)', () => {
    const width = 100, height = 100;
    const data = new Uint8ClampedArray(width * height * 4).fill(250);
    expect(detectPhotoRegions({data, width, height})).toEqual([]);
    expect(detectPhotoRegions({data: [], width: 0, height: 0} as any)).toEqual([]);
  });

  it('server route: POSTs multipart to /screenshots/photos with auth', async () => {
    const fetchImpl = vi.fn(async () => ({
      ok: true, status: 200,
      json: async () => ({photos: [{id: 9, url: '/api/images/9/file'}]}),
    })) as any;
    const file = new File(['x'], 'shot.png', {type: 'image/png'});
    const result = await extractScreenshotPhotos(file, {
      propertyId: 42, fetchImpl, apiBaseUrl: '/api', token: 'tok',
    });
    expect(fetchImpl).toHaveBeenCalledWith('/api/screenshots/photos', expect.objectContaining({
      method: 'POST', headers: {Authorization: 'Bearer tok'},
    }));
    const body = fetchImpl.mock.calls[0][1].body as FormData;
    expect(body.get('property_id')).toBe('42');
    expect(body.get('file')).toBeTruthy();
    expect(result.source).toBe('server');
    expect(result.photos).toHaveLength(1);
  });

  it('404 from server falls back to device crop; failure is honest', async () => {
    const fetchImpl = vi.fn(async () => ({ok: false, status: 404, json: async () => ({})})) as any;
    const file = new File(['x'], 'shot.png', {type: 'image/png'});
    const blob = new Blob(['jpg'], {type: 'image/jpeg'});
    const cut = await extractScreenshotPhotos(file, {
      fetchImpl, apiBaseUrl: '/api', token: '',
      cropImpl: async () => [{blob, region: {x: 0, y: 0, w: 0.5, h: 0.5, score: 0.9}}],
    });
    expect(cut.source).toBe('device');
    expect(cut.photos[0].blob).toBe(blob);
    expect(cut.message).toMatch(/cut out of the screenshot on this device/);

    const none = await extractScreenshotPhotos(file, {
      fetchImpl, apiBaseUrl: '/api', token: '',
      cropImpl: async () => { throw new Error('no canvas'); },
    });
    expect(none.source).toBe('none');
    expect(none.photos).toEqual([]);
    expect(none.message).toMatch(/not available on this server yet/);
  });

  it('panel hands found photos to the parent and shows the message', async () => {
    const onPhotos = vi.fn();
    const extractImpl = vi.fn(async () => ({
      source: 'server' as const,
      photos: [{id: 1, url: '/p.jpg'}],
      message: '1 photo(s) taken from the screenshot. Check them below.',
      messageKey: 'screenshotPhotosFound',
    }));
    render(<ScreenshotPhotosPanel propertyId={3} onPhotos={onPhotos} extractImpl={extractImpl as any} />);
    fireEvent.change(screen.getByLabelText('Choose screenshot'), {
      target: {files: [new File(['x'], 's.png', {type: 'image/png'})]},
    });
    await waitFor(() => expect(onPhotos).toHaveBeenCalled());
    expect(screen.getByText(/taken from the screenshot/)).toBeInTheDocument();
  });
});

// --- Watermark / clean panel ----------------------------------------------

const cleanImg = (over: any = {}) => ({
  id: 7, url: '/api/images/7/file', thumb_url: '/api/images/7/thumb',
  clean_status: 'none', rights_status: 'unknown', auto_clean: true, ...over,
});
const renderPanel = (img: any, over: any = {}) => render(
  <ImageCleanPanel img={img} lang="en" autoCleanAll
    state={emptyCleanState()} onState={vi.fn()} onImageChange={vi.fn()} {...over} />);

describe('clean rights gate', () => {
  it('all clean actions disabled until the rights box is ticked', async () => {
    apiMock.mockResolvedValue({status: 'pending', image: cleanImg({clean_status: 'pending'})});
    renderPanel(cleanImg());
    const cleanBtn = screen.getByRole('button', {name: /^Clean this photo$/});
    expect(cleanBtn).toBeDisabled();
    fireEvent.click(cleanBtn);
    expect(apiMock).not.toHaveBeenCalledWith('/images/7/clean', expect.anything());

    fireEvent.click(screen.getByLabelText(/I own this photo or have permission/));
    expect(cleanBtn).not.toBeDisabled();
    fireEvent.click(cleanBtn);
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7/clean',
      expect.objectContaining({body: JSON.stringify({confirm_rights: true})})));
  });

  it('already-confirmed rights pre-tick the box; unticking re-gates', () => {
    renderPanel(cleanImg({rights_status: 'own', rights_confirmed: true}));
    const box = screen.getByLabelText(/I own this photo or have permission/) as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(screen.getByRole('button', {name: /^Clean this photo$/})).not.toBeDisabled();
    fireEvent.click(box);
    expect(screen.getByRole('button', {name: /^Clean this photo$/})).toBeDisabled();
  });

  it('flagged: Use cleaned gated, Use original always available', async () => {
    apiMock.mockResolvedValue({});
    renderPanel(cleanImg({
      clean_status: 'flagged', clean_confidence: 0.5,
      cleaned_url: '/c.jpg', original_url: '/o.jpg',
    }));
    expect(screen.getByRole('button', {name: /Use cleaned photo/})).toBeDisabled();
    expect(screen.getByRole('button', {name: /Use original photo/})).not.toBeDisabled();
    // Before/after slider + toggle present.
    expect(screen.getByLabelText(/Compare before and after/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: 'Before'}));
    expect(screen.getByRole('button', {name: 'Before'})).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByLabelText(/I own this photo or have permission/));
    fireEvent.click(screen.getByRole('button', {name: /Use cleaned photo/}));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7/use-cleaned', expect.anything()));
    // Rights confirmed on the server first (checkbox was the confirmation).
    expect(apiMock).toHaveBeenCalledWith('/images/7',
      expect.objectContaining({method: 'PATCH', body: JSON.stringify({confirm_rights: true})}));
  });

  it('brochure toggle cannot be turned on before the rights box', () => {
    const onChange = vi.fn();
    render(<BrochureCleanToggle enabled={false} onChange={onChange} flagged={0} lang="en" />);
    const toggle = screen.getByLabelText(/Clean logos automatically/);
    expect(toggle).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/I own these photos or have permission/));
    expect(toggle).not.toBeDisabled();
    fireEvent.click(toggle);
    expect(onChange).toHaveBeenCalledWith(true);
    expect(screen.queryByText(/another company/i)).toBeNull();
  });
});

describe('brush mask', () => {
  it('paint, undo, clear; apply sends normalised strokes', () => {
    const onApply = vi.fn();
    render(<BrushMaskEditor img={cleanImg()} disabled={false} busy={false} onApply={onApply} />);
    const canvas = screen.getByTestId('mask-canvas');
    (canvas.parentElement as HTMLElement).getBoundingClientRect = () =>
      ({left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100, x: 0, y: 0, toJSON: () => {}}) as any;
    expect(screen.getByRole('button', {name: /Clean painted area/})).toBeDisabled();

    fireEvent.pointerDown(canvas, {clientX: 20, clientY: 10, pointerId: 1});
    fireEvent.pointerMove(canvas, {clientX: 60, clientY: 30, pointerId: 1});
    fireEvent.pointerUp(canvas, {pointerId: 1});
    expect(screen.getByText(/1 painted stroke/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', {name: /Clean painted area/}));
    expect(onApply).toHaveBeenCalledTimes(1);
    const strokes = onApply.mock.calls[0][0];
    expect(strokes[0].points[0]).toEqual({x: 0.1, y: 0.1});
    expect(strokes[0].radius).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', {name: /Undo/}));
    expect(screen.getByText(/Nothing painted yet/)).toBeInTheDocument();
  });

  it('painting disabled without rights; panel mask 404 is honest', async () => {
    apiMock.mockRejectedValue(Object.assign(new Error('nf'), {status: 404}));
    renderPanel(cleanImg({rights_status: 'own', rights_confirmed: true}));
    fireEvent.click(screen.getByRole('button', {name: /Paint over a mark/}));
    const canvas = screen.getByTestId('mask-canvas');
    (canvas.parentElement as HTMLElement).getBoundingClientRect = () =>
      ({left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100, x: 0, y: 0, toJSON: () => {}}) as any;
    fireEvent.pointerDown(canvas, {clientX: 20, clientY: 10, pointerId: 1});
    fireEvent.pointerUp(canvas, {pointerId: 1});
    fireEvent.click(screen.getByRole('button', {name: /Clean painted area/}));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith('/images/7/clean-mask',
      expect.objectContaining({method: 'POST'})));
    expect(await screen.findByText(/not available on this server yet/)).toBeInTheDocument();
    expect(screen.getByText(/photo was not changed/)).toBeInTheDocument();
  });
});

describe('clean race safety', () => {
  it('stale response for a previous photo is ignored', async () => {
    let resolveClean: (v: any) => void = () => {};
    apiMock.mockImplementation((path: string) => path.endsWith('/clean')
      ? new Promise((r) => { resolveClean = r; })
      : Promise.resolve({}));
    const onImageChange = vi.fn();
    const {rerender} = render(
      <ImageCleanPanel img={cleanImg({rights_status: 'own', rights_confirmed: true})}
        lang="en" autoCleanAll state={emptyCleanState()}
        onState={vi.fn()} onImageChange={onImageChange} />);
    fireEvent.click(screen.getByRole('button', {name: /^Clean this photo$/}));
    // Photo swapped while the job request is in flight.
    rerender(
      <ImageCleanPanel img={cleanImg({id: 8, rights_status: 'own', rights_confirmed: true})}
        lang="en" autoCleanAll state={emptyCleanState()}
        onState={vi.fn()} onImageChange={onImageChange} />);
    await act(async () => {
      resolveClean({status: 'cleaned', image: cleanImg({clean_status: 'cleaned'})});
    });
    expect(onImageChange).not.toHaveBeenCalledWith(
      expect.objectContaining({id: 7, clean_status: 'cleaned'}));
  });

  it('buttons disabled while a clean job request is in flight', async () => {
    apiMock.mockImplementation(() => new Promise(() => {})); // never resolves
    renderPanel(cleanImg({rights_status: 'own', rights_confirmed: true}));
    const btn = screen.getByRole('button', {name: /^Clean this photo$/});
    fireEvent.click(btn);
    await waitFor(() => expect(btn).toBeDisabled());
    expect(screen.getByLabelText(/I own this photo or have permission/)).toBeDisabled();
    expect(screen.getByLabelText(/Whose photo is this/)).toBeDisabled();
  });
});
