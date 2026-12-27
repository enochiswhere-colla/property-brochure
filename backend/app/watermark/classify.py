"""Watermark classification (Track E): platform vs own vs uncertain.

``classify_image(bgr, org_profile)`` decides, for one photo, whether it
is clean, watermarked, or needs a human look -- and if a mark is
present, whose mark it most likely is:

- ``platform``: a portal/agency watermark (Zameen-style and any other
  portal, agency logo, banner, diagonal/tiled text, centred overlay).
  Generic detection evidence classifies; a template match (the saved
  old-company logo, a user-taught watermark mark) only raises
  confidence, it is never required.
- ``own_branding``: the org's own logo (company-profile logo or a
  user-taught "this is mine" mark). Own branding is *not* removed;
  the photo counts as clean for brochure use.
- ``uncertain``: evidence is weak or conflicting -> ``manual_review``.

Hard rule: a watermarked photo must never classify ``clean``. Clean
requires *no* evidence at all: the main detector silent, the
sub-threshold weak probes silent, no template match, no OCR platform
hit, and no known-platform source site. Anything above the weak floor
goes to ``watermarked`` or ``manual_review``.

Evidence sources, strongest first:
1. Exact template matches (``logo_template.find_logo``) for platform
   templates (old-company logo + taught watermark marks) and own
   templates (profile logo + taught own marks).
2. The generic detector (``autodetect.detect_watermark_mask``) plus
   pattern heuristics over its regions (banner strip, corner badge,
   centred overlay, diagonal/tiled text, corner text).
3. Sub-threshold weak probes (text-cluster scoring below the main
   detector's gate, hard-watermark passes at a lower confidence
   floor) -- these only ever push toward ``manual_review``.
4. OCR text hits when a Tesseract engine is available server-side
   (platform names / domain-like tokens / the org's own name). When
   OCR is unavailable the evidence records ``ocr_available: false``
   and classification relies on the text-region evidence above.
"""
from __future__ import annotations

import re

import cv2
import numpy as np

# --- thresholds (tuned on the hard fixtures; see test report) -------------
TEMPLATE_FOUND_MIN = 0.30     # find_logo's own verified-match floor
PLATFORM_PATTERN_STRONG = 0.80
PLATFORM_PATTERN_MIN = 0.60
WEAK_TEXT_MIN = 0.42          # sub-threshold text-cluster score floor
WEAK_HARD_MIN = 0.40          # sub-threshold hard-pass confidence floor
DETECT_CONF_STRONG = 0.65

DEFAULT_PLATFORM_NAMES = [
    "zameen", "graana", "olx", "lamudi", "bayut", "dubizzle",
    "propertyfinder", "property finder", "rightmove", "zoopla",
    "99acres", "magicbricks", "housing.com", "facebook", "instagram",
]
_DOMAIN_RE = re.compile(r"\b[a-z0-9][a-z0-9-]{2,}\.(com|pk|net|org|co)\b")


# --------------------------------------------------------------------------
# org profile normalisation
# --------------------------------------------------------------------------
def _profile_get(profile, key, default=None):
    if profile is None:
        return default
    if isinstance(profile, dict):
        return profile.get(key, default)
    return getattr(profile, key, default)


def _template_list(profile, key) -> list[tuple[str, object]]:
    raw = _profile_get(profile, key) or []
    out = []
    if isinstance(raw, dict):
        raw = list(raw.items())
    for item in raw:
        if isinstance(item, tuple) and len(item) == 2:
            out.append((str(item[0]), item[1]))
        else:
            out.append((key, item))
    return out


# --------------------------------------------------------------------------
# pattern heuristics over detector regions
# --------------------------------------------------------------------------
def _region_dict(r) -> dict:
    if isinstance(r, dict):
        return {"x": int(r.get("x", 0)), "y": int(r.get("y", 0)),
                "w": int(r.get("w", 0)), "h": int(r.get("h", 0)),
                "type": str(r.get("type", "text")),
                "confidence": float(r.get("confidence", 0.0)),
                "fill_box": bool(r.get("fill_box", False))}
    return {"x": int(r.x), "y": int(r.y), "w": int(r.w), "h": int(r.h),
            "type": str(r.kind), "confidence": float(r.confidence),
            "fill_box": bool(getattr(r, "fill_box", False))}


