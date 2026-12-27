"""Exact-logo template removal ("remove my old logo").

The user provides the OLD company logo once (a transparent PNG, a logo on a
solid background, or a logo auto-extracted from one sample photo). This
module then finds that exact logo in every photo -- even when the instance
in the photo is scaled or semi-transparent -- builds an exact silhouette
mask, and removes it with the existing inpainting engine.

How it works
------------
1. ``load_logo`` normalises any logo input into a :class:`LogoTemplate`
   (BGR colours + alpha silhouette, trimmed to the logo's bounding box).
   Transparent PNGs use their alpha channel as the shape. Solid-background
   logos get their shape from background estimation (border colour +
   distance thresholding); a logo that fills its whole frame (a cropped
   badge) is kept whole.
2. ``find_logo`` searches a scale pyramid with masked template matching on
   two representations that survive alpha blending: gradient magnitude
   (alpha blending only scales gradients, and normalised correlation is
   scale-invariant) and local-contrast-normalised grey. Candidate peaks
   are refined at full resolution, then verified and refined by
   per-pixel alpha estimation: the photo patch is modelled as
   ``patch = a * logo + (1 - a) * background`` with the background
   estimated by inpainting, and ``a`` solved by least squares. The final
   mask is the exact logo silhouette (plus a 2 px dilated removal mask
   that also catches the anti-aliased fringe).
3. ``remove_logo`` removes every verified instance with the existing
   inpainting (``core.remove_watermark``) and can then fall back to the
   automatic detector for any *other* marks.
4. ``extract_logo_from_photo`` builds a template from one sample photo:
   crop the detected badge/logo region (or a caller-supplied rough box),
   estimate the scene background, and emit a transparent logo image.

Free/open-source only (OpenCV + NumPy, already required by this package).
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

import cv2
import time as _time
import numpy as np

ImageLike = Union[str, Path, bytes, np.ndarray]

# Search tuning -------------------------------------------------------------
_SEARCH_MAX_DIM = 640           # search on a downscaled copy above this size
_SCALE_MIN, _SCALE_MAX = 0.3, 2.5   # native-scale pyramid range (task spec)
_SCALE_RATIO = 1.07             # pyramid step (refinement covers the gaps)
_MIN_TEMPLATE_PX = 18           # smallest template side worth matching
_SCORE_FLOOR = 0.14             # candidate peak floor (alpha ranking filters)
_FOUND_SCORE = 0.30             # verified-match score floor (with alpha fit)
_MIN_INSTANCE_ALPHA = 0.12      # faintest instance opacity we accept
_MAX_INSTANCES = 8


# --------------------------------------------------------------------------
# Input helpers
# --------------------------------------------------------------------------
def _to_bgra(image: ImageLike) -> np.ndarray:
    """Return a BGRA uint8 array from a path / bytes / ndarray / PIL image."""
    if isinstance(image, (str, Path)):
        data = cv2.imread(str(image), cv2.IMREAD_UNCHANGED)
        if data is None:
            raise ValueError(f"Could not read image: {image}")
    elif isinstance(image, (bytes, bytearray)):
        data = cv2.imdecode(np.frombuffer(bytes(image), dtype=np.uint8),
                            cv2.IMREAD_UNCHANGED)
        if data is None:
            raise ValueError("Could not decode image bytes")
    elif isinstance(image, np.ndarray):
        data = image
    else:  # PIL Image or similar
        try:
            from PIL import Image as _PILImage
            if isinstance(image, _PILImage.Image):
                arr = np.array(image.convert("RGBA"))
                return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGRA)
        except Exception:
            pass
        raise TypeError("image must be a path, bytes, PIL Image, or numpy array")
    if data.ndim == 2:
        return cv2.cvtColor(data, cv2.COLOR_GRAY2BGRA)
    if data.ndim == 3 and data.shape[2] == 3:
        return cv2.cvtColor(data, cv2.COLOR_BGR2BGRA)
    if data.ndim == 3 and data.shape[2] == 4:
        return data.copy()
    raise ValueError("Unsupported image shape")


def _to_bgr(image: ImageLike) -> np.ndarray:
    return _to_bgra(image)[:, :, :3].copy()


def _odd(n: int) -> int:
    n = max(3, int(n))
    return n if n % 2 == 1 else n + 1


# --------------------------------------------------------------------------
# Logo template
# --------------------------------------------------------------------------
@dataclass
class LogoTemplate:
    """Normalised logo: BGR colours + alpha silhouette, tightly trimmed."""

    bgr: np.ndarray            # HxWx3 uint8
    alpha: np.ndarray          # HxW uint8, 0..255 (silhouette + soft edges)
    source: str = "upload"     # upload | extract | solid-background

    @property
    def width(self) -> int:
        return int(self.bgr.shape[1])

    @property
    def height(self) -> int:
        return int(self.bgr.shape[0])

    @property
    def mask(self) -> np.ndarray:
        """Binary silhouette (alpha >= 128)."""
        return np.where(self.alpha >= 128, 255, 0).astype(np.uint8)

    def to_bgra(self) -> np.ndarray:
        return np.dstack([self.bgr, self.alpha])

    def to_png_bytes(self) -> bytes:
        ok, buf = cv2.imencode(".png", self.to_bgra())
        if not ok:
            raise ValueError("Could not encode logo PNG")
        return buf.tobytes()

    def content_hash(self) -> str:
        return hashlib.sha256(self.to_png_bytes()).hexdigest()


def _trim(bgr: np.ndarray, alpha: np.ndarray, pad: int = 1):
    ys, xs = np.where(alpha > 8)
    if len(xs) == 0:
        raise ValueError("Logo image appears empty (no visible logo found). "
                         "Upload a clearer logo image.")
    h, w = alpha.shape
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + 1 + pad)
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + 1 + pad)
    return bgr[y0:y1, x0:x1].copy(), alpha[y0:y1, x0:x1].copy()


def _solid_background_alpha(bgr: np.ndarray) -> np.ndarray:
    """Derive a silhouette for a logo sitting on a solid background."""
    h, w = bgr.shape[:2]
    border = np.concatenate([
        bgr[0, :, :].reshape(-1, 3), bgr[-1, :, :].reshape(-1, 3),
        bgr[:, 0, :].reshape(-1, 3), bgr[:, -1, :].reshape(-1, 3)])
    bg = np.median(border, axis=0)
    dist = np.max(np.abs(bgr.astype(np.int16) - bg.astype(np.int16)), axis=2)
    dist_u8 = np.clip(dist, 0, 255).astype(np.uint8)
    otsu, _ = cv2.threshold(dist_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = float(np.clip(max(22.0, otsu * 0.6), 22.0, 90.0))
    mask = np.where(dist > thr, 255, 0).astype(np.uint8)
    coverage = float(np.count_nonzero(mask)) / float(mask.size)
    # A badge/logo cropped tight to its frame differs from its own border
    # almost everywhere: the whole frame IS the logo.
    if coverage > 0.85:
        return np.full((h, w), 255, np.uint8)
    # Clean specks, close letter gaps slightly, keep plausible components.
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros_like(mask)
    for i in range(1, count):
        if int(stats[i, cv2.CC_STAT_AREA]) >= max(12, int(0.0004 * h * w)):
            keep[labels == i] = 255
    if not np.any(keep):
        keep = mask
    # Soft alpha from distance so edges anti-alias like a real PNG.
    alpha = np.clip((dist.astype(np.float32) - thr * 0.55) / max(8.0, thr * 0.9),
                    0.0, 1.0)
    alpha = np.where(keep > 0, np.maximum(alpha, 0.85), alpha * 0.35)
    return (alpha * 255).astype(np.uint8)


def load_logo(source: ImageLike) -> LogoTemplate:
    """Load and normalise a logo from a path, bytes, ndarray, or PIL image.

    Transparent PNGs: the alpha channel is the silhouette. Solid-background
    images (JPG, opaque PNG): the silhouette is derived by background
    estimation. The result is trimmed to the logo's bounding box.
    """
    if isinstance(source, LogoTemplate):
        return source
    bgra = _to_bgra(source)
    bgr, alpha = bgra[:, :, :3], bgra[:, :, 3]
    has_transparency = bool(np.min(alpha) < 250
                            and np.mean(alpha < 250) > 0.02)
    if has_transparency:
        bgr_t, alpha_t = _trim(bgr, alpha)
        return LogoTemplate(bgr=bgr_t, alpha=alpha_t, source="upload")
    alpha_est = _solid_background_alpha(bgr)
    bgr_t, alpha_t = _trim(bgr, alpha_est)
    return LogoTemplate(bgr=bgr_t, alpha=alpha_t, source="solid-background")


# --------------------------------------------------------------------------
# Matching representations
# --------------------------------------------------------------------------
def _gray(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def _gradient_mag(gray: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    return cv2.GaussianBlur(mag, (3, 3), 0)


def _highpass(gray: np.ndarray) -> np.ndarray:
    """Local-contrast-normalised grey: grey minus a wide blur."""
    sigma = max(4.0, min(gray.shape[:2]) / 45.0)
    blur = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=sigma)
    return gray.astype(np.float32) - blur


def _big_blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur for large sigma via downscale-blur-upscale.

    cv2.GaussianBlur with sigma ~100 builds a ~600px kernel and takes
    seconds; the background estimate only needs low frequencies.
    """
    if sigma <= 12.0:
        return cv2.GaussianBlur(img, (0, 0), sigmaX=sigma)
    k = 12.0 / sigma
    h, w = img.shape[:2]
    small = cv2.resize(img, (max(8, int(w * k)), max(8, int(h * k))),
                       interpolation=cv2.INTER_AREA)
    blurred = cv2.GaussianBlur(small, (0, 0), sigmaX=12.0)
    return cv2.resize(blurred, (w, h), interpolation=cv2.INTER_LINEAR)


def _views_of(bgr: np.ndarray, blur_sigma: float = 0.0) -> dict:
    """Matching views of a BGR image.

    Alpha blending moves every view toward the logo's view in proportion
    to opacity, so normalised correlation survives semi-transparency.
    Lab a/b carry coloured logos on textured scenes (where grey/gradient
    correlation drowns in scene texture); whiteness carries white logos.
    ``blur_sigma`` softens gradient/high-pass views for the coarse search
    so thin strokes correlate across a few percent of scale error.
    """
    gray = _gray(bgr)
    grad, hp = _gradient_mag(gray), _highpass(gray)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2Lab).astype(np.float32)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    white = np.clip(hsv[:, :, 2].astype(np.float32)
                    - hsv[:, :, 1].astype(np.float32), 0, 255)
    # Low-frequency brightness: a white logo lifts it by a*(255-B), a dark
    # logo lowers it; the silhouette step survives scene texture.
    bright = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=3.0)
    views = {"grad": grad, "hp": hp, "gray": gray.astype(np.float32),
             "lab_a": lab[:, :, 1], "lab_b": lab[:, :, 2], "white": white,
             "bright": bright}
    if blur_sigma > 0:
        # Coarse search: soften every view so a few percent of scale
        # error does not collapse the correlation of solid logos.
        for name in ("grad", "hp"):
            views[name] = cv2.GaussianBlur(views[name], (0, 0),
                                           sigmaX=blur_sigma)
        for name in ("lab_a", "lab_b", "white"):
            views[name] = cv2.GaussianBlur(views[name], (0, 0),
                                           sigmaX=blur_sigma * 0.6)
    return views


def _template_views(tpl_bgr: np.ndarray, tpl_alpha: np.ndarray,
                    blur_sigma: float = 0.0):
    """Matching views + masks of a (scaled) template.

    The template is composited over mid-grey so views are defined
    everywhere; masks restrict correlation to real logo pixels (gradient
    uses an eroded mask: silhouette-boundary gradients depend on the
    photo background behind the logo, so internal edges carry the match;
    whiteness uses a dilated mask so the silhouette step counts).
    """
    a = (tpl_alpha.astype(np.float32) / 255.0)[:, :, None]
    comp = (tpl_bgr.astype(np.float32) * a + 128.0 * (1.0 - a)).astype(np.uint8)
    views = _views_of(comp, blur_sigma=blur_sigma)
    mask = np.where(tpl_alpha > 24, 255, 0).astype(np.uint8)
    mask_grad = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=2)
    if np.count_nonzero(mask_grad) < 0.35 * max(1, np.count_nonzero(mask)):
        mask_grad = mask
    mask_ring = cv2.dilate(mask, np.ones((9, 9), np.uint8), iterations=1)
    masks = {"grad": mask_grad, "hp": mask, "gray": mask,
             "lab_a": mask, "lab_b": mask, "white": mask_ring,
             "bright": mask_ring}
    return views, masks


