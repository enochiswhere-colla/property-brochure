from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .core import (
    CLEAN_ENGINE_VERSION,
    _load_font,
    _to_bgr_and_alpha,
    add_text,
    auto_remove_watermark,
    clean_cache_key,
    paste_logo,
)

AI_RECOMMENDED_MESSAGE = ("AI clean recommended — the AI model is "
                          "included with the app; if it is missing or "
                          "damaged, repair/reinstall the app")

# Only images with a clear right to edit may be cleaned. Everything else is
# returned untouched and flagged, so a brochure pipeline never silently
# strips a third party's logo without permission.
ALLOWED_RIGHTS = {"owned", "licensed", "permission", "authorized_feed", "partner_permission"}


def normalize_rights(rights_status: str | None) -> str:
    return (rights_status or "unknown").strip().lower().replace(" ", "_").replace("-", "_")


def prepare_property_image(
    image,
    rights_status: str = "unknown",
    prefer: str = "auto",
    confidence_threshold: float = 0.65,
    own_logo=None,
    own_logo_position: str = "bottom-right",
    own_logo_width: float = 16.0,
    brand_text: Optional[str] = None,
    brand_text_position: str = "bottom-right",
) -> tuple[np.ndarray, dict]:
    """
    Brochure-ready image preparation with a rights + confidence gate.

    Returns (image_for_brochure, report). The returned image is the cleaned
    image only when cleaning is allowed and confident; otherwise it is the
    original image and report["usable_for_brochure"] tells the caller whether
    the brochure may proceed automatically.
    """
    bgr, alpha = _to_bgr_and_alpha(image)
    rights = normalize_rights(rights_status)
    report = {
        "rights_status": rights,
        "detected": False,
        "confidence": 0.0,
        "coverage": 0.0,
        "regions": [],
        "method": "none",
        "action": "needs_permission",
        "usable_for_brochure": False,
        "message": "Image rights are not confirmed as owned/licensed/permitted, so no logo or watermark was removed.",
    }
    if rights not in ALLOWED_RIGHTS:
        return bgr.copy(), report

    cleaned, info = auto_remove_watermark(bgr, prefer=prefer)
    # confidence is the verified post-clean score: remnants that survive
    # the verify loop pull it below the gate, so a ghosted clean is held
    # for before/after review instead of being auto-used.
    report.update({
        "detected": bool(info.get("detected", False)),
        "confidence": float(info.get("confidence", 0.0)),
        "detection_confidence": float(info.get("detection_confidence", info.get("confidence", 0.0))),
        "coverage": float(info.get("coverage", 0.0)),
        "regions": info.get("regions", []),
        "method": info.get("method", "none"),
        "iterations": int(info.get("iterations", 0)),
        "remnant_score": float(info.get("remnant_score", 0.0)),
        "verified_clean": bool(info.get("verified_clean", False)),
        "ai_recommended": bool(info.get("ai_recommended", False)),
        "ai_ready": bool(info.get("ai_ready", False)),
        "mask_hash": info.get("mask_hash", ""),
        "engine_version": info.get("engine_version", CLEAN_ENGINE_VERSION),
        # Per-image classification + evidence for the service layer
        # (platform watermark / own branding / uncertain / clean).
        # "clean" is only present when detection found nothing and
        # the suspect/remnant verification passed.
        "classification": info.get("classification", {}),
        "mask_refined": bool(info.get("mask_refined", False)),
    })
    if report["ai_recommended"]:
        report["ai_recommended_message"] = AI_RECOMMENDED_MESSAGE
    classification = report.get("classification") or {}
    if not report["detected"] and classification.get("category") == "clean":
        report.update({
            "action": "no_watermark_found",
            "usable_for_brochure": True,
            "message": "No clear watermark/logo was found; the original image is brochure-ready.",
        })
        result = bgr
    elif not report["detected"]:
        # Detector silence is not proof of clean: the suspect scan
        # still found overlay evidence (clean_candidate), so hold
        # for review instead of auto-using a possibly marked photo.
        report.update({
            "action": "low_confidence_hold",
            "usable_for_brochure": False,
            "message": "No clear watermark/logo was confirmed, but overlay "
                       "evidence remains; the original image is kept for review.",
        })
        result = bgr
    elif report["verified_clean"] and \
            report["confidence"] >= float(confidence_threshold):
        report.update({
            "action": "cleaned",
            "usable_for_brochure": True,
            "message": "Watermark/logo removed automatically with confident detection.",
        })
        result = cleaned
    else:
        message = "A possible watermark/logo was found but confidence is low; the original image is kept so the brochure does not use a risky clean."
        if report["detected"] and not report["verified_clean"]:
            message = ("Part of the watermark/logo may still be visible after cleaning; "
                       "the original image is kept so the brochure does not use a risky clean.")
        if report["ai_recommended"]:
            message += f" {AI_RECOMMENDED_MESSAGE}."
        report.update({
            "action": "low_confidence_hold",
            "usable_for_brochure": False,
            "message": message,
        })
        result = bgr
    if info.get("mask") is not None:
        import hashlib

        image_hash = hashlib.sha256(np.ascontiguousarray(bgr).tobytes()).hexdigest()
        report["cache_key"] = clean_cache_key(
            image_hash, str(report["method"]), int(report["iterations"]), info["mask"])

    if report["usable_for_brochure"] and own_logo is not None:
        result = paste_logo(result, own_logo, position=own_logo_position, width_percent=own_logo_width)
        report["own_logo_added"] = True
    if report["usable_for_brochure"] and brand_text:
        result = add_text(result, brand_text, position=brand_text_position)
        report["brand_text_added"] = True
    if alpha is not None and result.shape[:2] == alpha.shape[:2]:
        # Keep the pipeline simple: brochure images are flattened to BGR.
        pass
    return result, report