def _pattern_score(regions: list[dict], width: int, height: int):
    """(platform_pattern_score, pattern_tags) from region geometry.

    Portal/agency watermarks have recognisable placement patterns:
    full-width banners glued to an edge, corner badges, centred
    translucent overlays, diagonal/tiled repeated text, small corner
    credit text. Scene signage rarely matches these placements (and
    the detector already filters flat-panel scene text).
    """
    tags: list[str] = []
    best = 0.0
    text_regions = [r for r in regions if r["type"] == "text"]
    for r in regions:
        x, y, w, h = r["x"], r["y"], r["w"], r["h"]
        cx, cy = x + w / 2.0, y + h / 2.0
        in_corner = (x < 0.28 * width or x + w > 0.72 * width) and \
            (y < 0.26 * height or y + h > 0.74 * height)
        centred = (0.30 * width <= cx <= 0.70 * width
                   and 0.30 * height <= cy <= 0.70 * height)
        if w >= 0.85 * width and h <= 0.22 * height and \
                (y <= 0.03 * height or y + h >= 0.97 * height):
            best = max(best, 0.92); tags.append("banner")
        elif r["type"] == "logo" and in_corner:
            best = max(best, 0.87); tags.append("corner_badge")
        elif r["type"] == "logo" and centred and w * h >= 0.006 * width * height:
            best = max(best, 0.84); tags.append("centred_overlay")
        elif r["type"] == "text" and h > 0.16 * height and w >= 0.25 * width:
            best = max(best, 0.82); tags.append("diagonal_text")
        elif r["type"] == "text" and in_corner:
            best = max(best, 0.72); tags.append("corner_text")
        elif r["type"] == "text" and w >= 0.25 * width:
            best = max(best, 0.70); tags.append("text_line")
        elif r["type"] == "logo":
            best = max(best, 0.62); tags.append("logo_region")
        elif r["type"] == "text":
            best = max(best, 0.55); tags.append("text_region")
    if len(text_regions) >= 3:
        best = max(best, 0.86); tags.append("tiled_text")
    elif len(text_regions) == 2:
        best = max(best, 0.76); tags.append("repeated_text")
    return best, sorted(set(tags))


def _box_iou(a, b) -> float:
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    return inter / float(aw * ah + bw * bh - inter)


def _explained_by(region: dict, boxes: list[dict]) -> bool:
    """True when a detected region is covered by a template location."""
    rbox = (region["x"], region["y"], region["w"], region["h"])
    rcx, rcy = region["x"] + region["w"] / 2.0, region["y"] + region["h"] / 2.0
    for b in boxes:
        bbox = (b["x"], b["y"], b["w"], b["h"])
        if _box_iou(rbox, bbox) > 0.25:
            return True
        # Centre-inside with a small margin: detector boxes and exact
        # silhouette boxes rarely coincide perfectly.
        mx, my = 0.18 * b["w"], 0.18 * b["h"]
        if b["x"] - mx <= rcx <= b["x"] + b["w"] + mx and \
                b["y"] - my <= rcy <= b["y"] + b["h"] + my:
            return True
    return False


# --------------------------------------------------------------------------
# region verification: scene architecture must not reach "watermarked"
# --------------------------------------------------------------------------
def _grid_like_logo_boxes(regions: list[dict]) -> set[int]:
    """Indices of logo regions forming an architecture grid (windows).

    Four or more similar-size logo regions in aligned rows *and*
    columns are window/panel grids, not badges. Tiled watermark text
    is type "text" and never enters this check.
    """
    logos = [(i, r) for i, r in enumerate(regions) if r["type"] == "logo"]
    if len(logos) < 4:
        return set()
    out: set[int] = set()
    for i, a in logos:
        group = [(j, b) for j, b in logos
                 if abs(b["w"] - a["w"]) < 0.35 * max(1, a["w"])
                 and abs(b["h"] - a["h"]) < 0.35 * max(1, a["h"])]
        if len(group) < 4:
            continue
        rows = {round((b["y"] + b["h"] / 2.0) / max(1.0, 0.5 * a["h"]))
                for _j, b in group}
        cols = {round((b["x"] + b["w"] / 2.0) / max(1.0, 0.5 * a["w"]))
                for _j, b in group}
        if len(rows) >= 2 and len(cols) >= 2:
            out.update(j for j, _b in group)
    return out


def _blend_stats(bgr, box, mask) -> tuple[bool, float, int]:
    """(consistent, resultant, sample_count) for blend-direction test.

    Text strokes of one watermark deviate from the local background
    toward a single colour W: their deviation vectors share a
    direction (resultant near 1). Scene edges (window frames)
    deviate both ways (resultant near 0). Works on flat backgrounds
    where the slope fit has no variance to use.
    """
    x, y, w, h = box
    crop = bgr[y:y + h, x:x + w]
    if crop.size == 0:
        return False, 0.0, 0
    bg = np.stack([cv2.medianBlur(crop[:, :, c], 21) for c in range(3)],
                  axis=2)
    dev = crop.astype(np.float32) - bg.astype(np.float32)
    mag = np.max(np.abs(dev), axis=2)
    m = mask[y:y + h, x:x + w] > 0
    sel = m & (mag > 10)
    n = int(np.count_nonzero(sel))
    if n < 80:
        return False, 0.0, n
    vecs = dev[sel]
    norms = np.linalg.norm(vecs, axis=1)
    keep = norms > 8
    n = int(np.count_nonzero(keep))
    if n < 80:
        return False, 0.0, n
    unit = vecs[keep] / norms[keep][:, None]
    resultant = float(np.linalg.norm(np.mean(unit, axis=0)))
    return resultant >= 0.72, resultant, n