def _scaled_template(logo: LogoTemplate, scale: float):
    w = max(4, int(round(logo.width * scale)))
    h = max(4, int(round(logo.height * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
    bgr = cv2.resize(logo.bgr, (w, h), interpolation=interp)
    alpha = cv2.resize(logo.alpha, (w, h), interpolation=interp)
    return bgr, alpha


def _scaled_template_xy(logo: LogoTemplate, scale_x: float, scale_y: float):
    """Anisotropic template scale. A template built from one photo
    can be a few percent stretched versus another instance (the real
    house-Z template is 169x114 against a 144x117 instance), so the
    white-on-white rescue search allows independent x/y scales."""
    w = max(4, int(round(logo.width * scale_x)))
    h = max(4, int(round(logo.height * scale_y)))
    interp = cv2.INTER_AREA if min(scale_x, scale_y) < 1.0 else cv2.INTER_LINEAR
    bgr = cv2.resize(logo.bgr, (w, h), interpolation=interp)
    alpha = cv2.resize(logo.alpha, (w, h), interpolation=interp)
    return bgr, alpha


def _padded_dft(arr: np.ndarray, fh: int, fw: int) -> np.ndarray:
    ip = np.zeros((fh, fw), np.float32)
    ip[:arr.shape[0], :arr.shape[1]] = arr
    return cv2.dft(ip, flags=cv2.DFT_COMPLEX_OUTPUT)


def _flipped_dft(tpl: np.ndarray, fh: int, fw: int) -> np.ndarray:
    tp = np.zeros((fh, fw), np.float32)
    tp[:tpl.shape[0], :tpl.shape[1]] = np.flip(tpl)
    return cv2.dft(tp, flags=cv2.DFT_COMPLEX_OUTPUT)


def _corr_from_dfts(fi, ft, th, tw, ih, iw, fh, fw) -> np.ndarray:
    prod = cv2.mulSpectrums(fi, ft, 0, conjB=False)
    corr = cv2.idft(prod, flags=cv2.DFT_REAL_OUTPUT)
    return corr[th - 1:ih, tw - 1:iw] / float(fh * fw)


def _xcorr(img: np.ndarray, tpl: np.ndarray) -> np.ndarray:
    """Valid-region cross-correlation sum(img*tpl) via FFT."""
    ih, iw = img.shape[:2]
    th, tw = tpl.shape[:2]
    fh = cv2.getOptimalDFTSize(ih + th - 1)
    fw = cv2.getOptimalDFTSize(iw + tw - 1)
    return _corr_from_dfts(_padded_dft(img, fh, fw),
                           _flipped_dft(tpl, fh, fw),
                           th, tw, ih, iw, fh, fw)


def _match_score_map(img_view: np.ndarray, tpl_view: np.ndarray,
                     mask: np.ndarray, cache: Optional[dict] = None
                     ) -> Optional[np.ndarray]:
    """Masked TM_CCOEFF_NORMED via FFT sums (cv2's masked match is a
    slow direct loop for large templates).

    ``cache`` (one per find_logo call) memoises image-side DFTs: the
    same window views are correlated at many scales, and the image
    DFTs dominate the cost. Keys carry the source array's identity
    (data pointer + shape + strides); source views outlive the cache.
    """
    if tpl_view.shape[0] > img_view.shape[0] \
            or tpl_view.shape[1] > img_view.shape[1]:
        return None
    n = float(np.count_nonzero(mask))
    if n < 40:
        return None
    if cache is None:
        cache = {}
    m = (mask > 0).astype(np.float32)
    t = tpl_view.astype(np.float32)
    img = img_view.astype(np.float32)
    ih, iw = img.shape[:2]
    th, tw = t.shape[:2]
    fh = cv2.getOptimalDFTSize(ih + th - 1)
    fw = cv2.getOptimalDFTSize(iw + tw - 1)
    ikey = (img_view.ctypes.data, img_view.shape, img_view.strides,
            fh, fw)

    def _cached(key, make):
        hit = cache.get(key)
        if hit is not None:
            cache[key] = cache.pop(key)  # LRU refresh
            return hit
        hit = make()
        cache[key] = hit
        while len(cache) > 64:  # bound memory: DFTs are megabytes each
            cache.pop(next(iter(cache)))
        return hit

    fi = _cached(("i",) + ikey, lambda: _padded_dft(img, fh, fw))
    fi2 = _cached(("i2",) + ikey,
                  lambda: _padded_dft(img * img, fh, fw))
    mkey = (hashlib.md5(mask.tobytes()).hexdigest(), fh, fw)
    fm = _cached(("m",) + mkey, lambda: _flipped_dft(m, fh, fw))
    s_it = _corr_from_dfts(fi, _flipped_dft(t * m, fh, fw),
                           th, tw, ih, iw, fh, fw)
    s_i = _corr_from_dfts(fi, fm, th, tw, ih, iw, fh, fw)
    s_i2 = _corr_from_dfts(fi2, fm, th, tw, ih, iw, fh, fw)
    t_mean = float(np.sum(t * m) / n)
    t_var = float(np.sum((t - t_mean) ** 2 * m))
    if t_var <= 1e-9:
        return None
    num = s_it - s_i * t_mean
    var_i = np.maximum(s_i2 - s_i * s_i / n, 0.0)
    denom = np.sqrt(var_i * t_var)
    result = np.where(denom > 1e-9, num / np.maximum(denom, 1e-9), -1.0)
    result = np.where(np.isfinite(result), result, -1.0)
    return np.clip(result, -1.0, 1.0).astype(np.float32)


_VIEW_WEIGHTS = {"grad": 0.26, "hp": 0.12, "gray": 0.08,
                 "lab_a": 0.18, "lab_b": 0.18, "white": 0.08,
                 "bright": 0.10}

_TPL_VIEW_CACHE: dict = {}


def _combined_score_map(views, logo: LogoTemplate, scale: float,
                        coarse: bool = False, cache: Optional[dict] = None):
    """Weighted score map over alpha-robust views (see _views_of).

    Views whose template side is (near-)constant are skipped: a white
    logo has no Lab signal, a grey logo no whiteness signal, and masked
    correlation against a constant template is undefined noise.
    """
    cache_key = (id(logo), round(float(scale), 4), coarse)
    cached = _TPL_VIEW_CACHE.get(cache_key)
    if cached is not None:
        tpl_bgr, tpl_alpha, t_views, masks = cached
    else:
        tpl_bgr, tpl_alpha = _scaled_template(logo, scale)
        t_views, masks = _template_views(
            tpl_bgr, tpl_alpha, blur_sigma=2.0 if coarse else 0.0)
        if len(_TPL_VIEW_CACHE) > 48:
            _TPL_VIEW_CACHE.clear()
        _TPL_VIEW_CACHE[cache_key] = (tpl_bgr, tpl_alpha, t_views, masks)
    parts, weights = [], []
    for name, weight in _VIEW_WEIGHTS.items():
        if coarse and name in ("gray", "hp"):
            continue  # grey/high-pass only add precision in refinement
        t_view = t_views[name]
        m = masks[name]
        if float(np.std(t_view[m > 0])) < 4.0:
            continue
        s = _match_score_map(views[name], t_view, m, cache=cache)
        if s is not None:
            parts.append(s)
            weights.append(weight)
    if not parts:
        return None, tpl_bgr, tpl_alpha
    total = sum(weights)
    score = sum(p * (w / total) for p, w in zip(parts, weights))
    return score.astype(np.float32), tpl_bgr, tpl_alpha


def _candidate_scales(logo: LogoTemplate, img_w: int, img_h: int) -> list[float]:
    """Pyramid: native 0.3-2.5x plus photo-relative sizes, deduplicated."""
    scales = set()
    s = _SCALE_MIN
    while s <= _SCALE_MAX * 1.001:
        scales.add(round(s, 4)); s *= _SCALE_RATIO
    # Photo-relative widths (a provided logo file's pixel size is arbitrary;
    # instances are usually 5%-55% of the photo width).
    for frac in (0.05, 0.07, 0.09, 0.12, 0.16, 0.21, 0.27, 0.35, 0.45, 0.55):
        scales.add(round((frac * img_w) / max(1, logo.width), 4))
    out = []
    for s in sorted(scales):
        w, h = logo.width * s, logo.height * s
        # Instances below ~4% of photo width are scene rectangles far more
        # often than logos; real old-logo instances are larger.
        if min(w, h) < _MIN_TEMPLATE_PX or w < 0.04 * img_w \
                or w > img_w or h > img_h:
            continue
        if out and s / out[-1] < 1.02:  # near-duplicate of previous scale
            continue
        out.append(float(s))
    return out


@dataclass
class LogoLocation:
    x: int
    y: int
    w: int
    h: int
    scale: float
    score: float
    alpha_est: float          # estimated instance opacity 0..1
    fit: float                # alpha-model fit quality 0..1
    scale_y: float = 0.0      # anisotropic y scale (0 = same as scale)

    def as_dict(self) -> dict:
        return {"x": int(self.x), "y": int(self.y), "w": int(self.w),
                "h": int(self.h), "type": "exact_logo",
                "confidence": round(float(self.score), 3),
                "scale": round(float(self.scale), 3),
                "scale_y": round(float(self.scale_y or self.scale), 3),
                "alpha_est": round(float(self.alpha_est), 3)}


@dataclass
class LogoResult:
    found: bool
    mask: np.ndarray                       # exact silhouette(s), 0/255
    removal_mask: np.ndarray               # silhouette dilated 7 px, dark detail protected
    confidence: float
    locations: list[LogoLocation] = field(default_factory=list)
    template_id: str = ""                  # content hash of the matched template

    def as_dict(self) -> dict:
        return {"found": bool(self.found),
                "confidence": round(float(self.confidence), 3),
                "template_id": self.template_id,
                "locations": [loc.as_dict() for loc in self.locations],
                "coverage": round(float(np.count_nonzero(self.mask))
                                  / float(max(1, self.mask.size)), 4)}


def _box_iou(a, b) -> float:
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    return inter / float(aw * ah + bw * bh - inter)


# --------------------------------------------------------------------------
# Alpha estimation + mask refinement
# --------------------------------------------------------------------------
def _background_estimate(patch: np.ndarray, support_d: np.ndarray):
    """Background behind the logo support, via harmonic fill.

    Telea inpainting over a large white-on-white logo propagates the
    bright surround inward and over-brightens the estimate, which
    collapses alpha evidence (fit_const 0.08 at the true location of
    the real house-Z sample). A harmonic (Laplace) fill interpolates
    between the ring of known pixels around the support, preserving
    the shadow/door brightness ramp the alpha model needs
    (fit_const 0.23, slope-implied alpha ~0.4-0.55 at the same
    location). Falls back to downscaled Telea if the fill fails.
    """
    try:
        from .core import _harmonic_fill
        return _harmonic_fill(patch, support_d)
    except Exception:
        pass
    ph, pw = patch.shape[:2]
    k = min(1.0, 260.0 / float(max(ph, pw)))
    if k < 1.0:
        small = cv2.resize(patch, (max(8, int(pw * k)), max(8, int(ph * k))),
                           interpolation=cv2.INTER_AREA)
        smask = cv2.resize(support_d, (small.shape[1], small.shape[0]),
                           interpolation=cv2.INTER_NEAREST)
        bg_small = cv2.inpaint(small, smask, 4, cv2.INPAINT_TELEA)
        return cv2.resize(bg_small, (pw, ph), interpolation=cv2.INTER_LINEAR)
    return cv2.inpaint(patch, support_d, 5, cv2.INPAINT_TELEA)


def _background_estimate_full(patch: np.ndarray, support_d: np.ndarray):
    """Full-resolution inpainted background (removal path only).

    The downscaled estimate used for detection smooths away facade
    structure behind large logos, biasing the opacity solve; removal
    runs once per verified location, so it can afford full resolution
    (capped at 1000 px on the long side to bound the cost).
    """
    ph, pw = patch.shape[:2]
    k = min(1.0, 1000.0 / float(max(ph, pw)))
    if k < 1.0:
        small = cv2.resize(patch, (max(8, int(pw * k)), max(8, int(ph * k))),
                           interpolation=cv2.INTER_AREA)
        smask = cv2.resize(support_d, (small.shape[1], small.shape[0]),
                           interpolation=cv2.INTER_NEAREST)
        bg_small = cv2.inpaint(small, smask, 4, cv2.INPAINT_TELEA)
        return cv2.resize(bg_small, (pw, ph), interpolation=cv2.INTER_LINEAR)
    return cv2.inpaint(patch, support_d, 5, cv2.INPAINT_TELEA)


def _estimate_alpha(patch: np.ndarray, tpl_bgr: np.ndarray,
                    tpl_alpha: np.ndarray, light: bool = False,
                    bg_override: Optional[np.ndarray] = None):
    """Least-squares alpha for patch = a*logo + (1-a)*background.

    Returns (alpha_map, opacity, fit, consistency, shape_corr, signal,
    fit_const). ``fit`` uses the free per-pixel alpha map; ``fit_const``
    uses the single instance opacity (a = opacity * template_alpha) --
    real watermark blends have one opacity, so fit_const separates true
    instances from scene look-alikes that only fit with per-pixel alpha
    freedom. ``signal`` is the mean |patch - background| over the logo
    support: a real instance deviates from its background measurably.
    """
    support = np.where(tpl_alpha > 12, 255, 0).astype(np.uint8)
    support_d = cv2.dilate(support, np.ones((5, 5), np.uint8), iterations=1)
    if bg_override is not None:
        bg = bg_override
    elif light:
        # Ranking/polish evaluations only: support-excluded
        # normalised blur instead of harmonic fill per candidate
        # (harmonic fill per alpha eval made find_logo crawl,
        # Track M). Final verification (light=False) keeps the
        # harmonic background.
        wgt = np.where(support_d > 0, 0.0, 1.0).astype(np.float32)
        sigma = max(6.0, min(patch.shape[:2]) / 3.0)
        num = _big_blur(patch.astype(np.float32) * wgt[:, :, None], sigma)
        den = _big_blur(wgt, sigma)
        bg = np.clip(num / np.maximum(den, 1e-3)[:, :, None],
                     0, 255).astype(np.uint8)
    else:
        bg = _background_estimate(patch, support_d)
    p = patch.astype(np.float32)
    l = tpl_bgr.astype(np.float32)
    b = bg.astype(np.float32)
    diff = l - b
    denom = np.sum(diff * diff, axis=2)
    numer = np.sum((p - b) * diff, axis=2)
    a_map = np.where(denom > 120.0, numer / np.maximum(denom, 1e-6), 0.0)
    a_map = np.clip(a_map, 0.0, 1.0)
    a0 = tpl_alpha.astype(np.float32) / 255.0
    core = a0 > 0.85
    if np.count_nonzero(core) < 30:
        core = a0 > 0.5
    # Instance opacity by global least squares over the core (one number
    # for the whole instance; far less noisy than per-pixel ratios).
    if np.any(core):
        num_g = float(np.sum(numer[core]))
        den_g = float(np.sum(denom[core]))
        opacity = num_g / den_g if den_g > 1e-6 else float(
            np.median(a_map[core]))
    else:
        opacity = 0.0
    opacity = float(np.clip(opacity, 0.0, 1.0))
    # Consistency: fraction of core pixels whose alpha agrees with the
    # instance opacity. A real instance (even white-on-white) is
    # consistent; only meaningful together with a real opacity signal.
    consistency = float(np.mean(np.abs(a_map[core] - opacity) <= 0.25)) \
        if np.any(core) else 0.0
    # Fit quality: how much of the patch's deviation from background the
    # alpha model explains, over the logo support.
    model = a_map[:, :, None] * l + (1.0 - a_map[:, :, None]) * b
    sup = support > 0
    resid = float(np.mean(np.abs(p - model)[sup])) if np.any(sup) else 99.0
    signal = float(np.mean(np.abs(p - b)[sup])) if np.any(sup) else 0.0
    fit = float(np.clip(1.0 - resid / max(signal, 1.0), 0.0, 1.0)) \
        if signal > 2.0 else 0.0
    # Constant-opacity model fit (see docstring).
    a_const = (opacity * a0)[:, :, None]
    model_c = a_const * l + (1.0 - a_const) * b
    resid_c = float(np.mean(np.abs(p - model_c)[sup])) if np.any(sup) \
        else 99.0
    fit_const = float(np.clip(1.0 - resid_c / max(signal, 1.0), 0.0, 1.0)) \
        if signal > 2.0 else 0.0
    # Per-colour-cluster check: a real instance blends EVERY logo colour
    # at the same opacity. A scene look-alike (a blue window matching a
    # navy badge outline) fits the dominant colour but not the gold
    # circle or white text. Flag clusters whose own opacity or residual
    # disagrees with the instance model.
    cluster_bad = False
    if not light and np.any(core) and opacity > 0.03:
        resid_map = np.mean(np.abs(p - model_c), axis=2)
        overall_resid = float(np.mean(resid_map[core]))
        q = (tpl_bgr >> 3).astype(np.int32)
        code = q[:, :, 0] * 1024 + q[:, :, 1] * 32 + q[:, :, 2]
        codes, counts = np.unique(code[core], return_counts=True)
        n_core = float(np.count_nonzero(core))
        for idx in np.argsort(-counts)[:6]:
            sel = core & (code == codes[idx])
            frac = float(np.count_nonzero(sel)) / n_core
            if frac < 0.02:
                continue
            if float(np.mean(resid_map[sel])) > overall_resid * 1.9 + 14.0:
                cluster_bad = True
                break
            if frac >= 0.08:
                den_c = float(np.sum(denom[sel]))
                op_c = float(np.sum(numer[sel])) / den_c \
                    if den_c > 1e-6 else 0.0
                if op_c < 0.3 * opacity - 0.05 \
                        or op_c > 2.5 * opacity + 0.10:
                    cluster_bad = True
                    break
    # Shape correlation: a real instance's alpha map follows the template
    # silhouette (a_map ~= opacity * a0); look-alike scene objects (window
    # frames matching a badge outline) do not.
    support = cv2.dilate(support, np.ones((5, 5), np.uint8), iterations=1) > 0
    va, vb = a_map[support], a0[support]
    if va.size > 50 and float(np.std(va)) > 1e-6 and float(np.std(vb)) > 1e-6:
        shape_corr = float(np.corrcoef(va, vb)[0, 1])
        shape_corr = float(np.clip(shape_corr, -1.0, 1.0)) \
            if np.isfinite(shape_corr) else 0.0
    else:
        shape_corr = 0.0
    return a_map, opacity, fit, consistency, shape_corr, signal, \
        fit_const, cluster_bad


def _estimate_alpha_at(bgr: np.ndarray, x: int, y: int,
                       tpl_bgr: np.ndarray, tpl_alpha: np.ndarray,
                       light: bool = False):
    """Alpha estimation with scene margin around the candidate box.

    A tight badge template's silhouette covers nearly its whole box, so
    inpainting the box alone has no scene border to learn the background
    from. Estimating on a padded patch (template centred, alpha 0 in the
    margin) gives the inpaint real surroundings.
    """
    H, W = bgr.shape[:2]
    th, tw = tpl_bgr.shape[:2]
    if x < 0 or y < 0 or x + tw > W or y + th > H:
        # Clip the template to the photo (callers normally guard, but a
        # clipped estimate beats a crash).
        cx0, cy0 = max(0, -x), max(0, -y)
        cx1, cy1 = min(tw, W - x), min(th, H - y)
        if cx1 - cx0 < 8 or cy1 - cy0 < 8:
            return (np.zeros((max(1, th), max(1, tw)), np.float32),
                    0.0, 0.0, 0.0, 0.0, 0.0, 0.0, True)
        tpl_bgr = tpl_bgr[cy0:cy1, cx0:cx1]
        tpl_alpha = tpl_alpha[cy0:cy1, cx0:cx1]
        x, y = x + cx0, y + cy0
        th, tw = tpl_bgr.shape[:2]
    pad = max(10, min(tw, th) // 3)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + tw + pad), min(H, y + th + pad)
    patch = bgr[y0:y1, x0:x1]
    ph, pw = patch.shape[:2]
    big_bgr = np.zeros((ph, pw, 3), np.uint8)
    big_alpha = np.zeros((ph, pw), np.uint8)
    oy, ox = y - y0, x - x0
    big_bgr[oy:oy + th, ox:ox + tw] = tpl_bgr
    big_alpha[oy:oy + th, ox:ox + tw] = tpl_alpha
    a_map, opacity, fit, consistency, shape_corr, signal, fit_const, \
        cluster_bad = _estimate_alpha(patch, big_bgr, big_alpha,
                                      light=light)
    return a_map[oy:oy + th, ox:ox + tw], opacity, fit, consistency, \
        shape_corr, signal, fit_const, cluster_bad


def _unblend_locations(bgr: np.ndarray, locations, tpl: LogoTemplate):
    """Undo alpha blending at verified locations where the model holds.

    patch = a*logo + (1-a)*background  =>  background = (patch - a*logo)
    / (1-a). For semi-transparent instances this recovers the real photo
    background (texture, edges) far better than inpainting. Pixels where
    the model does not explain the photo (high residual) or alpha is too
    high to invert safely are left for inpainting. Returns
    (unblended_image, inpaint_mask).
    """
    out = bgr.copy()
    inpaint_mask = np.zeros(bgr.shape[:2], np.uint8)
    H, W = bgr.shape[:2]
    for loc in locations:
        tpl_bgr, tpl_alpha = _scaled_template_xy(
            tpl, loc.scale, loc.scale_y or loc.scale)
        th, tw = tpl_bgr.shape[:2]
        pad = max(10, min(tw, th) // 3)
        x0, y0 = max(0, loc.x - pad), max(0, loc.y - pad)
        x1, y1 = min(W, loc.x + tw + pad), min(H, loc.y + th + pad)
        patch = bgr[y0:y1, x0:x1]
        ph, pw = patch.shape[:2]
        big_bgr = np.zeros((ph, pw, 3), np.uint8)
        big_alpha = np.zeros((ph, pw), np.uint8)
        oy, ox = loc.y - y0, loc.x - x0
        big_bgr[oy:oy + th, ox:ox + tw] = tpl_bgr
        big_alpha[oy:oy + th, ox:ox + tw] = tpl_alpha
        _am, opacity, _fit, _cons, _corr, _sig, _fc, _cb = \
            _estimate_alpha(patch, big_bgr, big_alpha)
        support = np.where(big_alpha > 12, 255, 0).astype(np.uint8)
        support_d = cv2.dilate(support, np.ones((5, 5), np.uint8),
                               iterations=1)
        p = patch.astype(np.float32)
        l = big_bgr.astype(np.float32)
        a0 = big_alpha.astype(np.float32) / 255.0
        # One opacity for the whole instance (how watermarks are really
        # blended): per-pixel alpha noise would print into the recovery.
        # The plain least-squares opacity is biased upward by background
        # -estimate error (errors-in-variables: the error energy adds to
        # both sides of the regression), and a +0.03 opacity error at
        # alpha 0.15 leaves a ~20% ghost. A median-centred trimmed
        # least-squares against a full-resolution background estimate
        # removes most of that bias.
        core = a0 > 0.85
        if np.count_nonzero(core) < 30:
            core = a0 > 0.5
        bg_full = _background_estimate_full(patch, support_d)
        if bg_full is not None and np.any(core):
            bf = bg_full.astype(np.float32)
            diff = l - bf
            denom_px = np.sum(diff * diff, axis=2)
            numer_px = np.sum((p - bf) * diff, axis=2)
            valid = core & (denom_px > 120.0)
            if np.count_nonzero(valid) >= 50:
                a_px = numer_px[valid] / np.maximum(denom_px[valid], 1e-6)
                med = float(np.median(a_px))
                sel = valid & (np.abs(numer_px
                                      / np.maximum(denom_px, 1e-6)
                                      - med) <= 0.15)
                den_s = float(np.sum(denom_px[sel]))
                if den_s > 1e-6:
                    trimmed = float(np.sum(numer_px[sel])) / den_s
                    trimmed = float(np.clip(trimmed, 0.0, 1.0))
                    if abs(trimmed - opacity) <= 0.20:
                        opacity = trimmed
        a_use = np.clip(opacity * a0, 0.0, 0.95)
        denom = np.clip(1.0 - a_use, 0.12, 1.0)[:, :, None]
        recovered = np.clip((p - a_use[:, :, None] * l) / denom, 0, 255)
        # Plausibility gate: edges in the recovered background that are
        # far stronger than the photo's own edges at the same pixels
        # mean the model failed there (wrong template colour) -- inpaint
        # those pixels. True background edges (window frames behind the
        # logo) appear in both and survive.
        rec_full = np.where((support > 0)[:, :, None],
                            recovered, p).astype(np.uint8)
        grad = _gradient_mag(_gray(rec_full))
        grad_photo = _gradient_mag(_gray(patch))
        bad = (grad > 2.5 * grad_photo + 80.0) & (grad > 150.0) \
            & (support > 0)
        bad = cv2.dilate(bad.astype(np.uint8), np.ones((3, 3), np.uint8),
                         iterations=1) > 0
        unblend_ok = (support > 0) & (a_use >= 0.005) & (a_use <= 0.88) \
            & ~bad
        region = out[y0:y1, x0:x1]
        region[unblend_ok] = recovered[unblend_ok].astype(np.uint8)
        out[y0:y1, x0:x1] = region
        # Everything else inside the (dilated) silhouette that was not
        # recovered needs inpainting.
        need = (support_d > 0) & ~unblend_ok
        m = inpaint_mask[y0:y1, x0:x1]
        m[need] = 255
        inpaint_mask[y0:y1, x0:x1] = m
    return out, inpaint_mask


def _native_fit_const(bgr: np.ndarray, x: int, y: int,
                      tpl: LogoTemplate, scale: float) -> float:
    """Constant-opacity fit evaluated at the template's native size.

    At small instance scales the downscaled template loses its internal
    detail (text, cut-outs), so generic scene shapes can fit it. Scaling
    the photo patch back up to native size restores the detail test: a
    real instance still fits, a look-alike does not.
    """
    tpl_bgr, tpl_alpha = _scaled_template(tpl, scale)
    th, tw = tpl_bgr.shape[:2]
    H, W = bgr.shape[:2]
    pad = max(10, min(tw, th) // 3)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + tw + pad), min(H, y + th + pad)
    patch = bgr[y0:y1, x0:x1]
    ph, pw = patch.shape[:2]
    up = 1.0 / max(scale, 1e-6)
    up = min(up, 1400.0 / max(ph, pw))
    if up <= 1.05:
        return 1.0
    big = cv2.resize(patch, (int(round(pw * up)), int(round(ph * up))),
                     interpolation=cv2.INTER_LINEAR)
    bh, bw = big.shape[:2]
    nt_bgr = cv2.resize(tpl.bgr, (int(round(tw * up)), int(round(th * up))),
                        interpolation=cv2.INTER_LINEAR)
    nt_alpha = cv2.resize(tpl.alpha, (nt_bgr.shape[1], nt_bgr.shape[0]),
                          interpolation=cv2.INTER_LINEAR)
    big_bgr = np.zeros((bh, bw, 3), np.uint8)
    big_alpha = np.zeros((bh, bw), np.uint8)
    oy, ox = int(round((y - y0) * up)), int(round((x - x0) * up))
    nh, nw = nt_bgr.shape[:2]
    oy = min(oy, max(0, bh - nh))
    ox = min(ox, max(0, bw - nw))
    big_bgr[oy:oy + nh, ox:ox + nw] = nt_bgr
    big_alpha[oy:oy + nh, ox:ox + nw] = nt_alpha
    return _estimate_alpha(big, big_bgr, big_alpha)[6]


def _alpha_score_map(win_bgr: np.ndarray, logo: LogoTemplate,
                     scale: float):
    """Alpha-model evidence map via matchTemplate sums.

    For patch = op*a0*logo + (1-op*a0)*bg with bg approximated by a
    wide blur, the least-squares opacity and constant-model fit at
    every position reduce to correlation sums, computable with a few
    unmasked matchTemplates. Peaks seed candidates where masked
    correlation peaks fail (faint logo, busy scene).
    """
    tpl_bgr, tpl_alpha = _scaled_template(logo, scale)
    th, tw = tpl_bgr.shape[:2]
    if tw > win_bgr.shape[1] or th > win_bgr.shape[0]:
        return None
    a0 = tpl_alpha.astype(np.float32) / 255.0
    sigma = max(6.0, min(tw, th) / 2.5)
    bg = _big_blur(win_bgr, sigma).astype(np.float32)
    p = win_bgr.astype(np.float32)
    l = tpl_bgr.astype(np.float32)
    pb = np.sum(p * bg, axis=2)
    b2 = np.sum(bg * bg, axis=2)
    p2 = np.sum(p * p, axis=2)

    def _m(img, t):
        # Cross-correlation via FFT (cv2.matchTemplate TM_CCORR falls
        # back to a direct O(n*m) loop for large templates).
        ih, iw = img.shape[:2]
        fh = cv2.getOptimalDFTSize(ih + th - 1)
        fw = cv2.getOptimalDFTSize(iw + tw - 1)
        ip = np.zeros((fh, fw), np.float32)
        ip[:ih, :iw] = img
        tp = np.zeros((fh, fw), np.float32)
        tp[:th, :tw] = np.flip(t)
        fi = cv2.dft(ip, flags=cv2.DFT_COMPLEX_OUTPUT)
        ft = cv2.dft(tp, flags=cv2.DFT_COMPLEX_OUTPUT)
        prod = cv2.mulSpectrums(fi, ft, 0, conjB=False)
        corr = cv2.idft(prod, flags=cv2.DFT_REAL_OUTPUT)
        return corr[th - 1:ih, tw - 1:iw] / float(fh * fw)

    mpb, mb2, mp2 = _m(pb, a0), _m(b2, a0), _m(p2, a0)
    num = -mpb + mb2
    den = mb2 + float(np.sum(a0 * np.sum(l * l, axis=2)))
    sig2 = mp2 - 2.0 * mpb + mb2
    a0l = a0[:, :, None] * l
    for c in range(3):
        num = num + _m(p[:, :, c], a0l[:, :, c]) \
            - _m(bg[:, :, c], a0l[:, :, c])
        den = den - 2.0 * _m(bg[:, :, c], a0l[:, :, c])
    den = np.maximum(den, 1e-3)
    op = np.clip(num / den, 0.0, 1.0)
    resid2 = np.maximum(sig2 - num * num / den, 0.0)
    fitc = 1.0 - np.sqrt(resid2 / np.maximum(sig2, 1e-3))
    signal = np.sqrt(np.maximum(sig2, 0.0) / max(float(np.sum(a0)), 1.0))
    score = np.sqrt(np.clip(fitc, 0.0, 1.0)) * np.sqrt(op) \
        * np.minimum(1.0, signal / 25.0)
    return np.where(np.isfinite(score), score, 0.0).astype(np.float32)


def _quick_alpha_obj(bgr: np.ndarray, x: int, y: int,
                     tpl_bgr: np.ndarray, tpl_alpha: np.ndarray) -> float:
    """Downscaled alpha-model objective at one position (grid scans)."""
    H, W = bgr.shape[:2]
    th, tw = tpl_bgr.shape[:2]
    pad = max(10, min(tw, th) // 3)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + tw + pad), min(H, y + th + pad)
    patch = bgr[y0:y1, x0:x1]
    ph, pw = patch.shape[:2]
    big_bgr = np.zeros((ph, pw, 3), np.uint8)
    big_alpha = np.zeros((ph, pw), np.uint8)
    oy, ox = y - y0, x - x0
    big_bgr[oy:oy + th, ox:ox + tw] = tpl_bgr
    big_alpha[oy:oy + th, ox:ox + tw] = tpl_alpha
    k = min(1.0, 140.0 / float(max(ph, pw)))
    if k < 1.0:
        size = (max(8, int(pw * k)), max(8, int(ph * k)))
        patch = cv2.resize(patch, size, interpolation=cv2.INTER_AREA)
        big_bgr = cv2.resize(big_bgr, size, interpolation=cv2.INTER_AREA)
        big_alpha = cv2.resize(big_alpha, size,
                               interpolation=cv2.INTER_AREA)
    # Fast background for ranking: support-excluded normalised blur
    # (inpainting per grid point is far too slow).
    sup = np.where(big_alpha > 12, 255, 0).astype(np.uint8)
    sup_d = cv2.dilate(sup, np.ones((5, 5), np.uint8), iterations=1)
    wgt = np.where(sup_d > 0, 0.0, 1.0).astype(np.float32)
    sigma = max(6.0, min(patch.shape[:2]) / 3.0)
    num = _big_blur(patch.astype(np.float32) * wgt[:, :, None], sigma)
    den = _big_blur(wgt, sigma)
    bg_fast = np.clip(num / np.maximum(den, 1e-3)[:, :, None],
                      0, 255).astype(np.uint8)
    _am, opacity, _fit, cons, corr, signal, fitc, _cb = \
        _estimate_alpha(patch, big_bgr, big_alpha, light=True,
                        bg_override=bg_fast)
    return fitc + max(0.0, corr) + cons \
        + 0.3 * min(1.0, signal / 30.0)


def _refined_silhouette(a_map: np.ndarray, tpl_alpha: np.ndarray,
                        opacity: float) -> np.ndarray:
    """Exact silhouette: template shape confirmed by estimated alpha."""
    a0 = tpl_alpha.astype(np.float32) / 255.0
    thr = max(0.10, 0.38 * opacity)
    # Allow alpha-confirmed pixels up to 2 px outside the template support
    # (extracted templates can miss a corner over a same-coloured area).
    support = cv2.dilate(np.where(a0 > 0.04, 255, 0).astype(np.uint8),
                         np.ones((5, 5), np.uint8), iterations=1) > 0
    confirmed = (a_map > thr) & support
    # The template silhouette is the ground shape; alpha confirmation only
    # trims anti-aliased fringe pixels the photo does not support. Keep the
    # full core (a0 >= 0.5) so JPEG noise cannot eat letter strokes.
    sil = ((a0 >= 0.5) | confirmed) & support
    sil_u8 = np.where(sil, 255, 0).astype(np.uint8)
    # Drop specks detached from the main silhouette.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(sil_u8, 8)
    if count > 2:
        main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        keep = np.zeros_like(sil_u8)
        for i in range(1, count):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if i == main or area >= max(10, int(0.004 * sil_u8.size)):
                keep[labels == i] = 255
        sil_u8 = keep
    return sil_u8


def _slope_evidence(patch: np.ndarray, tpl_bgr: np.ndarray,
                    tpl_alpha: np.ndarray, bg: np.ndarray) -> dict:
    """Shadow-anchored alpha calibration against a harmonic background.

    For a real instance I = a*L + (1-a)*B, so grey(I) regressed on
    grey(B) over the logo core has slope (1-a) and intercept a*grey(L).
    The harmonic background carries the scene's brightness ramp
    (shadow edge, door vs wall), so the slope stays measurable even
    when the logo is white-on-white and per-pixel alpha is noisy.
    Scene look-alikes fail: their slope is ~1 (no overlay) or the
    residual scatter is large. Also returns the colour alpha-evidence
    bump fraction (share of measurable core pixels deviating toward
    the logo colour)."""
    out = {"slope": 1.0, "intercept": 0.0, "a_slope": 0.0,
           "resid_mad": 99.0, "bg_std": 0.0, "bump_frac": 0.0,
           "a_ev": 0.0, "n_meas": 0, "intercept_err": 99.0}
    a0 = tpl_alpha.astype(np.float32) / 255.0
    core = a0 > 0.85
    if np.count_nonzero(core) < 30:
        core = a0 > 0.5
    if np.count_nonzero(core) < 30:
        return out
    gI = _gray(patch).astype(np.float32)
    gB = _gray(bg).astype(np.float32)
    gL = _gray(tpl_bgr).astype(np.float32)
    x, y = gB[core], gI[core]
    out["bg_std"] = float(np.std(x))
    if out["bg_std"] >= 4.0 and x.size >= 50:
        A = np.vstack([x, np.ones_like(x)]).T
        slope, intercept = np.linalg.lstsq(A, y, rcond=None)[0]
        resid = y - (slope * x + intercept)
        mad = float(np.median(np.abs(resid)))
        inl = np.abs(resid) <= max(6.0, 2.5 * mad)
        if np.count_nonzero(inl) >= 50:
            slope, intercept = np.linalg.lstsq(A[inl], y[inl], rcond=None)[0]
            resid = y[inl] - (slope * x[inl] + intercept)
            mad = float(np.median(np.abs(resid)))
        out["slope"] = float(slope)
        out["intercept"] = float(intercept)
        out["a_slope"] = float(1.0 - slope)
        out["resid_mad"] = mad
        expected = out["a_slope"] * float(np.mean(gL[core]))
        out["intercept_err"] = float(abs(intercept - expected))
    p = patch.astype(np.float32)
    b = bg.astype(np.float32)
    l = tpl_bgr.astype(np.float32)
    diff = l - b
    denom = np.sum(diff * diff, axis=2)
    numer = np.sum((p - b) * diff, axis=2)
    meas = core & (denom > 900.0)
    out["n_meas"] = int(np.count_nonzero(meas))
    if out["n_meas"] >= 50:
        ev = numer[meas] / np.maximum(denom[meas], 1e-6)
        out["bump_frac"] = float(np.mean(ev > 0.08))
        strong = ev[ev > 0.08]
        out["a_ev"] = float(np.median(strong)) if strong.size >= 30 else 0.0
    return out


def _slope_rescue_ok(ev: dict, fit_const: float, shape_corr: float,
                     signal: float, cluster_bad: bool) -> bool:
    """White-on-white verification gates on slope/bump evidence."""
    if cluster_bad or signal < 10.0 or shape_corr < 0.25:
        return False
    if ev["bg_std"] < 8.0 or ev["n_meas"] < 100:
        return False
    if not (0.12 <= ev["a_slope"] <= 0.92):
        return False
    if ev["resid_mad"] > 16.0 or ev["intercept_err"] > 55.0:
        return False
    if ev["bump_frac"] < 0.50:
        return False
    if ev["a_ev"] > 0 and abs(ev["a_ev"] - ev["a_slope"]) > 0.32:
        return False
    return fit_const >= 0.12 or (ev["bump_frac"] >= 0.60
                                 and ev["resid_mad"] <= 12.0)


def _refine_template_mask(bgr: np.ndarray, x: int, y: int,
                          tpl_bgr: np.ndarray, tpl_alpha: np.ndarray,
                          opacity: float):
    """Grow/shrink a template silhouette to measured alpha evidence.

    The template shape alone can miss the real edges (IoU ~0.55 on
    the real house-Z sample). Inside a dilated placement box, pixels
    are kept when the overlay model explains them against a harmonic
    background; silhouette parts where alpha is unmeasurable
    (background nearly the logo colour) stand unless contradicted.
    Returns (mask_crop, ox, oy) in image coordinates, or None."""
    H, W = bgr.shape[:2]
    th, tw = tpl_bgr.shape[:2]
    sil = np.where(tpl_alpha >= 128, 255, 0).astype(np.uint8)
    if np.count_nonzero(sil) < 40:
        return None
    margin = 35
    x0, y0 = max(0, x - margin), max(0, y - margin)
    x1, y1 = min(W, x + tw + margin), min(H, y + th + margin)
    patch = bgr[y0:y1, x0:x1]
    ph, pw = patch.shape[:2]
    sil_full = np.zeros((ph, pw), np.uint8)
    lmap = np.zeros((ph, pw, 3), np.uint8)
    oy, ox = y - y0, x - x0
    sil_full[oy:oy + th, ox:ox + tw] = sil
    lmap[oy:oy + th, ox:ox + tw] = tpl_bgr
    # Extend logo colours across the box (nearest-colour fill) so
    # evidence can be measured just outside the template silhouette.
    outside = np.where(sil_full > 0, 0, 255).astype(np.uint8)
    if np.any(outside):
        lmap = np.where((sil_full > 0)[:, :, None], lmap,
                        cv2.inpaint(lmap, outside, 5, cv2.INPAINT_TELEA))
    zone = cv2.dilate(sil_full, np.ones((71, 71), np.uint8)) > 0
    try:
        from .core import _harmonic_fill
    except Exception:
        return None

    def _ev(bg):
        p = patch.astype(np.float32)
        b = bg.astype(np.float32)
        l = lmap.astype(np.float32)
        diff = l - b
        denom = np.sum(diff * diff, axis=2)
        numer = np.sum((p - b) * diff, axis=2)
        ev = np.where(denom > 900.0, numer / np.maximum(denom, 1e-6), 0.0)
        return ev, denom

    bg1 = _harmonic_fill(patch, np.where(zone, 255, 0).astype(np.uint8))
    ev1, den1 = _ev(bg1)
    core = sil_full > 0
    sel = core & (den1 > 900.0) & (ev1 > 0.08)
    a_est = float(np.median(ev1[sel])) if np.count_nonzero(sel) >= 50 \
        else float(opacity)
    a_est = float(np.clip(a_est, 0.05, 0.92))
    thr = max(0.12, 0.38 * a_est)
    m1 = np.where((ev1 > thr) & zone, 255, 0).astype(np.uint8)
    if np.count_nonzero(m1) < 40:
        return None
    bg2 = _harmonic_fill(patch, cv2.dilate(m1, np.ones((11, 11), np.uint8)))
    ev2, den2 = _ev(bg2)
    sel2 = core & (den2 > 900.0) & (ev2 > 0.08)
    if np.count_nonzero(sel2) >= 50:
        a_est = float(np.clip(np.median(ev2[sel2]), 0.05, 0.92))
        thr = max(0.12, 0.38 * a_est)
    m2 = np.where((ev2 > thr) & zone, 255, 0).astype(np.uint8)
    for _ in range(4):
        grown = cv2.dilate(m2, np.ones((7, 7), np.uint8))
        grown = np.where((grown > 0) & (ev2 > 0.08) & (den2 > 400.0)
                         & zone, 255, 0).astype(np.uint8)
        new_m2 = cv2.bitwise_or(m2, grown)
        if np.count_nonzero(new_m2) == np.count_nonzero(m2):
            break
        m2 = new_m2
    # Unmeasurable completion stays tight: broad completion repaints
    # scene the evidence never accused (precision is what makes the
    # LaMa fill invisible).
    near = cv2.dilate(m2, np.ones((11, 11), np.uint8)) > 0
    unmeas = near & core & (den2 <= 700.0) & (ev2 > -0.02)
    m2 = cv2.bitwise_or(m2, np.where(unmeas, 255, 0).astype(np.uint8))
    core_er = cv2.erode(sil_full, np.ones((7, 7), np.uint8)) > 0
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m2, 8)
    keep = np.zeros_like(m2)
    for i in range(1, n):
        if int(stats[i, cv2.CC_STAT_AREA]) >= 40 \
                and np.any(core_er[lab == i]):
            keep[lab == i] = 255
    if np.count_nonzero(keep) < 40:
        return None
    keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # Fill only small holes: a logo cut-out (the Z) is a real hole
    # and must stay out of the removal mask.
    inv = np.where(keep > 0, 0, 255).astype(np.uint8)
    n2, lab2, stats2, _ = cv2.connectedComponentsWithStats(inv, 8)
    border = set(np.unique(np.concatenate(
        [lab2[0, :], lab2[-1, :], lab2[:, 0], lab2[:, -1]])).tolist())
    for i in range(1, n2):
        if i not in border \
                and int(stats2[i, cv2.CC_STAT_AREA]) < 0.04 * tw * th:
            keep[lab2 == i] = 255
    # Evidence capture: the refinement must explain most of the
    # evidence mass in the box, else it is not trustworthy.
    mass_zone = float(np.sum(np.clip(ev2, 0, 1)[zone & (ev2 > thr)]))
    mass_keep = float(np.sum(np.clip(ev2, 0, 1)[(keep > 0) & (ev2 > thr)]))
    if mass_zone > 0 and mass_keep / mass_zone < 0.70:
        return None
    return keep, x0, y0


def _refine_candidate(bgr: np.ndarray, logo: LogoTemplate,
                      x: int, y: int, scale: float, views_full=None,
                      dft_cache: Optional[dict] = None):
    """Full-resolution local search over scale/position around a candidate."""
    H, W = bgr.shape[:2]
    if views_full is None:
        views_full = _views_of(bgr)
    if dft_cache is None:
        dft_cache = {}
    # Alpha evaluations repeat across centres (the same pool peak is
    # scored by several centre searches); cache them for this candidate.
    _alpha_cache: dict = {}

    def _alpha_cached(x, y, tb, ta):
        key = (int(x), int(y), int(tb.shape[1]), int(tb.shape[0]))
        hit = _alpha_cache.get(key)
        if hit is None:
            hit = _estimate_alpha_at(bgr, x, y, tb, ta, light=True)
            _alpha_cache[key] = hit
        return hit

    # Two-stage scale search: a wide first stage (coarse candidates can
    # sit at a neighbouring scale peak, e.g. a partial match at 0.75x of
    # the true size), then 0.75% steps around the winner. The wide stage
    # runs at half resolution for large templates (it only needs the
    # neighbourhood); the fine stage always runs at full resolution.
    # Correlation alone can drift to a partial match (a subset of letters
    # aligning at the wrong scale), so when the wide stage moves far from
    # the candidate centre, both centres get a fine search and the winner
    # is chosen by correlation + alpha-model evidence together.
    def _search(cx, cy, cscale, steps, half, per_scale=None,
                allow_grid=True):
        """Scale/position search in a window around (cx, cy).

        Collects the top-2 correlation peaks at every scale. In fine
        mode (per_scale None) the distinct peaks plus the centre are
        re-scored at full resolution and the winner is chosen by
        correlation + alpha-model evidence: the real instance is often
        the second peak at its scale, behind a partial match.
        """
        found = None
        centre_cand = None
        scale_peaks = []
        full_maps: dict = {}
        # One fixed window for every scale in this search: the window
        # must cover both the candidate's position error and the
        # top-left shift a scale change causes (a wide logo growing
        # 1.5x shifts its top-left by ~0.25*width), so pad from the
        # largest template dimension on both axes. A fixed window also
        # lets the DFT cache reuse image transforms across scales.
        valid = []
        for ds in steps:
            s = cscale * (1.0 + float(ds))
            tw, th = int(round(logo.width * s)), int(round(logo.height * s))
            if min(tw, th) < 8 or tw > W or th > H:
                continue
            valid.append((float(ds), float(s), tw, th))
        if not valid:
            return None
        tw_max = max(v[2] for v in valid)
        th_max = max(v[3] for v in valid)
        pad = min(200, max(16, int(0.5 * max(tw_max, th_max))))
        wx0, wy0 = max(0, cx - pad), max(0, cy - pad)
        wx1, wy1 = min(W, cx + tw_max + pad), min(H, cy + th_max + pad)
        window = {k: v[wy0:wy1, wx0:wx1] for k, v in views_full.items()}
        factor = 1
        if half:
            window = {k: cv2.resize(v, (max(8, v.shape[1] // 2),
                                        max(8, v.shape[0] // 2)),
                                    interpolation=cv2.INTER_AREA)
                      for k, v in window.items()}
            factor = 2
        for ds, s, tw, th in valid:
            score_map, tpl_bgr, tpl_alpha = _combined_score_map(
                window, logo, s / factor, cache=dft_cache)
            if score_map is None or score_map.size == 0:
                continue
            # Restrict peaks to this scale's own search window (the
            # fixed window is larger for small scales; searching the
            # extra area lets far scene peaks crowd out the instance).
            pad_s = min(200, max(16, int(0.5 * max(tw, th))))
            ax0 = max(0, cx - pad_s) - wx0
            ay0 = max(0, cy - pad_s) - wy0
            ax1 = min(W, cx + tw + pad_s) - tw - wx0
            ay1 = min(H, cy + th + pad_s) - th - wy0
            work = np.full(score_map.shape, -1.0, np.float32)
            vx0, vy0 = max(0, ax0 // factor), max(0, ay0 // factor)
            vx1 = min(score_map.shape[1], ax1 // factor + 1)
            vy1 = min(score_map.shape[0], ay1 // factor + 1)
            if vx1 > vx0 and vy1 > vy0:
                work[vy0:vy1, vx0:vx1] = score_map[vy0:vy1, vx0:vx1]
            score_map = work
            if factor == 1:
                full_maps[s] = (score_map, tpl_bgr, tpl_alpha, wx0, wy0)
            work = score_map.copy()
            for _ in range(4):
                _mn, mx, _mnl, mxl = cv2.minMaxLoc(work)
                if mx < 0.03:
                    break
                px, py = wx0 + int(mxl[0]) * factor, \
                    wy0 + int(mxl[1]) * factor
                cand = (float(mx), px, py, float(s))
                if per_scale is not None:
                    per_scale.append(cand)
                scale_peaks.append(cand)
                if found is None or mx > found[0]:
                    found = cand
                work[max(0, mxl[1] - th // (3 * factor)):
                     mxl[1] + th // (3 * factor) + 1,
                     max(0, mxl[0] - tw // (3 * factor)):
                     mxl[0] + tw // (3 * factor) + 1] = -1.0
            if abs(float(ds)) < 1e-9:
                iy, ix = (cy - wy0) // factor, (cx - wx0) // factor
                if 0 <= iy < score_map.shape[0] \
                        and 0 <= ix < score_map.shape[1]:
                    centre_cand = (float(score_map[iy, ix]), int(cx),
                                   int(cy), float(s))
        if found is None:
            return None
        if per_scale is not None:
            tb, ta = _scaled_template(logo, found[3])
            return (found[0], found[1], found[2], found[3], tb, ta)
        # Fine mode: distinct peaks + centre, re-scored at full
        # resolution, alpha evidence decides.
        pool = [found]
        if centre_cand is not None:
            pool.append(centre_cand)
        # Brightening-map peaks at the centre scale: faint instances on
        # busy scenes can miss every correlation peak list while the
        # brightening matched filter still peaks on them.
        tw, th = int(round(logo.width * cscale)), \
            int(round(logo.height * cscale))
        if 8 <= tw <= W and 8 <= th <= H:
            pad = min(200, max(16, int(0.5 * max(tw, th))))
            wx0, wy0 = max(0, cx - pad), max(0, cy - pad)
            wx1, wy1 = min(W, cx + tw + pad), min(H, cy + th + pad)
            tb, ta = _scaled_template(logo, cscale)
            a0 = ta.astype(np.float32) / 255.0
            sigma = max(8.0, min(tw, th) / 2.0)
            bscore = None
            used = 0
            for c in range(3):
                t = a0 * (tb[:, :, c].astype(np.float32) - 128.0)
                if float(np.std(t)) < 1.0:
                    continue
                pc = bgr[wy0:wy1, wx0:wx1, c].astype(np.float32)
                dmap = pc - _big_blur(pc, sigma)
                m = cv2.matchTemplate(dmap, t, cv2.TM_CCOEFF_NORMED)
                m = np.where(np.isfinite(m), m, -1.0)
                bscore = m if bscore is None else bscore + m
                used += 1
            if bscore is not None and used:
                work = (bscore / float(used)).copy()
                for _ in range(3):
                    _mn, mx, _mnl, mxl = cv2.minMaxLoc(work)
                    if mx < 0.15:
                        break
                    pool.append((float(mx), wx0 + int(mxl[0]),
                                 wy0 + int(mxl[1]), float(cscale)))
                    work[max(0, mxl[1] - th // 3):mxl[1] + th // 3 + 1,
                         max(0, mxl[0] - tw // 3):mxl[0] + tw // 3 + 1] = -1.0
        # Every distinct peak position gets an alpha evaluation: the
        # real instance can rank below many scene peaks on correlation
        # alone, so a score-ranked shortlist would exclude it. Take the
        # best peak of every scale first (scale diversity), then fill
        # by score (the true instance is often the second or third peak
        # at its exact scale, behind a partial match).
        by_scale: dict = {}
        for r in scale_peaks:
            by_scale.setdefault(round(r[3], 3), []).append(r)
        ordered_peaks = []
        for _s, group in by_scale.items():
            ordered_peaks.append(
                max(group, key=lambda c: c[0]))
        ordered_peaks.extend(
            r for r in sorted(scale_peaks, key=lambda c: c[0],
                              reverse=True) if r not in ordered_peaks)
        for r in ordered_peaks:
            if len(pool) >= 32:
                break
            # Near-duplicate suppression only: a partial match can sit
            # ~15px from the true instance and must not crowd it out.
            if all(abs(r[1] - q[1]) > 10 or abs(r[2] - q[2]) > 10
                   or max(r[3], q[3]) / min(r[3], q[3]) > 1.05
                   for q in pool):
                pool.append(r)
        score_cache: dict = {}

        def _full_score(r):
            s = r[3]
            if s in full_maps:
                sm, tb, ta, wx0, wy0 = full_maps[s]
                if sm is not None and 0 <= r[2] - wy0 < sm.shape[0] \
                        and 0 <= r[1] - wx0 < sm.shape[1]:
                    return float(sm[r[2] - wy0, r[1] - wx0]), tb, ta
                return r[0], tb, ta
            # Exact masked correlation at this one position (a full
            # score map per pool scale is far more expensive).
            tb, ta = _scaled_template(logo, s)
            th, tw = tb.shape[:2]
            if r[1] < 0 or r[2] < 0 or r[1] + tw > W or r[2] + th > H:
                return r[0], tb, ta
            t_views, masks = _template_views(tb, ta)
            parts, weights = [], []
            for name, weight in _VIEW_WEIGHTS.items():
                t_view = t_views[name]
                m = masks[name] > 0
                if float(np.std(t_view[m])) < 4.0:
                    continue
                patch = views_full[name][r[2]:r[2] + th, r[1]:r[1] + tw]
                pv, tv = patch[m].astype(np.float64), \
                    t_view[m].astype(np.float64)
                pv = pv - pv.mean()
                tv = tv - tv.mean()
                denom = float(np.sqrt(np.sum(pv * pv) * np.sum(tv * tv)))
                if denom <= 1e-9:
                    continue
                parts.append(float(np.sum(pv * tv) / denom))
                weights.append(weight)
            if not parts:
                return r[0], tb, ta
            total = sum(weights)
            return float(sum(p * w for p, w in zip(parts, weights))
                         / total), tb, ta

        obj_cache: dict = {}

        def _obj(r):
            key = (r[1], r[2], round(r[3], 3))
            if key in obj_cache:
                return obj_cache[key]
            fscore, tb, ta = _full_score(r)
            _am, _op, _fit, cons, corr, _sig, fitc, _cb = \
                _alpha_cached(r[1], r[2], tb, ta)
            # Alpha evidence dominates: correlation score favours
            # partial alignments (house bottom over facade windows)
            # over faint true instances.
            val = 2.0 * fitc + max(0.0, corr) + 0.5 * cons \
                + 0.2 * fscore
            obj_cache[key] = val
            return val

        best = max(pool, key=_obj)
        if allow_grid and cscale >= 0.28 and _obj(best) < 1.0:
            # Nothing convincing yet: the instance may not appear in
            # any correlation peak list (faint logo, busy scene). Use
            # an alpha-model score map (least-squares opacity/fit via
            # matchTemplate sums against a blurred background estimate)
            # to seed candidates, polish them on the true alpha
            # objective, and compare on alpha evidence alone.
            def _alpha_obj(r):
                tb_a, ta_a = _scaled_template(logo, r[3])
                _a, _op, _f, cons_a, corr_a, sig_a, fc_a, _cb = \
                    _alpha_cached(r[1], r[2], tb_a, ta_a)
                return 2.0 * fc_a + max(0.0, corr_a) + 0.5 * cons_a \
                    + 0.3 * min(1.0, sig_a / 30.0)
            tw, th = int(round(logo.width * cscale)), \
                int(round(logo.height * cscale))
            if 8 <= tw <= W and 8 <= th <= H:
                pad = min(200, max(16, int(0.5 * max(tw, th))))
                wx0, wy0 = max(0, cx - pad), max(0, cy - pad)
                wx1, wy1 = min(W, cx + tw + pad), min(H, cy + th + pad)
                win = bgr[wy0:wy1, wx0:wx1]
                # Seeds only need rough positions (polish follows), so
                # run the alpha map at half resolution for big logos.
                af = 2 if min(tw, th) > 200 else 1
                if af == 2:
                    win_s = cv2.resize(
                        win, (win.shape[1] // 2, win.shape[0] // 2),
                        interpolation=cv2.INTER_AREA)
                else:
                    win_s = win
                seeds = []
                for gs in (cscale * 0.94, cscale, cscale * 1.06):
                    amap = _alpha_score_map(win_s, logo, gs / af)
                    if amap is None:
                        continue
                    gtw, gth = int(round(logo.width * gs / af)), \
                        int(round(logo.height * gs / af))
                    work = amap.copy()
                    for _ in range(3):
                        _mn, mx, _mnl, mxl = cv2.minMaxLoc(work)
                        if mx < 0.02:
                            break
                        seeds.append((float(mx), wx0 + int(mxl[0]) * af,
                                      wy0 + int(mxl[1]) * af, float(gs)))
                        work[max(0, mxl[1] - gth // 3):mxl[1] + gth // 3 + 1,
                             max(0, mxl[0] - gtw // 3):mxl[0] + gtw // 3 + 1] \
                            = -1.0
                best_alpha = _alpha_obj(best)
                for _ms, sx, sy, gs in sorted(seeds, reverse=True)[:2]:
                    local = []
                    step = max(10, tw // 14)
                    for ps in (gs * 0.96, gs * 0.98, gs, gs * 1.02,
                               gs * 1.04):
                        tb_p, ta_p = _scaled_template(logo, ps)
                        th_p, tw_p = tb_p.shape[:2]
                        for py in range(sy - int(step * 1.5), sy + int(step * 1.5) + 1, 10):
                            for px in range(sx - int(step * 1.5), sx + int(step * 1.5) + 1, 10):
                                if px < 0 or py < 0 or px + tw_p > W \
                                        or py + th_p > H:
                                    continue
                                local.append(
                                    (_quick_alpha_obj(bgr, px, py,
                                                      tb_p, ta_p),
                                     px, py, float(ps)))
                    local.sort(reverse=True)
                    for _qo, px, py, ps in local[:3]:
                        cand = (0.0, px, py, ps)
                        if _alpha_obj(cand) > best_alpha:
                            best = cand
                            best_alpha = _alpha_obj(cand)
        fscore, tb, ta = _full_score(best)
        return (fscore, best[1], best[2], best[3], tb, ta)

    wide = np.exp(np.linspace(np.log(0.62), np.log(1.68), 12)) - 1.0
    fine = np.arange(-0.09, 0.0901, 0.018)
    # Half-resolution search only for large templates: thin-stroke
    # logos (wordmarks) lose their correlation peaks when downscaled.
    half = min(logo.width, logo.height) * float(scale) > 220
    per_scale: list = []
    stage1 = _search(x, y, float(scale), wide, half, per_scale=per_scale)
    if stage1 is None:
        return None
    centres = [(stage1[1], stage1[2], stage1[3])]
    moved = abs(stage1[1] - x) > 0.3 * logo.width * scale \
        or abs(stage1[2] - y) > 0.3 * logo.height * scale \
        or max(stage1[3], scale) / max(1e-6, min(stage1[3], scale)) > 1.12
    if moved:
        centres.append((x, y, float(scale)))
    # A partial match (subset of letters aligning) can outscore the true
    # full-size instance on correlation alone. Keep the best centre from
    # a clearly different scale band in each direction as well; the
    # alpha objective below decides between them.
    ordered = sorted(per_scale, key=lambda c: c[0], reverse=True)
    for cand in ordered:
        if cand[3] > 1.15 * stage1[3] and all(
                max(cand[3], c[2]) / min(cand[3], c[2]) > 1.1
                for c in centres):
            centres.append((cand[1], cand[2], cand[3]))
            break
    for cand in ordered:
        if cand[3] < stage1[3] / 1.15 and all(
                max(cand[3], c[2]) / min(cand[3], c[2]) > 1.1
                for c in centres):
            centres.append((cand[1], cand[2], cand[3]))
            break
    # Near-original scale-band centre: NMS in the coarse search can keep
    # a peak ~12% off the true scale (a neighbouring-scale peak scores
    # higher), and the fine search only spans +-9% around each centre.
    # The wide stage's per-scale peaks near the original candidate
    # centre include the true scale; add the best such peak whose scale
    # sits outside the band the existing centres already cover.
    ocx, ocy = x + logo.width * scale / 2.0, y + logo.height * scale / 2.0
    hi_s = max(c[2] for c in centres)
    lo_s = min(c[2] for c in centres)

    def _near_original(cand):
        ccx = cand[1] + logo.width * cand[3] / 2.0
        ccy = cand[2] + logo.height * cand[3] / 2.0
        return abs(ccx - ocx) <= 0.30 * logo.width * scale \
            and abs(ccy - ocy) <= 0.50 * logo.height * scale

    # Closest uncovered scale band first: a far-band peak can share the
    # candidate centre (a larger template shifted left) while its fine
    # range still misses the true scale.
    above = [c for c in ordered
             if c[3] > 1.05 * hi_s and _near_original(c)]
    if above:
        s_min = min(c[3] for c in above)
        cand = max((c for c in above if c[3] <= 1.03 * s_min),
                   key=lambda c: c[0])
        centres.append((cand[1], cand[2], cand[3]))
        above2 = [c for c in above if c[3] > 1.08 * s_min]
        if above2:
            s2 = min(c[3] for c in above2)
            cand = max((c for c in above2 if c[3] <= 1.03 * s2),
                       key=lambda c: c[0])
            centres.append((cand[1], cand[2], cand[3]))
    below = [c for c in ordered
             if c[3] < lo_s / 1.05 and _near_original(c)]
    if below:
        s_max = max(c[3] for c in below)
        cand = max((c for c in below if c[3] >= s_max / 1.03),
                   key=lambda c: c[0])
        centres.append((cand[1], cand[2], cand[3]))
    results = []
    for ci, (cx, cy, cscale) in enumerate(centres):
        r = _search(cx, cy, cscale, fine, half, allow_grid=ci < 4)
        if r is not None:
            results.append(r)
            # A centre result that already meets the verification
            # evidence bar is the instance; remaining centres would
            # only re-find it. (Full verification, including the
            # colour-cluster check, still runs in find_logo.)
            _am, op_r, fit_r, cons_r, corr_r, sig_r, fc_r, _cb = \
                _alpha_cached(r[1], r[2], r[4], r[5])
            if fit_r >= 0.45 and fc_r >= 0.22 and cons_r >= 0.60 \
                    and sig_r >= 12.0 and corr_r >= 0.18 \
                    and op_r >= _MIN_INSTANCE_ALPHA:
                break
    if not results:
        return None
    if len(results) == 1:
        return results[0]

    def _objective(r):
        _am, _op, _fit, cons, corr, _sig, fitc, _cb = \
            _alpha_cached(r[1], r[2], r[4], r[5])
        return 2.0 * fitc + max(0.0, corr) + 0.5 * cons + 0.2 * r[0]

    return max(results, key=_objective)


def _rescue_eval(bgr: np.ndarray, x: int, y: int,
                 tpl_bgr: np.ndarray, tpl_alpha: np.ndarray):
    """One white-on-white rescue evaluation at a placement.

    Returns (ok, objective, a_map, opacity, fit, consistency,
    shape_corr, signal, fit_const, cluster_bad). The objective ranks
    placements by slope/bump evidence so the micro-search can move
    to the placement the evidence actually supports."""
    H, W = bgr.shape[:2]
    th, tw = tpl_bgr.shape[:2]
    if x < 0 or y < 0 or x + tw > W or y + th > H:
        return None
    a_map, opacity, fit, consistency, shape_corr, signal, fit_const, \
        cluster_bad = _estimate_alpha_at(bgr, x, y, tpl_bgr, tpl_alpha)
    pad = max(10, min(tw, th) // 3)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + tw + pad), min(H, y + th + pad)
    patch = bgr[y0:y1, x0:x1]
    ph, pw = patch.shape[:2]
    big_bgr = np.zeros((ph, pw, 3), np.uint8)
    big_alpha = np.zeros((ph, pw), np.uint8)
    oy, ox = y - y0, x - x0
    big_bgr[oy:oy + th, ox:ox + tw] = tpl_bgr
    big_alpha[oy:oy + th, ox:ox + tw] = tpl_alpha
    support = np.where(big_alpha > 12, 255, 0).astype(np.uint8)
    support_d = cv2.dilate(support, np.ones((5, 5), np.uint8), iterations=1)
    bg = _background_estimate(patch, support_d)
    ev = _slope_evidence(patch, big_bgr, big_alpha, bg)
    ok = _slope_rescue_ok(ev, fit_const, shape_corr, signal, cluster_bad)
    obj = 2.0 * fit_const + ev["bump_frac"] + max(0.0, shape_corr) \
        - ev["resid_mad"] / 50.0
    # Opacity from the slope calibration is far closer to the true
    # blend than the diluted least-squares estimate on white-on-white.
    opacity_use = float(np.clip(ev["a_slope"], 0.0, 1.0)) if ok else opacity
    return (ok, obj, a_map, opacity_use, fit, consistency,
            shape_corr, signal, fit_const, cluster_bad)


def find_logo(image: ImageLike, logo: Union[LogoTemplate, ImageLike],
              max_instances: int = _MAX_INSTANCES) -> LogoResult:
    """Find every instance of ``logo`` in ``image``.

    Returns a :class:`LogoResult` with the exact silhouette mask, a 2 px
    dilated removal mask, overall confidence, and per-instance locations.
    ``found`` is False (empty masks) when no instance verifies -- the logo
    being absent never produces a false mask.
    """
    _t_find0 = _time.time()
    bgr = _to_bgr(image)
    tpl = load_logo(logo)
    H, W = bgr.shape[:2]
    empty = np.zeros((H, W), np.uint8)

    # --- coarse search on a possibly downscaled copy ----------------------
    k = min(1.0, _SEARCH_MAX_DIM / float(max(H, W)))
    if k < 1.0:
        small = cv2.resize(bgr, (int(round(W * k)), int(round(H * k))),
                           interpolation=cv2.INTER_AREA)
    else:
        small = bgr
    # Coarse views are blurred to match the blurred template views: thin
    # strokes then correlate across a few percent of scale error.
    views = _views_of(small, blur_sigma=2.0)
    dft_cache: dict = {}

    def _candidates(peaks_per_scale: int, floor: float, cap: int):
        """Coarse peaks -> NMS -> alpha-ranked candidate list."""
        candidates = []  # (score, x, y, scale, tw, th) in small coords
        for scale in _candidate_scales(tpl, small.shape[1],
                                       small.shape[0]):
            score_map, tpl_bgr, _ta = _combined_score_map(
                views, tpl, scale, coarse=True, cache=dft_cache)
            if score_map is None or score_map.size == 0:
                continue
            th, tw = tpl_bgr.shape[:2]
            work = score_map.copy()
            for _ in range(peaks_per_scale):
                _mn, mx, _mnl, mxl = cv2.minMaxLoc(work)
                if mx < floor:
                    break
                candidates.append((float(mx), int(mxl[0]), int(mxl[1]),
                                   float(scale), tw, th))
                x0 = max(0, mxl[0] - tw // 3); y0 = max(0, mxl[1] - th // 3)
                x1 = min(work.shape[1], mxl[0] + tw // 3 + 1)
                y1 = min(work.shape[0], mxl[1] + th // 3 + 1)
                work[y0:y1, x0:x1] = -1.0
        # Brightening matched-filter seeds: a semi-transparent logo
        # shifts every channel toward the logo colour, so the
        # high-pass photo correlates with a0*(logo-128) even where the
        # masked correlation peaks are scene look-alikes (a white house
        # logo at alpha 0.2 over a windowed facade).
        for scale in _candidate_scales(tpl, small.shape[1],
                                       small.shape[0]):
            tpl_bgr, tpl_alpha = _scaled_template(tpl, scale)
            th, tw = tpl_bgr.shape[:2]
            if tw > small.shape[1] or th > small.shape[0]:
                continue
            a0 = tpl_alpha.astype(np.float32) / 255.0
            sigma = max(8.0, min(tw, th) / 2.0)
            score_map = None
            used = 0
            for c in range(3):
                t = a0 * (tpl_bgr[:, :, c].astype(np.float32) - 128.0)
                if float(np.std(t)) < 1.0:
                    continue
                pc = small[:, :, c].astype(np.float32)
                dmap = pc - _big_blur(pc, sigma)
                m = cv2.matchTemplate(dmap, t, cv2.TM_CCOEFF_NORMED)
                m = np.where(np.isfinite(m), m, -1.0)
                score_map = m if score_map is None else score_map + m
                used += 1
            if score_map is None or used == 0:
                continue
            score_map = score_map / float(used)
            work = score_map.copy()
            for _ in range(3):
                _mn, mx, _mnl, mxl = cv2.minMaxLoc(work)
                if mx < 0.18:
                    break
                candidates.append((float(mx), int(mxl[0]), int(mxl[1]),
                                   float(scale), tw, th))
                work[max(0, mxl[1] - th // 3):mxl[1] + th // 3 + 1,
                     max(0, mxl[0] - tw // 3):mxl[0] + tw // 3 + 1] = -1.0
        # Evidence-component seeds: correlation peaks miss large
        # white-on-white instances whose template aspect differs a
        # few percent from the instance (vertical misalignment kills
        # the match). The overlay evidence itself -- pixels deviating
        # toward the template's mean colour against a wide-blur
        # background -- forms a component at the true instance;
        # its bounding box seeds a candidate the refinement and the
        # anisotropic rescue can then verify.
        evidence_keys = set()
        try:
            core_tpl = tpl.alpha >= 128
            if np.count_nonzero(core_tpl) >= 40:
                lbar = tpl.bgr[core_tpl].astype(np.float32).mean(axis=0)
                bg_blur = _big_blur(small, max(12.0, min(small.shape[:2]) / 8.0)).astype(np.float32)
                p_small = small.astype(np.float32)
                diff = lbar[None, None, :] - bg_blur
                denom = np.sum(diff * diff, axis=2)
                numer = np.sum((p_small - bg_blur) * diff, axis=2)
                ev = np.where(denom > 900.0, numer / np.maximum(denom, 1e-6), 0.0)
                ev_mask = np.where(ev > 0.12, 255, 0).astype(np.uint8)
                ev_mask = cv2.morphologyEx(ev_mask, cv2.MORPH_OPEN,
                                           np.ones((3, 3), np.uint8))
                n_c, _lab, stats_c, _ = cv2.connectedComponentsWithStats(ev_mask, 8)
                min_area = max(200, int(0.0015 * small.shape[0] * small.shape[1]))
                for ci in range(1, n_c):
                    area_c = int(stats_c[ci, cv2.CC_STAT_AREA])
                    if area_c < min_area:
                        continue
                    bx, by = int(stats_c[ci, 0]), int(stats_c[ci, 1])
                    bw, bh = int(stats_c[ci, 2]), int(stats_c[ci, 3])
                    if bw < 0.05 * small.shape[1] or bh < 10:
                        continue
                    # Evidence boxes understate the silhouette (faint
                    # edges drop out); expand before seeding.
                    ex, ey = int(0.12 * bw), int(0.12 * bh)
                    bx, by = max(0, bx - ex), max(0, by - ey)
                    bw, bh = bw + 2 * ex, bh + 2 * ey
                    scale_c = bw / float(max(1, tpl.width))
                    tw_c, th_c = int(round(tpl.width * scale_c)), int(round(tpl.height * scale_c))
                    if tw_c > small.shape[1] or th_c > small.shape[0]:
                        continue
                    mean_ev = float(np.mean(ev[_lab == ci]))
                    score_c = 0.55 + 0.4 * min(1.0, mean_ev)
                    candidates.append((score_c, bx, by, float(scale_c), tw_c, th_c))
                    evidence_keys.add((bx, by, round(float(scale_c), 3)))
        except Exception:
            pass
        # NMS across scales, best first.
        candidates.sort(key=lambda c: c[0], reverse=True)
        kept = []
        for cand in candidates:
            box = (cand[1], cand[2], cand[4], cand[5])
            cx, cy = cand[1] + cand[4] / 2.0, cand[2] + cand[5] / 2.0
            duplicate = False
            for c in kept:
                # Suppression only between similar scales: a small
                # spurious match inside the real logo must not suppress
                # the true full-size candidate.
                scale_ratio = max(cand[3], c[3]) \
                    / max(1e-6, min(cand[3], c[3]))
                if scale_ratio >= 1.35:
                    continue
                # Loose suppression: a partial match offset from the
                # true instance can overlap its box by ~0.25 IoU;
                # same-instance duplicates overlap far more.
                if _box_iou(box, (c[1], c[2], c[4], c[5])) > 0.45:
                    duplicate = True
                    break
                ccx, ccy = c[1] + c[4] / 2.0, c[2] + c[5] / 2.0
                if abs(cx - ccx) < 0.30 * max(cand[4], c[4]) and \
                        abs(cy - ccy) < 0.30 * max(cand[5], c[5]):
                    duplicate = True
                    break
            if duplicate:
                continue
            kept.append(cand)
            if len(kept) >= cap:
                break
        # Quick alpha-fit ranking: coarse correlation alone ranks small
        # spurious matches (window frames, roof lines) above the real
        # logo; a cheap alpha-model check separates real instances
        # before the expensive refinement.
        ranked = []
        for cand in kept:
            _score, sx, sy, sscale, _tw, _th = cand
            # Rank on the coarse (downscaled) image: alpha metrics there
            # are close enough for ranking and much cheaper.
            tpl_bgr_q, tpl_alpha_q = _scaled_template(tpl, sscale)
            th_q, tw_q = tpl_bgr_q.shape[:2]
            if sx < 0 or sy < 0 or sx + tw_q > small.shape[1] \
                    or sy + th_q > small.shape[0]:
                continue
            _am, opacity_q, fit_q, _cons_q, corr_q, signal_q, fitc_q, \
                _cb_q = _estimate_alpha_at(small, sx, sy, tpl_bgr_q,
                                           tpl_alpha_q, light=True)
            # Fit/correlation terms are scaled by signal strength: a
            # tiny template on a smooth patch fits per-pixel alpha
            # freedom almost perfectly while barely deviating from its
            # background, and must not outrank a real faint instance.
            sig_factor = min(1.0, signal_q / 18.0)
            qscore = 0.25 * _score \
                + sig_factor * (0.20 * fit_q + 0.15 * fitc_q
                                + 0.15 * max(0.0, corr_q)) \
                + 0.15 * min(1.0, signal_q / 25.0) \
                + 0.10 * min(1.0, opacity_q / 0.3)
            # Evidence-component seeds carry direct overlay evidence
            # at large scale; rank them ahead of small look-alikes
            # whose alpha fits are spuriously perfect.
            if (sx, sy, round(float(sscale), 3)) in evidence_keys:
                qscore += 0.18
            ranked.append((qscore, cand))
        ranked.sort(key=lambda r: r[0], reverse=True)
        return ranked

    # --- refine + verify candidates at full resolution --------------------
    mask = np.zeros((H, W), np.uint8)
    locations: list[LogoLocation] = []
    silhouettes: list[np.ndarray] = []
    views_full = _views_of(bgr)
    refined_keys = set()

    refined_centres: list = []
    polish_budget = [3]

    def _try(ranked, limit):
        # Refine in qscore order, but guarantee scale diversity: small
        # look-alike candidates (window tops matching a house roofline)
        # can fill the whole budget while the real large instance sits
        # further down the ranking. The best candidate of each scale
        # band goes first.
        def _band(cand):
            fs = cand[3] / k
            return 0 if fs < 0.2 else 1 if fs < 0.35 else \
                2 if fs < 0.55 else 3 if fs < 0.85 else 4
        order = []
        seen_bands = set()
        for item in ranked:
            b = _band(item[1])
            if b not in seen_bands:
                seen_bands.add(b)
                order.append(item)
        order.extend(item for item in ranked if item not in order)
        tried = 0
        small_tried = 0
        idx = 0
        while idx < len(order):
            if tried >= limit or len(locations) >= max_instances:
                break
            # Time budget (Track M): a verified instance plus 25s
            # of further refinement, or 55s total on this VM, is
            # the cap; giant false candidates' polish/rescue grids
            # otherwise crawl for minutes after the logo is found.
            _elapsed = _time.time() - _t_find0
            if _elapsed > 55.0 or (locations and _elapsed > 25.0):
                break
            qscore, cand = order[idx]
            _score, sx, sy, sscale, _tw, _th = cand
            if small_tried >= 3 and sscale / k < 0.35:
                later = next((j for j in range(idx + 1, len(order))
                              if order[j][1][3] / k >= 0.35), None)
                if later is not None:
                    order.insert(idx, order.pop(later))
                    continue
            idx += 1
            # Once an instance is verified, weak remaining candidates
            # are not worth a full refinement -- unless a large-scale
            # candidate is still unrefined: small verified look-alikes
            # must not starve the true large instance (the real
            # house-Z candidate sat behind four small false accepts).
            remaining_large = any(
                order[j][1][3] / k >= 0.55 and order[j][0] >= 0.22
                for j in range(max(0, idx - 1), len(order)))
            if locations and qscore < 0.35 and not remaining_large:
                break
            if locations and locations[-1].score >= 0.55 \
                    and qscore < 0.42 and not remaining_large:
                break
            if locations and max(l.score for l in locations) >= 0.75 \
                    and qscore < 0.70 and not any(
                        order[j][1][3] / k >= 0.55 and order[j][0] >= 0.70
                        for j in range(max(0, idx - 1), len(order))):
                break
            key = (sx // 4, sy // 4, round(sscale, 2))
            if key in refined_keys:
                continue
            # Neighbouring candidates refine to the same place; skip
            # near-duplicates of centres already refined.
            fx, fy = sx / k, sy / k
            if any(abs(fx - rx) < 0.5 * tpl.width * sscale / k
                   and abs(fy - ry) < 0.5 * tpl.height * sscale / k
                   and max(sscale, rs) / min(sscale, rs) < 1.2
                   for rx, ry, rs in refined_centres):
                continue
            refined_keys.add(key)
            refined_centres.append((fx, fy, sscale))
            if os.environ.get("WM_TPL_DEBUG"):
                print(f"[tpl] refine#{tried} q={qscore:.3f} small=({sx},{sy},{sscale:.3f}) t={_time.time()-_t_find0:.1f}", flush=True)
            tried += 1
            if sscale / k < 0.35:
                small_tried += 1
            _refine_and_verify(sx, sy, sscale)

    def _refine_and_verify(sx, sy, sscale):
        fx, fy = int(round(sx / k)), int(round(sy / k))
        fscale = sscale / k
        refined = _refine_candidate(bgr, tpl, fx, fy, fscale,
                                    views_full=views_full,
                                    dft_cache=dft_cache)
        if refined is None:
            return
        score, x, y, scale, tpl_bgr, tpl_alpha = refined
        if os.environ.get("WM_TPL_DEBUG"):
            print(f"[tpl] cand small=({sx},{sy},{sscale:.3f}) full=({fx},{fy},{fscale:.3f}) "
                  f"refined=({x},{y},{scale:.3f}) score={score:.3f}", flush=True)
        th, tw = tpl_bgr.shape[:2]
        if x < 0 or y < 0 or x + tw > W or y + th > H:
            return
        if any(_box_iou((x, y, tw, th), (l.x, l.y, l.w, l.h)) > 0.35
               for l in locations):
            return
        a_map, opacity, fit, consistency, shape_corr, signal, fit_const, \
            cluster_bad = _estimate_alpha_at(bgr, x, y, tpl_bgr, tpl_alpha)
        if os.environ.get("WM_TPL_DEBUG"):
            print(f"[tpl]   alpha op={opacity:.3f} fit={fit:.3f} cons={consistency:.3f} "
                  f"corr={shape_corr:.3f} sig={signal:.1f} fitc={fit_const:.3f} cb={cluster_bad}",
                  flush=True)
        # Verification: matching score + a real alpha signal + model fit.
        # White-on-white logos correlate weakly but fit the alpha model
        # consistently, so consistency can carry a moderate score.
        conf = float(np.clip(0.30 * score + 0.30 * fit
                             + 0.40 * consistency, 0.0, 1.0))
        # Alpha-model evidence carries faint/textured instances whose
        # correlation score is modest. The constant-opacity fit and the
        # signal strength block scene look-alikes (a bright window can
        # fit a white house template with per-pixel alpha freedom, but
        # not with one opacity, and barely deviates from its background).
        verified = signal >= 12.0 and consistency >= 0.60 \
            and not cluster_bad and (
                (fit >= 0.45 and fit_const >= 0.22 and (
                    (score >= _FOUND_SCORE and shape_corr >= 0.28) or
                    (score >= 0.12 and shape_corr >= 0.18) or
                    (score >= 0.05 and fit_const >= 0.30
                     and signal >= 25.0 and shape_corr >= 0.20) or
                    (score >= 0.02 and fit_const >= 0.22
                     and signal >= 30.0 and shape_corr >= 0.18
                     and consistency >= 0.75))) or
                # Very high template score over a busy scene (logo
                # over windows/wall): alpha fit is diluted by scene
                # structure, but score+signal+consistency together
                # are decisive (centre case score 0.85, fit 0.42).
                (score >= 0.75 and fit >= 0.35 and fit_const >= 0.15
                 and signal >= 25.0 and consistency >= 0.65))
        if not verified and fit_const >= 0.08 and signal >= 25.0 \
                and polish_budget[0] > 0 \
                and tw * th <= 0.25 * W * H \
                and _time.time() - _t_find0 < 25.0 \
                and opacity >= 0.10 and not cluster_bad:
            # Near miss: verification metrics are position-sensitive, so
            # polish position/scale on the alpha objective itself over
            # a small grid before giving up on this candidate.
            polish_budget[0] -= 1
            # Two-stage full-alpha grid: downscaled alpha ranking
            # misranks faint instances (template detail is lost), so
            # rank on the true objective directly.
            best_pol = None

            def _pol_eval(px, py, ps):
                nonlocal best_pol
                tb_p, ta_p = _scaled_template(tpl, ps)
                th_p, tw_p = tb_p.shape[:2]
                if px < 0 or py < 0 or px + tw_p > W or py + th_p > H:
                    return
                _a, op_p, fit_p, cons_p, corr_p, sig_p, fc_p, cb_p = \
                    _estimate_alpha_at(bgr, px, py, tb_p, ta_p)
                obj_p = 2.0 * fc_p + max(0.0, corr_p) + 0.5 * cons_p
                if best_pol is None or obj_p > best_pol[0]:
                    best_pol = (obj_p, px, py, ps, tb_p, ta_p,
                                op_p, fit_p, cons_p, corr_p,
                                sig_p, fc_p, cb_p)

            for ps in (scale * 0.94, scale, scale * 1.06):
                for py in range(y - 20, y + 21, 6):
                    for px in range(x - 20, x + 21, 6):
                        _pol_eval(px, py, ps)
            if best_pol is not None:
                _o, bx, by, bs = best_pol[0], best_pol[1], best_pol[2], \
                    best_pol[3]
                for ps in (bs * 0.97, bs, bs * 1.03):
                    for py in range(by - 6, by + 7, 2):
                        for px in range(bx - 6, bx + 7, 2):
                            _pol_eval(px, py, ps)
            if best_pol is not None:
                (_o, x, y, scale, tpl_bgr, tpl_alpha, opacity, fit,
                 consistency, shape_corr, signal, fit_const,
                 cluster_bad) = best_pol
                th, tw = tpl_bgr.shape[:2]
                wx0, wy0 = max(0, x - 20), max(0, y - 20)
                sm, _tb2, _ta2 = _combined_score_map(
                    {k: v[wy0:y + th + 20, wx0:x + tw + 20]
                     for k, v in views_full.items()}, tpl, scale,
                    cache=dft_cache)
                if sm is not None and sm.size \
                        and 0 <= y - wy0 < sm.shape[0] \
                        and 0 <= x - wx0 < sm.shape[1]:
                    score = float(sm[y - wy0, x - wx0])
                a_map, opacity, fit, consistency, shape_corr, signal, \
                    fit_const, cluster_bad = _estimate_alpha_at(
                        bgr, x, y, tpl_bgr, tpl_alpha)
                conf = float(np.clip(0.30 * score + 0.30 * fit
                                     + 0.40 * consistency, 0.0, 1.0))
                verified = signal >= 12.0 and fit >= 0.45 \
                    and fit_const >= 0.22 and consistency >= 0.60 \
                    and not cluster_bad and (
                        (score >= _FOUND_SCORE and shape_corr >= 0.28) or
                        (score >= 0.12 and shape_corr >= 0.18) or
                        (score >= 0.05 and fit_const >= 0.30
                         and signal >= 25.0 and shape_corr >= 0.20) or
                        (score >= 0.02 and fit_const >= 0.22
                         and signal >= 30.0 and shape_corr >= 0.18
                         and consistency >= 0.75))
        scale_y = scale
        if not verified and signal >= 10.0 and not cluster_bad \
                and tw * th <= 0.25 * W * H \
                and _time.time() - _t_find0 < 25.0 \
                and polish_budget[0] > 0:
            # White-on-white rescue: the standard gates fail when the
            # background estimate over-brightens inside a large pale
            # logo. Re-verify with shadow-anchored slope/bump evidence
            # over a small aspect/position micro-search (a template
            # built from one photo can be a few percent stretched
            # versus another instance).
            polish_budget[0] -= 1
            best_rescue = None
            best_ok_rescue = None

            def _try_rescue(px, py, psx, psy):
                nonlocal best_rescue, best_ok_rescue
                tb_r, ta_r = _scaled_template_xy(tpl, psx, psy)
                res = _rescue_eval(bgr, px, py, tb_r, ta_r)
                if res is None:
                    return
                entry = (res, px, py, psx, psy, tb_r, ta_r)
                if best_rescue is None or res[1] > best_rescue[0][1]:
                    best_rescue = entry
                # A scene look-alike variant can outscore the true
                # placement on fit terms while failing the slope
                # gates; the winner must be chosen among placements
                # that actually pass.
                if res[0] and (best_ok_rescue is None
                               or res[1] > best_ok_rescue[0][1]):
                    best_ok_rescue = entry

            for ax, ay in ((1.0, 1.0), (1.12, 0.90), (0.90, 1.12),
                           (1.20, 0.85), (0.85, 1.20)):
                _try_rescue(x, y, scale * ax, scale * ay)
            anchor = best_ok_rescue if best_ok_rescue is not None else best_rescue
            if anchor is not None:
                _r, bx, by, bsx, bsy, _tb, _ta = anchor
                for dy in (-6, -3, 0, 3, 6):
                    for dx in (-6, -3, 0, 3, 6):
                        if dx == 0 and dy == 0:
                            continue
                        _try_rescue(bx + dx, by + dy, bsx, bsy)
            if os.environ.get("WM_TPL_DEBUG"):
                print(f"[tpl]   rescue best_ok={best_ok_rescue is not None} "
                      f"best_obj={best_rescue[0][1]:.3f}" if best_rescue else
                      "[tpl]   rescue none", flush=True)
            if best_ok_rescue is not None:
                best_rescue = best_ok_rescue
                res, x, y, scale, scale_y, tpl_bgr, tpl_alpha = best_rescue
                (_ok, _obj, a_map, opacity, fit, consistency,
                 shape_corr, signal, fit_const, cluster_bad) = res
                th, tw = tpl_bgr.shape[:2]
                conf = float(np.clip(0.30 * score + 0.30 * fit
                                     + 0.40 * consistency, 0.0, 1.0))
                verified = True
        if verified and scale < 0.55:
            # Small instances: the downscaled template has lost its
            # detail (a house silhouette without its Z cut-out fits
            # door tops and shadow corners), so re-test the fit at
            # native template size with a stronger bar, and require a
            # stronger signal. Scene look-alikes that fit a small
            # template collapse at native detail.
            native_fit = _native_fit_const(bgr, x, y, tpl, scale)
            if scale < 0.35:
                verified = native_fit >= 0.22 and signal >= 20.0
            else:
                verified = native_fit >= 0.18 and signal >= 16.0
        if not verified or opacity < _MIN_INSTANCE_ALPHA:
            return
        # Refine the silhouette to measured alpha evidence; the
        # template shape alone can sit at IoU ~0.55 against the real
        # mark. Fall back to the alpha-confirmed template silhouette
        # when refinement cannot capture the evidence.
        refined = _refine_template_mask(bgr, x, y, tpl_bgr, tpl_alpha,
                                        opacity)
        if refined is not None:
            sil, sil_ox, sil_oy = refined
            # Union with the alpha-confirmed template silhouette:
            # evidence refinement can miss soft fringe where the
            # background is unmeasurable (white-on-white), and the
            # template shape is the best prior for exactly those
            # pixels. The size-scaled removal dilation then covers
            # the fringe the evidence mask alone left behind.
            try:
                shape = _refined_silhouette(a_map, tpl_alpha, opacity)
                shape = cv2.dilate(shape, np.ones((5, 5), np.uint8))
                canvas = np.zeros_like(sil)
                sx0, sy0 = x - sil_ox, y - sil_oy
                sh2, sw2 = shape.shape[:2]
                cx0, cy0 = max(0, sx0), max(0, sy0)
                cx1 = min(canvas.shape[1], sx0 + sw2)
                cy1 = min(canvas.shape[0], sy0 + sh2)
                if cx1 > cx0 and cy1 > cy0:
                    canvas[cy0:cy1, cx0:cx1] = shape[
                        cy0 - sy0:cy1 - sy0, cx0 - sx0:cx1 - sx0]
                    sil = np.maximum(sil, canvas)
            except Exception:
                pass
        else:
            sil = _refined_silhouette(a_map, tpl_alpha, opacity)
            sil_ox, sil_oy = x, y
        if np.count_nonzero(sil) < 40:
            return
        locations.append(LogoLocation(x, y, tw, th, scale, conf,
                                      opacity, fit, scale_y=scale_y))
        silhouettes.append((sil, sil_ox, sil_oy))

    if os.environ.get("WM_TPL_DEBUG"):
        print(f"[tpl] start candidates t={_time.time()-_t_find0:.1f}", flush=True)
    _try(_candidates(6, _SCORE_FLOOR, 40), 10)
    if os.environ.get("WM_TPL_DEBUG"):
        print(f"[tpl] pass1 done t={_time.time()-_t_find0:.1f} locs={len(locations)}", flush=True)
    if not locations:
        # Second pass for faint instances on busy scenes: more peaks per
        # scale and a lower floor, ranked by alpha evidence. The real
        # instance's correlation peak can sit below several scene peaks.
        _try(_candidates(8, 0.05, 40), 8)

    if not locations:
        return LogoResult(False, empty, empty.copy(), 0.0, [])
    # Drop tiny locations when a large instance verified: the same
    # logo at 1/8 the scale elsewhere in the photo is a scene object
    # that happens to share the silhouette, not a second instance.
    max_scale = max(l.scale for l in locations)
    if max_scale >= 0.55:
        # A verified large instance makes small same-silhouette
        # matches elsewhere scene objects, not second instances
        # (old-logo instances on one photo share a size family).
        pairs = [(l, s) for l, s in zip(locations, silhouettes)
                 if l.scale >= 0.45 * max_scale]
        locations = [l for l, _s in pairs]
        silhouettes = [s for _l, s in pairs]
    elif max_scale >= 0.35:
        pairs = [(l, s) for l, s in zip(locations, silhouettes)
                 if l.scale >= 0.3 * max_scale]
        locations = [l for l, _s in pairs]
        silhouettes = [s for _l, s in pairs]
    # Drop small locations almost entirely inside a larger verified one
    # (a shrunken match inside the real logo is not a second instance).
    keep_idx = []
    for i, loc in enumerate(locations):
        contained = False
        for j, other in enumerate(locations):
            if i == j or other.w * other.h <= loc.w * loc.h:
                continue
            ix0, iy0 = max(loc.x, other.x), max(loc.y, other.y)
            ix1 = min(loc.x + loc.w, other.x + other.w)
            iy1 = min(loc.y + loc.h, other.y + other.h)
            if ix1 > ix0 and iy1 > iy0 and \
                    (ix1 - ix0) * (iy1 - iy0) > 0.8 * loc.w * loc.h:
                contained = True
                break
        if not contained:
            keep_idx.append(i)
    kept_pairs = [(locations[i], silhouettes[i]) for i in keep_idx]
    locations = [loc for loc, _sil in kept_pairs]
    for _loc, (sil, sil_ox, sil_oy) in kept_pairs:
        sh, sw = sil.shape[:2]
        x0, y0 = max(0, sil_ox), max(0, sil_oy)
        x1, y1 = min(W, sil_ox + sw), min(H, sil_oy + sh)
        if x1 <= x0 or y1 <= y0:
            continue
        sub = sil[y0 - sil_oy:y1 - sil_oy, x0 - sil_ox:x1 - sil_ox]
        mask[y0:y1, x0:x1] = np.maximum(mask[y0:y1, x0:x1], sub)
    # Removal mask: precise silhouette dilated by a size-scaled
    # fringe margin. Large semi-transparent logos need ~15-25px
    # (their soft alpha fringe plus LaMa's bright tone at a tight
    # cut edge left an owner-visible ghost at 7px; 21px on the
    # 144px real logo removed it totally). Small logos keep a
    # tight margin. Dark scene details are protected for light
    # logos so LaMa does not erase e.g. a door handle.
    _bx, _by, _bw, _bh = cv2.boundingRect(mask)
    _dil = int(np.clip(round(0.18 * min(_bw, _bh)), 7, 25))
    _ks = 2 * _dil + 1
    removal = cv2.dilate(mask, cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (_ks, _ks)), iterations=1)
    tpl_lum = float(np.mean(_gray(tpl.bgr)[tpl.alpha >= 128])) \
        if np.any(tpl.alpha >= 128) else 0.0
    if tpl_lum >= 150.0:
        try:
            from .core import _harmonic_bg, _protect_dark_detail
            removal, _protected = _protect_dark_detail(
                bgr, removal, _harmonic_bg(bgr, mask), True)
        except Exception:
            pass
    confidence = float(max(l.score for l in locations))
    result = LogoResult(True, mask, removal, confidence, locations)
    result.template_id = tpl.content_hash()
    return result


# --------------------------------------------------------------------------
# Removal (exact logo first, automatic fallback for other marks)
# --------------------------------------------------------------------------
def _logo_remnant_evidence(cleaned: np.ndarray, original: np.ndarray,
                           result: LogoResult, tpl: LogoTemplate):
    """Alpha-evidence remnant of the exact logo in a cleaned image.

    Recomputes overlay evidence of the cleaned image against the
    harmonic background of the original: pixels still deviating
    toward the logo colour are ghost remnants. Returns
    (remnant_frac, remnant_mask)."""
    if not result.found or not np.any(result.mask):
        return 0.0, np.zeros(original.shape[:2], np.uint8), 0.0
    # Telea background from the CLEANED image: it follows isophotes,
    # so a correctly repainted sharp shadow edge stays sharp in the
    # background and does not register as remnant; a ghost still
    # deviates toward the logo colour against that surround.
    bg = cv2.inpaint(cleaned, cv2.dilate(
        result.mask, np.ones((11, 11), np.uint8)), 6, cv2.INPAINT_TELEA)
    # Scene-structure exclusion: where the original's harmonic
    # background has a strong edge (door frame, shadow border),
    # repaint tone deviates toward the logo colour without any
    # ghost surviving. A real ghost sits on flat background.
    try:
        from .core import _harmonic_bg
        bg_orig = _harmonic_bg(original, cv2.dilate(
            result.mask, np.ones((11, 11), np.uint8)))
        bg_gray = cv2.cvtColor(bg_orig, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gx = cv2.Sobel(bg_gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(bg_gray, cv2.CV_32F, 0, 1, ksize=3)
        scene_grad = cv2.dilate(cv2.magnitude(gx, gy),
                                np.ones((5, 5), np.uint8))
    except Exception:
        scene_grad = None
    remnant = np.zeros(original.shape[:2], np.uint8)
    total_meas = 0
    total_rem = 0
    total_bump = 0
    for loc in result.locations:
        tb, ta = _scaled_template_xy(tpl, loc.scale,
                                     loc.scale_y or loc.scale)
        th, tw = tb.shape[:2]
        x0, y0 = max(0, loc.x - 20), max(0, loc.y - 20)
        x1 = min(original.shape[1], loc.x + tw + 20)
        y1 = min(original.shape[0], loc.y + th + 20)
        p = cleaned[y0:y1, x0:x1].astype(np.float32)
        b = bg[y0:y1, x0:x1].astype(np.float32)
        lmap = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
        oy, ox = loc.y - y0, loc.x - x0
        lmap[oy:oy + th, ox:ox + tw] = tb
        sil = np.zeros((y1 - y0, x1 - x0), np.uint8)
        sil[oy:oy + th, ox:ox + tw] = np.where(ta >= 128, 255, 0)
        outside = np.where(sil > 0, 0, 255).astype(np.uint8)
        if np.any(outside):
            lmap = np.where((sil > 0)[:, :, None], lmap,
                            cv2.inpaint(lmap, outside, 5,
                                        cv2.INPAINT_TELEA))
        l = lmap.astype(np.float32)
        diff = l - b
        denom = np.sum(diff * diff, axis=2)
        numer = np.sum((p - b) * diff, axis=2)
        ev = np.where(denom > 900.0, numer / np.maximum(denom, 1e-6), 0.0)
        zone = cv2.dilate(result.mask[y0:y1, x0:x1],
                          np.ones((11, 11), np.uint8)) > 0
        meas = zone & (denom > 900.0)
        total_bump += int(np.count_nonzero(meas & (ev > 0.12)))
        rem = meas & (ev > 0.22)
        if scene_grad is not None:
            rem = rem & (scene_grad[y0:y1, x0:x1] <= 60.0)
        # Only component-sized remnants count: scattered evidence
        # pixels are repaint texture, not a ghost shape.
        n_r, lab_r, stats_r, _ = cv2.connectedComponentsWithStats(
            np.where(rem, 255, 0).astype(np.uint8), 8)
        rem = np.zeros_like(rem)
        for i in range(1, n_r):
            if int(stats_r[i, cv2.CC_STAT_AREA]) >= 120:
                rem[lab_r == i] = True
        total_meas += int(np.count_nonzero(meas))
        total_rem += int(np.count_nonzero(rem))
        sub = remnant[y0:y1, x0:x1]
        sub[rem] = 255
        remnant[y0:y1, x0:x1] = sub
    frac = total_rem / total_meas if total_meas else 0.0
    bump_frac = total_bump / total_meas if total_meas else 0.0
    return float(frac), remnant, float(bump_frac)


def remove_logo(image: ImageLike, logo: Union[LogoTemplate, ImageLike],
                prefer: str = "auto", fallback_auto: bool = True,
                radius: int = 3, own: bool = False,
                template_id: str | None = None) -> tuple[np.ndarray, dict]:
    """Remove the exact logo; optionally also clean other detected marks.

    Returns ``(cleaned_bgr, info)`` where info carries detected/confidence/
    regions/method/mask plus ``logo_found``, ``logo_locations`` and the
    structured ``classification`` evidence. With a precise
    evidence-refined mask, LaMa fill is the primary route (proven on
    the real sample: total removal with door lines, handle and
    shadow natural); a remnant-evidence verify loop grows the mask
    and re-fills while a ghost survives. Un-blending remains the
    fallback when AI is unavailable. ``own=True`` marks the template
    as the user's own/old branding for classification.
    """
    from . import autodetect, core

    bgr = _to_bgr(image)
    tpl = load_logo(logo)
    result = find_logo(bgr, tpl)
    tid = template_id or result.template_id or tpl.content_hash()
    mask = result.removal_mask.copy()
    regions = [loc.as_dict() for loc in result.locations]
    auto_conf, auto_area, logo_area = 0.0, 0, int(np.count_nonzero(mask))
    det = None

    if fallback_auto:
        try:
            det = autodetect.detect_watermark_mask(bgr)
        except Exception:
            det = None  # detector unavailable: exact-logo result still stands
        if det is not None and det.detected:
            extra = cv2.bitwise_and(det.mask, cv2.bitwise_not(mask))
            auto_area = int(np.count_nonzero(extra))
            auto_conf = float(det.confidence)
            # Auto-detector pixels join only through the evidence
            # refinement, so a detector blob cannot repaint scene
            # areas the exact-logo mask already handled precisely.
            auto_mask = det.mask
            try:
                refined_auto, _ri = core._refine_mask_evidence(bgr, det.mask)
                if refined_auto is not None:
                    auto_mask = core._dilate(refined_auto, 7)
            except Exception:
                pass
            mask = cv2.bitwise_or(mask, auto_mask)
            for r in det.regions:
                rd = r.as_dict()
                if not any(_box_iou((rd["x"], rd["y"], rd["w"], rd["h"]),
                                    (l.x, l.y, l.w, l.h)) > 0.45
                           for l in result.locations):
                    regions.append(rd)

    detected = bool(np.any(mask))
    template_matches = []
    if result.found:
        template_matches = [{
            "template_id": tid, "own": bool(own),
            "score": round(float(result.confidence), 3),
            "locations": [l.as_dict() for l in result.locations],
        }]

    def _classification(verified_clean):
        base_det = det
        if base_det is None:
            from .autodetect import DetectionResult
            base_det = DetectionResult(
                mask=mask, regions=[], confidence=float(result.confidence),
                detected=bool(result.found),
                coverage=float(np.count_nonzero(mask)) / float(mask.size))
        return autodetect.build_classification(
            base_det, template_matches=template_matches,
            verified_clean=verified_clean)

    if not detected:
        return bgr.copy(), {"detected": False, "confidence": 0.0,
                            "coverage": 0.0, "regions": [],
                            "method": "none", "mask": mask,
                            "logo_found": False, "logo_locations": [],
                            "template_id": tid,
                            "classification": _classification(None)}
    if result.found and auto_area > 0:
        confidence = (logo_area * result.confidence
                      + auto_area * auto_conf) / float(logo_area + auto_area)
    elif result.found:
        confidence = result.confidence
    else:
        confidence = auto_conf
    method = autodetect.choose_auto_method(bgr, mask, prefer=prefer)
    if result.found and prefer == "auto":
        method = "ai"  # precise mask + LaMa is the proven route
    cleaned = bgr.copy()
    remnant_frac = 0.0
    iterations = 0
    engine_used = method
    tone_growth_done = False
    detail_restored_px = 0
    damage_info: dict = {}
    tpl_lum_light = float(np.mean(_gray(tpl.bgr)[tpl.alpha >= 128])) >= 150.0 \
        if np.any(tpl.alpha >= 128) else False
    base_work = mask.copy()
    work_mask = mask
    engine_order = None
    best_candidate = None  # (rank, cleaned, damage, remnant, mask, engine, restored)
    for attempt in range(3):
        iterations = attempt + 1
        try:
            best = core._clean_best_fill(
                bgr, work_mask,
                W_fit=(255.0, 255.0, 255.0) if tpl_lum_light else None,
                order=engine_order) \
                if method == "ai" else None
            if best is not None:
                cleaned, engine_used = best[0], best[1]
            else:
                cleaned = core.remove_watermark(bgr, work_mask,
                                                method=method, radius=radius,
                                                dilate=0)
        except Exception:
            if method == "ai" and result.found:
                # AI unavailable: un-blend the exact logo, inpaint rest.
                work, logo_inpaint = _unblend_locations(
                    bgr, result.locations, tpl)
                auto_extra = cv2.bitwise_and(work_mask, cv2.bitwise_not(
                    result.removal_mask))
                inpaint_mask = cv2.bitwise_or(logo_inpaint, auto_extra)
                cleaned = work
                if np.any(inpaint_mask):
                    cleaned = core.remove_watermark(
                        work, inpaint_mask, method="telea",
                        radius=radius, dilate=0)
                method = "unblend+telea (AI not ready)"
            elif method == "ai":
                cleaned = core.remove_watermark(bgr, work_mask,
                                                method="telea",
                                                radius=radius, dilate=0)
                method = "telea (AI not ready)"
            else:
                raise
        # Pure LaMa on the precise mask (the coordinator-proven
        # route): hybrid flat/solid fills leave circular seams when
        # the mask crosses door/shadow structure.
        # Dark-detail recomposite: restore the original handle /
        # plates / sockets the fill erased (the v7 fix).
        cleaned, detail_restored_px = core._restore_dark_details(
            bgr, cleaned, work_mask)
        cleaned, _coll = core._recomposite_outside(bgr, cleaned, work_mask)
        damage_info = core._damage_metrics(
            bgr, cleaned, result.mask if result.found else work_mask,
            W_fit=(np.array([255.0, 255.0, 255.0], np.float32)
                   if tpl_lum_light else None),
            bg=core._harmonic_bg(bgr, result.mask) if result.found else None)
        if not result.found:
            break
        prev_remnant = remnant_frac
        remnant_frac, remnant_mask, bump_frac = _logo_remnant_evidence(
            cleaned, bgr, result, tpl)
        # Tone residual (broad weak evidence) means the fill kept
        # the logo's bright fringe tone: grow the mask outward and
        # repaint, even when strong remnant evidence is already low.
        # One bounded growth step, and only with real ghost evidence
        # alongside the tone -- repaint texture alone must not chase
        # the mask across the scene.
        tone_growth = bump_frac > 0.35 and remnant_frac > 0.03 \
            and not tone_growth_done
        # Damage gate: invented/lost detail or ghost fails the
        # attempt even when remnant evidence is low.
        damage_fail = not damage_info.get("damage_gate_pass", True)
        # Keep the best candidate across attempts: a later retry
        # (wider mask, different engine) can trade a marginal
        # remnant for real damage, and must not replace a better
        # earlier result.
        rank = (1 if damage_fail else 0, float(remnant_frac),
                int(damage_info.get("invented_dark_px", 0)))
        if best_candidate is None or rank < best_candidate[0]:
            best_candidate = (rank, cleaned.copy(), dict(damage_info),
                              float(remnant_frac), work_mask.copy(),
                              engine_used, int(detail_restored_px))
        if remnant_frac <= 0.06 and not tone_growth and not damage_fail:
            break
        if attempt == 2:
            break
        if attempt >= 1 and prev_remnant - remnant_frac < 0.02 \
                and not tone_growth and not damage_fail:
            if remnant_frac <= 0.12 and not tone_growth_done:
                # Marginal remnant, growth stalled: one bounded
                # fringe chase (+5px) repaints the soft edge.
                work_mask = cv2.dilate(work_mask,
                                       np.ones((11, 11), np.uint8))
                tone_growth_done = True
                if engine_order is None:
                    engine_order = ["lama", "migan", "unblend+lama",
                                    "unblend+migan", "lama-wide"]
                continue
            break  # growth stopped helping; do not chase texture
        grow = cv2.dilate(remnant_mask, np.ones((11, 11), np.uint8))
        # Retry from the single wide-mask base plus current remnant
        # evidence, never cumulative dilation (damage accumulates).
        new_mask = cv2.bitwise_or(base_work, grow)
        if tone_growth:
            new_mask = cv2.dilate(new_mask, np.ones((11, 11), np.uint8))
            tone_growth_done = True
        if int(np.count_nonzero(new_mask)) <= int(np.count_nonzero(work_mask)):
            if not damage_fail and remnant_frac <= 0.12 \
                    and not tone_growth_done:
                # Marginal remnant with no growth left in the
                # evidence mask: one bounded fringe chase (+5px)
                # repaints the soft edge the fill kept bright.
                work_mask = cv2.dilate(work_mask, np.ones((11, 11), np.uint8))
                tone_growth_done = True
                continue
            if damage_fail and engine_order is None:
                # No mask growth available but the fill damaged the
                # photo (e.g. a wide-crop tone patch): retry the
                # base mask with the narrow engines first.
                engine_order = ["lama", "migan", "unblend+lama",
                                "unblend+migan", "lama-wide"]
                work_mask = base_work
                continue
            break
        work_mask = new_mask
    if best_candidate is not None:
        (_rank, cleaned, damage_info, remnant_frac, work_mask,
         engine_used, detail_restored_px) = best_candidate
    verified_clean = bool(remnant_frac <= 0.06
                          and damage_info.get("damage_gate_pass", True)) \
        if result.found else None
    if verified_clean and auto_area > 0:
        # The remnant/damage checks above judge only the exact-logo
        # zone. When the general detector added a second mark, that
        # area must verify too, or a surviving banner/text mark
        # would ride along under a verified-clean verdict.
        try:
            _extra_score, _extra_remnant, _extra_info = \
                core.remnant_score(cleaned, mask)
            _full_damage = core._damage_metrics(bgr, cleaned, mask)
            if _extra_score > core.REMNANT_THRESHOLD or \
                    not _full_damage.get("damage_gate_pass", True):
                verified_clean = False
        except Exception:
            verified_clean = False
    label = f"logo+{method}" if result.found else method
    return cleaned, {"detected": True,
                     "confidence": round(float(confidence), 3),
                     "coverage": round(float(np.count_nonzero(mask))
                                       / float(mask.size), 4),
                     "regions": regions, "method": label, "mask": work_mask,
                     "engine_used": engine_used,
                     "iterations": iterations,
                     "remnant_frac": round(float(remnant_frac), 4),
                     "verified_clean": verified_clean,
                     "damage_gate_pass": bool(damage_info.get("damage_gate_pass", True)),
                     "invented_dark_px": int(damage_info.get("invented_dark_px", 0)),
                     "lost_detail_px": int(damage_info.get("lost_detail_px", 0)),
                     "lost_detail_frac": float(damage_info.get("lost_detail_frac", 0.0)),
                     "ghost_frac": float(damage_info.get("ghost_frac", 0.0)),
                     "detail_restored_px": int(detail_restored_px),
                     "logo_found": bool(result.found),
                     "logo_locations": [l.as_dict() for l in result.locations],
                     "template_id": tid,
                     "classification": _classification(verified_clean)}


# --------------------------------------------------------------------------
# Extract a logo template from one sample photo
# --------------------------------------------------------------------------
def _auto_logo_box(bgr: np.ndarray) -> Optional[tuple[int, int, int, int]]:
    """Best logo/badge box from the automatic detector (corner first).

    Falls back to the detector's logo-region pass alone, then to a simple
    brightening/edge search, so extraction still works if one detector
    pass is unavailable on the installed OpenCV version.
    """
    from . import autodetect

    H, W = bgr.shape[:2]
    regions = []
    try:
        det = autodetect.detect_watermark_mask(bgr)
        regions = [r for r in det.regions if r.kind == "logo"] or list(det.regions)
    except Exception:
        regions = []
    if not regions:
        try:
            regions = list(autodetect._detect_logo_regions(bgr))
        except Exception:
            regions = []
    if regions:
        def rank(r):
            corner = 1.0 if (r.x < 0.3 * W or r.x + r.w > 0.7 * W) and \
                (r.y < 0.3 * H or r.y + r.h > 0.7 * H) else 0.0
            return (corner, r.confidence, r.w * r.h)

        best = max(regions, key=rank)
        return int(best.x), int(best.y), int(best.w), int(best.h)
    # Last resort: the strongest brightening blob (white/semi-transparent
    # centred logos brighten their area vs a wide blur).
    gray = _gray(bgr).astype(np.float32)
    blur = cv2.GaussianBlur(gray, (0, 0), sigmaX=max(8.0, min(H, W) / 18.0))
    bright = np.where(gray - blur > 7.0, 255, 0).astype(np.uint8)
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE,
                              np.ones((9, 9), np.uint8), iterations=1)
    count, _lab, stats, _c = cv2.connectedComponentsWithStats(bright, 8)
    best_box, best_area = None, 0
    for i in range(1, count):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if area < 0.002 * H * W or w > 0.7 * W or h > 0.7 * H:
            continue
        if area > best_area:
            best_box, best_area = (x, y, w, h), area
    return best_box


def extract_logo_from_photo(photo: ImageLike,
                            rough_box: Optional[tuple[int, int, int, int]] = None,
                            ) -> tuple[LogoTemplate, dict]:
    """Build a logo template from one sample photo.

    ``rough_box`` is ``(x, y, w, h)`` around the logo; without it the
    automatic detector's best logo/badge region is used. The scene
    background around the logo is estimated (border colour + inpainting),
    semi-transparent edge pixels are un-blended, and a transparent logo
    template is returned with ``{"box": ..., "confidence": ...}``.
    """
    bgr = _to_bgr(photo)
    H, W = bgr.shape[:2]
    box = rough_box or _auto_logo_box(bgr)
    if box is None:
        raise ValueError("No logo/badge was found in that photo. Upload a "
                         "photo where the old logo is clearly visible, or "
                         "upload the logo image itself.")
    x, y, w, h = [int(v) for v in box]
    pad = max(6, int(0.14 * max(w, h)))
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    crop = bgr[y0:y1, x0:x1].copy()
    ch, cw = crop.shape[:2]

    inner_mask = np.zeros((ch, cw), np.uint8)
    inner_mask[y - y0:y - y0 + h, x - x0:x - x0 + w] = 255

    def _components_overlapping(binary: np.ndarray, min_area: int = 25):
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE,
                                  np.ones((5, 5), np.uint8), iterations=1)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, 8)
        keep = np.zeros_like(binary)
        for i in range(1, count):
            comp = labels == i
            if np.any(comp & (inner_mask > 0)) and \
                    int(stats[i, cv2.CC_STAT_AREA]) >= min_area:
                keep[comp] = 255
        return keep if np.any(keep) else binary

    # First background guess from a wide blur: a logo overlay brightens or
    # recolours its area relative to the surrounding scene, while uniform
    # scene areas (a sunlit white wall) match their own blur. This is what
    # makes white-on-white logos extractable at all.
    sigma = max(6.0, min(cw, ch) / 7.0)
    blur = _big_blur(crop, sigma)
    bright = _gray(crop).astype(np.float32) - _gray(blur).astype(np.float32)
    colour_dist = np.max(np.abs(crop.astype(np.int16)
                                - blur.astype(np.int16)), axis=2)
    rough = np.where((bright > 5.0) | (colour_dist > 24), 255, 0).astype(np.uint8)
    mask_est = _components_overlapping(rough)

    # Iterate: inpaint the estimated logo area -> scene background, estimate
    # the logo colour, solve per-pixel alpha by least squares
    # (crop = a * logo_colour + (1 - a) * background), re-threshold.
    p = crop.astype(np.float32)
    a_map = np.zeros((ch, cw), np.float32)
    bg_img = blur
    logo_colour = np.array([255.0, 255.0, 255.0], np.float32)
    for _round in range(3):
        bg_img = cv2.inpaint(crop, cv2.dilate(mask_est, np.ones((5, 5), np.uint8),
                                              iterations=1), 4, cv2.INPAINT_TELEA)
        b = bg_img.astype(np.float32)
        dist_bg = np.max(np.abs(p - b), axis=2)
        strong = (mask_est > 0) & (inner_mask > 0)
        if np.count_nonzero(strong) >= 30:
            thr = float(np.percentile(dist_bg[strong], 55))
            picked = strong & (dist_bg >= thr)
            if np.count_nonzero(picked) >= 20:
                logo_colour = np.median(p[picked], axis=0)
        diff = logo_colour[None, None, :] - b
        denom = np.sum(diff * diff, axis=2)
        numer = np.sum((p - b) * diff, axis=2)
        a_map = np.where(denom > 50.0, numer / np.maximum(denom, 1e-6), 0.0)
        a_map = cv2.medianBlur(np.clip(a_map, 0.0, 1.0).astype(np.float32), 5)
        a_map = np.where(inner_mask > 0, a_map, a_map * 0.25)
        new_mask = _components_overlapping(
            np.where(a_map > 0.11, 255, 0).astype(np.uint8))
        if np.array_equal(new_mask, mask_est):
            mask_est = new_mask
            break
        mask_est = new_mask
    b = bg_img.astype(np.float32)
    # Silhouette evidence: alpha estimate OR clear brightening vs the wide
    # blur (a white logo whitens door grooves and shaded wall even where
    # the alpha solve is weak).
    sil = np.where((a_map > 0.15) | ((bright > 4.0) & (inner_mask > 0)),
                   255, 0).astype(np.uint8)
    sil = cv2.morphologyEx(sil, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    # Fill only small enclosed holes (white-on-white dropouts); a real
    # cut-out letter inside the logo is large and must stay transparent.
    inv = np.where(sil > 0, 0, 255).astype(np.uint8)
    cnt, lab, stats, _ = cv2.connectedComponentsWithStats(inv, 4)
    for i in range(1, cnt):
        cx, cy, cw2, ch2, area = [int(v) for v in stats[i]]
        touches = cx == 0 or cy == 0 or cx + cw2 >= cw or cy + ch2 >= ch
        if not touches and area <= max(40, int(0.015 * cw * ch)):
            sil[lab == i] = 255
    # Drop specks away from the main silhouette.
    cnt, lab, stats, _ = cv2.connectedComponentsWithStats(sil, 8)
    if cnt > 2:
        main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        keep2 = np.zeros_like(sil)
        for i in range(1, cnt):
            if i == main or int(stats[i, cv2.CC_STAT_AREA]) >= max(12, int(0.003 * cw * ch)):
                keep2[lab == i] = 255
        sil = keep2
    # Blob completion for solid logos (badges, house/Z marks): parts of the
    # logo over a same-coloured background (white logo on a sunlit white
    # wall) drop out of the alpha map. Close the gaps, fill the main blob,
    # then carve back only enclosed areas with no logo evidence at all
    # (a real cut-out letter). Stroke logos (text) skip this: filling
    # between letters would destroy the template.
    ys, xs = np.where(sil > 0)
    if len(xs):
        bw_box = int(xs.max() - xs.min() + 1)
        bh_box = int(ys.max() - ys.min() + 1)
        bbox_coverage = float(np.count_nonzero(sil)) / float(bw_box * bh_box)
        cnt, _lab, stats, _ = cv2.connectedComponentsWithStats(sil, 8)
        main_frac = float(np.max(stats[1:, cv2.CC_STAT_AREA])) / \
            float(max(1, np.count_nonzero(sil))) if cnt > 1 else 1.0
    else:
        bbox_coverage, main_frac = 0.0, 0.0
    if bbox_coverage >= 0.26 or main_frac >= 0.40:
        # Convex hull of the detected fragments: solid logos (badges,
        # house marks) are near-convex, so the hull recovers parts lost
        # over same-coloured backgrounds.
        points = np.column_stack([xs, ys]).astype(np.int32)
        hull = cv2.convexHull(points.reshape(-1, 1, 2))
        blob = np.zeros_like(sil)
        cv2.drawContours(blob, [hull], -1, 255, thickness=cv2.FILLED)
        blob_area = float(np.count_nonzero(blob))
        carve = np.where((blob > 0) & (a_map < 0.06) & (bright < 2.5),
                         255, 0).astype(np.uint8)
        # A real cut-out (the Z inside the house) is bounded by a sharp
        # logo edge; a white-on-white dropout has no edge at its boundary.
        # Carve only components whose boundary gradient is strong.
        grad = _gradient_mag(_gray(crop))
        cnt, lab, stats, _ = cv2.connectedComponentsWithStats(carve, 8)
        for i in range(1, cnt):
            cx, cy, cw2, ch2, area = [int(v) for v in stats[i]]
            touches = cx == 0 or cy == 0 or cx + cw2 >= cw or cy + ch2 >= ch
            if touches or area <= max(60, int(0.012 * blob_area)):
                continue
            comp = np.where(lab == i, 255, 0).astype(np.uint8)
            boundary = cv2.dilate(comp, np.ones((3, 3), np.uint8)) & \
                cv2.bitwise_not(comp) & blob
            edge_strength = float(np.mean(grad[boundary > 0])) \
                if np.any(boundary) else 0.0
            if edge_strength > 13.0:
                blob[lab == i] = 0
        sil = cv2.bitwise_or(sil, blob)
    opacity_est = float(np.percentile(a_map[sil > 0], 90)) if np.any(sil) else 1.0
    opacity_est = float(np.clip(opacity_est, 0.2, 1.0))
    alpha = np.clip(a_map / opacity_est, 0.0, 1.0)
    alpha = np.where(sil > 0, np.maximum(alpha, 0.85), alpha * 0.3)
    alpha_u8 = (alpha * 255).astype(np.uint8)
    # Template colours: un-blend with the per-pixel alpha where the
    # single-colour model explains the pixel; where it does not (a gold
    # circle or white text inside a navy badge projects weakly onto the
    # dominant colour), un-blend with the instance opacity instead, so
    # multi-colour detail survives extraction instead of being painted
    # over with the dominant colour.
    a_sil = opacity_est * alpha
    a_use = np.where(a_map >= 0.6 * opacity_est, a_map, a_sil)
    a_use = np.clip(a_use, 0.25, 1.0)[:, :, None]
    unblended = np.clip((p - (1.0 - a_use) * b) / a_use, 0, 255) \
        .astype(np.uint8)
    logo_bgr = np.where((alpha > 0.03)[:, :, None], unblended, crop)
    logo_bgr, alpha_u8 = _trim(logo_bgr, alpha_u8)
    coverage = float(np.count_nonzero(alpha_u8 > 24)) / float(alpha_u8.size)
    info = {"box": {"x": int(x), "y": int(y), "w": int(w), "h": int(h)},
            "confidence": round(float(np.clip(0.55 + coverage, 0.0, 0.97)), 3),
            "coverage": round(coverage, 4)}
    return LogoTemplate(bgr=logo_bgr, alpha=alpha_u8, source="extract"), info
