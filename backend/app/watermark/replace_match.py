"""Original-image replacement matching (Track E).

When a watermarked photo is found, the best outcome is often not
inpainting but swapping in the clean original of the *same* photo (the
user may have it in the batch, or upload it). This module decides
whether a candidate image is the same photo as a watermarked one,
using only OpenCV + NumPy (already required by this package):

- pHash (DCT perceptual hash, 64-bit) and dHash (gradient hash, 64-bit)
  on downscaled grayscale -- robust to the watermark overlay, JPEG
  recompression and modest resizing, sensitive to a different scene.
- An SSIM structural check on downscaled grayscale (same dimensions
  for both images), which catches "similar layout, different photo"
  false pairs that hashes alone can pass.
- Aspect-ratio agreement: a replacement must preserve the photo's
  geometry, so a candidate whose aspect ratio differs beyond tolerance
  is flagged, never silently offered.

``match_original`` returns the best candidate plus a confidence and an
``offer`` flag. The offer thresholds are tuned on the hard fixtures
(watermarked vs its own clean.png = true pair; vs other fixtures'
cleans = false pairs) -- see tests/backend/test_track_e_classify.py
for the measured separation. Replacement uses the candidate file
as-is; this module never modifies images.
"""
from __future__ import annotations

import cv2
import numpy as np

# Offer gates (tuned on fixtures; see module docstring / test report).
# Measured on the 27 watermarked fixtures: true pairs reach inlier>=0.88,
# gradient-corr>=0.64, SSIM>=0.85; genuinely different scenes stay far
# below on pixel agreement even when hashes are close. A banner can
# push pHash to ~20 on a true pair, so pHash alone never vetoes when
# pixel agreement is decisive.
PHASH_MAX_DIST = 12        # of 64 bits (soft gate, see compare_pair)
PHASH_HARD_MAX = 24
DHASH_MAX_DIST = 16        # of 64 bits
SSIM_MIN = 0.72
INLIER_MIN = 0.82          # fraction of pixels agreeing within 15 levels
INLIER8_MIN = 0.78         # fraction agreeing within 8 levels
BLOCK_MIN = 0.80           # 8x8 block agreement (sharpest discriminator)
GCORR_MIN = 0.60           # gradient-magnitude correlation
ASPECT_TOL = 0.02          # relative aspect-ratio difference allowed
CONFIDENCE_MIN = 0.70      # combined-score floor for offering


def _gray(bgr: np.ndarray) -> np.ndarray:
    if bgr.ndim == 2:
        return bgr
    if bgr.shape[2] == 4:
        bgr = bgr[:, :, :3]
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def phash(bgr: np.ndarray) -> int:
    """64-bit DCT perceptual hash."""
    gray = _gray(bgr)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
    dct = cv2.dct(small.astype(np.float32))
    block = dct[:8, :8].copy()
    # Median of the low-frequency block excluding the DC term.
    vals = block.flatten()[1:]
    med = float(np.median(vals))
    bits = (block > med).flatten()
    out = 0
    for b in bits:
        out = (out << 1) | int(b)
    return out


def dhash(bgr: np.ndarray) -> int:
    """64-bit difference (gradient) hash."""
    gray = _gray(bgr)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    out = 0
    for b in diff.flatten():
        out = (out << 1) | int(b)
    return out


def hamming(a: int, b: int) -> int:
    return bin(int(a) ^ int(b)).count("1")


def ssim(a_bgr: np.ndarray, b_bgr: np.ndarray, size: int = 256) -> float:
    """SSIM on grayscale downscaled to a common square.

    Both images are resized to the same square so the comparison is
    purely structural; aspect agreement is checked separately.
    """
    ga = cv2.resize(_gray(a_bgr), (size, size),
                    interpolation=cv2.INTER_AREA).astype(np.float32)
    gb = cv2.resize(_gray(b_bgr), (size, size),
                    interpolation=cv2.INTER_AREA).astype(np.float32)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_a = cv2.GaussianBlur(ga, (11, 11), 1.5)
    mu_b = cv2.GaussianBlur(gb, (11, 11), 1.5)
    mu_a2, mu_b2, mu_ab = mu_a * mu_a, mu_b * mu_b, mu_a * mu_b
    sig_a2 = cv2.GaussianBlur(ga * ga, (11, 11), 1.5) - mu_a2
    sig_b2 = cv2.GaussianBlur(gb * gb, (11, 11), 1.5) - mu_b2
    sig_ab = cv2.GaussianBlur(ga * gb, (11, 11), 1.5) - mu_ab
    num = (2 * mu_ab + c1) * (2 * sig_ab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sig_a2 + sig_b2 + c2)
    val = float(np.mean(num / np.maximum(den, 1e-9)))
    return max(-1.0, min(1.0, val))


def aspect_ratio(bgr: np.ndarray) -> float:
    h, w = bgr.shape[:2]
    return float(w) / float(max(1, h))


def pixel_agreement(a_bgr: np.ndarray, b_bgr: np.ndarray,
                    size: int = 512) -> tuple[float, float]:
    """(inlier_fraction, gradient_correlation) at a common size.

    A true original differs from its watermarked copy only where the
    watermark sits, so most pixels agree almost exactly and the
    scene's gradient field is preserved. A different photo -- even of
    a similar room -- agrees far less at pixel level.
    """
    inlier, _inl8, _block, gcorr = _agreement_metrics(a_bgr, b_bgr, size)
    return inlier, gcorr