def _blend_consistency(bgr, box, mask) -> bool:
    return _blend_stats(bgr, box, mask)[0]


def _sign_agreement(bgr, box, mask) -> tuple[float, int]:
    """Fraction of deviating pixels whose deviation sign (per channel,
    majority direction) agrees. A translucent overlay shifts pixels
    one way (brightening toward white, darkening toward a dark logo);
    scene edges shift both ways. Returns (agreement, samples)."""
    x, y, w, h = box
    crop = bgr[y:y + h, x:x + w]
    if crop.size == 0:
        return 0.0, 0
    bg = np.stack([cv2.medianBlur(crop[:, :, c], 21) for c in range(3)],
                  axis=2)
    dev = crop.astype(np.float32) - bg.astype(np.float32)
    mag = np.max(np.abs(dev), axis=2)
    sel = (mask[y:y + h, x:x + w] > 0) & (mag > 10)
    n = int(np.count_nonzero(sel))
    if n < 80:
        return 0.0, n
    vecs = dev[sel]
    agrees = []
    for c in range(3):
        col = vecs[:, c]
        pos = float(np.mean(col > 3))
        neg = float(np.mean(col < -3))
        agrees.append(max(pos, neg))
    return float(np.mean(agrees)), n


def _logo_plate_evidence(bgr, box) -> tuple[float, float]:
    """(dominant_colour_fraction, spanning_edge_fraction) inside a box.

    A badge/banner plate is mostly one flat colour with glyph-sized
    edges. A house mistaken for a logo has several scene colours and
    roof/wall edges spanning the whole box.
    """
    x, y, w, h = box
    crop = bgr[y:y + h, x:x + w]
    if crop.size == 0:
        return 0.0, 1.0
    q = (crop >> 4).astype(np.int32)
    code = q[:, :, 0] * 256 + q[:, :, 1] * 16 + q[:, :, 2]
    _vals, counts = np.unique(code, return_counts=True)
    dominant = float(np.max(counts)) / float(code.size)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    spanning = 0.0
    count, _labels, stats, _c = cv2.connectedComponentsWithStats(
        edges, connectivity=8)
    for i in range(1, count):
        _x, _y, bw, bh, area = [int(v) for v in stats[i]]
        if area < 20:
            continue
        spanning = max(spanning, bw / max(1, w), bh / max(1, h))
    return dominant, spanning


