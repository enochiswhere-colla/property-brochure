"""Watermark auto-clean pipeline (workstream C).

Flow per property image (fully automatic, no manual painting):
  image added -> content hash + source site recorded -> clean job queued
  -> rights gate: unknown rights = detection only + rights notice flag;
     own/partner/permission/licensed OR a recorded user confirmation
     allows cleaning
  -> auto detection (vendored engine v1.3.0)
  -> confidence gate: >= threshold (0.65) -> cleaned copy used automatically;
     detected but < threshold -> flagged (brochure keeps ORIGINAL until the
     user accepts the cleaned candidate); nothing detected -> original, none.

Originals are never overwritten: cleaned files are stored alongside
(<stem>-cleaned.jpg + <stem>-cleaned-thumb.jpg). Results are cached by
content_hash within the organization.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select

from . import config, models

CONFIDENCE_THRESHOLD = 0.65
ALLOWED_RIGHTS = {"own", "partner", "permission", "licensed"}
RIGHTS_VALUES = ALLOWED_RIGHTS | {"unknown"}
# Map our rights vocabulary onto the vendored engine's ALLOWED_RIGHTS.
_ENGINE_RIGHTS = {"own": "owned", "partner": "partner_permission",
                  "permission": "permission", "licensed": "licensed"}

RIGHTS_NOTICE = ("A possible company logo/watermark was detected, but reuse "
                 "rights for this photo are not confirmed, so nothing was "
                 "removed. Confirm you may reuse this photo (own / partner / "
                 "permission / licensed) to clean it automatically.")
RIGHTS_NOTICE_UR = ("ممکنہ کمپنی لوگو/واٹر مارک نظر آیا ہے، لیکن اس تصویر کے دوبارہ "
                    "استعمال کے حقوق کی تصدیق نہیں ہوئی، اس لیے کچھ نہیں ہٹایا گیا۔ "
                    "خودکار صفائی کے لیے تصدیق کریں کہ آپ یہ تصویر استعمال کر سکتے ہیں "
                    "(اپنی / پارٹنر / اجازت / لائسنس یافتہ)۔")

# "Remove my old logo" (Track C): the user saves their PREVIOUS company's
# logo once; every photo is then searched for that exact logo (any scale,
# semi-transparent included) before the general detector runs. The rights
# gate above applies unchanged: no confirmed rights = detection only.
OLD_LOGO_REMOVED = "Old company logo removed automatically."
OLD_LOGO_REMOVED_UR = "پرانی کمپنی کا لوگو خود بخود ہٹا دیا گیا۔"
OLD_LOGO_FOUND_RIGHTS = ("Your old company logo was found in this photo, but "
                         "reuse rights are not confirmed, so nothing was "
                         "removed. Confirm you may reuse this photo to "
                         "remove it automatically.")
OLD_LOGO_FOUND_RIGHTS_UR = ("اس تصویر میں آپ کی پرانی کمپنی کا لوگو ملا ہے، لیکن "
                            "دوبارہ استعمال کے حقوق کی تصدیق نہیں ہوئی، اس لیے کچھ نہیں "
                            "ہٹایا گیا۔ خودکار صفائی کے لیے تصدیق کریں کہ آپ یہ تصویر "
                            "استعمال کر سکتے ہیں۔")

# Stable machine-readable clean outcome codes. The frontend localizes these
# (EN+Urdu); clean_error keeps a plain-English sentence for API consumers.
# Codes: "" (ok) | none_found | rights_needed | low_confidence |
# engine_missing | engine_error | file_missing | file_unreadable |
# write_failed | unknown
CLEAN_ERROR_CODES = {"", "none_found", "rights_needed", "low_confidence",
                     "engine_missing", "engine_error", "file_missing",
                     "file_unreadable", "write_failed", "unknown",
                     "manual_review", "own_branding", "damaged_not_usable"}

# Track E user-facing strings (EN + Urdu).
MANUAL_REVIEW_MSG = ("This photo may have a logo/watermark, but the check "
                     "is not certain. Please look at the photo and choose: "
                     "clean it, replace it with the original, or keep it.")
DAMAGED_NOT_USABLE_MSG = ("Needs review — this cleaned copy damaged the "
                          "photo (parts of the picture were erased), so it "
                          "is not usable. Keep the original photo or clean "
                          "it again.")
DAMAGED_NOT_USABLE_MSG_UR = ("جائزہ درکار ہے — اس صاف شدہ نقل نے تصویر کو نقصان "
                             "پہنچایا (تصویر کے حصے مٹ گئے)، اس لیے یہ قابلِ "
                             "استعمال نہیں۔ اصل تصویر رکھیں یا دوبارہ صاف کریں۔")
MANUAL_REVIEW_MSG_UR = ("اس تصویر میں لوگو/واٹر مارک ہو سکتا ہے، لیکن جانچ یقینی "
                        "نہیں۔ براہ کرم تصویر دیکھ کر منتخب کریں: صفائی کریں، اصل "
                        "تصویر سے بدلیں، یا یہی رکھیں۔")
OWN_BRANDING_MSG = "Your own company logo was found — it is kept as-is."
OWN_BRANDING_MSG_UR = "آپ کی اپنی کمپنی کا لوگو ملا — اسے ویسا ہی رکھا گیا ہے۔"
REPLACEMENT_OFFERED_MSG = ("A clean original of this same photo was found "
                           "in your photos. You can replace the watermarked "
                           "copy with it.")
REPLACEMENT_OFFERED_MSG_UR = ("اس تصویر کی صاف اصل نقل آپ کی تصاویر میں مل گئی "
                              "ہے۔ آپ واٹر مارک والی نقل کو اس سے بدل سکتے ہیں۔")
REPLACEMENT_NO_MATCH_MSG = ("That photo does not match this one, so it was "
                            "not used as a replacement. Upload the original "
                            "of this exact photo.")
REPLACEMENT_NO_MATCH_MSG_UR = ("وہ تصویر اس سے میل نہیں کھاتی، اس لیے اسے "
                               "تبدیلی کے لیے استعمال نہیں کیا گیا۔ اسی تصویر "
                               "کی اصل نقل اپ لوڈ کریں۔")
REPLACEMENT_ASPECT_MSG = ("That photo looks like the same photo but its "
                          "shape (width/height) is different, so it was not "
                          "used. Upload the original at the same shape.")
REPLACEMENT_ASPECT_MSG_UR = ("وہ تصویر اسی جیسی لگتی ہے لیکن اس کی شکل "
                             "(چوڑائی/اونچائی) مختلف ہے، اس لیے اسے استعمال "
                             "نہیں کیا گیا۔ اصل تصویر اسی شکل میں اپ لوڈ کریں۔")
REPLACEMENT_DONE_MSG = "Replaced with the clean original photo."
REPLACEMENT_DONE_MSG_UR = "صاف اصل تصویر سے بدل دیا گیا۔"


def plain_clean_error(exc: Exception) -> tuple[str, str, str]:
    """Map an internal failure to (code, plain message, next action).

    Raw exception text (e.g. "IndexError: invalid index to scalar
    variable.") must never be the user-facing explanation.
    """
    name = type(exc).__name__
    text = str(exc)
    if isinstance(exc, (ImportError, ModuleNotFoundError)) or "cv2" in text \
            or "opencv" in text.lower() or "numpy" in text.lower():
        return ("engine_missing",
                "Photo cleaning packages are missing on the server, so this "
                "photo could not be checked. Your original photo is unchanged.",
                "Close and reopen the app; if it still fails, "
                "reinstall it.")
    if isinstance(exc, FileNotFoundError) or "missing on the server" in text:
        return ("file_missing",
                "This photo file is missing on the server, so it could not "
                "be checked. Re-upload the photo to try again.",
                "Re-upload the photo.")
    if "Could not read image" in text:
        return ("file_unreadable",
                "This photo could not be read (it may be damaged). "
                "Re-upload the photo to try again.",
                "Re-upload the photo.")
    if isinstance(exc, OSError) or "Could not write" in text:
        return ("write_failed",
                "The cleaned photo could not be saved (the server disk may "
                "be full or not writable). Your original photo is unchanged.",
                "Free some disk space on the server, then try Clean again.")
    return ("engine_error",
            "Photo cleaning stopped because of a server problem. Your "
            "original photo is unchanged. Try Clean again; if it keeps "
            "failing, close and reopen the app.",
            "Try Clean again, or close and reopen the app.")


def now():
    return datetime.now(timezone.utc)


def content_hash_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_site_of(url: str | None) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url).hostname or ""
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def normalize_rights(value: str | None) -> str:
    v = (value or "unknown").strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {"owned": "own", "own_company": "own", "authorized_feed": "partner",
               "partner_permission": "partner", "permitted": "permission"}
    v = aliases.get(v, v)
    return v if v in RIGHTS_VALUES else "unknown"


def rights_allow_clean(image) -> bool:
    """Cleaning proceeds only with an allowed rights status or a recorded
    explicit user confirmation of reuse rights."""
    if normalize_rights(getattr(image, "rights_status", "unknown")) in ALLOWED_RIGHTS:
        return True
    return getattr(image, "rights_confirmed_at", None) is not None


def base_rel_path(image) -> str:
    """The un-enhanced brochure source: an accepted clean original
    replacement wins over an accepted cleaned copy, which wins over
    the original photo."""
    if (getattr(image, "replacement_status", "") == "accepted"
            and getattr(image, "replacement_path", None)):
        return image.replacement_path
    if (getattr(image, "clean_status", "none") == "cleaned"
            and getattr(image, "cleaned_path", None)):
        return image.cleaned_path
    return image.file_path


def effective_rel_path(image) -> str:
    """Path the brochure/UI should display: the enhanced copy when it
    was made from the current base, else the base (accepted
    replacement / accepted cleaned copy / original)."""
    base = base_rel_path(image)
    if (getattr(image, "enhanced_path", None)
            and (getattr(image, "enhance_base", "") or "") == base
            and (getattr(image, "enhance_applied", None) or [])):
        return image.enhanced_path
    return base


def effective_thumb_rel_path(image) -> str | None:
    base = base_rel_path(image)
    if (getattr(image, "enhanced_thumb_path", None)
            and (getattr(image, "enhance_base", "") or "") == base
            and (getattr(image, "enhance_applied", None) or [])):
        return image.enhanced_thumb_path
    if (getattr(image, "replacement_status", "") == "accepted"
            and getattr(image, "replacement_thumb_path", None)):
        return image.replacement_thumb_path
    if (getattr(image, "clean_status", "none") == "cleaned"
            and getattr(image, "cleaned_thumb_path", None)):
        return image.cleaned_thumb_path
    return image.thumb_path


def replacement_needed(image) -> bool:
    """Checker definition: classified watermarked/manual-review, not
    yet resolved by an accepted replacement or an accepted clean."""
    if (getattr(image, "wm_status", "") or "") not in ("watermarked",
                                                       "manual_review"):
        return False
    if (getattr(image, "replacement_status", "") or "") == "accepted":
        return False
    if (getattr(image, "clean_status", "") or "") == "cleaned":
        return False
    return True


# --------------------------------------------------------------------------
# Engine access (lazy: app must start even without cv2/onnxruntime)
# --------------------------------------------------------------------------
def _engine():
    from .watermark import autodetect, core  # noqa: F401  (imports cv2/numpy)
    return autodetect, core


def engine_available() -> bool:
    try:
        _engine()
        return True
    except Exception:
        return False


def clean_gate(result: dict) -> dict:
    """Verified-clean / damage gate verdict from a detect-and-clean
    result. Auto-accept requires verified_clean True and the damage
    gate not failed; a missing/None verdict is NOT a pass (the cleaned
    copy is flagged for human review instead of silently used)."""
    verified = result.get("verified_clean")
    damage = result.get("damage_gate_pass")
    passed = verified is True and damage is not False
    # A damaged clean (e.g. Fast inpainting that erased real objects) is
    # NEVER usable, however confident detection was: it is held as
    # Needs-review/not-usable and must not be offered as a choice.
    damaged = damage is False
    return {"verified_clean": verified if isinstance(verified, bool) else None,
            "damage_gate_pass": damage if isinstance(damage, bool) else None,
            "ghost_frac": result.get("ghost_frac"),
            "method": str(result.get("method") or ""),
            "damaged": damaged,
            "usable": bool(passed and not damaged),
            "needs_review": bool(damaged or not passed),
            "pass": passed}


def cleaned_copy_usable(image) -> bool:
    """May this image's cleaned copy be accepted/used in a brochure?
    False when the damage gate failed (erased objects) — the candidate
    stays visible for review but cannot be chosen. Integrator: enforce
    this in POST /api/images/{id}/use-cleaned (main.py) too."""
    if not getattr(image, "cleaned_path", None):
        return False
    if (getattr(image, "clean_error_code", "") or "") == "damaged_not_usable":
        return False
    gate = ((getattr(image, "wm_evidence", None) or {}).get("clean_gate")
            or {})
    if gate.get("damage_gate_pass") is False or gate.get("damaged") is True:
        return False
    if gate.get("usable") is False and gate.get("damaged") is True:
        return False
    return True


def brochure_photo_warnings(images) -> list[dict]:
    """Print-time warning flag: included photos that still carry a
    watermark (or an unusable damaged clean) when the brochure is made.
    The Create/preview screen must show these before printing/downloading.
    Resolved photos (accepted clean, accepted clean-original replacement,
    own branding, clean verdict) produce no warning."""
    out = []
    for im in images or []:
        if getattr(im, "included", True) is False:
            continue
        if (getattr(im, "wm_class", "") or "") == "own_branding":
            continue
        if (getattr(im, "clean_status", "") or "") == "cleaned":
            continue
        if (getattr(im, "replacement_status", "") or "") == "accepted":
            continue
        wm_status = getattr(im, "wm_status", "") or ""
        code = getattr(im, "clean_error_code", "") or ""
        if code == "damaged_not_usable":
            out.append({"image_id": getattr(im, "id", None),
                        "code": "damaged_clean_not_usable",
                        "message": ("A photo still has its watermark: the "
                                    "cleaned copy damaged the photo and "
                                    "cannot be used. Clean it again or "
                                    "replace it before printing.")})
        elif wm_status in ("watermarked", "manual_review"):
            out.append({"image_id": getattr(im, "id", None),
                        "code": "watermark_still_present",
                        "message": ("A photo in this brochure still has a "
                                    "logo/watermark. Clean it, replace it, "
                                    "or remove it before printing.")})
    return out


def _detect_and_clean(bgr, prefer: str, allow_clean: bool,
                      logo_template=None, detection=None):
    """Run detection; inpaint only when allow_clean. Returns dict with
    detected/confidence/coverage/regions/method/cleaned_bgr|None plus
    logo_found/logo_locations. When an old-logo template is given, the
    exact logo is searched first and the general detector then covers
    any other marks. Split out so tests can monkeypatch the confidence
    gate deterministically.
    """
    autodetect, core = _engine()
    # logo_template may be one template or a list of (name, template)
    # remove-templates (multi-logo teaching); normalise to a list.
    templates: list = []
    if logo_template is not None:
        raw = logo_template if isinstance(logo_template, list) \
            else [logo_template]
        for item in raw:
            templates.append(item[1] if isinstance(item, tuple) else item)
    if templates:
        from .watermark import logo_template as lt
        if not allow_clean:
            # Detection only: exact logos + general detector, nothing removed.
            import cv2 as _cv2
            import numpy as _np
            det = autodetect.detect_watermark_mask(bgr)
            logo_mask = _np.zeros(bgr.shape[:2], _np.uint8)
            regions: list = []
            locations: list = []
            logo_found = False
            logo_conf = 0.0
            for tpl in templates:
                res = lt.find_logo(bgr, tpl)
                if res.found:
                    logo_found = True
                    logo_conf = max(logo_conf, float(res.confidence))
                    logo_mask = _cv2.bitwise_or(logo_mask, res.removal_mask)
                    for loc in res.locations:
                        locations.append(loc)
                        regions.append(loc.as_dict())
            for r in det.regions:
                rd = r.as_dict()
                if not any(lt._box_iou((rd["x"], rd["y"], rd["w"], rd["h"]),
                                       (l.x, l.y, l.w, l.h)) > 0.45
                           for l in locations):
                    regions.append(rd)
            detected = bool(logo_found or det.detected)
            if logo_found and det.detected:
                logo_area = int(_cv2.countNonZero(logo_mask))
                extra = int(_cv2.countNonZero(_cv2.bitwise_and(
                    det.mask, _cv2.bitwise_not(logo_mask))))
                confidence = (logo_area * logo_conf
                              + extra * float(det.confidence)) / \
                    float(max(1, logo_area + extra))
                coverage = float(logo_area + extra) / float(det.mask.size)
            elif logo_found:
                confidence = logo_conf
                coverage = float(_cv2.countNonZero(logo_mask)) / \
                    float(logo_mask.size)
            else:
                confidence, coverage = float(det.confidence), float(det.coverage)
            return {"detected": detected, "confidence": float(confidence),
                    "coverage": float(coverage), "regions": regions,
                    "method": "none", "cleaned_bgr": None,
                    "verified_clean": None, "damage_gate_pass": None,
                    "logo_found": bool(logo_found),
                    "logo_locations": [l.as_dict() for l in locations]}
        # Remove each taught logo in turn; the general detector covers
        # any other marks on the final pass.
        cleaned = bgr
        detected_any = False
        logo_found = False
        gate_verified: list = []
        gate_damage: list = []
        gate_ghost: list[float] = []
        confidences: list[float] = []
        coverages: list[float] = []
        regions = []
        locations = []
        method = "fast"
        for i, tpl in enumerate(templates):
            last = i == len(templates) - 1
            cleaned, info = lt.remove_logo(
                cleaned, tpl, prefer=prefer, fallback_auto=last)
            if info.get("detected"):
                detected_any = True
                confidences.append(float(info.get("confidence", 0.0)))
                coverages.append(float(info.get("coverage", 0.0)))
                method = str(info.get("method", method))[:30]
            if info.get("detected"):
                gate_verified.append(info.get("verified_clean"))
                gate_damage.append(info.get("damage_gate_pass"))
                if info.get("ghost_frac") is not None:
                    gate_ghost.append(float(info["ghost_frac"]))
            if info.get("logo_found"):
                logo_found = True
            for r in info.get("regions", []):
                if r not in regions:
                    regions.append(r)
            locations.extend(info.get("logo_locations", []))
        return {"detected": bool(detected_any),
                "confidence": float(min(confidences)) if confidences else 0.0,
                "coverage": float(min(1.0, sum(coverages))),
                "regions": regions,
                "method": method,
                "cleaned_bgr": cleaned if detected_any else None,
                # Every pass must verify: one unverified/damaged pass
                # holds the whole clean back from auto-accept.
                "verified_clean": (all(v is True for v in gate_verified)
                                   if gate_verified else None),
                "damage_gate_pass": (all(v is not False for v in gate_damage)
                                     if gate_damage else None),
                "ghost_frac": max(gate_ghost) if gate_ghost else None,
                "logo_found": bool(logo_found),
                "logo_locations": locations}
    if not allow_clean:
        det = detection if detection is not None \
            else autodetect.detect_watermark_mask(bgr)
        return {"detected": bool(det.detected), "confidence": float(det.confidence),
                "coverage": float(det.coverage),
                "regions": [r.as_dict() for r in det.regions],
                "method": "none", "cleaned_bgr": None,
                "verified_clean": None, "damage_gate_pass": None,
                "logo_found": False, "logo_locations": []}
    if detection is not None:
        # Reuse the classification detection: clean_with_verify is the
        # same verified-clean path auto_remove_watermark uses.
        if not detection.detected:
            return {"detected": False, "confidence": 0.0, "coverage": 0.0,
                    "regions": [], "method": "none", "cleaned_bgr": None,
                    "verified_clean": None, "damage_gate_pass": None,
                    "logo_found": False, "logo_locations": []}
        cleaned, vinfo = core.clean_with_verify(bgr, detection,
                                                prefer=prefer)
        info = detection.as_dict()
        info.update(vinfo)
        return {"detected": True,
                "confidence": float(info.get("confidence", 0.0)),
                "coverage": float(info.get("coverage", 0.0)),
                "regions": info.get("regions", []),
                "method": str(info.get("method", "fast")),
                "cleaned_bgr": cleaned,
                "verified_clean": info.get("verified_clean"),
                "damage_gate_pass": info.get("damage_gate_pass"),
                "ghost_frac": info.get("ghost_frac"),
                "logo_found": False, "logo_locations": []}
    cleaned, info = core.auto_remove_watermark(bgr, prefer=prefer)
    return {"detected": bool(info.get("detected", False)),
            "confidence": float(info.get("confidence", 0.0)),
            "coverage": float(info.get("coverage", 0.0)),
            "regions": info.get("regions", []),
            "method": str(info.get("method", "fast")),
            "cleaned_bgr": cleaned if info.get("detected") else None,
            "verified_clean": info.get("verified_clean"),
            "damage_gate_pass": info.get("damage_gate_pass"),
            "ghost_frac": info.get("ghost_frac"),
            "logo_found": False, "logo_locations": []}


def _call_detect_and_clean(bgr, prefer, allow_clean, logo_template,
                           detection):
    """Call _detect_and_clean, passing optional kwargs only when the
    (possibly monkeypatched, in tests) callable accepts them."""
    import inspect
    kwargs = {}
    try:
        params = inspect.signature(_detect_and_clean).parameters
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD
                             for p in params.values())
        if accepts_kwargs or "logo_template" in params:
            kwargs["logo_template"] = logo_template
        if accepts_kwargs or "detection" in params:
            kwargs["detection"] = detection
    except (TypeError, ValueError):
        kwargs = {"logo_template": logo_template, "detection": detection}
    return _detect_and_clean(bgr, prefer, allow_clean, **kwargs)


def _load_bgr(path: Path):
    import cv2
    data = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if data is None:
        raise ValueError(f"Could not read image file: {path.name}")
    return data


def _atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Write via a unique temp file + os.replace: a concurrent reader
    (brochure render, before/after preview) sees the old file or the
    new file whole, never a half-written one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _save_cleaned(cleaned_bgr, src_path: Path) -> tuple[Path, Path]:
    """Write cleaned copy + thumb alongside the original. Returns paths.
    Atomic (temp + replace) so before/after readers never race a
    half-written cleaned file."""
    import io as _io
    from PIL import Image
    import cv2
    stem = src_path.stem
    cleaned_path = src_path.with_name(f"{stem}-cleaned.jpg")
    thumb_path = src_path.with_name(f"{stem}-cleaned-thumb.jpg")
    ok, buf = cv2.imencode(".jpg", cleaned_bgr,
                           [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("Could not write the cleaned image.")
    _atomic_write_bytes(cleaned_path, buf.tobytes())
    rgb = cv2.cvtColor(cleaned_bgr, cv2.COLOR_BGR2RGB)
    thumb = Image.fromarray(rgb)
    thumb.thumbnail((480, 480))
    tbuf = _io.BytesIO()
    thumb.save(tbuf, "JPEG", quality=80)
    _atomic_write_bytes(thumb_path, tbuf.getvalue())
    return cleaned_path, thumb_path


def _rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(config.DATA_DIR.resolve()))


def _abs(rel_path: str, org_id: str | None = None) -> Path:
    """Resolve a stored relative path, contained to the data dir (and to
    the owning org's folder when org_id is known). Stored paths come from
    settings/DB rows; a poisoned value (../../etc, another org's folder)
    must never be read or unlinked. Raises ValueError on escape."""
    base = (config.DATA_DIR / "orgs" / org_id).resolve() if org_id \
        else config.DATA_DIR.resolve()
    path = (config.DATA_DIR / str(rel_path)).resolve()
    if path != base and base not in path.parents:
        raise ValueError("Stored file path is outside its organization folder.")
    return path


def _abs_exists(rel_path, org_id: str | None = None) -> bool:
    try:
        return bool(rel_path) and _abs(rel_path, org_id).exists()
    except Exception:
        return False


def invalidate_rendered(db, property_id: str | None = None,
                        profile_id: str | None = None,
                        org_id: str | None = None,
                        brochure_id: str | None = None) -> int:
    """Clear rendered outputs of brochures affected by a mutation, so a
    stale PDF/preview is never served after image/profile/branding/
    enhance/clean changes. Caller commits."""
    q = select(models.Brochure)
    if brochure_id:
        q = q.where(models.Brochure.id == brochure_id)
    if property_id:
        q = q.where(models.Brochure.property_id == property_id)
    if profile_id:
        q = q.where(models.Brochure.profile_id == profile_id)
    if org_id:
        q = q.where(models.Brochure.org_id == org_id)
    n = 0
    for b in db.scalars(q).all():
        if b.rendered:
            # Keep render hashes so download can warn if content changed
            # since the preview; drop only the rendered files.
            hashes = (b.rendered or {}).get("_hashes")
            b.rendered = {"_hashes": hashes} if isinstance(hashes, dict) and hashes else {}
            n += 1
    return n


# --------------------------------------------------------------------------
# "Remove my old logo" template (Track C): per-org storage + status.
# Config lives in org_settings JSON (watermark.old_logo); the normalised
# transparent template PNG lives at orgs/<org>/old-logo/old-logo.png.
# --------------------------------------------------------------------------
_OLD_LOGO_DEFAULTS = {"enabled": False, "logo_path": "", "logo_hash": "",
                      "source": "", "width": 0, "height": 0,
                      "updated_at": ""}
_LOGO_TEMPLATE_CACHE: dict = {}


def _settings_row(db, org_id):
    row = db.get(models.Settings, org_id)
    if row is None:
        row = models.Settings(org_id=org_id, data={})
        db.add(row)
        db.commit()
    return row


def old_logo_settings(db, org_id: str) -> dict:
    row = db.get(models.Settings, org_id)
    data = (row.data or {}) if row else {}
    cfg = {**_OLD_LOGO_DEFAULTS,
           **(((data.get("watermark") or {}).get("old_logo")) or {})}
    return cfg


def _save_old_logo_settings(db, org_id: str, patch: dict) -> dict:
    row = _settings_row(db, org_id)
    data = dict(row.data or {})
    wm_cfg = dict(data.get("watermark") or {})
    cfg = {**_OLD_LOGO_DEFAULTS, **(wm_cfg.get("old_logo") or {}), **patch}
    wm_cfg["old_logo"] = cfg
    data["watermark"] = wm_cfg
    row.data = data
    db.commit()
    return cfg


def old_logo_status(db, org_id: str) -> dict:
    cfg = old_logo_settings(db, org_id)
    has_logo = _abs_exists(cfg.get("logo_path"), org_id)
    # Multi-template view: every remove-template (primary old logo +
    # taught platform marks) and every own-branding keep mark.
    templates, own_marks = [], []
    try:
        for m in taught_marks(db, org_id):
            entry = {"id": m.get("id"), "name": m.get("name"),
                     "kind": m.get("kind"), "source": m.get("source", ""),
                     "logo_hash": m.get("logo_hash", "")}
            if m.get("kind") == "own":
                own_marks.append(entry)
            else:
                templates.append(entry)
    except Exception:
        pass
    return {
        "enabled": bool(cfg.get("enabled")) and has_logo,
        "has_logo": has_logo,
        "logo_url": "/api/watermark/old-logo/file" if has_logo else None,
        "logo_hash": cfg.get("logo_hash", ""),
        "source": cfg.get("source", ""),
        "width": int(cfg.get("width") or 0),
        "height": int(cfg.get("height") or 0),
        "updated_at": cfg.get("updated_at", ""),
        "engine_available": engine_available(),
        "templates": templates,
        "template_count": len(templates),
        "own_marks": own_marks,
    }


def store_old_logo(db, user, template, source: str) -> dict:
    """Save a normalised logo template for this org and enable it.

    Multi-template teaching (Track E/F): the primary old-logo slot
    keeps its one-template contract, and every taught remove-template
    also lives in the taught-marks store. An upload replaces the
    old-logo-sourced taught set with the new primary; an extract
    ("take logo from a photo") adds another remove-template, so
    several old logos can be taught one photo at a time.
    """
    dest_dir = config.DATA_DIR / "orgs" / user.org_id / "old-logo"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "old-logo.png"
    dest.write_bytes(template.to_png_bytes())
    cfg = _save_old_logo_settings(db, user.org_id, {
        "enabled": True, "logo_path": _rel(dest),
        "logo_hash": template.content_hash(), "source": source,
        "width": template.width, "height": template.height,
        "updated_at": now().isoformat()})
    _LOGO_TEMPLATE_CACHE[cfg["logo_hash"]] = template
    try:
        if source == "extract":
            n = 1 + sum(1 for m in taught_marks(db, user.org_id)
                        if m.get("source") == "old_logo")
            store_taught_mark(db, user, template, f"old_logo_{n}",
                              "platform", source="old_logo")
        else:
            remove_taught_marks_by_source(db, user.org_id, "old_logo")
            store_taught_mark(db, user, template, "old_logo",
                              "platform", source="old_logo")
    except Exception:
        pass  # primary template is saved; taught sync is best-effort
    return old_logo_status(db, user.org_id)


def set_old_logo_enabled(db, user, enabled: bool) -> dict:
    _save_old_logo_settings(db, user.org_id, {"enabled": bool(enabled)})
    return old_logo_status(db, user.org_id)


def delete_old_logo(db, user) -> dict:
    cfg = old_logo_settings(db, user.org_id)
    if cfg.get("logo_path"):
        try:
            _abs(cfg["logo_path"], user.org_id).unlink(missing_ok=True)
        except Exception:
            pass
    _LOGO_TEMPLATE_CACHE.pop(cfg.get("logo_hash", ""), None)
    _save_old_logo_settings(db, user.org_id, {
        "enabled": False, "logo_path": "", "logo_hash": "", "source": "",
        "width": 0, "height": 0, "updated_at": now().isoformat()})
    try:
        remove_taught_marks_by_source(db, user.org_id, "old_logo")
    except Exception:
        pass
    return old_logo_status(db, user.org_id)


def load_old_logo_template(db, org_id: str):
    """(template|None, logo_hash) for cleaning; None when disabled/absent."""
    cfg = old_logo_settings(db, org_id)
    if not cfg.get("enabled") or not cfg.get("logo_path"):
        return None, ""
    if not _abs_exists(cfg["logo_path"], org_id):
        return None, ""
    path = _abs(cfg["logo_path"], org_id)
    logo_hash = cfg.get("logo_hash", "")
    cached = _LOGO_TEMPLATE_CACHE.get(logo_hash)
    if cached is not None:
        return cached, logo_hash
    from .watermark import logo_template as lt
    template = lt.load_logo(path)
    logo_hash = logo_hash or template.content_hash()
    _LOGO_TEMPLATE_CACHE[logo_hash] = template
    return template, logo_hash


# --------------------------------------------------------------------------
# Track E: classification profile (templates), taught marks, enhancement
# settings, replacement search, checker counts.
# --------------------------------------------------------------------------
_ENHANCE_DEFAULTS = {"enabled": False,
                     "options": {"exif": True, "exposure": True,
                                 "denoise": True, "sharpen": True}}
_TEMPLATE_FILE_CACHE: dict = {}


def _load_template_file(path: Path):
    """LogoTemplate for a stored logo file, cached by content hash."""
    try:
        data = path.read_bytes()
    except Exception:
        return None
    key = content_hash_of(data)
    cached = _TEMPLATE_FILE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from .watermark import logo_template as lt
        tpl = lt.load_logo(data)
    except Exception:
        return None
    if len(_TEMPLATE_FILE_CACHE) > 32:
        _TEMPLATE_FILE_CACHE.clear()
    _TEMPLATE_FILE_CACHE[key] = tpl
    return tpl


def taught_marks(db, org_id: str) -> list[dict]:
    row = db.get(models.Settings, org_id)
    data = (row.data or {}) if row else {}
    marks = ((data.get("watermark") or {}).get("taught_marks")) or []
    return [dict(m) for m in marks if isinstance(m, dict)]


def _save_taught_marks(db, org_id: str, marks: list[dict]) -> list[dict]:
    row = _settings_row(db, org_id)
    data = dict(row.data or {})
    wm_cfg = dict(data.get("watermark") or {})
    wm_cfg["taught_marks"] = marks
    data["watermark"] = wm_cfg
    row.data = data
    db.commit()
    return marks


def store_taught_mark(db, user, template, name: str, kind: str,
                      source: str = "taught") -> dict:
    """Save a user-taught mark: kind 'own' ("this is mine") or
    'platform' ("this is a watermark to remove"). Several marks of
    each kind can be stored per organization."""
    import uuid as _uuid
    mark_id = _uuid.uuid4().hex[:16]
    dest_dir = config.DATA_DIR / "orgs" / user.org_id / "taught-marks"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{mark_id}.png"
    dest.write_bytes(template.to_png_bytes())
    mark = {"id": mark_id, "name": (name or "mark")[:80],
            "kind": "own" if kind == "own" else "platform",
            "source": source,
            "logo_path": _rel(dest), "logo_hash": template.content_hash(),
            "width": template.width, "height": template.height,
            "created_at": now().isoformat()}
    marks = taught_marks(db, user.org_id)
    for existing in marks:
        if existing.get("kind") == mark["kind"] \
                and existing.get("logo_hash") == mark["logo_hash"]:
            dest.unlink(missing_ok=True)
            return existing
    if len(marks) >= 50:
        dest.unlink(missing_ok=True)
        raise ValueError(
            "Too many taught marks are saved. Remove an old mark first.")
    marks.append(mark)
    _save_taught_marks(db, user.org_id, marks)
    return mark


def remove_taught_marks_by_source(db, org_id: str, source: str) -> int:
    marks = taught_marks(db, org_id)
    kept, removed = [], 0
    for m in marks:
        if m.get("source") == source:
            removed += 1
            if m.get("logo_path"):
                try:
                    _abs(m["logo_path"], org_id).unlink(missing_ok=True)
                except Exception:
                    pass
        else:
            kept.append(m)
    if removed:
        _save_taught_marks(db, org_id, kept)
    return removed


def delete_taught_mark(db, user, mark_id: str) -> bool:
    marks = taught_marks(db, user.org_id)
    kept = []
    removed = False
    for m in marks:
        if m.get("id") == mark_id:
            removed = True
            if m.get("logo_path"):
                try:
                    _abs(m["logo_path"], user.org_id).unlink(missing_ok=True)
                except Exception:
                    pass
        else:
            kept.append(m)
    if removed:
        _save_taught_marks(db, user.org_id, kept)
    return removed


def enhance_settings(db, org_id: str) -> dict:
    row = db.get(models.Settings, org_id)
    data = (row.data or {}) if row else {}
    cfg = ((data.get("watermark") or {}).get("enhance")) or {}
    out = {"enabled": bool(cfg.get("enabled", False)),
           "options": {**_ENHANCE_DEFAULTS["options"],
                       **(cfg.get("options") or {})}}
    return out


def save_enhance_settings(db, user, enabled: bool,
                          options: dict | None = None) -> dict:
    row = _settings_row(db, user.org_id)
    data = dict(row.data or {})
    wm_cfg = dict(data.get("watermark") or {})
    cfg = {"enabled": bool(enabled),
           "options": {**_ENHANCE_DEFAULTS["options"], **(options or {})}}
    wm_cfg["enhance"] = cfg
    data["watermark"] = wm_cfg
    row.data = data
    db.commit()
    return cfg


def load_platform_templates(db, org_id: str):
    """All remove-templates for an org: ( [(name, LogoTemplate)], hash ).

    Primary old logo (when enabled) plus taught platform marks;
    old-logo-sourced taught marks follow the old-logo enable toggle,
    independently taught marks are always active. Deduplicated by
    content hash. The combined hash keys the clean cache.
    """
    templates: list[tuple[str, object]] = []
    seen: set[str] = set()
    old_enabled = False
    try:
        tpl, logo_hash = load_old_logo_template(db, org_id)
        if tpl is not None:
            old_enabled = True
            templates.append(("old_logo", tpl))
            seen.add(logo_hash or tpl.content_hash())
    except Exception:
        pass
    for mark in taught_marks(db, org_id):
        if mark.get("kind") != "platform":
            continue
        if mark.get("source") == "old_logo" and not old_enabled:
            continue
        if (mark.get("logo_hash") or "") in seen:
            continue
        path = _abs(mark["logo_path"], org_id) \
            if _abs_exists(mark.get("logo_path"), org_id) else None
        tpl = _load_template_file(path) if path else None
        if tpl is None:
            continue
        h = mark.get("logo_hash") or tpl.content_hash()
        if h in seen:
            continue
        seen.add(h)
        templates.append((mark.get("name") or "taught_mark", tpl))
    combined = content_hash_of(
        "|".join(sorted(seen)).encode()) if seen else ""
    return templates, combined


def build_org_profile(db, image) -> dict:
    """Classification profile for one image: platform templates (old
    logo + taught watermark marks), own templates (company-profile
    logos + taught own marks), own names, source site."""
    platform_templates, _combined = load_platform_templates(
        db, image.org_id)
    own_templates = []
    _seen_own: set[str] = set()
    for mark in taught_marks(db, image.org_id):
        if mark.get("kind") != "own":
            continue
        if (mark.get("logo_hash") or "") in _seen_own:
            continue
        path = _abs(mark["logo_path"], image.org_id) \
            if _abs_exists(mark.get("logo_path"), image.org_id) else None
        tpl = _load_template_file(path) if path else None
        if tpl is None:
            continue
        _seen_own.add(mark.get("logo_hash") or tpl.content_hash())
        own_templates.append((mark.get("name") or "taught_mark", tpl))
    own_names = []
    try:
        profiles = db.scalars(select(models.CompanyProfile).where(
            models.CompanyProfile.org_id == image.org_id)).all()
        for prof in profiles:
            if (prof.name or "").strip():
                own_names.append(prof.name.strip())
            if prof.logo_path and _abs_exists(prof.logo_path, image.org_id):
                path = _abs(prof.logo_path, image.org_id)
                tpl = _load_template_file(path)
                if tpl is not None:
                    own_templates.append(
                        (f"profile:{prof.name or prof.id[:6]}", tpl))
    except Exception:
        pass
    return {"platform_templates": platform_templates,
            "own_templates": own_templates,
            "own_names": own_names,
            "source_site": getattr(image, "source_site", "") or ""}


def classify_and_store(db, image, bgr) -> dict:
    """Run classification and persist wm_* fields on the image.

    A user verdict (wm_user_set, from the checker UI's keep-teach /
    watermark-teach actions) wins: evidence is refreshed but the
    stored status/class/confidence are kept.
    """
    from .watermark import classify as wm_classify
    from .watermark import autodetect as _ad
    detection = _ad.detect_watermark_mask(bgr)
    result = wm_classify.classify_image(
        bgr, build_org_profile(db, image), detection=detection)
    result["_detection"] = detection
    image.wm_evidence = result["evidence"]
    image.wm_checked_at = now()
    if getattr(image, "wm_user_set", False) and (image.wm_status or ""):
        db.commit()
        return {"status": image.wm_status, "class": image.wm_class or "none",
                "confidence": float(image.wm_confidence or 0.0),
                "evidence": result["evidence"], "user_set": True,
                "_detection": detection}
    image.wm_status = result["status"]
    image.wm_class = result["class"]
    image.wm_confidence = float(result["confidence"])
    db.commit()
    return result


def _save_enhanced(enhanced_bgr, src_path: Path) -> tuple[Path, Path]:
    from PIL import Image
    import cv2
    stem = src_path.stem
    # Strip copy suffixes so the enhanced name stays stable per photo.
    for suffix in ("-cleaned", "-replacement"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    out_path = src_path.with_name(f"{stem}-enhanced.jpg")
    thumb_path = src_path.with_name(f"{stem}-enhanced-thumb.jpg")
    ok = cv2.imwrite(str(out_path), enhanced_bgr,
                     [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("Could not write the enhanced image.")
    rgb = cv2.cvtColor(enhanced_bgr, cv2.COLOR_BGR2RGB)
    thumb = Image.fromarray(rgb)
    thumb.thumbnail((480, 480))
    thumb.save(thumb_path, "JPEG", quality=80)
    return out_path, thumb_path


def refresh_enhanced(db, image, force: bool = False) -> bool:
    """(Re)make the enhanced brochure copy when the org toggle is on.

    Returns True when an enhanced copy is current. With the toggle
    off, any stale enhanced copy is detached (fields cleared) so the
    brochure falls back to the base image.
    """
    cfg = enhance_settings(db, image.org_id)
    base = base_rel_path(image)
    override = getattr(image, "enhance_override", None)
    enabled = cfg["enabled"] if override is None else bool(override)
    if not enabled:
        if image.enhanced_path:
            image.enhanced_path = None
            image.enhanced_thumb_path = None
            image.enhance_applied = []
            image.enhance_base = ""
            invalidate_rendered(db, property_id=image.property_id)
            db.commit()
        return False
    if not force and image.enhanced_path \
            and (image.enhance_base or "") == base \
            and _abs_exists(image.enhanced_path, image.org_id):
        return True
    if not _abs_exists(base, image.org_id):
        return False
    src_path = _abs(base, image.org_id)
    if not src_path.exists():
        return False
    from .watermark import enhance as wm_enhance
    bgr = _load_bgr(src_path)
    orientation = wm_enhance.read_exif_orientation(src_path)
    out, applied = wm_enhance.enhance_image(
        bgr, cfg["options"], exif_orientation=orientation)
    out_path, thumb_path = _save_enhanced(out, src_path)
    image.enhanced_path = _rel(out_path)
    image.enhanced_thumb_path = _rel(thumb_path)
    image.enhance_applied = applied
    image.enhance_base = base
    invalidate_rendered(db, property_id=image.property_id)
    db.commit()
    return True


def brochure_image_rel_path(db, image, enhance_on: bool) -> str:
    """Image path for one brochure render, honouring the brochure's
    enhancement choice (generating the enhanced copy on demand).
    A per-image override (checker UI toggle) wins over both."""
    override = getattr(image, "enhance_override", None)
    if override is not None:
        enhance_on = bool(override)
    if not enhance_on:
        return base_rel_path(image)
    base = base_rel_path(image)
    if image.enhanced_path and (image.enhance_base or "") == base \
            and _abs_exists(image.enhanced_path, image.org_id):
        return image.enhanced_path
    try:
        cfg = enhance_settings(db, image.org_id)
        src_path = _abs(base, image.org_id)
        if not src_path.exists():
            return base
        from .watermark import enhance as wm_enhance
        bgr = _load_bgr(src_path)
        out, applied = wm_enhance.enhance_image(
            bgr, cfg["options"],
            exif_orientation=wm_enhance.read_exif_orientation(src_path))
        out_path, thumb_path = _save_enhanced(out, src_path)
        image.enhanced_path = _rel(out_path)
        image.enhanced_thumb_path = _rel(thumb_path)
        image.enhance_applied = applied
        image.enhance_base = base
        db.commit()
        return image.enhanced_path
    except Exception:
        return base


def search_replacement(db, image, bgr) -> dict | None:
    """Look for a clean original of this photo among the property's
    other photos. Stores an 'offered' state when a candidate clears
    the match gates; never auto-accepts."""
    from .watermark import replace_match
    siblings = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.org_id == image.org_id,
        models.PropertyImage.property_id == image.property_id,
        models.PropertyImage.id != image.id)).all()
    # Rank by stored perceptual hash first and load only the closest
    # few full-size arrays: loading every sibling at once used
    # hundreds of MB on properties with many large photos.
    from .images import phash_distance as _phash_distance
    ranked = []
    for sib in siblings:
        # A sibling that itself carries a watermark is not an original.
        if (getattr(sib, "wm_status", "") or "") == "watermarked":
            continue
        if not _abs_exists(sib.original_path or sib.file_path, image.org_id):
            continue
        dist = _phash_distance(image.phash, sib.phash) \
            if getattr(image, "phash", "") and getattr(sib, "phash", "") else 64
        ranked.append((dist, sib))
    ranked.sort(key=lambda t: t[0])
    candidates = []
    for _dist, sib in ranked[:6]:
        path = _abs(sib.original_path or sib.file_path, image.org_id)
        try:
            candidates.append((sib.id, _load_bgr(path)))
        except Exception:
            continue
    if not candidates:
        return None
    match = replace_match.match_original(bgr, candidates)
    image.replacement_checked_at = now()
    if match["offer"]:
        image.replacement_status = "offered"
        image.replacement_confidence = float(match["confidence"])
        image.replacement_source = f"image:{match['candidate_id']}"
    elif match["reason"] == "aspect_mismatch":
        image.replacement_status = "aspect_mismatch"
        image.replacement_confidence = float(match["confidence"])
        image.replacement_source = f"image:{match['candidate_id']}"
    db.commit()
    return match


def accept_replacement(db, image, candidate_bgr, candidate_bytes: bytes,
                       source: str, candidate_ext: str = ".jpg") -> dict:
    """Verify + store a replacement original. Returns the match dict.

    The candidate must (a) match this photo (hash/structure/shape),
    (b) itself classify clean — a watermarked or manual-review
    candidate is refused, never swapped in as the "clean original" —
    and (c) is re-encoded through process_image so EXIF/GPS metadata
    from the uploaded file never rides along into brochures/exports.
    """
    from .watermark import replace_match
    src_path = _abs(image.file_path, image.org_id)
    bgr = _load_bgr(src_path)
    match = replace_match.match_original(bgr, [(source, candidate_bgr)])
    image.replacement_checked_at = now()
    image.replacement_confidence = float(match["confidence"])
    image.replacement_source = source
    if not match["offer"]:
        image.replacement_status = ("aspect_mismatch"
                                    if match["reason"] == "aspect_mismatch"
                                    else "no_match")
        db.commit()
        return match
    # (b) The candidate itself must be verified clean.
    try:
        from .watermark import classify as wm_classify
        verdict = wm_classify.classify_image(
            candidate_bgr, build_org_profile(db, image))
    except Exception:
        verdict = {"status": "manual_review", "class": "uncertain",
                   "confidence": 0.0}
    match["candidate_status"] = verdict.get("status")
    match["candidate_class"] = verdict.get("class")
    if verdict.get("status") != "clean":
        match["offer"] = False
        match["reason"] = ("candidate_watermarked"
                           if verdict.get("status") == "watermarked"
                           else "candidate_manual_review")
        image.replacement_status = "rejected"
        db.commit()
        return match
    # (c) Re-encode (EXIF stripped, format validated) via process_image.
    from .images import process_image
    try:
        result = process_image(candidate_bytes, src_path.parent,
                               f"{src_path.stem}-replacement")
    except ValueError:
        match["offer"] = False
        match["reason"] = "candidate_unreadable"
        image.replacement_status = "rejected"
        db.commit()
        return match
    image.replacement_path = _rel(result["original"])
    image.replacement_thumb_path = _rel(result["thumb"])
    image.replacement_status = "accepted"
    invalidate_rendered(db, property_id=image.property_id)
    db.commit()
    try:
        refresh_enhanced(db, image, force=True)
    except Exception:
        pass
    return match


def checker_counts(images) -> dict:
    """Checker summary counts over a list of PropertyImage rows."""
    counts = {"total": 0, "clean": 0, "watermarked": 0,
              "manual_review": 0, "own_branding": 0, "unchecked": 0,
              "replacement_needed": 0, "replacement_offered": 0,
              "replaced": 0, "cleaned": 0, "pending": 0}
    for im in images:
        counts["total"] += 1
        status = getattr(im, "wm_status", "") or ""
        if status == "clean":
            counts["clean"] += 1
        elif status == "watermarked":
            counts["watermarked"] += 1
        elif status == "manual_review":
            counts["manual_review"] += 1
        else:
            counts["unchecked"] += 1
        if (getattr(im, "wm_class", "") or "") == "own_branding":
            counts["own_branding"] += 1
        if replacement_needed(im):
            counts["replacement_needed"] += 1
        rs = getattr(im, "replacement_status", "") or ""
        if rs == "offered":
            counts["replacement_offered"] += 1
        elif rs == "accepted":
            counts["replaced"] += 1
        cs = getattr(im, "clean_status", "") or ""
        if cs == "cleaned":
            counts["cleaned"] += 1
        elif cs in ("pending", "cleaning"):
            counts["pending"] += 1
    return counts


# --------------------------------------------------------------------------
# Job enqueue / execution
# --------------------------------------------------------------------------
_SETTLED_CLEAN = ("none", "cleaned", "flagged", "kept_original", "failed")


def _active_clean_jobs(db, image):
    return [j for j in db.scalars(select(models.Job).where(
        models.Job.org_id == image.org_id, models.Job.kind == "clean",
        models.Job.status.in_(("queued", "running")))).all()
        if (j.payload or {}).get("image_id") == image.id]


def enqueue_clean(db, user, image, prefer: str | None = None,
                  force: bool = False) -> models.Job | None:
    """Queue a background clean job for one image.

    Duplicate enqueue returns the already queued/running job (so the
    caller always gets a real job_id to poll/cancel, never a stale
    None). A non-forced (automatic) enqueue never overrides a settled
    user choice (cleaned / kept_original). The pre-job status is kept
    in the payload so cancel can restore it instead of leaving the
    photo stuck in pending/cleaning."""
    for existing in _active_clean_jobs(db, image):
        if existing.cancel_requested and existing.status == "running":
            continue  # dying job: queue a fresh one behind it
        if image.clean_status not in ("pending", "cleaning"):
            image.clean_status = "pending"
            image.clean_updated_at = now()
            db.commit()
        return existing
    if not force and image.clean_status in ("cleaned", "kept_original"):
        return None
    prev = image.clean_status if image.clean_status in _SETTLED_CLEAN \
        else "none"
    job = models.Job(org_id=image.org_id, user_id=getattr(user, "id", None),
                     kind="clean", message="Queued for watermark check",
                     payload={"image_id": image.id, "prefer": prefer or "auto",
                              "force": bool(force), "prev_status": prev})
    image.clean_status = "pending"
    image.clean_progress = 0.0
    image.clean_error = ""
    image.clean_error_code = ""
    image.clean_updated_at = now()
    db.add(job)
    db.commit()
    return job


def _restored_status(image, prev: str | None) -> str:
    """Status to show after a cancelled clean: the pre-job choice when
    it is still valid, else a settled fallback (never pending)."""
    if prev == "cleaned" and getattr(image, "cleaned_path", None) \
            and cleaned_copy_usable(image) and rights_allow_clean(image):
        return "cleaned"
    if prev in ("kept_original", "flagged", "failed", "none"):
        return prev
    if getattr(image, "cleaned_path", None):
        return "flagged"
    return "none"


def reset_after_cancel(db, job) -> bool:
    """A cancelled clean job must not leave its photo in
    pending/cleaning (the UI would poll forever). Restores the
    pre-job status unless a newer clean job is already queued for
    the same photo. Caller commits (this commits too, for the
    runner's InterruptedError path)."""
    image_id = (job.payload or {}).get("image_id")
    if not image_id:
        return False
    image = db.get(models.PropertyImage, image_id)
    if image is None or image.org_id != job.org_id:
        return False
    others = [j for j in _active_clean_jobs(db, image)
              if j.id != job.id and not j.cancel_requested]
    if others:
        if image.clean_status not in ("pending", "cleaning"):
            image.clean_status = "pending"
            image.clean_updated_at = now()
            db.commit()
        return False
    if image.clean_status in ("pending", "cleaning"):
        image.clean_status = _restored_status(
            image, (job.payload or {}).get("prev_status"))
        image.clean_progress = 1.0 if image.clean_status != "none" else 0.0
        image.clean_updated_at = now()
        invalidate_rendered(db, property_id=image.property_id)
        db.commit()
        return True
    return False


def cancel_clean_for_image(db, image) -> models.Job | None:
    """Cancel queued/running clean jobs for one image and reset its
    status immediately (queued) or flag it for the runner (running;
    status reset now too so polling settles, the job's own commit
    guard re-checks cancel before writing any result)."""
    jobs = _active_clean_jobs(db, image)
    job = jobs[-1] if jobs else None
    for j in jobs:
        j.cancel_requested = True
        if j.status == "queued":
            j.status = "cancelled"
            j.message = "Cancelled"
    db.commit()
    if job is not None:
        reset_after_cancel(db, job)
    elif image.clean_status in ("pending", "cleaning"):
        # Stale pending with no job behind it: settle it honestly.
        image.clean_status = _restored_status(image, None)
        image.clean_progress = 0.0
        image.clean_updated_at = now()
        db.commit()
    return job


def _fresh_state(db, image_id, job_id=None) -> dict:
    """Committed DB state for image (+job), read on a side session so
    mid-job rights revocation / user choice / cancel made by another
    request is seen before this job commits its result."""
    from sqlalchemy.orm import Session as _Session
    out = {}
    try:
        with _Session(bind=db.get_bind()) as side:
            im = side.get(models.PropertyImage, image_id)
            if im is not None:
                out["rights_allow"] = rights_allow_clean(im)
                out["clean_status"] = im.clean_status or "none"
                out["clean_updated_at"] = im.clean_updated_at
            if job_id:
                j = side.get(models.Job, job_id)
                out["cancel_requested"] = bool(j and j.cancel_requested)
    except Exception:
        pass
    return out


def _user_choice_since(fresh: dict, marker) -> str | None:
    """A keep-original / use-cleaned choice made after this job
    started wins over the job's own verdict."""
    status = fresh.get("clean_status")
    updated = fresh.get("clean_updated_at")
    if status in ("kept_original", "cleaned") and updated is not None \
            and marker is not None:
        u = updated if updated.tzinfo else updated.replace(
            tzinfo=timezone.utc)
        m = marker if marker.tzinfo else marker.replace(
            tzinfo=timezone.utc)
        if u > m:
            return status
    return None


def manual_brush_clean(db, image, strokes, prefer: str = "auto") -> dict:
    """Clean exactly the area the user painted (normalized strokes:
    [{points: [[x, y], ...], radius}], coords 0..1 of the working
    photo). Rights are re-checked by the caller AND here before
    commit. The original/working files are never overwritten; the
    result is a flagged candidate for human accept (never claimed
    verified-clean). Raises ValueError with a stable code prefix."""
    if not rights_allow_clean(image):
        raise ValueError("rights_needed")
    if not strokes or not isinstance(strokes, list) or len(strokes) > 200:
        raise ValueError("bad_strokes")
    src_path = _abs(image.file_path, image.org_id)
    if not src_path.exists():
        raise ValueError("file_missing")
    bgr = _load_bgr(src_path)
    h, w = bgr.shape[:2]
    import cv2
    import numpy as np
    mask = np.zeros((h, w), dtype=np.uint8)
    total_points = 0
    for stroke in strokes:
        pts = (stroke or {}).get("points") or []
        radius = float((stroke or {}).get("radius") or 0.04)
        if not pts or len(pts) > 2000 or not (0.003 <= radius <= 0.25):
            raise ValueError("bad_strokes")
        total_points += len(pts)
        if total_points > 20000:
            raise ValueError("bad_strokes")
        px = []
        for p in pts:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValueError("bad_strokes")
            x, y = float(p[0]), float(p[1])
            if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
                raise ValueError("bad_strokes")
            px.append((int(min(max(x, 0.0), 1.0) * (w - 1)),
                       int(min(max(y, 0.0), 1.0) * (h - 1))))
        r = max(1, int(radius * w))
        for a, b in zip(px, px[1:]):
            cv2.line(mask, a, b, 255, thickness=2 * r, lineType=cv2.LINE_AA)
        for a in px[:: max(1, len(px) // 50)]:
            cv2.circle(mask, a, r, 255, thickness=-1)
    coverage = float((mask > 0).mean())
    if coverage <= 0:
        raise ValueError("bad_strokes")
    if coverage > 0.60:
        raise ValueError("brush_too_large")
    from .watermark import core as wm_core
    method = "telea"
    cleaned = None
    if prefer in ("auto", "ai"):
        try:
            from .watermark import ai as wm_ai
            if wm_ai.ai_status().get("model_ready"):
                cleaned = wm_core.remove_watermark(
                    bgr, mask, method="ai-best", dilate=2)
                method = "ai"
        except Exception:
            cleaned = None
    if cleaned is None:
        cleaned = wm_core.remove_watermark(bgr, mask, method="telea",
                                           dilate=2)
        method = "manual"
    else:
        method = "manual_ai"
    cleaned_path, thumb_path = _save_cleaned(cleaned, src_path)
    # Re-check rights before commit: a revoke during inpainting must
    # not produce an accepted/usable clean.
    fresh = _fresh_state(db, image.id)
    image.cleaned_path = _rel(cleaned_path)
    image.cleaned_thumb_path = _rel(thumb_path)
    image.clean_method = method
    image.clean_coverage = round(coverage, 4)
    image.clean_regions = [{"type": "manual_brush",
                            "coverage": round(coverage, 4)}]
    image.clean_cached = False
    ev = dict(image.wm_evidence or {})
    ev["clean_gate"] = {"verified_clean": None, "damage_gate_pass": None,
                        "damaged": False, "usable": True,
                        "needs_review": True, "manual": True,
                        "method": method}
    image.wm_evidence = ev
    if fresh.get("rights_allow") is False:
        image.clean_status = "flagged"
        image.clean_error_code = "rights_needed"
        image.clean_error = RIGHTS_NOTICE
    else:
        image.clean_status = "flagged"
        image.clean_error_code = "manual_review"
        image.clean_error = MANUAL_REVIEW_MSG
    image.clean_progress = 1.0
    image.clean_updated_at = now()
    invalidate_rendered(db, property_id=image.property_id)
    db.commit()
    return {"coverage": coverage, "method": method}


def _find_cache(db, image, logo_hash: str = ""):
    """Another image in this org with identical content already cleaned
    with the same old-logo template (cache key = content + logo hash)."""
    if not image.content_hash:
        return None
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.org_id == image.org_id,
        models.PropertyImage.content_hash == image.content_hash,
        models.PropertyImage.id != image.id,
        models.PropertyImage.cleaned_path.is_not(None))).all()
    rows = [r for r in rows
            if (getattr(r, "clean_logo_hash", "") or "") == (logo_hash or "")]
    for row in rows:
        if row.clean_status in ("cleaned", "flagged") and row.cleaned_path \
                and _abs_exists(row.cleaned_path, image.org_id):
            return row
    return None


def _apply_cache(db, image, cached, threshold: float) -> bool:
    src = _abs(cached.cleaned_path, image.org_id)
    dest_dir = _abs(image.file_path, image.org_id).parent
    stem = _abs(image.file_path, image.org_id).stem
    dest = dest_dir / f"{stem}-cleaned.jpg"
    shutil.copyfile(src, dest)
    image.cleaned_path = _rel(dest)
    if _abs_exists(cached.cleaned_thumb_path, image.org_id):
        thumb_dest = dest_dir / f"{stem}-cleaned-thumb.jpg"
        shutil.copyfile(_abs(cached.cleaned_thumb_path, image.org_id),
                        thumb_dest)
        image.cleaned_thumb_path = _rel(thumb_dest)
    image.clean_confidence = float(cached.clean_confidence or 0.0)
    image.clean_logo_hash = getattr(cached, "clean_logo_hash", "") or ""
    image.clean_method = cached.clean_method or "fast"
    image.clean_coverage = float(cached.clean_coverage or 0.0)
    image.clean_regions = list(cached.clean_regions or [])
    image.clean_cached = True
    image.clean_error = ""
    logo_cached = any((r or {}).get("type") == "exact_logo"
                      for r in (image.clean_regions or []))
    effective = 0.45 if logo_cached else threshold
    # The cached clean carries its verified-clean/damage gate verdict;
    # auto-accept only when confidence AND gates pass.
    gate = ((getattr(cached, "wm_evidence", None) or {}).get("clean_gate")
            or {})
    gate_pass = gate.get("pass") is True
    ev = dict(image.wm_evidence or {})
    ev["clean_gate"] = gate
    image.wm_evidence = ev
    accept = image.clean_confidence >= effective and gate_pass
    damaged = gate.get("damage_gate_pass") is False or gate.get("damaged") is True
    image.clean_error_code = ("" if accept else
                              "damaged_not_usable" if damaged else
                              "low_confidence"
                              if image.clean_confidence < effective
                              else "manual_review")
    if damaged and not accept:
        image.clean_error = DAMAGED_NOT_USABLE_MSG
    elif not accept and image.clean_confidence >= effective:
        image.clean_error = MANUAL_REVIEW_MSG
    image.clean_status = "cleaned" if accept else "flagged"
    invalidate_rendered(db, property_id=image.property_id)
    image.clean_progress = 1.0
    image.clean_updated_at = now()
    db.commit()
    return True


def run_clean_job(db, job, progress=None, threshold: float = CONFIDENCE_THRESHOLD):
    """Execute one clean job. `progress(pct_float, msg)` is optional."""
    def report(pct, msg):
        if progress:
            progress(pct, msg)

    image_id = (job.payload or {}).get("image_id")
    image = db.get(models.PropertyImage, image_id) if image_id else None
    if image is None or image.org_id != job.org_id:
        job.status = "failed"
        job.error = "Image no longer exists."
        db.commit()
        return
    prefer = (job.payload or {}).get("prefer") or "auto"
    started = time.perf_counter()
    marker = now()  # user choices after this instant win over the job

    def fresh():
        return _fresh_state(db, image.id, job.id)

    def cancelled_finish() -> bool:
        """True when cancel was requested: settle photo + job, no
        result is committed."""
        if not fresh().get("cancel_requested"):
            return False
        db.rollback()
        db.refresh(job)
        job.status = "cancelled"
        job.message = "Cancelled"
        db.commit()
        reset_after_cancel(db, job)
        report(1.0, "Cancelled")
        return True

    def choice_override():
        choice = _user_choice_since(fresh(), marker)
        if choice:
            image.clean_status = choice
            image.clean_error = ""
            image.clean_error_code = ""
            image.clean_progress = 1.0
        return choice

    try:
        if cancelled_finish():
            return
        # A choice made after enqueue but before this job ran wins
        # for automatic jobs (manual Clean is force=True).
        pre_choice = _user_choice_since(fresh(), job.created_at)
        if pre_choice and not (job.payload or {}).get("force"):
            image.clean_status = pre_choice
            image.clean_progress = 1.0
            image.clean_updated_at = now()
            job.status = "done"; job.progress = 100
            job.message = "Kept your earlier choice."
            job.result = {"image_id": image.id, "status": pre_choice}
            db.commit()
            return
        image.clean_status = "cleaning"
        image.clean_progress = 0.1
        image.clean_updated_at = marker
        db.commit()
        report(0.1, "Checking photo for logos/watermarks…")

        allow = rights_allow_clean(image)
        logo_template, logo_hash = (None, "")
        try:
            templates, logo_hash = load_platform_templates(
                db, image.org_id)
            logo_template = templates or None
        except Exception:
            logo_template, logo_hash = None, ""  # fall back to auto detection

        src_path = _abs(image.file_path, image.org_id)
        if not src_path.exists():
            raise ValueError("Image file is missing on the server.")
        bgr = _load_bgr(src_path)
        report(0.3, "Classifying photo (clean / watermarked / review)…")
        image.clean_progress = 0.3
        db.commit()
        # Track E classification: platform vs own branding vs uncertain.
        # Own branding is kept as-is and never sent to the cleaner.
        classification = classify_and_store(db, image, bgr)
        if cancelled_finish():
            return
        # Rights may have been confirmed/revoked during classify:
        # the gate uses the freshest committed state from here on,
        # and is re-checked again before the final commit.
        _f = fresh()
        if "rights_allow" in _f:
            allow = bool(_f["rights_allow"])
        # A taught old-logo template must be searched in every
        # photo even when generic classification says clean/review:
        # the exact logo can be present where the generic detector
        # is silent (centre, low opacity).
        if classification["status"] == "clean" and not logo_template:
            # Clean verdict (no evidence, own branding, user-confirmed
            # clean, or detector false-fire on scene architecture):
            # keep the photo exactly as-is; never send it to the
            # cleaner.
            image.clean_status = "none"
            image.clean_method = "none"
            image.clean_confidence = round(
                float(classification["evidence"].get(
                    "detection_confidence", 0.0)), 3) \
                if classification["class"] == "own_branding" else 0.0
            image.clean_regions = classification["evidence"].get(
                "regions", [])
            own = classification["class"] == "own_branding"
            image.clean_error = OWN_BRANDING_MSG if own else ""
            image.clean_error_code = "own_branding" if own else "none_found"
            image.clean_progress = 1.0
            image.clean_updated_at = now()
            choice_override()
            try:
                refresh_enhanced(db, image)
            except Exception:
                pass
            invalidate_rendered(db, property_id=image.property_id)
            job.result = {"image_id": image.id, "status": image.clean_status,
                          "confidence": image.clean_confidence,
                          "method": "none", "cached": False,
                          "logo_found": False,
                          "classification": {
                              "status": classification["status"],
                              "class": classification["class"],
                              "confidence": classification["confidence"]},
                          "seconds": round(time.perf_counter() - started, 3)}
            job.status = "done"; job.progress = 100
            job.message = OWN_BRANDING_MSG if own else \
                "No watermark/logo found; original kept."
            db.commit()
            report(1.0, job.message)
            return

        # A confident detection whose regions could not be verified
        # as overlay (diagonal text on a flat scene) still gets a
        # cleaned CANDIDATE when rights allow: the verified-clean +
        # damage gate below decides auto-accept vs flagged-for-review,
        # so the human sees before/after instead of a bare flag with
        # nothing to accept. Weak evidence keeps the early flag.
        _det_conf = float(classification["evidence"].get(
            "detection_confidence", 0.0))
        if classification["status"] == "manual_review" \
                and not classification.get("user_set") \
                and not (classification["evidence"].get(
                    "verified_regions") or []) \
                and not (allow and _det_conf >= 0.65) \
                and not logo_template:
            # Detector fired but no region verified as an overlay
            # (scene architecture / weak evidence): flag for human
            # review and never auto-clean the building itself. A
            # user "platform" verdict (wm_user_set) bypasses this.
            image.clean_status = "flagged"
            image.clean_method = "none"
            image.clean_confidence = round(float(
                classification["evidence"].get(
                    "detection_confidence", 0.0)), 3)
            image.clean_coverage = round(float(
                classification["evidence"].get("coverage", 0.0)), 4)
            image.clean_regions = classification["evidence"].get(
                "regions", [])
            image.clean_error = MANUAL_REVIEW_MSG
            image.clean_error_code = "manual_review"
            image.clean_progress = 1.0
            image.clean_updated_at = now()
            choice_override()
            replacement = None
            try:
                replacement = search_replacement(db, image, bgr)
            except Exception:
                replacement = None
            try:
                refresh_enhanced(db, image)
            except Exception:
                pass
            job.result = {"image_id": image.id, "status": image.clean_status,
                          "confidence": image.clean_confidence,
                          "method": "none", "cached": False,
                          "logo_found": False,
                          "classification": {
                              "status": classification["status"],
                              "class": classification["class"],
                              "confidence": classification["confidence"]},
                          "replacement": (
                              {"offer": bool(replacement.get("offer")),
                               "confidence": replacement.get("confidence"),
                               "candidate_id": replacement.get(
                                   "candidate_id"),
                               "reason": replacement.get("reason")}
                              if replacement else None),
                          "seconds": round(time.perf_counter() - started, 3)}
            job.status = "done"; job.progress = 100
            job.message = "Possible logo/watermark — needs your review."
            db.commit()
            report(1.0, job.message)
            return

        if allow and fresh().get("rights_allow") is False:
            allow = False  # revoked mid-job: detection only from here
        if allow:
            cached = _find_cache(db, image, logo_hash)
            if cached is not None:
                if cancelled_finish():
                    return
                _apply_cache(db, image, cached, threshold)
                # Re-check before this result stands: a mid-job
                # revoke un-accepts it; a user choice wins.
                if fresh().get("rights_allow") is False \
                        and image.clean_status == "cleaned":
                    image.clean_status = "flagged"
                    image.clean_error_code = "rights_needed"
                    image.clean_error = RIGHTS_NOTICE
                choice_override()
                try:
                    refresh_enhanced(db, image)
                except Exception:
                    pass
                job.result = {"image_id": image.id, "status": image.clean_status,
                              "confidence": image.clean_confidence,
                              "method": image.clean_method, "cached": True,
                              "logo_found": any(
                                  (r or {}).get("type") == "exact_logo"
                                  for r in (image.clean_regions or [])),
                              "classification": {
                                  "status": classification["status"],
                                  "class": classification["class"],
                                  "confidence": classification["confidence"]},
                              "seconds": round(time.perf_counter() - started, 3)}
                job.status = "done"; job.progress = 100; job.message = "Done (reused earlier clean)"
                db.commit()
                report(1.0, "Done")
                return

        report(0.4, "Detecting logo/watermark…")
        image.clean_progress = 0.4
        db.commit()

        allow_at_detect = allow
        result = _call_detect_and_clean(
            bgr, prefer, allow, logo_template,
            classification.get("_detection"))
        if cancelled_finish():
            return
        image.clean_confidence = round(float(result["confidence"]), 3)
        image.clean_coverage = round(float(result["coverage"]), 4)
        image.clean_regions = result["regions"]
        image.clean_cached = False
        image.clean_logo_hash = logo_hash
        logo_found = bool(result.get("logo_found"))

        if not result["detected"]:
            if classification["status"] == "manual_review":
                # Sub-threshold evidence: a human must look. The photo
                # is flagged, never silently treated as clean.
                image.clean_status = "flagged"
                image.clean_method = "none"
                image.clean_error = MANUAL_REVIEW_MSG
                image.clean_error_code = "manual_review"
                message = "Possible logo/watermark — needs your review."
            else:
                image.clean_status = "none"
                image.clean_method = "none"
                image.clean_error = ""
                image.clean_error_code = "none_found"
                message = "No watermark/logo found; original kept."
        elif not allow:
            # Detection only: never remove anything without rights.
            image.clean_status = "flagged"
            image.clean_method = "none"
            image.clean_error = OLD_LOGO_FOUND_RIGHTS if logo_found else RIGHTS_NOTICE
            image.clean_error_code = "rights_needed"
            warnings = list(image.warnings or [])
            if RIGHTS_NOTICE not in warnings:
                warnings.append(RIGHTS_NOTICE)
            image.warnings = warnings
            message = ("Old company logo found — confirm reuse rights to "
                       "remove it." if logo_found else
                       "Possible logo/watermark found — confirm reuse "
                       "rights to clean it.")
        else:
            report(0.75, "Cleaning photo…")
            image.clean_progress = 0.75
            db.commit()
            cleaned_path, thumb_path = _save_cleaned(result["cleaned_bgr"], src_path)
            image.cleaned_path = _rel(cleaned_path)
            image.cleaned_thumb_path = _rel(thumb_path)
            image.clean_method = result["method"] or "fast"
            image.clean_error = ""
            image.clean_error_code = ""
            # A verified exact-logo match (template + alpha-model fit) is
            # stronger evidence than a general detection at the same
            # numeric confidence, so it auto-accepts at a lower bar;
            # anything below it is still flagged for one-tap review.
            effective_threshold = 0.45 if logo_found else threshold
            # Auto-accept only when confidence clears the bar AND the
            # verified-clean + damage gates pass. A ghosted or damaging
            # clean is flagged for human review, never silently used.
            gate = clean_gate(result)
            ev = dict(image.wm_evidence or {})
            ev["clean_gate"] = gate
            image.wm_evidence = ev
            if image.clean_confidence >= effective_threshold and gate["pass"]:
                image.clean_status = "cleaned"
                message = (OLD_LOGO_REMOVED if logo_found else
                           "Logo/watermark removed automatically.")
            elif gate.get("damaged"):
                # Damaged result (parts erased): Needs-review/not-usable.
                # It is never offered as a usable choice; the original
                # stays in the brochure.
                image.clean_status = "flagged"
                image.clean_error_code = "damaged_not_usable"
                image.clean_error = DAMAGED_NOT_USABLE_MSG
                message = DAMAGED_NOT_USABLE_MSG
            elif image.clean_confidence >= effective_threshold:
                image.clean_status = "flagged"
                image.clean_error_code = "manual_review"
                image.clean_error = MANUAL_REVIEW_MSG
                message = ("Cleaned copy ready for review (the clean could "
                           "not be verified as fully clean and undamaged).")
            else:
                image.clean_status = "flagged"
                image.clean_error_code = "low_confidence"
                image.clean_error = (
                    "A possible logo/watermark was found but detection "
                    f"confidence is low ({image.clean_confidence:.2f}). The "
                    "original photo is used until you accept the cleaned copy.")
                message = "Cleaned copy ready for review (low confidence)."

        # Final re-check before commit (race fix): rights revoked
        # mid-job un-accepts any cleaned result; rights granted
        # mid-job re-queues a real clean; a user keep/use choice
        # made mid-job wins. The cleaned candidate file is kept
        # either way so undo (Use cleaned) stays possible once
        # rights allow.
        _fresh = fresh()
        _choice = _user_choice_since(_fresh, marker)
        _rights_now = _fresh.get("rights_allow", allow_at_detect)
        requeue_for_rights = bool(
            result["detected"] and not allow_at_detect and _rights_now
            and not _choice)
        if _choice:
            image.clean_status = _choice
            if not (_choice == "cleaned" and _rights_now is False):
                image.clean_error = ""
                image.clean_error_code = ""
            message = ("Kept your original photo." if _choice == "kept_original"
                       else "Using the cleaned photo you chose.")
            if _choice == "cleaned" and _rights_now is False:
                image.clean_status = "flagged"
                image.clean_error_code = "rights_needed"
                image.clean_error = RIGHTS_NOTICE
                message = RIGHTS_NOTICE
        elif allow_at_detect and _rights_now is False \
                and result["detected"]:
            image.clean_status = "flagged"
            image.clean_error_code = "rights_needed"
            image.clean_error = RIGHTS_NOTICE
            message = RIGHTS_NOTICE

        # Track E: offer a clean-original replacement when this photo
        # is watermarked/review and cleaning did not already resolve it.
        replacement = None
        if classification["status"] in ("watermarked", "manual_review") \
                and image.clean_status != "cleaned":
            try:
                replacement = search_replacement(db, image, bgr)
                if replacement and replacement.get("offer"):
                    message = REPLACEMENT_OFFERED_MSG
            except Exception:
                replacement = None
        try:
            refresh_enhanced(db, image)
        except Exception:
            pass

        image.clean_progress = 1.0
        image.clean_updated_at = now()
        invalidate_rendered(db, property_id=image.property_id)
        job.result = {"image_id": image.id, "status": image.clean_status,
                      "confidence": image.clean_confidence,
                      "method": image.clean_method, "cached": False,
                      "verified_clean": clean_gate(result)["verified_clean"],
                      "damage_gate_pass": clean_gate(result)["damage_gate_pass"],
                      "logo_found": logo_found,
                      "logo_locations": result.get("logo_locations", []),
                      "classification": {
                          "status": classification["status"],
                          "class": classification["class"],
                          "confidence": classification["confidence"]},
                      "replacement": (
                          {"offer": bool(replacement.get("offer")),
                           "confidence": replacement.get("confidence"),
                           "candidate_id": replacement.get("candidate_id"),
                           "reason": replacement.get("reason")}
                          if replacement else None),
                      "seconds": round(time.perf_counter() - started, 3)}
        job.status = "done"; job.progress = 100; job.message = message
        db.commit()
        report(1.0, message)
        if requeue_for_rights:
            _user = db.get(models.User, job.user_id) if job.user_id else None
            enqueue_clean(db, _user, image, prefer=prefer, force=True)
    except InterruptedError:
        # Cancel via progress callback: settle the photo too, or it
        # stays "cleaning" and the UI polls forever.
        try:
            db.rollback()
            reset_after_cancel(db, job)
        except Exception:
            pass
        raise
    except Exception as e:  # engine missing, unreadable file, disk error…
        if _fresh_state(db, image.id, job.id).get("cancel_requested"):
            db.rollback()
            db.refresh(job)
            job.status = "cancelled"; job.message = "Cancelled"
            db.commit()
            reset_after_cancel(db, job)
            return
        code, plain, fix = plain_clean_error(e)
        image.clean_status = "failed"
        image.clean_progress = 0.0
        image.clean_error = plain
        image.clean_error_code = code
        image.clean_updated_at = now()
        job.status = "failed"
        # Job error keeps the plain sentence; the raw exception goes to the
        # server log only, never to the user.
        job.error = plain
        job.fix = fix
        import logging
        logging.getLogger("app").exception("Watermark clean job failed")
        job.result = {"image_id": image.id, "status": "failed",
                      "error_code": code}
        job.message = "Watermark check failed"
        db.commit()


# --------------------------------------------------------------------------
# Optional AI (LaMa + MI-GAN) model status / one-time setup
# --------------------------------------------------------------------------
def ai_status(db=None, org_id: str | None = None) -> dict:
    mg = {}
    try:
        from .watermark import ai as wm_ai
        st = wm_ai.ai_status()
        try:
            mg = wm_ai.migan_status()
        except Exception:
            mg = {}
    except Exception as e:
        st = {"runtime_available": False, "model_present": False,
              "model_valid": False, "ready": False, "model_size": 0,
              "model_expected_size": 208_044_816, "error": str(e)}
    out = {
        # Ready means the hard-logo engine (LaMa) is present;
        # MI-GAN alone ghost-fails white-on-white, so it must not
        # read as "AI ready" while the download is still needed.
        "model_ready": bool(st.get("ready")),
        "lama_ready": bool(st.get("ready")),
        "migan_ready": bool(mg.get("ready")),
        "migan_size_mb": round((mg.get("model_size") or 0) / (1024 * 1024), 1),
        "migan_expected_size_mb": round((mg.get("model_expected_size") or 28_079_181) / (1024 * 1024), 1),
        "model_size_mb": round((st.get("model_size") or 0) / (1024 * 1024), 1),
        # Combined one-time download: LaMa + MI-GAN.
        "model_expected_size_mb": round(
            ((st.get("model_expected_size") or 208_044_816)
             + (mg.get("model_expected_size") or 28_079_181)) / (1024 * 1024), 1),
        "runtime_available": bool(st.get("runtime_available")),
        # Preinstalled inside the installer: no download step for user.
        "bundled": bool(st.get("bundled") and mg.get("bundled")),
        "lama_bundled": bool(st.get("bundled")),
        "migan_bundled": bool(mg.get("bundled")),
        "model_present": bool(st.get("model_present")),
        "setup_status": "idle",
        "setup_progress": 0.0,
        "setup_error": "",
        "engine_available": engine_available(),
        "fast_available": engine_available(),
    }
    if st.get("error"):
        out["setup_error"] = ("AI status could not be read on the server. "
                              "Fast cleaning is unaffected.")
    if not out["engine_available"]:
        out["engine_hint"] = ("Photo cleaning is not working in this "
                              "copy of the app. Close and reopen it; if "
                              "it still fails, reinstall it.")
    elif not out["runtime_available"]:
        out["runtime_hint"] = ("AI cleaning is included with the app "
                               "but is not working in this copy. Close "
                               "and reopen it; if it still fails, "
                               "reinstall it. Fast cleaning works now.")
    # First-cleaning state, honestly: models are preinstalled in the
    # installer, so a bundled copy never prompts a download. A bundled
    # copy that is present but not working needs a reinstall, not a
    # download button.
    bundled = bool(out["bundled"])
    if out["model_ready"] and bundled:
        out["first_cleaning_state"] = "ready_bundled"
    elif out["model_ready"]:
        out["first_cleaning_state"] = "ready"
    elif bundled:
        out["first_cleaning_state"] = "bundled_not_working"
    elif not out["runtime_available"]:
        out["first_cleaning_state"] = "runtime_missing"
    else:
        out["first_cleaning_state"] = "download_needed"
    out["download_needed"] = out["first_cleaning_state"] == "download_needed"
    out["first_cleaning_message"] = {
        "ready_bundled": "AI cleaning is included with the app and ready. "
                         "No download is needed.",
        "ready": "AI cleaning is ready. No download is needed.",
        "bundled_not_working": "AI cleaning is included with the app but "
                               "is not working in this copy. Close and "
                               "reopen it; if it still fails, reinstall "
                               "the app. No download is needed.",
        "runtime_missing": "AI cleaning is not working in this copy. "
                           "Reinstall the app. Fast cleaning works now.",
        "download_needed": "AI cleaning needs a one-time model download.",
    }[out["first_cleaning_state"]]
    if db is not None and org_id:
        job = db.scalar(select(models.Job).where(
            models.Job.org_id == org_id, models.Job.kind == "ai_setup")
            .order_by(models.Job.created_at.desc()).limit(1))
        if job is not None:
            out["setup_status"] = job.status
            out["setup_progress"] = round((job.progress or 0) / 100.0, 3)
            out["setup_error"] = job.error or ""
            out["setup_job_id"] = job.id
    return out


def enqueue_ai_setup(db, user) -> models.Job | None:
    status = ai_status(db, user.org_id)
    if status.get("model_ready") or status.get("bundled"):
        # Preinstalled in the installer: no user download, ever. A
        # bundled-but-broken copy is a reinstall, not a download prompt.
        return None
    for existing in db.scalars(select(models.Job).where(
            models.Job.org_id == user.org_id, models.Job.kind == "ai_setup",
            models.Job.status.in_(("queued", "running")))).all():
        return None
    job = models.Job(org_id=user.org_id, user_id=user.id, kind="ai_setup",
                     message="Queued AI model download (one-time, ~225 MB)")
    db.add(job)
    db.commit()
    return job


def run_ai_setup_job(db, job, progress=None):
    def report(pct, msg):
        if progress:
            progress(pct, msg)
    try:
        from .watermark import ai as wm_ai

        def _dl(done, total):
            pct = (done / total) if total else 0.0
            job.progress = max(1, int(pct * 100))
            job.message = f"Downloading AI model… {done // (1024*1024)} MB"
            db.commit()
            report(pct, job.message)

        report(0.01, "Downloading AI model (one-time)…")
        # Both models: LaMa (hard logos) + MI-GAN (fast fills).
        # Progress is weighted by download size so the bar is
        # honest across the two files (~225 MB total).
        _lama_total = 208_044_816
        _mg_total = 28_079_181
        _grand = _lama_total + _mg_total

        def _dl_lama(done, total):
            _dl(done, _grand)

        def _dl_mg(done, total):
            _dl(_lama_total + done, _grand)

        wm_ai.ensure_model(download=True, progress=_dl_lama)
        wm_ai.ensure_migan_model(download=True, progress=_dl_mg)
        st = wm_ai.ai_status()
        try:
            mg = wm_ai.migan_status()
        except Exception:
            mg = {}
        job.result = {"model_ready": bool(st.get("ready")),
                      "lama_ready": bool(st.get("ready")),
                      "migan_ready": bool(mg.get("ready")),
                      "runtime_available": bool(st.get("runtime_available"))}
        job.status = "done"; job.progress = 100
        job.message = ("AI model ready." if st.get("ready") else
                       "Model downloaded. Reinstall the app to enable AI cleaning; Fast cleaning works now.")
        db.commit()
        report(1.0, job.message)
    except Exception as e:
        job.status = "failed"
        job.error = ("The AI model download did not finish. Check the "
                     "internet connection and try the download again in "
                     "Settings.")
        import logging
        logging.getLogger("app").exception("AI setup job failed")
        job.result = {"status": "failed"}
        job.fix = ("Check the internet connection and try AI setup again. "
                   "Fast cleaning keeps working without the AI model.")
        job.message = "AI setup failed"
        db.commit()


# ---------------------------------------------------------------------------
# Brush clean (Agent B): user paints over a mark on their OWN photo.
#
# Rights rule, enforced here in the service API itself (not left to the
# caller): every brush clean requires an explicit rights confirmation
# naming its basis (own / partner / permission / licensed), or a photo
# whose rights were already confirmed and recorded. Without it the
# call is rejected and nothing is written. This is for the user's own
# / permitted photos only (e.g. their old company logo); it never
# claims a mark belongs to another agency or that removing it is
# permitted -- the confirmation is the user's statement, recorded by
# the caller with audit.
#
# Race-free before/after + undo: each edit is a NEW versioned file
# (<stem>-brush-v<n>.jpg, original never overwritten), state lives in
# <stem>-brush.json written atomically, mutations hold a per-image
# lock, and callers may pass expected_version (optimistic check):
# a stale editor gets VersionConflictError instead of silently
# overwriting a newer edit. Undo/redo move a pointer over the version
# history and bump the version, so no ABA reuse.
# ---------------------------------------------------------------------------

BRUSH_RIGHTS_MSG = (
    "Confirm this is your own photo, or that you have permission to "
    "use it, before painting over a mark. Nothing was changed.")
BRUSH_RIGHTS_MSG_UR = (
    "نشان پر پینٹ کرنے سے پہلے تصدیق کریں کہ یہ آپ کی اپنی تصویر ہے "
    "یا آپ کو اس کے استعمال کی اجازت ہے۔ کچھ تبدیل نہیں ہوا۔")


class RightsConfirmationRequired(PermissionError):
    """Brush clean attempted without explicit own/permission rights."""
    code = "rights_needed"


class VersionConflictError(RuntimeError):
    """expected_version did not match: someone else edited first."""
    code = "version_conflict"

    def __init__(self, current_version: int):
        super().__init__(
            "This photo was edited just now (version "
            f"{current_version}). Reload it and paint again.")
        self.current_version = current_version


def require_rights_confirmation(image=None, rights_confirmation=None) -> str:
    """Validate an explicit rights confirmation; return its basis.

    Accepted: "own"|"partner"|"permission"|"licensed" (aliases ok),
    {"confirmed": True, "rights_status"/"basis": <allowed>}, or True
    when the image already carries allowed rights / a recorded
    confirmation. Anything else -- None, False, "unknown", a bare True
    on an unconfirmed photo -- raises RightsConfirmationRequired."""
    basis = None
    if isinstance(rights_confirmation, dict):
        if rights_confirmation.get("confirmed") is True:
            basis = normalize_rights(
                rights_confirmation.get("rights_status")
                or rights_confirmation.get("basis"))
    elif isinstance(rights_confirmation, str):
        basis = normalize_rights(rights_confirmation)
    elif rights_confirmation is True and image is not None \
            and rights_allow_clean(image):
        basis = normalize_rights(getattr(image, "rights_status", ""))
        if basis not in ALLOWED_RIGHTS:
            basis = "permission"  # recorded confirmation, basis unstated
    if basis in ALLOWED_RIGHTS:
        return basis
    raise RightsConfirmationRequired(BRUSH_RIGHTS_MSG)


_brush_locks: dict[str, threading.Lock] = {}
_brush_locks_guard = threading.Lock()


def _brush_lock(state_path: Path) -> threading.Lock:
    key = str(state_path.resolve())
    with _brush_locks_guard:
        return _brush_locks.setdefault(key, threading.Lock())


def _brush_paths(src_path: Path):
    stem = src_path.stem
    return (src_path.with_name(f"{stem}-brush.json"), stem)


def _brush_load_state(state_path: Path, src_path: Path) -> dict:
    try:
        state = json.loads(state_path.read_text())
        if isinstance(state, dict) and state.get("entries"):
            return state
    except Exception:
        pass
    return {"version": 0, "current": 0, "entries": [
        {"seq": 0, "kind": "original", "path": src_path.name,
         "thumb_path": None, "method": "", "coverage": 0.0,
         "created_at": None}]}


def _brush_save_state(state_path: Path, state: dict) -> None:
    _atomic_write_bytes(state_path,
                        json.dumps(state, indent=1).encode())


def _brush_public(state: dict, src_path: Path) -> dict:
    entry = state["entries"][state["current"]]
    return {
        "version": state["version"],
        "current_seq": entry["seq"],
        "kind": entry["kind"],
        "path": str(src_path.parent / entry["path"]),
        "thumb_path": (str(src_path.parent / entry["thumb_path"])
                       if entry.get("thumb_path") else None),
        "method": entry.get("method", ""),
        "coverage": entry.get("coverage", 0.0),
        "can_undo": state["current"] > 0,
        "can_redo": state["current"] < len(state["entries"]) - 1,
        "history": [dict(e) for e in state["entries"]],
    }


def brush_state(src_path) -> dict:
    """Current brush version/before-after state for a photo file."""
    src_path = Path(src_path)
    state_path, _ = _brush_paths(src_path)
    with _brush_lock(state_path):
        return _brush_public(_brush_load_state(state_path, src_path),
                             src_path)


def _check_version(state: dict, expected_version) -> None:
    if expected_version is not None \
            and int(expected_version) != int(state["version"]):
        raise VersionConflictError(int(state["version"]))


def brush_clean_photo(src_path, mask=None, strokes=None, *,
                      rights_confirmation=None, image=None,
                      expected_version=None) -> dict:
    """Paint-over inpaint one photo file, versioned + undoable.

    ``mask``: PNG bytes / path / PIL image at photo size, or pass
    ``strokes`` ([{points:[[x,y]...], radius}]). Rights confirmation
    is mandatory (see require_rights_confirmation). Returns the new
    state plus before_path/after_path for a before/after preview.
    The original file is never overwritten."""
    basis = require_rights_confirmation(image, rights_confirmation)
    src_path = Path(src_path)
    if not src_path.exists():
        raise ValueError("This photo file is missing on the server.")
    state_path, stem = _brush_paths(src_path)
    with _brush_lock(state_path):
        state = _brush_load_state(state_path, src_path)
        _check_version(state, expected_version)
        before = state["entries"][state["current"]]
        before_path = src_path.parent / before["path"]
        from PIL import Image
        import io as _io
        from .watermark.brush import coerce_mask, inpaint_brush
        with Image.open(before_path) as im:
            photo = im.convert("RGB")
        mask_img = coerce_mask(mask, photo.size, strokes=strokes)
        cleaned, method = inpaint_brush(photo, mask_img)
        seq = max(e["seq"] for e in state["entries"]) + 1
        out_name = f"{stem}-brush-v{seq}.jpg"
        thumb_name = f"{stem}-brush-v{seq}-thumb.jpg"
        buf = _io.BytesIO()
        cleaned.save(buf, "JPEG", quality=90)
        _atomic_write_bytes(src_path.parent / out_name, buf.getvalue())
        thumb = cleaned.copy()
        thumb.thumbnail((480, 480))
        tbuf = _io.BytesIO()
        thumb.save(tbuf, "JPEG", quality=80)
        _atomic_write_bytes(src_path.parent / thumb_name, tbuf.getvalue())
        # A new edit truncates any redo tail.
        state["entries"] = state["entries"][:state["current"] + 1]
        state["entries"].append({
            "seq": seq, "kind": "brush", "path": out_name,
            "thumb_path": thumb_name, "method": method,
            "coverage": round(float(mask_img.info.get("coverage", 0)), 4),
            "rights_basis": basis,
            "created_at": now().isoformat()})
        state["current"] = len(state["entries"]) - 1
        state["version"] = int(state["version"]) + 1
        _brush_save_state(state_path, state)
        result = _brush_public(state, src_path)
        result.update({"before_path": str(before_path),
                       "after_path": result["path"],
                       "rights_basis": basis})
        return result


def _brush_move(src_path, step: int, expected_version) -> dict:
    src_path = Path(src_path)
    state_path, _ = _brush_paths(src_path)
    with _brush_lock(state_path):
        state = _brush_load_state(state_path, src_path)
        _check_version(state, expected_version)
        target = state["current"] + step
        if target < 0:
            raise ValueError("Nothing to undo — this is the original photo.")
        if target >= len(state["entries"]):
            raise ValueError("Nothing to redo.")
        before = state["entries"][state["current"]]
        state["current"] = target
        state["version"] = int(state["version"]) + 1
        _brush_save_state(state_path, state)
        result = _brush_public(state, src_path)
        result.update({
            "before_path": str(src_path.parent / before["path"]),
            "after_path": result["path"]})
        return result


def undo_brush_clean(src_path, expected_version=None) -> dict:
    """Step back one brush version (toward the original). Restoring
    needs no rights confirmation: it only ever shows less-cleaned
    pixels. Version still bumps, so stale editors conflict."""
    return _brush_move(src_path, -1, expected_version)


def redo_brush_clean(src_path, *, rights_confirmation=None, image=None,
                     expected_version=None) -> dict:
    """Step forward to a cleaned version again: rights-gated like the
    clean itself."""
    require_rights_confirmation(image, rights_confirmation)
    return _brush_move(src_path, +1, expected_version)


def _sync_image_record(db, image, state: dict) -> None:
    """Point a PropertyImage row at the current brush version (or back
    to no cleaned copy at the original). Caller commits/audits."""
    if state["kind"] == "brush":
        image.cleaned_path = _rel(Path(state["path"]))
        image.cleaned_thumb_path = _rel(Path(state["thumb_path"])) \
            if state.get("thumb_path") else None
        image.clean_status = "cleaned"
        image.clean_method = "brush"
        image.clean_coverage = float(state.get("coverage") or 0.0)
        image.clean_error = ""
        image.clean_error_code = ""
    else:
        image.cleaned_path = None
        image.cleaned_thumb_path = None
        image.clean_status = "kept_original"
        image.clean_method = ""
        image.clean_coverage = 0.0
    ev = dict(getattr(image, "wm_evidence", None) or {})
    ev["brush"] = {"version": state["version"],
                   "seq": state["current_seq"],
                   "can_undo": state["can_undo"],
                   "can_redo": state["can_redo"]}
    image.wm_evidence = ev
    image.clean_updated_at = now()
    invalidate_rendered(db, property_id=image.property_id)


def brush_clean_image(db, image, mask=None, strokes=None, *,
                      rights_confirmation=None,
                      expected_version=None) -> dict:
    """DB-row adapter for the coordinator's endpoint. Does not commit:
    caller records the rights confirmation + audit, then commits."""
    src = _abs(image.file_path, image.org_id)
    result = brush_clean_photo(
        src, mask=mask, strokes=strokes, image=image,
        rights_confirmation=rights_confirmation,
        expected_version=expected_version)
    _sync_image_record(db, image, result)
    return result


def undo_brush_image(db, image, expected_version=None) -> dict:
    src = _abs(image.file_path, image.org_id)
    result = undo_brush_clean(src, expected_version=expected_version)
    _sync_image_record(db, image, result)
    return result