def _agreement_metrics(a_bgr: np.ndarray, b_bgr: np.ndarray,
                       size: int = 512):
    """(inlier15, inlier8, block_agreement, gradient_correlation).

    Block agreement (8x8 grid, block mean-abs-diff <= 12) is the
    sharpest same-photo discriminator measured on the fixtures:
    true pairs >= 0.844, different scenes <= 0.75 -- a watermark
    touches a few blocks, a different scene touches most.
    """
    ga = cv2.resize(_gray(a_bgr), (size, size),
                    interpolation=cv2.INTER_AREA).astype(np.int16)
    gb = cv2.resize(_gray(b_bgr), (size, size),
                    interpolation=cv2.INTER_AREA).astype(np.int16)
    diff = np.abs(ga - gb)
    inlier = float(np.mean(diff <= 15))
    inlier8 = float(np.mean(diff <= 8))
    block = size // 8
    bd = diff.reshape(8, block, 8, block).mean(axis=(1, 3))
    block_agree = float(np.mean(bd <= 12))

    def _grad(g):
        gx = cv2.Sobel(g.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(g.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)
        return cv2.magnitude(gx, gy)

    g1, g2 = _grad(ga), _grad(gb)
    if float(np.std(g1)) < 1e-6 or float(np.std(g2)) < 1e-6:
        gcorr = 0.0
    else:
        gcorr = float(np.corrcoef(g1.flatten(), g2.flatten())[0, 1])
        if not np.isfinite(gcorr):
            gcorr = 0.0
    return inlier, inlier8, block_agree, max(-1.0, min(1.0, gcorr))


def compare_pair(watermarked: np.ndarray, candidate: np.ndarray) -> dict:
    """Score one (watermarked, candidate) pair."""
    p_dist = hamming(phash(watermarked), phash(candidate))
    d_dist = hamming(dhash(watermarked), dhash(candidate))
    s = ssim(watermarked, candidate)
    inlier, inlier8, block, gcorr = _agreement_metrics(watermarked,
                                                       candidate)
    ar_w, ar_c = aspect_ratio(watermarked), aspect_ratio(candidate)
    ar_diff = abs(ar_w - ar_c) / max(ar_w, 1e-9)
    aspect_ok = ar_diff <= ASPECT_TOL
    # Combined confidence: hashes (scene identity), SSIM (structure),
    # pixel agreement + gradient correlation (same-photo proof).
    p_score = 1.0 - p_dist / 64.0
    d_score = 1.0 - d_dist / 64.0
    s_score = max(0.0, s)
    confidence = (0.20 * p_score + 0.10 * d_score + 0.20 * s_score
                  + 0.15 * inlier + 0.20 * block
                  + 0.15 * max(0.0, gcorr))
    # pHash is a soft gate: a wide banner shifts low frequencies, so a
    # true pair can reach ~20. Decisive pixel agreement overrides it;
    # the hard cap still rejects unrelated scenes.
    phash_ok = p_dist <= PHASH_MAX_DIST or (
        p_dist <= PHASH_HARD_MAX and inlier >= 0.87 and s >= 0.85)
    offer = bool(aspect_ok and phash_ok
                 and d_dist <= DHASH_MAX_DIST and s >= SSIM_MIN
                 and inlier >= INLIER_MIN and inlier8 >= INLIER8_MIN
                 and block >= BLOCK_MIN and gcorr >= GCORR_MIN
                 and confidence >= CONFIDENCE_MIN)
    return {
        "phash_dist": int(p_dist),
        "dhash_dist": int(d_dist),
        "ssim": round(float(s), 4),
        "inlier": round(float(inlier), 4),
        "inlier8": round(float(inlier8), 4),
        "block": round(float(block), 4),
        "gcorr": round(float(gcorr), 4),
        "aspect_ok": bool(aspect_ok),
        "aspect_diff": round(float(ar_diff), 4),
        "confidence": round(float(confidence), 4),
        "offer": offer,
    }


def match_original(watermarked: np.ndarray, candidates) -> dict:
    """Find the best original candidate for a watermarked photo.

    ``candidates`` is an iterable of ``(candidate_id, bgr)`` pairs (a
    plain array is also accepted; its index becomes the id). Returns::

        {candidate_id, confidence, offer, aspect_ok, phash_dist,
         dhash_dist, ssim, reason, scores: [{candidate_id, ...}]}

    ``offer`` is True only when the best candidate clears every gate;
    a same-scene-but-wrong-aspect candidate returns offer=False with
    reason "aspect_mismatch" so the UI can explain instead of swapping
    in a distorted replacement.
    """
    scored = []
    for i, cand in enumerate(candidates or []):
        if isinstance(cand, tuple) and len(cand) == 2:
            cid, arr = cand
        else:
            cid, arr = i, cand
        if arr is None:
            continue
        try:
            sc = compare_pair(watermarked, arr)
        except Exception:
            continue
        sc["candidate_id"] = cid
        scored.append(sc)
    if not scored:
        return {"candidate_id": None, "confidence": 0.0, "offer": False,
                "aspect_ok": False, "phash_dist": None, "dhash_dist": None,
                "ssim": None, "inlier": None, "inlier8": None,
                "block": None, "gcorr": None,
                "reason": "no_candidates", "scores": []}
    scored.sort(key=lambda s: s["confidence"], reverse=True)
    best = scored[0]
    if best["offer"]:
        reason = "match"
    elif not best["aspect_ok"] and best["inlier"] >= INLIER_MIN \
            and best["ssim"] >= SSIM_MIN:
        reason = "aspect_mismatch"
    else:
        reason = "no_match"
    return {"candidate_id": best["candidate_id"],
            "confidence": best["confidence"], "offer": best["offer"],
            "aspect_ok": best["aspect_ok"],
            "phash_dist": best["phash_dist"],
            "dhash_dist": best["dhash_dist"], "ssim": best["ssim"],
            "inlier": best["inlier"], "inlier8": best["inlier8"],
            "block": best["block"], "gcorr": best["gcorr"],
            "reason": reason, "scores": scored}
