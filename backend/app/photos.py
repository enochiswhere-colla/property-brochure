"""Photo extraction from screenshots + photo arranging (Agent B PHOTOS).

Two jobs, both free/local and honest about uncertainty:

1. ``detect_screenshot_photos`` finds property-photo rectangles inside a
   listing screenshot. Rectangles come from (a) contour detection when
   OpenCV is available (it ships with the watermark engine) and (b) an
   XY-cut gutter split (uniform page-background bands separate hero /
   thumbnails / cards) that works with PIL+numpy alone. Every rectangle
   is then scored on size, aspect, position, colour/texture diversity
   and OCR-box overlap so text blocks, buttons, avatars, maps and ad
   banners are rejected or left un-suggested for the review grid.
   Nothing here invents facts: a candidate is only a crop + confidence.

2. Arranging helpers: room-label enum + keyword classifier (default
   ``other``), cover scoring (front + sharp + area + aspect, never just
   first/largest), phash-cluster dedupe keeping the sharpest copy
   (blur score + area), and label-rank auto order with the cover first.
"""
import io
import math
import re

ROOM_LABELS = ("front", "lounge", "bedroom", "kitchen", "bathroom",
               "dining", "study", "terrace", "garden", "parking",
               "floor_plan", "other")
# Brochure reading order: cover/front first, floor plan last.
LABEL_RANK = {"front": 0, "lounge": 1, "dining": 2, "bedroom": 3,
              "kitchen": 4, "bathroom": 5, "study": 6, "terrace": 7,
              "garden": 8, "parking": 9, "other": 10, "floor_plan": 11}
_LABEL_KEYWORDS = [
    ("floor_plan", r"floor[\s_-]*plan|layout plan|نقشہ|فلور پلان"),
    ("front", r"\bfront\b|exterior|elevation|facade|façade|outside view|"
              r"street view|main gate|سامنے|بیرونی"),
    ("lounge", r"\blounge\b|living|drawing room|tv lounge|"
               r"بیٹھک|لاؤنج|ڈرائنگ"),
    ("dining", r"\bdining\b|ڈائننگ"),
    ("study", r"\bstudy\b|home office|اسٹڈی"),
    ("terrace", r"terrace|balcony|rooftop|ٹیرس"),
    ("garden", r"garden|lawn|courtyard|باغ|لاون"),
    ("parking", r"parking|garage|car porch|پارکنگ|گیراج"),
    ("bedroom", r"bed\s*room|\bbed\b|master bed|بیڈ"),
    ("kitchen", r"kitchen|باورچی|کچن"),
    ("bathroom", r"bath\s*room|\bbath\b|washroom|toilet|باتھ|غسل"),
]
SUGGEST_THRESHOLD = 0.55
REVIEW_THRESHOLD = 0.35


def normalize_room_label(value):
    if not isinstance(value, str):
        return None
    v = value.strip().lower().replace(" ", "_").replace("-", "_")
    return v if v in ROOM_LABELS else None


def classify_room_label(text):
    """Keyword heuristic over caption/filename/alt text.

    Returns (label, confidence). No keyword -> ("other", 0.3): the
    classifier never guesses a room it has no evidence for."""
    t = str(text or "").lower()
    if t.strip():
        for label, pattern in _LABEL_KEYWORDS:
            if re.search(pattern, t):
                return label, 0.9
    return "other", 0.3