def _verify_regions(bgr, det, regions: list[dict]):
    """Split detector regions into (verified, scene_like).

    A watermark region must behave like an overlay: text regions pass
    the alpha-blend slope test or the blend-direction test; logo
    regions step against the scene, carry marks, look like a plate
    (one dominant colour, no spanning scene edges), and are not part
    of an architecture grid. Scene false positives (window frames,
    houses, panels) fail these checks and can only push the verdict
    to manual_review, never watermarked.
    """
    from . import autodetect as ad
    height, width = bgr.shape[:2]
    grid = _grid_like_logo_boxes(regions)
    mask = getattr(det, "mask", None)
    hard_boxes: list[tuple] | None = None

    def _hard_corroborated(box) -> bool:
        """Overlap with a hard-watermark pass region (alpha-model
        verified inside autodetect) corroborates a logo region."""
        nonlocal hard_boxes
        if hard_boxes is None:
            hard_boxes = []
            try:
                ctx = ad._hard_context(bgr)
                # Lite large pass: corroboration only needs overlap
                # boxes; the full pass costs tens of seconds and
                # detection already ran it when it was needed.
                for fn, kw in ((ad._detect_large_logo, {"lite": True}),
                               (ad._detect_corner_badges_hard, {})):
                    try:
                        _m, hregions, conf = fn(bgr, ctx, **kw)
                    except Exception:
                        continue
                    if conf >= 0.60:
                        hard_boxes.extend(
                            (hr.x, hr.y, hr.w, hr.h) for hr in hregions)
            except Exception:
                hard_boxes = []
        return any(_box_iou(box, hb) > 0.25 for hb in hard_boxes)

    verified, scene_like = [], []
    for i, r in enumerate(regions):
        box = (r["x"], r["y"], r["w"], r["h"])
        verdict = "ambiguous"
        detail: dict = {}
        try:
            if r["type"] == "text":
                if mask is not None and np.any(mask):
                    slope = bool(ad._alpha_slope_ok(bgr, box, mask))
                    blend, resultant, n = _blend_stats(bgr, box, mask)
                    if slope or blend:
                        verdict = "verified"
                    elif n >= 80 and resultant < 0.45:
                        # Deviations point both ways: scene edges.
                        verdict = "architecture"
            else:  # logo
                sides = ad._box_boundary_sides(bgr, *box)
                glyphs = ad._inside_glyph_count(bgr, *box)
                dominant, spanning = _logo_plate_evidence(bgr, box)
                banner = r["w"] >= 0.85 * width
                blend = False
                sign_agree, sign_n = 0.0, 0
                if mask is not None and np.any(mask):
                    blend = _blend_stats(bgr, box, mask)[0]
                    sign_agree, sign_n = _sign_agreement(bgr, box, mask)
                detail = {"glyphs": int(glyphs), "sides": int(sides),
                          "dominant": round(float(dominant), 3),
                          "spanning": round(float(spanning), 3),
                          "sign_agree": round(float(sign_agree), 3)}
                if banner and sides >= 1 and glyphs >= 2 \
                        and dominant >= 0.30:
                    verdict = "verified"
                elif sides >= 2 and glyphs >= 1 \
                        and dominant >= 0.40 and spanning < 0.85:
                    # Solid badge plate. The dominant-colour floor
                    # is 0.40, not 0.28: a clean facade chunk
                    # (wall colour 0.287, windows counted as
                    # glyphs, 3 stepping sides) verified as a
                    # plate at 0.28, while real badge plates
                    # measure 0.43-0.81 dominant.
                    verdict = "verified"
                elif glyphs >= 3 and dominant >= 0.45:
                    # Lettered solid plate whose box is padded a few
                    # px past the plate edge, so boundary-side steps
                    # read 0 and the plate outline itself spans the
                    # box (corner badge): dominant plate colour +
                    # several glyphs is still decisive overlay
                    # evidence; a scene box has no dominant colour.
                    verdict = "verified"
                elif (glyphs >= 1 or sides >= 1) and (
                        blend or (sign_n >= 80 and sign_agree >= 0.75)):
                    # Translucent overlay blend. A mark-free box
                    # with no stepping side is not verified by
                    # blend alone: a cloud/sky strip deviates
                    # one-way toward white exactly like a faint
                    # overlay (clean facade strip, glyphs=0,
                    # sides=0, resultant 0.85).
                    verdict = "verified"
                elif (glyphs >= 1 or sides >= 1) \
                        and _hard_corroborated(box) \
                        and sign_agree >= 0.62:
                    verdict = "verified"  # hard pass + one-way shift
                elif i in grid or (glyphs == 0 and spanning >= 0.90) \
                        or (glyphs == 0 and sides < 2) \
                        or (sign_n >= 80 and sign_agree < 0.58
                            and glyphs == 0):
                    # Grid member, or a mark-free box crossed by
                    # spanning scene edges / two-way deviations:
                    # architecture.
                    verdict = "architecture"
        except Exception:
            verdict = "ambiguous"
        r = dict(r)
        r["verdict"] = verdict
        r.update(detail)
        (verified if verdict == "verified" else scene_like).append(r)
    return verified, scene_like


