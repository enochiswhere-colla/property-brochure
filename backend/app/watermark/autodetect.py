from __future__ import annotations

from dataclasses import dataclass, field

import os
import time

import cv2
import numpy as np


@dataclass
class Region:
    x: int
    y: int
    w: int
    h: int
    kind: str  # "text" or "logo"
    confidence: float
    fill_box: bool = False
    polygon: np.ndarray | None = None  # optional contour to fill exactly (e.g. round badge)

    def as_dict(self) -> dict:
        return {
            "x": int(self.x),
            "y": int(self.y),
            "w": int(self.w),
            "h": int(self.h),
            "type": self.kind,
            "confidence": round(float(self.confidence), 3),
        }


@dataclass
class DetectionResult:
    mask: np.ndarray
    regions: list[Region] = field(default_factory=list)
    confidence: float = 0.0
    detected: bool = False
    coverage: float = 0.0

    def classification_evidence(self) -> dict:
        """Structured per-image classification evidence for the service
        layer: region kinds with confidences, text-hit count, and the
        generic category. Template matches (own branding / known
        platform marks) are layered on top by build_classification;
        the generic detector alone never claims own-branding."""
        kinds: dict[str, dict] = {}
        for r in self.regions:
            k = kinds.setdefault(r.kind, {"count": 0, "max_confidence": 0.0})
            k["count"] += 1
            k["max_confidence"] = max(k["max_confidence"], round(float(r.confidence), 3))
        if not self.detected:
            category, basis = "clean_candidate", "no_detection"
        elif float(self.confidence) >= 0.60:
            category, basis = "platform_watermark", "generic_detection"
        else:
            category, basis = "uncertain", "weak_detection"
        return {
            "category": category,
            "basis": basis,
            "region_kinds": kinds,
            "region_count": len(self.regions),
            "text_hits": kinds.get("text", {}).get("count", 0),
            "template_matches": [],
            "detection_confidence": round(float(self.confidence), 3),
            "coverage": round(float(self.coverage), 4),
        }

    def as_dict(self) -> dict:
        return {
            "detected": bool(self.detected),
            "confidence": round(float(self.confidence), 3),
            "coverage": round(float(self.coverage), 4),
            "regions": [r.as_dict() for r in self.regions],
            "classification": self.classification_evidence(),
        }


def build_classification(detection: DetectionResult,
                         template_matches: list[dict] | None = None,
                         verified_clean: bool | None = None) -> dict:
    """Combine generic detection evidence with exact-template matches
    into the per-image classification the service layer consumes.

    Categories: ``own_branding`` (matches the user's own/old-logo
    template), ``platform_watermark`` (known platform template or a
    confident generic mark that is not the user's own), ``uncertain``
    (weak evidence -> manual review), ``clean``.

    Honesty rule: ``clean`` is only returned when nothing was detected
    AND the caller confirms a remnant/suspect verification passed
    (verified_clean=True). Without that confirmation the category
    stays ``clean_candidate`` so a watermarked image is never
    reported clean on detection absence alone."""
    ev = detection.classification_evidence()
    matches = list(template_matches or [])
    ev["template_matches"] = matches
    own = [m for m in matches if m.get("own")]
    known = [m for m in matches if not m.get("own")]
    if own:
        ev["category"], ev["basis"] = "own_branding", "own_template_match"
    elif known:
        ev["category"], ev["basis"] = "platform_watermark", "known_template_match"
    elif ev["category"] == "clean_candidate" and verified_clean:
        ev["category"], ev["basis"] = "clean", "no_detection_verified"
    ev["verified_clean"] = bool(verified_clean) if verified_clean is not None else None
    return ev


def _odd(n: int) -> int:
    n = max(3, int(n))
    return n if n % 2 == 1 else n + 1


def _merge_boxes(boxes: list[tuple[int, int, int, int]], gap: int) -> list[tuple[int, int, int, int]]:
    merged: list[tuple[int, int, int, int]] = []
    for box in boxes:
        x, y, w, h = box
        changed = True
        while changed:
            changed = False
            rest = []
            for other in merged:
                ox, oy, ow, oh = other
                overlap = not (x + w + gap < ox or ox + ow + gap < x or y + h + gap < oy or oy + oh + gap < y)
                if overlap:
                    nx, ny = min(x, ox), min(y, oy)
                    x2, y2 = max(x + w, ox + ow), max(y + h, oy + oh)
                    x, y, w, h = nx, ny, x2 - nx, y2 - ny
                    changed = True
                else:
                    rest.append(other)
            merged = rest
        merged.append((x, y, w, h))
    return merged


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    return inter / float(aw * ah + bw * bh - inter)


def _components(binary: np.ndarray) -> list[dict]:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    comps = []
    for i in range(1, count):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if area <= 0:
            continue
        comps.append({"label": i, "x": x, "y": y, "w": w, "h": h, "area": area, "labels": labels})
    return comps


def _text_stroke_candidates(bgr: np.ndarray) -> tuple[np.ndarray, list[dict]]:
    """Find text-like strokes (watermark lettering) without needing OCR."""
    h, w = bgr.shape[:2]
    area_img = h * w
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 3)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    # Semi-transparent white/gray watermarks raise value and lower saturation locally.
    whiteness = np.clip(hsv[:, :, 2].astype(np.int16) - hsv[:, :, 1].astype(np.int16), 0, 255).astype(np.uint8)
    k = _odd(min(h, w) / 40)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    responses = [
        (cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel), 9.0),
        (cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel), 9.0),
        (cv2.morphologyEx(whiteness, cv2.MORPH_TOPHAT, kernel), 7.0),
    ]
    # Coloured lettering (red/orange logos) can be invisible in gray
    # but stands out in saturation (red text on green grass). One
    # saturation pair replaces six per-channel morphology passes
    # (Track L speed; alpha-text/flat passes cover colour marks).
    responses.append((cv2.morphologyEx(hsv[:, :, 1], cv2.MORPH_TOPHAT, kernel), 28.0))
    responses.append((cv2.morphologyEx(hsv[:, :, 1], cv2.MORPH_BLACKHAT, kernel), 28.0))

    binary = np.zeros((h, w), dtype=np.uint8)
    for resp, floor in responses:
        # Otsu on the response, with a floor so faint texture does not flood in.
        otsu, _ = cv2.threshold(resp, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        # Otsu alone is too strict for faint letter parts; cluster scoring rejects the extra noise.
        thr = max(floor, float(otsu) * 0.55)
        binary = cv2.bitwise_or(binary, np.where(resp > thr, 255, 0).astype(np.uint8))

    # MSER catches stable letter blobs that morphology can miss on busy backgrounds.
    try:
        mser = cv2.MSER_create(5, max(20, area_img // 20000), max(200, area_img // 80))
        for src in (gray, 255 - gray):
            regions, _ = mser.detectRegions(src)
            for pts in regions:
                if len(pts) < 12:
                    continue
                x, y, bw, bh = cv2.boundingRect(pts.reshape(-1, 1, 2))
                if bh < 0.006 * h or bh > 0.12 * h or bw > 0.22 * w:
                    continue
                # Solid rectangles (windows, panels) are scene parts, not letter strokes.
                fill_ratio = len(pts) / float(bw * bh)
                if fill_ratio > 0.82:
                    continue
                binary[pts[:, 1], pts[:, 0]] = 255
    except Exception:
        pass

    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    comps = []
    for c in _components(binary):
        x, y, bw, bh, area = c["x"], c["y"], c["w"], c["h"], c["area"]
        if area < max(18, area_img * 0.00002) or area > area_img * 0.025:
            continue
        if bh < 0.006 * h or bh > 0.15 * h:
            continue
        if bw < 0.003 * w or bw > 0.48 * w:
            continue
        aspect = bw / max(1, bh)
        if aspect < 0.07 or aspect > 14:
            continue
        extent = area / float(bw * bh)
        if extent < 0.12 or extent > 0.97:
            continue
        # Big solid-ish blobs are usually scene parts (windows/panels) merged with letters.
        if area > area_img * 0.006 and extent > 0.62:
            continue
        comps.append(c)
    return binary, comps


def _score_text_cluster(bgr: np.ndarray, binary: np.ndarray, comps: list[dict], box: tuple[int, int, int, int]) -> float:
    h, w = bgr.shape[:2]
    x, y, bw, bh = box
    if bw > 0.96 * w or bh > 0.45 * h:
        return 0.0
    labels = comps[0]["labels"]
    # ROI-only stroke map (Track L): cluster comps live inside the
    # box; full-frame hsv/stroke per cluster dominated text cost.
    stroke = np.zeros((bh, bw), dtype=np.uint8)
    for c in comps:
        cx0, cy0 = max(0, c["x"] - x), max(0, c["y"] - y)
        cx1, cy1 = min(bw, c["x"] + c["w"] - x), min(bh, c["y"] + c["h"] - y)
        if cx1 <= cx0 or cy1 <= cy0:
            continue
        sub = labels[y + cy0 : y + cy1, x + cx0 : x + cx1]
        stroke[cy0:cy1, cx0:cx1][sub == c["label"]] = 255
    stroke_in_box = stroke
    if not np.any(stroke_in_box):
        return 0.0
    n = len(comps)
    count_score = min(1.0, n / 5.0)
    heights = np.array([c["h"] for c in comps], dtype=np.float32)
    height_consistency = 1.0 - min(1.0, float(np.std(heights) / max(1.0, np.mean(heights))))
    _hsv_box = cv2.cvtColor(bgr[y : y + bh, x : x + bw], cv2.COLOR_BGR2HSV)
    sat = float(np.mean(_hsv_box[:, :, 1][stroke > 0])) if np.any(stroke) else 255.0
    low_sat_score = 1.0 - min(1.0, sat / 160.0)  # watermarks are often gray/white/black
    # Coloured watermark lettering is saturated but shares one uniform colour
    # that stands out from its background; texture strokes share the
    # background's own colour, so uniformity only counts when separated.
    uniformity_score = 0.0
    if np.count_nonzero(stroke) > 50:
        colour_std = float(np.mean(np.std(bgr[y : y + bh, x : x + bw][stroke > 0].astype(np.float32), axis=0)))
        uniformity_score = 1.0 - min(1.0, colour_std / 65.0)
    x0, y0 = max(0, x - bw // 5), max(0, y - bh // 5)
    x1, y1 = min(w, x + bw + bw // 5), min(h, y + bh + bh // 5)
    _stroke_big = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
    _stroke_big[y - y0 : y - y0 + bh, x - x0 : x - x0 + bw] = stroke
    bg_pixels = bgr[y0:y1, x0:x1][_stroke_big == 0]
    stroke_pixels = bgr[y : y + bh, x : x + bw][stroke > 0]
    bg_dist = 0.0
    if len(bg_pixels) > 100 and len(stroke_pixels) > 50:
        bg_dist = float(np.linalg.norm(np.mean(stroke_pixels, axis=0) - np.mean(bg_pixels, axis=0)))
    colour_score = max(low_sat_score, uniformity_score) if bg_dist >= 60 else low_sat_score
    extent = float(np.count_nonzero(stroke_in_box)) / float(bw * bh)
    stroke_shape_score = 1.0 if 0.04 <= extent <= 0.62 else 0.35
    area_frac = (bw * bh) / float(h * w)
    size_score = 1.0 if 0.0006 <= area_frac <= 0.30 else 0.4
    score = 0.30 * count_score + 0.20 * height_consistency + 0.20 * colour_score + 0.18 * stroke_shape_score + 0.12 * size_score
    # Solid blobs (clouds, suns, plain shapes) are not lettering: penalise filled components.
    mean_extent = float(np.mean([c["area"] / float(c["w"] * c["h"]) for c in comps]))
    if mean_extent > 0.75:
        score *= 0.45
    elif mean_extent > 0.68:
        score *= 0.75
    # Real text lines share a baseline; scattered blobs do not. The
    # baseline may be sloped (diagonal watermarks), so judge the residual
    # around the best-fit line through the letter centres, not the raw
    # spread of centre heights (which penalised every diagonal line).
    if n >= 3:
        x_centers = np.array([c["x"] + c["w"] / 2.0 for c in comps], dtype=np.float32)
        y_centers = np.array([c["y"] + c["h"] / 2.0 for c in comps], dtype=np.float32)
        if float(np.std(x_centers)) > 1.0:
            slope, intercept = np.polyfit(x_centers, y_centers, 1)
            residual = y_centers - (slope * x_centers + intercept)
            spread = float(np.std(residual))
        else:
            spread = float(np.std(y_centers))
        if spread > 0.9 * float(np.mean(heights)):
            score *= 0.7
    return float(max(0.0, min(1.0, score)))


def _detect_text_lines(bgr: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    """Edge-based text-line finder: catches faint lettering that stroke thresholds miss."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    close_w = max(9, w // 70)
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (close_w, 3)))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    edge_comps = _components(edges)
    stroke_mask = np.zeros((h, w), dtype=np.uint8)
    regions: list[Region] = []
    for contour in contours:
        x, y, bw, bh = cv2.boundingRect(contour)
        if bh < 0.018 * h or bh > 0.16 * h or bw < 0.06 * w or bw > 0.96 * w:
            continue
        if bw / max(1, bh) < 2.2:
            continue
        members = [
            c for c in edge_comps
            if c["x"] >= x - 2 and c["y"] >= y - 2 and c["x"] + c["w"] <= x + bw + 2 and c["y"] + c["h"] <= y + bh + 2
            and c["w"] < 0.30 * bw and 0.25 * bh <= c["h"] <= 1.25 * bh and c["area"] >= 6
        ]
        if len(members) < 5:
            continue
        # Window/door frames contribute only thin vertical bars as
        # members; letter edges have varied, wider aspects.
        if float(np.median([c["w"] / max(1, c["h"]) for c in members])) < 0.12:
            continue
        heights = np.array([c["h"] for c in members], dtype=np.float32)
        consistency = 1.0 - min(1.0, float(np.std(heights) / max(1.0, np.mean(heights))))
        y_centers = np.array([c["y"] + c["h"] / 2.0 for c in members], dtype=np.float32)
        baseline = 1.0 - min(1.0, float(np.std(y_centers)) / max(1.0, 0.9 * float(np.mean(heights))))
        edge_density = float(np.count_nonzero(edges[y : y + bh, x : x + bw])) / float(bw * bh)
        count_score = min(1.0, len(members) / 10.0)
        score = 0.34 * count_score + 0.24 * consistency + 0.24 * baseline + 0.18 * min(1.0, edge_density / 0.14)
        if score < 0.55:
            continue
        regions.append(Region(x, y, bw, bh, "text", float(score), fill_box=False))
        # Fill letter shapes by dilating their edges inside the line box.
        box_edges = np.zeros((h, w), dtype=np.uint8)
        box_edges[y : y + bh, x : x + bw] = edges[y : y + bh, x : x + bw]
        dil = _odd(bh / 3)
        filled = cv2.dilate(box_edges, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dil, dil)), iterations=1)
        filled = cv2.morphologyEx(filled, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, close_w // 2), 3)))
        stroke_mask = cv2.bitwise_or(stroke_mask, filled)
    return stroke_mask, regions


def _fill_small_holes(crop: np.ndarray, max_frac: float = 0.02) -> np.ndarray:
    """Fill tiny enclosed holes (letter counters) without filling windows/panels."""
    inv = np.where(crop > 0, 0, 255).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    out = crop.copy()
    limit = max(30, int(crop.size * max_frac))
    for i in range(1, count):
        x, y, w, h, area = [int(v) for v in stats[i]]
        touches_border = x == 0 or y == 0 or x + w >= crop.shape[1] or y + h >= crop.shape[0]
        if not touches_border and area <= limit:
            out[labels == i] = 255
    return out


def _cluster_components(comps: list[dict], gap: int) -> list[tuple[int, int, int, int]]:
    """Group strokes into letter clusters: neighbours must share a baseline
    and a similar height, so scene texture cannot bridge lines together."""
    n = len(comps)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        a = comps[i]
        yca = a["y"] + a["h"] / 2.0
        for j in range(i + 1, n):
            b = comps[j]
            if a["x"] + a["w"] < b["x"]:
                xgap = b["x"] - (a["x"] + a["w"])
            elif b["x"] + b["w"] < a["x"]:
                xgap = a["x"] - (b["x"] + b["w"])
            else:
                xgap = 0
            if xgap > gap:
                continue
            # Neighbouring letters on a sloped baseline differ in centre
            # height by slope * centre distance; allow that offset so
            # diagonal lines can chain letter-to-letter (a flat-baseline
            # rule broke every diagonal line into single letters).
            dx_center = abs((a["x"] + a["w"] / 2.0) - (b["x"] + b["w"] / 2.0))
            if abs(yca - (b["y"] + b["h"] / 2.0)) > 0.7 * max(a["h"], b["h"]) + 0.75 * dx_center:
                continue
            ratio = a["h"] / max(1, b["h"])
            if ratio < 0.35 or ratio > 2.8:
                continue
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[ri] = rj
    groups: dict[int, list[dict]] = {}
    for i, c in enumerate(comps):
        groups.setdefault(find(i), []).append(c)
    boxes = []
    for members in groups.values():
        x0 = min(c["x"] for c in members)
        y0 = min(c["y"] for c in members)
        x1 = max(c["x"] + c["w"] for c in members)
        y1 = max(c["y"] + c["h"] for c in members)
        boxes.append((x0, y0, x1 - x0, y1 - y0))
    return boxes


def _text_alpha_ok(bgr: np.ndarray, box: tuple[int, int, int, int], binary: np.ndarray) -> bool:
    """Alpha-model discipline for a text cluster's stroke pixels.

    Lettering is one alpha model over the scene (tight alpha,
    deviations pointing one way toward W). Foliage/texture stroke
    bands are scene edges between scene colours: alpha scatters
    and deviation directions cancel.
    """
    h, w = bgr.shape[:2]
    x, y, bw, bh = box
    sm_t = cv2.bilateralFilter(bgr, 5, 40, 40)
    box_mask_t = np.zeros((h, w), dtype=np.uint8)
    box_mask_t[y : y + bh, x : x + bw] = 255
    bg_t = _inpaint_bg(sm_t, cv2.dilate(box_mask_t, np.ones((21, 21), np.uint8)), dilate_px=1)
    stroke_t = cv2.bitwise_and(binary, box_mask_t)
    fit_t = _fit_alpha_model(sm_t, bg_t, stroke_t)
    if fit_t is None:
        return False
    alpha_t, den_t = _alpha_estimate(sm_t, bg_t, fit_t["W"])
    dev_t = np.max(np.abs(sm_t.astype(np.float32) - bg_t.astype(np.float32)), axis=2)
    meas_t = (stroke_t > 0) & (den_t > 400.0) & (dev_t > 5.0)
    if np.count_nonzero(meas_t) < 80:
        return False
    pred_t = bg_t.astype(np.float32) + np.clip(alpha_t, 0, 1)[..., None] * (fit_t["W"].astype(np.float32) - bg_t.astype(np.float32))
    resid_t = np.max(np.abs(sm_t.astype(np.float32) - pred_t), axis=2)
    frac_t = float(np.mean((np.abs(alpha_t[meas_t] - fit_t["a"]) <= 0.12) & (resid_t[meas_t] < 14.0)))
    if frac_t < 0.50:
        return False
    dev_vec_t = sm_t[meas_t].astype(np.float32) - bg_t[meas_t].astype(np.float32)
    norms_t = np.linalg.norm(dev_vec_t, axis=1)
    keep_t = norms_t > 6.0
    if np.count_nonzero(keep_t) >= 50:
        unit_t = dev_vec_t[keep_t] / norms_t[keep_t][:, None]
        resultant_t = float(np.linalg.norm(np.mean(unit_t, axis=0)))
        if resultant_t < 0.55:
            return False
    return True


def _detect_text_regions(bgr: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    h, w = bgr.shape[:2]
    binary, comps = _text_stroke_candidates(bgr)
    if not comps:
        return np.zeros((h, w), dtype=np.uint8), []
    gap = max(14, int(min(h, w) * 0.035))
    boxes = [(c["x"], c["y"], c["w"], c["h"]) for c in comps]
    clusters = _merge_boxes(boxes, gap=gap)
    # A tiled watermark's strokes bridge into one image-sized merged box,
    # which the cluster scorer then rejects wholesale. Split any oversized
    # merged box back into baseline-consistent letter clusters.
    split_clusters: list[tuple[int, int, int, int]] = []
    for box in clusters:
        x, y, bw, bh = box
        if bw > 0.96 * w or bh > 0.45 * h:
            members = [c for c in comps if c["x"] >= x - 2 and c["y"] >= y - 2 and c["x"] + c["w"] <= x + bw + 2 and c["y"] + c["h"] <= y + bh + 2]
            sub = _cluster_components(members, gap=gap) if len(members) >= 2 else []
            split_clusters.extend(sub if sub else [box])
        else:
            split_clusters.append(box)
    clusters = split_clusters
    labels = comps[0]["labels"]
    stroke_mask = np.zeros((h, w), dtype=np.uint8)
    regions: list[Region] = []
    rejected: list[tuple[tuple[int, int, int, int], float]] = []
    for box in clusters:
        x, y, bw, bh = box
        members = [c for c in comps if c["x"] >= x - 2 and c["y"] >= y - 2 and c["x"] + c["w"] <= x + bw + 2 and c["y"] + c["h"] <= y + bh + 2]
        if not members:
            continue
        if len(members) < 2:
            continue  # lone blobs are scene objects far more often than watermark letters
        if bw < max(12, 0.012 * w):
            continue  # narrow scene edges (door/wall joins) are not lettering
        med_h = float(np.median([c["h"] for c in members]))
        if med_h < 0.024 * h:
            # Letters chained with small texture fragments drag the
            # median down; retry with the letter-sized subset.
            tall = [c for c in members if c["h"] >= 0.024 * h]
            if len(tall) < 3:
                continue  # tiny texture fragments, below plausible letter height
            # Keep the dominant text row: tall texture comps elsewhere
            # in the box would stretch it over the whole scene area.
            med_h_t = float(np.median([c["h"] for c in tall]))
            rows_t: list[list[dict]] = []
            for c in sorted(tall, key=lambda c: c["y"] + c["h"] / 2.0):
                yc = c["y"] + c["h"] / 2.0
                placed = False
                for row in rows_t:
                    if abs(yc - float(np.median([m["y"] + m["h"] / 2.0 for m in row]))) < 0.6 * med_h_t:
                        row.append(c)
                        placed = True
                        break
                if not placed:
                    rows_t.append([c])
            best_row = max(rows_t, key=len)
            if len(best_row) >= 3:
                tall = best_row
            members = tall
            x0 = min(c["x"] for c in members)
            y0 = min(c["y"] for c in members)
            x1 = max(c["x"] + c["w"] for c in members)
            y1 = max(c["y"] + c["h"] for c in members)
            box = (x0, y0, x1 - x0, y1 - y0)
            x, y, bw, bh = box
            med_h = float(np.median([c["h"] for c in members]))
        if bh > 4.5 * med_h:
            continue  # members scattered over a tall box: texture, not a text line
        # Architecture grids (window panes, bricks) repeat identical
        # members in aligned columns. Drop the identical grid units
        # and score what remains (letters chained into the grid
        # cluster survive), instead of rejecting the whole cluster.
        if len(members) >= 6:
            mean_w = float(np.mean([c["w"] for c in members]))
            order = sorted(range(len(members)), key=lambda i: members[i]["x"] + members[i]["w"] / 2.0)
            xcs = [members[i]["x"] + members[i]["w"] / 2.0 for i in order]
            col_groups: list[list[int]] = []
            used = [False] * len(xcs)
            for i, xc in enumerate(xcs):
                if used[i]:
                    continue
                group = [j for j in range(i, len(xcs)) if abs(xcs[j] - xc) < 0.3 * mean_w]
                for j in group:
                    used[j] = True
                if len(group) >= 2:
                    col_groups.append([order[j] for j in group])
            if len(col_groups) >= 3:
                col_members = [members[i] for g in col_groups for i in g]
                modal_w = float(np.median([c["w"] for c in col_members]))
                modal_h = float(np.median([c["h"] for c in col_members]))
                grid_units = {
                    id(c)
                    for c in col_members
                    if abs(c["w"] - modal_w) < 0.25 * modal_w and abs(c["h"] - modal_h) < 0.25 * modal_h
                }
                remaining = [c for c in members if id(c) not in grid_units]
                if len(remaining) < 3:
                    continue
                members = remaining
                x0 = min(c["x"] for c in members)
                y0 = min(c["y"] for c in members)
                x1 = max(c["x"] + c["w"] for c in members)
                y1 = max(c["y"] + c["h"] for c in members)
                box = (x0, y0, x1 - x0, y1 - y0)
                x, y, bw, bh = box
        # Texture veins/grooves form long thin strokes; letter strokes
        # are compact. A cluster of mostly long-thin members is texture.
        if float(np.median([c["w"] / max(1, c["h"]) for c in members])) > 3.2:
            continue
        score = _score_text_cluster(bgr, binary, members, box)
        threshold = 0.56 if len(members) >= 3 else 0.70
        if score < threshold:
            if score >= 0.42 and len(members) >= 3:
                rejected.append((box, score))
            continue
        if not _text_alpha_ok(bgr, box, binary):
            continue
        in_corner = (x < 0.30 * w or x + bw > 0.70 * w) and (y < 0.24 * h or y + bh > 0.76 * h)
        regions.append(Region(x, y, bw, bh, "logo" if in_corner else "text", score, fill_box=in_corner))
        # Use every stroke response inside the confirmed line box, not only the
        # components that formed the cluster — faint letter parts often sit there.
        crop = binary[y : y + bh, x : x + bw]
        stroke_mask[y : y + bh, x : x + bw] = cv2.bitwise_or(
            stroke_mask[y : y + bh, x : x + bw], _fill_small_holes(crop)
        )
    # Second pass: tiled/repeated watermarks share one letter height. A
    # borderline cluster at that same height is likely another tile whose
    # letters fragmented over a busy background.
    if regions and rejected:
        median_h = float(np.median([r.h for r in regions]))
        for (x, y, bw, bh), score in rejected:
            if not (0.7 * median_h <= bh <= 1.45 * median_h):
                continue
            if any(_iou((x, y, bw, bh), (r.x, r.y, r.w, r.h)) > 0.3 for r in regions):
                continue
            in_corner = (x < 0.30 * w or x + bw > 0.70 * w) and (y < 0.24 * h or y + bh > 0.76 * h)
            regions.append(Region(x, y, bw, bh, "logo" if in_corner else "text", score, fill_box=in_corner))
            crop = binary[y : y + bh, x : x + bw]
            stroke_mask[y : y + bh, x : x + bw] = cv2.bitwise_or(
                stroke_mask[y : y + bh, x : x + bw], _fill_small_holes(crop)
            )
    _line_mask, line_regions = _detect_text_lines(bgr)
    for region in line_regions:
        box = (region.x, region.y, region.w, region.h)
        if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.35 for r in regions):
            continue
        regions.append(region)
        crop = binary[region.y : region.y + region.h, region.x : region.x + region.w]
        stroke_mask[region.y : region.y + region.h, region.x : region.x + region.w] = cv2.bitwise_or(
            stroke_mask[region.y : region.y + region.h, region.x : region.x + region.w], _fill_small_holes(crop)
        )
    return stroke_mask, regions


def _box_boundary_sides(bgr: np.ndarray, x: int, y: int, bw: int, bh: int) -> int:
    """How many box sides show a real colour step across the boundary.

    A badge/logo plate steps against the scene on (almost) every side.
    A scene area mistaken for a logo (marble floor, sky) steps on at
    most one side — the horizon/floor line — while its other sides are
    image edges or scene continuing unchanged.
    """
    h, w = bgr.shape[:2]
    sides = 0
    strip = 3
    checks = []
    if y >= strip:
        checks.append((bgr[y : y + strip, x : x + bw], bgr[y - strip : y, x : x + bw]))
    if y + bh + strip <= h:
        checks.append((bgr[y + bh - strip : y + bh, x : x + bw], bgr[y + bh : y + bh + strip, x : x + bw]))
    if x >= strip:
        checks.append((bgr[y : y + bh, x : x + strip], bgr[y : y + bh, x - strip : x]))
    if x + bw + strip <= w:
        checks.append((bgr[y : y + bh, x + bw - strip : x + bw], bgr[y : y + bh, x + bw : x + bw + strip]))
    for inside, outside in checks:
        if inside.size == 0 or outside.size == 0:
            continue
        step = float(np.linalg.norm(np.mean(inside.reshape(-1, 3), axis=0) - np.mean(outside.reshape(-1, 3), axis=0)))
        if step > 16.0:
            sides += 1
    return sides


def _inside_glyph_count(bgr: np.ndarray, x: int, y: int, bw: int, bh: int) -> int:
    """Letter/mark-like edge components strictly inside a box."""
    gray = cv2.cvtColor(bgr[y : y + bh, x : x + bw], cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    count = 0
    for c in _components(edges):
        if c["area"] < 15:
            continue
        if c["h"] < 0.12 * bh or c["h"] > 0.75 * bh:
            continue
        if c["w"] > 0.75 * bw:
            continue  # long frame/groove lines spanning the box, not glyphs
        aspect = c["w"] / max(1, c["h"])
        if aspect < 0.15 or aspect > 3.5:
            continue
        extent = c["area"] / float(c["w"] * c["h"])
        if extent < 0.14:
            continue  # hollow rectangle outlines (cushions, panels), not glyphs
        count += 1
    return count


def _detect_logo_regions(bgr: np.ndarray) -> list[Region]:
    h, w = bgr.shape[:2]
    area_img = h * w
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    edge_dil = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=1)

    zones = [
        (0, 0, int(0.36 * w), int(0.28 * h)),
        (int(0.64 * w), 0, w, int(0.28 * h)),
        (0, int(0.72 * h), int(0.36 * w), h),
        (int(0.64 * w), int(0.72 * h), w, h),
        (0, int(0.80 * h), w, h),
        (0, 0, w, int(0.20 * h)),
    ]
    candidates: list[Region] = []
    for zx0, zy0, zx1, zy1 in zones:
        zone_edges = edge_dil[zy0:zy1, zx0:zx1]
        contours, _ = cv2.findContours(zone_edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            x += zx0
            y += zy0
            area = bw * bh
            if area < area_img * 0.0015 or area > area_img * 0.11:
                continue
            if bw < 0.025 * w or bw > 0.45 * w or bh < 0.015 * h or bh > 0.32 * h:
                continue
            aspect = bw / max(1, bh)
            if aspect < 0.2 or aspect > 9:
                continue
            box_edges = edges[y : y + bh, x : x + bw]
            edge_density = float(np.count_nonzero(box_edges)) / float(area)
            if edge_density < 0.035:
                continue
            crop = bgr[y : y + bh, x : x + bw]
            sat_mean = float(np.mean(hsv[y : y + bh, x : x + bw, 1]))
            color_std = float(np.mean(np.std(crop.reshape(-1, 3), axis=0)))
            # Distinctness vs the ring just outside the box (badges/logos stand out from the scene).
            pad = max(6, int(min(h, w) * 0.02))
            rx0, ry0 = max(0, x - pad), max(0, y - pad)
            rx1, ry1 = min(w, x + bw + pad), min(h, y + bh + pad)
            ring_mask = np.ones((ry1 - ry0, rx1 - rx0), dtype=bool)
            ring_mask[y - ry0 : y - ry0 + bh, x - rx0 : x - rx0 + bw] = False
            ring = bgr[ry0:ry1, rx0:rx1][ring_mask]
            distinct = 0.0
            if len(ring):
                distinct = float(np.linalg.norm(np.mean(crop.reshape(-1, 3), axis=0) - np.mean(ring, axis=0)))
            edge_score = min(1.0, edge_density / 0.16)
            distinct_score = min(1.0, distinct / 70.0)
            color_score = min(1.0, max(sat_mean / 140.0, color_std / 55.0))
            edge_dist = min(x, y, w - (x + bw), h - (y + bh))
            corner_score = 1.0 - min(1.0, edge_dist / max(1.0, 0.10 * min(h, w)))
            score = 0.34 * edge_score + 0.28 * distinct_score + 0.20 * color_score + 0.18 * corner_score
            # Round scene objects (sun, ball, wheel) are not logos unless they carry lettering.
            perimeter = cv2.arcLength(contour, True)
            circularity = 4.0 * np.pi * cv2.contourArea(contour) / max(1.0, perimeter * perimeter)
            if circularity > 0.82 and 0.75 < aspect < 1.33:
                ix0, iy0 = x + bw // 4, y + bh // 4
                ix1, iy1 = x + 3 * bw // 4, y + 3 * bh // 4
                inner_density = float(np.count_nonzero(edges[iy0:iy1, ix0:ix1])) / max(1.0, float((ix1 - ix0) * (iy1 - iy0)))
                if inner_density < 0.02:
                    continue  # solid disk with nothing inside: scene object, not a logo
                score *= 0.7
            # A fill-the-box logo must hug an image edge/corner; mid-image
            # product corners and panels are scene parts, not logos. Centred
            # badges are handled by the overlay-shape pass instead.
            touches_edge = x < 0.05 * w or x + bw > 0.95 * w or y < 0.05 * h or y + bh > 0.95 * h
            in_edge_band = y + bh < 0.22 * h or y > 0.78 * h
            if edge_dist > 0.12 * min(h, w) and not touches_edge and not in_edge_band:
                continue
            if score >= 0.55:
                # Suppress bright flat scene areas (floor, sky) that the
                # edge/colour cues mistake for logos: a real plate steps
                # against the scene on at least two sides, or carries
                # lettering inside. A flat bright interior with neither
                # is scene, not a watermark.
                sides = _box_boundary_sides(bgr, x, y, bw, bh)
                glyphs = _inside_glyph_count(bgr, x, y, bw, bh)
                bright_flat = float(np.mean(crop)) > 195.0 and color_std < 20.0
                if bright_flat and sides < 2 and glyphs < 2:
                    continue
                if bright_flat and glyphs < 2 and sides < 3:
                    continue
                # Window/door frames draw edge lines spanning the whole
                # box; a badge plate's interior marks do not span it.
                spanning = any(
                    c["area"] >= 20
                    and (c["w"] > 0.85 * bw or c["h"] > 0.85 * bh)
                    and c["area"] / float(c["w"] * c["h"]) < 0.2
                    for c in _components(edges[y : y + bh, x : x + bw])
                )
                if spanning and glyphs < 3:
                    continue
                candidates.append(Region(x, y, bw, bh, "logo", float(score), fill_box=True))

    # Merge overlapping logo candidates, keeping the strongest.
    candidates.sort(key=lambda r: r.confidence, reverse=True)
    kept: list[Region] = []
    for cand in candidates:
        box = (cand.x, cand.y, cand.w, cand.h)
        if any(_iou(box, (k.x, k.y, k.w, k.h)) > 0.30 for k in kept):
            continue
        kept.append(cand)
    # Architecture repeats: four or more similar-size candidates in
    # aligned rows are windows/panels, not logos.
    if len(kept) >= 4:
        grid_like: set[int] = set()
        for i, a in enumerate(kept):
            group = [
                j
                for j, b in enumerate(kept)
                if abs(b.w - a.w) < 0.3 * a.w and abs(b.h - a.h) < 0.3 * a.h
            ]
            if len(group) >= 4:
                rows = {round((kept[j].y + kept[j].h / 2.0) / max(1.0, 0.5 * a.h)) for j in group}
                cols = {round((kept[j].x + kept[j].w / 2.0) / max(1.0, 0.5 * a.w)) for j in group}
                if len(rows) >= 2 or len(cols) >= 3:
                    grid_like.update(group)
        kept = [r for i, r in enumerate(kept) if i not in grid_like]
    return kept[:6]


def _alpha_slope_ok(bgr: np.ndarray, box: tuple[int, int, int, int], pixel_mask: np.ndarray) -> bool:
    """Verify a candidate text box behaves like an alpha-blended overlay.

    Watermark pixels satisfy I = (1-a)*B + a*W, so I tracks the local
    background B with slope (1-a). Scene-edge pixels (window frames)
    step between two scene colours: I does not track B that way.
    """
    h, w = bgr.shape[:2]
    x, y, bw, bh = box
    x0, y0 = max(0, x - 30), max(0, y - 30)
    x1, y1 = min(w, x + bw + 30), min(h, y + bh + 30)
    crop = bgr[y0:y1, x0:x1]
    bg = np.stack([cv2.medianBlur(crop[:, :, ch], 21) for ch in range(3)], axis=2)
    mask_crop = pixel_mask[y0:y1, x0:x1] > 0
    dev_crop = np.max(cv2.absdiff(crop, bg), axis=2)
    sel = mask_crop & (dev_crop > 10)
    if np.count_nonzero(sel) < 80:
        return False
    I_s = crop[sel].astype(np.float32)
    B_s = bg[sel].astype(np.float32)
    Bc = B_s - B_s.mean(axis=0, keepdims=True)
    Ic = I_s - I_s.mean(axis=0, keepdims=True)
    var_b = float(np.sum(Bc * Bc))
    if var_b < 1e-6:
        return False
    slope = float(np.sum(Ic * Bc)) / var_b
    a_est = 1.0 - slope
    if slope <= 0.08:
        # Opaque overlay: I is constant (the overlay colour) while B
        # varies; scene edges step between colours instead.
        resid_o = float(np.sqrt(np.mean((I_s - np.mean(I_s, axis=0)) ** 2)))
        dev_rms_o = float(np.sqrt(np.mean((I_s - B_s) ** 2)))
        return resid_o <= max(11.0, 0.42 * dev_rms_o)
    if not (0.05 <= a_est <= 0.95):
        return False
    W_est = np.mean(I_s - slope * B_s, axis=0) / max(a_est, 1e-6)
    if np.any(W_est < -25) or np.any(W_est > 280):
        return False
    pred = slope * B_s + a_est * W_est[None, :]
    resid = float(np.sqrt(np.mean((I_s - pred) ** 2)))
    dev_rms = float(np.sqrt(np.mean((I_s - B_s) ** 2)))
    return resid <= max(11.0, 0.42 * dev_rms)


def _colour_text_regions(bgr: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    """Lettering that stands out in colour from its local background.

    Uses max-channel distance from a blurred background estimate: coloured
    or white lettering scores high, while grass/brick texture (a slightly
    darker shade of the background itself) stays below the threshold.
    """
    h, w = bgr.shape[:2]
    area_img = h * w
    blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=max(4.0, min(h, w) / 60.0))
    diff = np.max(cv2.absdiff(bgr, blur), axis=2)
    # Semi-transparent lettering (alpha 0.2-0.35) deviates only 15-45
    # levels from its background; a 55-level floor made this pass blind
    # to exactly the hard cases. Cluster scoring gates the extra noise.
    binary = np.where(diff > 30, 255, 0).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    comps = []
    for c in _components(binary):
        x, y, bw, bh, area = c["x"], c["y"], c["w"], c["h"], c["area"]
        if area < max(18, area_img * 0.00002) or area > area_img * 0.025:
            continue
        if bh < 0.008 * h or bh > 0.15 * h or bw < 0.003 * w or bw > 0.48 * w:
            continue
        aspect = bw / max(1, bh)
        if aspect < 0.07 or aspect > 14:
            continue
        extent = area / float(bw * bh)
        if extent < 0.12 or extent > 0.97:
            continue
        comps.append(c)
    if not comps:
        return np.zeros((h, w), dtype=np.uint8), []
    gap = max(14, int(min(h, w) * 0.035))
    stroke_mask = np.zeros((h, w), dtype=np.uint8)
    regions: list[Region] = []
    for box in _cluster_components(comps, gap=gap):
        x, y, bw, bh = box
        members = [c for c in comps if c["x"] >= x - 2 and c["y"] >= y - 2 and c["x"] + c["w"] <= x + bw + 2 and c["y"] + c["h"] <= y + bh + 2]
        if len(members) < 3:
            continue
        # Lettering cut off by the top/bottom frame edge is scene
        # structure (railings, rooflines); watermark text sits inside
        # the frame or inside a banner strip.
        if y <= 1 or y + bh >= h - 1:
            continue
        if float(np.median([c["h"] for c in members])) < 0.024 * h:
            continue
        score = _score_text_cluster(bgr, binary, members, box)
        if score < 0.55:
            continue
        # Solid bars/rectangles (window frames) have near-full extent;
        # letter strokes do not.
        solid_frac = float(np.mean([c["area"] / float(c["w"] * c["h"]) > 0.75 for c in members]))
        if solid_frac > 0.6:
            continue
        if not _alpha_slope_ok(bgr, box, binary):
            continue
        if not _text_alpha_ok(bgr, box, binary):
            continue
        in_corner = (x < 0.30 * w or x + bw > 0.70 * w) and (y < 0.24 * h or y + bh > 0.76 * h)
        regions.append(Region(x, y, bw, bh, "logo" if in_corner else "text", float(score), fill_box=in_corner))
        crop = binary[y : y + bh, x : x + bw]
        stroke_mask[y : y + bh, x : x + bw] = cv2.bitwise_or(
            stroke_mask[y : y + bh, x : x + bw], _fill_small_holes(crop)
        )
    return stroke_mask, regions


def _edge_text_regions(bgr: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    """Lettering from its edges, with long scene lines removed first.

    House outlines, window frames and horizon lines are long straight
    edges; letter edges are short. Removing Hough line segments leaves
    letter fragments that cluster into lines — useful where lettering
    merges with scene edges in the stroke/colour passes (rotated text).
    """
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=90, minLineLength=120, maxLineGap=8)
    if lines is not None:
        # OpenCV 4 returns (N, 1, 4); OpenCV 5 returns (N, 4). Normalise so
        # detection works on either major version.
        for l in np.asarray(lines).reshape(-1, 4):
            cv2.line(edges, (int(l[0]), int(l[1])), (int(l[2]), int(l[3])), 0, 3)
    comps = []
    for c in _components(edges):
        if c["area"] < 15 or c["h"] < 0.008 * h or c["h"] > 0.15 * h or c["w"] < 0.003 * w or c["w"] > 0.48 * w:
            continue
        aspect = c["w"] / max(1, c["h"])
        if aspect < 0.07 or aspect > 14:
            continue
        comps.append(c)
    if not comps:
        return np.zeros((h, w), dtype=np.uint8), []
    gap = max(20, int(min(h, w) * 0.04))
    stroke_mask = np.zeros((h, w), dtype=np.uint8)
    regions: list[Region] = []
    for box in _cluster_components(comps, gap=gap):
        x, y, bw, bh = box
        members = [c for c in comps if c["x"] >= x - 2 and c["y"] >= y - 2 and c["x"] + c["w"] <= x + bw + 2 and c["y"] + c["h"] <= y + bh + 2]
        if len(members) < 3 or bw < 0.08 * w or bh > 0.16 * h:
            continue
        if y <= 1 or y + bh >= h - 1:
            continue
        score = _score_text_cluster(bgr, edges, members, box)
        if score < 0.60:
            continue
        # Window-frame edge clusters score like text; require the
        # box to behave like an alpha-blended overlay.
        box_dev = np.zeros((h, w), dtype=np.uint8)
        box_dev[y : y + bh, x : x + bw] = 255
        if not _alpha_slope_ok(bgr, box, box_dev):
            continue
        regions.append(Region(x, y, bw, bh, "text", float(score), fill_box=False))
        box_edges = np.zeros((h, w), dtype=np.uint8)
        box_edges[y : y + bh, x : x + bw] = edges[y : y + bh, x : x + bw]
        size = _odd(min(max(3, bh // 4), 15))
        filled = cv2.dilate(box_edges, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)), iterations=1)
        crop = _fill_small_holes(filled[y : y + bh, x : x + bw])
        stroke_mask[y : y + bh, x : x + bw] = cv2.bitwise_or(stroke_mask[y : y + bh, x : x + bw], crop)
    return stroke_mask, regions


def _detect_edge_strips(bgr: np.ndarray) -> list[Region]:
    """Full-width banner strips glued to the top/bottom edge (agency banners)."""
    h, w = bgr.shape[:2]
    regions: list[Region] = []
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    row_mean = np.mean(bgr.astype(np.float32), axis=1)  # (h, 3)
    for at_bottom in (True, False):
        # The strip boundary is the biggest row-to-row colour jump near the edge.
        max_strip = int(0.16 * h)
        smoothed = cv2.blur(row_mean.reshape(-1, 1, 3), (1, 5)).reshape(-1, 3)
        jumps = np.linalg.norm(np.diff(smoothed, axis=0), axis=1)
        if at_bottom:
            zone = jumps[h - max_strip : h - 4]
            if len(zone) == 0 or float(np.max(zone)) < 22:
                continue
            boundary = h - max_strip + int(np.argmax(zone)) + 1
            strip_h = h - boundary
        else:
            zone = jumps[4:max_strip]
            if len(zone) == 0 or float(np.max(zone)) < 22:
                continue
            boundary = 4 + int(np.argmax(zone)) + 1
            strip_h = boundary
        if strip_h < max(8, int(0.02 * h)):
            continue
        y0 = h - strip_h if at_bottom else 0
        strip = bgr[y0 : y0 + strip_h]
        # The strip colour must span most of the width, not just one object.
        col_mean = np.mean(strip.astype(np.float32), axis=0)
        overall = np.mean(col_mean, axis=0)
        consistent = float(np.mean(np.linalg.norm(col_mean - overall, axis=1) < 45))
        edge_density = float(np.count_nonzero(edges[y0 : y0 + strip_h])) / float(strip_h * w)
        # A banner plate is one dominant colour (+ lettering);
        # a scene band (grass strip with a badge over it) is a
        # mix of scene colours with no dominant plate colour.
        _q = (strip // 16).astype(np.int32)
        _qc = (_q[:, :, 0] << 8) | (_q[:, :, 1] << 4) | _q[:, :, 2]
        _vals, _counts = np.unique(_qc, return_counts=True)
        _dom_frac = float(_counts.max() / max(1, _qc.size))
        if consistent < 0.65 or edge_density < 0.004 or _dom_frac < 0.55:
            continue
        regions.append(Region(0, int(y0), int(w), int(strip_h), "logo", 0.85, fill_box=True))
    return regions


def _expand_text_to_overlay_shapes(bgr: np.ndarray, text_regions: list[Region]) -> list[Region]:
    """A centred translucent badge (round logo washed over the scene):
    expand its lettering to the whole badge.

    Evidence: lettering near the image centre whose background is bright
    and washed out (median value-minus-saturation >= 215) — a translucent
    white overlay raises the whole badge interior to near-white, while
    ordinary text watermarks sit on scene colours well below that. The
    badge is then masked as an ellipse around the lettering, sized from
    the lettering box; over-masking plain scene around a badge is safe
    for the cleaner, while leaving the badge ring behind is not.
    """
    h, w = bgr.shape[:2]
    if not text_regions:
        return []
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    whiteness = np.clip(hsv[:, :, 2].astype(np.int16) - hsv[:, :, 1].astype(np.int16), 0, 255).astype(np.float32)
    whiteness = cv2.GaussianBlur(whiteness, (5, 5), 0)
    shapes: list[Region] = []
    for r in text_regions:
        if r.confidence < 0.60 or r.w < 0.07 * w or r.w < 1.4 * r.h:
            continue
        cx, cy = r.x + r.w // 2, r.y + r.h // 2
        if not (0.22 * w <= cx <= 0.78 * w and 0.22 * h <= cy <= 0.78 * h):
            continue
        inner = float(np.median(whiteness[r.y : r.y + r.h, r.x : r.x + r.w]))
        # A translucent white badge lifts whiteness relative to the ring
        # just outside it; an absolute 215 floor missed badges over
        # mid-tone scenes (alpha 0.3 over a 150-gray wall reaches ~185).
        pad = max(6, int(0.3 * max(r.w, r.h)))
        rx0, ry0 = max(0, r.x - pad), max(0, r.y - pad)
        rx1, ry1 = min(w, r.x + r.w + pad), min(h, r.y + r.h + pad)
        ring_mask = np.ones((ry1 - ry0, rx1 - rx0), dtype=bool)
        ring_mask[r.y - ry0 : r.y - ry0 + r.h, r.x - rx0 : r.x - rx0 + r.w] = False
        ring_vals = whiteness[ry0:ry1, rx0:rx1][ring_mask]
        ring = float(np.median(ring_vals)) if len(ring_vals) else 0.0
        if inner < 215 and inner - ring < 24:
            continue
        rx, ry = int(1.35 * r.w), int(3.0 * r.h)
        x0, y0 = max(0, cx - rx), max(0, cy - ry)
        x1, y1 = min(w, cx + rx), min(h, cy + ry)
        if (x1 - x0) * (y1 - y0) > 0.12 * h * w:
            continue
        polygon = cv2.ellipse2Poly((cx, cy), (rx, ry), 0, 0, 360, 8).reshape(-1, 1, 2)
        shapes.append(
            Region(int(x0), int(y0), int(x1 - x0), int(y1 - y0), "logo", float(min(0.92, r.confidence + 0.08)), fill_box=False, polygon=polygon)
        )
    return shapes


def _detect_rotated_text(bgr: np.ndarray) -> tuple[np.ndarray, list[Region]]:
    """Diagonal watermarks: re-run text detection on ±28° rotations and map back."""
    h, w = bgr.shape[:2]
    mask_total = np.zeros((h, w), dtype=np.uint8)
    regions: list[Region] = []
    centre = (w / 2.0, h / 2.0)
    for angle in (25.0, -25.0, 38.0, -38.0):
        mat = cv2.getRotationMatrix2D(centre, angle, 1.0)
        rotated = cv2.warpAffine(bgr, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        rmask, rregions = _detect_text_regions(rotated)
        cmask, cregions = _colour_text_regions(rotated)
        emask, eregions = _edge_text_regions(rotated)
        rmask = cv2.bitwise_or(cv2.bitwise_or(rmask, cmask), emask)
        for region in cregions + eregions:
            box = (region.x, region.y, region.w, region.h)
            if not any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.35 for r in rregions):
                rregions.append(region)
        margin_x, margin_y = int(0.07 * w), int(0.07 * h)
        strong = []
        for r in rregions:
            if r.confidence < 0.60 or r.w < 0.10 * w or r.h > 0.14 * h:
                continue
            # Rotation smears the borders; ignore anything touching them.
            if r.x < margin_x or r.y < margin_y or r.x + r.w > w - margin_x or r.y + r.h > h - margin_y:
                continue
            # A watermark crosses varied scene; real label text sits on one
            # flat panel. Require varied background behind the lettering.
            box = rotated[r.y : r.y + r.h, r.x : r.x + r.w]
            strokes = rmask[r.y : r.y + r.h, r.x : r.x + r.w] > 0
            if np.count_nonzero(~strokes) < 100:
                continue
            bg_std = float(np.mean(np.std(box[~strokes].astype(np.float32), axis=0)))
            if bg_std < 22:
                continue
            # Diagonal scene lines (door grooves, roof edges) rotate into
            # long thin strokes; letter strokes stay compact.
            crop_comps = [c for c in _components(rmask[r.y : r.y + r.h, r.x : r.x + r.w]) if c["area"] >= 12]
            if crop_comps and float(np.median([c["w"] / max(1, c["h"]) for c in crop_comps])) > 3.5:
                continue
            strong.append(r)
        if not strong:
            continue
        inv = cv2.invertAffineTransform(mat)
        back = cv2.warpAffine(rmask, inv, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        # A diagonal watermark is one straight line: a confirmed middle
        # section extends along its baseline. Extend each seed along its
        # line band, keeping colour-distinct pixels inside the band.
        blur = cv2.GaussianBlur(rotated, (0, 0), sigmaX=max(4.0, min(h, w) / 30.0))
        soft = np.where(np.max(cv2.absdiff(rotated, blur), axis=2) > 18, 255, 0).astype(np.uint8)
        keep = np.zeros((h, w), dtype=np.uint8)
        for r in strong:
            ext = int(1.6 * r.w)
            bx0, bx1 = max(margin_x, r.x - ext), min(w - margin_x, r.x + r.w + ext)
            band = np.zeros((h, w), dtype=np.uint8)
            band[r.y : r.y + r.h, bx0:bx1] = soft[r.y : r.y + r.h, bx0:bx1]
            # Keep only letter-sized components in the band: scene edges
            # (window frames, roof/grass boundaries) are far taller or wider.
            filtered = np.zeros((h, w), dtype=np.uint8)
            for c in _components(band):
                if 0.35 * r.h <= c["h"] <= 1.35 * r.h and c["w"] <= 2.2 * r.h and c["area"] >= 15:
                    filtered[c["labels"] == c["label"]] = 255
            band = filtered
            band[r.y : r.y + r.h, r.x : r.x + r.w] = cv2.bitwise_or(
                band[r.y : r.y + r.h, r.x : r.x + r.w], rmask[r.y : r.y + r.h, r.x : r.x + r.w]
            )
            close_w = max(9, r.h // 2)
            band = cv2.morphologyEx(band, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (close_w, 3)))
            band[r.y : r.y + r.h, bx0:bx1] = _fill_small_holes(band[r.y : r.y + r.h, bx0:bx1])
            keep = cv2.bitwise_or(keep, cv2.warpAffine(band, inv, (w, h), flags=cv2.INTER_NEAREST, borderValue=0))
            corners = np.array([[bx0, r.y], [bx1, r.y], [bx1, r.y + r.h], [bx0, r.y + r.h]], dtype=np.float32)
            mapped = cv2.transform(corners.reshape(1, -1, 2), inv).reshape(-1, 2)
            x0, y0 = np.maximum(mapped.min(axis=0), 0).astype(int)
            x1, y1 = np.minimum(mapped.max(axis=0), [w - 1, h - 1]).astype(int)
            regions.append(Region(int(x0), int(y0), int(x1 - x0), int(y1 - y0), "text", float(r.confidence), fill_box=False))
        # `keep` already contains the seed strokes plus the band extension;
        # intersecting with `back` (the un-extended seed mask) discarded
        # every extended pixel, capping diagonal recall at the seed.
        mask_total = cv2.bitwise_or(mask_total, keep)
    return mask_total, regions


# ---------------------------------------------------------------------------
# Hard-watermark passes: semi-transparent diagonal/tiled text, large
# translucent centred logos (white-on-white), blended corner badges.
#
# Shared evidence model: a watermark pixel is an alpha blend
#     I = (1 - a) * B + a * W
# of the scene B with one watermark colour W. Hard cases are invisible to
# stroke thresholds because a*(W-B) is only 5-40 levels, but the blend
# leaves three measurable traces: (1) deviation from a local background
# estimate points consistently toward W, (2) scene contrast inside the
# watermark is scaled by (1-a), and (3) the watermark boundary is a sharp
# step toward W. The passes below measure those traces directly and
# complete shapes (text bands, logo silhouettes) from the geometry they
# imply, so faint parts over bright scene are covered too.
# ---------------------------------------------------------------------------


def _hard_context(bgr: np.ndarray) -> dict:
    """Shared maps for the hard passes (computed once per image)."""
    h, w = bgr.shape[:2]
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    gray = cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY)
    kmed = _odd(min(h, w) / 28)
    kmed = max(15, min(31, kmed))
    # Median background is low-frequency: estimate at half scale
    # (k/2) and upsample; dev thresholds see the same smooth field
    # at ~1/4 the medianBlur cost (Track L speed).
    if min(h, w) >= 99999:
        _sm_h = cv2.resize(sm, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        _k_h = max(7, _odd(kmed / 2))
        bg = cv2.resize(
            np.stack([cv2.medianBlur(_sm_h[:, :, c], _k_h) for c in range(3)], axis=2),
            (w, h), interpolation=cv2.INTER_LINEAR)
    else:
        bg = np.stack([cv2.medianBlur(sm[:, :, c], kmed) for c in range(3)], axis=2)
    dev_vec = sm.astype(np.float32) - bg.astype(np.float32)
    dev = np.max(np.abs(dev_vec), axis=2)
    edges = cv2.Canny(gray, 18, 54)
    return {"sm": sm, "gray": gray, "bg": bg, "dev_vec": dev_vec, "dev": dev, "edges": edges}


def _close_crop(mask: np.ndarray, k: int) -> np.ndarray:
    """MORPH_CLOSE with a kxk rect kernel, computed on the mask bbox.

    Closing is local (dilate+erode reach k/2), so computing on
    bbox + k margin gives identical results inside the bbox;
    outside the bbox the result is 0 either way beyond k/2 of the
    mask. Full-res closes per candidate dominated detector time."""
    bx, by, bw, bh = cv2.boundingRect(mask)
    if bw == 0 or bh == 0:
        return mask.copy()
    h, w = mask.shape[:2]
    m = int(k)
    x0, x1 = max(0, bx - m), min(w, bx + bw + m)
    y0, y1 = max(0, by - m), min(h, by + bh + m)
    out = np.zeros_like(mask)
    out[y0:y1, x0:x1] = cv2.morphologyEx(
        mask[y0:y1, x0:x1], cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    return out


def _fill_holes(mask: np.ndarray, max_area: int | None = None) -> np.ndarray:
    # Work on the mask bbox + 2px ring: a background component is
    # a hole iff it reaches neither the image border nor the ring
    # (ring background always connects to the border or is itself
    # border-sealed, matching the full-image definition). This
    # avoids full-res labelling + per-hole full-res scans, which
    # dominated detector time on large images.
    bx, by, bw, bh = cv2.boundingRect(mask)
    if bw == 0 or bh == 0:
        return mask.copy()
    h, w = mask.shape[:2]
    x0, x1 = max(0, bx - 2), min(w, bx + bw + 2)
    y0, y1 = max(0, by - 2), min(h, by + bh + 2)
    crop = mask[y0:y1, x0:x1]
    inv = np.where(crop > 0, 0, 255).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    out = mask.copy()
    sub = out[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]
    for i in range(1, count):
        x, y, bw, bh, area = [int(v) for v in stats[i]]
        if x == 0 or y == 0 or x + bw >= cw or y + bh >= ch:
            continue
        if max_area is not None and area > max_area:
            continue
        sub[labels == i] = 255
    return out


def _fit_alpha_model(img: np.ndarray, bg: np.ndarray, mask: np.ndarray) -> dict | None:
    """Fit I = (1-a)*B + a*W over mask pixels (shared slope, per-channel W)."""
    sel = mask > 0
    if np.count_nonzero(sel) < 120:
        return None
    I = img[sel].astype(np.float32)
    B = bg[sel].astype(np.float32)
    b_std = float(np.mean(np.std(B, axis=0)))
    Bc = B - np.mean(B, axis=0)
    Ic = I - np.mean(I, axis=0)
    denom = float(np.sum(Bc * Bc))
    if denom < 1.0:
        return None
    slope = float(np.sum(Bc * Ic) / denom)
    a = 1.0 - slope
    intercepts = np.mean(I, axis=0) - slope * np.mean(B, axis=0)
    if a <= 0.02:
        return {"a": a, "W": intercepts.copy(), "b_std": b_std, "resid": 999.0, "r2": 0.0, "slope": slope}
    W = intercepts / a
    pred = slope * B + intercepts
    resid = float(np.sqrt(np.mean((I - pred) ** 2)))
    ss_tot = float(np.sum(Ic * Ic))
    r2 = 1.0 - float(np.sum((I - pred) ** 2)) / ss_tot if ss_tot > 0 else 0.0
    # Robust refit: candidate bands can include scene-edge pixels
    # (a door outline merged with the logo seed); refit on inliers
    # so a minority of scene pixels cannot veto the logo model.
    px_resid = np.sqrt(np.mean((I - pred) ** 2, axis=1))
    inl = px_resid < max(10.0, 0.6 * resid)
    if np.count_nonzero(inl) >= max(120, 0.4 * len(I)) and np.count_nonzero(inl) < len(I):
        I2, B2 = I[inl], B[inl]
        Bc2 = B2 - np.mean(B2, axis=0)
        Ic2 = I2 - np.mean(I2, axis=0)
        denom2 = float(np.sum(Bc2 * Bc2))
        if denom2 >= 1.0:
            slope2 = float(np.sum(Bc2 * Ic2) / denom2)
            a2 = 1.0 - slope2
            if a2 > 0.02:
                intercepts2 = np.mean(I2, axis=0) - slope2 * np.mean(B2, axis=0)
                pred2 = slope2 * B2 + intercepts2
                resid2 = float(np.sqrt(np.mean((I2 - pred2) ** 2)))
                ss2 = float(np.sum(Ic2 * Ic2))
                r22 = 1.0 - float(np.sum((I2 - pred2) ** 2)) / ss2 if ss2 > 0 else 0.0
                if resid2 < resid:
                    return {"a": a2, "W": intercepts2 / a2, "b_std": b_std, "resid": resid2, "r2": r22, "slope": slope2}
    return {"a": a, "W": W, "b_std": b_std, "resid": resid, "r2": r2, "slope": slope}


def _alpha_estimate(img: np.ndarray, bg: np.ndarray, W: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-pixel alpha toward colour W, plus model residual (max channel)."""
    I = img.astype(np.float32)
    B = bg.astype(np.float32)
    d = W.astype(np.float32) - B
    denom = np.sum(d * d, axis=2)
    numer = np.sum((I - B) * d, axis=2)
    alpha = np.where(denom > 400.0, numer / np.maximum(denom, 1.0), -1.0)
    return alpha, denom


def _alpha_estimate_crop(img: np.ndarray, bg: np.ndarray, W: np.ndarray, box: tuple[int, int, int, int]) -> tuple[np.ndarray, np.ndarray]:
    """_alpha_estimate restricted to a box (full-size output, -1 outside)."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    alpha = np.full((h, w), -1.0, dtype=np.float32)
    denom = np.zeros((h, w), dtype=np.float32)
    if x1 > x0 and y1 > y0:
        a_c, d_c = _alpha_estimate(img[y0:y1, x0:x1], bg[y0:y1, x0:x1], W)
        alpha[y0:y1, x0:x1] = a_c
        denom[y0:y1, x0:x1] = d_c
    return alpha, denom


def _crop_box(box, h, w):
    x0, y0, x1, y1 = box
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def _resid_map_crop(img_f, bg, alpha, W, box, fixed_a=None):
    """Max-channel |I - (B + a(W-B))| on box, 999 outside."""
    h, w = img_f.shape[:2]
    x0, y0, x1, y1 = _crop_box(box, h, w)
    out = np.full((h, w), 999.0, np.float32)
    if x1 > x0 and y1 > y0:
        B = bg[y0:y1, x0:x1].astype(np.float32)
        a = fixed_a if fixed_a is not None else np.clip(
            alpha[y0:y1, x0:x1], 0, 1)[..., None]
        pred = B + a * (W.astype(np.float32) - B)
        out[y0:y1, x0:x1] = np.max(
            np.abs(img_f[y0:y1, x0:x1] - pred), axis=2)
    return out


def _dev_map_crop(img_f, bg, box):
    h, w = img_f.shape[:2]
    x0, y0, x1, y1 = _crop_box(box, h, w)
    out = np.zeros((h, w), np.float32)
    if x1 > x0 and y1 > y0:
        out[y0:y1, x0:x1] = np.max(np.abs(
            img_f[y0:y1, x0:x1] - bg[y0:y1, x0:x1].astype(np.float32)), axis=2)
    return out


def _dist_w_crop(img_f, W, box):
    h, w = img_f.shape[:2]
    x0, y0, x1, y1 = _crop_box(box, h, w)
    out = np.full((h, w), 999.0, np.float32)
    if x1 > x0 and y1 > y0:
        out[y0:y1, x0:x1] = np.max(np.abs(
            img_f[y0:y1, x0:x1] - W.astype(np.float32)), axis=2)
    return out


def _boundary_edge_support(mask: np.ndarray, edges: np.ndarray) -> float:
    """Fraction of mask perimeter lying on a detected edge (sharp boundary)."""
    eroded = cv2.erode(mask, np.ones((3, 3), np.uint8))
    perimeter = cv2.bitwise_and(mask, cv2.bitwise_not(eroded))
    total = int(np.count_nonzero(perimeter))
    if total < 20:
        return 0.0
    near_edge = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    return float(np.count_nonzero(cv2.bitwise_and(perimeter, near_edge))) / total


def _masked_median_bg(sm: np.ndarray, mask: np.ndarray, win: int = 201, step: int = 16) -> np.ndarray:
    """Scene estimate behind a large candidate: per-block median of
    the scene pixels (outside the mask) in a wide window, bilinearly
    upsampled. Telea smears scene gradients across a logo-sized
    hole and morphological opening is poisoned by nearby dark
    structures; a masked median tracks the local scene colour
    (walls, sky) that a translucent logo blends over. Thin scene
    detail (window frames) is lost, which the alpha gates tolerate
    via hole filling.
    """
    h, w = sm.shape[:2]
    scene = mask == 0
    half = win // 2
    gy = list(range(0, h, step)) + [h - 1]
    gx = list(range(0, w, step)) + [w - 1]
    coarse = np.zeros((len(gy), len(gx), 3), dtype=np.float32)
    ok = np.zeros((len(gy), len(gx)), dtype=bool)
    for iy, yy in enumerate(gy):
        y0, y1 = max(0, yy - half), min(h, yy + half + 1)
        for ix, xx in enumerate(gx):
            x0, x1 = max(0, xx - half), min(w, xx + half + 1)
            sel = scene[y0:y1, x0:x1]
            if int(np.count_nonzero(sel)) >= 50:
                coarse[iy, ix] = np.median(sm[y0:y1, x0:x1][sel].astype(np.float32), axis=0)
                ok[iy, ix] = True
    if not ok.any():
        return _inpaint_bg(sm, mask, dilate_px=1)
    # Fill missing coarse cells from nearest valid cell (few passes).
    for _ in range(40):
        if ok.all():
            break
        filled = ok.copy()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            src_ok = np.roll(ok, (dy, dx), axis=(0, 1))
            src_val = np.roll(coarse, (dy, dx), axis=(0, 1))
            take = (~filled) & src_ok
            coarse[take] = src_val[take]
            filled |= take
        ok = filled
    bg = cv2.resize(coarse, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(bg, 0, 255).astype(np.uint8)


_MORPH_BG_CACHE: dict = {}


def _morph_bg_crop(sm: np.ndarray, candidate: np.ndarray, ksize: int,
                   op: int) -> np.ndarray:
    """Large-kernel morphological background, computed on a crop.

    A 61-351px ellipse opening/closing per candidate dominated
    detector runtime (154 calls, 72s on one 1024x768 fixture).
    The result depends only on (image, ksize, op) -- not on the
    candidate -- so it is computed once per size and cached.
    Large kernels run at half resolution (kernel halved, result
    upsampled): the background estimate is low-frequency, and
    ellipse shape matters to the alpha-tightness gates (a rect
    kernel measurably collapsed frac_tight on the real sample,
    so it is not used)."""
    x, y, bw, bh = cv2.boundingRect(candidate)
    if bw <= 0 or bh <= 0:
        return sm.copy()
    import hashlib
    key = (hashlib.blake2b(sm.tobytes(), digest_size=12).digest(),
           int(ksize), int(op))
    hit = _MORPH_BG_CACHE.get(key)
    if hit is not None:
        return hit.copy()
    # Bucket kernel sizes so the per-(image,size,op) cache hits
    # across candidates of similar size; full-resolution ellipse
    # (half-resolution measurably changed alpha tightness).
    _buckets = (61, 91, 121, 161, 201, 251, 301, 351)
    kq = min(_buckets, key=lambda b: abs(b - int(ksize))) if int(ksize) > 61 else int(ksize)
    key = (key[0], int(kq), int(op))
    hit = _MORPH_BG_CACHE.get(key)
    if hit is not None:
        return hit.copy()
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(kq), int(kq)))
    out = np.stack(
        [cv2.morphologyEx(sm[:, :, ch], op, kern) for ch in range(3)],
        axis=2)
    if len(_MORPH_BG_CACHE) > 32:
        _MORPH_BG_CACHE.clear()
    _MORPH_BG_CACHE[key] = out.copy()
    return out


_INPAINT_BG_CACHE: dict = {}


def _inpaint_bg(sm: np.ndarray, mask: np.ndarray, dilate_px: int = 9) -> np.ndarray:
    """Scene estimate behind a candidate: inpaint candidate+margin from surroundings.

    Runs on the mask bounding box plus margin (full-image Telea per
    candidate iteration dominated detector runtime). Results are
    cached per (image, mask): candidate stages repeatedly request
    the same dilated-candidate background.
    """
    import hashlib
    key = (sm.shape,
           hashlib.blake2b(sm[::3, ::3].tobytes(), digest_size=12).digest(),
           hashlib.blake2b(mask[::2, ::2].tobytes(), digest_size=12).digest(),
           int(np.count_nonzero(mask)), int(dilate_px))
    hit = _INPAINT_BG_CACHE.get(key)
    if hit is not None:
        return hit.copy()
    m = cv2.dilate(mask, np.ones((dilate_px, dilate_px), np.uint8)) if dilate_px > 1 else mask
    bx, by, bw, bh = cv2.boundingRect(m)
    if bw == 0 or bh == 0:
        return sm.copy()
    h, w = sm.shape[:2]
    margin = 40
    x0, x1 = max(0, bx - margin), min(w, bx + bw + margin)
    y0, y1 = max(0, by - margin), min(h, by + bh + margin)
    out = sm.copy()
    out[y0:y1, x0:x1] = cv2.inpaint(sm[y0:y1, x0:x1], m[y0:y1, x0:x1], 6, cv2.INPAINT_TELEA)
    if len(_INPAINT_BG_CACHE) > 64:
        _INPAINT_BG_CACHE.clear()
    _INPAINT_BG_CACHE[key] = out.copy()
    return out


def _direction_consistency(dev_vec: np.ndarray, strong: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Consistency of deviation direction over strong pixels.

    Returns (fraction aligned with mean direction, fraction with positive
    projection, unit mean direction). Scene-edge boundaries produce
    opposite-signed deviations on their two sides (positive fraction
    ~0.5); watermark strokes deviate one way, toward W.
    """
    vecs = dev_vec[strong]
    if len(vecs) < 25:
        return 0.0, 0.0, np.zeros(3, dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1)
    keep = norms > 4.0
    if np.count_nonzero(keep) < 25:
        return 0.0, 0.0, np.zeros(3, dtype=np.float32)
    vecs = vecs[keep]
    norms = norms[keep]
    unit = vecs / norms[:, None]
    mean_dir = np.mean(unit * norms[:, None], axis=0)
    n = float(np.linalg.norm(mean_dir))
    if n < 1e-6:
        return 0.0, 0.0, np.zeros(3, dtype=np.float32)
    mean_dir = (mean_dir / n).astype(np.float32)
    cos = unit @ mean_dir
    proj = vecs @ mean_dir
    return float(np.mean(cos > 0.55)), float(np.mean(proj > 0)), mean_dir


def _angle_scores(binary: np.ndarray) -> list[tuple[float, float]]:
    h, w = binary.shape[:2]
    scale = min(1.0, 512.0 / max(1, w))
    small = cv2.resize(binary, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    small = np.where(small > 40, 255, 0).astype(np.uint8)
    sh, sw = small.shape[:2]
    centre = (sw / 2.0, sh / 2.0)
    scores: list[tuple[float, float]] = []
    for angle in range(-64, 65, 2):
        mat = cv2.getRotationMatrix2D(centre, float(angle), 1.0)
        rot = cv2.warpAffine(small, mat, (sw, sh), flags=cv2.INTER_NEAREST, borderValue=0)
        rows = np.sum(rot > 0, axis=1).astype(np.float32)
        total = float(np.sum(rows))
        if total < 200:
            continue
        scores.append((float(np.sum(rows * rows)) / total, float(angle)))
    return scores


def _diagonal_peak_ratio(binary: np.ndarray) -> float:
    """Best diagonal (|angle|>=6) row-projection peak over the median."""
    scores = _angle_scores(binary)
    if not scores:
        return 0.0
    median_score = float(np.median([s for s, _ in scores]))
    diag = [s for s, a in scores if abs(a) >= 6]
    if not diag or median_score <= 0:
        return 0.0
    return float(max(diag) / median_score)


def _estimate_text_angles(binary: np.ndarray) -> list[float]:
    """Deskew angles whose row projection peaks (text lines become rows)."""
    scores = _angle_scores(binary)
    if not scores:
        return []
    scores.sort(reverse=True)
    median_score = float(np.median([s for s, _ in scores]))
    picked: list[float] = []
    for score, angle in scores:
        if abs(angle) < 6:
            continue  # horizontal text is covered by the existing passes
        if score < 1.35 * median_score:
            continue
        if any(abs(angle - p) < 6 for p in picked):
            continue
        picked.append(angle)
        if len(picked) >= 3:
            break
    return picked


def _band_mask_for_angle(angle: float, binary_low: np.ndarray, dev: np.ndarray, dev_vec: np.ndarray, h: int, w: int) -> tuple[np.ndarray, list[Region], float, float]:
    """Deskew by `angle`, find text bands, return (mask, regions, confidence)."""
    centre = (w / 2.0, h / 2.0)
    # Rotate into an expanded canvas so the image corners (where
    # tiled watermarks continue) are not clipped away.
    mat0 = cv2.getRotationMatrix2D(centre, angle, 1.0)
    corners = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    mapped = cv2.transform(corners.reshape(1, -1, 2), mat0).reshape(-1, 2)
    min_xy = mapped.min(axis=0)
    max_xy = mapped.max(axis=0)
    mat = mat0.copy()
    mat[0, 2] -= float(min_xy[0])
    mat[1, 2] -= float(min_xy[1])
    rw = int(np.ceil(max_xy[0] - min_xy[0])) + 2
    rh = int(np.ceil(max_xy[1] - min_xy[1])) + 2
    inv = cv2.invertAffineTransform(mat)
    rbin = cv2.warpAffine(binary_low, mat, (rw, rh), flags=cv2.INTER_NEAREST, borderValue=0)
    rdev = cv2.warpAffine(dev, mat, (rw, rh), flags=cv2.INTER_LINEAR, borderValue=0)
    rvec = cv2.warpAffine(dev_vec, mat, (rw, rh), flags=cv2.INTER_LINEAR, borderValue=0)
    valid = cv2.warpAffine(np.full((h, w), 255, np.uint8), mat, (rw, rh), flags=cv2.INTER_NEAREST, borderValue=0)
    valid_rows = np.sum(valid > 0, axis=1).astype(np.float32)
    rows = np.sum(rbin > 0, axis=1).astype(np.float32)
    # Stroke density per valid pixel: bands near the rotated corners
    # have fewer valid columns, so raw counts understate them.
    rows_norm = rows / np.maximum(valid_rows, 1.0)
    rows_smooth = np.convolve(rows_norm, np.ones(5) / 5.0, mode="same")
    ref = float(np.percentile(rows_smooth[valid_rows > 0.25 * rw], 95)) if np.any(valid_rows > 0.25 * rw) else 0.0
    thr = max(0.02, 0.22 * ref)
    # contiguous band runs
    bands: list[tuple[int, int]] = []
    y = 0
    while y < rh:
        if rows_smooth[y] > thr and valid_rows[y] > 0.25 * rw:
            y0 = y
            gap = 0
            while y < rh and (rows_smooth[y] > thr or gap < 14):
                gap = gap + 1 if rows_smooth[y] <= thr else 0
                y += 1
            y1 = y - gap
            if 10 <= y1 - y0 <= 0.20 * h:
                bands.append((y0, y1))
        else:
            y += 1
    accepted: list[dict] = []
    for (y0, y1) in bands:
        band_h = y1 - y0
        ey0, ey1 = max(0, y0 - int(0.35 * band_h)), min(rh, y1 + int(0.35 * band_h))
        strip = rbin[ey0:ey1, :]
        comps = []
        for c in _components(strip):
            cy0 = c["y"] + ey0
            if c["area"] < 10:
                continue
            if c["h"] < 0.30 * band_h or c["h"] > 1.7 * band_h:
                continue
            if c["w"] > 3.2 * band_h:
                continue
            if c["area"] / float(c["w"] * c["h"]) > 0.95:
                continue
            c = dict(c)
            c["y"] = cy0
            comps.append(c)
        if len(comps) < 4:
            continue
        heights = np.array([c["h"] for c in comps], dtype=np.float32)
        h_cons = 1.0 - min(1.0, float(np.std(heights) / max(1.0, np.mean(heights))))
        if h_cons < 0.30:
            continue
        band_mask = np.zeros((rh, rw), dtype=np.uint8)
        for c in comps:
            band_mask[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] = cv2.bitwise_or(
                band_mask[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]],
                np.where(c["labels"][c["y"] - ey0 : c["y"] - ey0 + c["h"], c["x"] : c["x"] + c["w"]] == c["label"], 255, 0).astype(np.uint8),
            )
        strong = (rdev > 9.0) & (band_mask > 0)
        align, pos_frac, mean_dir = _direction_consistency(rvec, strong)
        if align < 0.50 or pos_frac < 0.68:
            continue
        # word clusters by x-gap
        comps_sorted = sorted(comps, key=lambda c: c["x"])
        clusters: list[list[dict]] = []
        for c in comps_sorted:
            if clusters and c["x"] - max(m["x"] + m["w"] for m in clusters[-1]) < 1.6 * band_h:
                clusters[-1].append(c)
            else:
                clusters.append([c])
        rects = []
        for cl in clusters:
            if len(cl) < 2 and cl[0]["area"] < 0.3 * band_h * band_h:
                continue
            rx0 = min(m["x"] for m in cl)
            rx1 = max(m["x"] + m["w"] for m in cl)
            ry0 = min(min(m["y"] for m in cl), y0 - band_h // 5)
            ry1 = max(max(m["y"] + m["h"] for m in cl), y1 + band_h // 5)
            rects.append((rx0, ry0, rx1, ry1))
        if not rects:
            continue
        score = 0.35 * min(1.0, len(comps) / 14.0) + 0.25 * h_cons + 0.40 * align
        accepted.append({"y0": y0, "y1": y1, "band_h": band_h, "rects": rects, "comps": comps, "score": score, "dir": mean_dir, "mask": band_mask})
    if not accepted:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0, 0.0
    # Drop outlier-height bands (scene diagonals sneaking between the
    # real text bands, which all share one letter height).
    if len(accepted) >= 3:
        med_bh = float(np.median([b["band_h"] for b in accepted]))
        accepted = [b for b in accepted if 0.55 * med_bh <= b["band_h"] <= 1.8 * med_bh]
        if not accepted:
            return np.zeros((h, w), dtype=np.uint8), [], 0.0, 0.0
    mean_score = float(np.mean([b["score"] for b in accepted]))
    if os.environ.get("WM_SDBG"):
        print("BANDACC", [(round((b["y0"]+b["y1"])/2), b["band_h"], round(b["score"],2), len(b["comps"])) for b in accepted], flush=True)
    # periodicity of band spacing (tiled watermark signature)
    periodic = False
    period_y = None
    if len(accepted) >= 3:
        centres = sorted((b["y0"] + b["y1"]) / 2.0 for b in accepted)
        spacings = np.diff(centres)
        med = float(np.median(spacings))
        # A missed band makes one spacing ~2x the period; normalise
        # multiples before judging regularity (a4: spacings
        # 171/155/167/343 with the 840 band unconfirmed).
        if med > 20:
            norm = np.array([s / max(1, round(s / med)) if s > 1.5 * med else s
                             for s in spacings], dtype=float)
            med_n = float(np.median(norm))
            if float(np.std(norm)) < 0.25 * med_n:
                periodic = True
                period_y = med_n
    if len(accepted) == 1 and not (accepted[0]["score"] >= 0.70 and len(accepted[0]["comps"]) >= 6):
        return np.zeros((h, w), dtype=np.uint8), [], 0.0, 0.0
    if len(accepted) == 2 and mean_score < 0.62:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0, 0.0
    # build deskewed mask: word rects + grown strokes
    rmask = np.zeros((rh, rw), dtype=np.uint8)
    stroke_only = np.zeros((rh, rw), dtype=np.uint8)
    all_rects: list[tuple[int, int, int, int]] = []
    for b in accepted:
        band_h = b["band_h"]
        grow = np.zeros((rh, rw), dtype=np.uint8)
        proj = np.sum(rvec * b["dir"][None, None, :], axis=2)
        cos_ok = np.ones((rh, rw), dtype=bool)
        norms = np.linalg.norm(rvec, axis=2)
        cos_ok = (proj / np.maximum(norms, 1e-6)) > 0.35
        grow_zone = np.zeros((rh, rw), dtype=bool)
        for (rx0, ry0, rx1, ry1) in b["rects"]:
            grow_zone[max(0, ry0 - band_h // 3) : min(rh, ry1 + band_h // 3), max(0, rx0 - band_h // 2) : min(rw, rx1 + band_h // 2)] = True
        grown = np.where(grow_zone & (proj > 3.8) & (proj / np.maximum(norms, 1e-6) > 0.45), 255, 0).astype(np.uint8)
        grown = cv2.bitwise_or(grown, b["mask"])
        # Component discipline: scene texture inside the grow zone
        # also deviates toward the mark colour. Keep components
        # that touch a confirmed band component or are letter-sized
        # themselves; long scene lines/blobs are dropped. Without
        # this the stroke mask alone covered ~2x the glyph area.
        _near_b = cv2.dilate(b["mask"], np.ones((7, 7), np.uint8)) > 0
        _kept_g = np.zeros_like(grown)
        for _c in _components(grown):
            if _c["area"] < 8:
                continue
            _comp_g = _c["labels"][_c["y"]:_c["y"] + _c["h"],
                                    _c["x"]:_c["x"] + _c["w"]] == _c["label"]
            _touch = bool(np.any(_comp_g & _near_b[_c["y"]:_c["y"] + _c["h"],
                                                   _c["x"]:_c["x"] + _c["w"]]))
            _letter = (_c["h"] <= 1.7 * band_h and _c["w"] <= 3.2 * band_h
                       and _c["area"] / float(_c["w"] * _c["h"]) <= 0.95)
            if _touch or _letter:
                _roi_g = _kept_g[_c["y"]:_c["y"] + _c["h"], _c["x"]:_c["x"] + _c["w"]]
                _roi_g[_comp_g] = 255
        grown = _kept_g
        kw = max(5, band_h // 6)
        grown = cv2.morphologyEx(grown, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 3)))
        stroke_only = cv2.bitwise_or(stroke_only, grown)
        # Faint-evidence map for bounded fill: pixels deviating
        # weakly toward the band's mark direction, plus the
        # direction-filtered stroke binary. Fill may only land on
        # evidence (or a short vertical bridge from a stroke),
        # never paint the whole band rectangle: full-height
        # column fill covered ~5x the true glyph area and the
        # inpaint then destroyed scene texture between letters.
        # Faint threshold must stay well above scene texture:
        # proj>2.2 admits ~8% of the canvas (texture deviating
        # toward white) and tripled the mask. Direction-filtered
        # stroke binary + a stronger projection is the evidence.
        faint = ((proj > 3.2) & (proj / np.maximum(norms, 1e-6) > 0.45)) | (rbin > 0)
        bridge = cv2.dilate(
            grown,
            cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (3, max(5, band_h // 6)))) > 0
        if os.environ.get("WM_SDBG"):
            print(f"BAND band_h={band_h} grown_cov={np.count_nonzero(grown)/grown.size:.3f} "
                  f"faint_cov={np.count_nonzero(faint)/faint.size:.3f}", flush=True)
        for (rx0, ry0, rx1, ry1) in b["rects"]:
            pad_x = max(2, band_h // 5)
            # Rect height from the projection band (aggregated over
            # the full width, it keeps faint letter tops/bottoms
            # that individual components lose over bright scene).
            ry0e = min(ry0, b["y0"] - band_h // 5)
            ry1e = max(ry1, b["y1"] + band_h // 5)
            # Bounded column fill: in columns near stroke evidence
            # (dilated by a third of the letter height), fill only
            # faint-evidence pixels and short vertical bridges from
            # strokes, so faint letter parts between visible
            # neighbours are covered without painting the scene
            # between letters.
            fx0, fx1 = max(0, rx0 - pad_x), min(rw, rx1 + pad_x)
            fy0, fy1 = max(0, ry0e), min(rh, ry1e)
            cols = np.any(grown[fy0:fy1, fx0:fx1] > 0, axis=0)
            if np.any(cols):
                kd = max(3, band_h // 3)
                cols_full = np.convolve(cols.astype(np.float32), np.ones(2 * kd + 1), mode="full")
                cols_d = cols_full[kd : kd + len(cols)] > 0
                fill = cols_d[None, :] & bridge[fy0:fy1, fx0:fx1] \
                    & faint[fy0:fy1, fx0:fx1]
                rmask[fy0:fy1, fx0:fx1] = np.where(fill, 255, rmask[fy0:fy1, fx0:fx1])
            all_rects.append((rx0, ry0e, rx1, ry1e))
        rmask = cv2.bitwise_or(rmask, grown)
    if os.environ.get("WM_SDBG"):
        print(f"BANDSTAGE pre-tile cov={np.count_nonzero(rmask)/rmask.size:.3f} "
              f"rbin_cov={np.count_nonzero(rbin)/rbin.size:.3f} periodic={periodic}", flush=True)
    # tile propagation: predict missing bands/words from the period
    if periodic and period_y:
        centres = sorted((b["y0"] + b["y1"]) / 2.0 for b in accepted)
        band_h_med = float(np.median([b["band_h"] for b in accepted]))
        predicted = []
        c = centres[0] - period_y
        while c > band_h_med:
            predicted.append(c)
            c -= period_y
        c = centres[-1] + period_y
        while c < rh - band_h_med:
            predicted.append(c)
            c += period_y
        # Interior grid positions whose band was rejected (e.g. a
        # row lying wholly over bright wall) are predicted too.
        c = centres[0] + period_y
        while c < centres[-1]:
            predicted.append(c)
            c += period_y
        for pc in predicted:
            if any(abs(pc - cc) < 0.4 * period_y for cc in centres):
                continue
            # Tile rows often alternate their x offset by half a
            # tile; copy from a band an even number of periods away
            # (same offset parity) when one exists.
            def _parity_key(b):
                steps = abs((b["y0"] + b["y1"]) / 2.0 - pc) / period_y
                return (0 if round(steps) % 2 == 0 else 1, steps)

            src = min(accepted, key=_parity_key)
            shift = int(round(pc - (src["y0"] + src["y1"]) / 2.0))
            for (rx0, ry0, rx1, ry1) in src["rects"]:
                ny0, ny1 = ry0 + shift, ry1 + shift
                if ny0 < 0 or ny1 > rh:
                    continue
                if np.mean(valid[ny0:ny1, rx0:rx1] > 0) < 0.35:
                    continue
                # Predicted rects need faint stroke evidence of their
                # own; blind period filling paints whole scene areas.
                # Fill only evidence pixels (dilated a little for
                # the soft fringe), not the whole predicted rect.
                if float(np.mean(rbin[ny0:ny1, rx0:rx1] > 0)) < 0.015:
                    continue
                # Direction-filtered stroke binary only: raw dev
                # magnitude is scene texture and repaints the rect.
                ev = cv2.dilate(rbin[ny0:ny1, rx0:rx1],
                                np.ones((5, 5), np.uint8))
                rmask[ny0:ny1, rx0:rx1] = np.where(
                    (valid[ny0:ny1, rx0:rx1] > 0) & (ev > 0),
                    255, rmask[ny0:ny1, rx0:rx1])
    # Horizontal tile period: word rects repeat every Px pixels.
    # Extend rects by whole periods to cover tiles whose letters
    # vanished over bright scene (no stroke evidence there).
    if len(accepted) >= 2 and all_rects:
        # Period from rect starts within the same band only: rows
        # alternate their x offset, so cross-band diffs halve it.
        diffs = []
        for b in accepted:
            starts = sorted(r[0] for r in b["rects"])
            for i in range(len(starts)):
                for j in range(i + 1, len(starts)):
                    d = starts[j] - starts[i]
                    if 3 * float(np.median([bb["band_h"] for bb in accepted])) < d < 0.85 * rw:
                        diffs.append(d)
        period_x = None
        if diffs:
            hist, edges_h = np.histogram(diffs, bins=max(8, rw // 24))
            k = int(np.argmax(hist))
            if hist[k] >= 3:
                period_x = float(np.median([d for d in diffs if edges_h[k] <= d < edges_h[k + 1]]))
        if period_x:
            for (rx0, ry0, rx1, ry1) in list(all_rects):
                for sgn in (1, -1):
                    for k in (1, 2, 3):
                        nx0 = int(round(rx0 + sgn * k * period_x))
                        nx1 = int(round(rx1 + sgn * k * period_x))
                        if nx0 < 0 or nx1 > rw:
                            continue
                        if np.mean(valid[ry0:ry1, nx0:nx1] > 0) < 0.35:
                            continue
                        if float(np.mean(rbin[ry0:ry1, nx0:nx1] > 0)) < 0.015:
                            continue
                        ev = cv2.dilate(rbin[ry0:ry1, nx0:nx1],
                                        np.ones((5, 5), np.uint8))
                        rmask[ry0:ry1, nx0:nx1] = np.where(
                            (valid[ry0:ry1, nx0:nx1] > 0) & (ev > 0),
                            255, rmask[ry0:ry1, nx0:nx1])
    rmask = cv2.bitwise_and(rmask, valid)
    coverage_r = float(np.count_nonzero(rmask)) / float(rh * rw)
    if coverage_r > 0.38:
        rmask = cv2.bitwise_and(stroke_only, valid)
    # edge-aware dilation: more along the text direction (deskewed x)
    rmask = cv2.dilate(rmask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    back = cv2.warpAffine(rmask, inv, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    conf = float(np.clip(0.52 + 0.32 * mean_score + (0.12 if periodic else 0.0), 0.0, 0.95))
    regions_out = []
    for b in accepted:
        rx0 = min(r[0] for r in b["rects"])
        rx1 = max(r[2] for r in b["rects"])
        corners = np.array([[rx0, b["y0"]], [rx1, b["y0"]], [rx1, b["y1"]], [rx0, b["y1"]]], dtype=np.float32)
        mapped = cv2.transform(corners.reshape(1, -1, 2), inv).reshape(-1, 2)
        x0, y0 = np.maximum(mapped.min(axis=0), 0).astype(int)
        x1, y1 = np.minimum(mapped.max(axis=0), [w - 1, h - 1]).astype(int)
        # No polygon: _build_mask fills region polygons, which
        # would repaint the whole band rectangle and undo the
        # evidence-bounded stroke mask above. The box still
        # serves suspect/region bookkeeping.
        regions_out.append(Region(int(x0), int(y0), int(x1 - x0), int(y1 - y0), "text", float(conf), fill_box=False, polygon=None))
    evidence = float(sum(int(np.count_nonzero(b["mask"])) for b in accepted))
    if os.environ.get("WM_SDBG"):
        print(f"BANDMASK angle={angle} cov={np.count_nonzero(back)/back.size:.3f} "
              f"stroke_cov={np.count_nonzero(stroke_only)/stroke_only.size:.3f} conf={conf:.2f}", flush=True)
    return back, regions_out, conf, evidence


def _detect_diagonal_bands(bgr: np.ndarray, ctx: dict) -> tuple[np.ndarray, list[Region], float]:
    """Tiled/diagonal semi-transparent text via deskewed band analysis."""
    h, w = bgr.shape[:2]
    dev = ctx["dev"]
    dev_vec = ctx["dev_vec"]
    # Direction filtering: watermark strokes deviate toward one colour
    # W. Scene thin features (window frames, outlines) deviate toward
    # their own colours and can outnumber the strokes, so cluster the
    # deviation directions and pick the cluster whose stroke map shows
    # the sharpest diagonal text-line peak.
    binary_low = np.where(dev > 9.0, 255, 0).astype(np.uint8)
    binary_candidates: list[np.ndarray] = []
    vecs = dev_vec[dev > 12.0]
    if len(vecs) > 200:
        norms_all = np.linalg.norm(vecs, axis=1)
        unit = vecs / np.maximum(norms_all[:, None], 1e-6)
        step = max(1, len(unit) // 20000)
        # Greedy first-match direction clustering with cached
        # cluster directions (argmax assignment changed a4 recall
        # 0.69 -> 0.02; per-sample np.linalg.norm was the cost).
        _sums: list[list[float]] = []
        _dirs: list[list[float]] = []
        _wts: list[float] = []
        for u, nrm in zip(unit[::step], norms_all[::step]):
            u0, u1, u2 = float(u[0]), float(u[1]), float(u[2])
            placed = False
            for j in range(len(_wts)):
                d = _dirs[j]
                if u0 * d[0] + u1 * d[1] + u2 * d[2] > 0.75:
                    sm_ = _sums[j]
                    sm_[0] += u0 * float(nrm); sm_[1] += u1 * float(nrm); sm_[2] += u2 * float(nrm)
                    _wts[j] += float(nrm)
                    nn = max(1e-6, (sm_[0]**2 + sm_[1]**2 + sm_[2]**2) ** 0.5)
                    _dirs[j] = [sm_[0] / nn, sm_[1] / nn, sm_[2] / nn]
                    placed = True
                    break
            if not placed:
                _sums.append([u0 * float(nrm), u1 * float(nrm), u2 * float(nrm)])
                _dirs.append([u0, u1, u2])
                _wts.append(float(nrm))
        clusters = [[np.array(_sums[i], np.float32), _wts[i]]
                    for i in range(len(_wts))]
        total_w = sum(cl[1] for cl in clusters)
        clusters.sort(key=lambda cl: cl[1], reverse=True)
        _dev_norms = np.maximum(np.linalg.norm(dev_vec, axis=2), 1e-6)
        # Keep every direction cluster with a diagonal peak as a
        # candidate; band evidence (not peak height alone) decides,
        # because scene grids also peak diagonally.
        for cl in clusters[:4]:
            if cl[1] < 0.015 * total_w:
                continue
            cd = (cl[0] / max(1e-6, float(np.linalg.norm(cl[0])))).astype(np.float32)
            proj = np.sum(dev_vec * cd[None, None, :], axis=2)
            cos_map = proj / _dev_norms
            cand = np.where((dev > 2.8) & (proj > 2.2) & (cos_map > 0.40), 255, 0).astype(np.uint8)
            cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
            if _diagonal_peak_ratio(cand) > 1.3:
                binary_candidates.append(cand)
    if not binary_candidates:
        binary_candidates = [cv2.morphologyEx(binary_low, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))]
    best_mask = np.zeros((h, w), dtype=np.uint8)
    best_regions: list[Region] = []
    best_conf = 0.0
    # Direction clusters split the stroke population by background
    # (strokes over sky deviate differently from strokes over a wall),
    # so merge band masks from every confident direction at the same
    # deskew angle instead of picking a single winner.
    results: list[tuple[float, np.ndarray, list[Region], float, float]] = []
    for binary_cand in binary_candidates:
        for angle in _estimate_text_angles(binary_cand):
            mask_c, regions_c, conf_c, evidence_c = _band_mask_for_angle(angle, binary_cand, dev, dev_vec, h, w)
            if conf_c >= 0.62 and np.any(mask_c):
                results.append((angle, mask_c, regions_c, conf_c, evidence_c))
    if not results:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    groups: list[list] = []
    for res in results:
        placed = False
        for g in groups:
            if abs(res[0] - g[0][0]) <= 4.0:
                g.append(res)
                placed = True
                break
        if not placed:
            groups.append([res])
    best_mask = np.zeros((h, w), dtype=np.uint8)
    best_regions: list[Region] = []
    best_conf = 0.0
    best_key = 0.0
    for g in groups:
        merged = np.zeros((h, w), dtype=np.uint8)
        regions_g: list[Region] = []
        conf_g = 0.0
        evidence_g = 0.0
        for _angle, mask_c, regions_c, conf_c, evidence_c in g:
            merged = cv2.bitwise_or(merged, mask_c)
            conf_g = max(conf_g, conf_c)
            evidence_g += evidence_c
            for region in regions_c:
                box = (region.x, region.y, region.w, region.h)
                if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.45 for r in regions_g):
                    continue
                regions_g.append(region)
        # Near-horizontal scene lines (rooflines, horizons) form weak
        # small-angle bands with little stroke evidence; real diagonal
        # text carries far more. Gate on evidence, stricter at small
        # angles where scene lines live.
        group_angle = abs(g[0][0])
        if __import__("os").environ.get("WM_SDBG"):
            print(f"BANDGROUP angle={group_angle} evidence_frac={evidence_g/(h*w):.4f} regions={len(regions_g)} conf={conf_g:.3f}", flush=True)
        if evidence_g < 0.004 * h * w:
            continue
        # Weak-evidence band with few regions is scene structure
        # (clean house at 26 degrees: evidence 0.0073, 1 region);
        # real diagonal text carries evidence >= 0.03.
        if evidence_g < 0.014 * h * w and len(regions_g) < 3:
            continue
        # 0.014: JPEG-recompressed clean scene (roofline/horizon/
        # window rows at +-6 degrees) measures 0.0104 evidence;
        # real diagonal text at 12 degrees measures 0.031.
        if group_angle < 16.0 and (evidence_g < 0.014 * h * w or len(regions_g) < 3):
            continue
        key_g = conf_g * (0.7 + 0.3 * min(1.0, evidence_g / 60000.0))
        if key_g > best_key:
            best_mask, best_regions, best_conf, best_key = merged, regions_g, conf_g, key_g
    return best_mask, best_regions, best_conf


def _shape_boundary(shape: str, n: int = 128):
    """Normalised perimeter points + inward normals for a silhouette."""
    if shape == "ellipse":
        t = np.linspace(0, 2 * np.pi, n, endpoint=False)
        pts = np.stack([0.5 * np.cos(t), 0.5 * np.sin(t)], 1)
        nrm = np.stack([-np.cos(t), -np.sin(t)], 1)
        return pts, nrm
    poly = np.array([(-0.5, 0.5), (-0.5, -0.08), (0.0, -0.5),
                     (0.5, -0.08), (0.5, 0.5)])
    lengths = np.array([np.hypot(*(poly[(i + 1) % len(poly)] - poly[i]))
                        for i in range(len(poly))])
    counts = np.maximum(4, np.round(n * lengths / lengths.sum()).astype(int))
    pts, nrm = [], []
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        e = (b - a) / np.hypot(*(b - a))
        cand = np.array([-e[1], e[0]])
        if np.dot(cand, -(a + b) / 2.0) < 0:
            cand = -cand
        for t in np.linspace(0, 1, counts[i], endpoint=False):
            pts.append(a + t * (b - a))
            nrm.append(cand)
    return np.array(pts), np.array(nrm)


def _shape_step_score(img, centres, pts, nrm, sw, sh, W, off):
    """Boundary-step alpha consistency for silhouette placements.

    A translucent silhouette steps toward its colour W by the same
    alpha a along its whole perimeter: (I_in - I_out) projected on
    (W - I_out) / |W - I_out|^2 ~= a at nearly every boundary
    point. Scene shapes aligned to architecture fail this: most
    of their perimeter has no step, or steps of scattered sign.
    Returns (median_a, score, frac_no_step) per centre, where
    score = frac(step in [0.05, 0.90]) - 0.5 * frac(no step)."""
    H, Wd = img.shape[:2]
    bx = centres[:, 0:1] + pts[None, :, 0] * sw
    by = centres[:, 1:2] + pts[None, :, 1] * sh
    nx, ny = nrm[None, :, 0], nrm[None, :, 1]
    nn = np.hypot(nx, ny)
    nx, ny = nx / nn, ny / nn
    xi = np.clip(np.round(bx + nx * off).astype(int), 0, Wd - 1)
    yi = np.clip(np.round(by + ny * off).astype(int), 0, H - 1)
    xo = np.clip(np.round(bx - nx * off).astype(int), 0, Wd - 1)
    yo = np.clip(np.round(by - ny * off).astype(int), 0, H - 1)
    Ii = img[yi, xi].astype(np.float32)
    Io = img[yo, xo].astype(np.float32)
    d = W[None, None, :] - Io
    den = np.sum(d * d, axis=2)
    v = np.sum((Ii - Io) * d, axis=2) / np.maximum(den, 1.0)
    valid = den > 2500.0
    v = np.where(valid, v, np.nan)
    with np.errstate(all="ignore"):
        # Mean of clipped v approximates median alpha for gating;
        # nanmedian over 529x128 per grid cell dominated (Track L).
        med = np.nanmean(np.clip(v, -0.5, 1.5), axis=1)
    # Fractions over MEASURABLE boundary points only: white-on-white
    # stretches (den small) are unmeasurable, not evidence against
    # the silhouette (centred alpha90/170 house scored 0.40 with
    # 87% of measurable points consistent). Callers gate on the
    # measurable fraction so few-point scene fits cannot win.
    nv = np.maximum(valid.sum(axis=1), 1)
    frac_pos = (valid & (v >= 0.05) & (v <= 0.90)).sum(axis=1) / nv
    frac_low = (valid & (np.abs(v) <= 0.03)).sum(axis=1) / nv
    return med, frac_pos - 0.5 * frac_low, frac_low, valid.mean(axis=1)


def _detect_silhouette_shape(sm: np.ndarray):
    """Centred house/ellipse silhouette search (white or black).

    Seed-based candidate generation merges a white-on-white
    silhouette with bright scene and never proposes it; the
    boundary-step score above finds it directly. Coarse search
    on a 4x downscale, full-res refinement of the best few.
    Measured: true house logos score 0.80-0.90, clean controls
    and glyph logos <= 0.58. Accept at >= 0.70.
    Returns (mask, fit, region, score) or None."""
    h, w = sm.shape[:2]
    ds = 4 if min(h, w) >= 480 else 2
    small = cv2.resize(sm, (w // ds, h // ds), interpolation=cv2.INTER_AREA)
    sh_s, sw_s = small.shape[:2]
    cxs = np.arange(0.28, 0.73, 0.02) * sw_s
    cys = np.arange(0.28, 0.73, 0.02) * sh_s
    centres = np.array([(x, y) for y in cys for x in cxs], float)
    results = []
    for shape in ("house", "ellipse"):
        pts, nrm = _shape_boundary(shape)
        for wf in np.arange(0.24, 0.69, 0.04):
            for asp in (0.65, 0.8, 0.95, 1.1, 1.25):
                swd = wf * sw_s
                shd = swd * asp
                if shd > 0.75 * sh_s or shd < 0.18 * sh_s:
                    continue
                for W in (np.full(3, 255.0, np.float32),
                          np.zeros(3, np.float32)):
                    med, sc, fl, vf = _shape_step_score(
                        small, centres, pts, nrm, swd, shd, W, 2)
                    # Rank by consistency x measurable share: a
                    # small scene shape with 30% measurable points
                    # can reach sc=1.0 and must not outrank the
                    # true large silhouette (Track L b6/centred).
                    sc = np.where((med >= 0.13) & (med <= 0.80)
                                  & (fl <= 0.22) & (vf >= 0.25),
                                  sc * np.sqrt(vf), 0.0)
                    i = int(np.argmax(sc))
                    if sc[i] > 0.35:
                        results.append((float(sc[i]), shape, W.copy(),
                                        float(centres[i, 0] * ds),
                                        float(centres[i, 1] * ds),
                                        float(swd * ds), float(shd * ds)))
    if not results:
        return None
    results.sort(key=lambda r: -r[0])
    seeds = []
    for r in results:
        if any(r[1] == o[1] and abs(r[3] - o[3]) < 40
               and abs(r[4] - o[4]) < 40 and abs(r[5] - o[5]) < 60
               for o in seeds):
            continue
        seeds.append(r)
        if len(seeds) >= 4:
            break
    refined = []
    for _sc, shape, W, cx, cy, swd, shd in seeds:
        pts, nrm = _shape_boundary(shape, 256)
        # Two-stage refine (Track L): coarse size/centre grid first,
        # then fine around the winner. The old 13x13 sizes x 169
        # centres x 256 pts per seed was ~10s on glyph logos where
        # no silhouette exists.
        best = None
        for _stage, (_cr, _cs, _sr, _ss) in enumerate(
                ((36, 12, 60, 20), (12, 4, 16, 8))):
            if _stage == 1:
                if best is None:
                    break
                cx, cy, swd, shd = best[3], best[4], best[5], best[6]
            centres_r = np.array(
                [(cx + dx, cy + dy) for dy in range(-_cr, _cr + 1, _cs)
                 for dx in range(-_cr, _cr + 1, _cs)], float)
            for dsw in range(-_sr, _sr + 1, _ss):
                for dsh in range(-_sr, _sr + 1, _ss):
                    if swd + dsw < 80 or shd + dsh < 80:
                        continue
                    med, sc, fl, vf = _shape_step_score(
                        sm, centres_r, pts, nrm, swd + dsw, shd + dsh, W, 7)
                    sc = np.where((med >= 0.13) & (med <= 0.80)
                                  & (fl <= 0.22) & (vf >= 0.25),
                                  sc * np.sqrt(vf), 0.0)
                    i = int(np.argmax(sc))
                    if best is None or sc[i] > best[0]:
                        best = (float(sc[i]), shape, W,
                                float(centres_r[i, 0]), float(centres_r[i, 1]),
                                swd + dsw, shd + dsh, float(med[i]),
                                float(vf[i]))
        # Centred-logo prior + plausible silhouette aspect: a
        # clean facade produced a 357x155 house at centre
        # (0.27, 0.75) scoring 0.67 by aligning to window rows.
        if (best is not None and best[0] >= 0.55
                and 0.30 * w <= best[3] <= 0.70 * w
                and 0.30 * h <= best[4] <= 0.70 * h
                and 0.55 <= best[6] / max(1.0, best[5]) <= 1.35
                and best[5] <= 0.66 * w and best[6] <= 0.78 * h):
            refined.append(best)
    if not refined:
        return None
    refined.sort(key=lambda r: -r[0])
    score, shape, W, cx, cy, swd, shd, a_med, vf_best = refined[0]
    mask = np.zeros((h, w), np.uint8)
    if shape == "house":
        poly = np.array([(cx - swd / 2, cy + shd / 2),
                         (cx - swd / 2, cy - 0.08 * shd),
                         (cx, cy - shd / 2),
                         (cx + swd / 2, cy - 0.08 * shd),
                         (cx + swd / 2, cy + shd / 2)], np.int32)
        cv2.fillPoly(mask, [poly], 255)
    else:
        cv2.ellipse(mask, (int(cx), int(cy)),
                    (int(swd / 2), int(shd / 2)), 0, 0, 360, 255, -1)
    # Trim letter cut-outs / scene inclusions: keep pixels whose
    # alpha toward W against an inpainted background is consistent
    # with the boundary alpha, plus unmeasurable (B ~= W) pixels
    # and enclosed holes. Only adopt the trim if it keeps most of
    # the silhouette.
    bg = _inpaint_bg(sm, cv2.dilate(mask, np.ones((21, 21), np.uint8)),
                     dilate_px=1)
    bx, by, bw, bh = cv2.boundingRect(mask)
    alpha_m, den_m = _alpha_estimate_crop(
        sm, bg, W, (bx - 20, by - 20, bx + bw + 20, by + bh + 20))
    dev_m = _dev_map_crop(sm.astype(np.float32), bg,
                          (bx - 20, by - 20, bx + bw + 20, by + bh + 20))
    evid = (mask > 0) & (
        ((den_m > 400.0) & (dev_m > 3.0)
         & (alpha_m >= a_med - 0.18) & (alpha_m <= a_med + 0.25))
        | (den_m <= 400.0))
    if os.environ.get("WM_SDBG"):
        print(f"SIL-EVID frac={np.count_nonzero(evid) / max(1, np.count_nonzero(mask)):.3f}", flush=True)
    trim = _fill_holes(_close_crop(
        np.where(evid, 255, 0).astype(np.uint8), 15),
        max_area=int(0.25 * bw * bh))
    trim = cv2.bitwise_and(trim, cv2.dilate(mask, np.ones((9, 9), np.uint8)))
    if int(np.count_nonzero(trim)) >= 0.90 * int(np.count_nonzero(mask)):
        mask = trim
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    xs, ys, bw2, bh2 = cv2.boundingRect(mask)
    conf = float(np.clip(0.55 + 0.45 * score, 0.0, 0.95))
    region = Region(int(xs), int(ys), int(bw2), int(bh2), "logo", conf,
                    fill_box=False)
    fit = {"a": float(a_med), "W": W.astype(np.float32),
           "score": float(0.55 + 0.45 * score), "r2": float(score),
           "resid": 8.0, "inlier_frac": float(score)}
    if os.environ.get("WM_SDBG"):
        print(f"SILHOUETTE {shape} c=({cx:.0f},{cy:.0f}) {swd:.0f}x{shd:.0f} "
              f"a={a_med:.3f} score={score:.3f} vf={vf_best:.2f} cov="
              f"{np.count_nonzero(mask) / mask.size:.3f}", flush=True)
    return mask, fit, region, score


_ICON_POLY = [(0.0, -0.5), (0.5, -0.02), (0.38, -0.02), (0.38, 0.5),
              (-0.38, 0.5), (-0.38, -0.02), (-0.5, -0.02)]
_HOUSE_POLY = [(-0.5, 0.5), (-0.5, -0.08), (0.0, -0.5), (0.5, -0.08),
               (0.5, 0.5)]


def _poly_boundary(poly, n: int = 128):
    """Normalised perimeter points + inward normals for a polygon."""
    P = np.array(poly, float)
    lens = [float(np.hypot(*(P[(i + 1) % len(P)] - P[i])))
            for i in range(len(P))]
    pts, nrm = [], []
    for i in range(len(P)):
        a, b = P[i], P[(i + 1) % len(P)]
        e = (b - a) / max(1e-9, float(np.hypot(*(b - a))))
        cand = np.array([-e[1], e[0]])
        if np.dot(cand, -(a + b) / 2.0) < 0:
            cand = -cand
        cnt = max(3, int(round(n * lens[i] / sum(lens))))
        for t in np.linspace(0, 1, cnt, endpoint=False):
            pts.append(a + t * (b - a))
            nrm.append(cand)
    return np.array(pts), np.array(nrm)


def _icon_shape_search(sm, Ws, centre_box, sizes, shapes=("icon",),
                       step_xy=None, topk=0):
    """Boundary-step search for a coloured icon silhouette.

    A translucent icon steps toward one of its colours W by the
    same alpha along its whole perimeter, even where the scene
    behind it changes (windows, brick): per boundary point the
    step vector must match a*(W - I_out) for some model colour,
    with a consistent alpha across points. Scene shapes aligned
    to architecture fail the alpha-consistency / residual gates.
    Measured (palette Ws): true icons score 0.72-0.88, clean
    controls <= 0.29. Returns (score, cx, cy, size, shape,
    median_alpha, good_frac) or None."""
    h, w = sm.shape[:2]
    if topk and min(h, w) >= 640:
        # Coarse ranking at half scale (Track L): centre/size
        # candidates scale back up; fine refinement stays full-res
        # because the boundary peak is narrow.
        _sm_h = cv2.resize(sm, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        _cands_h = _icon_shape_search(
            _sm_h, Ws,
            (centre_box[0] / 2, centre_box[1] / 2,
             centre_box[2] / 2, centre_box[3] / 2),
            [sz / 2 for sz in sizes], shapes=shapes, topk=topk)
        if not _cands_h:
            return _cands_h
        return [(sc, cx * 2, cy * 2, sz * 2, shape, med, gf)
                for (sc, cx, cy, sz, shape, med, gf) in _cands_h]
    x0, y0, x1, y1 = centre_box
    if step_xy is None:
        step_xy = (max(6.0, min(h, w) / 96.0), max(12.0, min(h, w) / 48.0))
    cxs = np.arange(max(0.05 * w, x0), min(0.95 * w, x1) + 1, step_xy[0])
    cys = np.arange(max(0.05 * h, y0), min(0.95 * h, y1) + 1, step_xy[1])
    if len(cxs) == 0 or len(cys) == 0 or not Ws:
        return None
    centres = np.array([(x, y) for y in cys for x in cxs], float)
    polys = {"icon": _ICON_POLY, "house": _HOUSE_POLY}
    best = None
    _cands = []
    for shape in shapes:
        pts, nrm = _poly_boundary(polys[shape], 96)
        for size in sizes:
            if size < 48 or size > 0.55 * min(h, w) * 1.6:
                continue
            bx = centres[:, 0:1] + pts[None, :, 0] * size
            by = centres[:, 1:2] + pts[None, :, 1] * size
            off = 4.0
            xi = np.clip(np.round(bx + nrm[None, :, 0] * off).astype(int), 0, w - 1)
            yi = np.clip(np.round(by + nrm[None, :, 1] * off).astype(int), 0, h - 1)
            xo = np.clip(np.round(bx - nrm[None, :, 0] * off).astype(int), 0, w - 1)
            yo = np.clip(np.round(by - nrm[None, :, 1] * off).astype(int), 0, h - 1)
            Ii = sm[yi, xi].astype(np.float32)
            Io = sm[yo, xo].astype(np.float32)
            sv = Ii - Io
            good = np.zeros(sv.shape[:2], bool)
            bestv = np.zeros(sv.shape[:2], np.float32)
            s2 = np.sum(sv * sv, axis=2)
            for W in Ws:
                d = W[None, None, :] - Io
                den = np.sum(d * d, axis=2)
                v = np.sum(sv * d, axis=2) / np.maximum(den, 1.0)
                # resid of s vs v*d without building pred:
                resid = np.sqrt(np.maximum(s2 - v * v * den, 0.0))
                pn = np.abs(v) * np.sqrt(np.maximum(den, 0.0))
                g = ((den > 2500.0) & (v >= 0.08) & (v <= 0.95)
                     & (resid < np.maximum(10.0, 0.45 * np.maximum(pn, 1.0))))
                upd = g & ~good
                bestv[upd] = v[upd]
                good |= g
            nostep = s2 <= 16.0
            if topk:
                # Coarse ranking with approximate alpha consistency
                # (mean instead of median): without it scene shapes
                # outscore the true icon and crowd it out of topk
                # (Track L: scene 0.75 vs true icon 0.58 fine).
                _gc = np.maximum(1, good.sum(axis=1))
                med = (np.where(good, bestv, 0.0).sum(axis=1) / _gc).astype(np.float32)
                cons = ((good & (np.abs(bestv - med[:, None]) <= 0.18)).sum(axis=1)
                        / _gc)
                score = good.mean(axis=1) * cons - 0.5 * nostep.mean(axis=1)
            else:
                with np.errstate(all="ignore"):
                    med = np.nanmedian(np.where(good, bestv, np.nan), axis=1)
                med = np.where(np.isfinite(med), med, 0.0)
                cons = ((good & (np.abs(bestv - med[:, None]) <= 0.18)).sum(axis=1)
                        / np.maximum(1, good.sum(axis=1)))
                score = good.mean(axis=1) * cons - 0.5 * nostep.mean(axis=1)
            i = int(np.argmax(score))
            if best is None or score[i] > best[0]:
                best = (float(score[i]), float(centres[i, 0]),
                        float(centres[i, 1]), float(size), shape,
                        float(med[i]), float(good[i].mean()))
            if topk:
                for j in np.argsort(score)[::-1][:12]:
                    if score[j] > 0.30:
                        _cands.append((float(score[j]),
                                       float(centres[j, 0]),
                                       float(centres[j, 1]), float(size),
                                       shape, float(med[j]),
                                       float(good[j].mean())))
    if topk:
        _cands.sort(key=lambda t: -t[0])
        _diverse = []
        for _cand in _cands:
            if any(abs(_cand[1] - _o[1]) < 26 and abs(_cand[2] - _o[2]) < 26
                   and abs(_cand[3] - _o[3]) < 26 for _o in _diverse):
                continue
            _diverse.append(_cand)
            if len(_diverse) >= topk:
                break
        return _diverse
    return best


def _icon_poly_mask(shape, cx, cy, size, h, w):
    poly = _ICON_POLY if shape == "icon" else _HOUSE_POLY
    mask = np.zeros((h, w), np.uint8)
    pts = np.array([(cx + px * size, cy + py * size) for px, py in poly],
                   np.int32)
    cv2.fillPoly(mask, [pts], 255)
    return mask


def _boundary_model_candidates(sm, mask, max_models: int = 8):
    """Logo (alpha, W) candidates from a mask's boundary steps.

    Across a translucent mark's boundary, I_in - I_out =
    a*(W - I_out). Implied W values at the true alpha cluster
    tightly at the logo colours; scene boundaries scatter.
    Returns [(count, a, W)] sorted by boundary support."""
    h, w = sm.shape[:2]
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                               cv2.CHAIN_APPROX_NONE)
    pts = [c[:, 0, :] for c in cnts if cv2.contourArea(c) > 400]
    if not pts:
        return []
    P = np.vstack(pts)[::3].astype(float)
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    gx = cv2.Sobel(dist, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(dist, cv2.CV_32F, 0, 1, ksize=3)
    xi = np.clip(P[:, 0].astype(int), 0, w - 1)
    yi = np.clip(P[:, 1].astype(int), 0, h - 1)
    nx, ny = gx[yi, xi], gy[yi, xi]
    nn = np.hypot(nx, ny)
    ok = nn > 0.1
    if np.count_nonzero(ok) < 60:
        return []
    P, nx, ny = P[ok], nx[ok] / nn[ok], ny[ok] / nn[ok]
    off = 5.0
    Ii = sm[np.clip(np.round(P[:, 1] + ny * off).astype(int), 0, h - 1),
            np.clip(np.round(P[:, 0] + nx * off).astype(int), 0, w - 1)
            ].astype(np.float32)
    Io = sm[np.clip(np.round(P[:, 1] - ny * off).astype(int), 0, h - 1),
            np.clip(np.round(P[:, 0] - nx * off).astype(int), 0, w - 1)
            ].astype(np.float32)
    sv = Ii - Io
    sel = np.linalg.norm(sv, axis=1) > 15.0
    if np.count_nonzero(sel) < 60:
        return []
    sv, Io = sv[sel], Io[sel]
    out = []
    for a in (0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.75, 0.85):
        Wimp = Io + sv / a
        okw = np.all((Wimp >= -15) & (Wimp <= 270), axis=1)
        if np.count_nonzero(okw) < 25:
            continue
        bins = np.round(Wimp[okw] / 28.0).astype(int)
        keys, counts = np.unique(bins, axis=0, return_counts=True)
        for k in np.argsort(counts)[::-1][:4]:
            if counts[k] < 22:
                continue
            inl = np.all(bins == keys[k], axis=1)
            Wmed = np.median(Wimp[okw][inl], axis=0)
            if np.any(Wmed < -10) or np.any(Wmed > 265):
                continue
            # Joint refit on the cluster's boundary steps:
            # s = a*W - a*Io, so regressing s on Io (channels
            # pooled) gives slope -a and intercept a*W. The
            # bin alpha is only a grid guess; the refit alpha
            # is what deblending needs.
            idx = np.nonzero(okw)[0][inl]
            Io_c, s_c = Io[idx], sv[idx]
            x = Io_c.reshape(-1).astype(np.float64)
            y = s_c.reshape(-1).astype(np.float64)
            if len(x) >= 90 and np.std(x) > 5.0:
                slope, intercept = np.polyfit(x, y, 1)
                a_fit = float(-slope)
                if 0.05 <= a_fit <= 0.85:
                    # Per-channel intercept with shared slope.
                    inter = np.median(s_c + a_fit * Io_c, axis=0)
                    W_fit = inter / a_fit
                    if not (np.any(W_fit < -15) or np.any(W_fit > 270)):
                        pred = a_fit * (W_fit[None, :] - Io)
                        resid = np.linalg.norm(sv - pred, axis=1)
                        support = int(np.count_nonzero(resid < 14.0))
                        out.append((support, a_fit,
                                    W_fit.astype(np.float32)))
                        continue
            out.append((int(counts[k]), float(a),
                        Wmed.astype(np.float32)))
    out.sort(key=lambda t: -t[0])
    dedup = []
    for cnt, a, W in out:
        if any(float(np.linalg.norm(W - W2)) < 45.0
               for _c2, _a2, W2 in dedup):
            continue
        dedup.append((cnt, a, W))
        if len(dedup) >= max_models:
            break
    return dedup


def _wordmark_rebuild(sm, ctx, icon_box, side, models):
    """Rebuild a wordmark mask beside a found icon.

    Seed pixels fitting each (a, W) model against the median
    background, then grow rounds against inpainted backgrounds,
    bounded to the wordmark zone. Runs in zone-crop coordinates
    (Track L: full-frame alpha/resid/dilate per model-round was
    ~5s). Returns (mask, evidence_area)."""
    h, w = sm.shape[:2]
    ix, iy, iw, ih = icon_box
    if side == "right":
        zone_box = (ix + iw - 0.05 * ih, iy + 0.10 * ih,
                    ix + iw + 2.45 * ih, iy + 1.02 * ih)
    elif side == "left":
        zone_box = (ix - 2.45 * ih, iy + 0.10 * ih,
                    ix + 0.05 * ih, iy + 1.02 * ih)
    elif side == "below":
        zone_box = (ix - 0.9 * iw, iy + ih - 0.05 * ih,
                    ix + 1.9 * iw, iy + ih + 1.15 * ih)
    else:
        zone_box = (ix - 0.9 * iw, iy - 1.15 * ih,
                    ix + 1.9 * iw, iy + 0.05 * ih)
    zx0, zy0, zx1, zy1 = _crop_box(tuple(int(v) for v in zone_box), h, w)
    if zx1 - zx0 < 40 or zy1 - zy0 < 30:
        return None, 0
    # Crop = zone + 80px margin (grow dilations reach 71px).
    cx0, cy0 = max(0, zx0 - 80), max(0, zy0 - 80)
    cx1, cy1 = min(w, zx1 + 80), min(h, zy1 + 80)
    ch, cw = cy1 - cy0, cx1 - cx0
    sm_c = sm[cy0:cy1, cx0:cx1]
    bg_c = ctx["bg"][cy0:cy1, cx0:cx1]
    dev_c = ctx["dev"][cy0:cy1, cx0:cx1]
    img_f = sm_c.astype(np.float32)
    zone = np.zeros((ch, cw), bool)
    zone[zy0 - cy0 : zy1 - cy0, zx0 - cx0 : zx1 - cx0] = True
    cand = np.zeros((ch, cw), np.uint8)
    evidence = 0
    for a_m, W_m in models[:3]:
        alpha, den = _alpha_estimate(sm_c, bg_c, W_m)
        pred = bg_c.astype(np.float32) + np.clip(alpha, 0, 1)[..., None] * (
            W_m[None, None, :] - bg_c.astype(np.float32))
        resid = np.max(np.abs(img_f - pred), axis=2)
        good = (zone & (dev_c > 5.0) & (np.abs(alpha - a_m) <= 0.18)
                & (resid < 16.0) & (den > 400.0))
        mk = np.where(good, 255, 0).astype(np.uint8)
        tmp = np.zeros_like(mk)
        for c in _components(mk):
            if c["area"] >= 40 and c["h"] <= 0.3 * h and c["w"] <= 0.35 * w:
                roi = tmp[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]]
                roi[c["labels"][c["y"]:c["y"] + c["h"],
                                c["x"]:c["x"] + c["w"]] == c["label"]] = 255
        mk = tmp
        base_area = max(1, int(np.count_nonzero(mk)))
        if base_area < 120:
            continue
        for rnd, dil in ((1, 61), (2, 21), (3, 21)):
            bgmask_c = cv2.dilate(
                _fill_holes(cv2.dilate(mk, np.ones((dil, dil), np.uint8))),
                np.ones((7, 7), np.uint8))
            cnts, _ = cv2.findContours(
                cv2.dilate(mk, np.ones((21, 21), np.uint8)),
                cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if cnts:
                pts = np.vstack([cc.reshape(-1, 2) for cc in cnts])
                hull = np.zeros((ch, cw), np.uint8)
                cv2.drawContours(hull, [cv2.convexHull(pts)], -1, 255,
                                 cv2.FILLED)
                if (np.count_nonzero(hull) < 40 * base_area
                        and np.count_nonzero(hull) < 0.35 * h * w):
                    bgmask_c = cv2.bitwise_or(
                        cv2.dilate(hull, np.ones((25, 25), np.uint8)),
                        bgmask_c)
            # Inpaint on the zone crop only (80px margin): full-frame
            # inpaint per model/round/side dominated standalone time.
            bg2 = _inpaint_bg(sm_c, bgmask_c, dilate_px=1)
            alpha2, _den2 = _alpha_estimate(sm_c, bg2, W_m)
            dev2 = np.max(np.abs(img_f - bg2.astype(np.float32)), axis=2)
            bfix = (img_f - a_m * W_m[None, None, :]) / max(1e-3, 1.0 - a_m)
            dist_fix = np.max(np.abs(bfix - bg2.astype(np.float32)), axis=2)
            grow_zone = zone if rnd == 1 else (
                zone & (cv2.dilate(mk, np.ones((71, 71), np.uint8)) > 0))
            for _step in range(8):
                near = cv2.dilate(mk, np.ones((25, 25), np.uint8)) > 0
                grow = (near & grow_zone & (dev2 > 4.0)
                        & (alpha2 >= a_m - 0.18) & (alpha2 <= a_m + 0.45)
                        & (dist_fix <= 32.0))
                grown = cv2.bitwise_or(
                    mk, np.where(grow, 255, 0).astype(np.uint8))
                if (np.array_equal(grown, mk)
                        or np.count_nonzero(grown) > 14 * base_area):
                    break
                mk = grown
        evidence += int(np.count_nonzero(mk))
        cand = cv2.bitwise_or(cand, mk)
    if evidence < 300:
        return None, evidence
    close_k = int(np.clip(round(0.06 * ih) | 1, 7, 17))
    cand = _fill_holes(_close_crop(cand, close_k),
                       max_area=int(0.025 * ih * ih))
    cand = cv2.dilate(cand, np.ones((3, 3), np.uint8))
    cand = cv2.bitwise_and(cand, np.where(zone, 255, 0).astype(np.uint8))
    out = np.zeros((h, w), np.uint8)
    out[cy0:cy1, cx0:cx1] = cand
    return out, evidence


def _palette_Ws():
    pal = []
    for hue in range(0, 180, 30):
        for sat, val in ((255, 90), (255, 240)):
            pal.append(cv2.cvtColor(
                np.uint8([[[hue, sat, val]]]),
                cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32))
    pal += [np.full(3, 255.0, np.float32), np.zeros(3, np.float32)]
    return pal


def _icon_wordmark_standalone(sm, ctx, centre_box=None, ratio=0.55):
    """Icon+wordmark logo search with no glyph anchor.

    Palette-colour boundary search for the icon, logo models
    derived from the icon boundary itself, then wordmark rebuild
    beside it. Both gates must pass (icon score and wordmark
    seed evidence), so clean scenes stay clean. Several refined
    icon hits are tried in score order: scene structure can
    outscore the true icon, but only the true icon has a
    wordmark beside it. Returns (mask, [region], conf) or None."""
    h, w = sm.shape[:2]
    Ws = _palette_Ws()
    sizes = [f * min(h, w) for f in
             (0.12, 0.15, 0.18, 0.21, 0.24, 0.28, 0.32, 0.36, 0.42)]
    cands = _icon_shape_search(
        sm, Ws, centre_box or (0.12 * w, 0.18 * h, 0.88 * w, 0.82 * h),
        sizes, topk=16)
    hits = []
    for cand in cands or []:
        fine = _icon_shape_search(
            sm, Ws, (cand[1] - 9, cand[2] - 13, cand[1] + 9, cand[2] + 13),
            [cand[3] + d for d in (-14, -9, -5, 0, 5, 9, 14)],
            shapes=(cand[4],), step_xy=(2.0, 2.0))
        if fine is not None and fine[0] >= 0.52 and fine[5] <= 0.92:
            hits.append(fine)
    hits.sort(key=lambda t: -t[0])
    # Dedupe near-identical hits.
    uniq = []
    for hit in hits:
        if any(abs(hit[1] - u[1]) < 24 and abs(hit[2] - u[2]) < 24
               and abs(hit[3] - u[3]) < 32 for u in uniq):
            continue
        uniq.append(hit)
    if os.environ.get("WM_SDBG"):
        print(f"ICON-STANDALONE hits={uniq[:5]}", flush=True)
    for hit in uniq[:3]:
        sc, cx, cy, sz, shape, a_med, _gf = hit
        icon_m = _icon_poly_mask(shape, cx, cy, sz, h, w)
        icon_area = int(np.count_nonzero(icon_m))
        if icon_area == 0 or icon_area > 0.16 * h * w:
            continue
        bmodels = _boundary_model_candidates(sm, icon_m)
        models = [(a, W) for _c, a, W in bmodels[:3]]
        if not models:
            continue
        ibox = (int(cx - sz / 2), int(cy - sz / 2), int(sz), int(sz))
        best = None
        for side in ("right", "left", "below", "above"):
            if side in ("below", "above") and not (
                    best is not None and best[1] >= 0.25 * icon_area):
                continue  # vertical wordmark only on partial horizontal evidence
            cand_r, ev_r = _wordmark_rebuild(sm, ctx, ibox, side, models)
            if os.environ.get("WM_SDBG"):
                print(f"ICON-STANDALONE wordmark {side} ev={ev_r} ratio={ev_r/max(1,icon_area):.3f} hit={hit}",
                      flush=True)
            if cand_r is not None and (best is None or ev_r > best[1]):
                best = (cand_r, ev_r)
            if best is not None and best[1] >= ratio * icon_area \
                    and side == "left":
                break  # horizontal wordmark found; skip vertical
        # Small scene icons (f1 windows sz=115 ratio 0.73) mimic a
        # wordmark; the low 0.55 ratio is only trusted for large
        # centred icons (centred glyph sz=175 ratio 0.60). True
        # small logos show ratio >1.2 (b1/b2/b5).
        ratio_eff = ratio if (ratio < 0.55 or sz >= 0.16 * min(h, w)) else 0.90
        if best is None or best[1] < ratio_eff * icon_area:
            continue
        mask = cv2.bitwise_or(
            cv2.dilate(icon_m, np.ones((3, 3), np.uint8)), best[0])
        if np.count_nonzero(mask) > 0.24 * h * w:
            continue
        bx, by, bw, bh = cv2.boundingRect(mask)
        conf = float(np.clip(0.55 + 0.4 * sc, 0, 0.95))
        return mask, Region(int(bx), int(by), int(bw), int(bh), "logo",
                            conf, fill_box=False), conf
    return None


_LARGE_LOGO_CACHE: dict = {}


def _detect_large_logo(bgr, ctx, reduced=False, lite=False,
                       evidence_gate=False, alpha_regions=None):
    """Cached wrapper: detection, classification corroboration and
    weak probes all run this expensive pass on the same photo;
    identical inputs must not repay tens of seconds each time."""
    import hashlib
    key = (hashlib.blake2b(bgr.tobytes(), digest_size=12).digest(),
           bgr.shape, bool(reduced), bool(lite), bool(evidence_gate),
           tuple((r.x, r.y, r.w, r.h) for r in (alpha_regions or [])))
    hit = _LARGE_LOGO_CACHE.get(key)
    if hit is not None:
        mask, regions, conf = hit
        return mask.copy(), list(regions), conf
    mask, regions, conf = _detect_large_logo_uncached(
        bgr, ctx, reduced=reduced, lite=lite,
        evidence_gate=evidence_gate, alpha_regions=alpha_regions)
    if len(_LARGE_LOGO_CACHE) > 4:
        _LARGE_LOGO_CACHE.clear()
    _LARGE_LOGO_CACHE[key] = (mask.copy(), list(regions), conf)
    return mask, regions, conf


def _detect_large_logo_uncached(bgr: np.ndarray, ctx: dict, reduced: bool = False, lite: bool = False, evidence_gate: bool = False, alpha_regions=None) -> tuple[np.ndarray, list[Region], float]:
    """Large translucent centred logo (solid silhouette or glyph logo).

    reduced=True when another hard pass already explains the
    mark strongly (diagonal bands / flat graphic): this pass
    then only checks for a coexisting centred logo with a small
    candidate budget instead of exhaustively fitting scene
    blobs the other pass already accounted for."""
    _t_large0 = time.time()
    h, w = bgr.shape[:2]
    area_img = h * w
    sm = ctx["sm"]
    _silhouette = _detect_silhouette_shape(sm)  # even reduced: flat/corner partial finds must not hide a centred silhouette (b8 full rec was 0.364)
    if _silhouette is not None and _silhouette[3] >= 0.75:
        # Boundary-step evidence this strong is the centred
        # silhouette itself; seed/glyph phases only add scene
        # blobs and tens of seconds.
        return _silhouette[0], [_silhouette[2]], _silhouette[2].confidence
    if lite:
        # Another pass already explains the mark (alpha text row);
        # only a strong coexisting centred silhouette is checked.
        # A coexisting coloured glyph logo would be missed here --
        # honest limit, traded for seconds-per-photo (Track L).
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    if not reduced:
        # Icon+wordmark standalone before solid/glyph (Track L):
        # boundary-step icon + wordmark evidence finds coloured
        # centred logos in ~5s where glyph RANSAC took 15-25s and
        # was load-fragile (b1 rec 0.83, b2 0.89 standalone).
        # Glyph remains the fallback when standalone fails.
        _sa = _icon_wordmark_standalone(sm, ctx)
        if _sa is not None:
            return _sa[0], [_sa[1]], _sa[2]
        # Alpha-row anchored icon search (b4): a centred alpha-text
        # row is wordmark evidence; the icon sits beside it but
        # scene candidates crowd it out of the global coarse topk.
        # Anchoring the search box left of the row + a lower
        # wordmark ratio (the row itself is independent evidence)
        # recovers large logos (b4 true fine 0.579, ratio 0.41).
        for _ar in (alpha_regions or []):
            _acy = _ar.y + _ar.h / 2.0
            if not (0.22 * h <= _acy <= 0.78 * h):
                continue
            _sa = _icon_wordmark_standalone(
                sm, ctx,
                centre_box=(0.06 * w, max(0.10 * h, _acy - 0.28 * h),
                            max(0.20 * w, float(_ar.x)),
                            min(0.90 * h, _acy + 0.28 * h)),
                ratio=0.35)
            if _sa is not None:
                return _sa[0], [_sa[1]], _sa[2]
            break
    if evidence_gate and _silhouette is None:
        # Clean-photo fast path (Track M): every cheap pass was
        # empty and neither silhouette nor icon+wordmark evidence
        # exists, so the solid/glyph RANSAC phases (10s+ on clean
        # photos) are skipped. A glyph-only mark with no icon,
        # silhouette, text, alpha-row or corner evidence is the
        # honest miss traded for seconds-per-photo; classify still
        # routes weak-probe photos to manual review, never clean
        # by assertion in the service layer.
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    gray = ctx["gray"]
    dev = ctx["dev"]
    edges = ctx["edges"]
    ksize = max(25, min(61, _odd(min(h, w) / 11)))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    opened = cv2.morphologyEx(gray, cv2.MORPH_OPEN, kern)
    closed = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kern)
    d_open = cv2.GaussianBlur(gray.astype(np.float32) - opened.astype(np.float32), (0, 0), 3)
    d_close = cv2.GaussianBlur(closed.astype(np.float32) - gray.astype(np.float32), (0, 0), 3)
    morph_seed_maps = [
        cv2.morphologyEx(np.where(d_open > 10.0, 255, 0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)),
        cv2.morphologyEx(np.where(d_close > 10.0, 255, 0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)),
        cv2.morphologyEx(np.where(dev > 12.0, 255, 0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)),
    ]
    seed_maps = []
    # Alpha-classification seed maps toward white/black: a white logo
    # outline touching a door outline merges into one morphology
    # seed, but its pixels still classify toward white on their own.
    bg_big = np.stack([cv2.medianBlur(sm[:, :, ch], 51) for ch in range(3)], axis=2)
    dev_big = np.max(np.abs(sm.astype(np.float32) - bg_big.astype(np.float32)), axis=2)
    for W_fixed in (255.0, 0.0):
        W_vec = np.full(3, W_fixed, dtype=np.float32)
        alpha_w, _den_w = _alpha_estimate(sm, bg_big, W_vec)
        pred_w = bg_big.astype(np.float32) + np.clip(alpha_w, 0, 1)[..., None] * (W_vec - bg_big.astype(np.float32))
        resid_w = np.max(np.abs(sm.astype(np.float32) - pred_w), axis=2)
        keep_w = np.where((dev_big > 3.0) & (alpha_w >= 0.08) & (alpha_w <= 0.65) & (resid_w < 14.0), 255, 0).astype(np.uint8)
        keep_w = cv2.morphologyEx(keep_w, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        # Edge fragments only: dilate to connect the outline network.
        keep_w = cv2.dilate(keep_w, np.ones((9, 9), np.uint8))
        seed_maps.append(keep_w)
    # Alpha-classification maps first: their candidates are
    # watermark-shaped; morphology maps can accept a scene blob
    # (door) that then blocks the logo fragments by overlap.
    seed_maps.extend(morph_seed_maps)
    # Whiteness-bump seed maps: a faint white logo on a white wall
    # deviates only ~5 grey levels from the median background
    # (below every dev seed threshold), but its whiteness bump
    # against wide-blur surroundings is strong and silhouette-
    # shaped. Dark marks give the mirrored negative bump.
    _hsv_b = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    _white_b = np.clip(_hsv_b[:, :, 2].astype(np.float32)
                       - _hsv_b[:, :, 1].astype(np.float32), 0, 255)
    _bump_b = _white_b - cv2.GaussianBlur(
        _white_b, (0, 0), sigmaX=max(8.0, min(h, w) / 8.0))
    seed_maps.append(cv2.morphologyEx(
        np.where(_bump_b > 8.0, 255, 0).astype(np.uint8),
        cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)))
    seed_maps.append(cv2.morphologyEx(
        np.where(_bump_b < -8.0, 255, 0).astype(np.uint8),
        cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)))

    def _seeds_from(smap: np.ndarray) -> list[dict]:
        out = []
        for c in _components(smap):
            x, y, bw, bh, area = c["x"], c["y"], c["w"], c["h"], c["area"]
            if area < max(60, area_img * 0.00015):
                continue
            if bw < 0.012 * w or bw > 0.62 * w or bh < 0.015 * h or bh > 0.62 * h:
                continue
            if x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2:
                continue
            cx, cy = x + bw / 2.0, y + bh / 2.0
            if not (0.08 * w <= cx <= 0.92 * w and 0.08 * h <= cy <= 0.92 * h):
                continue
            _sm = np.zeros((h, w), dtype=np.uint8)
            _sm[y : y + bh, x : x + bw] = np.where(
                c["labels"][y : y + bh, x : x + bw] == c["label"], 255, 0).astype(np.uint8)
            out.append({"x": x, "y": y, "w": bw, "h": bh, "area": area, "mask": _sm})
        return out

    seeds_by_map = [_seeds_from(m) for m in seed_maps]
    all_seeds = [s for lst in seeds_by_map for s in lst]
    if not all_seeds:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    out_mask = np.zeros((h, w), dtype=np.uint8)
    out_regions: list[Region] = []
    best_conf = 0.0
    accepted_solid = np.zeros((h, w), dtype=np.uint8)
    solid_records: list[tuple[np.ndarray, dict, Region]] = []
    _silhouette_region = None
    if _silhouette is not None and not (
            _silhouette[3] < 0.67
            and float(np.count_nonzero(_silhouette[0])) > 0.16 * area_img) and not (
            # Opaque frame-filling silhouette = the scene house itself
            # (clean synthetic home a=0.711 cov 0.122); semi-transparent
            # logo silhouettes fit a<=~0.5.
            float(_silhouette[1].get("a", 0.0)) > 0.65
            and float(np.count_nonzero(_silhouette[0])) > 0.08 * area_img):
        # A frame-filling weak silhouette is scene architecture
        # (f1: house outline score 0.637 cov 0.195, prec 0.057);
        # seeding it as a solid record cleans the house, not the
        # logo. Strong silhouettes (b7 0.926 cov 0.19) return early.
        _sm_mask, _sm_fit, _sm_region, _sm_score = _silhouette
        _silhouette_region = _sm_region
        solid_records.append((_sm_mask, _sm_fit, _sm_region))
        out_mask = cv2.bitwise_or(out_mask, _sm_mask)
        accepted_solid = cv2.bitwise_or(accepted_solid, _sm_mask)
        out_regions.append(_sm_region)
        best_conf = max(best_conf, _sm_region.confidence)
    # Cross-map candidate dedup + budget: the same silhouette
    # seeds from several of the 7 maps; fitting near-identical
    # boxes repeatedly was most of the detector's cost.
    _evaluated_boxes: list[tuple[int, int, int, int]] = []
    _solid_budget = [3 if reduced else 6]

    def _sdbg(msg):
        if os.environ.get("WM_SDBG"):
            print(msg, flush=True)


    def _fit_models(sm_img, bg_est, band_in):
        free_fit = _fit_alpha_model(sm_img, bg_est, band_in)
        models = []
        if free_fit is not None and not (np.any(free_fit["W"] < -25) or np.any(free_fit["W"] > 280)):
            models.append(free_fit)
        sel = band_in > 0
        I = sm_img[sel].astype(np.float32)
        B = bg_est[sel].astype(np.float32)
        for W_fixed in (255.0, 0.0):
            d = W_fixed - B
            denom = float(np.sum(d * d))
            if denom < 1.0:
                continue
            a_fixed = float(np.sum((I - B) * d) / denom)
            pred = B + a_fixed * d
            resid = float(np.sqrt(np.mean((I - pred) ** 2)))
            # Trimmed resid: a merged candidate (door outline + logo)
            # should not let scene pixels veto the watermark model.
            px_r = np.sqrt(np.mean((I - pred) ** 2, axis=1))
            inl = px_r < max(10.0, 0.6 * resid)
            if np.count_nonzero(inl) >= max(120, 0.35 * len(I)):
                a2 = float(np.sum((I[inl] - B[inl]) * d[inl]) / max(1.0, float(np.sum(d[inl] * d[inl]))))
                pred2 = B[inl] + a2 * d[inl]
                resid2 = float(np.sqrt(np.mean((I[inl] - pred2) ** 2)))
                if resid2 < resid and 0.06 <= a2 <= 0.92:
                    a_fixed, resid = a2, resid2
            ss_tot = float(np.sum((I - np.mean(I, axis=0)) ** 2))
            r2 = 1.0 - float(np.sum((I - pred) ** 2)) / ss_tot if ss_tot > 0 else 0.0
            models.append({"a": a_fixed, "W": np.full(3, W_fixed, dtype=np.float32), "b_std": float(np.mean(np.std(B, axis=0))), "resid": resid, "r2": r2, "slope": 1.0 - a_fixed})
        # Multi-colour logos (navy + orange + white parts) cannot fit
        # one W over the whole band: fit per deviation-direction
        # cluster and let the strongest cluster model compete.
        dev_b = I - B
        norms_b = np.linalg.norm(dev_b, axis=1)
        strong_b = norms_b > 12.0
        if np.count_nonzero(strong_b) >= 150:
            unit_b = dev_b[strong_b] / np.maximum(norms_b[strong_b][:, None], 1e-6)
            clusters_b: list[list] = []
            step_b = max(1, len(unit_b) // 800)
            for u in unit_b[::step_b]:
                placed = False
                for cl in clusters_b:
                    cd = cl[0] / max(1e-6, float(np.linalg.norm(cl[0])))
                    if float(u @ cd) > 0.75:
                        cl[0] = cl[0] + u
                        cl[1] += 1
                        placed = True
                        break
                if not placed:
                    clusters_b.append([u.copy(), 1])
            clusters_b.sort(key=lambda cl: cl[1], reverse=True)
            sel_idx = np.nonzero(sel)
            for cl in clusters_b[:3]:
                if cl[1] < 0.12 * float(np.count_nonzero(strong_b)) / max(1, step_b):
                    continue
                cd = (cl[0] / max(1e-6, float(np.linalg.norm(cl[0])))).astype(np.float32)
                cos_b = (dev_b @ cd) / np.maximum(norms_b, 1e-6)
                member = strong_b & (cos_b > 0.6)
                if np.count_nonzero(member) < 120:
                    continue
                sub_mask = np.zeros(band_in.shape, dtype=np.uint8)
                sub_mask[sel_idx[0][member], sel_idx[1][member]] = 255
                sub_fit = _fit_alpha_model(sm_img, bg_est, sub_mask)
                if sub_fit is not None and not (np.any(sub_fit["W"] < -25) or np.any(sub_fit["W"] > 280)):
                    sub_fit = dict(sub_fit)
                    sub_fit["inlier_frac"] = float(np.count_nonzero(member)) / float(len(I))
                    models.append(sub_fit)
        models = [m for m in models if 0.06 <= m["a"] <= 0.92]
        if not models:
            return None, float(np.sqrt(np.mean((I - B) ** 2)))
        # Score by band inlier fraction: the right model explains a
        # large share of band pixels at its alpha; spurious low-alpha
        # fits explain few. Among near-best resid, prefer translucent.
        dev_px = np.sqrt(np.mean((I - B) ** 2, axis=1))
        for m in models:
            d_m = m["W"].astype(np.float32) - B
            denom_m = np.sum(d_m * d_m, axis=1)
            alpha_m = np.sum((I - B) * d_m, axis=1) / np.maximum(denom_m, 1e-6)
            pred_m = B + np.clip(alpha_m, 0, 1)[:, None] * d_m
            px_m = np.max(np.abs(I - pred_m), axis=1)
            measurable = (denom_m > 400.0) & (dev_px > 6.0)
            m["inlier_frac"] = float(
                np.count_nonzero(measurable & (px_m < 12.0) & (alpha_m >= m["a"] - 0.16) & (alpha_m <= m["a"] + 0.16))
                / max(1, np.count_nonzero(measurable))
            )
        good = [m for m in models if m["resid"] <= 15.0]
        if good:
            best = max(good, key=lambda m: (m["inlier_frac"], -m["resid"]))
        else:
            best = min(models, key=lambda m: m["resid"])
        return best, float(np.sqrt(np.mean((I - B) ** 2)))

    # ---- solid silhouettes, evaluated per seed map so a scene band
    # from one map cannot merge into a logo shape from another ----
    close_k = max(15, int(0.028 * min(h, w)))
    for map_idx, map_seeds in enumerate(seeds_by_map):
        if not map_seeds:
            continue
        # Deterministic candidate budgets carry the speed; the
        # time cap is only a pathological-load safety net. Tight
        # time guards made the accepted mask load-dependent
        # (Track N real photo). Alpha maps come first: once a
        # record exists, later morphology/bump maps mostly add
        # scene candidates that outvote the logo (h2 rec .74->.22
        # when every map ran), so stop after the alpha maps + one.
        if solid_records and map_idx >= 3:
            break
        if time.time() - _t_large0 > (25.0 if reduced else 45.0):
            break
        seed_mask_map = np.zeros((h, w), dtype=np.uint8)
        for s in map_seeds:
            seed_mask_map = cv2.bitwise_or(seed_mask_map, s["mask"])
        # Alpha-classification maps yield outline fragments; a wider
        # closing bridges them into the full silhouette candidate.
        close_k_map = close_k * 2 if map_idx < 2 else close_k
        solid_map = _fill_holes(_close_crop(seed_mask_map, close_k_map))
        # Candidates: components of the closed seed map, plus per-seed
        # candidates (closing the whole map can merge a logo with
        # neighbouring scene seeds into one low-fill blob).
        cand_list: list[tuple[int, int, int, int, int, np.ndarray]] = []
        seen_keys: set[tuple[int, int, int, int]] = set()
        for c in _components(solid_map):
            key = (c["x"], c["y"], c["w"], c["h"])
            seen_keys.add(key)
            cand_list.append((c["x"], c["y"], c["w"], c["h"], c["area"], np.where(c["labels"] == c["label"], 255, 0).astype(np.uint8)))
        for s in map_seeds:
            per_seed = _fill_holes(_close_crop(s["mask"], close_k))
            ys, xs = np.nonzero(per_seed)
            if len(xs) == 0:
                continue
            key = (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            cand_list.append((key[0], key[1], key[2], key[3], int(len(xs)), per_seed))
        # Hull candidates from seed clusters: a faint logo over a
        # near-W scene seeds only fragments of its outline (roof
        # slope, corners, letter cut-out); no single component or
        # closing spans the silhouette, but the fragments' convex
        # hull does. The alpha fit downstream judges it.
        if len(map_seeds) >= 4:
            parent_s = list(range(len(map_seeds)))

            def _find_s(i: int) -> int:
                while parent_s[i] != i:
                    parent_s[i] = parent_s[parent_s[i]]
                    i = parent_s[i]
                return i

            for i in range(len(map_seeds)):
                for j in range(i + 1, len(map_seeds)):
                    si, sj = map_seeds[i], map_seeds[j]
                    gap_x = max(0, max(si["x"], sj["x"]) - min(si["x"] + si["w"], sj["x"] + sj["w"]))
                    gap_y = max(0, max(si["y"], sj["y"]) - min(si["y"] + si["h"], sj["y"] + sj["h"]))
                    if gap_x <= 150 and gap_y <= 150:
                        ri, rj = _find_s(i), _find_s(j)
                        if ri != rj:
                            parent_s[ri] = rj
            clusters_s: dict[int, list[dict]] = {}
            for i, s in enumerate(map_seeds):
                clusters_s.setdefault(_find_s(i), []).append(s)
            for members_s in clusters_s.values():
                if len(members_s) < 4 or sum(s["area"] for s in members_s) < 800:
                    continue
                cl_mask = np.zeros((h, w), dtype=np.uint8)
                for s in members_s:
                    cl_mask = cv2.bitwise_or(cl_mask, s["mask"])
                cnts_s, _ = cv2.findContours(cv2.dilate(cl_mask, np.ones((9, 9), np.uint8)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if not cnts_s:
                    continue
                pts_s = np.vstack([cc.reshape(-1, 2) for cc in cnts_s])
                hull_s = np.zeros((h, w), dtype=np.uint8)
                cv2.drawContours(hull_s, [cv2.convexHull(pts_s)], -1, 255, thickness=cv2.FILLED)
                ys, xs = np.nonzero(hull_s)
                if len(xs) == 0:
                    continue
                key = (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                cand_list.append((key[0], key[1], key[2], key[3], int(len(xs)), hull_s))
        cand_list.sort(key=lambda t: t[4], reverse=True)
        if os.environ.get("WM_SDBG"):
            print(f"SOLID-CANDS map{map_idx} " + ", ".join(
                f"{c[0]},{c[1]},{c[2]}x{c[3]}a{c[4]}" for c in cand_list[:16]), flush=True)
        for x, y, bw, bh, area, candidate0 in cand_list[:5 if reduced else 6]:
            if time.time() - _t_large0 > (25.0 if reduced else 45.0):
                break
            if _solid_budget[0] <= 0:
                break
            if any(_iou((x, y, bw, bh), _eb) > 0.80
                   for _eb in _evaluated_boxes):
                continue
            if area < area_img * 0.0004:
                continue
            if bw < 0.015 * w or bh < 0.015 * h or bw > 0.72 * w or bh > 0.72 * h:
                continue
            if x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2:
                continue
            # Outline-seeded silhouettes (house logo with a letter
            # cut-out) fill only ~0.3 of their box before alpha
            # refinement; the strict interior-alpha gates below,
            # not box fill, are the scene-blob defence.
            if area / float(bw * bh) < 0.24:
                continue
            # Cheap centred-logo prior before the expensive fit
            # pipeline (the same gate is re-checked on the refined
            # candidate below): scene blobs at the frame edges
            # otherwise consume most of the detector's time.
            _ccx0, _ccy0 = (x + bw / 2.0) / w, (y + bh / 2.0) / h
            if not (0.14 <= _ccx0 <= 0.86 and 0.14 <= _ccy0 <= 0.86):
                continue
            # Cheap deviation pre-gate: a translucent overlay
            # deviates from the median background across most of
            # its interior; flat scene units (panes, panels) only
            # deviate at their edges. Skipping flat-interior
            # candidates here avoids the full fit pipeline (the
            # detector's dominant cost) on scene blobs. The
            # Bump-map candidates are exempt when their interior
            # carries the bump: a white logo at a=0.35 over a
            # bright scene deviates >6 on only ~11% of its
            # interior (measured b6 bump candidate), below any
            # safe dev threshold, but its whiteness bump covers
            # ~96% of the interior. Lowering the dev gate for
            # every map instead admits scene candidates wholesale
            # and multiplies detector time.
            if area > 1500:
                _cand_roi = candidate0[y : y + bh, x : x + bw]
                _interior0 = cv2.erode(_cand_roi, np.ones((5, 5), np.uint8))
                _n_in = int(np.count_nonzero(_interior0))
                if _n_in >= 300:
                    _dev_frac = float(np.count_nonzero(
                        (dev[y : y + bh, x : x + bw] > 6.0) & (_interior0 > 0))) / _n_in
                    if _dev_frac < 0.22:
                        # A large solid logo's interior median bg
                        # IS the logo colour, so dev_frac is low
                        # by construction (round badge disc:
                        # devfrac 0.12). Exempt candidates whose
                        # interior carries a whiteness/darkness
                        # bump (any seed map), or that are compact
                        # and centred like a graphic silhouette;
                        # the alpha-fit gates still judge them.
                        _bump_frac = float(np.count_nonzero(
                            (np.abs(_bump_b[y : y + bh, x : x + bw]) > 8.0) & (_interior0 > 0))) / _n_in
                        _compact_centred = (
                            area >= 0.01 * area_img
                            and area / float(bw * bh) >= 0.55
                            and 0.30 <= _ccx0 <= 0.70
                            and 0.30 <= _ccy0 <= 0.70
                        )
                        _bump_ok = _bump_frac >= 0.50 or _compact_centred
                        if not _bump_ok:
                            _sdbg(f"SOLID-REJ devgate map{map_idx} {x},{y},{bw},{bh} area{area} devfrac{_dev_frac:.3f}")
                            continue
            # Candidate passed the cheap gates: register it so
            # duplicate boxes from later seed maps are skipped,
            # and spend one unit of the evaluation budget.
            _evaluated_boxes.append((x, y, bw, bh))
            _solid_budget[0] -= 1
            # Early shape gates (same thresholds the final
            # discipline applies to the refined candidate): a
            # fractal/elongated scene blob will not become a
            # compact graphic by alpha refinement, so reject it
            # before the fit pipeline instead of after.
            _cnts0, _ = cv2.findContours(candidate0, cv2.RETR_EXTERNAL,
                                         cv2.CHAIN_APPROX_SIMPLE)
            if _cnts0:
                _big0 = max(_cnts0, key=cv2.contourArea)
                _hull0 = cv2.contourArea(cv2.convexHull(_big0))
                _solidity0 = float(area) / max(1.0, _hull0)
                _perim0 = float(cv2.arcLength(_big0, True) ** 2) / max(
                    1.0, 4.0 * np.pi * float(area))
                if _solidity0 < 0.42 or _perim0 > 10.0:
                    _sdbg(f"SOLID-REJ shape0 map{map_idx} {x},{y},{bw},{bh} sol{_solidity0:.2f} perim{_perim0:.1f}")
                    continue
            seed_px = float(np.count_nonzero(cv2.bitwise_and(candidate0, seed_mask_map)))
            if seed_px / float(area) < 0.30:
                # A threshold component can merge a faint logo
                # with the bright scene around it (white logo on
                # a bright wall): most of the component is scene,
                # but the seed pixels trace the logo. Shrink to
                # the seed-supported core and let the alpha fit
                # judge it, instead of rejecting outright.
                core0 = cv2.bitwise_and(candidate0, cv2.dilate(seed_mask_map, np.ones((21, 21), np.uint8)))
                core0 = _fill_holes(_close_crop(core0, 15))
                core0 = cv2.bitwise_and(core0, cv2.dilate(candidate0, np.ones((9, 9), np.uint8)))
                core_area = float(np.count_nonzero(core0))
                if seed_px < 400 or core_area < 300 or core_area > 0.85 * area:
                    # Peak-alpha rescue: seeds spread through the
                    # merged scene too, so a seed core stays scene-
                    # sized. But logo pixels share one alpha toward
                    # white/black; find that peak among measurable
                    # candidate pixels and rebuild from its core.
                    core0 = None
                    bg_pk = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate0), np.ones((41, 41), np.uint8)), dilate_px=1)
                    dev_pk = np.max(np.abs(sm.astype(np.float32) - bg_pk.astype(np.float32)), axis=2)
                    for _wv in (255.0, 0.0):
                        W_pk = np.full(3, _wv, dtype=np.float32)
                        alpha_pk, denom_pk = _alpha_estimate(sm, bg_pk, W_pk)
                        meas_pk = (candidate0 > 0) & (denom_pk > 400.0) & (dev_pk > 5.0)
                        n_meas = int(np.count_nonzero(meas_pk))
                        if n_meas < 600:
                            continue
                        vals_pk = alpha_pk[meas_pk]
                        hist_pk, edges_pk = np.histogram(vals_pk, bins=np.arange(0.04, 0.98, 0.02))
                        pk_i = int(np.argmax(hist_pk))
                        if hist_pk[pk_i] < 0.22 * n_meas or hist_pk[pk_i] < 600:
                            continue
                        a_pk = 0.5 * (edges_pk[pk_i] + edges_pk[pk_i + 1])
                        pred_pk = bg_pk.astype(np.float32) + np.clip(alpha_pk, 0, 1)[..., None] * (W_pk[None, None, :] - bg_pk.astype(np.float32))
                        resid_pk = np.max(np.abs(sm.astype(np.float32) - pred_pk), axis=2)
                        core_pk = meas_pk & (np.abs(alpha_pk - a_pk) <= 0.13) & (resid_pk < 14.0)
                        core_pk = np.where(core_pk, 255, 0).astype(np.uint8)
                        core_pk = _fill_holes(_close_crop(core_pk, 15), max_area=int(0.6 * bw * bh))
                        core_pk = cv2.bitwise_and(core_pk, cv2.dilate(candidate0, np.ones((9, 9), np.uint8)))
                        # Grow the core over the low-contrast parts
                        # of the silhouette (logo over near-W scene
                        # is barely measurable): deblend-consistency
                        # gate. The merged component may cover only
                        # part of the silhouette, so bound the grow
                        # by the seed-outline enclosure around the
                        # core (the logo outline seeds close around
                        # the full silhouette) and re-inpaint that
                        # enclosure for a valid bg everywhere.
                        _ys_pk, _xs_pk = np.nonzero(core_pk)
                        if len(_xs_pk) == 0:
                            continue
                        _mg_pk = int(max(220, 1.3 * (_xs_pk.max() - _xs_pk.min() + 1)))
                        _bx0 = max(0, int(_xs_pk.min()) - _mg_pk)
                        _bx1 = min(w, int(_xs_pk.max()) + _mg_pk + 1)
                        _by0 = max(0, int(_ys_pk.min()) - _mg_pk)
                        _by1 = min(h, int(_ys_pk.max()) + _mg_pk + 1)
                        _box_pk = np.zeros((h, w), dtype=bool)
                        _box_pk[_by0:_by1, _bx0:_bx1] = True
                        _outline_pk = cv2.bitwise_and(seed_mask_map, np.where(_box_pk, 255, 0).astype(np.uint8))
                        _region_pk = _fill_holes(_close_crop(_outline_pk, 21), max_area=int(0.5 * (_bx1 - _bx0) * (_by1 - _by0)))
                        _region_pk = cv2.bitwise_and(_region_pk, np.where(_box_pk, 255, 0).astype(np.uint8))
                        _core_in = float(np.count_nonzero(cv2.bitwise_and(core_pk, _region_pk))) / max(1.0, float(np.count_nonzero(core_pk)))
                        if _core_in >= 0.7 and np.count_nonzero(_region_pk) > np.count_nonzero(core_pk):
                            _zone_pk = _region_pk > 0
                            bg_pk = _inpaint_bg(sm, cv2.dilate(cv2.bitwise_or(_region_pk, core_pk), np.ones((9, 9), np.uint8)), dilate_px=1)
                            alpha_pk, _den_pk2 = _alpha_estimate(sm, bg_pk, W_pk)
                            dev_pk = np.max(np.abs(sm.astype(np.float32) - bg_pk.astype(np.float32)), axis=2)
                        else:
                            _zone_pk = cv2.dilate(candidate0, np.ones((9, 9), np.uint8)) > 0
                        _bfix_pk = (sm.astype(np.float32) - a_pk * W_pk[None, None, :]) / max(1e-3, 1.0 - a_pk)
                        _dist_pk = np.max(np.abs(_bfix_pk - bg_pk.astype(np.float32)), axis=2)
                        for _ in range(16):
                            _near_pk = cv2.dilate(core_pk, np.ones((41, 41), np.uint8)) > 0
                            _add_pk = _near_pk & _zone_pk & (alpha_pk >= a_pk - 0.18) & (alpha_pk <= a_pk + 0.45) & (_dist_pk <= 32.0) & (dev_pk > 2.0)
                            _new_pk = cv2.bitwise_or(core_pk, np.where(_add_pk, 255, 0).astype(np.uint8))
                            if np.array_equal(_new_pk, core_pk):
                                break
                            core_pk = _new_pk
                        core_pk = _fill_holes(_close_crop(core_pk, 15), max_area=int(0.6 * bw * bh))
                        core_pk = cv2.bitwise_and(core_pk, np.where(_zone_pk, 255, 0).astype(np.uint8))
                        if np.count_nonzero(core_pk) >= 800:
                            core0 = core_pk
                            break
                    if core0 is None:
                        continue
                    core_area = float(np.count_nonzero(core0))
                candidate0 = core0
                area = int(core_area)
                ys0, xs0 = np.nonzero(candidate0)
                x, y = int(xs0.min()), int(ys0.min())
                bw, bh = int(xs0.max() - x + 1), int(ys0.max() - y + 1)
                if bw < 0.015 * w or bh < 0.015 * h or x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2:
                    continue
            if np.count_nonzero(cv2.bitwise_and(candidate0, accepted_solid)) > 0.5 * area:
                continue
            candidate = candidate0.copy()
            seed_mask = cv2.bitwise_and(seed_mask_map, cv2.dilate(candidate0, np.ones((9, 9), np.uint8)))
            fit = None
            ok = False
            for it in range(5):
                # First fit of a small candidate against the median
                # background: inpainting it contaminates B with the
                # logo colour itself (slope collapses to ~0). Large
                # candidates inpaint cleanly from surrounding scene.
                if it == 0 and min(bw, bh) < 60:
                    bg_est = bg_big
                else:
                    # Inpaint the FILLED silhouette: an outline-only
                    # candidate leaves logo interior pixels as
                    # inpaint sources, contaminating B with the
                    # logo colour (slope collapses, alpha -> 0).
                    bg_est = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((41, 41), np.uint8)), dilate_px=1)
                eroded = cv2.erode(candidate, np.ones((13, 13), np.uint8))
                band_in = cv2.bitwise_and(candidate, cv2.bitwise_not(eroded))
                if np.count_nonzero(band_in) < 120:
                    band_in = candidate
                fit, dev_rms = _fit_models(sm, bg_est, band_in)
                if fit is None:
                    break
                if it == 0:
                    if fit["b_std"] < 8.0 and dev_rms < 18.0 and fit["resid"] > 6.0:
                        break
                    resid_gate = max(15.0, 0.6 * dev_rms)
                    if fit.get("inlier_frac", 0.0) >= 0.25:
                        resid_gate = max(22.0, 0.8 * dev_rms)
                    if fit["resid"] > resid_gate:
                        # Multi-alpha silhouette (disc fill +
                        # outline + letters at different alphas):
                        # the band fit averages them into a
                        # spurious low alpha. A sharp per-pixel
                        # alpha peak toward white/black inside the
                        # candidate is the real model; adopt it
                        # and let the discipline gates judge.
                        _adopted = False
                        if area >= 0.008 * area_img:
                            _bg_pk = _inpaint_bg(
                                sm, cv2.dilate(_fill_holes(candidate),
                                               np.ones((21, 21), np.uint8)),
                                dilate_px=1)
                            _dev_pk = np.max(np.abs(
                                sm.astype(np.float32)
                                - _bg_pk.astype(np.float32)), axis=2)
                            for _wv in (255.0, 0.0):
                                _W_pk = np.full(3, _wv, dtype=np.float32)
                                _al_pk, _den_pk = _alpha_estimate(sm, _bg_pk, _W_pk)
                                _meas_pk = ((candidate > 0) & (_den_pk > 400.0)
                                            & (_dev_pk > 5.0))
                                _n_pk = int(np.count_nonzero(_meas_pk))
                                if _n_pk < 800:
                                    continue
                                _hist_pk, _edges_pk = np.histogram(
                                    _al_pk[_meas_pk],
                                    bins=np.arange(0.04, 0.96, 0.04))
                                _pk_i = int(np.argmax(_hist_pk))
                                _pk_frac = float(_hist_pk[_pk_i]) / _n_pk
                                if _pk_frac < 0.22:
                                    continue
                                _a_pk = float(0.5 * (_edges_pk[_pk_i]
                                                     + _edges_pk[_pk_i + 1]))
                                fit = {"a": _a_pk, "W": _W_pk,
                                       "b_std": float(np.mean(np.std(
                                           _bg_pk[candidate > 0].astype(np.float32), axis=0))),
                                       "resid": 8.0, "r2": 0.5,
                                       "inlier_frac": _pk_frac}
                                _adopted = True
                                break
                        if not _adopted:
                            break
                    ok = True
                cx0, cy0, cw0, ch0 = cv2.boundingRect(candidate)
                alpha_map, _den = _alpha_estimate_crop(sm, bg_est, fit["W"], (cx0 - 80, cy0 - 80, cx0 + cw0 + 80, cy0 + ch0 + 80))
                band = cv2.bitwise_and(cv2.dilate(candidate, np.ones((13, 13), np.uint8)), cv2.bitwise_not(candidate))
                add = np.where((band > 0) & (alpha_map >= fit["a"] - 0.16) & (alpha_map <= fit["a"] + 0.16), 255, 0).astype(np.uint8)
                if np.count_nonzero(add) < 0.005 * max(1, np.count_nonzero(candidate)):
                    break
                candidate = cv2.bitwise_or(candidate, add)
                candidate = _fill_holes(_close_crop(candidate, 11))
                keep = np.zeros((h, w), dtype=np.uint8)
                for cc in _components(candidate):
                    comp = np.where(cc["labels"] == cc["label"], 255, 0).astype(np.uint8)
                    if np.count_nonzero(cv2.bitwise_and(comp, seed_mask)) > 0:
                        keep = cv2.bitwise_or(keep, comp)
                candidate = keep
            if not ok or fit is None:
                _sdbg(f"SOLID-REJ fit map{map_idx} {x},{y},{bw},{bh} area{area} fit{None if fit is None else (round(fit['a'],3),round(fit['resid'],1))}")
                continue
            # Alpha-refine: seed candidates often merge the logo
            # outline with neighbouring scene outlines (a house
            # logo over a house). Shrink the candidate to pixels
            # the fitted alpha model actually explains, plus the
            # holes they enclose, then refit on the trimmed shape.
            for _refine in range(2):
                bg_r = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((21, 21), np.uint8)), dilate_px=1)
                rx0, ry0, rw0, rh0 = cv2.boundingRect(candidate)
                alpha_r, denom_r = _alpha_estimate_crop(sm, bg_r, fit["W"], (rx0 - 60, ry0 - 60, rx0 + rw0 + 60, ry0 + rh0 + 60))
                pred_r = bg_r.astype(np.float32) + np.clip(alpha_r, 0, 1)[..., None] * (fit["W"].astype(np.float32) - bg_r.astype(np.float32))
                resid_r = np.max(np.abs(sm.astype(np.float32) - pred_r), axis=2)
                core_r = np.where(
                    (denom_r > 400.0) & (np.abs(alpha_r - fit["a"]) <= 0.14) & (resid_r < 13.0)
                    & (cv2.dilate(candidate, np.ones((9, 9), np.uint8)) > 0),
                    255, 0,
                ).astype(np.uint8)
                if int(np.count_nonzero(core_r)) < 150:
                    break
                cand_r = _fill_holes(
                    _close_crop(core_r, 21),
                    max_area=int(0.60 * rw0 * rh0),
                )
                keep_r = np.zeros((h, w), dtype=np.uint8)
                for cc in _components(cand_r):
                    comp = np.where(cc["labels"] == cc["label"], 255, 0).astype(np.uint8)
                    if np.count_nonzero(cv2.bitwise_and(comp, seed_mask)) > 0:
                        keep_r = cv2.bitwise_or(keep_r, comp)
                if int(np.count_nonzero(keep_r)) < 0.35 * int(np.count_nonzero(candidate)):
                    break
                if np.array_equal(keep_r, candidate):
                    break
                candidate = keep_r
                eroded_r = cv2.erode(candidate, np.ones((13, 13), np.uint8))
                band_r = cv2.bitwise_and(candidate, cv2.bitwise_not(eroded_r))
                if np.count_nonzero(band_r) < 120:
                    band_r = candidate
                fit_r, _dev_r = _fit_models(sm, bg_r, band_r)
                if fit_r is not None and fit_r["resid"] <= fit["resid"] + 2.0:
                    fit = fit_r
            # Peak rescue is the candidate pipeline's most
            # expensive stage; a band fit that already explains
            # most band pixels tightly does not need rebuilding.
            _peak_needed = not (fit.get('inlier_frac', 0.0) >= 0.55
                                and fit.get('resid', 99.0) <= 8.0)
            if _peak_needed:
                # Peak-alpha rescue: when the band fit latched onto
                # scene edges merged into the candidate (wrong alpha,
                # scattered interior), the true logo still shows as a
                # sharp histogram peak of per-pixel alpha toward its
                # colour. Rebuild the candidate from that peak's core.
                bg_p = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((21, 21), np.uint8)), dilate_px=1)
                # Morphological bg for the white/black peak tries:
                # Telea over a huge candidate smears, spreading the
                # logo's alpha peak across bins. A large-kernel
                # opening (white logo) / closing (black logo) removes
                # the logo while keeping scene structure, so alpha
                # measures cleanly.
                _cbx, _cby, _cbw, _cbh = cv2.boundingRect(candidate)
                _kbg = int(max(61, min(351, 0.8 * min(_cbw, _cbh))))
                if _kbg % 2 == 0:
                    _kbg += 1
                bg_open = _morph_bg_crop(sm, candidate, _kbg, cv2.MORPH_OPEN)
                bg_close = _morph_bg_crop(sm, candidate, _kbg, cv2.MORPH_CLOSE)
                # All peak-rescue maps are only read inside the
                # candidate hull zone; compute them on the candidate
                # bbox + 220px crop (full-res float maps per candidate
                # dominated detector time). Outside the crop alpha is
                # -1 and distances are large, so every gate fails
                # there exactly as the zone restriction requires.
                _px0, _py0 = max(0, _cbx - 220), max(0, _cby - 220)
                _px1, _py1 = min(w, _cbx + _cbw + 220), min(h, _cby + _cbh + 220)
                _sm_c = sm[_py0:_py1, _px0:_px1].astype(np.float32)
                for W_try in (np.full(3, 255.0, dtype=np.float32), np.full(3, 0.0, dtype=np.float32), fit["W"].astype(np.float32)):
                    if float(W_try[0]) >= 250.0:
                        bg_p = bg_open
                    elif float(W_try[0]) <= 5.0:
                        bg_p = bg_close
                    else:
                        bg_p = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((21, 21), np.uint8)), dilate_px=1)
                    dev_p = np.zeros((h, w), np.float32)
                    dev_p[_py0:_py1, _px0:_px1] = np.max(
                        np.abs(_sm_c - bg_p[_py0:_py1, _px0:_px1].astype(np.float32)), axis=2)
                    alpha_p, denom_p = _alpha_estimate_crop(
                        sm, bg_p, W_try, (_px0, _py0, _px1, _py1))
                    meas_p = (candidate > 0) & (denom_p > 400.0) & (dev_p > 5.0)
                    if int(np.count_nonzero(meas_p)) < 200:
                        continue
                    vals = alpha_p[meas_p]
                    hist, edges_h = np.histogram(vals, bins=np.arange(0.04, 0.96, 0.04))
                    peak_i = int(np.argmax(hist))
                    peak_frac = float(hist[peak_i]) / max(1, len(vals))
                    a_peak = float((edges_h[peak_i] + edges_h[peak_i + 1]) / 2.0)
                    if (peak_frac < 0.30 and hist[peak_i] < 8000) or peak_frac < 0.15 or abs(a_peak - fit["a"]) <= 0.12:
                        continue
                    _bgp_c = bg_p[_py0:_py1, _px0:_px1].astype(np.float32)
                    _pred_c = _bgp_c + np.clip(alpha_p[_py0:_py1, _px0:_px1], 0, 1)[..., None] * (W_try[None, None, :] - _bgp_c)
                    resid_p = np.full((h, w), 999.0, np.float32)
                    resid_p[_py0:_py1, _px0:_px1] = np.max(np.abs(_sm_c - _pred_c), axis=2)
                    core_p = np.where(meas_p & (np.abs(alpha_p - a_peak) <= 0.10) & (resid_p < 13.0), 255, 0).astype(np.uint8)
                    core_p0 = core_p.copy()
                    # Grow the peak core over the silhouette's
                    # low-contrast parts with the deblend-consistency
                    # gate; a partial core leaves logo pixels as
                    # inpaint sources later and poisons the final
                    # alpha discipline check.
                    # Grow against an inpainted bg of the whole
                    # candidate: the morph bg that found the peak is
                    # poisoned by nearby dark structures (alpha
                    # inflated past the gate, forming barriers), while
                    # the inpaint tracks local scene colour and keeps
                    # scene pixels at alpha ~0.
                    bg_grow = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((21, 21), np.uint8)), dilate_px=1)
                    alpha_g, _den_g = _alpha_estimate_crop(
                        sm, bg_grow, W_try, (_px0, _py0, _px1, _py1))
                    _bgg_c = bg_grow[_py0:_py1, _px0:_px1].astype(np.float32)
                    dev_g = np.zeros((h, w), np.float32)
                    dev_g[_py0:_py1, _px0:_px1] = np.max(np.abs(_sm_c - _bgg_c), axis=2)
                    _bfix_c = (_sm_c - a_peak * W_try[None, None, :]) / max(1e-3, 1.0 - a_peak)
                    _dist_p = np.full((h, w), 999.0, np.float32)
                    _dist_p[_py0:_py1, _px0:_px1] = np.max(np.abs(_bfix_c - _bgg_c), axis=2)
                    _dist_m = np.full((h, w), 999.0, np.float32)
                    _dist_m[_py0:_py1, _px0:_px1] = np.max(np.abs(_bfix_c - _bgp_c), axis=2)
                    # Union of the two bg gates: each bg estimate has
                    # blind spots (morph bg poisoned by dark
                    # structures, inpaint bg smeared across scene
                    # zones); a logo pixel passes at least one, scene
                    # pixels pass neither (alpha ~0 vs inpaint,
                    # alpha ~0.9 or dist-large vs morph).
                    _gate_p = (
                        ((alpha_g >= a_peak - 0.18) & (alpha_g <= a_peak + 0.45) & (_dist_p <= 90.0) & (dev_g > 2.0))
                        | ((alpha_p >= a_peak - 0.18) & (alpha_p <= a_peak + 0.45) & (_dist_m <= 90.0) & (dev_p > 2.0))
                    )
                    # Grow zone = candidate convex hull: the candidate
                    # shape itself may be a partial core whose missing
                    # parts are exactly what the grow must reach.
                    _cnts_z, _ = cv2.findContours(cv2.dilate(candidate, np.ones((21, 21), np.uint8)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    if _cnts_z:
                        _pts_z = np.vstack([cc.reshape(-1, 2) for cc in _cnts_z])
                        _hull_z = np.zeros((h, w), dtype=np.uint8)
                        cv2.drawContours(_hull_z, [cv2.convexHull(_pts_z)], -1, 255, thickness=cv2.FILLED)
                        _zone_p = cv2.dilate(_hull_z, np.ones((9, 9), np.uint8)) > 0
                    else:
                        _zone_p = cv2.dilate(candidate, np.ones((9, 9), np.uint8)) > 0
                    for _ in range(48):
                        _near_p = cv2.dilate(core_p, np.ones((41, 41), np.uint8)) > 0
                        _add_p = _near_p & _zone_p & _gate_p
                        _new_p = cv2.bitwise_or(core_p, np.where(_add_p, 255, 0).astype(np.uint8))
                        if np.array_equal(_new_p, core_p):
                            break
                        core_p = _new_p
                    # Second round against a deblended bg: pixels that
                    # passed round 1 deblend to scene colours; inpainting
                    # the grown core from those gives a local bg that
                    # resolves the remaining barrier bands (logo over
                    # the brightest scene, where both first-round bgs
                    # mismeasure alpha).
                    _bfix_p = sm.astype(np.float32).copy()
                    _bfix_p[_py0:_py1, _px0:_px1] = _bfix_c
                    _deblend_img = np.where(_gate_p[..., None], np.clip(_bfix_p, 0, 255), sm.astype(np.float32)).astype(np.uint8)
                    bg_g2 = _inpaint_bg(_deblend_img, cv2.dilate(core_p, np.ones((21, 21), np.uint8)), dilate_px=1)
                    alpha_g2, _den_g2 = _alpha_estimate_crop(
                        sm, bg_g2, W_try, (_px0, _py0, _px1, _py1))
                    _bgg2_c = bg_g2[_py0:_py1, _px0:_px1].astype(np.float32)
                    dev_g2 = np.zeros((h, w), np.float32)
                    dev_g2[_py0:_py1, _px0:_px1] = np.max(np.abs(_sm_c - _bgg2_c), axis=2)
                    _dist_g2 = np.full((h, w), 999.0, np.float32)
                    _dist_g2[_py0:_py1, _px0:_px1] = np.max(np.abs(_bfix_c - _bgg2_c), axis=2)
                    _gate_p2 = _gate_p | ((alpha_g2 >= a_peak - 0.18) & (alpha_g2 <= a_peak + 0.45) & (_dist_g2 <= 90.0) & (dev_g2 > 2.0))
                    for _ in range(48):
                        _near_p = cv2.dilate(core_p, np.ones((41, 41), np.uint8)) > 0
                        _add_p = _near_p & _zone_p & _gate_p2
                        _new_p = cv2.bitwise_or(core_p, np.where(_add_p, 255, 0).astype(np.uint8))
                        if np.array_equal(_new_p, core_p):
                            break
                        core_p = _new_p
                    _pbx, _pby, _pbw, _pbh = cv2.boundingRect(candidate)
                    cand_p = _fill_holes(
                        _close_crop(core_p, 21),
                        max_area=int(0.60 * _pbw * _pbh),
                    )
                    keep_p = np.zeros((h, w), dtype=np.uint8)
                    _comps_p = _components(cand_p)
                    _largest_p = max((cc["area"] for cc in _comps_p), default=0)
                    for cc in _comps_p:
                        comp = np.where(cc["labels"] == cc["label"], 255, 0).astype(np.uint8)
                        # Silhouette parts separated by scene barriers
                        # may not touch a seed; keep large comps too.
                        if np.count_nonzero(cv2.bitwise_and(comp, seed_mask)) > 0 or cc["area"] >= 0.05 * _largest_p:
                            keep_p = cv2.bitwise_or(keep_p, comp)
                    if int(np.count_nonzero(keep_p)) < max(0.10 * int(np.count_nonzero(candidate)), 1500):
                        continue
                    fit_p, _dev_pp = _fit_models(sm, bg_p, core_p0)
                    if fit_p is None or abs(float(fit_p["a"]) - a_peak) > 0.20:
                        continue
                    candidate = keep_p
                    fit = fit_p
                    break
            # Final discipline bg: Telea over a logo-sized
            # candidate smears scene gradients and scatters the
            # interior alpha of a true silhouette. For large
            # candidates use the morphological bg matched to the
            # logo colour (opening removes bright logos, closing
            # removes dark ones) so alpha measures cleanly.
            if float(np.count_nonzero(candidate)) > 0.02 * area_img:
                _fbx, _fby, _fbw, _fbh = cv2.boundingRect(candidate)
                _kf = int(max(61, min(351, 0.8 * min(_fbw, _fbh))))
                if _kf % 2 == 0:
                    _kf += 1
                _wmean = float(np.mean(fit["W"]))
                if _wmean >= 170.0:
                    bg_final = _morph_bg_crop(sm, candidate, _kf, cv2.MORPH_OPEN)
                elif _wmean <= 85.0:
                    bg_final = _morph_bg_crop(sm, candidate, _kf, cv2.MORPH_CLOSE)
                else:
                    bg_final = _inpaint_bg(sm, cv2.dilate(candidate, np.ones((41, 41), np.uint8)), dilate_px=1)
            else:
                bg_final = _inpaint_bg(sm, cv2.dilate(candidate, np.ones((41, 41), np.uint8)), dilate_px=1)
            # Morph bg fails when the silhouette is larger than
            # the opening kernel (solid icon): the interior bg
            # becomes the logo colour and alpha collapses. Judge
            # both backgrounds by interior alpha tightness and
            # keep the one under which the candidate actually
            # behaves like a translucent overlay.
            if float(np.count_nonzero(candidate)) > 0.02 * area_img:
                _bg_alt = _inpaint_bg(sm, cv2.dilate(candidate, np.ones((41, 41), np.uint8)), dilate_px=1)
                def _tight_score(_bg_try):
                    # Candidate pixels only: full-frame alpha/dev
                    # maps per candidate dominated detector time.
                    _sel_t = candidate > 0
                    _I_t = sm[_sel_t].astype(np.float32)
                    _B_t = _bg_try[_sel_t].astype(np.float32)
                    _dvec_t = fit["W"].astype(np.float32)[None, :] - _B_t
                    _den_t = np.sum(_dvec_t * _dvec_t, axis=1)
                    _a_t = np.sum((_I_t - _B_t) * _dvec_t, axis=1) / np.maximum(_den_t, 1.0)
                    _dev_t = np.max(np.abs(_I_t - _B_t), axis=1)
                    _meas_t = (_den_t > 400.0) & (_dev_t > 5.0)
                    if np.count_nonzero(_meas_t) < 100:
                        return -1.0
                    return float(np.mean(np.abs(_a_t[_meas_t] - fit["a"]) <= 0.10))
                if _tight_score(_bg_alt) > _tight_score(bg_final) + 0.05:
                    bg_final = _bg_alt
            b_std_full = float(np.mean(np.std(bg_final[candidate > 0].astype(np.float32), axis=0)))
            cx0, cy0, cw0, ch0 = cv2.boundingRect(candidate)
            alpha_map, denom = _alpha_estimate_crop(sm, bg_final, fit["W"], (cx0 - 80, cy0 - 80, cx0 + cw0 + 80, cy0 + ch0 + 80))
            # Interior alpha discipline: a true translucent silhouette
            # has ONE alpha across its whole interior (tight spread,
            # small residuals, I tracking B with slope 1-a). A scene
            # blob (door, sky patch, floor) only fits on its outline
            # band; its interior alpha scatters and its slope
            # collapses toward 0 (constant scene colour) or 1.
            # Deviation map only where it is read (candidate
            # pixels; the trim stage below reads it inside the
            # candidate too).
            dev_px_map = np.zeros(candidate.shape, np.float32)
            _cand_sel = candidate > 0
            dev_px_map[_cand_sel] = np.max(
                np.abs(sm[_cand_sel].astype(np.float32)
                       - bg_final[_cand_sel].astype(np.float32)), axis=1)
            measurable = _cand_sel & (denom > 400.0) & (dev_px_map > 5.0)
            frac_tight = 1.0
            alpha_iqr = 0.0
            slope_interior = 1.0 - fit["a"]
            if np.count_nonzero(measurable) > 100:
                a_vals = alpha_map[measurable]
                _B_meas = bg_final[measurable].astype(np.float32)
                _pred_meas = _B_meas + np.clip(a_vals, 0, 1)[:, None] * (
                    fit["W"].astype(np.float32)[None, :] - _B_meas)
                resid_px = np.max(
                    np.abs(sm[measurable].astype(np.float32) - _pred_meas), axis=1)
                frac_tight = float(np.mean((np.abs(a_vals - fit["a"]) <= 0.10) & (resid_px < 12.0)))
                # Deblend-consistency fraction: with a morph bg,
                # per-channel opening shifts hues and inflates
                # resid, so a true silhouette can miss the tight
                # band while still deblending onto the bg
                # everywhere. Scene blobs fail this (their pixels
                # deblend far from any scene estimate) and also
                # fail the slope gate below.
                _bfix_f = (sm[measurable].astype(np.float32) - fit["a"] * fit["W"].astype(np.float32)) / max(1e-3, 1.0 - fit["a"])
                _dist_f = np.max(np.abs(_bfix_f - bg_final[measurable].astype(np.float32)), axis=1)
                deblend_frac = float(np.mean((a_vals >= fit["a"] - 0.18) & (a_vals <= fit["a"] + 0.45) & (_dist_f <= 55.0)))
                frac_tight = max(frac_tight, deblend_frac)
                q25, q75 = np.percentile(np.clip(a_vals, -0.5, 1.5), [25, 75])
                alpha_iqr = float(q75 - q25)
                # With a morph bg the measured alpha of a true
                # silhouette spreads (bg darkness varies with
                # nearby structure); deblend consistency is the
                # discipline there, so the IQR gate widens when
                # deblend consistency is high.
                _iqr_cap = 0.40 if deblend_frac >= 0.65 else 0.24
                # Multi-alpha graphic (disc fill + outline +
                # letters): only the fill alpha is tight, so a
                # large candidate passes at frac>=0.42 (clean
                # scene candidates measured <=0.29); the slope /
                # support / shape gates below still apply.
                _frac_gate = 0.42 if float(np.count_nonzero(candidate)) >= 0.01 * area_img else 0.58
                if frac_tight < _frac_gate or (
                    alpha_iqr > _iqr_cap and _frac_gate > 0.42
                ):
                    _sdbg(f"SOLID-REJ tight map{map_idx} {x},{y},{bw},{bh} area{int(np.count_nonzero(candidate))} a{fit['a']:.3f} W{np.round(fit['W'],0)} frac{frac_tight:.3f} iqr{alpha_iqr:.3f} cap{_iqr_cap}")
                    continue
                I_m = sm[measurable].astype(np.float32)
                B_m = bg_final[measurable].astype(np.float32)
                Bc = B_m - np.mean(B_m, axis=0)
                Ic = I_m - np.mean(I_m, axis=0)
                denom_s = float(np.sum(Bc * Bc))
                if denom_s > 1.0:
                    slope_interior = float(np.sum(Ic * Bc)) / denom_s
            support = _boundary_edge_support(candidate, edges)
            # A near-opaque "silhouette" (a>0.86) is statistically
            # indistinguishable from a scene object (both are a
            # constant colour over varied background); opaque
            # plates are the corner-badge pass's job. This pass is
            # for translucent centred logos, whose interior tracks
            # the background at slope 1-a.
            # Out-of-gamut W is an extrapolated scene fit, not a
            # logo colour (clean bright scene: W=[259,268,277],
            # a=0.50, frac=0.879, cov=0.198).
            if np.any(fit["W"] < -10.0) or np.any(fit["W"] > 265.0):
                _sdbg(f"SOLID-REJ gamut map{map_idx} {x},{y},{bw},{bh} W{np.round(fit['W'],0)}")
                continue
            if fit["a"] > 0.86 or (
                fit["a"] > 0.65
                and float(np.count_nonzero(candidate)) < 0.02 * area_img
            ):
                # Small high-alpha solids are scene objects that
                # fit a translucent model against a smeared bg
                # (cloud a=0.78 cov=0.009, picture frame a=0.63
                # cov=0.006); a large centred silhouette at that
                # alpha is still plausible logo evidence.
                _sdbg(f"SOLID-REJ opaque map{map_idx} {x},{y},{bw},{bh} a{fit['a']:.3f}")
                continue
            # Centred-logo prior + graphic-shape prior: a logo
            # silhouette is a compact smooth graphic near the
            # image centre; scene blobs are off-centre, fractal,
            # or elongated along scene structure.
            bx_c, by_c, bw_c, bh_c = cv2.boundingRect(candidate)
            ccx, ccy = (bx_c + bw_c / 2.0) / w, (by_c + bh_c / 2.0) / h
            # 0.20-0.80: a clean interior's bright wall panel at
            # centre-x 0.81 passed every alpha gate (frac 0.447);
            # corner marks are the badge pass's job, not this one.
            if not (0.20 <= ccx <= 0.80 and 0.20 <= ccy <= 0.80):
                continue
            contours_s, _ = cv2.findContours(candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if contours_s:
                big_s = max(contours_s, key=cv2.contourArea)
                hull_a = cv2.contourArea(cv2.convexHull(big_s))
                solidity = float(np.count_nonzero(candidate)) / max(1.0, hull_a)
                perim_ratio = float(cv2.arcLength(big_s, True) ** 2) / max(1.0, 4.0 * np.pi * float(np.count_nonzero(candidate)))
                if solidity < 0.50 or perim_ratio > 8.0:
                    _sdbg(f"SOLID-REJ shape map{map_idx} {x},{y},{bw},{bh} sol{solidity:.2f} perim{perim_ratio:.1f}")
                    continue
            # Slope gate: interior must track the background at
            # slope 1-a.
            if b_std_full >= 10.0 and np.count_nonzero(measurable) > 100:
                if not (0.08 <= slope_interior <= 0.96 and abs(slope_interior - (1.0 - fit["a"])) <= 0.24) and not (
                    frac_tight >= 0.42
                    and float(np.count_nonzero(candidate)) >= 0.01 * area_img
                    and support >= 0.30
                ):
                    _sdbg(f"SOLID-REJ slope map{map_idx} {x},{y},{bw},{bh} a{fit['a']:.3f} slope{slope_interior:.3f} frac{frac_tight:.3f} bstd{b_std_full:.1f} support{support:.3f}")
                    continue
            elif np.count_nonzero(measurable) > 100:
                # Near-uniform morph bg hides the slope test (flat
                # scene objects like window panes fit any alpha
                # there). Re-measure slope against the inpainted
                # bg, whose scene structure (frames, edges) gives
                # the variance a true translucent logo tracks.
                bg_slope = _inpaint_bg(sm, cv2.dilate(candidate, np.ones((41, 41), np.uint8)), dilate_px=1)
                B_s = bg_slope[measurable].astype(np.float32)
                if float(np.mean(np.std(B_s, axis=0))) >= 8.0:
                    I_s = sm[measurable].astype(np.float32)
                    Bc_s = B_s - np.mean(B_s, axis=0)
                    Ic_s = I_s - np.mean(I_s, axis=0)
                    den_s = float(np.sum(Bc_s * Bc_s))
                    if den_s > 1.0:
                        slope_s = float(np.sum(Ic_s * Bc_s)) / den_s
                        if not (0.08 <= slope_s <= 0.96 and abs(slope_s - (1.0 - fit["a"])) <= 0.24):
                            continue
            # A scene object (window pane) sits on a near-uniform
            # inpainted background and fits an opaque (a~1) model; a
            # translucent logo over varied scene has background
            # variance and a clearly partial alpha.
            if b_std_full < 12.0 and not (fit["a"] <= 0.82 and fit["resid"] <= 7.0 and frac_tight >= 0.70 and support >= 0.30):
                _sdbg(f"SOLID-REJ bstd map{map_idx} {x},{y},{bw},{bh} a{fit['a']:.3f} frac{frac_tight:.3f} support{support:.3f} bstd{b_std_full:.1f}")
                continue
            if support < 0.18 and not (frac_tight >= 0.70 and fit["resid"] <= 6.0):
                _sdbg(f"SOLID-REJ support map{map_idx} {x},{y},{bw},{bh} a{fit['a']:.3f} frac{frac_tight:.3f} support{support:.3f} bstd{b_std_full:.1f} resid{fit['resid']:.1f} slope{slope_interior:.3f}")
                continue
            fit = dict(fit)
            fit["score"] = float(0.45 * frac_tight + 0.25 * support + 0.30 * float(fit.get("inlier_frac", 0.5)))
            # Shape completion toward the convex hull (faint parts over
            # bright scene that the alpha grow cannot reach).
            contours_h, _ = cv2.findContours(candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if contours_h:
                pts = np.vstack([cc.reshape(-1, 2) for cc in contours_h])
                near_band = cv2.dilate(candidate, np.ones((25, 25), np.uint8))
                lines = cv2.HoughLinesP(edges, 1, np.pi / 360, 45, minLineLength=28, maxLineGap=5)
                extra = []
                if lines is not None:
                    for l in np.asarray(lines).reshape(-1, 4):
                        x1, y1, x2, y2 = [int(v) for v in l]
                        mx, my = (x1 + x2) // 2, (y1 + y2) // 2
                        if 0 <= mx < w and 0 <= my < h and near_band[my, mx] > 0:
                            extra.append([x1, y1])
                            extra.append([x2, y2])
                if extra:
                    pts = np.vstack([pts, np.array(extra, dtype=np.int32)])
                hull = cv2.convexHull(pts)
                hull_mask = np.zeros((h, w), dtype=np.uint8)
                cv2.drawContours(hull_mask, [hull], -1, 255, thickness=cv2.FILLED)
                hull_area = float(np.count_nonzero(hull_mask))
                cand_area = float(np.count_nonzero(candidate))
                if os.environ.get("WM_GDBG"):
                    print(f"SOLID-HULL cand={int(cand_area)} hull={int(hull_area)} extra={len(extra)}", flush=True)
                if cand_area > 0 and hull_area < 1.5 * cand_area:
                    near = cv2.dilate(candidate, np.ones((19, 19), np.uint8))
                    alpha_ok = np.where((alpha_map >= fit["a"] - 0.16) & (alpha_map <= fit["a"] + 0.16), 255, 0).astype(np.uint8)
                    # Unmeasurable pixels (B ~= W, e.g. white logo on
                    # white wall) may complete the silhouette only
                    # close to confirmed pixels; anywhere-in-hull
                    # invisible fill swallows bright scene wholesale.
                    near40 = cv2.dilate(candidate, np.ones((41, 41), np.uint8))
                    invisible = np.where((denom <= 400.0) & (near40 > 0), 255, 0).astype(np.uint8)
                    completion = cv2.bitwise_and(hull_mask, cv2.bitwise_or(cv2.bitwise_or(near, alpha_ok), invisible))
                    completion = _fill_holes(_close_crop(completion, 11))
                    added = float(np.count_nonzero(cv2.bitwise_and(completion, cv2.bitwise_not(candidate))))
                    if added < 0.35 * cand_area:
                        candidate = cv2.bitwise_or(candidate, completion)
                        keep = np.zeros((h, w), dtype=np.uint8)
                        _comps_k = _components(candidate)
                        _largest_k = max((cc["area"] for cc in _comps_k), default=0)
                        for cc in _comps_k:
                            comp = np.where(cc["labels"] == cc["label"], 255, 0).astype(np.uint8)
                            if np.count_nonzero(cv2.bitwise_and(comp, seed_mask)) > 0 or cc["area"] >= 0.05 * _largest_k:
                                keep = cv2.bitwise_or(keep, comp)
                        candidate = keep
            # Trim an over-grown candidate to its alpha-evidence
            # core plus enclosed holes before judging coverage:
            # grow leakage into scene must not veto a true
            # silhouette, and the trimmed mask is what cleaning
            # should receive.
            cov = float(np.count_nonzero(candidate)) / float(area_img)
            if cov > 0.20:
                _bfix_t = (sm.astype(np.float32) - fit["a"] * fit["W"].astype(np.float32)) / max(1e-3, 1.0 - fit["a"])
                _dist_t = np.max(np.abs(_bfix_t - bg_final.astype(np.float32)), axis=2)
                _evid_t = (candidate > 0) & (alpha_map >= fit["a"] - 0.18) & (alpha_map <= fit["a"] + 0.45) & (_dist_t <= 55.0) & (dev_px_map > 2.0)
                # Second bg opinion (inpaint): silhouette parts
                # over scene pattern fail the morph-bg evidence
                # gate but pass against the inpainted bg.
                _bg_t2 = _inpaint_bg(sm, cv2.dilate(_fill_holes(candidate), np.ones((21, 21), np.uint8)), dilate_px=1)
                _alpha_t2, _den_t2 = _alpha_estimate(sm, _bg_t2, fit["W"])
                _dist_t2 = np.max(np.abs(_bfix_t - _bg_t2.astype(np.float32)), axis=2)
                _dev_t2 = np.max(np.abs(sm.astype(np.float32) - _bg_t2.astype(np.float32)), axis=2)
                _evid_t = _evid_t | ((candidate > 0) & (_alpha_t2 >= fit["a"] - 0.18) & (_alpha_t2 <= fit["a"] + 0.45) & (_dist_t2 <= 90.0) & (_dev_t2 > 2.0))
                _trim_t = _fill_holes(
                    _close_crop(np.where(_evid_t, 255, 0).astype(np.uint8), 15),
                    max_area=int(0.35 * bw_c * bh_c),
                )
                _trim_t = cv2.bitwise_and(_trim_t, cv2.dilate(candidate, np.ones((9, 9), np.uint8)))
                if int(np.count_nonzero(_trim_t)) >= 0.30 * int(np.count_nonzero(candidate)):
                    candidate = _trim_t
                    cov = float(np.count_nonzero(candidate)) / float(area_img)
            if cov > 0.42 or cov < 0.002:
                _sdbg(f"SOLID-REJ cov map{map_idx} {x},{y},{bw},{bh} cov{cov:.3f} a{fit['a']:.3f} frac{frac_tight:.3f}")
                continue
            # Plain rectangles are scene units (window panes, doors);
            # logo silhouettes are not perfect rectangles. Corner
            # plates are handled by the badge pass, not here.
            contours_r, _ = cv2.findContours(candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if contours_r:
                big_r = max(contours_r, key=cv2.contourArea)
                hull_area = cv2.contourArea(cv2.convexHull(big_r))
                bx_r, by_r, bw_r, bh_r = cv2.boundingRect(candidate)
                fill_r = float(np.count_nonzero(candidate)) / float(max(1, bw_r * bh_r))
                if hull_area > 0 and cv2.contourArea(big_r) / hull_area > 0.92 and fill_r > 0.86 and cov < 0.03:
                    continue
            candidate = cv2.dilate(candidate, np.ones((5, 5), np.uint8))
            conf = float(np.clip(0.55 + 0.25 * max(0.0, fit["r2"]) + 0.20 * support, 0.0, 0.95))
            contours, _ = cv2.findContours(candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            poly = None
            if contours:
                big = max(contours, key=cv2.contourArea)
                poly = cv2.approxPolyDP(big, 3.0, True)
            xs, ys, bw2, bh2 = cv2.boundingRect(candidate)
            out_mask = cv2.bitwise_or(out_mask, candidate)
            accepted_solid = cv2.bitwise_or(accepted_solid, candidate)
            region_s = Region(int(xs), int(ys), int(bw2), int(bh2), "logo", conf, fill_box=False, polygon=poly)
            _sdbg(f"SOLID-ACC map{map_idx} {xs},{ys},{bw2},{bh2} cov{cov:.4f} a{fit['a']:.3f} W{np.round(fit['W'],0)} frac{frac_tight:.3f} support{support:.3f} score{fit.get('score',0):.3f} conf{conf:.3f}")
            solid_records.append((candidate.copy(), fit, region_s))
            out_regions.append(region_s)
            best_conf = max(best_conf, conf)

    # Repeated identical-sized solid units are architecture (window
    # panes), not logos: drop them before merging.
    if len(solid_records) >= 3:
        size_counts_s: dict[tuple[int, int], int] = {}
        for _m, _f, reg_s in solid_records:
            key_s = (round(reg_s.w / 8), round(reg_s.h / 8))
            size_counts_s[key_s] = size_counts_s.get(key_s, 0) + 1
        kept_records = [
            rec for rec in solid_records if size_counts_s.get((round(rec[2].w / 8), round(rec[2].h / 8)), 0) < 3
        ]
        # Centre-grid drop: grown window candidates vary in size but
        # their centres still align in architecture columns. Only
        # similar-sized units count (logo parts vary in size).
        if len(kept_records) >= 4:
            med_w_s = float(np.median([rec[2].w for rec in kept_records]))
            med_h_s = float(np.median([rec[2].h for rec in kept_records]))
            unit_idx = [
                i
                for i, rec in enumerate(kept_records)
                if abs(rec[2].w - med_w_s) < 0.25 * med_w_s and abs(rec[2].h - med_h_s) < 0.25 * med_h_s
            ]
            if len(unit_idx) >= 4:
                order_s = sorted(unit_idx, key=lambda i: kept_records[i][2].x + kept_records[i][2].w / 2.0)
                xcs_s = [kept_records[i][2].x + kept_records[i][2].w / 2.0 for i in order_s]
                grid_idx: set[int] = set()
                cols_s = 0
                used_s = [False] * len(xcs_s)
                for i, xc in enumerate(xcs_s):
                    if used_s[i]:
                        continue
                    grp = [j for j in range(i, len(xcs_s)) if abs(xcs_s[j] - xc) < 0.3 * med_w_s]
                    for j in grp:
                        used_s[j] = True
                    if len(grp) >= 2:
                        cols_s += 1
                        grid_idx.update(order_s[j] for j in grp)
                if cols_s >= 3:
                    kept_records = [rec for i, rec in enumerate(kept_records) if i not in grid_idx]
        if len(kept_records) < len(solid_records):
            solid_records = kept_records
            out_mask = np.zeros((h, w), dtype=np.uint8)
            accepted_solid = np.zeros((h, w), dtype=np.uint8)
            out_regions = []
            for m_s, _f, reg_s in solid_records:
                out_mask = cv2.bitwise_or(out_mask, m_s)
                accepted_solid = cv2.bitwise_or(accepted_solid, m_s)
                out_regions.append(reg_s)

    # Merge nearby solid parts of one logo (fragmented seeds) and
    # complete the joint silhouette toward its hull.
    merged_records: list[tuple[np.ndarray, dict, Region]] = []
    merged_constituents: set[int] = set()
    if len(solid_records) >= 2:
        boxes = [cv2.boundingRect(rec[0]) for rec in solid_records]
        parent_s = list(range(len(solid_records)))

        def find_s(a: int) -> int:
            while parent_s[a] != a:
                parent_s[a] = parent_s[parent_s[a]]
                a = parent_s[a]
            return a

        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                # The silhouette is a complete-shape hypothesis,
                # not a fragment: hull-merging it with a scene
                # solid bloats the mask (Track N real photo
                # 180x237 silhouette + door solid -> 443x275).
                if _silhouette_region is not None and (
                        solid_records[i][2] is _silhouette_region
                        or solid_records[j][2] is _silhouette_region):
                    continue
                xi, yi, wi, hi = boxes[i]
                xj, yj, wj, hj = boxes[j]
                gap_x = max(0, max(xi, xj) - min(xi + wi, xj + wj))
                gap_y = max(0, max(yi, yj) - min(yi + hi, yj + hj))
                if gap_x <= 50 and gap_y <= 50:
                    ri, rj = find_s(i), find_s(j)
                    if ri != rj:
                        parent_s[ri] = rj
        clusters_s: dict[int, list[int]] = {}
        for i in range(len(solid_records)):
            clusters_s.setdefault(find_s(i), []).append(i)
        for idxs in clusters_s.values():
            if len(idxs) < 2:
                continue
            union = np.zeros((h, w), dtype=np.uint8)
            for i in idxs:
                union = cv2.bitwise_or(union, solid_records[i][0])
            big_i = max(idxs, key=lambda i: np.count_nonzero(solid_records[i][0]))
            fit_m = solid_records[big_i][1]
            bg_m = _inpaint_bg(sm, cv2.dilate(union, np.ones((21, 21), np.uint8)), dilate_px=1)
            alpha_m, denom_m = _alpha_estimate(sm, bg_m, fit_m["W"])
            contours_m, _ = cv2.findContours(union, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours_m:
                continue
            pts = np.vstack([cc.reshape(-1, 2) for cc in contours_m])
            near_band = cv2.dilate(union, np.ones((25, 25), np.uint8))
            lines = cv2.HoughLinesP(edges, 1, np.pi / 360, 45, minLineLength=28, maxLineGap=5)
            extra = []
            # Clip line endpoints to the union bbox + margin: a
            # scene line whose midpoint grazes the union must not
            # drag the hull across the frame (Track N real photo:
            # hull 443x275 from a 180x237 silhouette + 171x178 part).
            _ux, _uy, _uw, _uh = cv2.boundingRect(union)
            if lines is not None:
                for l in np.asarray(lines).reshape(-1, 4):
                    x1, y1, x2, y2 = [int(v) for v in l]
                    mx, my = (x1 + x2) // 2, (y1 + y2) // 2
                    if 0 <= mx < w and 0 <= my < h and near_band[my, mx] > 0:
                        extra.append([int(np.clip(x1, _ux - 24, _ux + _uw + 24)),
                                      int(np.clip(y1, _uy - 24, _uy + _uh + 24))])
                        extra.append([int(np.clip(x2, _ux - 24, _ux + _uw + 24)),
                                      int(np.clip(y2, _uy - 24, _uy + _uh + 24))])
            if extra:
                pts = np.vstack([pts, np.array(extra, dtype=np.int32)])
            # Hull from silhouette points only: adding bounding-box
            # corners turns the hull into the box and the completion
            # then fills scene between distant fragments.
            hull = cv2.convexHull(pts)
            hull_mask = np.zeros((h, w), dtype=np.uint8)
            cv2.drawContours(hull_mask, [hull], -1, 255, thickness=cv2.FILLED)
            union_area = float(np.count_nonzero(union))
            if union_area <= 0 or float(np.count_nonzero(hull_mask)) >= 1.8 * union_area:
                continue
            near = cv2.dilate(union, np.ones((31, 31), np.uint8))
            alpha_ok = np.where((alpha_m >= fit_m["a"] - 0.20) & (alpha_m <= fit_m["a"] + 0.20), 255, 0).astype(np.uint8)
            invisible = np.where((denom_m <= 400.0) & (near > 0), 255, 0).astype(np.uint8)
            # Pixels deviating from the median background toward W are
            # logo pixels even where the inpainted background (hence
            # alpha) is unreliable, e.g. across a shadow boundary.
            bg_med_m = ctx["bg"].astype(np.float32)
            w_dir = fit_m["W"].astype(np.float32) - bg_med_m
            w_norm = np.maximum(np.linalg.norm(w_dir, axis=2), 1e-6)
            proj_m = np.sum(ctx["dev_vec"] * (w_dir / w_norm[..., None]), axis=2)
            toward_w = np.where((proj_m > 3.0) & (proj_m / np.maximum(ctx["dev"], 1e-6) > 0.3), 255, 0).astype(np.uint8)
            # No bare `near` term: proximity to the union inside a
            # big hull admits plain scene (Track N). Completion
            # pixels need alpha/invisible/toward-W evidence; the
            # close+hole-fill below bridges small gaps.
            completion = cv2.bitwise_and(
                hull_mask, cv2.bitwise_or(cv2.bitwise_or(alpha_ok, invisible), toward_w)
            )
            completion = _fill_holes(_close_crop(completion, 11))
            added = float(np.count_nonzero(cv2.bitwise_and(completion, cv2.bitwise_not(union))))
            if added >= 0.7 * union_area:
                continue
            merged = cv2.bitwise_or(union, completion)
            out_mask = cv2.bitwise_or(out_mask, merged)
            accepted_solid = cv2.bitwise_or(accepted_solid, merged)
            xs, ys, bw2, bh2 = cv2.boundingRect(merged)
            merged_score = max(float(solid_records[i][1].get("score", 0.5)) for i in idxs)
            merged_region = Region(int(xs), int(ys), int(bw2), int(bh2), "logo", 0.8, fill_box=False)
            out_regions.append(merged_region)
            merged_records.append((merged.copy(), dict(fit_m, score=merged_score), merged_region))
            merged_constituents.update(idxs)
    if merged_records:
        solid_records = [rec for i, rec in enumerate(solid_records) if i not in merged_constituents] + merged_records

    if os.environ.get("WM_SDBG"):
        print(f"LARGE solid done t={time.time() - _t_large0:.1f}s records={len(solid_records)}", flush=True)
    # ---- glyph logos: seed-group RANSAC alpha models ----
    # A glyph pixel lies on the segment B -> W in colour space. Within
    # each seed group, search (alpha, W) models by consensus: at the
    # true alpha, glyph pixels' implied W values cluster tightly and
    # track B with slope (1-a); scene-edge pixels scatter.
    _t_glyph0 = time.time()
    solid_dil = cv2.dilate(accepted_solid, np.ones((11, 11), np.uint8))
    glyph_results: list[tuple[np.ndarray, Region, float]] = []
    global_glyph_models: list[tuple[float, np.ndarray]] = []
    global_glyph_groups = [0]
    def _gdbg(msg):
        if os.environ.get("WM_GDBG"):
            print(msg, flush=True)

    glyph_seeds = [
        s
        for s in all_seeds
        if np.count_nonzero(cv2.bitwise_and(s["mask"], solid_dil)) <= 0.85 * max(1, np.count_nonzero(s["mask"]))
    ]
    if glyph_seeds:
        n = len(glyph_seeds)
        parent = list(range(n))

        def find(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        # Bbox proximity (25px reach = old 51px dilate overlap test,
        # without a full-frame dilate+AND per seed pair, Track L).
        for i in range(n):
            si = glyph_seeds[i]
            for j in range(i + 1, n):
                sj = glyph_seeds[j]
                gap_x = max(0, max(si["x"], sj["x"]) - min(si["x"] + si["w"], sj["x"] + sj["w"]))
                gap_y = max(0, max(si["y"], sj["y"]) - min(si["y"] + si["h"], sj["y"] + sj["h"]))
                if gap_x <= 25 and gap_y <= 25:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[ri] = rj
        groups: dict[int, list[dict]] = {}
        for i, s in enumerate(glyph_seeds):
            groups.setdefault(find(i), []).append(s)

        def split_group(members: list[dict]) -> list[list[dict]]:
            gx0 = min(m["x"] for m in members)
            gy0 = min(m["y"] for m in members)
            gx1 = max(m["x"] + m["w"] for m in members)
            gy1 = max(m["y"] + m["h"] for m in members)
            if (gx1 - gx0) <= 0.72 * w and (gy1 - gy0) <= 0.72 * h:
                return [members]
            if len(members) <= 1:
                return [members]
            # Split at the median seed centre along the longer axis.
            if (gx1 - gx0) >= (gy1 - gy0):
                members = sorted(members, key=lambda m: m["x"] + m["w"] / 2.0)
            else:
                members = sorted(members, key=lambda m: m["y"] + m["h"] / 2.0)
            mid = len(members) // 2
            return split_group(members[:mid]) + split_group(members[mid:])

        split_groups: list[list[dict]] = []
        for members in groups.values():
            split_groups.extend(split_group(members))
        bg_med = ctx["bg"].astype(np.float32)
        img_f = sm.astype(np.float32)
        glyph_results: list[tuple[np.ndarray, Region, float]] = []
        split_groups.sort(key=lambda ms: -sum(m["area"] for m in ms))
        if os.environ.get("WM_GDBG"):
            for _ms in split_groups[:8]:
                _gx0 = min(m["x"] for m in _ms); _gy0 = min(m["y"] for m in _ms)
                _gx1 = max(m["x"] + m["w"] for m in _ms); _gy1 = max(m["y"] + m["h"] for m in _ms)
                _sa = sum(m["area"] for m in _ms)
                print(f"GLYPH-GROUP box=({_gx0},{_gy0},{_gx1-_gx0},{_gy1-_gy0}) "
                      f"seeds={len(_ms)} seed_area={_sa} density={_sa/max(1,(_gx1-_gx0)*(_gy1-_gy0)):.3f} "
                      f"centre=({(_gx0+_gx1)/2/w:.2f},{(_gy0+_gy1)/2/h:.2f})", flush=True)
        for _gi, members in enumerate(split_groups[:2 if reduced else 3]):
            # Deterministic budget: first successful group wins
            # (later groups are scene that dilutes the mask);
            # time cap is a safety net only (Track N).
            if glyph_results and _gi >= 1:
                break
            if time.time() - _t_large0 > (35.0 if reduced else 60.0):
                break
            gx0 = min(m["x"] for m in members)
            gy0 = min(m["y"] for m in members)
            gx1 = max(m["x"] + m["w"] for m in members)
            gy1 = max(m["y"] + m["h"] for m in members)
            gw, gh = gx1 - gx0, gy1 - gy0
            if gw > 0.72 * w or gh > 0.72 * h or gw < 0.06 * w or gh < 0.06 * h:
                continue
            seed_mask = np.zeros((h, w), dtype=np.uint8)
            for m in members:
                seed_mask = cv2.bitwise_or(seed_mask, m["mask"])
            if np.count_nonzero(seed_mask) < area_img * 0.0008:
                continue
            zone = np.zeros((h, w), dtype=bool)
            zone[max(0, gy0 - 8) : min(h, gy1 + 8), max(0, gx0 - 8) : min(w, gx1 + 8)] = True
            _zbox = (gx0 - 90, gy0 - 90, gx1 + 90, gy1 + 90)
            sel = zone & (dev > 8.0) & (dev < 70.0)
            if np.count_nonzero(sel) < 200:
                sel = zone & (dev > 8.0)
            if np.count_nonzero(sel) < 200:
                continue
            I_s = img_f[sel]
            B_s = bg_med[sel]
            if len(I_s) > 14000:
                idx = np.linspace(0, len(I_s) - 1, 14000).astype(int)
                I_s, B_s = I_s[idx], B_s[idx]
            models: list[tuple[int, float, np.ndarray]] = []
            for a_try in np.arange(0.08, 0.96, 0.04):
                W_i = B_s + (I_s - B_s) / a_try
                ok = np.all((W_i >= -20) & (W_i <= 275), axis=1)
                if np.count_nonzero(ok) < 100:
                    continue
                bins = np.round(W_i[ok] / 20.0).astype(int)
                keys, counts = np.unique(bins, axis=0, return_counts=True)
                # Top W bins per alpha: scene colours outnumber the
                # watermark colour, so keep several candidates and
                # let component gates decide.
                order = np.argsort(counts)[::-1][:8]
                for k in order:
                    if counts[k] < 150:
                        continue
                    inliers = np.all(bins == keys[k], axis=1)
                    W_med = np.median(W_i[ok][inliers], axis=0)
                    models.append((int(counts[k]), float(a_try), W_med))
            scored: list[tuple[int, float, np.ndarray]] = []
            for _count, a_try, W_med in models:
                denom = np.sum((W_med[None, :] - B_s) ** 2, axis=1)
                alpha_s = np.sum((I_s - B_s) * (W_med[None, :] - B_s), axis=1) / np.maximum(denom, 1e-6)
                pred_s = B_s + np.clip(alpha_s, 0, 1)[:, None] * (W_med[None, :] - B_s)
                resid_s = np.max(np.abs(I_s - pred_s), axis=1)
                inl = (resid_s < 12.0) & (alpha_s >= a_try - 0.15) & (alpha_s <= a_try + 0.15) & (denom > 400.0)
                if np.count_nonzero(inl) < 150:
                    continue
                B_i, I_i = B_s[inl], I_s[inl]
                Bc = B_i - B_i.mean(axis=0, keepdims=True)
                Ic = I_i - I_i.mean(axis=0, keepdims=True)
                var_b = float(np.sum(Bc * Bc))
                slope = float(np.sum(Ic * Bc)) / var_b if var_b > 1e-6 else 0.0
                if a_try < 0.85 and abs(slope - (1.0 - a_try)) > 0.28:
                    continue
                scored.append((int(np.count_nonzero(inl)), a_try, W_med))
            scored.sort(key=lambda m: m[0], reverse=True)
            _gdbg(f"GLYPH-SCORED group=({gx0},{gy0},{gw},{gh}) " + ", ".join(
                f"({c},{a:.2f},{W.round(0).tolist()})" for c, a, W in scored[:20]))
            chosen: list[tuple[float, np.ndarray]] = []
            for count, a_try, W_med in scored:
                if any(
                    float(np.linalg.norm(W_med - Wc)) < 40.0 and abs(a_try - ac) < 0.12 for ac, Wc in chosen
                ):
                    continue
                chosen.append((a_try, W_med))
                # Scene colours outnumber watermark colours, so
                # inlier-count ranking buries true logo models
                # below scene models; keep enough candidates for
                # the letter-likeness gates to judge.
                if len(chosen) >= (4 if reduced else 6):
                    break
            # Colour-diversity reserve: a multi-colour logo's
            # minority colour (orange text under navy text) ranks
            # below every scene colour by inlier count. Reserve
            # slots for scored models whose W is far (>= 60) from
            # every chosen model, so minority logo colours reach
            # the letter-likeness gates. A reserve colour must
            # also be rare as an exact colour in the image: scene
            # colours (grass green, roof brown, cloud white) fill
            # large exact-colour populations, while a translucent
            # logo's W occurs almost nowhere exactly (its pixels
            # are blends).
            reserve: list[tuple[float, np.ndarray]] = []
            for count, a_try, W_med in scored:
                if len(chosen) + len(reserve) >= 11:
                    break
                if any(float(np.linalg.norm(W_med - Wc)) < 60.0
                       for _ac, Wc in chosen + reserve):
                    continue
                _dist_w_r = np.max(
                    np.abs(img_f[::2, ::2] - W_med[None, None, :].astype(np.float32)), axis=2)
                if float(np.mean(_dist_w_r < 20.0)) > 0.015:
                    continue
                reserve.append((a_try, W_med))
            if not chosen:
                continue
            cand = np.zeros((h, w), dtype=np.uint8)
            accepted_models = 0
            accepted_main_models = 0
            accepted_model_info: list[tuple[float, np.ndarray, np.ndarray]] = []
            # Reserve (minority-colour) models are evaluated only
            # when a main model already accepted in this group: a
            # multi-colour logo's second colour lives in a group
            # whose first colour passed; scene groups whose main
            # models all failed must not gain acceptance through
            # reserve colours.
            _model_queue = list(chosen)
            _reserve_pending = list(reserve)
            _in_reserve = False
            while True:
                if not _model_queue:
                    if _reserve_pending and accepted_models >= 1:
                        _model_queue = _reserve_pending
                        _reserve_pending = []
                        _in_reserve = True
                    else:
                        break
                a_try, W_med = _model_queue.pop(0)
                if accepted_models >= 4:
                    break
                if a_try < 0.12:
                    continue  # sub-0.12 alpha models are scene-edge artefacts
                alpha_map, _den = _alpha_estimate_crop(sm, ctx["bg"], W_med, (gx0 - 16, gy0 - 16, gx1 + 16, gy1 + 16))
                resid_map = _resid_map_crop(img_f, bg_med, alpha_map, W_med, _zbox)
                resid_thr = 14.0 if a_try < 0.2 else 12.0
                good = zone & (dev > 5.0) & (alpha_map >= a_try - 0.15) & (alpha_map <= a_try + 0.15) & (resid_map < resid_thr)
                keep_c = np.where(good, 255, 0).astype(np.uint8)
                near = cv2.dilate(keep_c, np.ones((7, 7), np.uint8)) > 0
                fringe = near & zone & (dev > 3.0) & (alpha_map >= a_try - 0.18) & (alpha_map <= a_try + 0.18) & (resid_map < resid_thr + 4.0)
                keep_c = cv2.bitwise_or(keep_c, np.where(fringe, 255, 0).astype(np.uint8))
                comps = []
                for c in _components(keep_c):
                    if c["area"] < 25 or c["h"] > 0.40 * h or c["w"] > 0.45 * w:
                        continue
                    comps.append(c)
                if len(comps) >= 4:
                    modal_w = float(np.median([c["w"] for c in comps]))
                    modal_h = float(np.median([c["h"] for c in comps]))
                    units = [
                        c
                        for c in comps
                        if abs(c["w"] - modal_w) < 0.12 * modal_w and abs(c["h"] - modal_h) < 0.12 * modal_h
                    ]
                    if len(units) >= 4:
                        xcs = sorted(c["x"] + c["w"] / 2.0 for c in units)
                        cols_sz = 0
                        used_sz = [False] * len(xcs)
                        for i, xc in enumerate(xcs):
                            if used_sz[i]:
                                continue
                            grp = [j for j in range(i, len(xcs)) if abs(xcs[j] - xc) < 0.12 * modal_w]
                            for j in grp:
                                used_sz[j] = True
                            if len(grp) >= 2:
                                cols_sz += 1
                        rows_sz = {round((c["y"] + c["h"] / 2.0) / max(1.0, 0.5 * modal_h)) for c in units}
                        if cols_sz >= 3 and len(rows_sz) >= 2:
                            drop_labels = {c["label"] for c in units}
                            comps = [c for c in comps if c["label"] not in drop_labels]
                comps = [c for c in comps if 0.18 <= (c["w"] / max(1, c["h"])) <= 3.2]
                _gdbg(f"GLYPH-MODEL a={a_try:.2f} W={W_med.round(0)} comps=" + ", ".join(f"({c['x']},{c['y']},{c['w']},{c['h']},a{c['area']})" for c in comps[:24]))
                kept_area = sum(c["area"] for c in comps)
                if len(comps) < 3 or kept_area < area_img * 0.0008:
                    _gdbg(f"GLYPH-REJ fewcomps a={a_try:.2f} W={W_med.round(0)} n={len(comps)} area={kept_area}")
                    continue
                # Architecture rejection: window panes are filled
                # rectangles (extent ~0.9) repeated on a grid;
                # glyph strokes have lower extent and letter
                # heights cluster without forming a pane grid.
                # (Extent is judged after the architecture drops
                # below, on the surviving letter-like comps.)
                # Drop architecture units instead of rejecting the
                # model: window panes share near-identical (w,h)
                # and repeat their x-centres across rows; letters
                # share heights but vary in width and do not form
                # multi-row columns. Scene fragments far outside
                # the dominant height band are dropped the same
                # way. The model is rejected only if too little
                # letter-like area survives the drops.
                def _cluster_ids(vals: list[float], tol: float) -> list[int]:
                    order = sorted(range(len(vals)), key=lambda i: vals[i])
                    ids = [0] * len(vals)
                    cur, last = -1, -1e9
                    for i in order:
                        if vals[i] - last > tol:
                            cur += 1
                            last = vals[i]
                        ids[i] = cur
                    return ids

                drop_labels_g: set[int] = set()
                size_groups: dict[tuple[int, int], list[dict]] = {}
                for c in comps:
                    size_groups.setdefault((round(c["w"] / 6), round(c["h"] / 6)), []).append(c)
                for grp in size_groups.values():
                    if len(grp) < 4:
                        continue
                    gw_g = float(np.median([c["w"] for c in grp]))
                    gh_g = float(np.median([c["h"] for c in grp]))
                    col_ids = _cluster_ids([c["x"] + c["w"] / 2.0 for c in grp], 0.3 * gw_g)
                    row_ids = _cluster_ids([c["y"] + c["h"] / 2.0 for c in grp], 0.3 * gh_g)
                    multi_row_cols = 0
                    for col in set(col_ids):
                        rows_in_col = {row_ids[i] for i in range(len(grp)) if col_ids[i] == col}
                        if len(rows_in_col) >= 2:
                            multi_row_cols += 1
                    if multi_row_cols >= 3:
                        drop_labels_g.update(c["label"] for c in grp)
                if drop_labels_g:
                    comps = [c for c in comps if c["label"] not in drop_labels_g]
                if len(comps) >= 3:
                    # Dominant height band by area (letters of two
                    # lines + logo parts span ~2.5x in height).
                    h_bins: dict[int, int] = {}
                    for c in comps:
                        h_bins[round(c["h"] / 8)] = h_bins.get(round(c["h"] / 8), 0) + c["area"]
                    h_mode = max(h_bins.items(), key=lambda kv: kv[1])[0] * 8.0
                    band_comps = [c for c in comps if 0.30 * h_mode <= c["h"] <= 2.4 * h_mode]
                    if len(band_comps) >= 3 and sum(c["area"] for c in band_comps) >= 0.35 * sum(c["area"] for c in comps):
                        comps = band_comps
                # Per-component alpha tightness: logo fragments
                # share the model alpha (tight std); scene-edge
                # fragments sweep alpha across their width.
                tight_comps = []
                for c in comps:
                    comp_px = alpha_map[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]][
                        c["labels"][c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] == c["label"]
                    ]
                    c_std = float(np.std(comp_px)) if len(comp_px) >= 25 else 1.0
                    c["alpha_std"] = c_std
                    if c_std <= 0.07:
                        tight_comps.append(c)
                if len(tight_comps) >= 3 and sum(c["area"] for c in tight_comps) >= 0.35 * sum(c["area"] for c in comps):
                    comps = tight_comps
                # Cluster discipline: logo parts form one dominant
                # cluster (letters + icon); scene-colour models
                # scatter fragments over every window. Keep the
                # dominant cluster and its near neighbours only.
                if len(comps) >= 4:
                    parent_g = list(range(len(comps)))

                    def _find_g(a: int) -> int:
                        while parent_g[a] != a:
                            parent_g[a] = parent_g[parent_g[a]]
                            a = parent_g[a]
                        return a

                    for i in range(len(comps)):
                        for j in range(i + 1, len(comps)):
                            ci, cj = comps[i], comps[j]
                            gap_x = max(0, max(ci["x"], cj["x"]) - min(ci["x"] + ci["w"], cj["x"] + cj["w"]))
                            gap_y = max(0, max(ci["y"], cj["y"]) - min(ci["y"] + ci["h"], cj["y"] + cj["h"]))
                            if gap_x <= 22 and gap_y <= 22:
                                ri, rj = _find_g(i), _find_g(j)
                                if ri != rj:
                                    parent_g[ri] = rj
                    clusters_g: dict[int, list[dict]] = {}
                    for i, c in enumerate(comps):
                        clusters_g.setdefault(_find_g(i), []).append(c)
                    # Scene-spread handling: score clusters by
                    # alpha-tight area (logo clusters are tight,
                    # scene fragments sweep). Keep tight clusters
                    # and their neighbours; a model still spread
                    # over many clusters afterwards is scene.
                    def _cl_score(members: list[dict]) -> float:
                        return sum(c["area"] * max(0.0, 1.0 - min(1.0, c.get("alpha_std", 1.0) / 0.12)) for c in members)

                    if len(clusters_g) >= 4:
                        scored_cl = sorted(clusters_g.values(), key=_cl_score, reverse=True)
                        best_score = _cl_score(scored_cl[0])
                        if best_score <= 0:
                            _gdbg(f"GLYPH-REJ spread a={a_try:.2f} W={W_med.round(0)} clusters={len(clusters_g)} noscore")
                            continue
                        bx0 = min(c["x"] for c in scored_cl[0])
                        by0 = min(c["y"] for c in scored_cl[0])
                        bx1 = max(c["x"] + c["w"] for c in scored_cl[0])
                        by1 = max(c["y"] + c["h"] for c in scored_cl[0])
                        kept_cl2: list[dict] = []
                        kept_n = 0
                        for members in scored_cl:
                            cx0 = min(c["x"] for c in members)
                            cy0 = min(c["y"] for c in members)
                            cx1 = max(c["x"] + c["w"] for c in members)
                            cy1 = max(c["y"] + c["h"] for c in members)
                            gap_x = max(0, max(bx0, cx0) - min(bx1, cx1))
                            gap_y = max(0, max(by0, cy0) - min(by1, cy1))
                            # A tight cluster far from the best is
                            # still logo evidence (a solid part's
                            # fragments sit apart from letter
                            # clusters); keep it on its own merit.
                            _cl_area = sum(c["area"] for c in members)
                            _cl_tight = _cl_score(members) / max(1, _cl_area)
                            if _cl_score(members) >= 0.30 * best_score or (gap_x <= 70 and gap_y <= 70) or (_cl_area >= 60 and _cl_tight >= 0.45):
                                kept_cl2.extend(members)
                                kept_n += 1
                        if kept_n >= 6:
                            _gdbg(f"GLYPH-REJ spread a={a_try:.2f} W={W_med.round(0)} clusters={len(clusters_g)} kept={kept_n}")
                            continue
                        comps = kept_cl2
                        clusters_g = {0: comps}
                    if len(clusters_g) >= 2:
                        def _cl_box(members: list[dict]) -> tuple[int, int, int, int]:
                            x0 = min(c["x"] for c in members)
                            y0 = min(c["y"] for c in members)
                            x1 = max(c["x"] + c["w"] for c in members)
                            y1 = max(c["y"] + c["h"] for c in members)
                            return x0, y0, x1, y1

                        best_cl = max(clusters_g.values(), key=lambda ms: sum(c["area"] for c in ms))
                        bx0, by0, bx1, by1 = _cl_box(best_cl)
                        kept_cl = list(best_cl)
                        for members in clusters_g.values():
                            if members is best_cl:
                                continue
                            cx0, cy0, cx1, cy1 = _cl_box(members)
                            gap_x = max(0, max(bx0, cx0) - min(bx1, cx1))
                            gap_y = max(0, max(by0, cy0) - min(by1, cy1))
                            if gap_x <= 70 and gap_y <= 70:
                                kept_cl.extend(members)
                        comps = kept_cl
                # Scene-colour veto: a model whose W is a dominant
                # scene colour (window frames, panes) explains the
                # building, not a logo. True logo colours barely
                # occur outside the mark itself.
                outside_zone = np.ones((h, w), dtype=bool)
                outside_zone[max(0, gy0 - 20) : min(h, gy1 + 20), max(0, gx0 - 20) : min(w, gx1 + 20)] = False
                if int(np.count_nonzero(outside_zone)) > 1000:
                    _oz = outside_zone[::2, ::2]
                    dist_w_out = np.max(np.abs(img_f[::2, ::2][_oz] - W_med[None, :].astype(np.float32)), axis=1)
                    scene_frac_w = float(np.mean(dist_w_out < 28.0))
                    if scene_frac_w > 0.02:
                        _gdbg(f"GLYPH-REJ scenecolour a={a_try:.2f} W={W_med.round(0)} frac={scene_frac_w:.3f}")
                        continue
                # Exact-colour veto: flat scene objects (panes,
                # clouds in synthetic scenes) share one exact
                # colour across the frame; a translucent logo's W
                # almost never occurs exactly (its pixels are
                # blends). Reject models whose W matches a large
                # exact-colour population.
                dist_w_all = _dist_w_crop(img_f, W_med, _zbox)
                exact_frac_w = float(np.mean(
                    np.max(np.abs(img_f[::2, ::2]
                                  - W_med[None, None, :].astype(np.float32)),
                           axis=2) < 8.0))
                if exact_frac_w > 0.015:
                    _gdbg(f"GLYPH-REJ exactcolour a={a_try:.2f} W={W_med.round(0)} frac={exact_frac_w:.3f}")
                    continue
                # In-zone scene-colour veto: a scene colour (tree
                # green, sky) fills large flat areas inside the
                # group zone OUTSIDE the letter components; a logo
                # colour occurs (blended) only inside its mark.
                # The outside-zone veto above misses scene colours
                # when the group box covers most of the scene.
                _comp_mask = np.zeros((h, w), bool)
                for c in comps:
                    _comp_mask[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] |= (
                        c["labels"][c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] == c["label"])
                _comp_dil = cv2.dilate(
                    np.where(_comp_mask, 255, 0).astype(np.uint8),
                    np.ones((5, 5), np.uint8)) > 0
                _zone_px = int(np.count_nonzero(zone))
                if _zone_px > 1000:
                    _scene_in_zone = int(np.count_nonzero(
                        zone & ~_comp_dil & (dist_w_all < 12.0)))
                    if _scene_in_zone > 2000 and _scene_in_zone > 0.03 * _zone_px:
                        _gdbg(f"GLYPH-REJ inzone-scene a={a_try:.2f} W={W_med.round(0)} px={_scene_in_zone}")
                        continue
                kept_area = sum(c["area"] for c in comps)
                if len(comps) < 3 or kept_area < area_img * 0.0008:
                    _gdbg(f"GLYPH-REJ archdrop a={a_try:.2f} n={len(comps)} area={kept_area}")
                    continue
                med_w = float(np.median([c["w"] for c in comps]))
                med_h = float(np.median([c["h"] for c in comps]))
                extents = [c["area"] / float(c["w"] * c["h"]) for c in comps]
                if float(np.median(extents)) > 0.80:
                    _gdbg(f"GLYPH-REJ extent a={a_try:.2f} medext={float(np.median(extents)):.2f} n={len(comps)}")
                    continue
                bar_area = sum(
                    c["area"] for c in comps if (c["w"] / max(1, c["h"])) < 0.2 or (c["w"] / max(1, c["h"])) > 3.0
                )
                if kept_area > 0 and bar_area / kept_area > 0.45:
                    continue
                weighted_extent = float(
                    sum(c["area"] * (c["area"] / float(c["w"] * c["h"])) for c in comps) / max(1, kept_area)
                )
                if weighted_extent < 0.20:
                    continue
                # Glyph strokes are thin; flat scene shapes (walls,
                # tree blobs) are thick. Reject models whose
                # components are mostly thick blobs -- unless the
                # thick component's alpha is tight (a solid logo
                # part like a house body shares the model alpha,
                # a scene blob's alpha scatters).
                thick_area = 0
                big_hole_area = 0
                for c in comps:
                    comp = np.where(
                        c["labels"][c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] == c["label"], 255, 0
                    ).astype(np.uint8)
                    max_d = float(cv2.distanceTransform(comp, cv2.DIST_L2, 3).max()) if c["area"] else 0.0
                    if max_d > max(8.0, 0.014 * min(h, w)):
                        comp_alpha = alpha_map[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]][comp > 0]
                        comp_std = float(np.std(comp_alpha)) if len(comp_alpha) >= 25 else 1.0
                        if comp_std > 0.06:
                            thick_area += c["area"]
                    # Scene shape outlines enclose large flat interiors;
                    # glyph stroke holes are small. Weight by hole
                    # size: a window-frame ring comp encloses a
                    # pane-sized hole that dwarfs the ring itself.
                    hole_px = float(np.count_nonzero(_fill_holes(comp)) - c["area"])
                    if hole_px > 800 and hole_px / float(c["w"] * c["h"]) > 0.3:
                        big_hole_area += hole_px
                if kept_area > 0 and thick_area / kept_area > 0.5:
                    _gdbg(f"GLYPH-REJ thick a={a_try:.2f} frac={thick_area/max(1,kept_area):.2f}")
                    continue
                if kept_area > 0 and big_hole_area / kept_area > 0.35:
                    _gdbg(f"GLYPH-REJ bighole a={a_try:.2f} frac={big_hole_area/max(1,kept_area):.2f}")
                    continue
                # Glyph pixels share one alpha; scene-edge bands sweep
                # alpha across their width.
                alpha_stds = []
                for c in comps:
                    comp_px = alpha_map[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]][
                        c["labels"][c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] == c["label"]
                    ]
                    if len(comp_px) >= 25:
                        alpha_stds.append((float(np.std(comp_px)), c["area"]))
                if alpha_stds:
                    alpha_stds.sort(key=lambda t: t[0])
                    total_a = sum(a for _s, a in alpha_stds)
                    acc = 0
                    med_std = alpha_stds[-1][0]
                    for s_val, a_val in alpha_stds:
                        acc += a_val
                        if acc >= 0.5 * total_a:
                            med_std = s_val
                            break
                    if med_std > 0.11:
                        _gdbg(f"GLYPH-REJ medstd a={a_try:.2f} std={med_std:.3f}")
                        continue
                if a_try >= 0.85:
                    # Near-opaque models also fit scene colours
                    # (clouds, panes); letter components have
                    # tightly clustered heights and stroke extent.
                    heights = np.array([c["h"] for c in comps], dtype=np.float32)
                    h_iqr = float(np.percentile(heights, 75) - np.percentile(heights, 25))
                    if float(np.median(extents)) > 0.65 or h_iqr > 0.40 * max(1.0, med_h):
                        _gdbg(f"GLYPH-REJ opaque-letter a={a_try:.2f} medext={float(np.median(extents)):.2f} hiqr={h_iqr:.0f}")
                        continue
                if a_try >= 0.88:
                    hole_fracs = []
                    for c in comps:
                        comp = np.where(c["labels"][c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] == c["label"], 255, 0).astype(np.uint8)
                        filled = _fill_holes(comp)
                        hole_fracs.append(float(np.count_nonzero(filled) - c["area"]) / float(c["w"] * c["h"]))
                    if hole_fracs and float(np.median(hole_fracs)) > 0.35:
                        continue
                accepted_models += 1
                if not _in_reserve:
                    accepted_main_models += 1
                model_keep = np.zeros((h, w), dtype=np.uint8)
                for c in comps:
                    model_keep[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] = cv2.bitwise_or(
                        model_keep[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]],
                        np.where(c["labels"][c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]] == c["label"], 255, 0).astype(np.uint8),
                    )
                # Two-round grow. Solid logo parts wider than the
                # median-bg kernel start as edge fragments only;
                # inpainting just the fragments leaves their
                # interiors as sources (bg = logo colour, alpha
                # collapses). Round 1 inpaints a generously
                # dilated+filled fragment network so interiors get
                # a scene estimate; round 2 re-inpaints the grown
                # mask so scene detail (window pattern) returns
                # to the estimate and alpha gates sharpen. Each
                # step is alpha-gated so scene areas stay out.
                base_area = max(1, np.count_nonzero(model_keep))
                _gdbg(f"GLYPH-STAGE a={a_try:.2f} W={W_med.round(0)} comps_area={base_area}")
                alpha2 = _den2 = resid2 = dev2 = None
                for _round, _dil in ((1, 61), (2, 21)):
                    if _round == 1:
                        # Hull-based bg mask: sparse corner
                        # fragments do not enclose a solid part, so
                        # a dilated-fragment inpaint leaves its
                        # interior as sources. The hull inpaints
                        # the whole part footprint.
                        _cnts1, _ = cv2.findContours(cv2.dilate(model_keep, np.ones((21, 21), np.uint8)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                        _bgmask = cv2.dilate(_fill_holes(cv2.dilate(model_keep, np.ones((_dil, _dil), np.uint8))), np.ones((7, 7), np.uint8))
                        if _cnts1:
                            _pts1 = np.vstack([cc.reshape(-1, 2) for cc in _cnts1])
                            _hull1 = np.zeros((h, w), dtype=np.uint8)
                            cv2.drawContours(_hull1, [cv2.convexHull(_pts1)], -1, 255, thickness=cv2.FILLED)
                            if float(np.count_nonzero(_hull1)) < 40.0 * base_area and float(np.count_nonzero(_hull1)) < 0.35 * h * w:
                                # Dilate well past the hull: a convex
                                # hull of corner fragments cuts the
                                # silhouette's straight edges, and
                                # pixels outside the inpaint mask
                                # measure alpha 0 and never grow.
                                _bgmask = cv2.bitwise_or(
                                    cv2.dilate(_hull1, np.ones((25, 25), np.uint8)),
                                    cv2.dilate(_fill_holes(cv2.dilate(model_keep, np.ones((61, 61), np.uint8))), np.ones((7, 7), np.uint8)),
                                )
                        bg2 = _inpaint_bg(sm, _bgmask, dilate_px=1)
                    else:
                        bg2 = _inpaint_bg(sm, cv2.dilate(_fill_holes(cv2.dilate(model_keep, np.ones((_dil, _dil), np.uint8))), np.ones((7, 7), np.uint8)), dilate_px=1)
                    alpha2, _den2 = _alpha_estimate_crop(sm, bg2, W_med, (gx0 - 16, gy0 - 16, gx1 + 16, gy1 + 16))
                    resid2 = _resid_map_crop(img_f, bg2, alpha2, W_med, _zbox)
                    dev2 = _dev_map_crop(img_f, bg2, _zbox)
                    # Round 2 may only refine within a bounded band
                    # around the round-1 result: with a recomputed
                    # bg, an unbounded front creeps into scene
                    # (each step's inpaint gradient manufactures
                    # alpha-band pixels at the moving edge).
                    grow_zone = zone if _round == 1 else (zone & (cv2.dilate(model_keep, np.ones((71, 71), np.uint8)) > 0))
                    # Deblend-consistency gate: with an inpainted bg,
                    # logo pixels over scene pattern measure alpha
                    # too high (bg smeared toward the flat colour)
                    # and resid too large, so a tight alpha band
                    # stalls. Deblending at the model alpha must
                    # land near the bg estimate for true logo
                    # pixels; scene pixels deblend to colours far
                    # from any local scene estimate.
                    _bfix = (img_f - a_try * W_med.astype(np.float32)[None, None, :]) / max(1e-3, 1.0 - a_try)
                    _dist_fix = _dev_map_crop(_bfix, bg2, _zbox)
                    for _step in range(6):
                        near2 = cv2.dilate(model_keep, np.ones((25, 25), np.uint8)) > 0
                        grow2 = near2 & grow_zone & (dev2 > 4.0) & (alpha2 >= a_try - 0.18) & (alpha2 <= a_try + 0.45) & (_dist_fix <= 32.0)
                        grown2 = cv2.bitwise_or(model_keep, np.where(grow2, 255, 0).astype(np.uint8))
                        if np.count_nonzero(grown2) > 14.0 * base_area:
                            break
                        if np.array_equal(grown2, model_keep):
                            break
                        model_keep = grown2
                    _gdbg(f"GLYPH-STAGE round={_round} area={int(np.count_nonzero(model_keep))}")
                # Silhouette completion: parts of the mark over
                # near-W scene (white logo part on a white door)
                # carry no measurable alpha, but they sit inside
                # the confirmed silhouette's hull, close to
                # confirmed pixels, with colour near W. Completing
                # them is what lifts recall to the full silhouette.
                contours_g, _ = cv2.findContours(model_keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if contours_g:
                    pts_g = np.vstack([cc.reshape(-1, 2) for cc in contours_g])
                    hull_g = cv2.convexHull(pts_g)
                    hull_mask_g = np.zeros((h, w), dtype=np.uint8)
                    cv2.drawContours(hull_mask_g, [hull_g], -1, 255, thickness=cv2.FILLED)
                    if float(np.count_nonzero(hull_mask_g)) < 2.2 * float(np.count_nonzero(model_keep)):
                        near_g = cv2.dilate(model_keep, np.ones((31, 31), np.uint8)) > 0
                        dist_w = _dist_w_crop(img_f, W_med, _zbox)
                        unmeas = (_den2 <= 400.0) & (dist_w < 30.0)
                        loose = (dev2 > 3.0) & (alpha2 >= a_try - 0.20) & (alpha2 <= a_try + 0.20) & (resid2 < resid_thr + 6.0)
                        # The inpainted bg2 can be contaminated by
                        # neighbouring logo parts (a white door
                        # inside a navy body inpaints navy); the
                        # median-bg alpha from the model stage is
                        # the second opinion.
                        loose_ctx = (dev > 3.0) & (alpha_map >= a_try - 0.20) & (alpha_map <= a_try + 0.20) & (resid_map < resid_thr + 4.0)
                        add_g = (hull_mask_g > 0) & near_g & zone & (unmeas | loose | loose_ctx)
                        grown_g = cv2.bitwise_or(model_keep, np.where(add_g, 255, 0).astype(np.uint8))
                        grown_g = _fill_holes(_close_crop(grown_g, 9), max_area=int(0.25 * gw * gh))
                        if np.count_nonzero(grown_g) <= 3.0 * base_area:
                            model_keep = grown_g
                    _gdbg(f"GLYPH-STAGE completion area={int(np.count_nonzero(model_keep))}")
                # Opaque-scene check: against an inpainted
                # background (scene behind the mark), a translucent
                # logo measures its true alpha; an opaque scene
                # shape (plant leaves, panes) measures alpha ~1
                # toward its own colour whatever low-alpha model
                # the median-bg RANSAC fitted to it.
                _bg_i = _inpaint_bg(sm, cv2.dilate(model_keep, np.ones((7, 7), np.uint8)), dilate_px=1)
                _alpha_i, _den_i = _alpha_estimate_crop(
                    sm, _bg_i, W_med, (gx0 - 16, gy0 - 16, gx1 + 16, gy1 + 16))
                _dev_i = _dev_map_crop(img_f, _bg_i, _zbox)
                _meas_i = (model_keep > 0) & (_den_i > 400.0) & (_dev_i > 5.0)
                if int(np.count_nonzero(_meas_i)) >= 400:
                    _med_ai = float(np.median(_alpha_i[_meas_i]))
                    # Fixed-alpha residual: per-pixel alpha always
                    # fits a scene shape whose colour is near W;
                    # predicting with the MODEL alpha against the
                    # inpainted scene separates a true translucent
                    # overlay (small residual) from an opaque
                    # shape (residual ~ (1-a)*|S-B|).
                    _resid_i = _resid_map_crop(img_f, _bg_i, None, W_med, _zbox, fixed_a=a_try)
                    _med_resid_i = float(np.median(_resid_i[_meas_i]))
                    # Refit W from inliers first: a minority-colour
                    # model's bin-median W is contaminated by the
                    # majority colour's pixels, inflating its
                    # residual; inliers of the current model give
                    # the colour the mark actually has. A scene
                    # shape's inliers refit to the same W, so its
                    # residual stays high.
                    _inl_i = _meas_i & (_resid_i < 14.0)
                    if int(np.count_nonzero(_inl_i)) >= 400:
                        _W2 = np.median(
                            _bg_i[_inl_i].astype(np.float32)
                            + (img_f[_inl_i] - _bg_i[_inl_i].astype(np.float32))
                            / max(1e-3, a_try), axis=0)
                        _resid2 = _resid_map_crop(img_f, _bg_i, None, _W2, _zbox, fixed_a=a_try)
                        _med_resid_i = float(np.median(_resid2[_meas_i]))
                    _gdbg(f"GLYPH-OPAQUE a={a_try:.2f} W={W_med.round(0)} med_alpha_inpaint={_med_ai:.2f} med_resid_fixed={_med_resid_i:.1f} meas={int(np.count_nonzero(_meas_i))}")
                    if _med_resid_i > 26.0 or (_med_ai > a_try + 0.25 and _med_ai > 0.75):
                        _gdbg(f"GLYPH-REJ opaque-scene a={a_try:.2f} W={W_med.round(0)} med_alpha_inpaint={_med_ai:.2f} med_resid_fixed={_med_resid_i:.1f}")
                        accepted_models -= 1
                        continue
                # Filled-shape check: grown scene shapes (plant
                # leaves, panes) are convex blobs with extent
                # ~0.75+; letter strokes are concave (extent
                # ~0.3-0.6). A model whose grown components are
                # mostly filled blobs is scene, not lettering.
                _exts_k = [c["area"] / float(c["w"] * c["h"])
                           for c in _components(model_keep) if c["area"] >= 200]
                if len(_exts_k) >= 3 and float(np.median(_exts_k)) > 0.68:
                    _gdbg(f"GLYPH-REJ filled-shape a={a_try:.2f} W={W_med.round(0)} medext={float(np.median(_exts_k)):.2f}")
                    accepted_models -= 1
                    continue
                cand = cv2.bitwise_or(cand, model_keep)
                accepted_model_info.append((float(a_try), W_med.copy(), model_keep.copy()))
            # Solid-part completion: a solid logo part (house body)
            # may survive only as corner fragments whose grow
            # stalls. Per fragment cluster, inpaint its hull and
            # admit hull pixels the model alpha explains.
            for a_m, W_m, keep_m in accepted_model_info:
                grouped_m = cv2.dilate(keep_m, np.ones((9, 9), np.uint8))
                n_m, lab_m, stats_m, _ = cv2.connectedComponentsWithStats(grouped_m, connectivity=8)
                for ci in range(1, n_m):
                    cluster_m = cv2.bitwise_and(keep_m, np.where(lab_m == ci, 255, 0).astype(np.uint8))
                    cl_area = int(np.count_nonzero(cluster_m))
                    if cl_area < 80:
                        continue
                    # Hull from the dilated cluster: a raw convex
                    # hull of sparse fragments cuts corners and
                    # excludes silhouette parts between fragments.
                    contours_m, _ = cv2.findContours(cv2.dilate(cluster_m, np.ones((41, 41), np.uint8)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    if not contours_m:
                        continue
                    pts_m = np.vstack([cc.reshape(-1, 2) for cc in contours_m])
                    hull_m = cv2.convexHull(pts_m)
                    hull_mask_m = np.zeros((h, w), dtype=np.uint8)
                    cv2.drawContours(hull_mask_m, [hull_m], -1, 255, thickness=cv2.FILLED)
                    hull_area = float(np.count_nonzero(hull_mask_m))
                    if hull_area < 1.15 * cl_area:
                        continue
                    bg_h = _inpaint_bg(sm, cv2.dilate(hull_mask_m, np.ones((9, 9), np.uint8)), dilate_px=1)
                    # Refit (a, W) on the cluster's own pixels:
                    # RANSAC bin medians can be off enough that
                    # true silhouette pixels fail the alpha gate.
                    a_use, W_use = a_m, W_m
                    fit_c = _fit_alpha_model(sm, bg_h, cluster_m)
                    if fit_c is not None and 0.05 <= fit_c["a"] <= 0.92 and fit_c["resid"] <= 15.0:
                        a_use, W_use = float(fit_c["a"]), fit_c["W"].astype(np.float32)
                    alpha_h, denom_h = _alpha_estimate_crop(sm, bg_h, W_use, _zbox)
                    resid_h = _resid_map_crop(img_f, bg_h, alpha_h, W_use, _zbox)
                    dev_h = _dev_map_crop(img_f, bg_h, _zbox)
                    dist_w_h = _dist_w_crop(img_f, W_use, _zbox)
                    near_h = cv2.dilate(cluster_m, np.ones((31, 31), np.uint8)) > 0
                    add_h = (hull_mask_m > 0) & zone & (
                        ((dev_h > 4.0) & (np.abs(alpha_h - a_use) <= 0.16) & (resid_h < 18.0))
                        | ((denom_h <= 400.0) & (dist_w_h < 30.0) & near_h)
                    )
                    # The hull must carry real alpha evidence;
                    # pixels the inpainted bg cannot explain
                    # (logo over window pattern) join only when
                    # enclosed by passing pixels -- scene between
                    # logo parts stays open to the hull exterior
                    # and is not filled.
                    pass_frac = float(np.count_nonzero(add_h)) / max(1.0, hull_area)
                    _gdbg(f"GLYPH-SOLIDCOMP a={a_m:.2f} W={W_m.round(0)} cl={cl_area} hull={int(hull_area)} pass={pass_frac:.2f}")
                    # Icon+text clusters have huge hulls (scene
                    # between icon and letters), so their pass
                    # fraction is naturally low; a large cluster
                    # with real alpha evidence still earns the
                    # pattern-aware second pass, whose own gates
                    # (alpha band + residual) keep scene out.
                    if pass_frac < 0.10 and not (
                            cl_area >= 3000 and pass_frac >= 0.05):
                        continue
                    # Second alpha pass with bg inpainted from the
                    # passing pixels only: scene pattern (window
                    # panes) then survives in the estimate, so
                    # logo-over-pattern pixels measure alpha
                    # correctly, while plain scene pixels measure
                    # alpha ~0 and stay out.
                    pass_m = np.where(add_h, 255, 0).astype(np.uint8)
                    bg_h2 = _inpaint_bg(sm, cv2.dilate(pass_m, np.ones((7, 7), np.uint8)), dilate_px=1)
                    # Refit on passing pixels against the sharper
                    # bg estimate (the hull-bg refit can collapse
                    # when the hull inpaint is contaminated by
                    # neighbouring logo parts).
                    fit_c2 = _fit_alpha_model(sm, bg_h2, pass_m)
                    if fit_c2 is not None and 0.05 <= fit_c2["a"] <= 0.92 and fit_c2["resid"] <= 15.0:
                        a_use, W_use = float(fit_c2["a"]), fit_c2["W"].astype(np.float32)
                    alpha_h2, _den_h2 = _alpha_estimate_crop(sm, bg_h2, W_use, _zbox)
                    resid_h2 = _resid_map_crop(img_f, bg_h2, alpha_h2, W_use, _zbox)
                    dev_h2 = _dev_map_crop(img_f, bg_h2, _zbox)
                    near_h2 = cv2.dilate(pass_m, np.ones((61, 61), np.uint8)) > 0
                    add_h2 = (hull_mask_m > 0) & zone & near_h2 & (dev_h2 > 4.0) & (np.abs(alpha_h2 - a_use) <= 0.16) & (resid_h2 < 14.0)
                    filled_h = cv2.bitwise_or(pass_m, np.where(add_h2, 255, 0).astype(np.uint8))
                    filled_h = _fill_holes(
                        _close_crop(filled_h, 9),
                        max_area=int(0.10 * hull_area),
                    )
                    filled_h = cv2.bitwise_and(filled_h, hull_mask_m)
                    cand = cv2.bitwise_or(cand, filled_h)
            if accepted_models == 0 or np.count_nonzero(cand) < area_img * 0.0008:
                _gdbg(f"GLYPH-REJ group box=({gx0},{gy0},{gw},{gh}) models={accepted_models}")
                continue
            cand = _fill_holes(_close_crop(cand, 7), max_area=int(min(0.04 * gw * gh, 0.0015 * area_img)))
            cand = cv2.dilate(cand, np.ones((5, 5), np.uint8))
            cov = float(np.count_nonzero(cand)) / float(area_img)
            if cov > 0.30:
                continue
            frac = float(np.count_nonzero(cand)) / float(gw * gh)
            # Scene-edge bands are sparse inside their group box;
            # glyph logos fill a substantial part of theirs. An
            # icon + two-line text logo is sparse in its box by
            # construction, so a group with an accepted alpha
            # model and substantial evidence area passes at a
            # lower fill -- but only when the grown components
            # still look like letter strokes (low extent); grown
            # scene blobs (clouds, bushes) fill their boxes.
            _frac_relaxed = False
            if frac < 0.16 and accepted_main_models >= 2 and frac >= 0.10 \
                    and np.count_nonzero(cand) >= 0.008 * area_img:
                _exts = [c["area"] / float(c["w"] * c["h"])
                         for c in _components(cand) if c["area"] >= 200]
                _frac_relaxed = bool(_exts) and float(np.median(_exts)) <= 0.60
            if frac < 0.16 and not _frac_relaxed:
                continue
            # A centred glyph logo does not hug the image border;
            # scene-structure groups (roof lines, floor edges) do.
            # Tiled watermarks repeat to the edges, so the gates
            # stay loose and the model-level vetoes (big-hole,
            # exact-colour, scene-colour) carry the scene defence.
            border_px = int(np.count_nonzero(cand[:6, :]) + np.count_nonzero(cand[-6:, :])
                            + np.count_nonzero(cand[:, :6]) + np.count_nonzero(cand[:, -6:]))
            if border_px > 0.55 * max(1, int(np.count_nonzero(cand))):
                continue
            gcx, gcy = (gx0 + gw / 2.0) / w, (gy0 + gh / 2.0) / h
            if not (0.06 <= gcx <= 0.94 and 0.06 <= gcy <= 0.94):
                continue
            # A glyph-logo group centred in a frame corner is
            # scene dressing (a plant, furniture) far more often
            # than a centred logo; corner marks are the badge /
            # corner-text passes' job, with their own gates.
            if (gcx < 0.22 or gcx > 0.78) and (gcy < 0.25 or gcy > 0.75):
                continue
            conf = float(np.clip(0.60 + 0.30 * min(1.0, frac * 2.0), 0.0, 0.93))
            glyph_results.append((cand, Region(int(gx0), int(gy0), int(gw), int(gh), "logo", conf, fill_box=False), conf))
            global_glyph_models.extend((aa, WW.copy()) for aa, WW, _ in accepted_model_info)
            global_glyph_groups[0] += 1
        # Tiled extension: when two or more accepted groups share
        # one alpha model, the mark repeats across the frame.
        # Groups at the edges may have failed group-level gates
        # (fill fraction, architecture drops); recover their
        # letters directly with the confirmed global model.
        if global_glyph_groups[0] >= 3 and len(global_glyph_models) >= 3:
            _clusters_g: list[list[tuple[float, np.ndarray]]] = []
            _seen_cl: set[tuple] = set()
            for _a0, _W0 in global_glyph_models:
                _cl = [(aa, WW) for aa, WW in global_glyph_models if abs(aa - _a0) <= 0.10 and float(np.linalg.norm(WW - _W0)) <= 40.0]
                # Dedup by rounded model values: comparing lists of
                # (float, ndarray) tuples with `in` raises ValueError
                # on the array truth test and killed the whole pass.
                _key_cl = tuple(sorted(
                    (round(float(aa), 3), tuple(np.round(WW, 0).astype(int)))
                    for aa, WW in _cl))
                if len(_cl) >= 2 and _key_cl not in _seen_cl:
                    _seen_cl.add(_key_cl)
                    _clusters_g.append(_cl)
            _clusters_g.sort(key=len, reverse=True)
            _pass_g = np.zeros((h, w), dtype=bool)
            for _best_cluster in _clusters_g[:2]:
                _a_g = float(np.median([aa for aa, _ in _best_cluster]))
                _W_g = np.median(np.stack([WW for _, WW in _best_cluster]), axis=0).astype(np.float32)
                _alpha_g, _den_g = _alpha_estimate(sm, ctx["bg"], _W_g)
                _pred_g = ctx["bg"].astype(np.float32) + np.clip(_alpha_g, 0, 1)[..., None] * (_W_g[None, None, :] - ctx["bg"].astype(np.float32))
                _resid_g = np.max(np.abs(img_f - _pred_g), axis=2)
                _pass_g = _pass_g | ((_den_g > 400.0) & (_alpha_g >= _a_g - 0.18) & (_alpha_g <= _a_g + 0.20) & (_resid_g < 18.0))
            if _clusters_g:
                _ext_mask = np.zeros((h, w), dtype=np.uint8)
                # Components of the passing pixels themselves:
                # dev-components merge letters with scene texture
                # and dilute the pass fraction below the gate.
                for _c in _components(np.where(_pass_g & (dev > 8.0), 255, 0).astype(np.uint8)):
                    if _c["area"] < 40 or _c["h"] < 0.008 * h or _c["h"] > 0.25 * h or _c["w"] > 0.30 * w:
                        continue
                    _comp_g = _c["labels"][_c["y"] : _c["y"] + _c["h"], _c["x"] : _c["x"] + _c["w"]] == _c["label"]
                    _ext_mask[_c["y"] : _c["y"] + _c["h"], _c["x"] : _c["x"] + _c["w"]] = np.where(
                        _comp_g, 255, _ext_mask[_c["y"] : _c["y"] + _c["h"], _c["x"] : _c["x"] + _c["w"]]
                    )
                _ext_mask = cv2.dilate(_ext_mask, np.ones((5, 5), np.uint8))
                _ext_mask = _fill_small_holes(_ext_mask, max_frac=0.002)
                _existing_g = np.zeros((h, w), dtype=np.uint8)
                for _cand_g, _reg_g, _conf_g in glyph_results:
                    _existing_g = cv2.bitwise_or(_existing_g, _cand_g)
                _new_g = int(np.count_nonzero(cv2.bitwise_and(_ext_mask, cv2.bitwise_not(_existing_g))))
                if _new_g >= 0.002 * area_img:
                    _ex, _ey, _ew, _eh = cv2.boundingRect(_ext_mask)
                    glyph_results.append((_ext_mask, Region(int(_ex), int(_ey), int(_ew), int(_eh), "text", 0.75, fill_box=False), 0.75))
        size_counts: dict[tuple[int, int], int] = {}
        for _cand, reg, _conf in glyph_results:
            key = (round(reg.w / 8), round(reg.h / 8))
            size_counts[key] = size_counts.get(key, 0) + 1
        glyph_results = [
            g for g in glyph_results if size_counts.get((round(g[1].w / 8), round(g[1].h / 8)), 0) < 3
        ]

    if os.environ.get("WM_SDBG"):
        print(f"LARGE glyph done t={time.time() - _t_large0:.1f}s", flush=True)
    # ---- plausibility selection: one logo, one cluster ----
    # A large centred logo is a single cluster of parts. Scattered
    # accepted blobs across the frame are scene structure that
    # slipped the per-candidate gates; keeping them all inpaints
    # half the photo. Keep only the best-scoring cluster, and only
    # when its evidence score clears the bar.
    items: list[tuple[np.ndarray, Region, float]] = []
    for m_s, f_s, reg_s in solid_records:
        items.append((m_s, reg_s, float(f_s.get("score", 0.5))))
    _n_solid_items = len(items)
    for cand_g, reg_g, conf_g in glyph_results:
        items.append((cand_g, reg_g, float(conf_g) - 0.05))
    if not items:
        if not reduced:
            _standalone = _icon_wordmark_standalone(sm, ctx)
            if _standalone is not None:
                return _standalone[0], [_standalone[1]], _standalone[2]
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    gap_max = max(40, int(0.09 * min(h, w)))
    parent_c = list(range(len(items)))

    def find_c(a: int) -> int:
        while parent_c[a] != a:
            parent_c[a] = parent_c[parent_c[a]]
            a = parent_c[a]
        return a

    boxes_c = [(it[1].x, it[1].y, it[1].w, it[1].h) for it in items]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            xi, yi, wi, hi = boxes_c[i]
            xj, yj, wj, hj = boxes_c[j]
            gap_x = max(0, max(xi, xj) - min(xi + wi, xj + wj))
            gap_y = max(0, max(yi, yj) - min(yi + hi, yj + hj))
            if gap_x <= gap_max and gap_y <= gap_max:
                ri, rj = find_c(i), find_c(j)
                if ri != rj:
                    parent_c[ri] = rj
    clusters_c: dict[int, list[int]] = {}
    for i in range(len(items)):
        clusters_c.setdefault(find_c(i), []).append(i)

    def cluster_score(idxs: list[int]) -> float:
        best = max(items[i][2] for i in idxs)
        area = sum(int(np.count_nonzero(items[i][0])) for i in idxs)
        # A single small high-score scene solid (picture frame,
        # cloud: cov ~0.006, score ~0.99) must not outvote a
        # multi-part centred glyph logo whose parts score lower
        # individually. Weight total evidence area and how
        # centred the cluster union is.
        ux0 = min(boxes_c[i][0] for i in idxs)
        uy0 = min(boxes_c[i][1] for i in idxs)
        ux1 = max(boxes_c[i][0] + boxes_c[i][2] for i in idxs)
        uy1 = max(boxes_c[i][1] + boxes_c[i][3] for i in idxs)
        ccx = abs((ux0 + ux1) / 2.0 / w - 0.5)
        ccy = abs((uy0 + uy1) / 2.0 / h - 0.5)
        centred = max(0.0, 1.0 - 2.0 * max(ccx, ccy))
        # Glyph-model evidence (alpha-consistent letter parts)
        # outranks a lone solid blob of similar score: scene
        # solids fit alpha models, letter clusters rarely do.
        _glyph_bonus = 0.15 if any(i >= _n_solid_items for i in idxs) else 0.0
        return (best + 0.04 * min(3, len(idxs) - 1)
                + 0.30 * min(1.0, area / (0.04 * area_img))
                + 0.10 * centred + _glyph_bonus)

    best_idxs = max(clusters_c.values(), key=cluster_score)
    _sdbg(f"PLAUS items{[(it[1].kind,it[1].x,it[1].y,it[1].w,it[1].h,round(it[2],3)) for it in items]} best{best_idxs}")
    if max(items[i][2] for i in best_idxs) < 0.42:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    if len(best_idxs) == 1:
        # A lone small off-centre item is scene structure (clean
        # interior glyph FP at centre (0.16, 0.75), cov 0.007);
        # a centred logo's parts cluster or sit near centre.
        _r1 = items[best_idxs[0]][1]
        _cx1 = (_r1.x + _r1.w / 2.0) / w
        _cy1 = (_r1.y + _r1.h / 2.0) / h
        _cov1 = float(np.count_nonzero(items[best_idxs[0]][0])) / float(area_img)
        if _cov1 < 0.03 and not (0.25 <= _cx1 <= 0.75 and 0.25 <= _cy1 <= 0.75):
            return np.zeros((h, w), dtype=np.uint8), [], 0.0
    out_mask = np.zeros((h, w), dtype=np.uint8)
    out_regions = []
    best_conf = 0.0
    # Add cluster items best-first; a leaky low-score item must
    # not veto the whole cluster by pushing coverage over the
    # cap — drop it instead.
    _best_score_c = max(items[i][2] for i in best_idxs)
    for i in sorted(best_idxs, key=lambda i: items[i][2], reverse=True):
        m_i, reg_i, _sc_i = items[i]
        trial = cv2.bitwise_or(out_mask, m_i)
        if out_regions and float(np.count_nonzero(trial)) / float(area_img) > 0.45:
            continue
        if out_regions and _sc_i < _best_score_c:
            # A lower-score item mostly outside the accepted mask
            # is a competing scene hypothesis, not another part
            # of the same logo (parts overlap the dilated mask).
            _dil_c = cv2.dilate(out_mask, np.ones((31, 31), np.uint8))
            _ov_c = float(np.count_nonzero(
                cv2.bitwise_and(m_i, _dil_c))) / max(1.0, float(np.count_nonzero(m_i)))
            if _ov_c < 0.25:
                continue
        out_mask = trial
        out_regions.append(reg_i)
        best_conf = max(best_conf, reg_i.confidence)
    if float(np.count_nonzero(out_mask)) / float(area_img) > 0.45:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    # Alpha-model completion: accepted parts share (a, W) models;
    # logo parts the per-group grow missed (icon body over a
    # window, silhouette edge over near-W scene) still satisfy
    # the model against an inpainted background of the union.
    # Restricted to the union bbox + margin and near existing
    # mask, so scene elsewhere cannot join.
    _models_c: list[tuple[float, np.ndarray]] = []
    for _m_s, _f_s, _r_s in solid_records:
        if _r_s in out_regions and 0.05 <= _f_s.get("a", 0) <= 0.92:
            _models_c.append((float(_f_s["a"]), _f_s["W"].astype(np.float32)))
    try:
        _models_c.extend(global_glyph_models)
    except NameError:
        pass
    _dedup_c: list[tuple[float, np.ndarray]] = []
    for _a_c, _W_c in _models_c:
        if any(abs(_a_c - _a2) < 0.10
               and float(np.linalg.norm(_W_c - _W2)) < 40.0
               for _a2, _W2 in _dedup_c):
            continue
        _dedup_c.append((_a_c, _W_c))
    if _dedup_c and np.count_nonzero(out_mask) > 0.004 * area_img:
        _bx, _by, _bw, _bh = cv2.boundingRect(out_mask)
        # Wide horizontal reach: a glyph logo's icon half can sit
        # entirely outside the accepted group's box (b1 icon at
        # x221-400, accepted box from x398).
        _box_c = (int(_bx - 0.38 * _bw), int(_by - 0.25 * _bh),
                  int(_bx + 1.38 * _bw), int(_by + 1.25 * _bh))
        _bg_c = _inpaint_bg(
            sm, cv2.dilate(_fill_holes(out_mask), np.ones((21, 21), np.uint8)),
            dilate_px=1)
        _img_f = sm.astype(np.float32)
        _near_c = cv2.dilate(out_mask, np.ones((101, 101), np.uint8)) > 0
        _zone_c = np.zeros((h, w), bool)
        _zx0, _zy0, _zx1, _zy1 = _crop_box(_box_c, h, w)
        _zone_c[_zy0:_zy1, _zx0:_zx1] = True
        _add_c = np.zeros((h, w), bool)
        _dev_c = _dev_map_crop(_img_f, _bg_c, _box_c)
        for _a_c, _W_c in _dedup_c[:6]:
            _al_c, _den_c = _alpha_estimate_crop(sm, _bg_c, _W_c, _box_c)
            _res_c = _resid_map_crop(_img_f, _bg_c, _al_c, _W_c, _box_c)
            _add_c |= (_zone_c & _near_c & (_den_c > 250.0)
                       & (_al_c >= _a_c - 0.18) & (_al_c <= _a_c + 0.22)
                       & (_res_c < 16.0) & (_dev_c > 3.0))
        _trial_c = cv2.bitwise_or(
            out_mask, np.where(_add_c, 255, 0).astype(np.uint8))
        # Glyph (letter) clusters: a 25px close + 2%-of-frame hole
        # fill turns letter strokes into a solid blob over the
        # scene between letters (b1 precision 0.31). Silhouette
        # clusters keep the wide fill their interior needs.
        _glyph_only_c = not any(
            _r_s in out_regions for _m_s, _f_s, _r_s in solid_records)
        if _glyph_only_c:
            _trial_c = _fill_holes(_close_crop(_trial_c, 11),
                                   max_area=int(0.002 * area_img))
            _trial_c = cv2.dilate(_trial_c, np.ones((3, 3), np.uint8))
        else:
            _trial_c = _fill_holes(_close_crop(_trial_c, 25),
                                   max_area=int(0.02 * area_img))
            _trial_c = cv2.dilate(_trial_c, np.ones((7, 7), np.uint8))
        _n0_c = int(np.count_nonzero(out_mask))
        _n1_c = int(np.count_nonzero(_trial_c))
        _sdbg(f"COMPLETION n0={_n0_c} n1={_n1_c} models="
              f"{[(round(a,2), np.round(W,0).tolist()) for a,W in _dedup_c[:6]]}")
        if _n0_c < _n1_c <= 2.4 * _n0_c and _n1_c <= 0.45 * area_img:
            out_mask = _trial_c
        else:
            # Over-grown completion must not veto the plain
            # close/fill/dilate margin the mask already earned.
            if _glyph_only_c:
                _trial_c = cv2.dilate(
                    _fill_holes(_close_crop(out_mask, 11),
                                max_area=int(0.002 * area_img)),
                    np.ones((3, 3), np.uint8))
            else:
                _trial_c = cv2.dilate(
                    _fill_holes(_close_crop(out_mask, 25),
                                max_area=int(0.02 * area_img)),
                    np.ones((7, 7), np.uint8))
            if int(np.count_nonzero(_trial_c)) <= 1.6 * _n0_c:
                out_mask = _trial_c
    # Icon completion: icon+wordmark are one logo. When a glyph
    # wordmark was accepted, its alpha models also describe the
    # icon half, which seed groups often miss entirely (solid
    # interior has no deviation from the median background).
    # Search the neighbourhood of the accepted mask for a house
    # icon silhouette whose boundary steps match the models.
    try:
        _glyph_models_i = list(global_glyph_models)
    except NameError:
        _glyph_models_i = []
    _has_solid_i = any(_r_s in out_regions
                       for _m_s, _f_s, _r_s in solid_records)
    if (_glyph_models_i and not _has_solid_i
            and 0.004 * area_img < np.count_nonzero(out_mask) <= 0.30 * area_img):
        _Ws_i = []
        for _a_i, _W_i in _glyph_models_i:
            if not any(float(np.linalg.norm(_W_i - _W2)) < 40.0
                       for _W2 in _Ws_i):
                _Ws_i.append(_W_i.astype(np.float32))
        _bmodels_i = _boundary_model_candidates(sm, out_mask)
        _Ws_b = [W for _c, _a, W in _bmodels_i]
        _Ws_all = []
        for _W_i2 in _Ws_i[:2] + _Ws_b + _Ws_i[2:]:
            if not any(float(np.linalg.norm(_W_i2 - _W2)) < 22.0
                       for _W2 in _Ws_all):
                _Ws_all.append(_W_i2)
        _Ws_i = _Ws_all[:6] + [np.full(3, 255.0, np.float32)]
        _sdbg(f"ICON models={[(c, round(a,2), np.round(W,0).tolist()) for c,a,W in _bmodels_i]}")
        _bx, _by, _bw, _bh = cv2.boundingRect(out_mask)
        _reach = 0.42 * min(h, w)
        _sizes_i = [f * min(h, w) for f in
                    (0.12, 0.15, 0.18, 0.21, 0.24, 0.28, 0.32, 0.36)]
        # The boundary score peak is narrow in x/size (a 6px
        # offset collapses it), so coarse candidates are refined
        # individually at step 2 before judging.
        _cands_i = _icon_shape_search(
            sm, _Ws_i,
            (_bx - _reach, _by - _reach, _bx + _bw + _reach,
             _by + _bh + _reach), _sizes_i, topk=24)
        _hit_i = None
        for _cand_i in _cands_i or []:
            _fine_i = _icon_shape_search(
                sm, _Ws_i,
                (_cand_i[1] - 9, _cand_i[2] - 13,
                 _cand_i[1] + 9, _cand_i[2] + 13),
                [_cand_i[3] + d for d in (-14, -9, -5, 0, 5, 9, 14)],
                shapes=(_cand_i[4],), step_xy=(2.0, 2.0))
            if _fine_i is not None and (
                    _hit_i is None or _fine_i[0] > _hit_i[0]):
                _hit_i = _fine_i
        _sdbg(f"ICON-SEARCH cands={len(_cands_i or [])} hit={_hit_i}")
        if _hit_i is not None and _hit_i[0] >= 0.58 and _hit_i[5] <= 0.92:
            _sc_i, _cx_i, _cy_i, _sz_i, _sh_i, _a_i, _gf_i = _hit_i
            _icon_m = _icon_poly_mask(_sh_i, _cx_i, _cy_i, _sz_i, h, w)
            _icon_area = int(np.count_nonzero(_icon_m))
            _overlap = int(np.count_nonzero(
                cv2.bitwise_and(_icon_m, out_mask)))
            _sdbg(f"ICON hit score={_sc_i:.3f} c=({_cx_i:.0f},{_cy_i:.0f}) "
                  f"size={_sz_i:.0f} shape={_sh_i} a={_a_i:.2f} "
                  f"overlap={_overlap}/{_icon_area}")
            if (_sc_i >= 0.58 and _a_i <= 0.92 and _icon_area > 0
                    and _overlap <= (0.65 if _sc_i >= 0.75 else 0.20) * _icon_area
                    and _icon_area <= 1.6 * max(1, int(np.count_nonzero(out_mask)))):
                _icon_d = cv2.dilate(_icon_m, np.ones((3, 3), np.uint8))
                # Wordmark rebuild: the glyph mask is often a blob
                # over scene between letters; rebuilding the
                # wordmark beside the icon with boundary-derived
                # models is tighter. Replace only when the rebuild
                # is clearly smaller with strong seed evidence.
                _models_r = [(a, W) for a, W in _glyph_models_i[:2]]
                _models_r += [(a, W) for _c, a, W in _bmodels_i[:2]
                              if not any(float(np.linalg.norm(W - W2)) < 22.0
                                         for _a2, W2 in _models_r)]
                _ibox = (int(_cx_i - _sz_i / 2), int(_cy_i - _sz_i / 2),
                         int(_sz_i), int(_sz_i))
                _best_r = None
                _ys_o, _xs_o = np.nonzero(out_mask)
                _dx_o = float(np.median(_xs_o)) - _cx_i
                _dy_o = float(np.median(_ys_o)) - _cy_i
                _side_main = ("right" if _dx_o >= 0 else "left") \
                    if abs(_dx_o) >= abs(_dy_o) else \
                    ("below" if _dy_o >= 0 else "above")
                for _side in (_side_main,):
                    _cand_r, _ev_r = _wordmark_rebuild(
                        sm, ctx, _ibox, _side, _models_r)
                    _sdbg(f"WORDMARK {_side} ev={_ev_r} "
                          f"area={0 if _cand_r is None else int(np.count_nonzero(_cand_r))}")
                    if _cand_r is not None and (
                            _best_r is None or _ev_r > _best_r[1]):
                        _best_r = (_cand_r, _ev_r)
                # Replacement must cover most of the existing mask:
                # a scene rebuild beside a true glyph mask once
                # discarded it wholesale (f1 rec 0, Track L).
                _replaced = False
                if _best_r is not None:
                    _rebuild_m = cv2.bitwise_or(_icon_d, _best_r[0])
                    _existing_m = cv2.bitwise_or(out_mask, _icon_d)
                    _ov_r = int(np.count_nonzero(cv2.bitwise_and(
                        _best_r[0], out_mask)))
                    _near_r = cv2.dilate(
                        _best_r[0], np.ones((9, 9), np.uint8))
                    _rebuild_m = cv2.bitwise_or(
                        _rebuild_m,
                        cv2.bitwise_and(out_mask, _near_r))
                    if (np.count_nonzero(_rebuild_m)
                            < 0.92 * np.count_nonzero(_existing_m)
                            and _best_r[1] >= 0.35 * _icon_area
                            and _ov_r >= 0.35 * max(
                                1, int(np.count_nonzero(_best_r[0])))
                            and _ov_r >= 0.45 * max(
                                1, int(np.count_nonzero(out_mask)))):
                        out_mask = _rebuild_m
                        _replaced = True
                if not _replaced:
                    out_mask = cv2.bitwise_or(out_mask, _icon_d)
                out_regions.append(Region(
                    int(_cx_i - _sz_i / 2), int(_cy_i - _sz_i / 2),
                    int(_sz_i), int(_sz_i), "logo",
                    float(np.clip(0.55 + 0.4 * _sc_i, 0, 0.95)),
                    fill_box=False))
                best_conf = max(best_conf, 0.8)
    return out_mask, out_regions, best_conf



def _detect_alpha_text(bgr: np.ndarray, ctx: dict) -> tuple[np.ndarray, list[Region], float]:
    """Horizontal text rows via alpha-deviation direction (Track L).

    Small corner text and dark-on-dark text flood the stroke
    thresholds with scene, but their letters deviate from the
    median background toward ONE colour (white or black) in every
    channel. Letter-sized components of that direction map forming
    a baseline row are the mark; the mask is the row band's alpha
    evidence closed horizontally (letters over the darkest scene
    deviate too little to seed, but sit inside the band).
    Measured: e2 rec 0.997, g2 rec 0.902, clean controls FP 0.
    """
    h, w = bgr.shape[:2]
    dev, dv = ctx["dev"], ctx["dev_vec"]
    out = np.zeros((h, w), np.uint8)
    regions: list[Region] = []
    for sign in (1, -1):
        toward = np.min(dv * sign, axis=2)
        binary = np.where((dev > 7) & (toward > 2), 255, 0).astype(np.uint8)
        binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        all_comps = _components(binary)
        comps = []
        for c in all_comps:
            if not (0.016 * h <= c["h"] <= 0.085 * h
                    and 0.2 <= c["w"] / max(1, c["h"]) <= 1.6):
                continue
            fill = c["area"] / float(c["w"] * c["h"])
            if not (0.22 <= fill <= 0.97 and c["area"] >= 60):
                continue
            comps.append(c)
        comps.sort(key=lambda c: c["y"] + c["h"] / 2.0)
        rows: list[list[dict]] = []
        for c in comps:
            cy = c["y"] + c["h"] / 2.0
            for r in rows:
                mh = float(np.median([q["h"] for q in r]))
                my = float(np.median([q["y"] + q["h"] / 2.0 for q in r]))
                if abs(c["h"] - mh) <= 0.4 * mh and abs(cy - my) <= 0.45 * mh:
                    r.append(c)
                    break
            else:
                rows.append([c])
        for r in rows:
            if len(r) < 5:
                continue
            r = sorted(r, key=lambda c: c["x"])
            hs = np.array([c["h"] for c in r], float)
            if hs.std() / max(1.0, hs.mean()) > 0.4:
                continue
            bottoms = np.array([c["y"] + c["h"] for c in r], float)
            if bottoms.std() > 0.3 * hs.mean():
                continue
            x0 = min(c["x"] for c in r)
            x1 = max(c["x"] + c["w"] for c in r)
            y0 = min(c["y"] for c in r)
            y1 = max(c["y"] + c["h"] for c in r)
            if not (0.16 * w <= x1 - x0 <= 0.88 * w):
                continue
            # Band extension: merged letter/scene components
            # intersecting the band widen the row (g2 right half).
            for _ in range(3):
                grown = False
                for c in all_comps:
                    if c["area"] < 80 or c["h"] > 1.6 * (y1 - y0):
                        continue
                    if (c["y"] < y1 and c["y"] + c["h"] > y0
                            and c["x"] < x1 + 40 and c["x"] + c["w"] > x0 - 40):
                        nx0, nx1 = min(x0, c["x"]), max(x1, c["x"] + c["w"])
                        if nx1 - nx0 > 0.9 * w:
                            continue
                        if nx0 < x0 or nx1 > x1:
                            x0, x1 = nx0, nx1
                            grown = True
                if not grown:
                    break
            if sum(c["area"] for c in r) < 0.10 * (x1 - x0) * (y1 - y0):
                continue
            band = np.zeros((h, w), np.uint8)
            band[max(0, y0 - 2) : y1 + 2, x0:x1] = 255
            ev = cv2.bitwise_and(binary, band)
            ev = cv2.morphologyEx(ev, cv2.MORPH_CLOSE, np.ones((5, 21), np.uint8))
            ev = _fill_holes(ev, max_area=int(0.3 * (x1 - x0) * (y1 - y0)))
            ev = cv2.bitwise_and(ev, cv2.dilate(band, np.ones((5, 5), np.uint8)))
            out = cv2.bitwise_or(out, ev)
            regions.append(Region(int(x0), int(y0), int(x1 - x0), int(y1 - y0),
                                  "text", 0.85, fill_box=False))
    if not regions:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    return cv2.dilate(out, np.ones((3, 3), np.uint8)), regions, 0.85


def _detect_flat_graphic(bgr: np.ndarray) -> tuple[np.ndarray, list[Region], float]:
    """Flat-colour graphic overlays (portal logos, badges, tiled text).

    Many portal marks are rendered as exact flat colours (or a few
    near-identical blend shades over flat scene zones), so their
    pixels form large exact-colour components arranged as a logo
    silhouette plus a letter row, repeated letter rows, or a
    saturated corner plate with enclosed lettering. Scene texture
    fragments are far smaller and never align on a common baseline
    at a common height, which is what the gates below require.
    """
    h, w = bgr.shape[:2]
    area_img = h * w
    # Exact colours only: 6-bit quantization merged scene flats
    # into letter-row FPs on every clean control (Track L test).
    code = (
        (bgr[:, :, 0].astype(np.int32) << 16)
        | (bgr[:, :, 1].astype(np.int32) << 8)
        | bgr[:, :, 2].astype(np.int32)
    )
    vals, counts = np.unique(code, return_counts=True)
    cand = [
        (int(c), int(v))
        for v, c in zip(vals, counts)
        if max(100, 0.00015 * area_img) <= c <= 0.09 * area_img
    ]
    cand.sort(reverse=True)
    comps: list[dict] = []
    for _cnt, v in cand[:40]:
        col = np.array([(v >> 16) & 255, (v >> 8) & 255, v & 255], dtype=np.int32)
        num, lab, stats, _cen = cv2.connectedComponentsWithStats(
            (code == v).astype(np.uint8), 8
        )
        for i, s in enumerate(stats[1:], 1):
            x, y, bw, bh, a = (int(t) for t in s)
            if a < 35 or bw < 4 or bh < 6 or bw > 0.78 * w or bh > 0.78 * h:
                continue
            comps.append(
                {
                    "x": x, "y": y, "w": bw, "h": bh, "area": a,
                    "fill": a / float(bw * bh), "col": col,
                    "crop": lab[y : y + bh, x : x + bw] == i,
                }
            )
    if not comps:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    letters = [
        c for c in comps
        if 0.020 * h <= c["h"] <= 0.16 * h
        and 0.20 <= c["w"] / c["h"] <= 1.7
        and 0.30 <= c["fill"] <= 0.90
        and c["area"] >= max(35, 0.00010 * area_img)
        and c["w"] >= 0.010 * w
    ]
    selected: list[dict] = []
    regions: list[Region] = []

    def _add_group(group: list[dict], kind: str) -> None:
        if not group:
            return
        selected.extend(group)
        x0 = min(c["x"] for c in group)
        y0 = min(c["y"] for c in group)
        x1 = max(c["x"] + c["w"] for c in group)
        y1 = max(c["y"] + c["h"] for c in group)
        regions.append(
            Region(int(x0), int(y0), int(x1 - x0), int(y1 - y0), kind, 0.9,
                   fill_box=False)
        )

    # Letter rows on a common baseline at a common height.
    rows: list[list[dict]] = []
    for c in sorted(letters, key=lambda c: (c["y"], c["x"])):
        for r in rows:
            mh = float(np.median([q["h"] for q in r]))
            my = float(np.median([q["y"] + q["h"] / 2.0 for q in r]))
            if abs(c["h"] - mh) <= 0.28 * mh and abs(
                (c["y"] + c["h"] / 2.0) - my
            ) <= 0.42 * mh:
                r.append(c)
                break
        else:
            rows.append([c])
    for r in rows:
        if len(r) < 4:
            continue
        keep: list[dict] = []
        for c in sorted(r, key=lambda c: -c["area"]):
            if any(
                abs(c["x"] - k["x"]) < 0.4 * min(c["w"], k["w"])
                and abs(c["y"] - k["y"]) < 0.4 * min(c["h"], k["h"])
                for k in keep
            ):
                continue
            keep.append(c)
        if len(keep) < 4:
            continue
        hs = np.array([c["h"] for c in keep], dtype=float)
        ys = np.array([c["y"] for c in keep], dtype=float)
        # Mixed-case wordmarks: capitals/ascenders are taller and
        # start higher, but bottoms share one baseline.
        bottoms = ys + hs
        if hs.max() > 1.50 * hs.min() or (
            ys.max() - ys.min() > max(3.0, 0.14 * float(np.median(hs)))
            and bottoms.max() - bottoms.min() > max(3.0, 0.22 * float(np.median(hs)))
        ):
            continue
        ks = sorted(keep, key=lambda c: c["x"])
        gaps = [
            ks[i + 1]["x"] - (ks[i]["x"] + ks[i]["w"])
            for i in range(len(ks) - 1)
        ]
        if gaps and (
            max(gaps) > 2.6 * float(np.median(hs))
            or float(np.median(gaps)) > 0.85 * float(np.median(hs))
        ):
            continue
        x0 = min(c["x"] for c in keep)
        x1 = max(c["x"] + c["w"] for c in keep)
        y0 = min(c["y"] for c in keep)
        y1 = max(c["y"] + c["h"] for c in keep)
        width = x1 - x0
        centre_cross = x0 < 0.5 * w < x1
        edge_band = y0 < 0.20 * h or y1 > 0.80 * h
        # A short row on a flat panel is ordinary signage; watermark
        # lettering spans the frame centre, an edge band, or most
        # of the width (tiled repeats).
        # A short saturated letter row in an edge band is a corner
        # logo's wordmark (width ~0.28w); signage defence is the
        # common-baseline/height/gap gates above.
        if (width >= 0.30 * w and (centre_cross or edge_band)) or width >= 0.55 * w \
                or (edge_band and width >= 0.16 * w and len(keep) >= 5):
            _add_group(keep, "text")
            # Companion graphic of the same colour beside the row
            # (disc/icon + wordmark): include it so the icon is
            # masked too.
            _row_col = np.median([c["col"] for c in keep], axis=0)
            for c in comps:
                if c in keep:
                    continue
                if int(np.max(np.abs(c["col"] - _row_col))) > 12:
                    continue
                if c["area"] < 0.0008 * area_img or c["area"] > 0.03 * area_img:
                    continue
                _gap_x = max(0, max(c["x"], x0) - min(c["x"] + c["w"], x1))
                _gap_y = max(0, max(c["y"], y0) - min(c["y"] + c["h"], y1))
                if _gap_x <= 0.06 * w and _gap_y <= 0.06 * h:
                    _add_group([c], "logo")

    # Word-block rows: JPEG/merged lettering forms word-sized
    # blocks (w/h up to ~5) that the letter filter rejects (h3
    # badge wordmark). Two stacked block rows in a corner are a
    # badge plate: expand to the plate box (logo above the rows).
    _plate_boxes: list[tuple[int, int, int, int]] = []
    _blocks = [
        c for c in comps
        if 0.020 * h <= c["h"] <= 0.09 * h
        and 1.2 < c["w"] / max(1, c["h"]) <= 6.0
        and c["area"] >= 250 and c["fill"] >= 0.35
    ]
    _brows: list[list[dict]] = []
    for c in sorted(_blocks, key=lambda c: (c["y"], c["x"])):
        for r in _brows:
            mh = float(np.median([q["h"] for q in r]))
            my = float(np.median([q["y"] + q["h"] / 2.0 for q in r]))
            if abs(c["h"] - mh) <= 0.3 * mh and abs(c["y"] + c["h"] / 2.0 - my) <= 0.4 * mh:
                r.append(c)
                break
        else:
            _brows.append([c])
    _word_rows = []
    for r in _brows:
        if len(r) < 2:
            continue
        ks = sorted(r, key=lambda c: c["x"])
        # dedupe overlapping blocks (same word, two colour bins)
        keep_b: list[dict] = []
        for c in sorted(ks, key=lambda c: -c["area"]):
            if any(abs(c["x"] - k["x"]) < 0.4 * min(c["w"], k["w"])
                   and abs(c["y"] - k["y"]) < 0.4 * min(c["h"], k["h"]) for k in keep_b):
                continue
            keep_b.append(c)
        if len(keep_b) < 2:
            continue
        ks = sorted(keep_b, key=lambda c: c["x"])
        x0 = min(c["x"] for c in ks)
        x1 = max(c["x"] + c["w"] for c in ks)
        y0 = min(c["y"] for c in ks)
        y1 = max(c["y"] + c["h"] for c in ks)
        if x1 - x0 < 0.28 * w:
            continue
        if not (y0 < 0.20 * h or y1 > 0.80 * h):
            continue
        _cols = np.array([c["col"] for c in ks], float)
        if float(np.max(np.std(_cols, axis=0))) > 22.0:
            continue
        _word_rows.append((x0, y0, x1, y1, ks))
    for (x0, y0, x1, y1, ks) in _word_rows:
        _add_group(ks, "text")
    # Stacked corner rows -> badge plate box.
    for i in range(len(_word_rows)):
        for j in range(len(_word_rows)):
            if i == j:
                continue
            ax0, ay0, ax1, ay1, _ = _word_rows[i]
            bx0, by0, bx1, by1, _ = _word_rows[j]
            if by0 < ay1 or by0 - ay1 > 2.0 * (ay1 - ay0):
                continue
            _ov = min(ax1, bx1) - max(ax0, bx0)
            if _ov < 0.5 * min(ax1 - ax0, bx1 - bx0):
                continue
            px0, px1 = min(ax0, bx0), max(ax1, bx1)
            if not (px0 >= 0.5 * w or px1 <= 0.5 * w):
                continue
            _rh = float(np.median([ay1 - ay0, by1 - by0]))
            py0 = int(max(0, ay0 - 2.4 * _rh))
            py1 = int(min(h, by1 + 0.35 * _rh))
            px0 = int(max(0, px0 - 12))
            px1 = int(min(w, px1 + 12))
            # Surround must look like a plate (saturated/dark body),
            # not scene behind corner text.
            _ring = np.zeros((h, w), bool)
            _ring[max(0, py0 - 8) : min(h, py1 + 8), max(0, px0 - 8) : min(w, px1 + 8)] = True
            _ring[py0:py1, px0:px1] = False
            _inner = np.zeros((h, w), bool)
            _inner[py0:py1, px0:px1] = True
            for _x0, _y0, _x1, _y1, _ks in _word_rows:
                _inner[_y0:_y1, _x0:_x1] = False
            _hsv_p = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
            _sat_in = float(np.median(_hsv_p[:, :, 1][_inner])) if np.count_nonzero(_inner) > 200 else 0.0
            _val_in = float(np.median(_hsv_p[:, :, 2][_inner])) if np.count_nonzero(_inner) > 200 else 255.0
            if _sat_in < 45.0 and _val_in > 90.0:
                continue
            if (px0, py0, px1, py1) not in _plate_boxes:
                _plate_boxes.append((px0, py0, px1, py1))
                regions.append(Region(px0, py0, px1 - px0, py1 - py0,
                                      "logo", 0.9, fill_box=True))

    # Logo silhouette plus letter row in one near-colour group
    # (blend shades of one mark over different flat scene zones).
    colour_groups: list[list[dict]] = []
    for c in comps:
        for g in colour_groups:
            if int(np.max(np.abs(g[0]["col"] - c["col"]))) <= 10:
                g.append(c)
                break
        else:
            colour_groups.append([c])
    letter_ids = {id(c) for c in letters}
    for g in colour_groups:
        large = [
            c for c in g
            if c["area"] >= 0.004 * area_img
            and c["w"] >= 0.07 * w
            and 0.07 * h <= c["h"] <= 0.34 * h
            and c["w"] <= 0.48 * w
            and 0.55 <= c["w"] / c["h"] <= 2.4
            and c["fill"] <= 0.93
            and 0.18 * w <= c["x"] + c["w"] / 2.0 <= 0.82 * w
            and 0.15 * h <= c["y"] + c["h"] / 2.0 <= 0.85 * h
        ]
        small = [c for c in g if id(c) in letter_ids]
        if not large or len(small) < 2:
            continue
        big = max(large, key=lambda c: c["area"])
        near = [
            c for c in small
            if abs((c["y"] + c["h"] / 2.0) - (big["y"] + big["h"] / 2.0)) < 0.38 * h
            and abs((c["x"] + c["w"] / 2.0) - (big["x"] + big["w"] / 2.0)) < 0.30 * w
        ]
        if len(near) < 2:
            continue
        group = [big] + near
        x0 = min(c["x"] for c in group) - 10
        x1 = max(c["x"] + c["w"] for c in group) + 10
        y0 = min(c["y"] for c in group) - 10
        y1 = max(c["y"] + c["h"] for c in group) + 10
        for c in g:
            if (
                c not in group
                and c["area"] >= 60
                and x0 <= c["x"] + c["w"] / 2.0 <= x1
                and y0 <= c["y"] + c["h"] / 2.0 <= y1
            ):
                group.append(c)
        _add_group(group, "logo")

    # Saturated corner plate/badge with enclosed lettering.
    for c in comps:
        if not (0.006 * area_img <= c["area"] <= 0.09 * area_img):
            continue
        if c["fill"] < 0.55:
            continue
        cx, cy = c["x"] + c["w"] / 2.0, c["y"] + c["h"] / 2.0
        if not ((cx < 0.30 * w or cx > 0.70 * w) and (cy < 0.32 * h or cy > 0.68 * h)):
            continue
        sat = float(
            cv2.cvtColor(np.uint8([[c["col"]]]), cv2.COLOR_BGR2HSV)[0, 0, 1]
        )
        if sat < 70:
            continue
        enclosed = [
            q for q in letters
            if q is not c
            and c["x"] <= q["x"]
            and q["x"] + q["w"] <= c["x"] + c["w"]
            and c["y"] <= q["y"]
            and q["y"] + q["h"] <= c["y"] + c["h"]
        ]
        # A saturated corner disc with no lettering inside is a
        # scene object (sun), not a badge plate.
        if len(enclosed) < 2:
            continue
        group = [c] + enclosed
        for q in comps:
            if (
                q not in group
                and int(np.max(np.abs(q["col"] - c["col"]))) <= 12
                and not (
                    q["x"] + q["w"] < c["x"] - 5
                    or q["x"] > c["x"] + c["w"] + 5
                    or q["y"] + q["h"] < c["y"] - 5
                    or q["y"] > c["y"] + c["h"] + 5
                )
            ):
                group.append(q)
        _add_group(group, "logo")

    if not selected and not _plate_boxes:
        return np.zeros((h, w), dtype=np.uint8), [], 0.0
    mask = np.zeros((h, w), dtype=np.uint8)
    for _px0, _py0, _px1, _py1 in _plate_boxes:
        mask[_py0:_py1, _px0:_px1] = 255
    seen: set[int] = set()
    for c in selected:
        if id(c) in seen:
            continue
        seen.add(id(c))
        roi = mask[c["y"] : c["y"] + c["h"], c["x"] : c["x"] + c["w"]]
        roi[c["crop"]] = 255
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    return mask, regions, 0.9


def _detect_corner_badges_hard(bgr: np.ndarray, ctx: dict) -> tuple[np.ndarray, list[Region], float]:
    """Blended corner badge plates: alpha plate + glyphs inside."""
    h, w = bgr.shape[:2]
    area_img = h * w
    sm = ctx["sm"]
    dev = ctx["dev"]
    edges = ctx["edges"]
    zones = [
        (0, 0, int(0.40 * w), int(0.32 * h)),
        (int(0.60 * w), 0, w, int(0.32 * h)),
        (0, int(0.68 * h), int(0.40 * w), h),
        (int(0.60 * w), int(0.68 * h), w, h),
    ]
    out_mask = np.zeros((h, w), dtype=np.uint8)
    out_regions: list[Region] = []
    best_conf = 0.0
    edge_dil = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    for zx0, zy0, zx1, zy1 in zones:
        contours, _ = cv2.findContours(edge_dil[zy0:zy1, zx0:zx1], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            x += zx0
            y += zy0
            area = bw * bh
            if area < area_img * 0.002 or area > area_img * 0.17:
                continue
            aspect = bw / max(1, bh)
            if aspect < 0.25 or aspect > 5.0:
                continue
            corner_dist = min(np.hypot(x, y), np.hypot(w - (x + bw), y), np.hypot(x, h - (y + bh)), np.hypot(w - (x + bw), h - (y + bh)))
            if corner_dist > 0.14 * min(h, w):
                continue
            interior = np.zeros((h, w), dtype=np.uint8)
            cv2.drawContours(interior, [contour + np.array([zx0, zy0])], -1, 255, thickness=cv2.FILLED)
            interior = _fill_holes(interior)
            # Box-fill only for thin plate outlines whose filled
            # interior is a small part of the box; a disc badge
            # merged with a roof line has a sparse interior that
            # IS the badge shape, and box-filling it destroys the
            # alpha evidence.
            if np.count_nonzero(interior) < area * 0.15:
                interior[y : y + bh, x : x + bw] = 255
            sides = _box_boundary_sides(bgr, x, y, bw, bh)
            # glyph evidence inside the plate
            glyphs = 0
            glyph_area = 0
            inner_dev = np.where((dev > 12.0) & (interior > 0), 255, 0).astype(np.uint8)
            for c in _components(inner_dev):
                if c["area"] < 18:
                    continue
                if c["h"] < 0.12 * bh or c["h"] > 0.75 * bh or c["w"] > 0.70 * bw:
                    continue
                if c["w"] / max(1, c["h"]) > 4.0:
                    continue
                glyphs += 1
                glyph_area += c["area"]
            glyph_frac = glyph_area / float(max(1, area))
            glyph_evidence = glyphs >= 3 and 0.02 <= glyph_frac <= 0.45
            # alpha evidence: plate is a blend of the scene behind it
            bg_est = _inpaint_bg(sm, interior, dilate_px=9)
            fit = _fit_alpha_model(sm, bg_est, interior)
            alpha_evidence = False
            if fit is not None and 0.12 <= fit["a"] <= 0.92 and fit["b_std"] > 6.0:
                dev_rms = float(np.sqrt(np.mean((sm[interior > 0].astype(np.float32) - bg_est[interior > 0].astype(np.float32)) ** 2)))
                alpha_evidence = fit["resid"] <= max(11.0, 0.5 * dev_rms)
            # Opaque graphic badge (solid disc/plate, no straight
            # box sides): alpha ~1 against the inpainted scene,
            # saturated interior, and a sharp graphic boundary.
            # Soft scene discs (sun glow) fail the boundary
            # gradient; unsaturated scene shapes fail saturation.
            opaque_badge = False
            if fit is not None and fit["a"] > 0.86 and fit["resid"] <= 14.0:
                _gray_b = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                _grad_b = cv2.magnitude(
                    cv2.Sobel(_gray_b, cv2.CV_32F, 1, 0, ksize=3),
                    cv2.Sobel(_gray_b, cv2.CV_32F, 0, 1, ksize=3))
                _band_b = cv2.bitwise_and(
                    cv2.dilate(interior, np.ones((7, 7), np.uint8)),
                    cv2.bitwise_not(cv2.erode(interior, np.ones((7, 7), np.uint8))))
                _hsv_b = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
                _sat_b = float(np.mean(_hsv_b[:, :, 1][interior > 0])) \
                    if np.count_nonzero(interior) else 0.0
                if np.count_nonzero(_band_b) >= 50 \
                        and float(np.mean(_grad_b[_band_b > 0])) >= 30.0 \
                        and _sat_b >= 60.0:
                    opaque_badge = True
            # Strong alpha evidence stands alone: _box_boundary_sides
            # returns 0 for true blended plates merged with scene
            # edges (blended badge a=0.52 resid=6.1, solid badge
            # a=0.76 resid=6.1), while the clean window-row FP
            # only passed via the opaque path (a=0.99) touching
            # the image border.
            strong_alpha = bool(
                fit is not None and 0.15 <= fit["a"] <= 0.85
                and fit["resid"] <= 8.0 and fit["b_std"] > 15.0
                and corner_dist <= 0.08 * min(h, w))
            if opaque_badge and (x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2):
                opaque_badge = False
            # An opaque saturated disc with no glyphs inside is a sun /
            # ball / scene object, not a badge: the opaque path only
            # counts when the plate carries marks (glyphs) or alpha
            # evidence. (Synthetic-scene sun passed opaque-only at
            # conf 0.60 and poisoned every clean/corner/banner mask.)
            opaque_marked = opaque_badge and glyphs >= 2
            if sides < 2 and not opaque_marked and not strong_alpha:
                continue
            if not (glyph_evidence or alpha_evidence or opaque_marked
                    or strong_alpha):
                continue
            plate = interior
            if fit is not None and 0.12 <= fit["a"] <= 0.92 \
                    and np.all(np.abs(fit["W"]) <= 280):
                # The edge contour often merges the plate with a
                # scene corner (building edge above the badge);
                # keep only pixels the plate alpha model explains,
                # closed and hole-filled (letters inside join).
                _alpha_c, _den_c = _alpha_estimate(sm, bg_est, fit["W"])
                _pred_c = bg_est.astype(np.float32) + np.clip(_alpha_c, 0, 1)[..., None] * (fit["W"].astype(np.float32) - bg_est.astype(np.float32))
                _resid_c = np.max(np.abs(sm.astype(np.float32) - _pred_c), axis=2)
                _core_c = np.where(
                    (interior > 0) & (_den_c > 250.0)
                    & (_alpha_c >= fit["a"] - 0.20)
                    & (_alpha_c <= fit["a"] + 0.30)
                    & (_resid_c < 15.0), 255, 0).astype(np.uint8)
                _ref_c = _fill_holes(_close_crop(_core_c, 15))
                _ref_c = cv2.bitwise_and(_ref_c, cv2.dilate(interior, np.ones((9, 9), np.uint8)))
                _n_ref = int(np.count_nonzero(_ref_c))
                _n_int = int(np.count_nonzero(interior))
                if 0.30 * _n_int <= _n_ref <= 1.05 * _n_int and _n_ref >= 0.0015 * area_img:
                    plate = _ref_c
                    _ys_c, _xs_c = np.nonzero(plate)
                    x, y = int(_xs_c.min()), int(_ys_c.min())
                    bw, bh = int(_xs_c.max() - x + 1), int(_ys_c.max() - y + 1)
            # A refined plate still filling the whole search zone
            # is scene structure spanning the corner (shadow/plant/
            # roof network), not a badge: true badges occupy at
            # most ~0.8 of the zone width (Track N: real/z1/g2
            # zone-filling FPs vs c1/c2 true badges; gate is
            # post-refinement because a true badge's raw contour
            # can merge with scene and span the zone, c2).
            if bw > 0.88 * (zx1 - zx0) and bh > 0.88 * (zy1 - zy0):
                continue
            plate = cv2.dilate(plate, np.ones((5, 5), np.uint8))
            conf = float(np.clip(0.60 + 0.15 * min(1.0, glyphs / 6.0) + (0.15 if alpha_evidence else 0.0) + 0.05 * sides, 0.0, 0.94))
            poly = cv2.approxPolyDP((contour + np.array([zx0, zy0])).astype(np.int32), 3.0, True)
            out_mask = cv2.bitwise_or(out_mask, plate)
            out_regions.append(Region(int(x), int(y), int(bw), int(bh), "logo", conf, fill_box=False, polygon=poly))
            best_conf = max(best_conf, conf)
    return out_mask, out_regions, best_conf


def detect_watermark_mask(bgr: np.ndarray, force_reduced: bool = False, skip_large: bool = False, fast: bool = False) -> DetectionResult:
    """Automatically find likely watermark/logo areas. No manual mask needed."""
    if bgr.ndim == 2:
        bgr = cv2.cvtColor(bgr, cv2.COLOR_GRAY2BGR)
    if bgr.shape[2] == 4:
        bgr = bgr[:, :, :3]
    h, w = bgr.shape[:2]
    # Hard passes first (Track L ordering): flat/diagonal/corner/
    # alpha-text are cheap and, when strong, make the rotated-text
    # sweep (4 rotations x 3 detectors) and colour/edge text
    # passes redundant. fast=True (remnant re-scan) skips those
    # three passes entirely.
    _ctx0 = _hard_context(bgr)
    _flat0 = _diag0 = _corner0 = _alpha0 = None
    for _nm in ("flat", "diag", "corner", "alpha"):
        try:
            if _nm == "flat":
                _flat0 = _detect_flat_graphic(bgr)
            elif _nm == "diag":
                _diag0 = _detect_diagonal_bands(bgr, _ctx0)
            elif _nm == "corner":
                _corner0 = _detect_corner_badges_hard(bgr, _ctx0)
            else:
                _alpha0 = _detect_alpha_text(bgr, _ctx0)
        except Exception:
            pass

    def _strong0(_res, _cov_min, _conf_min):
        return bool(_res and _res[2] >= _conf_min
                    and float(np.count_nonzero(_res[0])) / float(h * w) >= _cov_min)

    _flat_strong = _strong0(_flat0, 0.015, 0.60)
    _diag_strong = _strong0(_diag0, 0.04, 0.70)
    _corner_strong = _strong0(_corner0, 0.03, 0.70)
    _alpha_strong = _strong0(_alpha0, 0.004, 0.80)
    # An alpha row only "explains the mark" (justifying a lite
    # large-logo check) when it is substantial or in an edge band;
    # a small centred row is a logo wordmark line (b1: cov 0.006
    # starved the glyph phase and recall collapsed, Track L).
    _alpha_explains = bool(
        _alpha_strong and (
            float(np.count_nonzero(_alpha0[0])) / float(h * w) >= 0.015
            or any(r.y < 0.20 * h or r.y + r.h > 0.80 * h for r in _alpha0[1])))
    _hard_strong = _flat_strong or _diag_strong or _corner_strong or _alpha_strong
    stroke_mask, text_regions = _detect_text_regions(bgr)
    if fast or _hard_strong:
        colour_mask, colour_regions = np.zeros((h, w), np.uint8), []
    else:
        colour_mask, colour_regions = _colour_text_regions(bgr)
    for region in colour_regions:
        in_corner = (region.x < 0.35 * w or region.x + region.w > 0.65 * w) and (
            region.y < 0.28 * h or region.y + region.h > 0.72 * h
        )
        if not in_corner:
            continue
        box = (region.x, region.y, region.w, region.h)
        if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.35 for r in text_regions):
            continue
        text_regions.append(region)
        stroke_mask = cv2.bitwise_or(stroke_mask, colour_mask)
    if fast or _hard_strong:
        edge_mask, edge_regions = np.zeros((h, w), np.uint8), []
    else:
        edge_mask, edge_regions = _edge_text_regions(bgr)
    for region in edge_regions:
        box = (region.x, region.y, region.w, region.h)
        if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.35 for r in text_regions):
            continue
        # Real printed text (product labels, house-number signs) sits on one
        # flat panel mid-image; watermark lettering crosses varied scene or
        # sits in the top/bottom bands where watermarks are placed.
        crop = bgr[region.y : region.y + region.h, region.x : region.x + region.w]
        strokes = edge_mask[region.y : region.y + region.h, region.x : region.x + region.w] > 0
        bg_std = float(np.mean(np.std(crop[~strokes].astype(np.float32), axis=0))) if np.count_nonzero(~strokes) > 100 else 0.0
        in_edge_band = region.y < 0.22 * h or region.y + region.h > 0.78 * h
        if bg_std < 22 and not in_edge_band:
            continue
        text_regions.append(region)
        stroke_mask = cv2.bitwise_or(stroke_mask, edge_mask)
    logo_regions = _detect_logo_regions(bgr)
    logo_regions.extend(_detect_edge_strips(bgr))
    logo_regions.extend(_expand_text_to_overlay_shapes(bgr, text_regions))
    # Rotated sweep only with diagonal evidence: peak ratio of the
    # dev stroke map (single diagonal line 2.77; centred logos /
    # clean / tiled-diag handled by bands <= 1.42, Track L).
    _diag_peak = 0.0
    if not fast and not _hard_strong:
        try:
            _diag_peak = _diagonal_peak_ratio(
                np.where(_ctx0["dev"] > 9.0, 255, 0).astype(np.uint8))
        except Exception:
            _diag_peak = 0.0
    if fast or _hard_strong or _diag_peak < 1.6:
        rotated_mask, rotated_regions = np.zeros((h, w), np.uint8), []
    else:
        rotated_mask, rotated_regions = _detect_rotated_text(bgr)
    if rotated_regions:
        stroke_mask = cv2.bitwise_or(stroke_mask, rotated_mask)
        for region in rotated_regions:
            box = (region.x, region.y, region.w, region.h)
            if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.35 for r in text_regions):
                continue
            text_regions.append(region)
    # Tall narrow "text" boxes are window columns / door frames,
    # not lettering (clean facade FP 96x177); genuine multi-line
    # wordmarks are wider than tall, rotated text has its own pass.
    text_regions = [
        r for r in text_regions
        if not (r.h > 0.18 * h and r.w < 1.2 * r.h)
    ]
    # Inside a confirmed lettering box, faint letter parts that the strict
    # thresholds missed still stand out in colour from the local background;
    # fill them in so no letter remnants survive cleaning.
    if text_regions:
        blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=max(4.0, min(h, w) / 60.0))
        soft = np.where(np.max(cv2.absdiff(bgr, blur), axis=2) > 18, 255, 0).astype(np.uint8)
        for region in text_regions:
            crop = soft[region.y : region.y + region.h, region.x : region.x + region.w]
            if region.h > 0.16 * h:
                # Rotated-line bounding boxes span much scene; keep only
                # letter-sized soft components, not every scene edge.
                filtered = np.zeros_like(crop)
                for c in _components(crop):
                    if c["h"] <= 0.10 * h and c["w"] <= 0.10 * w and c["area"] >= 15:
                        filtered[c["labels"] == c["label"]] = 255
                crop = filtered
            stroke_mask[region.y : region.y + region.h, region.x : region.x + region.w] = cv2.bitwise_or(
                stroke_mask[region.y : region.y + region.h, region.x : region.x + region.w], _fill_small_holes(crop)
            )

    regions: list[Region] = list(logo_regions)
    for region in text_regions:
        box = (region.x, region.y, region.w, region.h)
        if any(_iou(box, (r.x, r.y, r.w, r.h)) > 0.45 for r in logo_regions):
            continue
        regions.append(region)

    regions.sort(key=lambda r: r.confidence, reverse=True)

    # Evidence validation for box/plate regions: edge-and-colour
    # heuristics mistake bright scene parts (window, floor strip,
    # sky patch) for logo plates. A filled box is only masked when
    # its interior carries overlay evidence: alpha-slope behaviour,
    # a whiteness bump, or a saturated plate stepping against the
    # scene. Full-width edge banners keep their own strip gates.
    try:
        from .core import bump_suspect as _bump_suspect

        _bump = _bump_suspect(bgr)
    except Exception:
        _bump = np.zeros((h, w), dtype=np.uint8)
    _hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    _sm_plate = cv2.bilateralFilter(bgr, 5, 40, 40)
    _gray_plate = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    _grad_plate = cv2.magnitude(
        cv2.Sobel(_gray_plate, cv2.CV_32F, 1, 0, ksize=3),
        cv2.Sobel(_gray_plate, cv2.CV_32F, 0, 1, ksize=3),
    )

    def _plate_evidence(region: Region) -> bool:
        x, y, bw, bh = region.x, region.y, region.w, region.h
        if bw >= 0.98 * w and (y <= 2 or y + bh >= h - 2):
            return True  # edge banner strip: gated in its detector
        # Alpha discipline: a true plate/logo region is explained
        # by ONE alpha model over an inpainted background (tight
        # alpha, interior tracking bg at slope 1-a); scene blobs
        # (clouds, fences, panes) either scatter alpha or sit
        # opaque with soft boundaries. Bump/saturation evidence
        # alone accepts those scene shapes, so it no longer
        # suffices on its own.
        # Solid plate carrying lettering (corner badge / banner chunk):
        # one dominant plate colour + glyph-sized marks inside + a
        # sharp graphic boundary is decisive overlay evidence, even
        # though the alpha model cannot explain an opaque plate over
        # a flat scene (the badge was rejected while the sun passed).
        # Conversely a solid shape with NO marks inside (sun, cloud,
        # ball) is scene, however sharp/saturated it is.
        _crop_p = bgr[y : y + bh, x : x + bw]
        if _crop_p.size:
            _q_p = (_crop_p >> 4).astype(np.int32)
            _code_p = _q_p[:, :, 0] * 256 + _q_p[:, :, 1] * 16 + _q_p[:, :, 2]
            _vals_p, _counts_p = np.unique(_code_p, return_counts=True)
            _dominant_p = float(np.max(_counts_p)) / float(_code_p.size)
            _glyphs_p = _inside_glyph_count(bgr, x, y, bw, bh)
            if _glyphs_p == 0 and _dominant_p >= 0.55:
                return False
            if _glyphs_p >= 3 and _dominant_p >= 0.40:
                _band_p = np.zeros((h, w), dtype=np.uint8)
                _band_p[y : y + bh, x : x + bw] = 255
                _band_p = cv2.bitwise_and(
                    cv2.dilate(_band_p, np.ones((7, 7), np.uint8)),
                    cv2.bitwise_not(cv2.erode(_band_p, np.ones((7, 7), np.uint8))))
                if np.count_nonzero(_band_p) >= 50 and float(
                        np.mean(_grad_plate[_band_p > 0])) >= 25.0:
                    return True
        interior = np.zeros((h, w), dtype=np.uint8)
        if region.polygon is not None:
            cv2.drawContours(interior, [region.polygon], -1, 255, thickness=cv2.FILLED)
        else:
            interior[y : y + bh, x : x + bw] = 255
        interior_in = cv2.erode(interior, np.ones((5, 5), np.uint8))
        if np.count_nonzero(interior_in) < 200:
            interior_in = interior
        bg_p = _inpaint_bg(_sm_plate, cv2.dilate(interior, np.ones((21, 21), np.uint8)), dilate_px=1)
        band_p = cv2.bitwise_and(interior, cv2.bitwise_not(cv2.erode(interior, np.ones((13, 13), np.uint8))))
        if np.count_nonzero(band_p) < 120:
            band_p = interior_in
        fit_p = _fit_alpha_model(_sm_plate, bg_p, band_p)
        if fit_p is None:
            return False
        alpha_p, denom_p = _alpha_estimate(_sm_plate, bg_p, fit_p["W"])
        dev_p = np.max(np.abs(_sm_plate.astype(np.float32) - bg_p.astype(np.float32)), axis=2)
        meas_p = (interior_in > 0) & (denom_p > 400.0) & (dev_p > 5.0)
        if np.count_nonzero(meas_p) < 100:
            return False
        pred_p = bg_p.astype(np.float32) + np.clip(alpha_p, 0, 1)[..., None] * (fit_p["W"].astype(np.float32) - bg_p.astype(np.float32))
        resid_p = np.max(np.abs(_sm_plate.astype(np.float32) - pred_p), axis=2)
        frac_p = float(np.mean((np.abs(alpha_p[meas_p] - fit_p["a"]) <= 0.12) & (resid_p[meas_p] < 14.0)))
        if frac_p < 0.55:
            return False
        if fit_p["a"] > 0.86:
            # Opaque plate: require a sharp graphic boundary;
            # clouds and other soft scene blobs fail this.
            band_b = cv2.bitwise_and(
                cv2.dilate(interior, np.ones((7, 7), np.uint8)),
                cv2.bitwise_not(cv2.erode(interior, np.ones((7, 7), np.uint8))),
            )
            if np.count_nonzero(band_b) < 50:
                return False
            return float(np.mean(_grad_plate[band_b > 0])) >= 30.0
        I_p = _sm_plate[meas_p].astype(np.float32)
        B_p = bg_p[meas_p].astype(np.float32)
        Bc_p = B_p - np.mean(B_p, axis=0)
        Ic_p = I_p - np.mean(I_p, axis=0)
        den_p = float(np.sum(Bc_p * Bc_p))
        if den_p <= 1.0:
            return False
        slope_p = float(np.sum(Ic_p * Bc_p)) / den_p
        return 0.08 <= slope_p <= 0.96 and abs(slope_p - (1.0 - fit_p["a"])) <= 0.30

    regions = [
        r for r in regions
        if not (r.fill_box or r.polygon is not None) or _plate_evidence(r)
    ]

    def _build_mask(region_list: list[Region]) -> tuple[np.ndarray, list[Region]]:
        m = np.zeros((h, w), dtype=np.uint8)
        kp: list[Region] = []
        pad = max(3, int(min(h, w) * 0.006))
        for region in region_list:
            trial = m.copy()
            if region.polygon is not None:
                cv2.drawContours(trial, [region.polygon], -1, 255, thickness=cv2.FILLED)
            elif region.fill_box:
                x0, y0 = max(0, region.x - pad), max(0, region.y - pad)
                x1, y1 = min(w, region.x + region.w + pad), min(h, region.y + region.h + pad)
                trial[y0:y1, x0:x1] = 255
            else:
                box_strokes = np.zeros((h, w), dtype=np.uint8)
                box_strokes[region.y : region.y + region.h, region.x : region.x + region.w] = stroke_mask[
                    region.y : region.y + region.h, region.x : region.x + region.w
                ]
                size = _odd(min(max(3, region.h // 6), 9))
                box_strokes = cv2.dilate(box_strokes, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)), iterations=1)
                trial = cv2.bitwise_or(trial, box_strokes)
            if float(np.count_nonzero(trial)) / float(h * w) > 0.35:
                continue
            m = trial
            kp.append(region)
        return m, kp

    mask, kept = _build_mask(regions)
    if os.environ.get("WM_SDBG"):
        print(f"STAGE build_mask cov={np.count_nonzero(mask)/mask.size:.3f} "
              f"stroke_cov={np.count_nonzero(stroke_mask)/stroke_mask.size:.3f}", flush=True)

    # Hard-watermark passes: each returns its own mask (band fills, logo
    # silhouettes, badge plates) with its own false-positive gates, so
    # their masks merge directly instead of going through the stroke
    # dilation above. Their regions join `kept` for confidence weighting.
    try:
        ctx = _ctx0
        _flat_res, _diag_res, _corner_res = _flat0, _diag0, _corner0
        _alpha_res = _alpha0

        def _strong(_res, _cov_min, _conf_min):
            return bool(_res and _res[2] >= _conf_min
                        and float(np.count_nonzero(_res[0])) / float(h * w) >= _cov_min)

        _reduced = (force_reduced or _flat_strong or _diag_strong
                    or _corner_strong or _alpha_explains)
        # Flat-graphic can be a partial find (round badge flat
        # rec=0.58 while the solid pass finds the whole disc);
        # run large reduced instead of skipping it. Diagonal
        # bands at this strength explain the whole mark.
        # Confident solid plate / edge banner already explains the
        # mark (corner badge, bottom strip): the large-logo and
        # diagonal-band passes then mostly re-find scene structure
        # (house-as-logo cov 0.22, roofline bands conf 0.88 on a
        # flat scene) and unioning them poisons the mask. Skip /
        # trim them against the plate; a genuine second mark is
        # caught by remnant re-detection and routed to review.
        _plate_mask = np.zeros((h, w), np.uint8)
        for _r in list(kept) + list(_corner_res[1] if _corner_res else []):
            # Only a filled plate/strip box counts. A plain "logo"
            # region is NOT a plate: scene boxes over a white wall /
            # floor read as confident logo regions on the owner's
            # white-on-white sample, and counting them here skipped
            # the large-logo pass that finds the real centre mark
            # (v3.2 regression: centre region lost, faint outline
            # left). Corner badges and edge banners are fill_box.
            if _r.confidence >= 0.70 and _r.fill_box:
                _plate_mask[_r.y : _r.y + _r.h, _r.x : _r.x + _r.w] = 255
        _plate_strong = float(np.count_nonzero(_plate_mask)) / float(h * w) >= 0.005
        # Strong diagonal bands already explain the mark with a
        # precise stroke mask; the large-logo pass only adds a
        # bloated blob mask (and ~40s). A second missed mark is
        # caught by the remnant/outside gate, never false-clean.
        _skip_large = (skip_large or _plate_strong
                       or _strong(_diag_res, 0.03, 0.70)
                       or (_strong(_flat_res, 0.03, 0.85)
                           and _strong(_corner_res, 0.03, 0.70)))
        _large_res = None
        if not _skip_large:
            try:
                _cheap_empty = (
                    not _hard_strong
                    and all(_r is None or not np.any(_r[0])
                            for _r in (_flat0, _diag0, _corner0, _alpha0))
                    and not text_regions
                    and not any(r.fill_box and r.confidence >= 0.75 for r in logo_regions))
                _large_res = _detect_large_logo(
                    bgr, ctx, reduced=_reduced,
                    lite=bool(_alpha_explains and not _flat_strong
                              and not _corner_strong and not _diag_strong),
                    evidence_gate=_cheap_empty,
                    alpha_regions=(_alpha0[1] if _alpha0 else None))
            except Exception:
                pass
        hard_results = [r for r in (_flat_res, _diag_res, _large_res, _corner_res, _alpha_res)
                        if r is not None]
        if os.environ.get("WM_SDBG"):
            for _nm, _r in (("flat", _flat_res), ("diag", _diag_res),
                            ("large", _large_res), ("corner", _corner_res),
                            ("alpha", _alpha_res)):
                if _r is not None:
                    print(f"STAGE {_nm} cov={np.count_nonzero(_r[0])/_r[0].size:.3f} "
                          f"conf={_r[2]:.2f} reduced={_reduced}", flush=True)
        # Diagonal arbitration: when diagonal bands explain the
        # mark, text-stroke and large-logo components that mostly
        # overlap the band mask are re-finds of the same letters
        # as loose blobs; unioning them repainted half the photo.
        # Components away from the bands (a coexisting corner
        # logo) are kept.
        if _strong(_diag_res, 0.04, 0.70) and not _plate_strong:
            _diag_dil = cv2.dilate(_diag_res[0], np.ones((9, 9), np.uint8)) > 0
            _trimmed_base = np.zeros_like(mask)
            for _c in _components(mask):
                _comp = _c["labels"] == _c["label"]
                # Drop only when the band mask itself already
                # covers the component; dilated overlap alone
                # would discard true strokes the bands missed
                # (a4 recall fell 0.79 -> 0.62 that way).
                _ov = int(np.count_nonzero(_comp & (_diag_res[0] > 0)))
                if _ov > 0.7 * _c["area"]:
                    continue
                _trimmed_base[_comp] = 255
            mask = _trimmed_base
            for _res_ref in (_large_res, _corner_res):
                if _res_ref is None:
                    continue
                _lm, _lr, _lc = _res_ref
                _trimmed_large = np.zeros_like(_lm)
                for _c in _components(_lm):
                    _comp = _c["labels"] == _c["label"]
                    _ov = int(np.count_nonzero(_comp & _diag_dil))
                    if _ov > 0.5 * _c["area"] or (_ov > 0 and _c["area"] > 2.5 * _ov + 500):
                        continue
                    _trimmed_large[_comp] = 255
                hard_results = [
                    (_trimmed_large, _lr, _lc) if r is _res_ref else r
                    for r in hard_results
                ]
        # Weak diagonal band + strong flat/corner badge: the band
        # is a scene roofline/sky band (c1 angle-6 cov 0.05 merged
        # into a 38% work mask), not tiled text (true diagonal
        # conf >= 0.89). Drop band components away from the badge.
        if (_diag_res is not None
                and (_diag_res[2] < 0.85 or _plate_strong)
                and (_strong(_flat_res, 0.03, 0.85)
                     or _strong(_corner_res, 0.03, 0.70)
                     or _plate_strong)):
            _keep_src = _plate_mask.copy()
            for _src in (_flat_res, _corner_res):
                if _src is not None:
                    _keep_src = cv2.bitwise_or(_keep_src, _src[0])
            _keep_dil = cv2.dilate(_keep_src, np.ones((15, 15), np.uint8)) > 0
            _trimmed_diag = np.zeros_like(_diag_res[0])
            if _plate_strong:
                # Pixel-trim, not component-trim: a false band
                # component can span house+banner, and keeping the
                # whole component repaints the door/path above the
                # strip. Only band pixels on/near the plate survive.
                _trimmed_diag = np.where(
                    (_diag_res[0] > 0) & _keep_dil, 255, 0).astype(np.uint8)
            for _c in ([] if _plate_strong else _components(_diag_res[0])):
                _comp = np.zeros((h, w), bool)
                _comp[_c["y"]:_c["y"] + _c["h"], _c["x"]:_c["x"] + _c["w"]] = (
                    _c["labels"][_c["y"]:_c["y"] + _c["h"], _c["x"]:_c["x"] + _c["w"]] == _c["label"])
                if int(np.count_nonzero(_comp & _keep_dil)) > 0.3 * _c["area"]:
                    _trimmed_diag[_comp] = 255
            _diag_regions = []
            for _r in _diag_res[1]:
                _box_mask = np.zeros((h, w), bool)
                _box_mask[_r.y : _r.y + _r.h, _r.x : _r.x + _r.w] = True
                if int(np.count_nonzero(_box_mask & _keep_dil)) \
                        > 0.3 * max(1, _r.w * _r.h):
                    _diag_regions.append(_r)
            hard_results = [
                (_trimmed_diag, _diag_regions,
                 _diag_res[2] if np.any(_trimmed_diag) else 0.0)
                if r is _diag_res else r
                for r in hard_results
            ]
        # Flat-graphic arbitration: an exact-colour mark mask is
        # precise by construction. Other hard passes often re-find
        # the same mark as a loose scene-sized blob (diagonal-band
        # or glyph mask covering 3x the mark); unioning that blob
        # destroys precision and cleaning collateral. When the
        # flat mask is substantial, drop other-pass components
        # that overlap it but extend far beyond it; separate
        # components (a second, non-flat mark) are kept.
        _flat_mask = hard_results[0][0] if hard_results else None
        _flat_cov = (
            float(np.count_nonzero(_flat_mask)) / float(h * w)
            if _flat_mask is not None else 0.0
        )
        # Plate/strip arbitration: a confident solid plate (corner
        # badge) or full-width edge banner already explains the mark.
        # The large-logo pass then often re-finds the whole building
        # as a "logo" (flat-scene house cov 0.22); unioning that mask
        # repaints the scene and the damage gate rightly holds the
        # clean forever. Drop large-pass components/regions that do
        # not substantially overlap the plate; a genuine second mark
        # elsewhere is caught by remnant re-detection and routed to
        # review instead of being silently cleaned or kept.
        if _large_res is not None and _plate_strong:
            _plate_dil = cv2.dilate(
                _plate_mask, np.ones((19, 19), np.uint8)) > 0
            _lm, _lr, _lc = _large_res
            _trimmed_large = np.zeros_like(_lm)
            for _c in _components(_lm):
                _comp = _c["labels"] == _c["label"]
                _ov = int(np.count_nonzero(_comp & _plate_dil))
                if _ov > 0.3 * _c["area"]:
                    _trimmed_large[_comp] = 255
            _kept_large_regions = []
            for _r in _lr:
                _box_mask = np.zeros((h, w), bool)
                _box_mask[_r.y : _r.y + _r.h, _r.x : _r.x + _r.w] = True
                if int(np.count_nonzero(_box_mask & _plate_dil)) \
                        > 0.3 * max(1, _r.w * _r.h):
                    _kept_large_regions.append(_r)
            if not np.any(_trimmed_large):
                _large_res = (_trimmed_large, [], 0.0)
            else:
                _large_res = (_trimmed_large, _kept_large_regions, _lc)
            hard_results = [
                _large_res if r is not None and r[1] is _lr else r
                for r in hard_results
            ]
        for _hi, (hard_mask, hard_regions, hard_conf) in enumerate(hard_results):
            if hard_conf < 0.60 or not np.any(hard_mask):
                continue
            if float(np.count_nonzero(hard_mask)) / float(h * w) > 0.75:
                continue
            if _hi > 0 and _flat_cov >= 0.015:
                _flat_dil = cv2.dilate(_flat_mask, np.ones((19, 19), np.uint8)) > 0
                _trimmed = np.zeros_like(hard_mask)
                for _c in _components(hard_mask):
                    _comp = _c["labels"] == _c["label"]
                    _ov = int(np.count_nonzero(_comp & _flat_dil))
                    if _ov > 0 and _c["area"] > 2.5 * _ov + 500:
                        continue
                    _trimmed[_comp] = 255
                hard_mask = _trimmed
                if not np.any(hard_mask):
                    continue
            mask = cv2.bitwise_or(mask, hard_mask)
            for region in hard_regions:
                box = (region.x, region.y, region.w, region.h)
                # A solid plate/strip region is never replaced by a
                # stroke/band region that merely overlaps it (the
                # banner strip was evicted by a diagonal-band box,
                # losing the verified banner classification).
                overlap = [r for r in kept
                           if _iou(box, (r.x, r.y, r.w, r.h)) > 0.45
                           and not (r.fill_box and not region.fill_box)]
                if overlap and max(r.confidence for r in overlap) >= region.confidence:
                    continue
                kept = [r for r in kept if r not in overlap]
                kept.append(region)
    except Exception:
        pass

    coverage = float(np.count_nonzero(mask)) / float(h * w)
    if kept:
        weights = np.array([r.w * r.h for r in kept], dtype=np.float32)
        confs = np.array([r.confidence for r in kept], dtype=np.float32)
        confidence = float(np.sum(weights * confs) / max(1.0, np.sum(weights)))
    else:
        confidence = 0.0
    detected = bool(kept and confidence >= 0.50 and coverage >= 0.0004)
    if not detected:
        mask = np.zeros((h, w), dtype=np.uint8)
        kept = []
        coverage = 0.0
    return DetectionResult(mask=mask, regions=kept, confidence=confidence, detected=detected, coverage=coverage)


def _border_colour_std(bgr: np.ndarray, mask: np.ndarray) -> float:
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    border = cv2.bitwise_and(cv2.dilate(mask, kernel, iterations=1), cv2.bitwise_not(mask))
    pixels = bgr[border > 0]
    if len(pixels) < 20:
        return 999.0
    return float(np.mean(np.std(pixels.astype(np.float32), axis=0)))


def choose_auto_method(bgr: np.ndarray, mask: np.ndarray, prefer: str = "auto") -> str:
    prefer = (prefer or "auto").lower()
    if prefer in {"ai", "lama"}:
        return "ai"
    if prefer in {"fast", "telea"}:
        return "solid" if _border_colour_std(bgr, mask) < 12 else "telea"
    # auto: AI when the area is detailed/large and the model is ready; fast otherwise.
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    around = cv2.dilate(mask, np.ones((21, 21), np.uint8), iterations=1)
    edge_density = float(np.count_nonzero(edges[around > 0])) / max(1, int(np.count_nonzero(around)))
    coverage = float(np.count_nonzero(mask)) / float(mask.size)
    try:
        from .ai import ai_status

        ai_ready = bool(ai_status().get("ready"))
    except Exception:
        ai_ready = False
    if ai_ready and (edge_density > 0.07 or coverage > 0.008):
        return "ai"
    return "solid" if _border_colour_std(bgr, mask) < 12 else "telea"


def auto_remove(bgr: np.ndarray, prefer: str = "auto", radius: int = 3, dilate: int = 2) -> tuple[np.ndarray, DetectionResult, str]:
    """Detect the watermark/logo automatically and remove it. Returns (cleaned, detection, method_used).

    Removal goes through the verified clean path (mask discipline,
    alpha-evidence refinement, collateral guard, remnant verify
    loop) so every caller -- metrics harness included -- measures
    the same engine the brochure pipeline ships."""
    detection = detect_watermark_mask(bgr)
    if not detection.detected:
        return bgr.copy(), detection, "none"
    from .core import clean_with_verify

    cleaned, info = clean_with_verify(bgr, detection, prefer=prefer,
                                      radius=radius, dilate=dilate)
    return cleaned, detection, str(info.get("method", "auto"))


# Short alias used by the acceptance-pack scorer and service layer.
detect = detect_watermark_mask