def _get(item, key, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def cover_score(item) -> float:
    """How good this photo is as the brochure cover/main photo.

    Front/exterior wins, then sharpness, then area, with a landscape
    aspect bonus. Floor plans and bathrooms are poor covers; excluded
    photos score -inf. Deliberately NOT first/largest."""
    if _get(item, "included", True) is False:
        return float("-inf")
    label = normalize_room_label(_get(item, "room_label") or "") or "other"
    label_bonus = {"front": 3.0, "lounge": 1.6, "garden": 1.2,
                   "terrace": 1.1, "other": 1.0, "dining": 0.9,
                   "bedroom": 0.9, "study": 0.7, "kitchen": 0.4,
                   "parking": 0.2, "bathroom": -0.6,
                   "floor_plan": -2.5}.get(label, 1.0)
    w = float(_get(item, "width") or 0)
    h = float(_get(item, "height") or 0)
    area = max(w * h, 1.0)
    blur = float(_get(item, "blur_score") or 0)
    aspect = w / h if h else 1.0
    # Sweet spot ~4:3..16:9 landscape; portrait/square penalised gently.
    aspect_bonus = -abs(math.log(max(aspect, 0.05) / 1.45)) * 0.9
    return (label_bonus
            + 0.55 * math.log1p(blur)          # sharpness matters most
            + 0.35 * math.log10(area)          # then size
            + aspect_bonus)


def choose_cover(items):
    items = [i for i in items or [] if _get(i, "included", True) is not False]
    if not items:
        return None
    return max(items, key=cover_score)


def dedupe_score(item) -> float:
    """Sharpest copy wins: blur score first, area as the tie-breaker."""
    w = float(_get(item, "width") or 0)
    h = float(_get(item, "height") or 0)
    blur = float(_get(item, "blur_score") or 0)
    return math.log1p(blur) * 2.0 + math.log10(max(w * h, 1.0)) * 0.5


def _phash_distance(a, b):
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return 999


def dedupe_clusters(items, max_distance=5):
    """Group near-duplicates by phash; keep the sharpest of each cluster.

    Returns (kept, dropped) preserving first-seen cluster order."""
    def colour_far(a, b):
        # Flat/solid images share a phash regardless of colour; a very
        # different mean colour means they are not the same photo.
        ca = _get(a, "mean_color") or _get(a, "_mean_color")
        cb = _get(b, "mean_color") or _get(b, "_mean_color")
        if not ca or not cb:
            return False
        return sum(abs(float(x) - float(y))
                   for x, y in zip(ca, cb)) > 120

    clusters = []  # list of lists
    for item in items or []:
        h = _get(item, "phash") or ""
        placed = False
        if h:
            for cluster in clusters:
                if any(_phash_distance(h, _get(m, "phash") or "")
                       <= max_distance and not colour_far(item, m)
                       for m in cluster):
                    cluster.append(item)
                    placed = True
                    break
        if not placed:
            clusters.append([item])
    kept, dropped = [], []
    for cluster in clusters:
        winner = max(cluster, key=dedupe_score)
        kept.append(winner)
        dropped.extend(m for m in cluster if m is not winner)
    return kept, dropped


def auto_order(items, cover_id=None):
    """Cover first, then room-label rank, then previous order."""
    def key(pair):
        idx, item = pair
        is_cover = cover_id is not None and _get(item, "id") == cover_id
        label = normalize_room_label(_get(item, "room_label") or "") or "other"
        return (0 if is_cover else 1, LABEL_RANK[label],
                _get(item, "sort_order") or 0, idx)
    return [item for _, item in sorted(enumerate(items or []), key=key)]


# ---------------------------------------------------------------------
# Screenshot photo detection
# ---------------------------------------------------------------------

def _load_rgb(data):
    from PIL import Image, ImageOps
    if isinstance(data, (bytes, bytearray)):
        img = Image.open(io.BytesIO(bytes(data)))
    else:
        img = data
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def crop_screenshot(data, bbox, inset=True) -> bytes:
    """Crop one detected photo out of a screenshot as JPEG bytes.

    A tiny inset removes rounded-corner background triangles and the
    1px page border; the stored bbox stays the detected rectangle."""
    img = _load_rgb(data)
    x = max(0, int(bbox.get("x", 0))); y = max(0, int(bbox.get("y", 0)))
    w = max(1, int(bbox.get("w", 0))); h = max(1, int(bbox.get("h", 0)))
    x = min(x, img.width - 1); y = min(y, img.height - 1)
    w = min(w, img.width - x); h = min(h, img.height - y)
    if inset and w > 80 and h > 80:
        ix = min(8, int(w * 0.008)); iy = min(8, int(h * 0.008))
        x += ix; y += iy; w -= 2 * ix; h -= 2 * iy
    out = io.BytesIO()
    img.crop((x, y, x + w, y + h)).save(out, "JPEG", quality=90)
    return out.getvalue()


def _xy_cut_leaves(bg_mask, min_w, min_h):
    """Recursively split on full-span background gutter bands.

    bg_mask: bool array, True where pixel ~= page background.
    Returns leaf rectangles (x, y, w, h) in mask coordinates."""
    leaves = []

    def trim(x, y, w, h):
        # Shrink to the non-background content of the block.
        sub = bg_mask[y:y + h, x:x + w]
        rows = (~sub).any(axis=1)
        cols = (~sub).any(axis=0)
        if not rows.any() or not cols.any():
            return None
        y0, y1 = int(rows.argmax()), h - int(rows[::-1].argmax())
        x0, x1 = int(cols.argmax()), w - int(cols[::-1].argmax())
        return x + x0, y + y0, x1 - x0, y1 - y0

    def gutter_bands(frac, min_thick=3):
        """Bands (start, end) where >=98.5% background, not at edges."""
        bands, start = [], None
        for i, f in enumerate(frac):
            if f >= 0.985 and start is None:
                start = i
            elif f < 0.985 and start is not None:
                if i - start >= min_thick and start > 0:
                    bands.append((start, i))
                start = None
        return [b for b in bands if b[1] < len(frac)]

    def split(x, y, w, h, depth=0):
        t = trim(x, y, w, h)
        if t is None:
            return
        x, y, w, h = t
        if depth > 8 or w < min_w or h < min_h:
            leaves.append((x, y, w, h))
            return
        sub = bg_mask[y:y + h, x:x + w]
        row_bands = gutter_bands(sub.mean(axis=1))
        col_bands = gutter_bands(sub.mean(axis=0))
        # Prefer the split whose parts are both substantial; horizontal
        # (row) gutters first for stacked listing layouts.
        def best(bands, total, minimum):
            good = [b for b in bands
                    if b[0] >= minimum * 0.35 and total - b[1] >= minimum * 0.35]
            return max(good, key=lambda b: b[1] - b[0]) if good else None
        rb = best(row_bands, h, min_h)
        cb = best(col_bands, w, min_w)
        if rb and (not cb or (rb[1] - rb[0]) >= (cb[1] - cb[0])):
            split(x, y, w, rb[0], depth + 1)
            split(x, y + rb[1], w, h - rb[1], depth + 1)
        elif cb:
            split(x, y, cb[0], h, depth + 1)
            split(x + cb[1], y, w - cb[1], h, depth + 1)
        else:
            leaves.append((x, y, w, h))

    split(0, 0, bg_mask.shape[1], bg_mask.shape[0])
    return leaves



def _component_rects(bg_mask):
    """Bounding boxes of non-background connected components.

    Photos are solid non-background blocks separated by page gutters,
    even when no gutter spans the whole screenshot (hero + side card).
    Text lines, card outlines and buttons form sparse components and
    are filtered by fill ratio here and by scoring later. Uses OpenCV
    when present, else a two-pass union-find on a reduced mask."""
    import numpy as np
    fg = ~bg_mask
    H, W = fg.shape
    factor = max(1, int(math.ceil(max(W, H) / 800)))
    if factor > 1:
        th, tw = H // factor, W // factor
        small = fg[:th * factor, :tw * factor].reshape(
            th, factor, tw, factor).any(axis=(1, 3))
    else:
        small = fg
    rects = []
    try:
        import cv2
        n, _labels, stats, _cent = cv2.connectedComponentsWithStats(
            small.astype(np.uint8), connectivity=4)
        comps = [(int(stats[i, cv2.CC_STAT_LEFT]),
                  int(stats[i, cv2.CC_STAT_TOP]),
                  int(stats[i, cv2.CC_STAT_WIDTH]),
                  int(stats[i, cv2.CC_STAT_HEIGHT]),
                  int(stats[i, cv2.CC_STAT_AREA])) for i in range(1, n)]
    except Exception:
        comps = _union_find_components(small)
    for x, y, w, h, area in comps:
        if w * factor < 60 or h * factor < 45:
            continue
        if area / max(w * h, 1) < 0.5:
            continue  # text lines / outlines / sparse UI
        if area * factor * factor < 0.004 * W * H:
            continue
        rects.append((x * factor, y * factor,
                      min(w * factor, W - x * factor),
                      min(h * factor, H - y * factor)))
    return rects


def _union_find_components(fg):
    """Two-pass union-find labelling; returns (x, y, w, h, area) list."""
    import numpy as np
    H, W = fg.shape
    labels = np.zeros((H, W), dtype=np.int32)
    parent = [0]

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    nxt = 0
    for y in range(H):
        row = fg[y]
        lab_row = labels[y]
        above = labels[y - 1] if y else None
        for x in range(W):
            if not row[x]:
                continue
            left = lab_row[x - 1] if x else 0
            up = above[x] if above is not None else 0
            if left and up and left != up:
                lab_row[x] = min(left, up)
                ra, rb = find(left), find(up)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
            elif left or up:
                lab_row[x] = left or up
            else:
                nxt += 1
                parent.append(nxt)
                lab_row[x] = nxt
    stats = {}
    ys, xs = np.nonzero(labels)
    for y, x in zip(ys.tolist(), xs.tolist()):
        root = find(int(labels[y, x]))
        st = stats.get(root)
        if st is None:
            stats[root] = [x, y, x, y, 1]
        else:
            st[0] = min(st[0], x); st[1] = min(st[1], y)
            st[2] = max(st[2], x); st[3] = max(st[3], y)
            st[4] += 1
    return [(x0, y0, x1 - x0 + 1, y1 - y0 + 1, area)
            for x0, y0, x1, y1, area in stats.values()]

def _contour_rects(arr):
    """Rectangle candidates from OpenCV contours (when available)."""
    try:
        import cv2
        import numpy as np
    except Exception:
        return []
    try:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        edges = cv2.Canny(gray, 50, 150)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        found = cv2.findContours(edges, cv2.RETR_LIST,
                                 cv2.CHAIN_APPROX_SIMPLE)
        contours = found[0] if len(found) == 2 else found[1]
        rects = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if w < 60 or h < 45:
                continue
            fill = cv2.contourArea(c) / max(w * h, 1)
            if fill < 0.72:
                continue
            rects.append((int(x), int(y), int(w), int(h)))
        return rects
    except Exception:
        return []


def _score_rect(arr, bg_color, rect, img_w, img_h, ocr_boxes):
    """Confidence 0..1 that rect is a property photo, or None to reject."""
    import numpy as np
    x, y, w, h = rect
    if w < 110 or h < 80:
        return None
    if w < 0.10 * img_w and w < 300:
        return None  # avatar / icon / chip scale
    area_frac = (w * h) / max(img_w * img_h, 1)
    if area_frac < 0.008:
        return None
    aspect = w / h
    if aspect > 2.9 or aspect < 0.42:
        return None  # ad banner / sidebar strip
    if y < 0.02 * img_h and h < 0.07 * img_h:
        return None  # status bar
    if y + h > 0.98 * img_h and h < 0.07 * img_h:
        return None  # nav bar
    sub = arr[y:y + h, x:x + w].astype(np.float32)
    if sub.size == 0:
        return None
    sample = sub[::max(1, h // 120), ::max(1, w // 160)]
    std = float(sample.reshape(-1, 3).std(axis=0).mean())
    quant = (sample // 24).astype(np.int32)
    codes = quant[:, :, 0] * 121 + quant[:, :, 1] * 11 + quant[:, :, 2]
    uniq, counts = np.unique(codes, return_counts=True)
    diversity = len(uniq)
    dominant_frac = float(counts.max() / codes.size)
    bg_dist = np.abs(sample - np.array(bg_color, dtype=np.float32)).sum(axis=2)
    bg_frac = float((bg_dist < 36).mean())
    light_frac = float((sample.mean(axis=2) > 232).mean())
    mx = sample.max(axis=2); mn = sample.min(axis=2)
    saturation = float(np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0).mean())
    gray = sample.mean(axis=2)
    if gray.shape[0] > 2 and gray.shape[1] > 2:
        gx = np.abs(np.diff(gray, axis=1))[:-1, :]
        gy = np.abs(np.diff(gray, axis=0))[:, :-1]
        edge_density = float(((gx + gy) > 28).mean())
    else:
        edge_density = 0.0

    # Hard rejects: solid button, text card, pale map.
    if dominant_frac > 0.62 and std < 34:
        return None
    if bg_frac > 0.62:
        return None
    if light_frac > 0.78 and saturation < 0.10 and std < 42:
        return None  # map / document-like

    score = 0.18
    score += 0.20 * min(std / 55.0, 1.0)                # colour texture
    score += 0.16 * min(diversity / 90.0, 1.0)          # colour variety
    score += 0.14 * min(edge_density / 0.16, 1.0)       # detail
    score += 0.10 * min(saturation / 0.28, 1.0)
    score += 0.12 * min(area_frac / 0.16, 1.0)          # substantial size
    score += 0.08 * max(0.0, 1.0 - abs(math.log(aspect / 1.4)) / 0.9)
    score -= 0.55 * max(0.0, bg_frac - 0.15)            # page showing through
    score -= 0.30 * max(0.0, dominant_frac - 0.30)      # flat UI fill
    if light_frac > 0.62 and saturation < 0.14:
        score -= 0.16                                   # map-like pallor
    if aspect > 2.3:
        score -= 0.14                                   # banner-like
    # OCR text inside the rectangle: a little is a watermark/caption,
    # a lot means it is a text block, not a photo.
    if ocr_boxes:
        cover = 0.0
        hits = 0
        for b in ocr_boxes:
            bx, by = float(b.get("x", 0)), float(b.get("y", 0))
            bw, bh = float(b.get("w", 0)), float(b.get("h", 0))
            ix = max(0.0, min(x + w, bx + bw) - max(x, bx))
            iy = max(0.0, min(y + h, by + bh) - max(y, by))
            if ix * iy > 0:
                hits += 1
                cover += (ix * iy) / max(w * h, 1)
        if cover > 0.30 or (hits >= 8 and cover > 0.10):
            return None
        score -= min(0.35, cover * 1.4)
    return max(0.0, min(1.0, score))


def detect_screenshot_photos(data, ocr_boxes=None, max_candidates=30):
    """Find photo rectangles in one screenshot.

    ``data``: image bytes or PIL image. ``ocr_boxes``: optional list of
    {x,y,w,h} in original screenshot pixels (words the OCR read).
    Returns [{bbox:{x,y,w,h}, confidence, suggested}] in reading order,
    original-pixel coordinates. Low-confidence rectangles are returned
    un-suggested so the review grid can show them unchecked; junk below
    REVIEW_THRESHOLD is dropped entirely."""
    import numpy as np
    img = _load_rgb(data)
    orig_w, orig_h = img.size
    scale = min(1.0, 1600 / max(orig_w, orig_h, 1))
    if scale < 1.0:
        img = img.resize((max(1, int(orig_w * scale)),
                          max(1, int(orig_h * scale))))
    arr = np.asarray(img)
    H, W = arr.shape[:2]
    # Page background = dominant quantized colour.
    quant = (arr[::4, ::4] // 16).astype(np.int32)
    codes = quant[:, :, 0] * 256 + quant[:, :, 1] * 16 + quant[:, :, 2]
    mode = int(np.bincount(codes.ravel()).argmax())
    bg_color = np.array([(mode // 256) * 16 + 8,
                         ((mode // 16) % 16) * 16 + 8,
                         (mode % 16) * 16 + 8], dtype=np.float32)
    bg_mask = np.abs(arr.astype(np.float32) - bg_color).sum(axis=2) < 30

    rects = []
    rects += _xy_cut_leaves(bg_mask, min_w=max(70, W // 9),
                            min_h=max(55, H // 9))
    rects += _component_rects(bg_mask)
    rects += _contour_rects(arr)
    # Full-bleed photo screenshot: the whole frame is the photo.
    rects.append((0, 0, W, H))

    # OCR boxes into analysis coordinates.
    boxes = []
    for b in ocr_boxes or []:
        try:
            boxes.append({"x": float(b["x"]) * scale, "y": float(b["y"]) * scale,
                          "w": float(b["w"]) * scale, "h": float(b["h"]) * scale})
        except Exception:
            continue

    scored = []
    seen = set()
    for rect in rects:
        key = tuple(int(v / 6) for v in rect)
        if key in seen:
            continue
        seen.add(key)
        conf = _score_rect(arr, bg_color, rect, W, H, boxes)
        if conf is None or conf < REVIEW_THRESHOLD:
            continue
        scored.append((rect, conf))

    # Non-max suppression: overlapping rectangles keep the best score;
    # a much larger containing rectangle (whole page) loses to the
    # specific photos inside it unless it is the only candidate.
    # Specific rectangles beat a containing whole-page rectangle
    # of similar confidence (area-inflated score).
    scored.sort(key=lambda rc: rc[1] - 0.12 * (rc[0][2] * rc[0][3])
                / max(W * H, 1), reverse=True)
    kept = []
    for rect, conf in scored:
        x, y, w, h = rect
        suppressed = False
        for (kx, ky, kw, kh), _ in kept:
            ix = max(0, min(x + w, kx + kw) - max(x, kx))
            iy = max(0, min(y + h, ky + kh) - max(y, ky))
            inter = ix * iy
            iou = inter / max(w * h + kw * kh - inter, 1)
            contains = inter / max(min(w * h, kw * kh), 1)
            if iou > 0.5 or contains > 0.86:
                suppressed = True
                break
        if not suppressed:
            kept.append((rect, conf))
    # A full-frame candidate alongside specific photos is the page, not
    # a photo (full-bleed screenshots have no specific inner photos
    # scoring higher, or the frame itself wins NMS first).
    if len(kept) > 1:
        kept = [rc for rc in kept
                if not (rc[0][2] > 0.96 * W and rc[0][3] > 0.96 * H)] or kept

    out = []
    for (x, y, w, h), conf in kept[:max_candidates]:
        out.append({
            "bbox": {"x": int(round(x / scale)), "y": int(round(y / scale)),
                     "w": int(round(w / scale)), "h": int(round(h / scale))},
            "confidence": round(float(conf), 3),
            "suggested": bool(conf >= SUGGEST_THRESHOLD),
        })
    # Reading order: rows top-to-bottom, left-to-right within a row.
    out.sort(key=lambda c: (c["bbox"]["y"] // max(40, orig_h // 12),
                            c["bbox"]["x"], c["bbox"]["y"]))
    return out