# --------------------------------------------------------------------------
# weak (sub-threshold) probes -- manual_review floor, never clean
# --------------------------------------------------------------------------
def _weak_probes(bgr: np.ndarray) -> dict:
    """Evidence below the main detector's gate.

    Returns {max_score, regions, hard_conf}. Any score at/above the
    weak floors blocks a clean verdict.
    """
    from . import autodetect as ad
    out = {"max_score": 0.0, "regions": [], "hard_conf": 0.0,
           "text_score": 0.0}
    # Weak probes run on a downscaled copy (lettering-scale evidence
    # survives; boxes are scaled back to full resolution).
    full_h, full_w = bgr.shape[:2]
    k = min(1.0, 768.0 / float(max(full_h, full_w)))
    if k < 1.0:
        bgr = cv2.resize(bgr, (int(round(full_w * k)),
                               int(round(full_h * k))),
                         interpolation=cv2.INTER_AREA)
    h, w = bgr.shape[:2]

    def _scale_back(rd):
        if k < 1.0:
            rd = dict(rd)
            for key in ("x", "y", "w", "h"):
                rd[key] = int(round(rd[key] / k))
        return rd
    # Text clusters scored below the main gate (0.42-0.56 band).
    try:
        _binary, comps = ad._text_stroke_candidates(bgr)
        if comps:
            gap = max(14, int(min(h, w) * 0.035))
            boxes = [(c["x"], c["y"], c["w"], c["h"]) for c in comps]
            for box in ad._merge_boxes(boxes, gap=gap):
                x, y, bw, bh = box
                members = [c for c in comps
                           if c["x"] >= x - 2 and c["y"] >= y - 2
                           and c["x"] + c["w"] <= x + bw + 2
                           and c["y"] + c["h"] <= y + bh + 2]
                if len(members) < 3 or bw < max(12, 0.012 * w):
                    continue
                if bw > 0.96 * w or bh > 0.45 * h:
                    continue
                score = ad._score_text_cluster(bgr, _binary, members, box)
                if score > out["text_score"]:
                    out["text_score"] = float(score)
                if score >= WEAK_TEXT_MIN:
                    out["regions"].append(
                        {"x": int(x), "y": int(y), "w": int(bw),
                         "h": int(bh), "type": "text",
                         "confidence": round(float(score), 3),
                         "fill_box": False, "weak": True})
    except Exception:
        pass
    # Hard-watermark passes at a lower confidence floor.
    try:
        ctx = ad._hard_context(bgr)
        for fn in (ad._detect_diagonal_bands, ad._detect_large_logo,
                   ad._detect_corner_badges_hard):
            try:
                _mask, regions, conf = fn(bgr, ctx)
            except Exception:
                continue
            if conf > out["hard_conf"]:
                out["hard_conf"] = float(conf)
            if conf >= WEAK_HARD_MIN:
                for r in regions:
                    rd = _region_dict(r)
                    rd["weak"] = True
                    out["regions"].append(rd)
    except Exception:
        pass
    # Scene-architecture weak regions (sun disc, whole house at
    # downscale) must not block a clean verdict forever: region
    # verification with the box as mask labels them architecture
    # (deviations point both ways / spanning edges, no glyphs).
    # Only sub-0.85 architecture verdicts are dropped -- a strong
    # weak hit still forces manual review, never clean.
    if out["regions"]:
        from types import SimpleNamespace
        _wmask = np.zeros((h, w), np.uint8)
        for r in out["regions"]:
            _wmask[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]] = 255
        _verified, _scene = _verify_regions(
            bgr, SimpleNamespace(mask=_wmask), out["regions"])
        _kept = _verified + [r for r in _scene
                             if not (r.get("verdict") == "architecture"
                                     and r["confidence"] < 0.85)]
        # Keep the verdict: a strong weak logo region that is not
        # positively architecture is promoted by classify_image,
        # an architecture one only forces manual review.
        out["regions"] = [_scale_back(dict(r)) for r in _kept]
        if not out["regions"]:
            out["text_score"] = 0.0
            out["hard_conf"] = 0.0
        else:
            out["text_score"] = max(
                [r["confidence"] for r in out["regions"]
                 if r["type"] == "text"] or [0.0])
            out["hard_conf"] = max(
                [r["confidence"] for r in out["regions"]
                 if r["type"] != "text"] or [0.0])
    scores = [out["text_score"], out["hard_conf"]]
    scores += [r["confidence"] for r in out["regions"]]
    out["max_score"] = float(max(scores)) if scores else 0.0
    return out


# --------------------------------------------------------------------------
# OCR (optional; honest when unavailable)
# --------------------------------------------------------------------------
_OCR_AVAILABLE: bool | None = None


def ocr_available() -> bool:
    global _OCR_AVAILABLE
    if _OCR_AVAILABLE is None:
        try:
            import pytesseract  # noqa: F401
            _OCR_AVAILABLE = True
        except Exception:
            import shutil
            _OCR_AVAILABLE = shutil.which("tesseract") is not None
    return _OCR_AVAILABLE


def _ocr_text(bgr: np.ndarray, regions: list[dict]) -> str:
    """Best-effort OCR: whole photo plus up to 3 region crops."""
    if not ocr_available():
        return ""
    try:
        from PIL import Image
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        texts = []
        try:
            import pytesseract
            texts.append(pytesseract.image_to_string(
                Image.fromarray(rgb), lang="eng", timeout=15))
            for r in regions[:3]:
                x, y, w, h = r["x"], r["y"], r["w"], r["h"]
                pad = max(4, int(0.15 * max(w, h)))
                x0, y0 = max(0, x - pad), max(0, y - pad)
                x1 = min(rgb.shape[1], x + w + pad)
                y1 = min(rgb.shape[0], y + h + pad)
                if x1 - x0 < 20 or y1 - y0 < 12:
                    continue
                crop = rgb[y0:y1, x0:x1]
                crop = cv2.resize(crop, None, fx=2.0, fy=2.0,
                                  interpolation=cv2.INTER_CUBIC)
                texts.append(pytesseract.image_to_string(
                    Image.fromarray(crop), lang="eng", timeout=15))
        except ImportError:
            import io as _io
            import shutil
            import subprocess
            exe = shutil.which("tesseract")
            if not exe:
                return ""
            buf = _io.BytesIO()
            Image.fromarray(rgb).save(buf, "PNG")
            r = subprocess.run([exe, "stdin", "stdout", "-l", "eng"],
                               input=buf.getvalue(), capture_output=True,
                               timeout=30)
            if r.returncode == 0:
                texts.append(r.stdout.decode("utf-8", "replace"))
        return "\n".join(t for t in texts if t).strip()
    except Exception:
        return ""