def _cover_crop(pil_img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src = pil_img.convert("RGB")
    scale = max(target_w / src.width, target_h / src.height)
    resized = src.resize((max(1, int(src.width * scale)), max(1, int(src.height * scale))), Image.LANCZOS)
    x = (resized.width - target_w) // 2
    y = (resized.height - target_h) // 2
    return resized.crop((x, y, x + target_w, y + target_h))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text or "").split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            trial = current + " " + word
            if draw.textlength(trial, font=font) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def make_brochure_page(image, property_info: dict, page_size: tuple[int, int] = (1240, 1754)) -> Image.Image:
    """Create one A4-style brochure page (PIL RGB image) from a prepared property image."""
    bgr, _ = _to_bgr_and_alpha(image)
    pil_img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    W, H = page_size
    page = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(page)

    brand = str(property_info.get("brand_name") or "Property Brochure")
    title = str(property_info.get("title") or "Property for Sale")
    price = str(property_info.get("price") or "")
    location = str(property_info.get("location") or "")
    description = str(property_info.get("description") or "")
    contact = str(property_info.get("contact") or "")
    features = property_info.get("features") or []
    if isinstance(features, str):
        features = [f.strip() for f in features.replace(";", ",").split(",") if f.strip()]

    navy = (24, 42, 84)
    accent = (255, 118, 95)
    dark = (28, 32, 40)
    gray = (95, 105, 120)

    # Header
    draw.rectangle((0, 0, W, 118), fill=navy)
    draw.text((48, 34), brand, font=_load_font(44), fill=(255, 255, 255))
    header_right = "PROPERTY BROCHURE"
    f_small = _load_font(24)
    draw.text((W - 48 - draw.textlength(header_right, font=f_small), 48), header_right, font=f_small, fill=(210, 220, 240))

    # Main image
    margin = 48
    img_w = W - 2 * margin
    img_h = 660
    page.paste(_cover_crop(pil_img, img_w, img_h), (margin, 142))
    draw.rectangle((margin, 142, margin + img_w, 142 + img_h), outline=(225, 230, 238), width=2)

    y = 142 + img_h + 34
    for line in _wrap(draw, title, _load_font(52), img_w)[:2]:
        draw.text((margin, y), line, font=_load_font(52), fill=dark)
        y += 62
    if price:
        draw.text((margin, y + 4), price, font=_load_font(42), fill=accent)
        y += 58
    if location:
        draw.text((margin, y + 2), location, font=_load_font(30), fill=gray)
        y += 46

    if features:
        y += 14
        draw.text((margin, y), "Key Features", font=_load_font(32), fill=navy)
        y += 48
        col_w = img_w // 2
        f_feat = _load_font(27)
        for idx, feat in enumerate(features[:8]):
            col = idx % 2
            row = idx // 2
            fx = margin + col * col_w
            fy = y + row * 40
            draw.ellipse((fx, fy + 8, fx + 14, fy + 22), fill=accent)
            draw.text((fx + 26, fy), str(feat)[:42], font=f_feat, fill=dark)
        y += ((min(len(features), 8) + 1) // 2) * 40 + 18

    if description:
        draw.text((margin, y), "About this property", font=_load_font(32), fill=navy)
        y += 48
        f_desc = _load_font(27)
        for line in _wrap(draw, description, f_desc, img_w)[:7]:
            draw.text((margin, y), line, font=f_desc, fill=(55, 62, 74))
            y += 36

    # Footer
    draw.rectangle((0, H - 92, W, H), fill=navy)
    footer = contact or brand
    draw.text((margin, H - 62), footer, font=_load_font(27), fill=(255, 255, 255))
    return page


def save_brochure(page: Image.Image, output_path: str | Path) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".pdf":
        page.save(out, "PDF", resolution=150.0)
    elif out.suffix.lower() in {".jpg", ".jpeg"}:
        page.save(out, "JPEG", quality=92)
    else:
        page.save(out, "PNG")
    return out


def create_property_brochure(
    image,
    property_info: dict,
    output_path: str | Path,
    rights_status: str = "unknown",
    prefer: str = "auto",
    confidence_threshold: float = 0.65,
    own_logo=None,
) -> dict:
    """
    Full pipeline: rights gate -> auto clean -> brochure page.

    Returns a report dict. When rights are not confirmed, no brochure file is
    written and report["output"] is None.
    """
    prepared, report = prepare_property_image(
        image,
        rights_status=rights_status,
        prefer=prefer,
        confidence_threshold=confidence_threshold,
        own_logo=own_logo,
    )
    report["output"] = None
    if report["action"] == "needs_permission":
        return report
    page = make_brochure_page(prepared, property_info)
    out = save_brochure(page, output_path)
    report["output"] = str(out)
    return report