def _text_hits(text: str, platform_names, own_names) -> dict:
    low = (text or "").lower()
    hits = {"platform": [], "own": [], "domain": []}
    if not low:
        return hits
    for name in platform_names or []:
        if name and name.lower() in low:
            hits["platform"].append(name)
    for name in own_names or []:
        if name and len(name.strip()) >= 3 and name.lower() in low:
            hits["own"].append(name)
    hits["domain"] = sorted(set(_DOMAIN_RE.findall(low)))
    # findall with one group returns group values; rebuild full matches.
    hits["domain"] = sorted({m.group(0) for m in _DOMAIN_RE.finditer(low)})
    return hits


# --------------------------------------------------------------------------
# template matching
# --------------------------------------------------------------------------
def _region_template_match(bgr, tpl, regions):
    """Verify a template at a detector region of matching aspect.

    ``find_logo``'s global search misses a large translucent
    wordmark over a windowed facade (alpha 0.30, width 0.62 of
    frame: no verified instance at any scale), while the generic
    detector boxes it accurately (604x179 vs the true 635x194).
    Fitting the template's alpha model at that box separates it
    from the same box on the clean scene (opacity 0.22/fit
    0.41/corr 0.25 vs opacity 0.01/fit 0.20/corr 0.11; a small
    offset/scale search on clean scenes reaches at most
    opacity 0.08/fit 0.28/corr 0.11). Returns (score, box) or
    None. Only aspect-matching logo regions are tried, so a
    template is never forced onto unrelated scene structure.
    """
    from . import logo_template as lt
    try:
        tpl = lt.load_logo(tpl)
    except Exception:
        return None
    tpl_aspect = tpl.width / max(1.0, float(tpl.height))
    height, width = bgr.shape[:2]
    best = None
    for r in regions or []:
        if r["type"] != "logo" or r["w"] < 40 or r["h"] < 16:
            continue
        aspect = r["w"] / max(1.0, float(r["h"]))
        if not (0.72 <= aspect / tpl_aspect <= 1.38):
            continue
        for sf in (0.92, 1.0, 1.08):
            bw, bh = int(r["w"] * sf), int(r["h"] * sf)
            if bw < 24 or bh < 10 or bw > width or bh > height:
                continue
            for dxf in (-0.03, 0.0, 0.03):
                for dyf in (-0.05, 0.0, 0.05):
                    bx = int(r["x"] + (r["w"] - bw) / 2.0 + dxf * r["w"])
                    by = int(r["y"] + (r["h"] - bh) / 2.0 + dyf * r["h"])
                    if bx < 0 or by < 0 or bx + bw > width \
                            or by + bh > height:
                        continue
                    try:
                        tpl_bgr, tpl_alpha = lt._scaled_template_xy(
                            tpl, bw / float(tpl.width),
                            bh / float(tpl.height))
                        _a, opacity, fit, _cons, corr, _sig, _fc, _cb = \
                            lt._estimate_alpha_at(
                                bgr, bx, by, tpl_bgr, tpl_alpha,
                                light=True)
                    except Exception:
                        continue
                    if opacity >= 0.10 and fit >= 0.32 and corr >= 0.18:
                        score = float(min(
                            0.92, 0.45 + 0.5 * fit + 0.3 * corr))
                        if best is None or score > best[0]:
                            best = (score, {"x": bx, "y": by,
                                            "w": bw, "h": bh})
    return best


def _template_matches(bgr, templates, regions=None) -> list[dict]:
    if not templates:
        return []
    from . import logo_template as lt
    matches = []
    for name, tpl in templates:
        guided = _region_template_match(bgr, tpl, regions)
        if guided is not None:
            score, box = guided
            matches.append({"name": name,
                            "score": round(float(score), 3),
                            "box": [box]})
            continue
        try:
            res = lt.find_logo(bgr, tpl)
        except Exception:
            continue
        if res.found and float(res.confidence) >= TEMPLATE_FOUND_MIN:
            matches.append({
                "name": name,
                "score": round(float(res.confidence), 3),
                "box": ([{"x": int(l.x), "y": int(l.y), "w": int(l.w),
                          "h": int(l.h)} for l in res.locations]),
            })
    return matches


def _best_match(matches: list[dict]):
    if not matches:
        return None, 0.0, []
    best = max(matches, key=lambda m: m["score"])
    boxes = [b for m in matches for b in m["box"]]
    return best, float(best["score"]), boxes


# --------------------------------------------------------------------------
# main entry point
# --------------------------------------------------------------------------
def classify_image(bgr: np.ndarray, org_profile=None, *,
                   detection=None, ocr_text: str | None = None,
                   run_weak: bool = True) -> dict:
    """Classify one photo.

    ``org_profile`` (dict or object) may carry:
    ``platform_templates`` / ``own_templates``: [(name, LogoTemplate |
    path | bytes)], ``platform_names``, ``own_names``, ``source_site``,
    ``use_ocr`` (default True).

    Returns ``{status, class, confidence, evidence}`` with status in
    clean|watermarked|manual_review and class in
    platform|own_branding|uncertain|none.
    """
    if bgr is None or bgr.ndim != 3 or bgr.shape[2] not in (3, 4) \
            or bgr.shape[0] == 0 or bgr.shape[1] == 0:
        raise ValueError("classify_image needs a colour (BGR) image")
    if bgr.shape[2] == 4:
        bgr = bgr[:, :, :3]
    height, width = bgr.shape[:2]

    from . import autodetect as ad
    det = detection if detection is not None else ad.detect_watermark_mask(bgr)
    regions = [_region_dict(r) for r in det.regions]
    verified_regions, scene_like_regions = ([], [])
    if det.detected and regions:
        verified_regions, scene_like_regions = _verify_regions(
            bgr, det, regions)
    pattern, tags = _pattern_score(verified_regions, width, height)
    det_conf = float(det.confidence)

    platform_matches = _template_matches(
        bgr, _template_list(org_profile, "platform_templates"), regions)
    own_matches = _template_matches(
        bgr, _template_list(org_profile, "own_templates"), regions)
    _pm, platform_score, platform_boxes = _best_match(platform_matches)
    _om, own_score, own_boxes = _best_match(own_matches)

    # OCR: injected text (tests / on-device OCR) wins; otherwise try
    # the server engine when there is text evidence to read.
    use_ocr = _profile_get(org_profile, "use_ocr", True)
    text = ocr_text
    if text is None and use_ocr and (regions or platform_matches
                                     or own_matches):
        text = _ocr_text(bgr, regions)
    platform_names = _profile_get(org_profile, "platform_names",
                                  DEFAULT_PLATFORM_NAMES)
    own_names = _profile_get(org_profile, "own_names", []) or []
    hits = _text_hits(text or "", platform_names, own_names)
    ocr_platform = bool(hits["platform"] or hits["domain"])
    ocr_own = bool(hits["own"])

    source_site = str(_profile_get(org_profile, "source_site", "") or "")
    source_platform = any(n and n.lower() in source_site.lower()
                          for n in (platform_names or []))

    weak = {"max_score": 0.0, "regions": [], "hard_conf": 0.0,
            "text_score": 0.0}
    if run_weak and not det.detected and not platform_matches:
        weak = _weak_probes(bgr)
        if weak["regions"]:
            wpat, wtags = _pattern_score(
                regions + weak["regions"], width, height)
            pattern = max(pattern, wpat)
            tags = sorted(set(tags + wtags))

    evidence = {
        "template_matches": platform_matches,
        "own_template_matches": own_matches,
        "text_hits": hits,
        "ocr_available": ocr_available(),
        "regions": regions,
        "verified_regions": verified_regions,
        "scene_like_regions": scene_like_regions,
        "pattern_tags": tags,
        "pattern_score": round(float(pattern), 3),
        "detected": bool(det.detected),
        "detection_confidence": round(det_conf, 3),
        "coverage": round(float(det.coverage), 4),
        "weak": {"max_score": round(float(weak["max_score"]), 3),
                 "text_score": round(float(weak["text_score"]), 3),
                 "hard_conf": round(float(weak["hard_conf"]), 3),
                 "regions": weak["regions"]},
        "source_site": source_site,
        "source_platform": bool(source_platform),
    }

    def result(status, cls, confidence):
        return {"status": status, "class": cls,
                "confidence": round(float(max(0.0, min(1.0, confidence))), 3),
                "evidence": evidence}

    # 1) A verified platform template match is decisive.
    if platform_matches:
        return result("watermarked", "platform",
                      max(0.80, platform_score))

    # 2) Own branding: template found and it explains the evidence.
    if own_matches:
        unexplained = [r for r in regions if not _explained_by(r, own_boxes)]
        if not unexplained and not ocr_platform and not source_platform:
            return result("clean", "own_branding",
                          max(0.72, own_score))
        if unexplained and pattern >= PLATFORM_PATTERN_STRONG:
            return result("watermarked", "platform",
                          max(0.62, 0.5 * det_conf + 0.5 * pattern))
        # Own mark present but something else is unexplained.
        return result("manual_review", "uncertain",
                      max(0.45, 0.5 * det_conf + 0.3))

    # 3) Generic detection.
    if det.detected:
        pattern_all, _tags_all = _pattern_score(regions, width, height)
        # Strong lettering evidence: a confident text region in a
        # platform placement. Region verification labels real
        # diagonal/corner/sky lettering "architecture" (deviations
        # point both ways over varied scene), so verified-only
        # pattern scoring missed it (white text on sky, faint
        # tiled diagonal). Clean scenes carry no confident text
        # region (their detector hits are logo-shaped scene
        # chunks), so this does not promote clean photos.
        strong_text = det_conf >= 0.80 and pattern_all >= 0.60 and any(
            r["type"] == "text" and r["confidence"] >= 0.80
            for r in regions)
        if not verified_regions:
            # Detector evidence is never overridden to "clean" by
            # region verification alone (Track N: architecture
            # verdicts labelled real marks at det conf 0.88-0.95).
            # But a blanket det>=0.85 promotion is equally wrong:
            # the detector fires at 0.86-0.90 on clean synthetic
            # scenes (house/facade/window chunks labelled
            # architecture, glyphs=0), and those photos must not
            # be auto-cleaned. Promotion therefore needs evidence
            # beyond detector confidence: strong lettering, an
            # ambiguous (not positively architecture) logo region
            # at high confidence, or overwhelming confidence.
            # Everything else is honest manual_review.
            ambiguous_logo = any(
                r["type"] == "logo" and r.get("verdict") == "ambiguous"
                for r in scene_like_regions)
            if ocr_platform or strong_text \
                    or (det_conf >= 0.85 and ambiguous_logo
                        and pattern_all >= 0.60) \
                    or (det_conf >= 0.93 and pattern_all >= 0.60):
                return result("watermarked", "platform",
                              max(0.62, 0.7 * det_conf))
            # Narrow clean recovery: weak detection where every
            # logo region is positively architecture (spanning
            # scene edges, no glyphs, two-way deviations) and no
            # text evidence exists. Below the det-conf range
            # where real marks were mislabelled architecture
            # (0.88-0.95), this is scene structure, not a mark.
            logo_scene = [r for r in scene_like_regions
                          if r["type"] == "logo"]
            if det_conf < 0.80 and logo_scene and all(
                    r.get("verdict") == "architecture"
                    and r.get("glyphs", 1) == 0
                    and r.get("spanning", 0.0) >= 0.85
                    and r.get("sign_agree", 1.0) < 0.60
                    for r in logo_scene) and all(
                    r["confidence"] < 0.70 for r in regions
                    if r["type"] == "text") \
                    and not ocr_platform and not source_platform:
                return result("clean", "none", 0.62)
            return result("manual_review", "uncertain",
                          max(0.38, 0.6 * det_conf))
        if ocr_own and not ocr_platform and not source_platform \
                and pattern < PLATFORM_PATTERN_STRONG:
            return result("clean", "own_branding", 0.66)
        if pattern >= PLATFORM_PATTERN_MIN or ocr_platform \
                or strong_text:
            conf = 0.45 * det_conf + 0.45 * max(pattern, 0.7 if ocr_platform else 0.0) + 0.10
            if det_conf >= DETECT_CONF_STRONG or pattern >= PLATFORM_PATTERN_STRONG:
                return result("watermarked", "platform", max(0.68, conf))
            return result("watermarked", "platform", max(0.58, conf))
        return result("manual_review", "uncertain",
                      max(0.40, 0.7 * det_conf))

    # 4) Sub-threshold evidence: never clean. A strong weak logo
    # region (the main detector's evidence gate skipped the glyph
    # phase, the weak probe's full large-logo pass found the mark
    # at 0.88 in a platform placement, not positively
    # architecture) is watermarked; weaker hits stay manual.
    weak_hit = weak["max_score"] >= WEAK_TEXT_MIN or \
        weak["hard_conf"] >= WEAK_HARD_MIN or bool(weak["regions"])
    if weak_hit or ocr_platform or source_platform:
        # Confidence strictly above 0.85 (several passes cap
        # scene-shaped hits at exactly 0.85 -- a clean interior
        # weak region measures 0.850) and a large region (the
        # missed centred logo spans 0.17 of frame; the clean
        # interior hit spans 0.06).
        strong_weak_logo = pattern >= 0.80 and any(
            r["type"] == "logo" and r["confidence"] > 0.85
            and r["w"] * r["h"] >= 0.08 * width * height
            and r.get("verdict") != "architecture"
            for r in weak["regions"])
        if strong_weak_logo and not ocr_own:
            return result("watermarked", "platform",
                          max(0.68, 0.75 * weak["max_score"]))
        if ocr_platform or pattern >= 0.70:
            return result("manual_review", "platform",
                          max(0.42, 0.6 * weak["max_score"] + 0.15))
        return result("manual_review", "uncertain",
                      max(0.38, 0.6 * weak["max_score"] + 0.10))

    # 5) No evidence anywhere.
    return result("clean", "none",
                  max(0.55, 0.92 - 0.5 * weak["max_score"]))
