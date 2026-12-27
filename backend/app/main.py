import hashlib, io, json, math, os, re, secrets, shutil, smtplib, threading, time, zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from fastapi import FastAPI, Depends, Request, UploadFile, File, Form, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from . import config, models, security, extraction, brochure as brochure_mod, ai as ai_mod
from . import source_merge as sm
from . import photos as photo_mod
from . import watermark_service as wm
from .db import get_db, init_db, SessionLocal
from .images import process_image, transform_image, phash, phash_distance, blur_score
from .parser import (parse_text, clean_description, generate_description, detect_branding,
                     completeness as calc_completeness, split_features, missing_fields)
from .utils import field as make_field, format_pkr
from .photo_labels import LABEL_OPTIONS, validate_photo_label, normalize_photo_label, arrange_photos
from .manual_completeness import honest_completeness
from .screenshot_photos import extract_screenshot_photos

# Saved-page/capture uploads run to config.MAX_UPLOAD_BYTES (64 MB);
# Starlette's default 1 MB multipart part cap would reject them (and
# large screenshot/photo form fields) before our own caps apply.
app = FastAPI(title="Brochures API", version=config.VERSION,
              docs_url="/api/docs", openapi_url="/api/openapi.json",
              form_limits={"max_part_size": config.MAX_UPLOAD_BYTES})

app.add_middleware(CORSMiddleware, allow_origin_regex=r"(https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?|https://appassets\.androidplatform\.net)",
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    # 'wasm-unsafe-eval' + worker-src: screenshot OCR (tesseract.js) runs
    # in a same-origin Web Worker and compiles WebAssembly. Without it the
    # first OCR read (before any service worker controls the page, and in
    # the Tauri desktop webview served by this sidecar) is blocked.
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self' 'wasm-unsafe-eval'; "
        "worker-src 'self'; connect-src 'self'; frame-ancestors 'none'")
    resp.headers["X-Request-ID"] = secrets.token_hex(8)
    return resp

class ApiError(Exception):
    def __init__(self, status, detail, code="error", fix="", extraction=None):
        self.status, self.detail, self.code, self.fix = status, detail, code, fix
        self.extraction = extraction

@app.exception_handler(ApiError)
async def api_error_handler(_, e: ApiError):
    content = {"detail": e.detail, "code": e.code, "fix": e.fix}
    if e.extraction is not None:
        content["extraction"] = e.extraction
    return JSONResponse(status_code=e.status, content=content)

def err(status, detail, code="error", fix="", extraction=None):
    raise ApiError(status, detail, code, fix, extraction)

@app.exception_handler(Exception)
async def unhandled_handler(_, e: Exception):
    import logging
    logging.getLogger("app").exception("Unhandled error")
    return JSONResponse(status_code=500, content={
        "detail": "Something went wrong on the server.", "code": "server_error",
        "fix": "Try again. If it keeps failing, restart the app and check the server log."})

async def _read_capped(file: UploadFile, cap: int) -> bytes:
    chunks, total = [], 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk: break
        total += len(chunk)
        if total > cap:
            err(413, "File is too large.", "too_large",
                f"Upload a file under {cap // (1024 * 1024)} MB.")
        chunks.append(chunk)
    return b"".join(chunks)

def _render_hashes(b) -> dict:
    """Stored render hashes per format (incl. "preview"): the hash of
    the full payload+template+photos that produced each rendered file.
    Kept under "_hashes" inside the rendered JSON; never a format."""
    h = (b.rendered or {}).get("_hashes")
    return dict(h) if isinstance(h, dict) else {}

def _clear_rendered_files(b):
    """Drop rendered files after an edit (never serve stale output) but
    keep the hashes, so a later download can still tell whether the
    content changed since the preview the user saw and warn."""
    hashes = _render_hashes(b)
    b.rendered = {"_hashes": hashes} if hashes else {}

async def _offload(fn, *args, **kwargs):
    """Run heavy synchronous work in the threadpool, never on the event
    loop: an async endpoint that crunches inline freezes job polling
    and Cancel for every other request until it finishes."""
    return await run_in_threadpool(fn, *args, **kwargs)

def _clear_rendered(db, brochure_ids):
    for bid in brochure_ids:
        b = db.get(models.Brochure, bid)
        if b: _clear_rendered_files(b)

def _invalidate_rendered(db, property_id=None, profile_id=None,
                         org_id=None, brochure_id=None):
    """Central stale-render invalidation: call on every mutation that
    can change brochure output (image/profile/branding/enhance/clean).
    Caller commits."""
    return wm.invalidate_rendered(db, property_id=property_id,
                                  profile_id=profile_id, org_id=org_id,
                                  brochure_id=brochure_id)

# Manual-entry ranges, mirrored by the frontend form: price/area must be
# positive, room counts whole and non-negative, title at least 3 letters.
# Price also accepts how people write it ("2.5 crore", "85 lakh").
_PRICE_MULTIPLIERS = {"crore": 10**7, "crores": 10**7, "کروڑ": 10**7,
                      "lakh": 10**5, "lakhs": 10**5, "lac": 10**5,
                      "lacs": 10**5, "لاکھ": 10**5}
_COUNT_FIELDS = {"bedrooms", "bathrooms", "kitchens", "floors", "lounges",
                 "drawing_rooms", "servant_rooms", "parking"}
_POSITIVE_FIELDS = {"price_amount", "area_value", "covered_area"}
_FIELD_RANGES = {"price_amount": (0, 10**15), "area_value": (0, 10**9),
                 "covered_area": (0, 10**9), "construction_year": (1800, 2100),
                 "latitude": (-90, 90), "longitude": (-180, 180)}

def _coerce_numeric(k, v):
    if v in (None, ""): return v
    if isinstance(v, bool):
        err(400, f"'{k}' must be a number.", "validation",
            f"Enter {k.replace('_', ' ')} as a number, for example 4 or 5.5.")
    try:
        if isinstance(v, str) and k == "price_amount":
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z\u0600-\u06FF]+)?\s*",
                             v.replace(",", ""))
            if not m or (m.group(2) and m.group(2).lower() not in _PRICE_MULTIPLIERS):
                raise ValueError(v)
            n = float(m.group(1)) * _PRICE_MULTIPLIERS.get(
                (m.group(2) or "").lower(), 1)
        else:
            n = float(str(v).replace(",", "")) if isinstance(v, str) else float(v)
        if not math.isfinite(n):
            raise ValueError(v)
        return int(n) if n == int(n) else n
    except Exception:
        fix = ("Write the price as a number, for example 25000000, "
               "2.5 crore or 85 lakh." if k == "price_amount" else
               f"Enter {k.replace('_', ' ')} as a number, for example 4 or 5.5.")
        err(400, f"'{k}' must be a number.", "validation", fix)

def _validate_field_value(k, v):
    """Range-check one user-entered field value (already numeric-coerced).
    Empty values pass: clearing a field in Check details stays allowed."""
    if v in (None, ""):
        return v
    if isinstance(v, bool) or isinstance(v, (list, dict)):
        err(400, f"'{k}' must be a single value.", "validation",
            f"Enter {k.replace('_', ' ')} as one value and try again.")
    if k == "title":
        title = str(v).strip()
        if len(title) < 3:
            err(400, "Title must be at least 3 letters.", "validation",
                "Write a title of at least 3 letters.")
        if len(title) > 500:
            err(400, "Title is too long.", "validation",
                "Shorten the title to 500 letters or less.")
        return title
    if k in _COUNT_FIELDS:
        if not float(v).is_integer() or not 0 <= v <= 1000:
            err(400, f"'{k}' must be a whole number from 0 to 1000.",
                "validation",
                f"Enter {k.replace('_', ' ')} as a whole number, 0 or more, "
                "for example 0, 1 or 4.")
        return int(v)
    if k in _FIELD_RANGES:
        lo, hi = _FIELD_RANGES[k]
        if k in _POSITIVE_FIELDS:
            if not lo < v <= hi:
                err(400, f"'{k}' must be more than 0.", "validation",
                    "Write a number more than 0, for example 5 or 5.5."
                    if k != "price_amount" else
                    "Write the price as a number more than 0, for example "
                    "25000000, 2.5 crore or 85 lakh.")
        elif not lo <= v <= hi:
            err(400, f"'{k}' must be between {lo} and {hi}.", "validation",
                f"Check the {k.replace('_', ' ')} and try again.")
        return v
    # Text fields: one bounded string. Unbounded values (a 500 KB
    # "description" via manual entry) bloat the DB, every property
    # response and the rendered brochure.
    text = v if isinstance(v, str) else str(v)
    cap = 20000 if k.startswith("description") else 2000
    if len(text) > cap:
        err(400, f"'{k}' is too long.", "validation",
            f"Shorten {k.replace('_', ' ')} to {cap} letters or less.")
    return text


def _validate_list_items(items, label="features"):
    """Features/amenities/nearby/extra-specs from the client: bounded
    list of bounded strings (or {value}/{label,value} dicts)."""
    out = []
    for item in items or []:
        if isinstance(item, dict):
            if "label" in item or "value" in item and label == "extra_specs":
                lab, val = item.get("label"), item.get("value")
                if not isinstance(lab, str) or not isinstance(val, (str, int, float)) \
                        or len(lab) > 200 or len(str(val)) > 500:
                    err(400, f"Each {label} entry needs a short label and value.",
                        "validation", "Check the entries and try again.")
                out.append({"label": lab, "value": str(val)})
                continue
            val = item.get("value")
            if not isinstance(val, str) or len(val) > 200:
                err(400, f"Each {label} entry must be short text.",
                    "validation", "Check the entries and try again.")
            out.append(item)
        elif isinstance(item, str) and len(item) <= 200:
            out.append(item)
        else:
            err(400, f"Each {label} entry must be short text.",
                "validation", "Check the entries and try again.")
    return out

KNOWN_FIELDS = {
    "title", "category", "purpose", "price_amount", "price_currency", "price_period",
    "price_per_unit", "city", "area_name", "address", "country", "area_value", "area_unit",
    "covered_area", "covered_area_unit",
    "bedrooms", "bathrooms", "kitchens", "floors", "lounges", "drawing_rooms",
    "servant_rooms", "parking", "construction_status", "construction_year",
    "finish", "description_original", "description_clean", "latitude", "longitude",
    "listing_id", "agent_name", "agency_name", "agent_phone", "map_url",
}
NUMERIC_FIELDS = {"price_amount", "area_value", "covered_area", "bedrooms", "bathrooms", "kitchens",
                  "floors", "lounges", "drawing_rooms", "servant_rooms", "parking",
                  "construction_year", "latitude", "longitude"}

def _parse_dt(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None

def _aware(dt):
    if dt is None: return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

# ---------- helpers ----------
def audit(db, user, action, detail=""):
    db.add(models.AuditLog(org_id=user.org_id, user_id=user.id, action=action, detail=detail[:1000]))

def current_user(request: Request, db: Session = Depends(get_db)) -> models.User:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        err(401, "You are not signed in.", "unauthorized", "Sign in again.")
    data = security.decode_token(auth[7:], "access")
    if not data: err(401, "Your session has expired.", "unauthorized", "Sign in again.")
    user = db.get(models.User, data.get("sub") or "")
    if not user: err(401, "Account not found.", "unauthorized", "Sign in again.")
    return user

def require_role(user, *roles):
    if user.role not in roles:
        err(403, "Your role does not allow this action.", "forbidden", f"Ask an {' or '.join(roles)} in your organization.")

def org_get(db, model, obj_id, user, label="Item"):
    obj = db.get(model, obj_id)
    if not obj or obj.org_id != user.org_id:
        err(404, f"{label} not found.", "not_found", "It may have been deleted, or belongs to another organization.")
    return obj

def org_get_brochure(db, brochure_id, user, allow_deleted=False):
    """Brochure by id within the org. A soft-deleted brochure is gone
    (404) for every use except restore-delete."""
    b = org_get(db, models.Brochure, brochure_id, user, "Brochure")
    if b.deleted_at and not allow_deleted:
        err(404, "Brochure not found.", "not_found",
            "It may have been deleted, or belongs to another organization.")
    return b

def org_dir(org_id: str) -> Path:
    p = config.DATA_DIR / "orgs" / org_id
    p.mkdir(parents=True, exist_ok=True)
    return p

def rel(p: Path) -> str: return str(Path(p).resolve().relative_to(config.DATA_DIR.resolve()))
def abs_path(rel_path: str, org_id: str) -> Path:
    p = (config.DATA_DIR / rel_path).resolve()
    base = (config.DATA_DIR / "orgs" / org_id).resolve()
    if base not in p.parents and p != base:
        err(403, "File access denied.", "forbidden", "That file does not belong to your organization.")
    return p

def user_json(u): return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "org_id": u.org_id}
def org_json(o): return {"id": o.id, "name": o.name}
def profile_json(p):
    return {"id": p.id, "name": p.name, "tagline": p.tagline, "phones": p.phones or [],
            "whatsapp": p.whatsapp, "email": p.email, "address": p.address, "website": p.website,
            "social": p.social or {}, "colors": p.colors or {}, "font": p.font, "footer": p.footer,
            "language": p.language, "default_template": p.default_template,
            "logo_url": f"/api/profiles/{p.id}/logo-file" if p.logo_path else None}
def profile_snapshot(p):
    if not p: return None
    snap = profile_json(p); snap["logo_path"] = p.logo_path
    return snap
def _wm_status_out(im) -> str:
    """Checker contract: clean|watermarked|manual_review|processing.
    An unchecked photo (no stored verdict yet) reports processing."""
    s = getattr(im, "wm_status", "") or ""
    return s if s in ("clean", "watermarked", "manual_review") \
        else "processing"

def _wm_class_out(im) -> str:
    c = getattr(im, "wm_class", "") or ""
    return c if c in ("platform", "own_branding", "uncertain", "none") \
        else "none"

def _enhanced_out(im) -> bool:
    return bool(getattr(im, "enhanced_path", None)
                and (getattr(im, "enhance_base", "") or "")
                == wm.base_rel_path(im)
                and (getattr(im, "enhance_applied", None) or []))

def _replacement_out(im) -> dict:
    src = getattr(im, "replacement_source", "") or ""
    candidate_id = src.split(":", 1)[1] if src.startswith("image:") else None
    return {"available": (getattr(im, "replacement_status", "") or "")
            in ("offered", "accepted"),
            "candidate_id": candidate_id,
            "match_confidence": float(
                getattr(im, "replacement_confidence", 0.0) or 0.0)}

def _file_version(im, rel_path) -> str:
    """Cache-busting version for an image file URL: changes whenever
    the file on disk changes (re-clean overwrites the same path), so
    before/after never shows a stale cached copy."""
    try:
        st = (config.DATA_DIR / str(rel_path)).stat()
        return f"{st.st_mtime_ns:x}-{st.st_size:x}"
    except Exception:
        ts = getattr(im, "clean_updated_at", None)
        base = str(int(ts.timestamp() * 1000)) if ts else \
            (getattr(im, "content_hash", "") or "0")[:12]
        return base


def _vurl(im, suffix, rel_path):
    return f"/api/images/{im.id}/{suffix}?v={_file_version(im, rel_path)}"


def image_json(im, db=None):
    cleaned = bool(getattr(im, "cleaned_path", None))
    _cjob = _clean_job_for(db, im.id, im.org_id) if db is not None else None
    _room = photo_mod.normalize_room_label(getattr(im, "room_label", ""))
    if not _room or _room == "other":
        _room = normalize_photo_label(getattr(im, "label", "") or "other")
    _room = _room or "other"
    return {"id": im.id, "property_id": im.property_id,
            "url": _vurl(im, "file", wm.effective_rel_path(im)),
            "thumb_url": _vurl(im, "thumb",
                               wm.effective_thumb_rel_path(im)
                               or im.file_path),
            "width": im.width, "height": im.height,
            "bytes": im.bytes, "caption": im.caption, "included": im.included, "is_main": im.is_main,
            "sort_order": im.sort_order, "warnings": im.warnings or [], "source": im.source,
            # watermark auto-clean contract (workstream C)
            "clean_status": getattr(im, "clean_status", "none") or "none",
            "clean_confidence": float(getattr(im, "clean_confidence", 0.0) or 0.0),
            "clean_method": getattr(im, "clean_method", "") or "",
            "clean_progress": float(getattr(im, "clean_progress", 0.0) or 0.0),
            "clean_coverage": float(getattr(im, "clean_coverage", 0.0) or 0.0),
            "clean_regions": getattr(im, "clean_regions", None) or [],
            "clean_error": getattr(im, "clean_error", "") or "",
            "clean_error_code": getattr(im, "clean_error_code", "") or "",
            "clean_checked": getattr(im, "clean_updated_at", None) is not None,
            "clean_cached": bool(getattr(im, "clean_cached", False)),
            "clean_logo_hash": getattr(im, "clean_logo_hash", "") or "",
            "verified_clean": ((getattr(im, "wm_evidence", None) or {})
                               .get("clean_gate") or {}).get("verified_clean"),
            "damage_gate_pass": ((getattr(im, "wm_evidence", None) or {})
                                 .get("clean_gate") or {}).get("damage_gate_pass"),
            "logo_found": any((r or {}).get("type") == "exact_logo"
                              for r in (getattr(im, "clean_regions", None) or [])),
            "cleaned_url": (_vurl(im, "cleaned-file", im.cleaned_path)
                            if cleaned else None),
            "cleaned_thumb_url": (_vurl(im, "cleaned-thumb",
                                        im.cleaned_thumb_path)
                                  if getattr(im, "cleaned_thumb_path", None) else None),
            "original_url": _vurl(im, "original-file",
                                  getattr(im, "original_path", None)
                                  or im.file_path),
            # Before/after basis: the working (cropped) photo the
            # cleaned copy was made from — same crop both sides.
            "working_url": _vurl(im, "working-file", im.file_path),
            "before_url": _vurl(im, "working-file", im.file_path),
            "rights_status": wm.normalize_rights(getattr(im, "rights_status", "unknown")),
            "rights_confirmed": getattr(im, "rights_confirmed_at", None) is not None,
            "rights_confirmed_at": (im.rights_confirmed_at.isoformat()
                                    if getattr(im, "rights_confirmed_at", None) else None),
            "rights_notice": (wm.RIGHTS_NOTICE if (
                getattr(im, "clean_status", "") == "flagged"
                and not wm.rights_allow_clean(im)) else ""),
            "auto_clean": bool(getattr(im, "auto_clean", True)),
            # Track E/F checker contract: classification / replacement /
            # enhancement (flat fields kept for other consumers).
            "wm_status": _wm_status_out(im),
            "wm_class": _wm_class_out(im),
            "wm_confidence": float(getattr(im, "wm_confidence", 0.0) or 0.0),
            "wm_evidence": getattr(im, "wm_evidence", None) or {},
            "wm_checked": getattr(im, "wm_checked_at", None) is not None,
            "wm_user_set": bool(getattr(im, "wm_user_set", False)),
            "replacement": _replacement_out(im),
            "replacement_status": getattr(im, "replacement_status", "") or "",
            "replacement_confidence": float(
                getattr(im, "replacement_confidence", 0.0) or 0.0),
            "replacement_source": getattr(im, "replacement_source", "") or "",
            "replacement_needed": wm.replacement_needed(im),
            "replacement_url": (_vurl(im, "replacement-file",
                                      im.replacement_path)
                                if getattr(im, "replacement_path", None) else None),
            "replacement_thumb_url": (
                _vurl(im, "replacement-thumb", im.replacement_thumb_path)
                if getattr(im, "replacement_thumb_path", None) else None),
            "enhanced": _enhanced_out(im),
            "enhance_applied": getattr(im, "enhance_applied", None) or [],
            "enhanced_url": (_vurl(im, "enhanced-file", im.enhanced_path)
                             if _enhanced_out(im) else None),
            "label": _room,
            "room_label": _room,
            "room_label_confidence": float(
                getattr(im, "room_label_confidence", 0.0) or 0.0),
            "room_label_user_set": bool(
                getattr(im, "room_label_user_set", False)),
            "blur_score": float(getattr(im, "blur_score", 0.0) or 0.0),
            "cover_score": (float(getattr(im, "cover_score", 0.0) or 0.0)
                            if math.isfinite(float(getattr(im, "cover_score", 0.0) or 0.0)) else -999.0),
            "is_main_user_set": bool(getattr(im, "is_main_user_set", False)),
            "source_bbox": getattr(im, "source_bbox", None) or {},
            "detection_confidence": float(
                getattr(im, "detection_confidence", 0.0) or 0.0),
            "source_url": getattr(im, "source_url", None),
            "source_site": getattr(im, "source_site", "") or "",
            "clean_job_id": _cjob.id if _cjob else None,
            "clean_queue_position": (_queue_position(db, _cjob)
                                     if _cjob else 0),
            "content_hash": getattr(im, "content_hash", "") or "",
            "phash": getattr(im, "phash", "") or ""}
def property_json(db, p, imgs=None):
    if imgs is None:
        imgs = db.scalars(select(models.PropertyImage).where(models.PropertyImage.property_id == p.id)
                          .order_by(models.PropertyImage.sort_order)).all()
    meta = dict(getattr(p, "extraction", None) or {})
    if not meta:
        site, adapter, _ = extraction.site_for_url(p.source_url or "")
        meta = extraction.extraction_metadata(
            site=site, adapter=adapter, method="url" if p.source_url else "manual",
            fields=p.fields or {}, photos_count=len(imgs), conflicts=p.conflicts or [],
            completeness=p.completeness)
    else:
        meta["photos_count"] = len(imgs)
        meta["missing"] = missing_fields(p.fields or {})
        meta["conflicts"] = p.conflicts or []
        meta["fields_count"] = extraction.extraction_metadata(
            fields=p.fields or {})["fields_count"]
    return {"id": p.id, "source_url": p.source_url, "status": p.status, "warnings": p.warnings or [],
            "completeness": p.completeness, "conflicts": p.conflicts or [], "fields": p.fields or {},
            "features": p.features or [], "amenities": p.amenities or [], "nearby": p.nearby or [],
            "extra_specs": getattr(p, "extra_specs", None) or [],
            "extraction": meta,
            "previous_branding": p.previous_branding or {},
            "extracted_at": p.extracted_at.isoformat() if p.extracted_at else None,
            "photo_warnings": wm.brochure_photo_warnings(imgs),
            # Present only on the response right after an
            # "add more details" merge (transient, not stored).
            "manual_photo_order": bool(getattr(p, "manual_photo_order", False)),
            "merge_report": getattr(p, "_merge_report", None),
            "images": [image_json(i, db) for i in imgs]}
def _blocking_conflicts(prop):
    """Unresolved conflicts that must stop brochure/PDF creation:
    two strong sources for the same property disagree (parser marks
    these blocking=True). Descriptive conflicts (blocking=False)
    are surfaced for review but do not stop creation."""
    return [c for c in (getattr(prop, "conflicts", None) or [])
            if isinstance(c, dict) and c.get("blocking")]


def _require_no_blocking_conflicts(prop):
    blocking = _blocking_conflicts(prop)
    if blocking:
        fields = ", ".join(sorted({str(c.get("field") or "value")
                                    for c in blocking}))
        err(409,
            f"Some details still conflict ({fields}) — open Check "
            "details and pick the correct value before making the "
            "brochure or PDF.",
            "unresolved_conflicts",
            "Open Check details, pick the correct value for each "
            "highlighted field, then try again.")


def _require_brochure_no_blocking_conflicts(db, brochure, user):
    prop = org_get(db, models.Property, brochure.property_id, user,
                   "Property")
    _require_no_blocking_conflicts(prop)
    return prop


def _photo_warnings(db, property_id):
    """Print-time photo warnings for a property's included photos."""
    imgs = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == property_id)).all()
    return wm.brochure_photo_warnings(imgs)

def brochure_json(b, db=None):
    return {"id": b.id, "property_id": b.property_id, "profile_id": b.profile_id,
            "photo_warnings": (_photo_warnings(db, b.property_id)
                               if db is not None else []),
            "template_id": b.template_id, "layout": b.layout, "language": b.language,
            "status": b.status, "title": b.title, "settings": b.settings or {},
            "rendered": [k for k in (b.rendered or {}) if not k.startswith("_")],
            "preview_render_hash": _render_hashes(b).get("preview"),
            "deleted": bool(b.deleted_at),
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "updated_at": b.updated_at.isoformat() if b.updated_at else None}
# Two job lanes, one worker each: interactive work (preview, reading a
# listing, rendering a download) never waits behind a long photo clean
# or AI-model download, and vice versa. Within a lane, lower priority
# number runs first, then FIFO.
JOB_LANES = {"interactive": ("preview", "extract", "extract_input", "render"),
             "heavy": ("clean", "ai_setup")}
JOB_PRIORITY = {"preview": 0, "extract": 1, "extract_input": 1, "render": 2,
                "clean": 0, "ai_setup": 1}

def _lane_of(kind):
    return "heavy" if kind in JOB_LANES["heavy"] else "interactive"

def _queue_position(db, job):
    """1-based place in its lane's queue; 0 when not queued."""
    if db is None or job.status != "queued":
        return 0
    kinds = JOB_LANES[_lane_of(job.kind)]
    queued = db.scalars(select(models.Job).where(
        models.Job.status == "queued",
        models.Job.kind.in_(kinds))).all()
    queued.sort(key=lambda j: (JOB_PRIORITY.get(j.kind, 5),
                               j.created_at, j.id))
    for i, j in enumerate(queued):
        if j.id == job.id:
            return i + 1
    return 0

def job_json(j, db=None):
    result = dict(j.result or {})
    result.pop("detail", None)  # raw exception text never leaves the server
    if isinstance(result.get("extraction"), dict):
        result["extraction"] = dict(result["extraction"])
    return {"id": j.id, "job_id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress,
            "message": j.message, "property_id": j.property_id, "brochure_id": j.brochure_id,
            "error": j.error, "fix": j.fix, "result": result,
            "queue_position": _queue_position(db, j),
            "cancel_requested": bool(j.cancel_requested),
            "extraction": result.get("extraction")}

def _clean_job_for(db, image_id, org_id):
    """The queued/running clean job for one photo, if any."""
    if db is None:
        return None
    for job in db.scalars(select(models.Job).where(
            models.Job.org_id == org_id, models.Job.kind == "clean",
            models.Job.status.in_(("queued", "running")))).all():
        if (job.payload or {}).get("image_id") == image_id:
            return job
    return None

def _reset_clean_after_cancel(db, job):
    """A cancelled clean must not leave the photo pending/cleaning
    forever (the UI would poll a dead job). Delegates to the
    watermark service reset, which restores the pre-job status
    (not always "none") and never clobbers a newer queued clean."""
    if job.kind != "clean":
        return
    wm.reset_after_cancel(db, job)

def set_refresh_cookie(resp: Response, token: str):
    resp.set_cookie("app_refresh", token, httponly=True, samesite="lax",
                    secure=config.IS_PRODUCTION, max_age=config.REFRESH_TTL_DAYS * 86400, path="/api/auth")

def auth_payload(db, user):
    org = db.get(models.Organization, user.org_id)
    return {"access_token": security.make_access(user), "token_type": "bearer",
            "user": user_json(user), "organization": org_json(org), "role": user.role}

DEFAULT_SETTINGS = {"language": "en", "theme": "light", "retention_days": 365,
                    "ai": {"enabled": False, "provider": config.AI_PROVIDER, "model": config.AI_MODEL,
                           "base_url": config.AI_BASE_URL},
                    "watermark": {"auto_clean": True, "prefer": "auto",
                                  "confidence_threshold": wm.CONFIDENCE_THRESHOLD,
                                  "old_logo": {"enabled": False},
                                  "enhance": {"enabled": False,
                                              "options": {"exif": True,
                                                          "exposure": True,
                                                          "denoise": True,
                                                          "sharpen": True}},
                                  "taught_marks": []},
                    "format": {"currency": "PKR", "locale": "en-PK"}}
def get_settings(db, org_id):
    row = db.get(models.Settings, org_id)
    if not row:
        row = models.Settings(org_id=org_id, data=dict(DEFAULT_SETTINGS)); db.add(row); db.commit()
    merged = {**DEFAULT_SETTINGS, **(row.data or {})}
    merged["ai"] = {**DEFAULT_SETTINGS["ai"], **((row.data or {}).get("ai") or {})}
    merged["format"] = {**DEFAULT_SETTINGS["format"], **((row.data or {}).get("format") or {})}
    merged["watermark"] = {**DEFAULT_SETTINGS["watermark"],
                           **((row.data or {}).get("watermark") or {})}
    return row, merged

def wm_settings(db, org_id):
    return get_settings(db, org_id)[1].get("watermark") or {}

# ---------- schemas ----------
class RegisterIn(BaseModel):
    org_name: str = Field(min_length=1, max_length=200); name: str = Field(min_length=1, max_length=200)
    email: EmailStr; password: str = Field(min_length=8, max_length=200)
class LoginIn(BaseModel): email: EmailStr; password: str = Field(max_length=200)
class ResetRequestIn(BaseModel): email: EmailStr
class ResetConfirmIn(BaseModel): token: str = Field(max_length=200); new_password: str = Field(min_length=8, max_length=200)
class DeleteAccountIn(BaseModel): password: str = Field(max_length=200)
class ProfileIn(BaseModel):
    name: str = Field("", max_length=200); tagline: str = Field("", max_length=300)
    phones: list[str] = Field([], max_length=20); whatsapp: str = Field("", max_length=50)
    email: str = Field("", max_length=320); address: str = Field("", max_length=2000)
    website: str = Field("", max_length=500); social: dict = Field({}, max_length=50)
    colors: dict = Field({}, max_length=50); font: str = Field("", max_length=100)
    footer: str = Field("", max_length=2000); language: str = "en"
    default_template: str = brochure_mod.DEFAULT_TEMPLATE_ID
from pydantic import field_validator as _fv
class _ProfileValidators:
    pass
def _validate_profile(body):
    import re as _re
    if body.email and not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", body.email):
        err(400, "That email address does not look valid.", "validation", "Enter a valid email, or leave it blank.")
    _tid = brochure_mod.normalize_template_id(body.default_template)
    if _tid is None:
        err(400, "That design is not available.", "bad_template", "Choose one of the listed designs.")
    body.default_template = _tid  # legacy design migrates to the v2.5 default
    if body.language not in ("en", "ur"):
        err(400, "Language must be 'en' or 'ur'.", "validation", "Choose English or Urdu.")
    for k, v in (body.colors or {}).items():
        if v and not _re.match(r"^#[0-9a-fA-F]{3,8}$", str(v)):
            err(400, f"Colour '{k}' must be a hex colour like #0b63ce.", "validation", "Pick the colour again with the colour picker.")
    if body.font and body.font not in ("", "serif", "sans") + brochure_mod.FONT_FAMILIES:
        err(400, "That font is not available.", "validation", "Choose one of the listed fonts.")
    if body.website and _re.match(r"[a-z][a-z0-9+.-]*:", body.website.strip(), _re.I) \
            and not _re.match(r"https?://[^\s]+$", body.website.strip(), _re.I):
        # Bare domains (www.example.com) stay allowed; script/data
        # schemes must never reach the brochure QR code.
        err(400, "Website must start with http:// or https://.", "validation",
            "Enter the full website address, or leave it blank.")
    for ph in body.phones or []:
        if len(str(ph)) > 50:
            err(400, "A phone number is too long.", "validation", "Check the phone numbers.")
    for group in (body.social or {}, body.colors or {}):
        for k, v in group.items():
            if len(str(k)) > 100 or len(str(v)) > 500:
                err(400, "A profile entry is too long.", "validation",
                    "Shorten the social/colour entries and try again.")

class ExtractUrlIn(BaseModel):
    url: str = Field(max_length=2048)
    # "Add more details to this property": merge into this property
    # instead of creating a new one (must belong to the user's org).
    merge_into_property_id: str | None = Field(None, max_length=64)
class PasteIn(BaseModel):
    content: str = Field(max_length=2_000_000); kind: str = "text"
    source_url: str | None = Field(None, max_length=2048)
    merge_into_property_id: str | None = Field(None, max_length=64)
    # background=true: run as a job (progress + cancel), return job_id.
    # Default keeps the synchronous response old clients expect.
    background: bool = False
class ScreenshotsIn(BaseModel):
    # One OCR text per screenshot, in the order the user added them.
    # Reading happens on the user's device; only the words are sent.
    # No max_length here: the handler returns a plain-words 413 for
    # >12 screenshots (a Field cap would 422 before it runs).
    ocr_texts: list[str] = Field([])
    source_url: str | None = Field(None, max_length=2048)
    merge_into_property_id: str | None = Field(None, max_length=64)
    background: bool = False
class ManualIn(BaseModel):
    fields: dict = Field({}, max_length=100); features: list = Field([], max_length=100)
    amenities: list = Field([], max_length=100); nearby: list = Field([], max_length=100)
    extra_specs: list = Field([], max_length=100)
    merge_into_property_id: str | None = Field(None, max_length=64)
class CaptureIn(BaseModel):
    source_url: str | None = Field(None, max_length=2048)
    title: str = Field("", max_length=1000)
    html: str | None = Field(None, max_length=2_000_000)
    text: str | None = Field(None, max_length=2_000_000)
    image_urls: list[str] = Field([], max_length=200)
    captured_at: str | None = Field(None, max_length=64)
    # Photo bytes the user's own browser collected on the open listing page
    # (data URLs), so photos arrive even when the photo host blocks
    # server-side downloads. Capped and image-validated on save.
    image_data: list[str] = Field([], max_length=60)
    # Honest per-photo collection failures from the capture script, so a
    # partial photo set is reported instead of silently looking complete.
    photo_failures: list = Field([], max_length=200)
    photo_report: dict | list | None = None
    merge_into_property_id: str | None = Field(None, max_length=64)
    background: bool = False
class PropertyPatchIn(BaseModel):
    fields: dict = Field({}, max_length=100)
    features: list | None = Field(None, max_length=100)
    amenities: list | None = Field(None, max_length=100)
    nearby: list | None = Field(None, max_length=100)
    extra_specs: list | None = Field(None, max_length=100); status: str | None = None
class AttestIn(BaseModel): authorized: bool
class ImagePatchIn(BaseModel):
    caption: str | None = Field(None, max_length=500); included: bool | None = None; is_main: bool | None = None; sort_order: int | None = None
    rights_status: str | None = None; auto_clean: bool | None = None; confirm_rights: bool | None = None
    # Track F checker contract: per-image enhancement toggle and
    # user classification verdict (own_branding keep-teach / platform /
    # uncertain / none), persisted as a user-set verdict.
    enhanced: bool | None = None; wm_class: str | None = None
    label: str | None = Field(None, max_length=30)
    room_label: str | None = Field(None, max_length=30)
class CleanIn(BaseModel):
    confirm_rights: bool = False; prefer: str = "auto"
class ManualCleanIn(BaseModel):
    # Brush strokes in normalized working-photo coordinates.
    strokes: list[dict] = Field([], max_length=200)
    confirm_rights: bool = False; prefer: str = "auto"
class CleanMaskIn(BaseModel):
    confirm_rights: bool = False; strokes: list = Field([], max_length=200)
    rights_basis: str | None = None; expected_version: int | None = None
class CleanMaskUndoIn(BaseModel):
    expected_version: int | None = None
class TemplatePreviewIn(BaseModel):
    property_id: str; template_id: str; layout: str = "a4"
    language: str = "en"; profile_id: str | None = None
    settings: dict = Field({}, max_length=100)
class ReorderIn(BaseModel): property_id: str; ordered_ids: list[str] = Field(max_length=500)
class TransformIn(BaseModel): rotate: int = 0; crop: dict | None = None
class BrandingProposeIn(BaseModel): property_id: str; profile_id: str
class BrandingApplyIn(BaseModel):
    property_id: str; profile_id: str; change_ids: list[str] = Field([], max_length=200)
    attestation: bool = False; add_source_credit: bool = False
class BrochureIn(BaseModel):
    property_id: str; profile_id: str | None = None; template_id: str = brochure_mod.DEFAULT_TEMPLATE_ID
    layout: str = "a4"; language: str = "en"; title: str = Field("", max_length=500)
    settings: dict = Field({}, max_length=100)
class BrochurePatchIn(BaseModel):
    template_id: str | None = None; layout: str | None = None; language: str | None = None
    profile_id: str | None = None; title: str | None = Field(None, max_length=500)
    settings: dict | None = Field(None, max_length=100); status: str | None = None
class RenderIn(BaseModel): format: str = "pdf"
class PreviewIn(BaseModel): background: bool = False
class AiPolishIn(BaseModel): property_id: str
class PresetIn(BaseModel): name: str = Field(min_length=1, max_length=200); data: dict = Field({}, max_length=100)

# ---------- auth ----------
_login_attempts: dict = {}
_rate_hits: dict = {}
def _rate_limit(key: str, limit: int, window: int = 600):
    now = time.time()
    hits = [t for t in _rate_hits.get(key, []) if now - t < window]
    if len(hits) >= limit:
        err(429, "Too many attempts.", "rate_limited", "Wait a few minutes and try again.")
    hits.append(now); _rate_hits[key] = hits
    if len(_rate_hits) > 1000:
        # Bound memory: keys are attacker-chosen (IP+email), so expired
        # entries must not accumulate for the life of the process.
        for k in [k for k, v in _rate_hits.items()
                  if not v or now - v[-1] > window]:
            _rate_hits.pop(k, None)

@app.post("/api/auth/register")
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    _ip = request.client.host if request.client else "?"
    # Generous per-IP ceiling (shared office NATs register many users):
    # bounds a scripted account-creation flood without locking out a
    # legitimate burst. The tight limit stays per IP+email below.
    _rate_limit("register-ip:" + _ip, 300)
    _rate_limit("register:" + _ip + ":" + body.email.lower(), 10)
    email = body.email.lower()
    if db.scalar(select(models.User).where(models.User.email == email)):
        err(409, "An account with this email already exists.", "exists", "Sign in instead, or use password reset.")
    org = models.Organization(name=body.org_name); db.add(org); db.flush()
    user = models.User(org_id=org.id, name=body.name, email=email,
                       password_hash=security.hash_password(body.password), role="owner")
    db.add(user); db.flush()
    db.add(models.Settings(org_id=org.id, data=dict(DEFAULT_SETTINGS)))
    db.add(models.CompanyProfile(org_id=org.id, name=body.org_name))
    token, jti = security.make_refresh(user); user.refresh_jti = jti
    audit(db, user, "register", email)
    try:
        db.commit()
    except Exception:
        db.rollback()
        err(409, "An account with this email already exists.", "exists", "Sign in instead, or use password reset.")
    resp = JSONResponse(auth_payload(db, user)); set_refresh_cookie(resp, token); return resp

@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    now = time.time()
    if len(_login_attempts) > 1000:
        for k in [k for k, v in _login_attempts.items()
                  if not v or now - v[-1] > 600]:
            _login_attempts.pop(k, None)
    attempts = [t for t in _login_attempts.get(ip, []) if now - t < 600]
    if len(attempts) >= 20:
        err(429, "Too many sign-in attempts.", "rate_limited", "Wait 10 minutes and try again.")
    user = db.scalar(select(models.User).where(models.User.email == body.email.lower()))
    if user and user.locked_until and _aware(user.locked_until) > datetime.now(timezone.utc):
        err(423, "Account temporarily locked after failed sign-ins.", "locked",
            "Wait 15 minutes or use password reset.")
    _dummy = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHRzYWx0c2FsdA$RdescudvJCsgt3ub+b+dWRWJTmaaJObG"
    if not user:
        try: security.verify_password(body.password, _dummy)
        except Exception: pass
    if not user or not security.verify_password(body.password, user.password_hash):
        attempts.append(now); _login_attempts[ip] = attempts
        if user:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= 5:
                user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
            db.commit()
        err(401, "Email or password is incorrect.", "bad_credentials", "Check both and try again, or reset your password.")
    user.failed_logins = 0; user.locked_until = None
    token, jti = security.make_refresh(user); user.refresh_jti = jti
    audit(db, user, "login", ""); db.commit()
    resp = JSONResponse(auth_payload(db, user)); set_refresh_cookie(resp, token); return resp

@app.post("/api/auth/logout")
def logout(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    user.refresh_jti = None; audit(db, user, "logout", ""); db.commit()
    resp = JSONResponse({"message": "Signed out."}); resp.delete_cookie("app_refresh", path="/api/auth"); return resp

def _refresh_origin_ok(origin: str) -> bool:
    """CSRF guard for the cookie-based refresh: the Origin hostname must
    be this machine / the LAN / the Android app shell. Hostname is
    parsed properly, so lookalikes like 10.evil.example or
    192.168.1.1.evil.example (prefix-regex bypasses) are rejected."""
    import ipaddress
    from urllib.parse import urlparse
    try:
        u = urlparse(origin or "")
    except Exception:
        return False
    if u.scheme not in ("http", "https") or u.username or u.password:
        return False
    host = (u.hostname or "").lower().rstrip(".")
    if host in ("localhost", "appassets.androidplatform.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    return bool(ip.is_private) and not (
        ip.is_multicast or ip.is_unspecified or ip.is_reserved)

@app.post("/api/auth/refresh")
def refresh(request: Request, db: Session = Depends(get_db)):
    origin = request.headers.get("origin")
    if origin and not _refresh_origin_ok(origin):
        err(403, "Cross-site refresh blocked.", "csrf", "Sign in again from the app.")
    token = request.cookies.get("app_refresh", "")
    data = security.decode_token(token, "refresh")
    if not data: err(401, "Session expired.", "unauthorized", "Sign in again.")
    user = db.get(models.User, data.get("sub") or "")
    if not user or user.refresh_jti != data.get("jti"):
        err(401, "Session expired or revoked.", "unauthorized", "Sign in again.")
    new_token, jti = security.make_refresh(user); user.refresh_jti = jti; db.commit()
    resp = JSONResponse({"access_token": security.make_access(user), "token_type": "bearer"})
    set_refresh_cookie(resp, new_token); return resp

@app.get("/api/auth/me")
def me(db: Session = Depends(get_db), user=Depends(current_user)):
    org = db.get(models.Organization, user.org_id)
    return {"user": user_json(user), "organization": org_json(org), "role": user.role}

def _write_reset_log(email, text):
    # The log holds live reset tokens: create it owner-only (0600)
    # instead of inheriting the process umask.
    path = config.DATA_DIR / "password-reset.log"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    with os.fdopen(fd, "a") as f:
        f.write(f"{datetime.now(timezone.utc).isoformat()} {email} {text}\n")

@app.post("/api/auth/password-reset/request")
def reset_request(body: ResetRequestIn, request: Request, db: Session = Depends(get_db)):
    _rate_limit("reset:" + (request.client.host if request.client else "?") + ":" + body.email.lower(), 5)
    user = db.scalar(select(models.User).where(models.User.email == body.email.lower()))
    if user:
        token = secrets.token_urlsafe(32)
        user.reset_token_hash = security.hash_token(token)
        user.reset_expires = datetime.now(timezone.utc) + timedelta(hours=1)
        db.commit()
        text = f"Password reset token (valid 1 hour): {token}\nIf you did not request this, ignore this message."
        if config.SMTP_HOST:
            try:
                msg = EmailMessage(); msg["Subject"] = "Password reset"; msg["From"] = config.SMTP_FROM
                msg["To"] = user.email; msg.set_content(text)
                with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
                    s.starttls()
                    if config.SMTP_USER: s.login(config.SMTP_USER, config.SMTP_PASSWORD)
                    s.send_message(msg)
            except Exception:
                _write_reset_log(user.email, text)
        else:
            # Local/self-hosted mode: admin reads the server log file. Never returned by the API.
            _write_reset_log(user.email, text)
    return {"message": "If that email has an account, a reset token has been sent (or written to the server log in local mode)."}

@app.post("/api/auth/password-reset/confirm")
def reset_confirm(body: ResetConfirmIn, db: Session = Depends(get_db)):
    h = security.hash_token(body.token)
    user = db.scalar(select(models.User).where(models.User.reset_token_hash == h))
    if not user or not user.reset_expires or _aware(user.reset_expires) < datetime.now(timezone.utc):
        err(400, "Reset token is invalid or expired.", "bad_token", "Request a new reset token.")
    user.password_hash = security.hash_password(body.new_password)
    user.reset_token_hash = None; user.reset_expires = None; user.failed_logins = 0; user.locked_until = None
    user.refresh_jti = None; audit(db, user, "password_reset", ""); db.commit()
    return {"message": "Password updated. Sign in with the new password."}

@app.delete("/api/auth/account")
def delete_account(body: DeleteAccountIn, db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner")
    if not security.verify_password(body.password, user.password_hash):
        err(401, "Password is incorrect.", "bad_credentials", "Enter your current password to delete the account.")
    org_id = user.org_id
    org = db.get(models.Organization, org_id)
    db.delete(org); db.commit()
    shutil.rmtree(config.DATA_DIR / "orgs" / org_id, ignore_errors=True)
    resp = JSONResponse({"message": "Account and organization data deleted."})
    resp.delete_cookie("app_refresh", path="/api/auth"); return resp

# ---------- dashboard / settings / audit ----------
@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(select(func.count()).select_from(models.Organization)); dbok = "ok"
    except Exception:
        return JSONResponse(status_code=503, content={"status": "degraded", "version": config.VERSION, "db": "error"})
    return {"status": "ok", "version": config.VERSION, "db": dbok}

@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db), user=Depends(current_user)):
    oid = user.org_id
    def count(model, *conds):
        return db.scalar(select(func.count()).select_from(model).where(model.org_id == oid, *conds)) or 0
    storage = 0
    base = config.DATA_DIR / "orgs" / oid
    if base.exists():
        storage = sum(f.stat().st_size for f in base.rglob("*") if f.is_file())
    recent_b = db.scalars(select(models.Brochure).where(models.Brochure.org_id == oid,
                          models.Brochure.deleted_at.is_(None))
                          .order_by(models.Brochure.updated_at.desc()).limit(10)).all()
    recent_p = db.scalars(select(models.Property).where(models.Property.org_id == oid)
                          .order_by(models.Property.updated_at.desc()).limit(10)).all()
    return {"counts": {"brochures": count(models.Brochure, models.Brochure.deleted_at.is_(None)),
                       "drafts": count(models.Brochure, models.Brochure.status == "draft", models.Brochure.deleted_at.is_(None)),
                       "properties": count(models.Property), "images": count(models.PropertyImage)},
            "recent_brochures": [brochure_json(b, db) for b in recent_b],
            "recent_properties": [property_json(db, p) for p in recent_p],
            "usage": {"storage_bytes": storage}}

def _settings_out(settings: dict) -> dict:
    """Settings as the API returns them: stored file paths for the old
    logo / taught marks are server-internal and never exposed (they are
    managed only through their dedicated endpoints)."""
    import copy
    out = copy.deepcopy(settings or {})
    wmcfg = out.get("watermark")
    if isinstance(wmcfg, dict):
        if isinstance(wmcfg.get("old_logo"), dict):
            wmcfg["old_logo"].pop("logo_path", None)
        for mark in wmcfg.get("taught_marks") or []:
            if isinstance(mark, dict):
                mark.pop("logo_path", None)
    return out

@app.get("/api/settings")
def get_settings_ep(db: Session = Depends(get_db), user=Depends(current_user)):
    return _settings_out(get_settings(db, user.org_id)[1])

# Generic settings are allow-listed key by key. In particular the
# watermark old-logo / taught-marks records (which carry stored file
# paths that later get read/unlinked) can NEVER be set here; they have
# dedicated upload/delete endpoints. Unknown keys are ignored.
_SETTINGS_AI_KEYS = {"enabled", "provider", "model", "base_url"}
_SETTINGS_FORMAT_KEYS = {"currency", "locale"}
_SETTINGS_WM_KEYS = {"auto_clean", "prefer", "confidence_threshold", "enhance"}
_SETTINGS_ENHANCE_OPTION_KEYS = {"exif", "exposure", "denoise", "sharpen"}

def _settings_str(v, limit=500):
    return str(v)[:limit] if isinstance(v, str) else None

def _apply_settings(db, user, body):
    """Allow-listed settings merge shared by PUT /api/settings and
    backup restore. Caller commits."""
    if not isinstance(body, dict):
        err(400, "Settings must be an object.", "validation", "Send the settings to change.")
    row, current = get_settings(db, user.org_id)
    enhance_changed = False
    for k, v in body.items():
        if k == "ai" and isinstance(v, dict):
            ai = dict(current.get("ai") or {})
            for ak, av in v.items():
                if ak not in _SETTINGS_AI_KEYS:
                    continue
                if ak == "enabled":
                    ai[ak] = bool(av)
                elif ak == "provider":
                    if av not in ("", "ollama", "local", "huggingface", "hf",
                                  "custom", "openai-compatible"):
                        err(400, "AI provider must be ollama, huggingface or custom.",
                            "validation", "Choose a provider from the list.")
                    ai[ak] = av
                else:
                    sv = _settings_str(av)
                    if sv is None:
                        err(400, f"AI {ak} must be text.", "validation",
                            "Enter the value as text.")
                    ai[ak] = sv
            current["ai"] = ai
        elif k == "format" and isinstance(v, dict):
            fmt = dict(current.get("format") or {})
            for fk, fv in v.items():
                if fk in _SETTINGS_FORMAT_KEYS and isinstance(fv, str):
                    fmt[fk] = fv[:50]
            current["format"] = fmt
        elif k == "watermark" and isinstance(v, dict):
            wmcfg = dict(current.get("watermark") or {})
            for wk, wv in v.items():
                if wk not in _SETTINGS_WM_KEYS:
                    continue  # old_logo/taught_marks/logo_path: never here
                if wk == "auto_clean":
                    wmcfg[wk] = bool(wv)
                elif wk == "prefer":
                    if wv not in ("auto", "fast", "ai"):
                        err(400, "Cleaning preference must be auto, fast or ai.",
                            "validation", "Choose Auto, Fast or AI.")
                    wmcfg[wk] = wv
                elif wk == "confidence_threshold":
                    try:
                        fv = float(wv)
                        if not (0.0 <= fv <= 1.0): raise ValueError
                    except Exception:
                        err(400, "Confidence threshold must be between 0 and 1.",
                            "validation", "Enter a value like 0.65.")
                    wmcfg[wk] = fv
                elif wk == "enhance" and isinstance(wv, dict):
                    enh = dict(wmcfg.get("enhance") or {})
                    if "enabled" in wv:
                        enh["enabled"] = bool(wv["enabled"])
                        enhance_changed = True
                    if isinstance(wv.get("options"), dict):
                        opts = dict(enh.get("options") or {})
                        for ok_, ov in wv["options"].items():
                            if ok_ in _SETTINGS_ENHANCE_OPTION_KEYS:
                                opts[ok_] = bool(ov)
                        enh["options"] = opts
                        enhance_changed = True
                    wmcfg["enhance"] = enh
            current["watermark"] = wmcfg
        elif k == "retention_days":
            try:
                if isinstance(v, bool): raise ValueError
                iv = int(v)
                if iv < 0 or iv > 3650: raise ValueError
            except Exception:
                err(400, "Retention days must be a whole number between 0 and 3650.", "validation", "Enter a number of days, for example 90.")
            current[k] = iv
        elif k == "language":
            if v not in ("en", "ur"):
                err(400, "Language must be 'en' or 'ur'.", "validation", "Choose English or Urdu.")
            current[k] = v
        elif k == "theme":
            if v not in ("light", "dark"):
                err(400, "Theme must be 'light' or 'dark'.", "validation",
                    "Choose Light or Dark.")
            current[k] = v
        # unknown top-level keys are ignored (allow-list)
    if enhance_changed:
        _invalidate_rendered(db, org_id=user.org_id)
    row.data = current
    return current

@app.put("/api/settings")
def put_settings(body: dict, db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    current = _apply_settings(db, user, body)
    audit(db, user, "settings_update", ""); db.commit()
    return _settings_out(current)

@app.get("/api/audit")
def audit_list(db: Session = Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(models.AuditLog).where(models.AuditLog.org_id == user.org_id)
                      .order_by(models.AuditLog.created_at.desc()).limit(200)).all()
    return [{"action": r.action, "detail": r.detail,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]

# ---------- profiles / presets ----------
@app.get("/api/profiles")
def list_profiles(db: Session = Depends(get_db), user=Depends(current_user)):
    return [profile_json(p) for p in db.scalars(
        select(models.CompanyProfile).where(models.CompanyProfile.org_id == user.org_id)).all()]

@app.post("/api/profiles")
def create_profile(body: ProfileIn, db: Session = Depends(get_db), user=Depends(current_user)):
    _validate_profile(body)
    p = models.CompanyProfile(org_id=user.org_id, **body.model_dump()); db.add(p); db.commit()
    return profile_json(p)

@app.get("/api/profiles/{profile_id}")
def get_profile(profile_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    return profile_json(org_get(db, models.CompanyProfile, profile_id, user, "Profile"))

@app.put("/api/profiles/{profile_id}")
def update_profile(profile_id: str, body: ProfileIn, db: Session = Depends(get_db), user=Depends(current_user)):
    _validate_profile(body)
    p = org_get(db, models.CompanyProfile, profile_id, user, "Profile")
    for k, v in body.model_dump().items(): setattr(p, k, v)
    _invalidate_rendered(db, profile_id=p.id)
    db.commit(); return profile_json(p)

@app.delete("/api/profiles/{profile_id}")
def delete_profile(profile_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    p = org_get(db, models.CompanyProfile, profile_id, user, "Profile")
    logo = p.logo_path
    for b in db.scalars(select(models.Brochure).where(models.Brochure.profile_id == p.id)).all():
        b.profile_id = None
        _clear_rendered_files(b)
    db.delete(p); db.commit()
    if logo:
        try: abs_path(logo, user.org_id).unlink(missing_ok=True)
        except Exception: pass
    return {"message": "Profile deleted."}

def _upload_logo_sync(db, user, profile_id, data):
    p = org_get(db, models.CompanyProfile, profile_id, user, "Profile")
    if len(data) > 5 * 1024 * 1024:
        err(413, "Logo is larger than 5 MB.", "too_large", "Upload a smaller logo file.")
    dest = org_dir(user.org_id) / "logos"; dest.mkdir(exist_ok=True)
    try:
        result = process_image(data, dest, f"logo-{p.id[:8]}")
    except ValueError as e:
        err(400, str(e), "bad_image", "Upload a PNG, JPEG or WebP logo.")
    from PIL import Image
    has_transparency = False; warnings = []
    try:
        im = Image.open(io.BytesIO(data))
        has_transparency = im.mode in ("RGBA", "LA") or "transparency" in im.info
        if not has_transparency:
            warnings.append("Logo has no transparency; it will show with its background rectangle. "
                            "A transparent PNG usually looks better.")
    except Exception: pass
    # Keep original for logos (transparency), optimized copy otherwise
    p.logo_path = rel(result["original"] if has_transparency else result["optimized"])
    _invalidate_rendered(db, profile_id=p.id)
    db.commit()
    return {"logo_url": f"/api/profiles/{p.id}/logo-file", "has_transparency": has_transparency,
            "warnings": warnings}

@app.post("/api/profiles/{profile_id}/logo")
async def upload_logo(profile_id: str, file: UploadFile = File(...),
                      db: Session = Depends(get_db), user=Depends(current_user)):
    org_get(db, models.CompanyProfile, profile_id, user, "Profile")
    data = await _read_capped(file, 5 * 1024 * 1024)
    return await _offload(_upload_logo_sync, db, user, profile_id, data)

@app.get("/api/profiles/{profile_id}/logo-file")
def logo_file(profile_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.CompanyProfile, profile_id, user, "Profile")
    if not p.logo_path: err(404, "No logo uploaded.", "not_found", "Upload a logo first.")
    path = abs_path(p.logo_path, user.org_id)
    if not path.exists(): err(404, "Logo file is missing.", "not_found", "Upload the logo again.")
    return FileResponse(path)

@app.get("/api/brand-presets")
def list_presets(db: Session = Depends(get_db), user=Depends(current_user)):
    return [{"id": p.id, "name": p.name, "data": p.data} for p in db.scalars(
        select(models.BrandPreset).where(models.BrandPreset.org_id == user.org_id)).all()]

@app.post("/api/brand-presets")
def create_preset(body: PresetIn, db: Session = Depends(get_db), user=Depends(current_user)):
    p = models.BrandPreset(org_id=user.org_id, name=body.name, data=body.data); db.add(p); db.commit()
    return {"id": p.id, "name": p.name, "data": p.data}

@app.delete("/api/brand-presets/{preset_id}")
def delete_preset(preset_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.BrandPreset, preset_id, user, "Preset"); db.delete(p); db.commit()
    return {"message": "Preset deleted."}

# ---------- demo data (explicit user action only) ----------
DEMO_PROFILE_NAME = "Demo Company (Sample)"
@app.post("/api/demo/load")
def load_demo_data(db: Session = Depends(get_db), user=Depends(current_user)):
    """Clearly-labelled OPTIONAL demo data. Nothing is seeded at registration
    or startup; this runs only when the user explicitly asks for demo data.
    Idempotent: calling again returns the existing demo profile/property."""
    profile = db.scalar(select(models.CompanyProfile).where(
        models.CompanyProfile.org_id == user.org_id,
        models.CompanyProfile.name == DEMO_PROFILE_NAME))
    if not profile:
        profile = models.CompanyProfile(
            org_id=user.org_id, name=DEMO_PROFILE_NAME,
            tagline="Sample tagline — replace with your own",
            phones=["0300 0000000"], whatsapp="0300 0000000",
            email="demo@example.com", address="Sample Street, Lahore",
            website="https://example.com", social={},
            colors={"primary": "#0b3d91", "secondary": "#e8effa", "accent": "#0b63ce"},
            footer="Sample footer text")
        db.add(profile); db.flush()
    prop = None
    for cand in db.scalars(select(models.Property).where(
            models.Property.org_id == user.org_id)).all():
        if str((cand.fields or {}).get("title", {}).get("value", "")).startswith("Sample:"):
            prop = cand; break
    if not prop:
        def f(v): return make_field(v, "manual", "demo", 1.0, verified=True)
        demo_fields = {
            "title": f("Sample: 5 Marla House for Sale in DHA Phase 6, Lahore"),
            "category": f("house"), "purpose": f("sale"),
            "price_amount": f(25000000), "price_currency": f("PKR"),
            "city": f("Lahore"), "area_name": f("DHA Phase 6"),
            "address": f("Sample Street, DHA Phase 6, Lahore"),
            "area_value": f(5), "area_unit": f("marla"),
            "bedrooms": f(4), "bathrooms": f(4), "kitchens": f(1),
            "floors": f(2), "parking": f(1),
            "description_clean": f("Sample description. This is demo data created only "
                                   "because you asked for it; replace it with a real listing.")}
        prop = models.Property(org_id=user.org_id, status="ready",
            completeness=honest_completeness(demo_fields, photos_count=0)["completeness"],
            fields=demo_fields,
            features=[f("Terrace"), f("Near Park")], amenities=[], nearby=[])
        db.add(prop); db.flush()
    audit(db, user, "demo_load", "explicit demo data request"); db.commit()
    return {"demo": True,
            "message": "Demo (sample) profile and property loaded. Edit or delete them any time.",
            "profile": profile_json(profile), "property": property_json(db, prop)}

# ---------- properties & extraction ----------
def _field_dicts(items, source, source_ref=""):
    out = []
    for f in items or []:
        if isinstance(f, dict):
            out.append(f)
        elif f:
            out.append(make_field(f, source, source_ref, 0.8))
    return out


def _filter_embedded_photos(blobs):
    """Capture/saved-page photo bytes -> real listing photos only.

    Drops tiny images by ACTUAL dimensions (<200px on either side —
    96x96 icons and map thumbnails the capture script swept up),
    unreadable payloads, exact duplicates and near-duplicates (phash
    distance <= 5, keeping the SHARPEST copy by blur score + area).
    Kept photos stay in gallery sequence; cover choice and ordering
    happen in _arrange_photos, not by size here.
    Returns (kept_blobs, stats). Rights handling is untouched: kept
    photos still enter with unknown rights and the rights-gated
    watermark check, exactly as before."""
    from PIL import Image
    kept = []  # {blob, area, phash, digest}
    stats = {"small": 0, "duplicates": 0, "unreadable": 0}
    seen_digests = set()
    for blob in blobs or []:
        if not blob:
            continue
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen_digests:
            stats["duplicates"] += 1
            continue
        seen_digests.add(digest)
        try:
            with Image.open(io.BytesIO(blob)) as img:
                img.verify()
            with Image.open(io.BytesIO(blob)) as img:
                width, height = img.size
                rgb = img.convert("RGB")
                img_hash = phash(rgb)
                sharpness = blur_score(rgb)
        except Exception:
            stats["unreadable"] += 1
            continue
        if width < 200 or height < 200:
            stats["small"] += 1
            continue
        area = width * height
        dup_at = None
        for i, entry in enumerate(kept):
            if phash_distance(entry["phash"], img_hash) <= 5:
                dup_at = i
                break
        entry = {"blob": blob, "area": area, "phash": img_hash,
                 "digest": digest, "width": width, "height": height,
                 "blur_score": sharpness}
        if dup_at is not None:
            stats["duplicates"] += 1
            if photo_mod.dedupe_score(entry) > \
                    photo_mod.dedupe_score(kept[dup_at]):
                kept[dup_at] = entry  # sharpest copy, same gallery slot
            continue
        kept.append(entry)
    stats["phashes"] = [e["phash"] for e in kept]
    stats["digests"] = {e["digest"] for e in kept}
    return [e["blob"] for e in kept], stats


def _embedded_filter_warnings(stats) -> list:
    out = []
    if stats.get("small"):
        out.append(f"{stats['small']} tiny image(s) under 200px were skipped — "
                   "they were icons or map thumbnails, not listing photos.")
    if stats.get("duplicates"):
        out.append(f"{stats['duplicates']} duplicate photo(s) were skipped; "
                   "each photo is included once, sharpest copy kept.")
    if stats.get("unreadable"):
        out.append(f"{stats['unreadable']} captured photo(s) could not be read "
                   "and were skipped.")
    return out


def _photo_failure_warning(data: dict, saved_urls=None):
    """Honest warning from a capture payload's photo_failures /
    photo_report, or None when the capture reported no failures.

    A failure entry naming a photo whose bytes did arrive and were
    saved (saved_urls) is not a missing photo and never warns:
    warning is only for really missing photos. A bare count in
    photo_report is reduced only by URL-identified saved failures
    from the same payload, never by the saved-photo count alone."""
    saved_keys = {extraction._image_variant_key(u)
                  for u in (saved_urls or []) if u}
    saved_exact = {str(u) for u in (saved_urls or []) if u}

    def _is_saved(item):
        if not isinstance(item, dict):
            return False
        url = str(item.get("url") or item.get("src") or "")
        return bool(url) and (url in saved_exact
                              or extraction._image_variant_key(url)
                              in saved_keys)

    def scan(value):
        # (list_count, numeric_count, reasons, saved_filtered):
        # list counts already exclude saved photos; numeric counts
        # do not, so they are reconciled separately below.
        list_count, numeric_count, reasons, saved_filtered = 0, 0, [], 0
        if isinstance(value, list):
            items = [i for i in value if not _is_saved(i)]
            saved_filtered = len(value) - len(items)
            list_count = len(items)
            for item in items:
                reason = ""
                if isinstance(item, str):
                    reason = item
                elif isinstance(item, dict):
                    for key in ("reason", "error", "message", "status", "code"):
                        if item.get(key):
                            reason = str(item[key])
                            break
                reason = re.sub(r"https?://\S+", "", reason).strip()[:60]
                if reason and reason not in reasons and len(reasons) < 3:
                    reasons.append(reason)
        elif isinstance(value, dict):
            for key in ("failures", "failed", "errors", "failure_count",
                        "failed_count", "photos_failed"):
                v = value.get(key)
                if isinstance(v, list):
                    sub_list, _sub_num, sub_reasons, sub_saved = scan(v)
                    list_count = max(list_count, sub_list)
                    saved_filtered = max(saved_filtered, sub_saved)
                    reasons += [r for r in sub_reasons if r not in reasons]
                elif isinstance(v, (int, float)) and v:
                    numeric_count = max(numeric_count, int(v))
        return list_count, numeric_count, reasons[:3], saved_filtered
    list_a, _num_a, reasons_a, saved_a = scan(data.get("photo_failures"))
    list_b, num_b, reasons_b, saved_b = scan(data.get("photo_report"))
    # A numeric photo_report count describing the same failures as
    # the URL list must not resurrect saved photos as missing.
    count = max(list_a, list_b,
                max(0, num_b - max(saved_a, saved_b)))
    reasons_a = reasons_a or reasons_b
    if not count:
        return None
    reasons = reasons_a or reasons_b
    detail = f" ({'; '.join(reasons)})" if reasons else ""
    return (f"The capture could not collect {count} photo(s) from the page"
            f"{detail}; the photos that were collected are included — "
            "upload any missing photos yourself.")


def _merge_target(db, user, property_id):
    """Resolve an 'add more details' target inside the user's org.
    Another org's property (or a deleted one) is simply not found."""
    if not property_id:
        return None
    return org_get(db, models.Property, str(property_id), user, "Property")


def save_extracted(db, user, result, source_url=None, method="url",
                   cancel_check=None, merge_into=None, progress_cb=None):
    """Save one source's result. With merge_into (a Property), the new
    source is merged into that property via source_merge: existing
    values are never erased, disagreements become conflicts for the
    user to pick, photos dedupe against the ones already saved, and
    the response carries a plain merge_report."""
    fields = dict(result.get("fields") or {})
    # Split features/amenities/nearby even if a caller merged them.
    feat_vals = [f.get("value") if isinstance(f, dict) else f
                 for f in (result.get("features") or [])]
    features, amenities, nearby = split_features(feat_vals)
    for name in (result.get("amenities") or []):
        v = name.get("value") if isinstance(name, dict) else name
        if v and v not in amenities and v not in nearby:
            amenities.append(v)
    for name in (result.get("nearby") or []):
        v = name.get("value") if isinstance(name, dict) else name
        if v and v not in nearby:
            nearby.append(v)
    source_label = {"url": "url", "paste_text": "pasted_text", "paste_html": "pasted_html",
                    "upload_html": "upload", "bookmarklet_capture": "bookmarklet_capture",
                    "manual": "manual"}.get(method, method)
    warnings = list(result.get("warnings") or [])
    merge_report = None
    existing_images = []
    if merge_into is not None:
        prop = merge_into
        existing_images = db.scalars(select(models.PropertyImage).where(
            models.PropertyImage.property_id == prop.id)).all()
        existing = sm.normalize_bundle({
            "fields": prop.fields or {}, "features": prop.features or [],
            "amenities": prop.amenities or [], "nearby": prop.nearby or [],
            "extra_specs": prop.extra_specs or [],
            # Stale photo-failure warnings from an earlier source must
            # not keep marking the property incomplete once a later
            # source brings the photos; fresh failures re-add them.
            "warnings": [w for w in (prop.warnings or [])
                         if not re.search(
                             r"could not (collect|be downloaded)|photo "
                             r"download is turned off", str(w))],
            "conflicts": prop.conflicts or [],
            "previous_branding": prop.previous_branding or {},
            "source_url": prop.source_url,
            "images": [{"id": im.id, "source": im.source,
                        "source_url": im.source_url,
                        "source_site": im.source_site,
                        "caption": im.caption, "order": im.sort_order,
                        "is_main": im.is_main, "included": im.included,
                        "width": im.width, "height": im.height,
                        "bytes": im.bytes,
                        "content_hash": im.content_hash,
                        "phash": im.phash,
                        "rights_status": im.rights_status}
                       for im in existing_images],
        }, method="manual", source_url=prop.source_url or "")
        # Stored provenance wins over the placeholder method above.
        existing["methods"] = list(
            (prop.extraction or {}).get("methods")
            or [(prop.extraction or {}).get("method") or "manual"])
        incoming = sm.normalize_bundle({
            "fields": fields,
            "features": _field_dicts(features, source_label,
                                     source_url or ""),
            "amenities": _field_dicts(amenities, source_label,
                                      source_url or ""),
            "nearby": _field_dicts(nearby, source_label,
                                   source_url or ""),
            "extra_specs": result.get("extra_specs") or [],
            "warnings": warnings,
            "conflicts": result.get("conflicts") or [],
            "previous_branding": result.get("previous_branding") or {},
            "images": result.get("images") or [],
            "floor_plan_images": result.get("floor_plan_images") or [],
        }, method=method, source_url=source_url
            or result.get("source_url") or "")
        merged = sm.merge_bundles(existing, incoming)
        update = sm.to_property_update(merged)
        fields = update["fields"]
        if "description_clean" not in fields:
            desc = generate_description(
                fields,
                [f.get("value") for f in update["features"]
                 + update["amenities"] if isinstance(f, dict)])
            if desc:
                fields["description_clean"] = make_field(
                    desc, "ai_derived", "rule-template", 0.6,
                    original_text="")
        for key in ("features", "amenities", "nearby", "extra_specs",
                    "previous_branding", "conflicts"):
            setattr(prop, key, update[key])
        prop.fields = fields
        if not prop.source_url and update.get("source_url"):
            prop.source_url = update["source_url"]
        warnings = list(update["warnings"])
        merge_report = dict(merged["merge_report"])
        merge_report["methods"] = merged["methods"]
        merge_report["method"] = sm.normalize_method(method)
        if _blocking_conflicts(prop):
            prop.status = "review"
        prop.extracted_at = datetime.now(timezone.utc)
        _invalidate_rendered(db, property_id=prop.id)
        db.flush(); db.commit()
    else:
        if "description_clean" not in fields:
            desc = generate_description(fields, features + amenities)
            if desc:
                fields["description_clean"] = make_field(
                    desc, "ai_derived", "rule-template", 0.6,
                    original_text="")
        prop = models.Property(
            org_id=user.org_id,
            source_url=source_url or result.get("source_url"),
            fields=fields,
            features=_field_dicts(features, source_label,
                                  source_url or ""),
            amenities=_field_dicts(amenities, source_label,
                                   source_url or ""),
            nearby=_field_dicts(nearby, source_label, source_url or ""),
            extra_specs=result.get("extra_specs") or [],
            extraction=result.get("extraction") or {},
            previous_branding=result.get("previous_branding") or {},
            warnings=warnings, conflicts=result.get("conflicts") or [],
            completeness=result.get("completeness")
            if result.get("completeness") is not None
            else calc_completeness(
                fields, conflicts=result.get("conflicts"),
                photos_count=len(result.get("images") or [])))
        db.add(prop); db.flush(); db.commit()
    # Embedded photos from a saved .mhtml / capture (already on the
    # user's disk): filtered by actual dimensions, exact + near-
    # duplicate dedupe, largest first (so the main photo is the
    # largest real photo, not a 96x96 icon that arrived first).
    embedded_kept, embedded_stats = _filter_embedded_photos(
        result.get("embedded_images") or [])
    warnings += _embedded_filter_warnings(embedded_stats)
    # Photos already on the property (merge): a re-sent capture must
    # not duplicate them, by exact hash or near-duplicate phash.
    _prior_hashes = {im.content_hash for im in existing_images
                     if im.content_hash}
    _prior_phashes = [im.phash for im in existing_images if im.phash]
    _prior_urls = {str(im.source_url).strip().rstrip("/").lower()
                   for im in existing_images if im.source_url}
    seen_hashes = set(embedded_stats["digests"]) | _prior_hashes
    existing_phashes = list(embedded_stats["phashes"]) + _prior_phashes
    _photos_added = _photos_duplicate = 0
    _photo_total = len(embedded_kept) + len(
        list(result.get("images") or [])[:60])
    _photo_done = [0]
    def _photo_tick():
        _photo_done[0] += 1
        if progress_cb:
            progress_cb(min(_photo_done[0], _photo_total),
                        max(_photo_total, 1))
    for data in embedded_kept:
        _photo_tick()
        if hashlib.sha256(data).hexdigest() in _prior_hashes:
            _photos_duplicate += 1
            continue
        try:
            _im = add_image_bytes(db, user, prop, data, source="upload")
            if getattr(_im, "_dedupe_existing", False):
                _photos_duplicate += 1
            else:
                _photos_added += 1
        except Exception:
            warnings.append("One embedded photo from the saved page could not be read.")
    # Download listing photos (public URLs found on the page) if enabled.
    # Policy/robots/rate-limit/size/content-type all honoured; per-photo
    # failures are reported, never silently swallowed.
    if os.environ.get("BROCHURE_DOWNLOAD_IMAGES", "1") == "1" and result.get("images"):
        added, failures, skipped_junk, attempted = 0, [], 0, 0
        for url in list(result["images"][:60]) + [u for u in (result.get("floor_plan_images") or []) if u not in result["images"]][:10]:
            _photo_tick()
            if cancel_check and cancel_check():
                raise InterruptedError("Cancelled by user.")
            try:
                if extraction._is_junk_image_url(url):
                    skipped_junk += 1
                    continue  # map/icon/logo/avatar/ad/tiny — not a photo
                if str(url).strip().rstrip("/").lower() in _prior_urls:
                    _photos_duplicate += 1
                    continue  # already saved on this property (merge)
                attempted += 1
                if extraction.policy_blocked(url):
                    if embedded_kept:
                        # The capture already brought the photo bytes;
                        # re-downloading the same photos from a site
                        # whose terms block automated reading only
                        # manufactures "25 photos could not be
                        # downloaded" failures. Skip silently — any
                        # genuinely missing photos are reported by the
                        # capture's own photo-failure report.
                        continue
                    failures.append("a photo on a site whose terms do not allow automated reading")
                    continue
                current = extraction.validate_url(url)
                if not extraction.robots_allowed(current):
                    failures.append("a photo blocked by robots.txt")
                    continue
                extraction._rate_limit(extraction.urlparse(current).hostname or "")
                data = None
                for _hop in range(5):
                    with extraction.http_client(
                            timeout=15, follow_redirects=False,
                            headers={"User-Agent": config.USER_AGENT}) as c:
                        with c.stream("GET", current) as r:
                            if r.status_code in (301, 302, 303, 307, 308) \
                                    and r.headers.get("location"):
                                nxt = extraction.urljoin(current, r.headers["location"])
                                if extraction.policy_blocked(nxt):
                                    raise extraction.BlockedError(
                                        "Photo redirect to a policy-blocked site.")
                                current = extraction.validate_url(nxt)
                                # Redirect hops get the same robots +
                                # rate-limit checks as the first URL:
                                # a redirect must not launder a photo
                                # fetch past another host's robots.txt.
                                if not extraction.robots_allowed(current):
                                    raise extraction.BlockedError(
                                        "Photo redirect blocked by robots.txt.")
                                extraction._rate_limit(
                                    extraction.urlparse(current).hostname or "")
                                continue
                            if r.status_code != 200:
                                raise ValueError(f"HTTP {r.status_code}")
                            ctype = (r.headers.get("content-type") or "").lower()
                            if ctype and not ctype.startswith("image/"):
                                raise ValueError("not an image")
                            data = extraction._read_capped(r, config.MAX_IMAGE_BYTES)
                            break
                if data is None:
                    raise ValueError("too many redirects")
                if hashlib.sha256(data).hexdigest() in seen_hashes:
                    continue  # already saved from captured bytes
                # Actual dimensions + near-duplicate check: a downloaded
                # icon/map thumbnail or a second copy of a captured
                # photo is skipped, never imported as another photo.
                try:
                    from PIL import Image as _PILImage
                    with _PILImage.open(io.BytesIO(data)) as _img:
                        _w, _h = _img.size
                        _hash = phash(_img.convert("RGB"))
                except Exception:
                    _w = _h = 0
                    _hash = ""
                if _w and (_w < 200 or _h < 200):
                    skipped_junk += 1
                    continue
                seen_hashes.add(hashlib.sha256(data).hexdigest())
                _is_plan = url in (result.get("floor_plan_images") or [])
                im = add_image_bytes(
                    db, user, prop, data, source="url", source_url=current,
                    caption="Floor plan" if _is_plan else "",
                    room_label="floor_plan" if _is_plan else None,
                    room_label_confidence=0.95 if _is_plan else None)
                db.commit()
                if getattr(im, "phash", ""):
                    existing_phashes.append(im.phash)
                if getattr(im, "_dedupe_existing", False):
                    _photos_duplicate += 1
                else:
                    added += 1
            except InterruptedError:
                raise
            except Exception as e:
                failures.append(type(e).__name__)
        if skipped_junk:
            warnings.append(
                f"{skipped_junk} tiny image(s) under 200px were skipped — "
                "they were icons or map thumbnails, not listing photos.")
        if failures and embedded_kept:
            # Backstop for saved-page embeds (no link alignment):
            # photos already saved from embedded bytes are not
            # missing, so only failures beyond the saved count can
            # be really missing photos. "6 could not be downloaded"
            # while all 6 were saved must never warn.
            _missing = max(0, attempted - (len(embedded_kept) + added))
            failures = failures[:_missing]
        if failures:
            warnings.append(
                f"{len(failures)} photo(s) could not be downloaded "
                f"({', '.join(sorted(set(failures)))}); upload your own photos if needed.")
    prop.warnings = list(dict.fromkeys(warnings))
    warnings = prop.warnings
    # Final extraction metadata with the real photo count. On a merge
    # the earlier sources' metadata (site/methods) is kept and the new
    # method appended — the record shows every source that fed it.
    meta = dict(prop.extraction or {}) if merge_report is not None else {}
    meta.update(result.get("extraction") or {}) \
        if merge_report is None else None
    if merge_report is not None:
        meta["methods"] = merge_report["methods"]
    if not meta:
        site, adapter, _ = extraction.site_for_url(prop.source_url or "")
        meta = extraction.extraction_metadata(
            site=site, adapter=result.get("adapter") or adapter, method=method,
            fields=fields, conflicts=prop.conflicts)
    photo_count = db.scalar(select(func.count(models.PropertyImage.id)).where(
        models.PropertyImage.property_id == prop.id)) or 0
    if os.environ.get("BROCHURE_DOWNLOAD_IMAGES", "1") != "1" \
            and result.get("images") and not embedded_kept \
            and not photo_count:
        warnings.append("Photos were found but photo download is turned off on this "
                        "server; upload your own photos.")
        prop.warnings = warnings
    # Honest completeness with the real saved-photo state: missing
    # core fields, conflicts, no photos, or failed photos can never
    # read as 100% / "successful".
    _photos_failed = any(
        re.search(r"could not (collect|be downloaded)|photo download is "
                  r"turned off", str(w)) for w in warnings)
    prop.completeness = calc_completeness(
        fields, conflicts=prop.conflicts, photos_count=int(photo_count),
        photos_failed=_photos_failed)
    if meta.get("status") == "successful" and (
            not photo_count or _photos_failed or prop.conflicts):
        meta["status"] = "manual_review" if prop.conflicts else "partial"
        meta.setdefault("fallbacks", ["one_click_capture", "paste_text",
                                      "upload_html", "screenshot", "manual"])
    meta.update({"method": method, "photos_count": int(photo_count),
                 "completeness": prop.completeness,
                 "missing": missing_fields(fields), "conflicts": prop.conflicts,
                 "fields_count": extraction.extraction_metadata(fields=fields)["fields_count"]})
    if merge_report is not None:
        meta["methods"] = merge_report["methods"]
        # Real photo outcome of this merge (embedded + downloaded),
        # not just the URL-level dedupe estimate from source_merge.
        merge_report["added_images"] = _photos_added + (
            added if "added" in locals() else 0)
        merge_report["duplicate_images"] = (
            merge_report.get("duplicate_images", 0) + _photos_duplicate)
        merge_report["missing"] = meta["missing"]
        merge_report["conflicts"] = prop.conflicts or []
        merge_report["photos_count"] = int(photo_count)
        prop._merge_report = merge_report
    prop.extraction = meta
    _arrange_photos(db, prop)
    db.commit()
    return prop


def _image_file_paths(im):
    return [rp for rp in (im.file_path, im.original_path, im.thumb_path,
            im.cleaned_path, im.cleaned_thumb_path,
            getattr(im, "replacement_path", None),
            getattr(im, "replacement_thumb_path", None),
            getattr(im, "enhanced_path", None),
            getattr(im, "enhanced_thumb_path", None)) if rp]


def _unlink_image_files(user, paths):
    for rp in paths:
        try: abs_path(rp, user.org_id).unlink(missing_ok=True)
        except Exception: pass


def _ensure_blur(db, user, im):
    """Legacy rows have blur_score 0; measure once from the file.
    Also caches the mean colour used by the dedupe colour guard."""
    if not getattr(im, "blur_score", 0) or not getattr(im, "_mean_color", None):
        try:
            from PIL import Image as _PILImage
            with _PILImage.open(abs_path(im.file_path, user.org_id)) as _img:
                _rgb = _img.convert("RGB")
                if not getattr(im, "blur_score", 0):
                    im.blur_score = blur_score(_rgb)
                im._mean_color = list(_rgb.resize((1, 1)).getpixel((0, 0)))
        except Exception:
            pass
    return im.blur_score or 0.0


def _refresh_cover_score(im):
    _cs = photo_mod.cover_score(im)
    im.cover_score = _cs if math.isfinite(_cs) else -999.0
    return im.cover_score


def _arrange_photos(db, prop, user=None, force_order=False):
    """Cover choice + label-rank order for one property.

    A user-chosen main photo (is_main_user_set) and a manual drag order
    (manual_photo_order) are never overridden; force_order is the
    explicit "Arrange automatically" action, which clears the manual
    flag. Returns the ordered image rows."""
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == prop.id)
        .order_by(models.PropertyImage.sort_order)).all()
    if not rows:
        return rows
    for im in rows:
        if user is not None:
            _ensure_blur(db, user, im)
        if not photo_mod.normalize_room_label(getattr(im, "room_label", "")):
            im.room_label = "other"
        _refresh_cover_score(im)
    user_main = next((im for im in rows
                      if im.is_main and getattr(im, "is_main_user_set", False)
                      and im.included), None)
    cover = user_main or photo_mod.choose_cover(rows)
    if cover is not None:
        for im in rows:
            im.is_main = (im.id == cover.id)
    if force_order:
        prop.manual_photo_order = False
    if force_order or not getattr(prop, "manual_photo_order", False):
        ordered = photo_mod.auto_order(
            rows, cover_id=cover.id if cover else None)
        for idx, im in enumerate(ordered):
            im.sort_order = idx
        rows = ordered
    db.flush()
    return rows


def _transfer_photo_meta(winner, loser):
    """Dedupe: the sharpest copy keeps the loser's caption/label/main/
    order/included. Rights are NOT transferred — they stay with the
    kept copy's own source (a screenshot crop stays rights=unknown)."""
    if not (winner.caption or "").strip() and (loser.caption or "").strip():
        winner.caption = loser.caption
    loser_label = photo_mod.normalize_room_label(
        getattr(loser, "room_label", "")) or "other"
    winner_label = photo_mod.normalize_room_label(
        getattr(winner, "room_label", "")) or "other"
    if loser_label != "other" and (
            winner_label == "other"
            or getattr(loser, "room_label_user_set", False)):
        winner.room_label = loser_label
        winner.room_label_confidence = \
            getattr(loser, "room_label_confidence", 0.0) or 0.0
        winner.room_label_user_set = bool(
            getattr(loser, "room_label_user_set", False)
            or getattr(winner, "room_label_user_set", False))
    if loser.is_main:
        winner.is_main = True
        winner.is_main_user_set = bool(
            getattr(loser, "is_main_user_set", False)
            or getattr(winner, "is_main_user_set", False))
    winner.sort_order = min(winner.sort_order or 0, loser.sort_order or 0)
    winner.included = bool(winner.included and loser.included) \
        if loser.included is False else winner.included
    _refresh_cover_score(winner)


def add_image_bytes(db, user, prop, data: bytes, source="upload", source_url=None,
                    caption="", rights_status=None, room_label=None,
                    room_label_confidence=None, source_bbox=None,
                    detection_confidence=0.0):
    """Save one photo, deduping near-duplicates by phash cluster.

    If a near-duplicate already exists, the sharpest copy (blur score
    + area) is kept and the other removed, transferring caption, room
    label, main flag, order and included state. The returned row has
    ``_dedupe_existing=True`` when the pre-existing copy won."""
    dest = org_dir(user.org_id) / "images" / prop.id
    stem = secrets.token_hex(8)
    result = process_image(data, dest, stem)
    warnings = list(result["warnings"])
    existing = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == prop.id)).all()
    label = photo_mod.normalize_room_label(room_label or "")
    if label is None:
        label, label_conf = photo_mod.classify_room_label(caption)
    else:
        label_conf = room_label_confidence if room_label_confidence is not None \
            else 0.9
    wms = wm_settings(db, user.org_id)
    rights = wm.normalize_rights(rights_status) if rights_status else "unknown"
    im = models.PropertyImage(org_id=user.org_id, property_id=prop.id,
        file_path=rel(result["optimized"]), original_path=rel(result["original"]),
        thumb_path=rel(result["thumb"]), width=result["width"], height=result["height"],
        bytes=result["bytes"], caption=caption, included=True,
        is_main=not any(ex.is_main for ex in existing),
        sort_order=(max((ex.sort_order or 0) for ex in existing) + 1) if existing else 0,
        warnings=warnings,
        phash=result["phash"], source=source, source_url=source_url,
        label=label, room_label=label, room_label_confidence=float(label_conf),
        blur_score=float(result.get("blur_score") or 0.0),
        source_bbox=source_bbox or {},
        detection_confidence=float(detection_confidence or 0.0),
        content_hash=wm.content_hash_of(data),
        source_site=wm.source_site_of(source_url or getattr(prop, "source_url", None)),
        rights_status=rights,
        rights_confirmed_at=(wm.now() if rights in wm.ALLOWED_RIGHTS else None),
        rights_confirmed_by=(user.id if rights in wm.ALLOWED_RIGHTS else None),
        auto_clean=bool(wms.get("auto_clean", True)),
        clean_status="none")
    _refresh_cover_score(im)
    im._mean_color = result.get("mean_color")
    dupes = [ex for ex in existing if ex.phash
             and phash_distance(ex.phash, result["phash"]) <= 5]
    handled = False
    if dupes:
        for ex in dupes:
            _ensure_blur(db, user, ex)
        kept, dropped = photo_mod.dedupe_clusters(dupes + [im])
        # The colour guard may separate the new copy into its own
        # cluster (same phash, different photo): then it is no dupe.
        if im in dropped:
            winner = next(k for k in kept
                          if phash_distance(k.phash, im.phash) <= 5)
            for loser in dropped:
                if loser is not winner:
                    _transfer_photo_meta(winner, loser)
            # Existing copy is sharper: discard the new files, keep it.
            _unlink_image_files(user, _image_file_paths(im))
            _note = ("Duplicate photo removed — the sharpest copy "
                     "was kept.")
            if _note not in (winner.warnings or []):
                winner.warnings = list(winner.warnings or []) + [_note]
            winner._dedupe_existing = True
            db.flush()
            return winner
        existing_dropped = [d for d in dropped if d is not im]
        if existing_dropped:
            # New copy is sharper: remove the blurrier existing rows.
            for loser in existing_dropped:
                _transfer_photo_meta(im, loser)
            loser_paths = []
            for loser in existing_dropped:
                loser_paths += _image_file_paths(loser)
                db.delete(loser)
            _note = ("Duplicate photo removed — the sharpest copy "
                     "was kept.")
            if _note not in (im.warnings or []):
                im.warnings = list(im.warnings or []) + [_note]
            db.add(im); db.flush()
            _unlink_image_files(user, loser_paths)
            handled = True
    if not handled:
        db.add(im); db.flush()
    im._dedupe_existing = False
    # Automatic watermark check/clean in the background (rights-gated inside
    # the job: unknown rights -> detection + rights notice only).
    if im.auto_clean:
        wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
    return im



def _empty_extraction_err(method, source_url=""):
    err(422, "No listing details could be found in that input.",
        "empty_extraction",
        "Paste the full listing text, upload the saved listing page, or enter details by hand.",
        extraction=extraction.error_metadata(
            source_url or "", method, status="failed", error_code="empty_extraction",
            error_message="No listing details could be found in that input."))


@app.post("/api/extract/url")
def extract_url(body: ExtractUrlIn, db: Session = Depends(get_db), user=Depends(current_user)):
    _merge_target(db, user, body.merge_into_property_id)  # 404 if not ours
    try:
        normalized = extraction.normalize_url_syntax(body.url)
        if not extraction.policy_blocked(normalized):
            extraction.validate_url(normalized)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url",
            "Paste a public http/https listing link, or use Paste/Upload instead.",
            extraction=extraction.error_metadata(
                body.url, "url", status="invalid_url", error_code="invalid_url",
                error_message=str(e)))
    # Dedupe an identical in-flight job for this org.
    for existing in db.scalars(select(models.Job).where(
            models.Job.org_id == user.org_id, models.Job.kind == "extract",
            models.Job.status.in_(("queued", "running")))).all():
        if (existing.payload or {}).get("url") == normalized and \
                (existing.payload or {}).get("merge_into_property_id") == \
                body.merge_into_property_id:
            return {"job_id": existing.id}
    job = models.Job(org_id=user.org_id, user_id=user.id, kind="extract",
                     payload={"url": normalized,
                              "merge_into_property_id":
                                  body.merge_into_property_id},
                     message="Searching… checking the site and whether "
                             "direct reading is allowed…")
    db.add(job); audit(db, user, "extract_url", normalized); db.commit()
    return {"job_id": job.id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    return job_json(org_get(db, models.Job, job_id, user, "Job"), db)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    job = org_get(db, models.Job, job_id, user, "Job")
    if job.status in ("queued", "running"):
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.message = "Cancelled"
            _reset_clean_after_cancel(db, job)
            _discard_job_input(job)
        db.commit()
    return job_json(job, db)

def _discard_job_input(job):
    """Remove a background input job's stored payload files."""
    rel_path = (job.payload or {}).get("input_file")
    if not rel_path:
        return
    try:
        path = abs_path(rel_path, job.org_id)
        meta = {}
        if path.exists():
            try:
                meta = json.loads(path.read_text())
            except Exception:
                meta = {}
            path.unlink(missing_ok=True)
        data_name = meta.get("data_file")
        if data_name:
            (path.parent / data_name).unlink(missing_ok=True)
    except Exception:
        pass

def _enqueue_input_job(db, user, method, payload, data_bytes=None):
    """Queue paste/capture/screenshots/upload/screenshot work as a
    background job with real progress + cancel. The (possibly large)
    input lives in a file under the org's data dir, never in the job
    row, and is deleted when the job ends."""
    job_dir = org_dir(user.org_id) / "jobs"
    job_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(12)
    payload = dict(payload)
    if data_bytes is not None:
        data_name = f"{token}.bin"
        (job_dir / data_name).write_bytes(data_bytes)
        payload["data_file"] = data_name
    input_path = job_dir / f"{token}.json"
    input_path.write_text(json.dumps(payload))
    job = models.Job(org_id=user.org_id, user_id=user.id,
                     kind="extract_input",
                     payload={"method": method,
                              "input_file": rel(input_path)},
                     message="Queued")
    db.add(job); db.commit()
    return {"job_id": job.id, "status": job.status,
            "queue_position": _queue_position(db, job)}


def _result_from_text(content, source_url, method="paste_text"):
    from .parser import description_from_paste, title_from_paste
    parsed = parse_text(content, "pasted_text", source_url or "")
    fields = dict(parsed["fields"])
    paste_title = title_from_paste(content)
    if paste_title:
        fields.setdefault("title", make_field(paste_title, "pasted_text", "", 0.6))
    # A lone short headline with no parsed details is garbage, not a listing.
    if not parsed["fields"] and not (paste_title and len(content.strip()) > 80):
        return None
    fields["description_original"] = make_field(content[:8000], "pasted_text", "", 0.9)
    clean = description_from_paste(content)  # no prose -> generated from facts later, never the raw labelled text
    if clean:
        fields["description_clean"] = make_field(clean[:8000], "pasted_text", "", 0.8)
    site, adapter, _ = extraction.site_for_url(source_url or "")
    result = {"fields": fields, "features": parsed["features"],
              "amenities": parsed.get("amenities") or [],
              "nearby": parsed.get("nearby") or [],
              "extra_specs": parsed.get("extra_specs") or [],
              "warnings": parsed.get("warnings") or [], "conflicts": [],
              "images": [], "previous_branding": detect_branding(content),
              "completeness": calc_completeness(fields), "source_url": source_url,
              "adapter": adapter}
    result["extraction"] = extraction.extraction_metadata(
        site=site, adapter=adapter, method=method, fields=fields, photos_count=0)
    return result


def _paste_sync(db, user, body, stage_cb=None, cancel_check=None,
                progress_cb=None):
    # body: PasteIn or a plain dict (background job payload)
    if isinstance(body, dict):
        body = PasteIn(**body)
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled by user.")
    if stage_cb:
        stage_cb(20, "Reading your text…")
    target = _merge_target(db, user, body.merge_into_property_id)
    if body.kind not in ("text", "html"):
        err(400, "Paste kind must be 'text' or 'html'.", "bad_kind",
            "Choose Paste text or Paste HTML and try again.")
    if len(body.content) > 2_000_000:
        err(413, "Pasted content is too large.", "too_large", "Paste just the listing text/page source.")
    if not (body.content or "").strip():
        _empty_extraction_err("paste_text" if body.kind == "text" else "paste_html",
                              body.source_url or "")
    try:
        source_url = extraction.validate_source_url(body.source_url)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "Remove or correct the source link.",
            extraction=extraction.error_metadata(
                body.source_url or "", "paste_text", status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    method = "paste_html" if body.kind == "html" else "paste_text"
    try:
        if body.kind == "html":
            result = extraction.extract_from_html(body.content, source_url or "",
                                                 method="paste_html")
            if result["extraction"]["fields_count"] == 0 and not result["images"]:
                _empty_extraction_err(method, source_url or "")
        else:
            result = _result_from_text(body.content, source_url, method="paste_text")
            if result is None:
                _empty_extraction_err(method, source_url or "")
    except extraction.BlockedError as e:
        err(422, str(e), e.code, e.fix,
            extraction=extraction.error_metadata(
                source_url or "", method, status="access_restricted",
                error_code=e.code, error_message=str(e)))
    if stage_cb:
        stage_cb(55, "Saving property and photos…")
    prop = save_extracted(db, user, result, source_url, method=method,
                          merge_into=target, cancel_check=cancel_check,
                          progress_cb=progress_cb)
    audit(db, user, "extract_paste", body.kind); db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"]}


@app.post("/api/extract/paste")
def extract_paste(body: PasteIn, db: Session = Depends(get_db), user=Depends(current_user)):
    if body.background:
        _merge_target(db, user, body.merge_into_property_id)
        return _enqueue_input_job(db, user, "paste", body.model_dump())
    return _paste_sync(db, user, body)


def _decode_upload(data: bytes) -> str:
    head = data[:4096].decode("ascii", "ignore")
    m = re.search(r"charset=[\"']?([\w-]+)", head, re.I)
    for enc in ([m.group(1)] if m else []) + ["utf-8", "cp1256"]:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


def _save_capture(db, user, data: dict, method="bookmarklet_capture", merge_into=None,
                  stage_cb=None, cancel_check=None, progress_cb=None):
    """Shared capture import (bookmarklet JSON / uploaded capture file).
    Authenticated in-app only; no token ever lives on a third-party site."""
    # Uploaded capture JSON bypasses the CaptureIn schema, so types are
    # checked here: a dict/list in a string field used to 500 deep in
    # the extractor instead of returning a clean 400.
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled by user.")
    if stage_cb:
        stage_cb(20, "Reading the captured page…")
    if not isinstance(data, dict):
        err(400, "That capture file is not valid.", "bad_capture",
            "Upload the capture file the bookmarklet saved, or paste the listing text.")
    for _k in ("source_url", "title", "html", "text"):
        if data.get(_k) is not None and not isinstance(data.get(_k), str):
            err(400, "That capture file is not valid.", "bad_capture",
                "Upload the capture file the bookmarklet saved, or paste the listing text.")
    for _k in ("image_urls", "image_data", "photo_failures"):
        if data.get(_k) is not None and not isinstance(data.get(_k), list):
            err(400, "That capture file is not valid.", "bad_capture",
                "Upload the capture file the bookmarklet saved, or paste the listing text.")
    source_url_raw = data.get("source_url") or ""
    try:
        source_url = extraction.validate_source_url(source_url_raw)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "The captured page link is not a valid public link.",
            extraction=extraction.error_metadata(
                source_url_raw, method, status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    html = data.get("html") or ""
    text = data.get("text") or ""
    if len(html) > 2_000_000 or len(text) > 2_000_000:
        err(413, "Captured content is too large.", "too_large",
            "Capture just the listing page, or paste its text.")
    image_urls, bad_image_idx, junk_image_idx = [], set(), set()
    for _i, u in enumerate((data.get("image_urls") or [])[:60]):
        try:
            valid = extraction.validate_source_url(u)
        except Exception:
            bad_image_idx.add(_i)
            continue
        if valid and extraction._is_junk_image_url(valid):
            junk_image_idx.add(_i)  # map/icon/logo/avatar/ad/tiny link
            continue
        image_urls.append(valid)
    try:
        if html.strip():
            result = extraction.extract_from_html(html, source_url or "", method=method)
        elif text.strip():
            result = _result_from_text(text, source_url, method=method)
            if result is None:
                result = {"fields": {}, "features": [], "amenities": [], "nearby": [],
                          "extra_specs": [], "warnings": [], "conflicts": [], "images": [],
                          "previous_branding": detect_branding(text),
                          "source_url": source_url}
        else:
            result = {"fields": {}, "features": [], "amenities": [], "nearby": [],
                      "extra_specs": [], "warnings": [], "conflicts": [], "images": [],
                      "previous_branding": {}, "source_url": source_url}
    except extraction.BlockedError as e:
        err(422, str(e), e.code, e.fix,
            extraction=extraction.error_metadata(
                source_url or "", method, status="access_restricted",
                error_code=e.code, error_message=str(e)))
    title = (data.get("title") or "").strip()
    if title and "title" not in result["fields"]:
        result["fields"]["title"] = make_field(title[:300], "bookmarklet_capture",
                                               source_url or "", 0.7)
    # Captured photo links go through the same variant dedupe as parsed
    # pages, so size variants of one photo do not duplicate.
    merged = [(u, 0) for u in result["images"]] + \
             [(u, 0) for u in image_urls if u]
    result["images"] = extraction._dedupe_image_variants(merged)
    # Bad/junk link warnings are added after the embedded-photo
    # pass below, excluding links whose photo bytes were saved.
    # Photo bytes captured by the user's browser (one-click route).
    # image_data[i] belongs to image_urls[i] ('' when that photo
    # could not be copied), so keep the index: a photo whose bytes
    # arrived and were saved must never be re-downloaded from its
    # link or reported as a download/collection failure.
    embedded = []
    embedded_indexed = []  # (image_urls index, blob)
    embedded_total = 0
    _b64_cap = (config.MAX_IMAGE_BYTES * 4 // 3) + 1024
    for _idx, item in enumerate((data.get("image_data") or [])[:60]):
        if embedded_total >= 60 * 1024 * 1024:
            break  # aggregate cap: one capture cannot exhaust memory/disk
        try:
            raw = str(item)
            if raw.startswith("data:"):
                raw = raw.split(",", 1)[1] if "," in raw else ""
            if len(raw) > _b64_cap:
                continue  # reject before decoding an oversized payload
            blob = __import__("base64").b64decode(raw, validate=False)
        except Exception:
            continue
        if blob and len(blob) <= config.MAX_IMAGE_BYTES:
            embedded.append(blob)
            embedded_indexed.append((_idx, blob))
            embedded_total += len(blob)
    # Actual-dimension filter + exact/near-duplicate dedupe, largest
    # first (main photo = largest real photo). save_extracted applies
    # the same filter for saved-page embeds; here it also makes the
    # empty-capture check below honest when every byte was junk.
    embedded, embedded_stats = _filter_embedded_photos(embedded)
    result.setdefault("warnings", []).extend(
        _embedded_filter_warnings(embedded_stats))
    # Which aligned photo links are already saved from their bytes?
    # Exact copies and near-duplicates of a kept photo count as
    # saved; a filtered-out tiny/unreadable copy does not.
    _raw_image_urls = (data.get("image_urls") or [])[:60]
    saved_photo_urls, saved_photo_idx = [], set()
    for _idx, _blob in embedded_indexed:
        if _idx >= len(_raw_image_urls) or not _raw_image_urls[_idx]:
            continue
        _saved = hashlib.sha256(_blob).hexdigest() in \
            embedded_stats["digests"]
        if not _saved and embedded_stats["phashes"]:
            try:
                from PIL import Image as _PILImage
                with _PILImage.open(io.BytesIO(_blob)) as _img:
                    _hash = phash(_img.convert("RGB"))
                _saved = any(phash_distance(p, _hash) <= 5
                             for p in embedded_stats["phashes"] if p)
            except Exception:
                _saved = False
        if _saved:
            saved_photo_urls.append(str(_raw_image_urls[_idx]))
            saved_photo_idx.add(_idx)
    if embedded:
        result["embedded_images"] = embedded
        # Photo bytes already arrived from the user's browser: never
        # re-download the same photos — from a policy-blocked host
        # (terms-blocked failures) or any other host (the saved
        # photos were reported as "6 could not be downloaded").
        _saved_keys = {extraction._image_variant_key(u)
                       for u in saved_photo_urls}
        result["images"] = [
            u for u in result["images"]
            if not extraction.policy_blocked(u)
            and extraction._image_variant_key(u) not in _saved_keys]
        if result.get("floor_plan_images"):
            result["floor_plan_images"] = [
                u for u in result["floor_plan_images"]
                if not extraction.policy_blocked(u)
                and extraction._image_variant_key(u) not in _saved_keys]
    _bad = len(bad_image_idx - saved_photo_idx)
    if _bad:
        result.setdefault("warnings", []).append(
            f"{_bad} captured photo link(s) were not valid and were skipped.")
    _junk = len(junk_image_idx - saved_photo_idx)
    if _junk:
        result.setdefault("warnings", []).append(
            f"{_junk} captured image link(s) were skipped because they "
            "were maps, icons or tiny thumbnails, not listing photos.")
    failure_warning = _photo_failure_warning(
        data, saved_urls=saved_photo_urls)
    if failure_warning:
        result.setdefault("warnings", []).append(failure_warning)
    fields_count = extraction.extraction_metadata(fields=result["fields"])["fields_count"]
    if fields_count == 0 and not result["images"] and not embedded:
        _empty_extraction_err(method, source_url or "")
    site, adapter, _ = extraction.site_for_url(source_url or "")
    result["adapter"] = result.get("adapter") or adapter
    result["extraction"] = extraction.extraction_metadata(
        site=site, adapter=result["adapter"], method=method, fields=result["fields"],
        photos_count=len(result["images"]) + len(embedded),
        conflicts=result.get("conflicts") or [])
    if data.get("captured_at"):
        result["extraction"]["captured_at"] = str(data["captured_at"])[:64]
    if merge_into is None and data.get("merge_into_property_id"):
        merge_into = _merge_target(db, user,
                                   data.get("merge_into_property_id"))
    if stage_cb:
        stage_cb(55, "Saving property and photos…")
    prop = save_extracted(db, user, result, source_url, method=method,
                          merge_into=merge_into, cancel_check=cancel_check,
                          progress_cb=progress_cb)
    audit(db, user, "extract_capture", source_url or ""); db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"]}


@app.post("/api/extract/capture")
def extract_capture(body: CaptureIn, db: Session = Depends(get_db), user=Depends(current_user)):
    if body.background:
        _merge_target(db, user, body.merge_into_property_id)
        return _enqueue_input_job(db, user, "capture", body.model_dump())
    return _save_capture(db, user, body.model_dump(), method="bookmarklet_capture")

def _is_image_upload(name: str, data: bytes) -> bool:
    if name.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
        return True
    return data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" \
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


def _screenshot_candidates(data, ocr_boxes=None):
    try:
        return photo_mod.detect_screenshot_photos(data, ocr_boxes=ocr_boxes)
    except Exception:
        return []


def _empty_screenshot_result(source_url=""):
    """Photo-only screenshot (e.g. a gallery): no details are invented,
    the property starts empty for the user to fill in Check details."""
    site, adapter, _ = extraction.site_for_url(source_url or "")
    return {"fields": {}, "features": [], "amenities": [], "nearby": [],
            "extra_specs": [], "conflicts": [], "images": [],
            "embedded_images": [], "previous_branding": {},
            "warnings": ["No listing words could be read from the "
                         "screenshot(s), so no details were filled in — "
                         "the photos found in them were added below. "
                         "Please add the details by hand."],
            "adapter": adapter, "completeness": 0.0,
            "extraction": extraction.extraction_metadata(
                site=site, adapter=adapter, method="screenshot_ocr",
                fields={}, photos_count=0, conflicts=[])}


def _save_screenshot_photos(db, user, prop, shots):
    """Save reviewed/auto crops. shots: [{data, index, crops}] where each
    crop is {bbox, confidence}. Rights stay unknown (rights gate: the
    watermark check runs detection-only until rights are confirmed)."""
    from PIL import Image as _PILImage
    saved = duplicates = 0
    for shot in shots:
        data = shot["data"]
        try:
            with _PILImage.open(io.BytesIO(data)) as _img:
                shot_w, shot_h = _img.size
        except Exception:
            continue
        for crop in shot.get("crops") or []:
            bbox = crop.get("bbox") or {}
            try:
                x, y = int(bbox["x"]), int(bbox["y"])
                w, h = int(bbox["w"]), int(bbox["h"])
            except Exception:
                continue
            x = max(0, min(x, shot_w - 1)); y = max(0, min(y, shot_h - 1))
            w = min(w, shot_w - x); h = min(h, shot_h - y)
            if w < 40 or h < 40:
                continue
            try:
                blob = photo_mod.crop_screenshot(
                    data, {"x": x, "y": y, "w": w, "h": h})
                im = add_image_bytes(
                    db, user, prop, blob, source="screenshot",
                    rights_status="unknown",
                    source_bbox={"screenshot_index": shot.get("index", 0),
                                 "x": x, "y": y, "w": w, "h": h,
                                 "screenshot_width": shot_w,
                                 "screenshot_height": shot_h},
                    detection_confidence=float(
                        crop.get("confidence") or 0.0))
            except Exception:
                continue
            if getattr(im, "_dedupe_existing", False):
                duplicates += 1
            else:
                saved += 1
    if saved or duplicates:
        _arrange_photos(db, prop, user=user)
        _invalidate_rendered(db, property_id=prop.id)
    db.flush()
    return saved, duplicates


def _parse_json_form(raw, default, label):
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except Exception:
        err(400, f"{label} could not be read.", "validation",
            "Try adding the screenshots again.")


def _save_screenshot(db, user, data: bytes, ocr_text: str = "", source_url=None, merge_into=None,
                     stage_cb=None, cancel_check=None, progress_cb=None):
    """Screenshot import: OCR text may come from the phone app's on-device
    reader; otherwise the server OCRs the image. Facts are parsed from the
    read text only, and every value is flagged for user checking."""
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled by user.")
    if stage_cb:
        stage_cb(20, "Reading the screenshot…")
    crops = [c for c in _screenshot_candidates(data) if c["suggested"]]
    try:
        result = extraction.extract_from_screenshot(data, ocr_text or None, source_url or "")
    except extraction.FetchError as e:
        if not crops:
            err(422, str(e), e.code, e.fix,
                extraction=extraction.error_metadata(
                    source_url or "", "screenshot_ocr", status=e.status,
                    error_code=e.code, error_message=str(e)))
        result = _empty_screenshot_result(source_url or "")
    if stage_cb:
        stage_cb(55, "Saving property and photos…")
    prop = save_extracted(db, user, result, source_url, method="screenshot_ocr",
                          merge_into=merge_into, cancel_check=cancel_check,
                          progress_cb=progress_cb)
    saved, duplicates = _save_screenshot_photos(
        db, user, prop, [{"data": data, "index": 0, "crops": crops}])
    audit(db, user, "extract_screenshot", "device_ocr" if ocr_text else "server_ocr")
    db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"],
            "screenshots": {"count": 1, "photos_found": len(crops),
                            "photos_saved": saved,
                            "photos_duplicate": duplicates}}


@app.post("/api/extract/screenshot")
async def extract_screenshot(file: UploadFile = File(...), ocr_text: str = Form(""),
                             source_url: str = Form(""),
                             merge_into_property_id: str = Form(""),
                             background: str = Form(""),
                             db: Session = Depends(get_db), user=Depends(current_user)):
    data = await _read_capped(file, config.MAX_IMAGE_BYTES)
    if len(data) > config.MAX_IMAGE_BYTES:
        err(413, "Screenshot is too large.", "too_large",
            f"Upload a screenshot under {config.MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    try:
        source = extraction.validate_source_url(source_url)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "Remove or correct the source link.",
            extraction=extraction.error_metadata(
                source_url, "screenshot_ocr", status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    if len(ocr_text or "") > 200000:
        err(413, "Screenshot text is too large.", "too_large", "Use a smaller screenshot.")
    if not _is_image_upload((file.filename or "").lower(), data):
        err(400, "That file is not a screenshot image.", "bad_image", "Upload a PNG or JPEG screenshot.")
    target = _merge_target(db, user, merge_into_property_id or None)
    if str(background).lower() in ("1", "true", "yes", "on"):
        return _enqueue_input_job(
            db, user, "screenshot",
            {"ocr_text": ocr_text, "source_url": source,
             "merge_into_property_id": merge_into_property_id or None},
            data_bytes=data)
    # Server OCR is heavy: never on the event loop.
    return await _offload(_save_screenshot, db, user, data, ocr_text,
                          source, target)



MAX_SCREENSHOTS = 12


def _screenshots_sync(db, user, body, stage_cb=None, cancel_check=None,
                      progress_cb=None):
    if isinstance(body, dict):
        body = ScreenshotsIn(**body)
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled by user.")
    if stage_cb:
        stage_cb(20, "Reading the screenshot words…")
    target = _merge_target(db, user, body.merge_into_property_id)
    texts = [t for t in (body.ocr_texts or []) if isinstance(t, str)]
    if len(texts) > MAX_SCREENSHOTS:
        err(413, f"Too many screenshots — add up to {MAX_SCREENSHOTS} at a time.",
            "too_large", "Remove some screenshots and try again.")
    if any(len(t) > 200000 for t in texts) or sum(len(t) for t in texts) > 1000000:
        err(413, "Screenshot text is too large.", "too_large",
            "Use fewer or smaller screenshots.")
    try:
        source = extraction.validate_source_url(body.source_url)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "Remove or correct the source link.",
            extraction=extraction.error_metadata(
                body.source_url or "", "screenshot_ocr", status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    try:
        result = extraction.extract_from_screenshots(texts, source or "")
    except extraction.FetchError as e:
        err(422, str(e), e.code, e.fix,
            extraction=extraction.error_metadata(
                source or "", "screenshot_ocr", status=e.status,
                error_code=e.code, error_message=str(e)))
    if stage_cb:
        stage_cb(55, "Saving property and photos…")
    prop = save_extracted(db, user, result, source, method="screenshot_ocr",
                          merge_into=target, cancel_check=cancel_check,
                          progress_cb=progress_cb)
    used = len([t for t in texts if t.strip()])
    audit(db, user, "extract_screenshots", f"{used} screenshot(s)")
    db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"],
            "screenshots": {"count": len(texts), "used": used}}


def _detect_screenshot_photos_sync(items, boxes_by_shot):
    """Photo detection + thumbnails: heavy sync work, threadpool only."""
    import base64 as _b64
    out = []
    for idx, (_filename, data) in enumerate(items):
        from PIL import Image as _PILImage
        try:
            with _PILImage.open(io.BytesIO(data)) as _img:
                width, height = _img.size
        except Exception:
            err(400, "That screenshot could not be read.", "bad_image",
                "Upload PNG or JPEG screenshots.")
        boxes = boxes_by_shot[idx] if idx < len(boxes_by_shot or []) else []
        cands = []
        for cand in _screenshot_candidates(data, boxes):
            try:
                thumb = photo_mod.crop_screenshot(data, cand["bbox"])
                from PIL import Image as _Im
                _t = _Im.open(io.BytesIO(thumb)).convert("RGB")
                _t.thumbnail((360, 360))
                _buf = io.BytesIO(); _t.save(_buf, "JPEG", quality=78)
                thumb_url = ("data:image/jpeg;base64,"
                             + _b64.b64encode(_buf.getvalue()).decode())
            except Exception:
                thumb_url = ""
            cands.append({**cand, "thumb_data_url": thumb_url})
        out.append({"index": idx, "width": width, "height": height,
                    "candidates": cands})
    return {"screenshots": out}



@app.post("/api/extract/screenshot-photos/detect")
async def detect_screenshot_photos(files: list[UploadFile] = File(...),
                                   ocr_boxes: str = Form(""),
                                   db: Session = Depends(get_db),
                                   user=Depends(current_user)):
    """Review step (stateless): find photo rectangles inside screenshots
    so the user can keep/reject/adjust crops before anything is saved.
    Returns candidates with thumbnails; nothing is stored."""
    if not files or len(files) > MAX_SCREENSHOTS:
        err(413, f"Add up to {MAX_SCREENSHOTS} screenshots at a time.",
            "too_large", "Remove some screenshots and try again.")
    boxes_by_shot = _parse_json_form(ocr_boxes, [], "Screenshot words")
    items = []
    for f in files:
        data = await _read_capped(f, config.MAX_IMAGE_BYTES)
        if not _is_image_upload((f.filename or "").lower(), data):
            err(400, "That file is not a screenshot image.", "bad_image",
                "Upload PNG or JPEG screenshots.")
        items.append((f.filename or "", data))
    return await _offload(_detect_screenshot_photos_sync, items,
                          boxes_by_shot)



def _screenshots_upload_sync(db, user, items, texts, boxes_by_shot,
                             crops_in, auto_indexes, source, target):
    """Crop resolution + parse + save: heavy sync work, threadpool only."""
    shots = [{"data": data, "index": idx, "crops": []}
             for idx, (_filename, data) in enumerate(items)]
    if crops_in is None:
        for shot in shots:
            boxes = boxes_by_shot[shot["index"]] \
                if shot["index"] < len(boxes_by_shot or []) else []
            shot["crops"] = [c for c in _screenshot_candidates(
                shot["data"], boxes) if c["suggested"]]
    else:
        if not isinstance(crops_in, list) or len(crops_in) > 60:
            err(400, "Photo choices could not be read.", "validation",
                "Try adding the screenshots again.")
        for crop in crops_in:
            if not isinstance(crop, dict):
                continue
            idx = crop.get("screenshot_index", 0)
            if isinstance(idx, int) and 0 <= idx < len(shots):
                shots[idx]["crops"].append(crop)
        # Screenshots whose review detection failed on the device still
        # get server-side auto-detection, without undoing the user's
        # keep/reject choices on the others.
        for idx in auto_indexes:
            if isinstance(idx, int) and 0 <= idx < len(shots):
                boxes = boxes_by_shot[idx] \
                    if idx < len(boxes_by_shot or []) else []
                shots[idx]["crops"] = [c for c in _screenshot_candidates(
                    shots[idx]["data"], boxes) if c["suggested"]]
    photos_found = sum(len(s["crops"]) for s in shots)
    result = None
    if any(t.strip() for t in texts):
        try:
            result = extraction.extract_from_screenshots(texts, source or "")
        except extraction.FetchError as e:
            if not photos_found:
                err(422, str(e), e.code, e.fix,
                    extraction=extraction.error_metadata(
                        source or "", "screenshot_ocr", status=e.status,
                        error_code=e.code, error_message=str(e)))
    if result is None:
        if not photos_found:
            err(422, "No words or photos could be found in those screenshots.",
                "ocr_empty",
                "Try clearer screenshots of the listing, or paste the text.",
                extraction=extraction.error_metadata(
                    source or "", "screenshot_ocr", status="failed",
                    error_code="ocr_empty",
                    error_message="No words or photos in screenshots."))
        result = _empty_screenshot_result(source or "")
    prop = save_extracted(db, user, result, source, method="screenshot_ocr",
                          merge_into=target)
    saved, duplicates = _save_screenshot_photos(db, user, prop, shots)
    used = len([t for t in texts if t.strip()])
    audit(db, user, "extract_screenshots_upload",
          f"{len(shots)} screenshot(s), {saved} photo(s)")
    db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"],
            "screenshots": {"count": len(shots), "used": used,
                            "photos_found": photos_found,
                            "photos_saved": saved,
                            "photos_duplicate": duplicates}}



@app.post("/api/extract/screenshots-upload")
async def extract_screenshots_upload(
        files: list[UploadFile] = File(...),
        ocr_texts: str = Form("[]"), ocr_boxes: str = Form(""),
        accepted_crops: str = Form(""), auto_photo_indexes: str = Form(""),
        source_url: str = Form(""), merge_into_property_id: str = Form(""),
        db: Session = Depends(get_db), user=Depends(current_user)):
    """Screenshots with their image files: OCR words (read on-device)
    plus the photos inside the screenshots.

    ``accepted_crops`` is the review-grid result: a JSON list of
    {screenshot_index, bbox, confidence} the user kept (possibly
    adjusted). When omitted, suggested detections are saved. An empty
    list means the user rejected every photo. A gallery screenshot
    with no readable words still contributes its photos; no listing
    details are ever invented for it."""
    target = _merge_target(db, user, merge_into_property_id or None)
    if not files or len(files) > MAX_SCREENSHOTS:
        err(413, f"Too many screenshots — add up to {MAX_SCREENSHOTS} at a time.",
            "too_large", "Remove some screenshots and try again.")
    texts = _parse_json_form(ocr_texts, [], "Screenshot words")
    if not isinstance(texts, list) or \
            any(not isinstance(t, str) for t in texts):
        err(400, "Screenshot words could not be read.", "validation",
            "Try adding the screenshots again.")
    if any(len(t) > 200000 for t in texts) or \
            sum(len(t) for t in texts) > 1000000:
        err(413, "Screenshot text is too large.", "too_large",
            "Use fewer or smaller screenshots.")
    boxes_by_shot = _parse_json_form(ocr_boxes, [], "Screenshot words")
    crops_in = _parse_json_form(accepted_crops, None, "Photo choices")
    auto_indexes = _parse_json_form(auto_photo_indexes, [], "Photo choices")
    if not isinstance(auto_indexes, list):
        auto_indexes = []
    try:
        source = extraction.validate_source_url(source_url)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "Remove or correct the source link.",
            extraction=extraction.error_metadata(
                source_url or "", "screenshot_ocr", status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    items = []
    for f in files:
        data = await _read_capped(f, config.MAX_IMAGE_BYTES)
        if not _is_image_upload((f.filename or "").lower(), data):
            err(400, "That file is not a screenshot image.", "bad_image",
                "Upload PNG or JPEG screenshots.")
        items.append((f.filename or "", data))
    return await _offload(_screenshots_upload_sync, db, user, items,
                          texts, boxes_by_shot, crops_in, auto_indexes,
                          source, target)



@app.post("/api/extract/screenshots")
def extract_screenshots(body: ScreenshotsIn, db: Session = Depends(get_db),
                        user=Depends(current_user)):
    """Several screenshots of one listing, read on the user's device.

    Each screenshot's words are parsed separately and merged (first
    non-empty field wins, longest description wins, conflicts flagged) —
    see extraction.extract_from_screenshots. One property is saved and
    the user lands on Check details to verify every value.
    """
    if body.background:
        _merge_target(db, user, body.merge_into_property_id)
        return _enqueue_input_job(db, user, "screenshots",
                                  body.model_dump())
    return _screenshots_sync(db, user, body)


def _upload_sync(db, user, filename, data, source_url="",
                 merge_into_property_id=None, stage_cb=None,
                 cancel_check=None, progress_cb=None):
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled by user.")
    if stage_cb:
        stage_cb(20, "Reading the saved page…")
    target = _merge_target(db, user, merge_into_property_id or None)
    name = (filename or "").lower()
    try:
        source = extraction.validate_source_url(source_url)
    except extraction.SSRFError as e:
        err(400, str(e), "invalid_url", "Remove or correct the source link.",
            extraction=extraction.error_metadata(
                source_url, "upload_html", status="invalid_url",
                error_code="invalid_url", error_message=str(e)))
    # A screenshot dropped in the upload box is read by OCR, not rejected.
    if _is_image_upload(name, data):
        return _save_screenshot(db, user, data, "", source,
                                merge_into=target, stage_cb=stage_cb,
                                cancel_check=cancel_check,
                                progress_cb=progress_cb)
    # Capture JSON file (bookmarklet download) via the same upload box.
    if name.endswith(".json") or data.lstrip()[:1] == b"{":
        try:
            capture = json.loads(data.decode("utf-8", "replace"))
        except Exception:
            capture = None
        if isinstance(capture, dict) and any(
                k in capture for k in ("source_url", "html", "text", "image_urls", "title")):
            if source and not capture.get("source_url"):
                capture["source_url"] = source
            return _save_capture(db, user, capture,
                                 method="bookmarklet_capture",
                                 merge_into=target, stage_cb=stage_cb,
                                 cancel_check=cancel_check,
                                 progress_cb=progress_cb)
        if name.endswith(".json"):
            err(400, "That JSON file is not a listing capture.", "bad_file",
                "Upload the capture file downloaded by the bookmarklet, or a saved listing page.")
    embedded_images = []
    try:
        if name.endswith((".mhtml", ".mht")) or b"multipart/related" in data[:2048].lower():
            parts = extraction.extract_from_mhtml_parts(data)
            html_text, embedded_images = parts["html"], parts["embedded_images"]
            if not source and parts.get("source_url"):
                try:
                    source = extraction.validate_source_url(parts["source_url"])
                except extraction.SSRFError:
                    source = None
        elif name.endswith((".html", ".htm")) or b"<html" in data[:4096].lower() \
                or b"<!doctype html" in data[:4096].lower():
            html_text = _decode_upload(data)
        else:
            err(400, "Only .html, .mhtml or capture .json files are supported.", "bad_file",
                "Save the listing page from your browser (Ctrl+S) and upload that file.")
        result = extraction.extract_from_html(html_text, source or "", method="upload_html")
    except extraction.BlockedError as e:
        err(422, str(e), e.code, e.fix,
            extraction=extraction.error_metadata(
                source or "", "upload_html", status="access_restricted",
                error_code=e.code, error_message=str(e)))
    except ValueError as e:
        err(400, str(e), "bad_file", "Save the page again or paste its text.")
    if embedded_images:
        result["embedded_images"] = embedded_images
    if result["extraction"]["fields_count"] == 0 and not result["images"] \
            and not embedded_images:
        _empty_extraction_err("upload_html", source or "")
    if stage_cb:
        stage_cb(55, "Saving property and photos…")
    prop = save_extracted(db, user, result, source, method="upload_html",
                          merge_into=target, cancel_check=cancel_check,
                          progress_cb=progress_cb)
    audit(db, user, "extract_upload", name); db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"]}


@app.post("/api/extract/upload-html")
async def extract_upload(file: UploadFile = File(...), source_url: str = Form(""),
                         merge_into_property_id: str = Form(""),
                         background: str = Form(""),
                         db: Session = Depends(get_db), user=Depends(current_user)):
    _merge_target(db, user, merge_into_property_id or None)
    data = await _read_capped(file, config.MAX_UPLOAD_BYTES)
    if len(data) > config.MAX_UPLOAD_BYTES:
        err(413, "File is too large.", "too_large",
            f"Upload a saved listing page under {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    if str(background).lower() in ("1", "true", "yes", "on"):
        return _enqueue_input_job(
            db, user, "upload",
            {"filename": file.filename or "", "source_url": source_url,
             "merge_into_property_id": merge_into_property_id or None},
            data_bytes=data)
    # Parsing a saved page (and OCR for a dropped screenshot) is heavy:
    # threadpool, never the event loop.
    return await _offload(_upload_sync, db, user, file.filename or "",
                          data, source_url,
                          merge_into_property_id or None)


@app.post("/api/extract/manual")
def extract_manual(body: ManualIn, db: Session = Depends(get_db), user=Depends(current_user)):
    target = _merge_target(db, user, body.merge_into_property_id)
    unknown = [k for k in (body.fields or {}) if k not in KNOWN_FIELDS]
    if unknown:
        err(400, f"Unknown field(s): {', '.join(sorted(unknown))}.", "unknown_field",
            "Use the standard field names (title, price_amount, bedrooms, kitchens, "
            "lounges, drawing_rooms, servant_rooms, construction_status, …).")
    fields = {}
    for k, v in (body.fields or {}).items():
        if v in (None, "") or (isinstance(v, str) and not v.strip()):
            continue
        if k in NUMERIC_FIELDS:
            v = _coerce_numeric(k, v)
        v = _validate_field_value(k, v)
        fields[k] = make_field(v, "manual", "", 1.0, verified=True)
    if "title" not in fields and target is None:
        err(400, "Title must be at least 3 letters.", "validation",
            "Write a title of at least 3 letters.")
    if not fields:
        _empty_extraction_err("manual")
    features, amenities, nearby = split_features(
        [f.get("value") if isinstance(f, dict) else f
         for f in _validate_list_items(body.features, "features")])
    for name in _validate_list_items(body.amenities, "amenities"):
        v = name.get("value") if isinstance(name, dict) else name
        if v and v not in amenities:
            amenities.append(v)
    for name in _validate_list_items(body.nearby, "nearby"):
        v = name.get("value") if isinstance(name, dict) else name
        if v and v not in nearby:
            nearby.append(v)
    result = {"fields": fields, "features": features, "amenities": amenities,
              "nearby": nearby,
              "extra_specs": _validate_list_items(body.extra_specs, "extra_specs"),
              "warnings": [], "conflicts": [], "images": [],
              "previous_branding": {}, "adapter": "manual",
              "extraction": extraction.extraction_metadata(
                  site="manual", adapter="manual", method="manual", fields=fields)}
    prop = save_extracted(db, user, result, None, method="manual",
                          merge_into=target)
    if target is None:
        prop.status = "ready"
    db.commit()
    audit(db, user, "extract_manual", ""); db.commit()
    payload = property_json(db, prop)
    return {"property": payload, "extraction": payload["extraction"]}


@app.get("/api/properties")
def list_properties(limit: int = 200, offset: int = 0, db: Session = Depends(get_db), user=Depends(current_user)):
    limit = max(1, min(limit, 500)); offset = max(0, offset)
    rows = db.scalars(select(models.Property).where(models.Property.org_id == user.org_id)
                      .order_by(models.Property.updated_at.desc()).limit(limit).offset(offset)).all()
    by_prop = {}
    if rows:
        for im in db.scalars(select(models.PropertyImage).where(
                models.PropertyImage.property_id.in_([r.id for r in rows]))
                .order_by(models.PropertyImage.sort_order)).all():
            by_prop.setdefault(im.property_id, []).append(im)
    return [property_json(db, p, by_prop.get(p.id, [])) for p in rows]

@app.get("/api/properties/{property_id}")
def get_property(property_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    return property_json(db, org_get(db, models.Property, property_id, user, "Property"))

@app.patch("/api/properties/{property_id}")
def patch_property(property_id: str, body: PropertyPatchIn, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.Property, property_id, user, "Property")
    unknown = [k for k in (body.fields or {})
               if k not in KNOWN_FIELDS and k not in (p.fields or {})]
    if unknown:
        err(400, f"Unknown field(s): {', '.join(sorted(unknown))}.", "unknown_field",
            "Use the standard field names (title, price_amount, bedrooms, kitchens, "
            "lounges, drawing_rooms, servant_rooms, construction_status, …).")
    fields = dict(p.fields or {})
    for k, v in (body.fields or {}).items():
        _val = v.get("value") if isinstance(v, dict) else v
        if k in NUMERIC_FIELDS and _val not in (None, ""):
            _val = _coerce_numeric(k, _val)
        if _val not in (None, ""):
            _val = _validate_field_value(k, _val)
            v = {**v, "value": _val} if isinstance(v, dict) else _val
        if isinstance(v, dict):
            # Only known provenance keys are stored: arbitrary keys
            # would bloat the JSON and a stale original_text must not
            # survive a value change it no longer describes.
            clean = {}
            for pk in ("value", "unit", "source", "source_ref", "method",
                       "confidence", "verified_by_user", "original_text"):
                if pk not in v:
                    continue
                pv = v[pk]
                if pk == "confidence":
                    try:
                        pv = min(1.0, max(0.0, float(pv)))
                    except (TypeError, ValueError):
                        continue
                elif pk == "verified_by_user":
                    pv = bool(pv)
                elif pk in ("unit", "source", "source_ref", "method",
                            "original_text"):
                    pv = str(pv)[:2000] if pv is not None else None
                clean[pk] = pv
            # Per-field conflict alternatives (source_merge shape):
            # keep a validated list when sent; a verified pick with
            # no alternatives sent clears them (user has chosen).
            if isinstance(v.get("conflicts"), list):
                clean["conflicts"] = [
                    {kk: (str(vv)[:2000] if isinstance(vv, str) else vv)
                     for kk, vv in c.items()
                     if kk in ("value", "unit", "source", "source_ref",
                               "method", "confidence",
                               "verified_by_user", "original_text")}
                    for c in v["conflicts"][:20] if isinstance(c, dict)
                    and c.get("value") not in (None, "")]
            old = fields.get(k, {}) if isinstance(fields.get(k), dict) else {}
            fields[k] = {**old, **clean}
            if clean.get("verified_by_user") and "conflicts" not in clean:
                fields[k].pop("conflicts", None)
            if "value" in clean and "original_text" not in clean:
                fields[k].pop("original_text", None)
            if "value" in clean and clean.get("verified_by_user") is None:
                fields[k]["verified_by_user"] = True
        else:
            fields[k] = make_field(v, "manual", "", 1.0, verified=True)
    p.fields = fields
    # Picking a value in Check details resolves that field's
    # conflict: the user has chosen, so it no longer blocks the
    # brochure/PDF. Clearing a field does not resolve anything.
    _picked = {k for k, v in (body.fields or {}).items()
               if (v.get("value") if isinstance(v, dict) else v)
               not in (None, "")}
    if _picked and p.conflicts:
        p.conflicts = [c for c in p.conflicts
                       if not (isinstance(c, dict)
                               and c.get("field") in _picked)]
        if not p.conflicts:
            p.warnings = [w for w in (p.warnings or [])
                          if not str(w).startswith(
                              "Some values conflict between sources")]
    if body.features is not None:
        p.features = [make_field(f, "manual", "", 1.0, verified=True) if isinstance(f, str) else f
                      for f in _validate_list_items(body.features, "features")]
    if body.amenities is not None:
        p.amenities = [make_field(f, "manual", "", 1.0, verified=True) if isinstance(f, str) else f
                       for f in _validate_list_items(body.amenities, "amenities")]
    if body.nearby is not None:
        p.nearby = [make_field(f, "manual", "", 1.0, verified=True) if isinstance(f, str) else f
                    for f in _validate_list_items(body.nearby, "nearby")]
    if body.extra_specs is not None:
        p.extra_specs = _validate_list_items(body.extra_specs, "extra_specs")
    if body.status:
        if body.status not in ("review", "ready"):
            err(400, "Status must be 'review' or 'ready'.", "validation",
                "Choose a valid property status.")
        p.status = body.status
    _photo_count = db.scalar(select(func.count(models.PropertyImage.id)).where(
        models.PropertyImage.property_id == p.id)) or 0
    p.completeness = calc_completeness(
        fields, conflicts=p.conflicts, photos_count=int(_photo_count))
    _clear_rendered(db, [b.id for b in db.scalars(select(models.Brochure).where(
        models.Brochure.property_id == p.id)).all()])
    db.commit(); return property_json(db, p)

@app.delete("/api/properties/{property_id}")
def delete_property(property_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.Property, property_id, user, "Property")
    _bids = [b.id for b in db.scalars(select(models.Brochure).where(
        models.Brochure.property_id == p.id)).all()]
    db.delete(p); audit(db, user, "property_delete", property_id); db.commit()
    shutil.rmtree(org_dir(user.org_id) / "images" / p.id, ignore_errors=True)
    for _bid in _bids:
        shutil.rmtree(org_dir(user.org_id) / "brochures" / _bid, ignore_errors=True)
    return {"message": "Property deleted."}

@app.post("/api/properties/{property_id}/attest")
def attest(property_id: str, body: AttestIn, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.Property, property_id, user, "Property")
    if not body.authorized:
        err(400, "Authorization confirmation is required.", "attestation_required",
            "Confirm you are authorized to use this listing content and photos, or use your own content.")
    audit(db, user, "attestation", f"property={p.id} source={p.source_url or 'manual/paste'}")
    db.commit()
    # The attestation is the user's reuse-rights confirmation for this
    # property's photos: record it per image and start any pending cleans.
    wms = wm_settings(db, user.org_id)
    for im in db.scalars(select(models.PropertyImage).where(
            models.PropertyImage.property_id == p.id)).all():
        if im.rights_confirmed_at is None:
            im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
        if im.auto_clean and im.clean_status in ("none", "flagged", "failed"):
            wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
    db.commit()
    return {"message": "Authorization recorded."}

# ---------- images ----------
def _upload_images_sync(db, user, property_id, items, rights_status,
                        errors):
    """items: [(filename, bytes)] already read; errors: pre-read errors.
    Image processing + auto-clean enqueue is heavy sync work."""
    p = org_get(db, models.Property, property_id, user, "Property")
    out, duplicates = [], 0
    for filename, data in items:
        try:
            im = add_image_bytes(db, user, p, data, source="upload",
                                 rights_status=rights_status or None)
            if getattr(im, "_dedupe_existing", False):
                duplicates += 1
            if all(o["id"] != im.id for o in out):
                out.append(image_json(im))
        except ValueError as e:
            errors.append({"file": filename, "error": str(e)})
    if out:
        _arrange_photos(db, p, user=user)
        # Re-read so cover/order/dedupe results are what the UI shows.
        _by_id = {i.id: i for i in db.scalars(select(models.PropertyImage)
                   .where(models.PropertyImage.property_id == p.id)).all()}
        out = [image_json(_by_id[o["id"]]) if o["id"] in _by_id else o
               for o in out]
        _invalidate_rendered(db, property_id=p.id)
    db.commit()
    if not out and errors:
        err(400, errors[0]["error"], "bad_image", "Upload JPEG, PNG or WebP photos under the size limit.")
    return {"images": out, "errors": errors, "duplicates": duplicates}

@app.post("/api/properties/{property_id}/images")
async def upload_images(property_id: str, files: list[UploadFile] = File(...),
                        rights_status: str = Form(""),
                        db: Session = Depends(get_db), user=Depends(current_user)):
    org_get(db, models.Property, property_id, user, "Property")
    if not files:
        err(400, "No photos were selected.", "bad_image",
            "Choose at least one JPEG, PNG or WebP photo.")
    errors = []
    if len(files) > 30:
        errors.append({"file": f"{len(files) - 30} more photo(s)",
                       "error": "Only the first 30 photos are added at a time; "
                                "upload the rest separately."})
    items = []
    for f in files[:30]:
        try:
            items.append((f.filename,
                          await _read_capped(f, config.MAX_IMAGE_BYTES)))
        except ApiError as e:
            errors.append({"file": f.filename, "error": e.detail})
    return await _offload(_upload_images_sync, db, user, property_id,
                          items, rights_status, errors)

@app.get("/api/properties/{property_id}/images")
def list_images(property_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.Property, property_id, user, "Property")
    rows = db.scalars(select(models.PropertyImage).where(models.PropertyImage.property_id == p.id)
                      .order_by(models.PropertyImage.sort_order)).all()
    return [image_json(i) for i in rows]

@app.patch("/api/images/{image_id}")
def patch_image(image_id: str, body: ImagePatchIn, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    _label_in = body.label if body.label is not None else body.room_label
    if _label_in is not None:
        if _label_in.strip() == "":
            im.label = ""; im.room_label = "other"
            im.room_label_confidence = 0.0; im.room_label_user_set = False
        else:
            try:
                _label = validate_photo_label(_label_in)
            except ValueError as e:
                err(400, str(e), "bad_room_label",
                    "Choose a room label from the list.")
            im.label = _label; im.room_label = _label
            im.room_label_confidence = 1.0; im.room_label_user_set = True
            audit(db, user, "image_room_label", f"image={im.id} label={_label}")
    if body.caption is not None:
        im.caption = body.caption
        if not getattr(im, "room_label_user_set", False) and _label_in is None:
            im.room_label, im.room_label_confidence = \
                photo_mod.classify_room_label(body.caption)
            im.label = im.room_label
    if body.included is not None: im.included = body.included
    if body.sort_order is not None:
        im.sort_order = body.sort_order
        _prop = db.get(models.Property, im.property_id)
        if _prop is not None:
            _prop.manual_photo_order = True
    if body.is_main:
        for other in db.scalars(select(models.PropertyImage).where(
                models.PropertyImage.property_id == im.property_id)).all():
            other.is_main = (other.id == im.id)
            if other.id != im.id:
                other.is_main_user_set = False
        im.is_main_user_set = True
    elif body.is_main is False:
        im.is_main = False
        im.is_main_user_set = False
    rights_granted = False
    rights_revoked = False
    if body.rights_status is not None:
        new_rights = wm.normalize_rights(body.rights_status)
        if body.rights_status.strip().lower() not in (
                "own", "partner", "permission", "licensed", "unknown",
                "owned", "authorized_feed", "partner_permission", "permitted"):
            err(400, "Rights status must be own, partner, permission, licensed or unknown.",
                "bad_rights", "Choose the basis on which you may reuse this photo.")
        im.rights_status = new_rights
        if new_rights in wm.ALLOWED_RIGHTS:
            im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
            rights_granted = True
            audit(db, user, "image_rights", f"image={im.id} rights={new_rights}")
        else:
            # Revocation: "unknown" clears any earlier confirmation, and
            # a cleaned copy in use goes back to flagged so brochures
            # render the original until rights are confirmed again.
            rights_revoked = True
            im.rights_confirmed_at = None; im.rights_confirmed_by = None
            if im.clean_status == "cleaned":
                im.clean_status = "flagged"
                im.clean_error_code = "rights_needed"
                im.clean_error = wm.RIGHTS_NOTICE
            audit(db, user, "image_rights_revoke", f"image={im.id}")
    if body.confirm_rights and not rights_revoked:
        # Explicit reuse-rights confirmation (recorded with timestamp).
        im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
        rights_granted = True
        audit(db, user, "image_rights_confirm", f"image={im.id}")
    if body.auto_clean is not None:
        im.auto_clean = bool(body.auto_clean)
    if body.enhanced is not None:
        im.enhance_override = bool(body.enhanced)
        audit(db, user, "image_enhance_toggle",
              f"image={im.id} enhanced={body.enhanced}")
    teach_own = False
    if body.wm_class is not None:
        verdict = body.wm_class.strip().lower()
        if verdict not in ("platform", "own_branding", "uncertain", "none"):
            err(400, "Classification must be platform, own_branding, "
                     "uncertain or none.", "bad_wm_class",
                "Choose whose mark this is: a watermark to remove, your "
                "own branding to keep, or not sure.")
        im.wm_class = verdict
        im.wm_user_set = True
        im.wm_checked_at = wm.now()
        if verdict == "own_branding":
            im.wm_status = "clean"
            im.wm_confidence = max(float(im.wm_confidence or 0.0), 0.9)
            im.clean_status = "none"; im.clean_method = "none"
            im.clean_error = wm.OWN_BRANDING_MSG
            im.clean_error_code = "own_branding"
            teach_own = True
        elif verdict == "platform":
            im.wm_status = "watermarked"
            im.wm_confidence = max(float(im.wm_confidence or 0.0), 0.9)
            if im.clean_status in ("none", "kept_original"):
                im.clean_status = "flagged"
                im.clean_error_code = "manual_review"
                im.clean_error = wm.MANUAL_REVIEW_MSG
        elif verdict == "uncertain":
            im.wm_status = "manual_review"
        else:  # none
            im.wm_status = "clean"
            im.clean_error = ""; im.clean_error_code = "none_found"
            if im.clean_status == "flagged":
                im.clean_status = "none"
        audit(db, user, "image_wm_class", f"image={im.id} class={verdict}")
    _prop = db.get(models.Property, im.property_id)
    if _prop is not None and (body.room_label is not None
                              or body.caption is not None
                              or body.included is not None):
        # Re-score cover + label order; manual order/main are preserved
        # inside _arrange_photos.
        _arrange_photos(db, _prop, user=user)
    # Cover invariant: exactly one main photo whenever photos exist;
    # excluding/unsetting the cover promotes the next included photo.
    _rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == im.property_id)
        .order_by(models.PropertyImage.sort_order)).all()
    if _rows and not any(r.is_main and r.included for r in _rows):
        for r in _rows: r.is_main = False
        _inc = [r for r in _rows if r.included]
        if _inc:
            _nxt = photo_mod.choose_cover(_inc) or _inc[0]
            _nxt.is_main = True
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit()
    if teach_own:
        # Keep-teach: learn this mark as the org's own branding so
        # future photos with it are kept automatically (best-effort;
        # the per-image verdict above is already persisted).
        try:
            from .watermark import logo_template as lt
            path = abs_path(im.file_path, user.org_id)
            if path.exists() and wm.engine_available():
                template, _info = lt.extract_logo_from_photo(str(path))
                wm.store_taught_mark(db, user, template, "own_mark",
                                     "own", source="keep_teach")
                audit(db, user, "taught_mark_add",
                      f"kind=own source=keep_teach image={im.id}")
                db.commit()
        except Exception:
            pass
    if body.enhanced is not None:
        try:
            wm.refresh_enhanced(db, im, force=True)
            db.refresh(im)
        except Exception:
            pass
    if body.wm_class is not None and body.wm_class.strip().lower() == "platform" \
            and im.auto_clean and wm.rights_allow_clean(im):
        wms = wm_settings(db, user.org_id)
        wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
        db.refresh(im)
    if rights_granted and im.auto_clean and im.clean_status in ("none", "flagged", "failed"):
        wms = wm_settings(db, user.org_id)
        wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
        db.refresh(im)
    return image_json(im)


# ---------- Agent B: photo labels, screenshot photos, brush clean ----------
@app.get("/api/photo-labels")
def photo_labels(user=Depends(current_user)):
    return {"labels": LABEL_OPTIONS}

@app.post("/api/screenshots/photos")
async def screenshots_photos(file: UploadFile = File(...), property_id: str = Form(""),
                             db: Session = Depends(get_db), user=Depends(current_user)):
    data = await _read_capped(file, config.MAX_IMAGE_BYTES)
    if len(data) > config.MAX_IMAGE_BYTES:
        err(413, "Screenshot is too large.", "too_large",
            f"Upload a screenshot under {config.MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    if not _is_image_upload((file.filename or "").lower(), data):
        err(400, "That file is not a screenshot image.", "bad_image",
            "Upload a PNG or JPEG screenshot.")
    # Heavy detect/save work off the event loop (threadpool), so job
    # polling and Cancel stay responsive while a screenshot is read.
    def _sync():
        prop = org_get(db, models.Property, property_id, user, "Property") if property_id else None
        existing = [im.phash for im in db.scalars(select(models.PropertyImage).where(
            models.PropertyImage.property_id == prop.id)).all()] if prop else []
        try:
            crops = extract_screenshot_photos(data, existing_phashes=existing)
        except Exception:
            err(400, "That file is not a screenshot image.", "bad_image",
                "Upload a PNG or JPEG screenshot.")
        photos = []
        for c in crops:
            if prop:
                # Extraction grants no rights: saved unknown, clean gated.
                im = add_image_bytes(db, user, prop, c["image_bytes"],
                                     source="screenshot", rights_status=None)
                photos.append({**image_json(im), "region": c["region"],
                               "confidence": c["confidence"]})
            else:
                photos.append({"region": c["region"], "confidence": c["confidence"],
                               "width": c["width"], "height": c["height"]})
        if prop:
            count = db.scalar(select(func.count(models.PropertyImage.id)).where(
                models.PropertyImage.property_id == prop.id)) or 0
            prop.completeness = honest_completeness(
                prop.fields, photos_count=int(count))["completeness"]
            _invalidate_rendered(db, property_id=prop.id)
            audit(db, user, "screenshot_photos", f"property={prop.id} photos={len(photos)}")
            db.commit()
        return photos
    photos = await _offload(_sync)
    return {"photos": photos,
            "message": (f"{len(photos)} photo(s) taken from the screenshot. Check each one."
                        if photos else "No property photo was found in that screenshot.")}

def _brush_return(db, im, result):
    return {**clean_status_json(im), "image": image_json(im),
            "brush": {"version": result.get("version"),
                      "can_undo": result.get("can_undo"),
                      "can_redo": result.get("can_redo"),
                      "method": result.get("method", "")}}

@app.post("/api/images/{image_id}/clean-mask")
def clean_mask(image_id: str, body: CleanMaskIn, db: Session = Depends(get_db),
               user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    if not body.confirm_rights:
        err(403, wm.BRUSH_RIGHTS_MSG, "rights_needed",
            "Tick the confirmation that this is your own photo or you have permission to edit it.")
    basis = body.rights_basis or (
        im.rights_status if wm.normalize_rights(im.rights_status) in wm.ALLOWED_RIGHTS
        else None)
    # Tick confirms own-or-permission without naming which: pass a
    # service basis but never record an invented rights_status.
    service_basis = basis or "permission"
    try:
        result = wm.brush_clean_image(
            db, im, strokes=body.strokes,
            rights_confirmation={"confirmed": True, "basis": service_basis},
            expected_version=body.expected_version)
    except wm.RightsConfirmationRequired:
        err(403, wm.BRUSH_RIGHTS_MSG, "rights_needed", "Confirm reuse rights first.")
    except wm.VersionConflictError as e:
        err(409, str(e), "version_conflict", "Reload the photo and paint again.")
    except ValueError as e:
        err(400, str(e), "validation", "Paint only over the mark on your own photo.")
    if basis:
        im.rights_status = result["rights_basis"]
    im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
    audit(db, user, "image_brush_clean", f"image={im.id} basis={basis or 'own_or_permission_confirmed'} v={result['version']}")
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit(); db.refresh(im)
    return _brush_return(db, im, result)

@app.post("/api/images/{image_id}/clean-mask/undo")
def clean_mask_undo(image_id: str, body: CleanMaskUndoIn,
                    db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    try:
        result = wm.undo_brush_image(db, im, expected_version=body.expected_version)
    except wm.VersionConflictError as e:
        err(409, str(e), "version_conflict", "Reload the photo and try again.")
    except ValueError as e:
        err(400, str(e), "validation", "Nothing to undo on this photo.")
    audit(db, user, "image_brush_undo", f"image={im.id} v={result.get('version')}")
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit(); db.refresh(im)
    return _brush_return(db, im, result)

@app.post("/api/templates/preview-html")
def template_preview_html(body: TemplatePreviewIn, db: Session = Depends(get_db),
                          user=Depends(current_user)):
    prop = org_get(db, models.Property, body.property_id, user, "Property")
    prof = (org_get(db, models.CompanyProfile, body.profile_id, user, "Profile")
            if body.profile_id else db.scalar(select(models.CompanyProfile)
            .where(models.CompanyProfile.org_id == user.org_id)
            .order_by(models.CompanyProfile.created_at)))
    try:
        template_id = brochure_mod.resolve_template_id(body.template_id)
    except Exception:
        err(400, "That style was not found.", "bad_template", "Choose a style from the list.")
    b = models.Brochure(org_id=user.org_id, property_id=prop.id,
        profile_id=prof.id if prof else None, template_id=template_id,
        layout=body.layout if body.layout in ("a4", "digital") else "a4",
        language=body.language if body.language in ("en", "ur") else "en",
        settings=dict(body.settings or {}))
    return {"html": build_brochure_html(db, user, b, preview=True),
            "template_id": template_id}

# ---------- watermark auto-clean ----------
def clean_status_json(im, db=None):
    _cjob = _clean_job_for(db, im.id, im.org_id) if db is not None else None
    return {"image_id": im.id, "status": im.clean_status or "none",
            "progress": float(im.clean_progress or 0.0),
            "confidence": float(im.clean_confidence or 0.0),
            "method": im.clean_method or "",
            "coverage": float(im.clean_coverage or 0.0),
            "regions": im.clean_regions or [],
            "cached": bool(im.clean_cached),
            "logo_found": any((r or {}).get("type") == "exact_logo"
                              for r in (im.clean_regions or [])),
            "rights_status": wm.normalize_rights(im.rights_status),
            "rights_confirmed": im.rights_confirmed_at is not None,
            "rights_notice": (wm.RIGHTS_NOTICE if (
                im.clean_status == "flagged" and not wm.rights_allow_clean(im)) else ""),
            "rights_notice_ur": (wm.RIGHTS_NOTICE_UR if (
                im.clean_status == "flagged" and not wm.rights_allow_clean(im)) else ""),
            "error": im.clean_error or "",
            "verified_clean": ((getattr(im, "wm_evidence", None) or {})
                               .get("clean_gate") or {}).get("verified_clean"),
            "damage_gate_pass": ((getattr(im, "wm_evidence", None) or {})
                                 .get("clean_gate") or {}).get("damage_gate_pass"),
            "error_code": getattr(im, "clean_error_code", "") or "",
            "engine_available": wm.engine_available(),
            "cleaned_url": (_vurl(im, "cleaned-file", im.cleaned_path)
                            if im.cleaned_path else None),
            "original_url": _vurl(im, "original-file",
                                  getattr(im, "original_path", None)
                                  or im.file_path),
            "working_url": _vurl(im, "working-file", im.file_path),
            "before_url": _vurl(im, "working-file", im.file_path),
            # Track E/F checker contract
            "wm_status": _wm_status_out(im),
            "wm_class": _wm_class_out(im),
            "wm_confidence": float(getattr(im, "wm_confidence", 0.0) or 0.0),
            "wm_evidence": getattr(im, "wm_evidence", None) or {},
            "wm_user_set": bool(getattr(im, "wm_user_set", False)),
            "replacement": _replacement_out(im),
            "replacement_status": getattr(im, "replacement_status", "") or "",
            "replacement_confidence": float(
                getattr(im, "replacement_confidence", 0.0) or 0.0),
            "replacement_source": getattr(im, "replacement_source", "") or "",
            "replacement_needed": wm.replacement_needed(im),
            "replacement_url": (_vurl(im, "replacement-file",
                                      im.replacement_path)
                                if getattr(im, "replacement_path", None) else None),
            "enhanced": _enhanced_out(im),
            "enhance_applied": getattr(im, "enhance_applied", None) or [],
            "enhanced_url": (_vurl(im, "enhanced-file", im.enhanced_path)
                             if _enhanced_out(im) else None),
            "job_id": _cjob.id if _cjob else None,
            "queue_position": (_queue_position(db, _cjob)
                               if _cjob else 0),
            "image": image_json(im, db)}

@app.post("/api/images/{image_id}/clean", status_code=202)
def clean_image(image_id: str, body: CleanIn | None = None,
                db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    body = body or CleanIn()
    if body.confirm_rights:
        im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
        audit(db, user, "image_rights_confirm", f"image={im.id} via=clean")
        db.commit()
    prefer = body.prefer if body.prefer in ("auto", "fast", "ai") else "auto"
    job = wm.enqueue_clean(db, user, im, prefer=prefer, force=True)
    db.refresh(im)
    out = clean_status_json(im, db)
    out["job_id"] = job.id if job else None
    if not wm.rights_allow_clean(im):
        out["rights_notice"] = wm.RIGHTS_NOTICE
        out["message"] = ("Checking the photo for a logo/watermark. Cleaning "
                          "needs confirmed reuse rights (own / partner / "
                          "permission / licensed).")
    return out

@app.post("/api/images/{image_id}/keep-original")
def keep_original(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    im.clean_status = "kept_original"; im.clean_progress = 1.0
    im.clean_error = ""; im.clean_error_code = ""
    im.clean_updated_at = wm.now()
    audit(db, user, "image_keep_original", f"image={im.id}")
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit()
    try: wm.refresh_enhanced(db, im)
    except Exception: pass
    return clean_status_json(im, db)

@app.post("/api/images/{image_id}/use-cleaned")
def use_cleaned(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    if not wm.rights_allow_clean(im):
        err(409, wm.RIGHTS_NOTICE, "rights_needed",
            "Confirm you may reuse this photo (own / partner / permission "
            "/ licensed), then choose the cleaned copy.")
    if not im.cleaned_path or not abs_path(im.cleaned_path, user.org_id).exists():
        err(409, "There is no cleaned copy to use yet.", "no_cleaned_copy",
            "Run Clean first (with reuse rights confirmed), then choose the cleaned copy.")
    if not wm.cleaned_copy_usable(im):
        err(409, "This cleaned copy damaged the photo and cannot be used.",
            "damaged_not_usable",
            "Clean the photo again, replace it, or keep the original.")
    im.clean_status = "cleaned"; im.clean_progress = 1.0
    im.clean_error = ""; im.clean_error_code = ""
    im.clean_updated_at = wm.now()
    audit(db, user, "image_use_cleaned", f"image={im.id}")
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit()
    try: wm.refresh_enhanced(db, im)
    except Exception: pass
    return clean_status_json(im, db)

@app.get("/api/images/{image_id}/clean-status")
def clean_status(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    return clean_status_json(org_get(db, models.PropertyImage, image_id, user, "Image"), db)

@app.post("/api/images/{image_id}/clean/cancel")
def cancel_clean(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    """Cancel this photo's clean job; its status settles immediately
    (back to the pre-job choice) instead of polling forever."""
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    job = wm.cancel_clean_for_image(db, im)
    audit(db, user, "image_clean_cancel", f"image={im.id}")
    db.commit(); db.refresh(im)
    out = clean_status_json(im)
    out["job_id"] = job.id if job else None
    out["cancelled"] = True
    out["message"] = "Cleaning cancelled. Your photo is unchanged."
    return out

@app.post("/api/images/{image_id}/manual-clean")
def manual_clean(image_id: str, body: ManualCleanIn,
                 db: Session = Depends(get_db), user=Depends(current_user)):
    """Manual brush clean: remove exactly the painted area. Same
    rights gate as automatic cleaning; original always kept; the
    result is a flagged candidate for human accept."""
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    if body.confirm_rights:
        im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
        audit(db, user, "image_rights_confirm", f"image={im.id} via=manual-clean")
        db.commit()
    if not wm.rights_allow_clean(im):
        err(409, wm.RIGHTS_NOTICE, "rights_needed",
            "Confirm you may reuse this photo (own / partner / permission "
            "/ licensed), then paint over the logo.")
    if not wm.engine_available():
        err(503, "Photo-cleaning packages are missing on the server, so "
                 "the painted area could not be cleaned. Your original "
                 "photo is unchanged.", "engine_missing",
            "Close and reopen the app, then try again.")
    prefer = body.prefer if body.prefer in ("auto", "fast", "ai") else "auto"
    try:
        result = wm.manual_brush_clean(db, im, body.strokes, prefer=prefer)
    except ValueError as e:
        code = str(e)
        if code == "rights_needed":
            err(409, wm.RIGHTS_NOTICE, "rights_needed",
                "Confirm you may reuse this photo, then paint again.")
        if code == "brush_too_large":
            err(422, "That painted area covers most of the photo, so it "
                     "was not cleaned.", "brush_too_large",
                "Paint only over the logo/watermark itself.")
        if code == "file_missing":
            err(404, "That photo file is missing on the server.",
                "file_missing", "Re-upload the photo, then try again.")
        err(422, "Paint over the logo first, then press Clean painted area.",
            "bad_strokes", "Paint only over the logo/watermark itself.")
    audit(db, user, "image_manual_clean",
          f"image={im.id} coverage={result['coverage']:.3f}")
    db.commit(); db.refresh(im)
    try: wm.refresh_enhanced(db, im)
    except Exception: pass
    out = clean_status_json(im)
    out["coverage"] = result["coverage"]
    out["message"] = ("Painted area cleaned. Check before/after, then "
                      "choose Use cleaned photo or Use original photo.")
    return out

@app.get("/api/watermark/ai-status")
def watermark_ai_status(db: Session = Depends(get_db), user=Depends(current_user)):
    out = wm.ai_status(db, user.org_id)
    job_id = out.get("setup_job_id")
    job = db.get(models.Job, job_id) if job_id else None
    out["queue_position"] = _queue_position(db, job) if job else 0
    return out

@app.post("/api/watermark/ai-setup", status_code=202)
def watermark_ai_setup(db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    job = wm.enqueue_ai_setup(db, user)
    audit(db, user, "watermark_ai_setup", "one-time LaMa model download")
    db.commit()
    out = wm.ai_status(db, user.org_id)
    out["job_id"] = job.id if job else out.get("setup_job_id")
    out["message"] = ("AI cleaning is already included and ready."
                      if out.get("model_ready") else
                      "AI model repair download started. "
                      "Fast cleaning keeps working meanwhile.")
    return out

# ---------- "remove my old logo" template (Track C) ----------
class OldLogoToggleIn(BaseModel):
    enabled: bool

@app.get("/api/watermark/old-logo")
def old_logo_get(db: Session = Depends(get_db), user=Depends(current_user)):
    return wm.old_logo_status(db, user.org_id)

def _old_logo_upload_sync(db, user, data):
    if not wm.engine_available():
        err(503, "Photo-cleaning packages are missing on the server, so the "
                 "logo cannot be read yet.", "engine_missing",
            "Close and reopen the app, "
            "then upload the logo again.")
    try:
        from .watermark import logo_template as lt
        template = lt.load_logo(data)
    except Exception as e:
        err(400, "That logo image could not be read. Upload a clear PNG or "
                 "JPG of your old company logo.", "bad_image",
            "Upload the logo itself (transparent PNG works best), or use "
            "'Take logo from a photo' with a photo where the logo is clear.")
    out = wm.store_old_logo(db, user, template, source="upload")
    audit(db, user, "old_logo_upload", f"hash={out['logo_hash'][:12]}")
    db.commit()
    out["message"] = ("Old company logo saved. New photos will be checked "
                      "for this exact logo automatically. For photos "
                      "already added, press Clean again on each photo.")
    out["message_ur"] = ("پرانی کمپنی کا لوگو محفوظ ہو گیا۔ نئی تصاویر میں یہی لوگو "
                         "خود بخود تلاش کیا جائے گا۔ پہلے سے شامل تصاویر کے لیے ہر "
                         "تصویر پر دوبارہ صفائی دبائیں۔")
    return out

@app.post("/api/watermark/old-logo")
async def old_logo_upload(file: UploadFile = File(...),
                          db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    data = await _read_capped(file, 5 * 1024 * 1024)
    return await _offload(_old_logo_upload_sync, db, user, data)

@app.put("/api/watermark/old-logo")
def old_logo_toggle(body: OldLogoToggleIn, db: Session = Depends(get_db),
                    user=Depends(current_user)):
    require_role(user, "owner", "admin")
    if body.enabled and not wm.old_logo_status(db, user.org_id)["has_logo"]:
        err(409, "No old logo is saved yet.", "no_old_logo",
            "Upload your old company logo first, then turn it on.")
    out = wm.set_old_logo_enabled(db, user, body.enabled)
    audit(db, user, "old_logo_toggle", f"enabled={body.enabled}")
    db.commit()
    return out

@app.delete("/api/watermark/old-logo")
def old_logo_delete(db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    out = wm.delete_old_logo(db, user)
    audit(db, user, "old_logo_delete", "")
    db.commit()
    return out

@app.get("/api/watermark/old-logo/file")
def old_logo_file(db: Session = Depends(get_db), user=Depends(current_user)):
    cfg = wm.old_logo_settings(db, user.org_id)
    if not cfg.get("logo_path"):
        err(404, "No old logo uploaded.", "not_found", "Upload a logo first.")
    path = abs_path(cfg["logo_path"], user.org_id)
    if not path.exists():
        err(404, "Logo file is missing.", "not_found", "Upload the logo again.")
    return FileResponse(path, media_type="image/png")

def _old_logo_extract_sync(db, user, data, image_id):
    if not wm.engine_available():
        err(503, "Photo-cleaning packages are missing on the server, so the "
                 "logo cannot be taken from a photo yet.", "engine_missing",
            "Close and reopen the app, "
            "then try again.")
    from .watermark import logo_template as lt
    if data is not None:
        try:
            template, info = lt.extract_logo_from_photo(data)
        except Exception as e:
            err(422, "No clear logo was found in that photo.", "logo_not_found",
                "Upload a photo where the old logo is big and clear, or "
                "upload the logo image itself instead.")
    elif image_id:
        im = org_get(db, models.PropertyImage, image_id, user, "Image")
        path = abs_path(im.file_path, user.org_id)
        if not path.exists():
            err(404, "That photo file is missing on the server.", "not_found",
                "Re-upload the photo, then try again.")
        try:
            template, info = lt.extract_logo_from_photo(str(path))
        except Exception as e:
            err(422, "No clear logo was found in that photo.", "logo_not_found",
                "Choose a photo where the old logo is big and clear, or "
                "upload the logo image itself instead.")
    else:
        err(400, "Send a photo file or an image_id.", "validation",
            "Choose a sample photo with the old logo on it.")
    out = wm.store_old_logo(db, user, template, source="extract")
    audit(db, user, "old_logo_extract", f"box={info.get('box')}")
    db.commit()
    out["extracted"] = info
    out["message"] = ("Logo taken from your photo and saved. Check the "
                      "preview: if it does not look like your old logo, "
                      "upload the logo image itself instead. New photos "
                      "will be checked for this logo automatically.")
    out["message_ur"] = ("آپ کی تصویر سے لوگو لے کر محفوظ کر دیا گیا۔ پیش منظر جانچ "
                         "لیں: اگر یہ آپ کے پرانے لوگو جیسا نہ لگے تو لوگو کی تصویر "
                         "خود اپ لوڈ کریں۔ نئی تصاویر میں یہ لوگو خود بخود تلاش کیا جائے گا۔")
    return out

@app.post("/api/watermark/old-logo/extract")
async def old_logo_extract(file: UploadFile | None = File(None),
                           image_id: str | None = Form(None),
                           db: Session = Depends(get_db), user=Depends(current_user)):
    """Take the old logo from one sample photo (uploaded, or an existing
    property photo by image_id), save it as the template, and enable it."""
    require_role(user, "owner", "admin")
    data = await _read_capped(file, config.MAX_IMAGE_BYTES) \
        if file is not None else None
    return await _offload(_old_logo_extract_sync, db, user, data, image_id)

# ---------- Track E: checker, replacement, enhancement, taught marks ----------
@app.get("/api/properties/{property_id}/watermark-checker")
def watermark_checker(property_id: str, db: Session = Depends(get_db),
                      user=Depends(current_user)):
    p = org_get(db, models.Property, property_id, user, "Property")
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == p.id)
        .order_by(models.PropertyImage.sort_order)).all()
    return {"property_id": p.id, "counts": wm.checker_counts(rows),
            "images": [image_json(i) for i in rows]}


@app.get("/api/watermark/summary")
def watermark_summary(db: Session = Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.org_id == user.org_id)).all()
    return {"counts": wm.checker_counts(rows),
            "enhance": wm.enhance_settings(db, user.org_id)}


@app.post("/api/images/{image_id}/replace-original")
async def replace_original(image_id: str, request: Request,
                           db: Session = Depends(get_db),
                           user=Depends(current_user)):
    """Replace a watermarked photo with its clean original.

    Accepts a candidate file upload (multipart ``file``) or an
    existing photo (``candidate_id`` / ``candidate_image_id``, form
    or JSON). The candidate is verified (perceptual hash +
    structural check + same shape) before anything changes; a
    candidate below the match threshold is refused with 422
    ``low_match`` and the photo stays untouched. The rights gate
    applies exactly as for cleaning.
    """
    file = None
    candidate_image_id = None
    confirm_rights = False
    file_bytes = None
    file_name = ""
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if isinstance(payload, dict):
            candidate_image_id = payload.get("candidate_id") or \
                payload.get("candidate_image_id")
            confirm_rights = bool(payload.get("confirm_rights"))
    else:
        form = await request.form()
        file = form.get("file")
        if not hasattr(file, "read"):
            file = None
        candidate_image_id = form.get("candidate_id") or \
            form.get("candidate_image_id")
        confirm_rights = str(form.get("confirm_rights") or "").lower() \
            in ("1", "true", "yes", "on")
    if file is not None:
        file_bytes = await _read_capped(file, config.MAX_IMAGE_BYTES)
        file_name = file.filename or ""
    # Verification (hash/SSIM/clean check) is heavy sync work.
    return await _offload(_replace_original_sync, db, user, image_id,
                          candidate_image_id, confirm_rights,
                          file_bytes, file_name)

def _replace_original_sync(db, user, image_id, candidate_image_id,
                           confirm_rights, file_bytes, file_name):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    if confirm_rights:
        im.rights_confirmed_at = wm.now(); im.rights_confirmed_by = user.id
        audit(db, user, "image_rights_confirm",
              f"image={im.id} via=replace-original")
        db.commit()
    if not wm.rights_allow_clean(im):
        err(409, wm.RIGHTS_NOTICE, "rights_needed",
            "Confirm you may reuse this photo (own / partner / permission "
            "/ licensed), then replace it with the original.")
    if not wm.engine_available():
        err(503, "Photo packages are missing on the server, so the "
                 "replacement cannot be checked yet.", "engine_missing",
            "Close and reopen the app, then try again. If it still "
            "fails, reinstall the app.")
    import cv2 as _cv2
    import numpy as _np
    if file_bytes is not None:
        data = file_bytes
        candidate = _cv2.imdecode(_np.frombuffer(data, dtype=_np.uint8),
                                  _cv2.IMREAD_COLOR)
        if candidate is None:
            err(400, "That file is not a readable photo.", "bad_image",
                "Upload the original photo (JPEG, PNG or WebP).")
        name = (file_name or "").lower()
        ext = ".png" if name.endswith(".png") else \
            ".webp" if name.endswith(".webp") else ".jpg"
        source = "upload"
        candidate_bytes = data
    elif candidate_image_id:
        cand = org_get(db, models.PropertyImage, candidate_image_id, user,
                       "Image")
        cpath = abs_path(cand.original_path or cand.file_path, user.org_id)
        if not cpath.exists():
            err(404, "That photo file is missing on the server.",
                "not_found", "Re-upload the original photo.")
        candidate_bytes = cpath.read_bytes()
        candidate = _cv2.imread(str(cpath), _cv2.IMREAD_COLOR)
        if candidate is None:
            err(400, "That photo could not be read.", "bad_image",
                "Re-upload the original photo.")
        ext = cpath.suffix.lower() or ".jpg"
        source = f"image:{cand.id}"
    elif (im.replacement_status == "offered"
          and (im.replacement_source or "").startswith("image:")):
        cand_id = im.replacement_source.split(":", 1)[1]
        cand = org_get(db, models.PropertyImage, cand_id, user, "Image")
        cpath = abs_path(cand.original_path or cand.file_path, user.org_id)
        if not cpath.exists():
            err(404, "That photo file is missing on the server.",
                "not_found", "Re-upload the original photo.")
        candidate_bytes = cpath.read_bytes()
        candidate = _cv2.imread(str(cpath), _cv2.IMREAD_COLOR)
        ext = cpath.suffix.lower() or ".jpg"
        source = f"image:{cand.id}"
    else:
        err(400, "Send the original photo file, or choose one of your "
                 "photos as the original.", "validation",
            "Upload the clean original of this exact photo.")
    match = wm.accept_replacement(db, im, candidate, candidate_bytes,
                                  source, ext)
    db.refresh(im)
    if not match["offer"]:
        if match["reason"] in ("candidate_watermarked",
                               "candidate_manual_review",
                               "candidate_unreadable"):
            err(422, "That photo itself appears to carry a logo/watermark "
                     "(or could not be verified clean), so it was not used "
                     "as the clean original.",
                "candidate_not_clean",
                "Upload the truly clean original of this exact photo.")
        # Contract (Track F): below-threshold candidates return 422
        # with code low_match; the message still distinguishes a
        # wrong-shape original from a different photo.
        if match["reason"] == "aspect_mismatch":
            err(422, wm.REPLACEMENT_ASPECT_MSG, "low_match",
                wm.REPLACEMENT_ASPECT_MSG_UR)
        err(422, wm.REPLACEMENT_NO_MATCH_MSG, "low_match",
            wm.REPLACEMENT_NO_MATCH_MSG_UR)
    audit(db, user, "image_replace_original",
          f"image={im.id} source={source} conf={match['confidence']}")
    db.commit()
    out = clean_status_json(im)
    out["message"] = wm.REPLACEMENT_DONE_MSG
    out["message_ur"] = wm.REPLACEMENT_DONE_MSG_UR
    out["match"] = {k: match.get(k) for k in
                    ("confidence", "phash_dist", "dhash_dist", "ssim",
                     "aspect_ok", "reason")}
    return out


@app.post("/api/images/{image_id}/replace-original/reject")
def replace_original_reject(image_id: str, db: Session = Depends(get_db),
                            user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    im.replacement_status = "rejected"
    im.replacement_checked_at = wm.now()
    audit(db, user, "image_replace_reject", f"image={im.id}")
    db.commit()
    return clean_status_json(im)


class EnhanceIn(BaseModel):
    enabled: bool
    options: dict | None = None
    property_id: str | None = None


@app.get("/api/watermark/enhance")
def enhance_get(db: Session = Depends(get_db), user=Depends(current_user)):
    return wm.enhance_settings(db, user.org_id)


@app.put("/api/watermark/enhance")
def enhance_put(body: EnhanceIn, db: Session = Depends(get_db),
                user=Depends(current_user)):
    require_role(user, "owner", "admin")
    out = wm.save_enhance_settings(db, user, body.enabled, body.options)
    audit(db, user, "watermark_enhance_toggle",
          f"enabled={body.enabled} property={body.property_id or ''}")
    jobs = 0
    if body.property_id:
        p = org_get(db, models.Property, body.property_id, user, "Property")
        rows = db.scalars(select(models.PropertyImage).where(
            models.PropertyImage.property_id == p.id)).all()
        wms = wm_settings(db, user.org_id)
        for im in rows:
            if wm.enqueue_clean(db, user, im,
                                prefer=wms.get("prefer") or "auto"):
                jobs += 1
    _invalidate_rendered(db, property_id=body.property_id,
                         org_id=None if body.property_id else user.org_id)
    db.commit()
    out = dict(out)
    out["jobs_queued"] = jobs
    out["message"] = ("Photo improvement is on. Brochure copies will be "
                      "gently improved (light, sharpness); originals are "
                      "never changed." if body.enabled else
                      "Photo improvement is off. Brochures use the photos "
                      "as they are.")
    out["message_ur"] = ("تصویر بہتری آن ہے۔ بروشر کی نقلیں نرمی سے بہتر ہوں گی "
                         "(روشنی، صفائی)؛ اصل تصاویر نہیں بدلیں گی۔"
                         if body.enabled else
                         "تصویر بہتری آف ہے۔ بروشر تصاویر کو ویسا ہی استعمال "
                         "کرے گا جیسی وہ ہیں۔")
    return out


class BrochureEnhanceIn(BaseModel):
    enabled: bool | None = None  # None = follow the organization setting


@app.put("/api/brochures/{brochure_id}/enhance")
def brochure_enhance_put(brochure_id: str, body: BrochureEnhanceIn,
                         db: Session = Depends(get_db),
                         user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    st = dict(b.settings or {})
    if body.enabled is None:
        st.pop("enhance", None)
    else:
        st["enhance"] = bool(body.enabled)
    b.settings = st
    audit(db, user, "brochure_enhance_toggle",
          f"brochure={b.id} enabled={body.enabled}")
    _clear_rendered_files(b)
    db.commit()
    return {"brochure_id": b.id, "enhance": st.get("enhance"),
            "org_enhance": wm.enhance_settings(db, user.org_id)["enabled"]}


@app.get("/api/watermark/taught-marks")
def taught_marks_get(db: Session = Depends(get_db), user=Depends(current_user)):
    marks = wm.taught_marks(db, user.org_id)
    out = [{k: m.get(k) for k in
            ("id", "name", "kind", "source", "logo_hash", "width",
             "height", "created_at")} for m in marks]
    return {"marks": out,
            "remove_templates": [m for m in out if m["kind"] == "platform"],
            "own_marks": [m for m in out if m["kind"] == "own"]}


def _taught_mark_sync(db, user, data, name, kind):
    if not wm.engine_available():
        err(503, "Photo packages are missing on the server, so the mark "
                 "cannot be read yet.", "engine_missing",
            "Close and reopen the app, then try again. If it still "
            "fails, reinstall the app.")
    try:
        from .watermark import logo_template as lt
        template = lt.load_logo(data)
    except Exception:
        err(400, "That logo image could not be read.", "bad_image",
            "Upload a clear PNG or JPG of the logo/mark itself.")
    try:
        mark = wm.store_taught_mark(db, user, template, name, kind)
    except ValueError as e:
        err(400, str(e), "validation", "Remove an old taught mark and try again.")
    audit(db, user, "taught_mark_add",
          f"kind={kind} name={mark['name']} hash={mark['logo_hash'][:12]}")
    db.commit()
    return {"mark": {k: mark.get(k) for k in
                     ("id", "name", "kind", "logo_hash", "width", "height")},
            "message": ("Mark saved. Photos will be checked for it "
                        "automatically." if kind == "platform" else
                        "Your mark is saved. Photos with this mark will be "
                        "kept as your own branding."),
            "message_ur": ("نشان محفوظ ہو گیا۔ تصاویر میں یہ خود بخود تلاش "
                           "کیا جائے گا۔" if kind == "platform" else
                           "آپ کا نشان محفوظ ہو گیا۔ اس نشان والی تصاویر آپ "
                           "کی اپنی برانڈنگ سمجھ کر رکھی جائیں گی۔")}

@app.post("/api/watermark/taught-marks")
async def taught_mark_add(file: UploadFile = File(...),
                          name: str = Form("mark"),
                          kind: str = Form("own"),
                          db: Session = Depends(get_db),
                          user=Depends(current_user)):
    """Teach a mark: kind=own ("this is mine — keep it") or
    kind=platform ("this is a watermark — remove it")."""
    require_role(user, "owner", "admin")
    if kind not in ("own", "platform"):
        err(400, "Choose whether this mark is yours or a watermark.",
            "validation", "kind must be 'own' or 'platform'.")
    data = await _read_capped(file, 5 * 1024 * 1024)
    return await _offload(_taught_mark_sync, db, user, data, name, kind)


@app.delete("/api/watermark/taught-marks/{mark_id}")
def taught_mark_delete(mark_id: str, db: Session = Depends(get_db),
                       user=Depends(current_user)):
    require_role(user, "owner", "admin")
    if not wm.delete_taught_mark(db, user, mark_id):
        err(404, "That mark was not found.", "not_found", "")
    audit(db, user, "taught_mark_delete", f"id={mark_id}")
    db.commit()
    return {"message": "Mark removed."}


@app.post("/api/images/reorder")
def reorder_images(body: ReorderIn, db: Session = Depends(get_db), user=Depends(current_user)):
    p = org_get(db, models.Property, body.property_id, user, "Property")
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == p.id)
        .order_by(models.PropertyImage.sort_order)).all()
    by_id = {im.id: im for im in rows}
    ordered, seen = [], set()
    for iid in body.ordered_ids:
        if iid in by_id and iid not in seen:
            ordered.append(by_id[iid]); seen.add(iid)
    ordered += [im for im in rows if im.id not in seen]
    for idx, im in enumerate(ordered):
        im.sort_order = idx
    p.manual_photo_order = True  # auto-order must not reshuffle this
    # Exactly one cover; the user's explicit order is kept as given
    # (the arrange UI already puts the chosen cover first).
    if ordered and not any(im.is_main and im.included for im in ordered):
        for im in ordered: im.is_main = False
        _inc = [im for im in ordered if im.included]
        if _inc:
            (photo_mod.choose_cover(_inc) or _inc[0]).is_main = True
    _invalidate_rendered(db, property_id=p.id)
    db.commit(); return {"message": "Order saved."}


class ArrangeIn(BaseModel):
    force_order: bool = True

@app.post("/api/properties/{property_id}/photos/arrange")
def arrange_photos(property_id: str, body: ArrangeIn = ArrangeIn(),
                   db: Session = Depends(get_db), user=Depends(current_user)):
    """Explicit "Arrange automatically": dedupe near-duplicates keeping
    the sharpest copy (transferring caption/label/main), choose the
    cover by score, and order by room label. A user-chosen main photo
    is kept; force_order clears the manual-order flag."""
    p = org_get(db, models.Property, property_id, user, "Property")
    rows = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == p.id)
        .order_by(models.PropertyImage.sort_order)).all()
    for im in rows:
        _ensure_blur(db, user, im)
    kept, dropped = photo_mod.dedupe_clusters(rows)
    loser_paths = []
    for loser in dropped:
        winner = next(k for k in kept
                      if k.phash and loser.phash
                      and phash_distance(k.phash, loser.phash) <= 5)
        _transfer_photo_meta(winner, loser)
        loser_paths += _image_file_paths(loser)
        db.delete(loser)
    db.flush()
    ordered = _arrange_photos(db, p, user=user,
                              force_order=bool(body.force_order))
    _invalidate_rendered(db, property_id=p.id)
    audit(db, user, "photos_arrange",
          f"property={p.id} kept={len(kept)} duplicates={len(dropped)}")
    db.commit()
    _unlink_image_files(user, loser_paths)
    return {"images": [image_json(i) for i in ordered],
            "duplicates_removed": len(dropped),
            "manual_photo_order": bool(p.manual_photo_order)}

@app.post("/api/images/{image_id}/transform")
def transform(image_id: str, body: TransformIn, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    src = abs_path(im.file_path, user.org_id)
    dest = src.with_name(secrets.token_hex(8) + ".jpg")
    old_path = im.file_path
    try:
        w, h = transform_image(src, dest, rotate=body.rotate, crop=body.crop)
    except ValueError as e:
        err(400, str(e), "validation",
            "Rotate must be 0, 90, 180 or 270, and crop x/y/w/h must be "
            "numbers with positive width and height.")
    im.file_path = rel(dest); im.width, im.height = w, h; im.bytes = dest.stat().st_size
    try:
        from .images import make_thumb
        _tdest = dest.with_name(dest.stem + "-thumb.jpg")
        make_thumb(dest, _tdest); im.thumb_path = rel(_tdest)
    except Exception:
        pass
    _superseded = [old_path] if old_path and old_path != im.file_path else []
    # Content changed: previous clean no longer matches. Reset and re-check.
    _superseded += [rp for rp in (im.cleaned_path, im.cleaned_thumb_path,
               getattr(im, "replacement_path", None),
               getattr(im, "replacement_thumb_path", None),
               getattr(im, "enhanced_path", None),
               getattr(im, "enhanced_thumb_path", None)) if rp]
    im.cleaned_path = None; im.cleaned_thumb_path = None
    im.clean_status = "none"; im.clean_confidence = 0.0; im.clean_method = ""
    im.clean_progress = 0.0; im.clean_regions = []; im.clean_error = ""
    im.clean_error_code = ""; im.clean_updated_at = None
    im.wm_status = ""; im.wm_class = ""; im.wm_confidence = 0.0
    im.wm_evidence = {}; im.wm_checked_at = None
    im.replacement_status = ""; im.replacement_path = None
    im.replacement_thumb_path = None; im.replacement_confidence = 0.0
    im.replacement_source = ""; im.replacement_checked_at = None
    im.enhanced_path = None; im.enhanced_thumb_path = None
    im.enhance_applied = []; im.enhance_base = ""
    im.content_hash = wm.content_hash_of(dest.read_bytes())
    try:
        from PIL import Image as _PILImage
        with _PILImage.open(dest) as _img:
            _rgb = _img.convert("RGB")
            im.phash = phash(_rgb)
            im.blur_score = blur_score(_rgb)
    except Exception:
        im.phash = ""
    # A user-adjusted crop of a screenshot photo moves its stored bbox.
    _bbox = getattr(im, "source_bbox", None) or {}
    if body.crop and _bbox.get("w") and old_path:
        try:
            _scale_x = float(_bbox["w"]) / max(float(body.crop.get("w") or w), 1)
            _bbox = {**_bbox,
                     "x": int(_bbox.get("x", 0)
                              + float(body.crop.get("x") or 0) * _scale_x),
                     "y": int(_bbox.get("y", 0)
                              + float(body.crop.get("y") or 0) * _scale_x),
                     "w": int(w * _scale_x), "h": int(h * _scale_x)}
            im.source_bbox = _bbox
        except Exception:
            pass
    _refresh_cover_score(im)
    _invalidate_rendered(db, property_id=im.property_id)
    db.commit()
    # Files go only after the DB commit: a failed commit must not
    # leave the row pointing at deleted files.
    for rp in _superseded:
        try: abs_path(rp, user.org_id).unlink(missing_ok=True)
        except Exception: pass
    if im.auto_clean:
        wms = wm_settings(db, user.org_id)
        wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
        db.refresh(im)
    return image_json(im)

@app.delete("/api/images/{image_id}")
def delete_image(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    _paths = [rp for rp in (im.file_path, im.original_path, im.thumb_path,
               im.cleaned_path, im.cleaned_thumb_path,
               getattr(im, "replacement_path", None),
               getattr(im, "replacement_thumb_path", None),
               getattr(im, "enhanced_path", None),
               getattr(im, "enhanced_thumb_path", None)) if rp]
    _prop_id, _was_main = im.property_id, im.is_main
    _invalidate_rendered(db, property_id=_prop_id)
    db.delete(im); db.flush()
    if _was_main:
        # A property with photos must keep a main photo: the best
        # remaining cover by score, not simply the first in line.
        _rest = db.scalars(select(models.PropertyImage).where(
            models.PropertyImage.property_id == _prop_id)).all()
        for _im in _rest:
            _ensure_blur(db, user, _im)
            _refresh_cover_score(_im)
        nxt = photo_mod.choose_cover(_rest) or (_rest[0] if _rest else None)
        if nxt:
            nxt.is_main = True
    db.commit()
    for rp in _paths:
        try: abs_path(rp, user.org_id).unlink(missing_ok=True)
        except Exception: pass
    return {"message": "Image deleted."}

@app.post("/api/images/{image_id}/signed-url")
def signed_url(image_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    im = org_get(db, models.PropertyImage, image_id, user, "Image")
    tok = security.sign_file_token(im.id, user.org_id)
    return {"url": f"/api/images/{im.id}/file?token={tok}",
            "thumb_url": f"/api/images/{im.id}/thumb?token={tok}",
            "original_url": f"/api/images/{im.id}/original-file?token={tok}",
            "cleaned_url": (f"/api/images/{im.id}/cleaned-file?token={tok}"
                            if im.cleaned_path else None),
            "replacement_url": (f"/api/images/{im.id}/replacement-file?token={tok}"
                                if getattr(im, "replacement_path", None) else None),
            "enhanced_url": (f"/api/images/{im.id}/enhanced-file?token={tok}"
                             if getattr(im, "enhanced_path", None) else None),
            "expires_in": 900}

def _image_file(image_id, request, db, kind="effective"):
    im = db.get(models.PropertyImage, image_id)
    if not im: err(404, "Image not found.", "not_found", "")
    token = request.query_params.get("token", "")
    if token and security.verify_file_token(im.id, im.org_id, token):
        pass
    else:
        user = current_user(request, db)
        if im.org_id != user.org_id: err(404, "Image not found.", "not_found", "")
    if kind == "thumb":
        rp = wm.effective_thumb_rel_path(im)
    elif kind == "original":
        rp = im.original_path or im.file_path
    elif kind == "working":
        # The cropped working photo cleaning was applied to: the
        # honest "before" for before/after comparison.
        rp = im.file_path
    elif kind == "cleaned":
        rp = im.cleaned_path
        if not rp: err(404, "No cleaned copy yet.", "not_found", "Run Clean first.")
    elif kind == "cleaned_thumb":
        rp = im.cleaned_thumb_path
        if not rp: err(404, "No cleaned thumbnail yet.", "not_found", "Run Clean first.")
    elif kind == "replacement":
        rp = getattr(im, "replacement_path", None)
        if not rp: err(404, "No replacement original yet.", "not_found", "Replace this photo with its clean original first.")
    elif kind == "replacement_thumb":
        rp = getattr(im, "replacement_thumb_path", None)
        if not rp: err(404, "No replacement thumbnail yet.", "not_found", "Replace this photo with its clean original first.")
    elif kind == "enhanced":
        rp = getattr(im, "enhanced_path", None)
        if not rp: err(404, "No improved copy yet.", "not_found", "Turn on photo improvement first.")
    elif kind == "enhanced_thumb":
        rp = getattr(im, "enhanced_thumb_path", None)
        if not rp: err(404, "No improved thumbnail yet.", "not_found", "Turn on photo improvement first.")
    else:  # effective: cleaned when accepted, else original
        rp = wm.effective_rel_path(im)
    path = abs_path(rp, im.org_id)
    if not path.exists(): err(404, "Image file is missing.", "not_found", "Upload the photo again.")
    _media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
              ".webp": "image/webp", ".gif": "image/gif"}.get(
                  path.suffix.lower(), "image/jpeg")
    return FileResponse(path, media_type=_media,
                        headers={"Cache-Control": "no-cache"})

@app.get("/api/images/{image_id}/file")
def image_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="effective")

@app.get("/api/images/{image_id}/thumb")
def image_thumb(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="thumb")

@app.get("/api/images/{image_id}/original-file")
def image_original_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="original")

@app.get("/api/images/{image_id}/working-file")
def image_working_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="working")

@app.get("/api/images/{image_id}/cleaned-file")
def image_cleaned_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="cleaned")

@app.get("/api/images/{image_id}/cleaned-thumb")
def image_cleaned_thumb(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="cleaned_thumb")

@app.get("/api/images/{image_id}/replacement-file")
def image_replacement_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="replacement")

@app.get("/api/images/{image_id}/replacement-thumb")
def image_replacement_thumb(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="replacement_thumb")

@app.get("/api/images/{image_id}/enhanced-file")
def image_enhanced_file(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="enhanced")

@app.get("/api/images/{image_id}/enhanced-thumb")
def image_enhanced_thumb(image_id: str, request: Request, db: Session = Depends(get_db)):
    return _image_file(image_id, request, db, kind="enhanced_thumb")

# ---------- branding ----------
PROTECTED_FIELDS = {"price_amount","price_currency","price_period","area_value","area_unit",
                    "bedrooms","bathrooms","kitchens","floors","parking","city","area_name",
                    "address","latitude","longitude","construction_year"}
def _all_property_text(prop):
    parts = []
    for f in (prop.fields or {}).values():
        if isinstance(f, dict) and isinstance(f.get("value"), str):
            parts.append(f["value"])
    for lst in (prop.features or [], prop.amenities or [], prop.nearby or []):
        for f in lst:
            v = f.get("value") if isinstance(f, dict) else f
            if isinstance(v, str): parts.append(v)
    return "\n".join(parts)

def branding_changes(prop, profile):
    # Scan every text field (title, overview, description, address, features…)
    # so approved replacement leaves no old agency details anywhere.
    text = _all_property_text(prop)
    detected = detect_branding(text, prop.previous_branding or {})
    # Never propose replacing the user's own current details with themselves.
    from .parser import normalize_phone
    own_phones = {normalize_phone(x) for x in (profile.phones or []) + [profile.whatsapp or ""] if x}
    detected["phones"] = [x for x in detected.get("phones", []) if normalize_phone(x) not in own_phones]
    if profile.email:
        detected["emails"] = [x for x in detected.get("emails", [])
                              if x.lower() != profile.email.lower()]
    own_social = {str(v).lower() for v in (profile.social or {}).values() if v}
    detected["handles"] = [x for x in detected.get("handles", []) if x.lower() not in own_social]
    changes = []
    def add(kind, original, replacement, reason):
        if not original: return
        cid = hashlib.sha256(f"{kind}|{original}".encode()).hexdigest()[:16]
        if any(c["id"] == cid for c in changes): return
        changes.append({"id": cid, "kind": kind, "field": "description", "original": original,
                        "replacement": replacement or "", "reason": reason})
    for ph in detected.get("phones", []):
        repl = (profile.phones or [profile.whatsapp])[0] if (profile.phones or profile.whatsapp) else ""
        add("phone", ph, repl, "Replace previous contact phone with your profile phone.")
    for em in detected.get("emails", []):
        add("email", em, profile.email, "Replace previous email with your profile email.")
    for u in detected.get("urls", []):
        if profile.website and profile.website.rstrip("/") in u: continue
        add("url", u, profile.website, "Replace previous website/link with yours.")
    social_vals = list((profile.social or {}).values())
    for h in detected.get("handles", []):
        add("handle", h, social_vals[0] if social_vals else "", "Replace/remove previous social handle.")
    for name in detected.get("company_names", []):
        if name.lower() != (profile.name or "").lower():
            add("company_name", name, profile.name, "Replace previous company name with yours.")
    for name in detected.get("agent_names", []):
        add("agent_name", name, profile.name,
            "Agent identity change — only apply if you are authorized to replace this contact.")
    warnings = ["Only contact/branding text is changed. Price, area, rooms, location and legal details are never touched.",
                "Only apply changes for content you are authorized to reuse."]
    return changes, warnings, detected

@app.post("/api/branding/propose")
def branding_propose(body: BrandingProposeIn, db: Session = Depends(get_db), user=Depends(current_user)):
    prop = org_get(db, models.Property, body.property_id, user, "Property")
    profile = org_get(db, models.CompanyProfile, body.profile_id, user, "Profile")
    changes, warnings, detected = branding_changes(prop, profile)
    prop.previous_branding = detected; db.commit()
    return {"changes": changes, "warnings": warnings}

@app.post("/api/branding/apply")
def branding_apply(body: BrandingApplyIn, db: Session = Depends(get_db), user=Depends(current_user)):
    if not body.attestation:
        err(400, "Authorization confirmation is required before applying branding changes.",
            "attestation_required", "Tick the authorization confirmation and try again.")
    prop = org_get(db, models.Property, body.property_id, user, "Property")
    profile = org_get(db, models.CompanyProfile, body.profile_id, user, "Profile")
    changes, _, _ = branding_changes(prop, profile)
    selected = [c for c in changes if c["id"] in set(body.change_ids)]
    fields = dict(prop.fields or {}); summary = []
    _URDU = {"0": "0۰٠", "1": "1۱١", "2": "2۲٢", "3": "3۳٣", "4": "4۴٤",
             "5": "5۵٥", "6": "6۶٦", "7": "7۷٧", "8": "8۸٨", "9": "9۹٩"}
    def scrub(val, c):
        if not isinstance(val, str) or not val: return val
        repl = c["replacement"] or ""
        if c["kind"] == "phone":
            digits = re.sub(r"\D", "", c["original"])
            variants = {digits}
            if digits.startswith("0"): variants.add("92" + digits[1:]); variants.add("+92" + digits[1:])
            if digits.startswith("92"): variants.add("0" + digits[2:])
            for v in sorted(variants, key=len, reverse=True):
                pat = r"[\s\-().]?".join("[" + _URDU.get(ch, re.escape(ch)) + "]" if ch.isdigit()
                                           else re.escape(ch) for ch in v)
                val = re.sub(pat, repl, val)
        elif c["kind"] == "url":
            variants = {c["original"],
                        re.sub(r"^https?://", "", c["original"], flags=re.I),
                        re.sub(r"^(https?://)?(www\.)?", "", c["original"], flags=re.I)}
            for v in sorted((x.rstrip("/") for x in variants if x), key=len, reverse=True):
                val = re.sub(re.escape(v) + r"/?", repl, val, flags=re.I)
        else:  # email / handle / company_name / agent_name: case-insensitive
            val = re.sub(re.escape(c["original"]), repl, val, flags=re.I)
        val = re.sub(r"[ \t]{2,}", " ", val)
        val = re.sub(r"\n{3,}", "\n\n", val)
        return val.strip(" \t\n-–—·,;:")
    # Numeric/protected facts are never rewritten; every TEXT field is scrubbed
    # (title, overview, description, address, finish, status, …).
    numeric_fields = {"price_amount", "price_currency", "price_period", "area_value",
                      "area_unit", "bedrooms", "bathrooms", "kitchens", "floors",
                      "parking", "latitude", "longitude", "construction_year"}
    for c in selected:
        for k, f in list(fields.items()):
            if k in numeric_fields or not isinstance(f, dict): continue
            if isinstance(f.get("value"), str):
                nf = dict(f); nf["value"] = scrub(f["value"], c)
                fields[k] = nf
        for attr in ("features", "amenities", "nearby"):
            lst = getattr(prop, attr) or []
            cleaned = []
            for f in lst:
                if isinstance(f, dict) and isinstance(f.get("value"), str):
                    nf = dict(f); nf["value"] = scrub(f["value"], c)
                    if nf["value"]: cleaned.append(nf)
                elif isinstance(f, str):
                    v = scrub(f, c)
                    if v: cleaned.append(v)
                else:
                    cleaned.append(f)
            setattr(prop, attr, cleaned)
        summary.append(f"{c['kind']}: '{c['original']}' → '{c['replacement'] or '(removed)'}'")
    # Applied branding must not resurface from stored detection data.
    pb = dict(prop.previous_branding or {})
    applied_originals = {c["original"].lower() for c in selected}
    for k, vals in list(pb.items()):
        if isinstance(vals, list):
            pb[k] = [v for v in vals if str(v).lower() not in applied_originals]
    prop.previous_branding = pb
    if body.add_source_credit and prop.source_url:
        f = dict(fields.get("description_clean") or make_field("", "manual", "", 1.0))
        credit = f"Source: {prop.source_url}"
        if credit not in str(f.get("value") or ""):
            f["value"] = (str(f.get("value") or "").rstrip() + "\n" + credit).strip()
            fields["description_clean"] = f; summary.append("Added source credit.")
    prop.fields = fields
    audit(db, user, "branding_apply", f"property={prop.id} changes={len(selected)} source_credit={body.add_source_credit}")
    _invalidate_rendered(db, property_id=prop.id)
    db.commit()
    return {"property": property_json(db, prop), "summary": summary}

# ---------- templates & brochures ----------
@app.get("/api/templates")
def templates(user=Depends(current_user)):
    return brochure_mod.list_templates()

@app.get("/api/templates/{template_id}/thumb")
def template_thumb(template_id: str, user=Depends(current_user)):
    if template_id not in {t["id"] for t in brochure_mod.BUILTIN_TEMPLATES}:
        err(404, "Template not found.", "not_found",
            "Choose one of the listed designs.")
    # Real rendered thumbnail asset shipped with the theme, when present.
    if re.fullmatch(r"[a-z0-9-]+", template_id or ""):
        thumb = config.TEMPLATES_DIR / "thumbs" / f"{template_id}.png"
        if thumb.exists():
            return FileResponse(thumb, media_type="image/png")
    from PIL import Image, ImageDraw
    tmpl = next((t for t in brochure_mod.BUILTIN_TEMPLATES if t["id"] == template_id), None)
    colors = (tmpl or {}).get("colors", {"primary": "#eeeeee", "accent": "#333333"})
    def rgb(h):
        h = h.lstrip("#"); return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
    im = Image.new("RGB", (420, 594), rgb(colors.get("primary", "#eeeeee")))
    d = ImageDraw.Draw(im)
    d.rectangle([30, 30, 390, 300], fill=rgb(colors.get("accent", "#333333")))
    d.rectangle([30, 330, 320, 355], fill=rgb(colors.get("accent", "#333333")))
    d.rectangle([30, 375, 260, 392], fill=(150, 150, 150))
    d.rectangle([30, 405, 290, 422], fill=(170, 170, 170))
    buf = io.BytesIO(); im.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")

def brochure_snapshot(b):
    return {"template_id": b.template_id, "layout": b.layout, "language": b.language,
            "profile_id": b.profile_id, "title": b.title, "settings": b.settings or {}, "status": b.status}

def add_revision(db, b, note=""):
    last = db.scalar(select(func.max(models.BrochureRevision.rev)).where(
        models.BrochureRevision.brochure_id == b.id)) or 0
    rev = models.BrochureRevision(org_id=b.org_id, brochure_id=b.id, rev=last + 1,
                                  snapshot=brochure_snapshot(b), note=note)
    db.add(rev)
    try:
        db.flush()
    except Exception:
        db.rollback()
        last = db.scalar(select(func.max(models.BrochureRevision.rev)).where(
            models.BrochureRevision.brochure_id == b.id)) or 0
        rev = models.BrochureRevision(org_id=b.org_id, brochure_id=b.id, rev=last + 1,
                                      snapshot=brochure_snapshot(b), note=note)
        db.add(rev); db.flush()
    return rev

@app.post("/api/brochures")
def create_brochure(body: BrochureIn, db: Session = Depends(get_db), user=Depends(current_user)):
    prop = org_get(db, models.Property, body.property_id, user, "Property")
    _require_no_blocking_conflicts(prop)
    if body.profile_id: org_get(db, models.CompanyProfile, body.profile_id, user, "Profile")
    if body.layout not in ("a4", "digital"):
        err(400, "Layout must be 'a4' or 'digital'.", "bad_layout", "Choose A4 print or digital layout.")
    _tid = brochure_mod.normalize_template_id(body.template_id)
    if _tid is None:
        err(400, "That design is not available.", "bad_template", "Choose one of the listed designs.")
    body.template_id = _tid  # legacy design migrates to the v2.5 default
    if body.language not in ("en", "ur"):
        err(400, "Language must be 'en' or 'ur'.", "validation", "Choose English or Urdu.")
    _tf = (prop.fields or {}).get("title") if isinstance(prop.fields, dict) else None
    title = body.title or str(
        (_tf.get("value") if isinstance(_tf, dict) else _tf) or "Brochure")[:500]
    settings = dict(body.settings or {})
    if body.profile_id and "profile_snapshot" not in settings:
        prof = db.get(models.CompanyProfile, body.profile_id)
        settings["profile_snapshot"] = profile_snapshot(prof)
    settings.setdefault("auto_clean", True)  # watermark auto-clean default ON per brochure
    b = models.Brochure(org_id=user.org_id, property_id=prop.id, profile_id=body.profile_id,
                        template_id=body.template_id, layout=body.layout, language=body.language,
                        title=title, settings=settings)
    db.add(b); db.flush(); add_revision(db, b, "created"); db.commit()
    if settings.get("auto_clean", True):
        wms = wm_settings(db, user.org_id)
        for im in db.scalars(select(models.PropertyImage).where(
                models.PropertyImage.property_id == prop.id)).all():
            if im.auto_clean and im.clean_status == "none" and im.clean_updated_at is None:
                wm.enqueue_clean(db, user, im, prefer=wms.get("prefer") or "auto")
    return brochure_json(b, db)

@app.get("/api/brochures")
def list_brochures(search: str = "", status: str = "", template: str = "", type: str = "",
                   db: Session = Depends(get_db), user=Depends(current_user)):
    q = select(models.Brochure).where(models.Brochure.org_id == user.org_id,
                                      models.Brochure.deleted_at.is_(None))
    if status: q = q.where(models.Brochure.status == status)
    if template: q = q.where(models.Brochure.template_id == template)
    if type: q = q.where(models.Brochure.layout == type)
    if search:
        # Filter in SQL before the limit: filtering the first 500 in
        # Python hid older matching brochures from search entirely.
        _esc = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        q = q.where(models.Brochure.title.ilike(f"%{_esc}%", escape="\\"))
    rows = db.scalars(q.order_by(models.Brochure.updated_at.desc()).limit(500)).all()
    return [brochure_json(b, db) for b in rows]

@app.get("/api/brochures/{brochure_id}")
def get_brochure(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    return brochure_json(org_get_brochure(db, brochure_id, user), db)

@app.patch("/api/brochures/{brochure_id}")
def patch_brochure(brochure_id: str, body: BrochurePatchIn, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    clear_profile = body.profile_id == ""  # explicit clear; null = no change
    if body.profile_id:
        org_get(db, models.CompanyProfile, body.profile_id, user, "Profile")
    if body.template_id:
        _tid = brochure_mod.normalize_template_id(body.template_id)
        if _tid is None:
            err(400, "That design is not available.", "bad_template", "Choose one of the listed designs.")
        body.template_id = _tid  # legacy design migrates to the v2.5 default
    if body.layout and body.layout not in ("a4", "digital"):
        err(400, "Layout must be 'a4' or 'digital'.", "bad_layout", "Choose A4 print or digital layout.")
    if body.language and body.language not in ("en", "ur"):
        err(400, "Language must be 'en' or 'ur'.", "validation", "Choose English or Urdu.")
    if body.status and body.status not in ("draft", "final"):
        err(400, "Status must be draft or final.", "validation", "Choose Draft or Final.")
    changed = False
    for k in ("template_id", "layout", "language", "profile_id", "title", "status"):
        v = getattr(body, k)
        if k == "profile_id" and clear_profile:
            continue
        if v is not None and getattr(b, k) != v:
            setattr(b, k, v); changed = True
    if body.settings is not None and body.settings != b.settings:
        b.settings = body.settings; changed = True
    if clear_profile and (b.profile_id is not None
                          or "profile_snapshot" in (b.settings or {})):
        b.profile_id = None
        st = dict(b.settings or {}); st.pop("profile_snapshot", None)
        b.settings = st; changed = True
    if body.profile_id is not None and body.profile_id:
        prof = db.get(models.CompanyProfile, body.profile_id)
        if prof and prof.org_id == user.org_id:
            st = dict(b.settings or {})
            _snap = profile_snapshot(prof)
            if st.get("profile_snapshot") != _snap:
                # Same profile re-applied after a profile edit: the
                # snapshot changed, so rendered files are stale.
                st["profile_snapshot"] = _snap
                b.settings = st; changed = True
    if changed:
        _clear_rendered_files(b)  # never serve a stale PDF after an edit
        add_revision(db, b, "settings change")
    db.commit(); return brochure_json(b, db)

@app.delete("/api/brochures/{brochure_id}")
def delete_brochure(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    b.deleted_at = datetime.now(timezone.utc); db.commit()
    return {"message": "Brochure deleted. You can undo this.", "id": b.id}

@app.post("/api/brochures/{brochure_id}/restore-delete")
def restore_delete(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user, allow_deleted=True)
    b.deleted_at = None; db.commit(); return brochure_json(b, db)

@app.post("/api/brochures/{brochure_id}/duplicate")
def duplicate_brochure(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    _require_brochure_no_blocking_conflicts(db, b, user)
    copy = models.Brochure(org_id=user.org_id, property_id=b.property_id, profile_id=b.profile_id,
                           template_id=brochure_mod.resolve_template_id(b.template_id), layout=b.layout, language=b.language,
                           title=(b.title or "Brochure") + " (copy)",
                           settings=json.loads(json.dumps(b.settings or {})))
    db.add(copy); db.flush(); add_revision(db, copy, "duplicated"); db.commit()
    return brochure_json(copy, db)

@app.post("/api/brochures/{brochure_id}/finalize")
def finalize_brochure(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    _require_brochure_no_blocking_conflicts(db, b, user)
    b.status = "final"; add_revision(db, b, "finalized"); db.commit()
    return brochure_json(b, db)

@app.post("/api/brochures/{brochure_id}/regenerate-profile")
def regenerate_profile(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    """Apply the CURRENT company profile to an existing brochure (explicit user action)."""
    b = org_get_brochure(db, brochure_id, user)
    if not b.profile_id:
        err(400, "This brochure has no company profile.", "no_profile",
            "Choose a company profile first, then regenerate.")
    prof = org_get(db, models.CompanyProfile, b.profile_id, user, "Profile")
    st = dict(b.settings or {}); st["profile_snapshot"] = profile_snapshot(prof)
    b.settings = st; _clear_rendered_files(b)
    add_revision(db, b, "regenerated with updated profile")
    db.commit(); return brochure_json(b, db)

def _brochure_render_inputs(db, user, b, preview=False):
    prop = org_get(db, models.Property, b.property_id, user, "Property")
    profile = db.get(models.CompanyProfile, b.profile_id) if b.profile_id else None
    if profile and profile.org_id != user.org_id: profile = None
    snap = (b.settings or {}).get("profile_snapshot")
    if snap: profile = snap  # snapshot wins: profile edits apply to new brochures only
    imgs = db.scalars(select(models.PropertyImage).where(
        models.PropertyImage.property_id == prop.id, models.PropertyImage.included.is_(True))
        .order_by(models.PropertyImage.is_main.desc(), models.PropertyImage.sort_order)).all()
    # Enhancement: brochure setting wins; absent = organization setting.
    _enh = (b.settings or {}).get("enhance")
    enhance_on = wm.enhance_settings(db, user.org_id)["enabled"] \
        if _enh is None else bool(_enh)
    files, caps = [], []
    for im in imgs:
        # Accepted replacement / cleaned copy wins; flagged /
        # kept_original / unprocessed images render the original.
        # The enhanced copy is used when enhancement is on.
        # Caption travels with its file: filtering the two lists by
        # different paths shifted captions onto the wrong photos.
        try:
            p = abs_path(wm.brochure_image_rel_path(db, im, enhance_on),
                         user.org_id)
        except Exception:
            continue
        if p.exists():
            files.append(p); caps.append(im.caption or ((getattr(im, 'room_label', '') or normalize_photo_label(getattr(im, 'label', ''))).replace('_', ' ').title() if (getattr(im, 'room_label', '') not in ('', 'other') or getattr(im, 'label', '')) else ''))
    _lp = profile.get("logo_path") if isinstance(profile, dict) else getattr(profile, "logo_path", None)
    logo = None
    if _lp:
        try:
            logo = abs_path(_lp, user.org_id)
            if not logo.exists():
                logo = None
        except Exception:
            # Snapshot logo from another org (restore) or a stale path:
            # render without a logo instead of failing the brochure.
            logo = None
    _fn = brochure_mod.build_preview_html if preview else brochure_mod.build_html
    html_text = _fn(b, prop, profile, files, logo, captions=caps)
    return html_text, files, logo

def build_brochure_html(db, user, b, preview=False):
    return _brochure_render_inputs(db, user, b, preview=preview)[0]

def _brochure_html_and_hash(db, user, b):
    """(html, render_hash) for the brochure as it stands right now.
    The hash covers the full payload + template + photo/logo bytes
    (see brochure.render_hash), so preview and download can prove
    they are the same brochure or warn that something changed."""
    html_text, files, logo = _brochure_render_inputs(db, user, b)
    return html_text, brochure_mod.render_hash(html_text, files, logo)

def _preview_sync(db, user, b, stage_cb=None):
    _require_brochure_no_blocking_conflicts(db, b, user)
    if stage_cb:
        stage_cb(20, "Building brochure…")
    html_text, rhash = _brochure_html_and_hash(db, user, b)
    if stage_cb:
        stage_cb(50, "Rendering preview pages…")
    out_dir = org_dir(user.org_id) / "brochures" / b.id
    try:
        files = brochure_mod.render(html_text, out_dir, "preview", b.layout, "png")
    except Exception as e:
        err(500, "Preview rendering failed.", "render_failed",
            "Try again; if it keeps failing, reduce photo sizes or choose another template.")
    rendered = dict(b.rendered or {}); rendered["preview"] = [rel(f) for f in files]
    hashes = _render_hashes(b); hashes["preview"] = rhash; rendered["_hashes"] = hashes
    b.rendered = rendered
    db.commit()
    tok = security.sign_file_token(b.id, user.org_id)
    return {"pages": [{"image_url": f"/api/brochures/{b.id}/preview/{i+1}?token={tok}"}
                      for i in range(len(files))],
            "photo_warnings": _photo_warnings(db, b.property_id),
            "render_hash": rhash,
            "html_url": f"/api/brochures/{b.id}/html?token={tok}"}


@app.post("/api/brochures/{brochure_id}/preview")
def preview_brochure(brochure_id: str, body: PreviewIn | None = None,
                     db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    _require_brochure_no_blocking_conflicts(db, b, user)
    if body is not None and body.background:
        for existing in db.scalars(select(models.Job).where(
                models.Job.org_id == user.org_id,
                models.Job.kind == "preview",
                models.Job.brochure_id == b.id,
                models.Job.status.in_(("queued", "running")))).all():
            return {"job_id": existing.id, "status": existing.status,
                    "queue_position": _queue_position(db, existing)}
        job = models.Job(org_id=user.org_id, user_id=user.id,
                         kind="preview", brochure_id=b.id,
                         payload={}, message="Queued")
        db.add(job); db.commit()
        return {"job_id": job.id, "status": job.status,
                "queue_position": _queue_position(db, job)}
    return _preview_sync(db, user, b)

def _brochure_file_access(brochure_id, request, db):
    b = db.get(models.Brochure, brochure_id)
    if not b or b.deleted_at: err(404, "Brochure not found.", "not_found", "")
    token = request.query_params.get("token", "")
    if token and security.verify_file_token(b.id, b.org_id, token):
        return b
    user = current_user(request, db)
    if b.org_id != user.org_id: err(404, "Brochure not found.", "not_found", "")
    return b

@app.get("/api/brochures/{brochure_id}/preview/{page}")
def preview_page(brochure_id: str, page: int, request: Request, db: Session = Depends(get_db)):
    b = _brochure_file_access(brochure_id, request, db)
    pages = (b.rendered or {}).get("preview") or []
    if page < 1 or page > len(pages): err(404, "Preview page not found.", "not_found", "Generate the preview again.")
    return FileResponse(abs_path(pages[page - 1], b.org_id), media_type="image/png")

@app.get("/api/brochures/{brochure_id}/html")
def brochure_html_ep(brochure_id: str, request: Request, db: Session = Depends(get_db)):
    b = _brochure_file_access(brochure_id, request, db)
    # Build with a minimal user shim scoped to the brochure's org
    class _U: org_id = b.org_id; id = ""
    return Response(build_brochure_html(db, _U(), b), media_type="text/html")

@app.post("/api/brochures/{brochure_id}/render")
def render_brochure(brochure_id: str, body: RenderIn, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    _require_brochure_no_blocking_conflicts(db, b, user)
    if body.format not in ("pdf", "png", "jpg"):
        err(400, "Format must be pdf, png or jpg.", "bad_format", "Choose PDF for print, PNG/JPG for sharing.")
    _, rhash = _brochure_html_and_hash(db, user, b)
    hashes = _render_hashes(b)
    preview_hash = hashes.get("preview")
    changed_since_preview = bool(preview_hash and preview_hash != rhash)
    rendered = dict(b.rendered or {})
    # Reuse: this exact brochure (same render hash) was already rendered
    # in this format -- or, for PNG, the preview pages ARE the export.
    reuse_from = None
    if hashes.get(body.format) == rhash and rendered.get(body.format):
        reuse_from = body.format
    elif body.format == "png" and preview_hash == rhash and rendered.get("preview"):
        reuse_from = "preview"
    if reuse_from:
        files = rendered[reuse_from]
        if isinstance(files, str): files = [files]
        if files and all(abs_path(f, user.org_id).exists() for f in files):
            if reuse_from != body.format:
                rendered[body.format] = list(files)
                hashes[body.format] = rhash; rendered["_hashes"] = hashes
                b.rendered = rendered; db.commit()
            return {"job_id": None, "reused": True, "render_hash": rhash,
                    "preview_render_hash": preview_hash,
                    "changed_since_preview": changed_since_preview,
                    "photo_warnings": _photo_warnings(db, b.property_id)}
    job = models.Job(org_id=user.org_id, user_id=user.id, kind="render", brochure_id=b.id,
                     payload={"format": body.format}, message="Queued")
    db.add(job); db.commit()
    return {"job_id": job.id, "reused": False, "render_hash": rhash,
            "preview_render_hash": preview_hash,
            "changed_since_preview": changed_since_preview,
            "photo_warnings": _photo_warnings(db, b.property_id)}

@app.get("/api/brochures/{brochure_id}/download")
def download_brochure(brochure_id: str, format: str = "pdf",
                      db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    _require_brochure_no_blocking_conflicts(db, b, user)
    if format not in ("pdf", "png", "jpg", "preview"):
        err(400, "Format must be pdf, png or jpg.", "bad_format", "Choose PDF for print, PNG/JPG for sharing.")
    rendered = b.rendered or {}
    files = rendered.get(format)
    stored_hash = _render_hashes(b).get(format)
    if files and stored_hash:
        _, current_hash = _brochure_html_and_hash(db, user, b)
        if current_hash != stored_hash:
            err(409, "The brochure changed after this file was made, so it "
                     "no longer matches the current details.",
                "stale_render",
                "Tap Download again to make a fresh file from the latest details.")
    if not files:
        err(404, f"No {format.upper()} has been generated yet.", "not_rendered",
            "Tap Download/Render first and wait for it to finish.")
    if isinstance(files, str): files = [files]
    paths = [abs_path(f, user.org_id) for f in files]
    paths = [p for p in paths if p.exists()]
    if not paths: err(404, "Rendered file is missing.", "not_found", "Render the brochure again.")
    safe_title = re.sub(r"[^A-Za-z0-9 _-]", "", b.title or "brochure").strip() or "brochure"
    if len(paths) == 1:
        media = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "preview": "image/png"}[format]
        _ext = "png" if format == "preview" else format
        return FileResponse(paths[0], media_type=media, filename=f"{safe_title}.{_ext}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths: z.write(p, p.name)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe_title}-{format}.zip"'})

@app.get("/api/brochures/{brochure_id}/revisions")
def list_revisions(brochure_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    rows = db.scalars(select(models.BrochureRevision).where(
        models.BrochureRevision.brochure_id == b.id).order_by(models.BrochureRevision.rev.desc())).all()
    return [{"id": r.id, "rev": r.rev, "note": r.note, "snapshot": r.snapshot,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]

@app.post("/api/brochures/{brochure_id}/revisions/{rev}/restore")
def restore_revision(brochure_id: str, rev: int, db: Session = Depends(get_db), user=Depends(current_user)):
    b = org_get_brochure(db, brochure_id, user)
    r = db.scalar(select(models.BrochureRevision).where(
        models.BrochureRevision.brochure_id == b.id, models.BrochureRevision.rev == rev))
    if not r: err(404, "Revision not found.", "not_found", "")
    snap = r.snapshot or {}
    for k in ("template_id", "layout", "language", "profile_id", "title", "status"):
        if k in snap: setattr(b, k, snap[k])
    b.settings = snap.get("settings") or {}
    _clear_rendered_files(b)
    add_revision(db, b, f"restored rev {rev}"); db.commit()
    return brochure_json(b, db)

# ---------- backup / export / restore ----------
def build_export_zip(db, org_id) -> bytes:
    buf = io.BytesIO()
    def rows(model):
        return db.scalars(select(model).where(model.org_id == org_id)).all()
    data = {"version": 1, "exported_at": datetime.now(timezone.utc).isoformat(),
            "profiles": [{k: getattr(p, k) for k in ("id","name","tagline","phones","whatsapp","email",
                          "address","website","social","colors","font","footer","language",
                          "default_template","logo_path")} for p in rows(models.CompanyProfile)],
            "properties": [{"id": p.id, "source_url": p.source_url, "status": p.status, "fields": p.fields,
                            "features": p.features, "amenities": p.amenities, "nearby": p.nearby,
                            "previous_branding": p.previous_branding, "warnings": p.warnings,
                            "conflicts": p.conflicts, "completeness": p.completeness,
                            "extra_specs": getattr(p, "extra_specs", None) or [],
                            "manual_photo_order": bool(
                                getattr(p, "manual_photo_order", False)),
                            "extraction": getattr(p, "extraction", None) or {}}
                           for p in rows(models.Property)],
            "images": [{"id": i.id, "property_id": i.property_id, "file_path": i.file_path,
                        "original_path": i.original_path, "thumb_path": i.thumb_path, "width": i.width,
                        "height": i.height, "bytes": i.bytes, "caption": i.caption,
                        "included": i.included, "is_main": i.is_main, "sort_order": i.sort_order,
                        "warnings": i.warnings, "phash": i.phash, "source": i.source,
                        "source_url": i.source_url, "source_site": i.source_site,
                        "content_hash": i.content_hash, "rights_status": i.rights_status,
                        "auto_clean": i.auto_clean, "clean_status": i.clean_status,
                        "clean_confidence": i.clean_confidence, "clean_method": i.clean_method,
                        "cleaned_path": i.cleaned_path, "cleaned_thumb_path": i.cleaned_thumb_path,
                        "clean_coverage": i.clean_coverage, "clean_regions": i.clean_regions,
                        "rights_confirmed_at": i.rights_confirmed_at.isoformat()
                            if i.rights_confirmed_at else None,
                        "room_label": getattr(i, "room_label", "other"),
                        "room_label_confidence": getattr(i, "room_label_confidence", 0.0),
                        "room_label_user_set": bool(getattr(i, "room_label_user_set", False)),
                        "blur_score": getattr(i, "blur_score", 0.0),
                        "cover_score": getattr(i, "cover_score", 0.0),
                        "is_main_user_set": bool(getattr(i, "is_main_user_set", False)),
                        "source_bbox": getattr(i, "source_bbox", None) or {},
                        "detection_confidence": getattr(i, "detection_confidence", 0.0),
                        "wm_status": i.wm_status, "wm_class": i.wm_class,
                        "wm_confidence": i.wm_confidence, "wm_evidence": i.wm_evidence,
                        "wm_user_set": i.wm_user_set,
                        "replacement_status": i.replacement_status,
                        "replacement_path": i.replacement_path,
                        "replacement_thumb_path": i.replacement_thumb_path,
                        "replacement_confidence": i.replacement_confidence,
                        "replacement_source": i.replacement_source,
                        "enhanced_path": i.enhanced_path,
                        "enhanced_thumb_path": i.enhanced_thumb_path,
                        "enhance_applied": i.enhance_applied,
                        "enhance_base": i.enhance_base,
                        "enhance_override": i.enhance_override,
                        "clean_error": i.clean_error,
                        "clean_error_code": i.clean_error_code}
                       for i in rows(models.PropertyImage)],
            "brochures": [{"id": b.id, "property_id": b.property_id, "profile_id": b.profile_id,
                           "template_id": b.template_id, "layout": b.layout, "language": b.language,
                           "status": b.status, "title": b.title, "settings": b.settings}
                          for b in rows(models.Brochure) if not b.deleted_at],
            "settings": _settings_out(get_settings(db, org_id)[1])}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, ensure_ascii=False, indent=1))
        base = config.DATA_DIR / "orgs" / org_id
        if base.exists():
            for f in base.rglob("*"):
                if f.is_file() and "backups" not in f.parts:
                    z.write(f, "files/" + str(f.relative_to(base)))
    return buf.getvalue()

@app.get("/api/export")
def export_ep(db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    data = build_export_zip(db, user.org_id)
    audit(db, user, "export", ""); db.commit()
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="brochure-export.zip"'})

@app.post("/api/backup")
def backup_ep(db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    data = build_export_zip(db, user.org_id)
    dest = org_dir(user.org_id) / "backups"; dest.mkdir(exist_ok=True)
    path = dest / f"backup-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.zip"
    path.write_bytes(data)
    row = models.Backup(org_id=user.org_id, file_path=rel(path), bytes=len(data))
    db.add(row); audit(db, user, "backup", path.name); db.commit()
    return {"backup_id": row.id, "bytes": len(data)}

@app.get("/api/backups")
def list_backups(db: Session = Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(models.Backup).where(models.Backup.org_id == user.org_id)
                      .order_by(models.Backup.created_at.desc())).all()
    return [{"id": r.id, "bytes": r.bytes,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]

def _restore_sync(db, user, data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
        if len(infos) > 5000 or sum(i.file_size for i in infos) > 500 * 1024 * 1024:
            err(413, "That backup is too large to restore safely.", "too_large",
                "Restore a smaller export, or split the backup.")
        payload = json.loads(z.read("data.json"))
        if not isinstance(payload, dict):
            raise ValueError("bad payload")
        for _k in ("profiles", "properties", "images", "brochures"):
            if _k in payload and not isinstance(payload[_k], list):
                raise ValueError("bad payload")
        for _row in (payload.get("profiles") or []) + (payload.get("properties") or []):
            if not isinstance(_row, dict) or not _row.get("id"):
                raise ValueError("bad payload")
        # Images/brochures rows and nested containers too: a malformed
        # backup must be a clean 400, not a 500 halfway through import.
        for _row in (payload.get("images") or []) + (payload.get("brochures") or []):
            if not isinstance(_row, dict):
                raise ValueError("bad payload")
        for _row in payload.get("properties") or []:
            for _k in ("fields", "previous_branding", "extraction"):
                if _row.get(_k) is not None and not isinstance(_row[_k], dict):
                    raise ValueError("bad payload")
            for _k in ("features", "amenities", "nearby", "extra_specs",
                       "warnings", "conflicts"):
                if _row.get(_k) is not None and not isinstance(_row[_k], list):
                    raise ValueError("bad payload")
        for _row in payload.get("brochures") or []:
            if _row.get("settings") is not None \
                    and not isinstance(_row["settings"], dict):
                raise ValueError("bad payload")
        if payload.get("settings") is not None \
                and not isinstance(payload["settings"], dict):
            raise ValueError("bad payload")
    except ApiError:
        raise
    except Exception:
        err(400, "That is not a valid export/backup ZIP.", "bad_backup",
            "Upload a ZIP created by Export or Backup in this app.")
    # Extract files into this org (path-traversal safe), remapping old org prefix
    file_map = {}
    base = org_dir(user.org_id)
    _written = []
    try:
        for name in z.namelist():
            if not name.startswith("files/") or name.endswith("/"): continue
            rel_inside = name[len("files/"):]
            dest = (base / rel_inside).resolve()
            if base.resolve() not in dest.parents: continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(name))
            _written.append(dest)
            file_map[rel_inside] = rel(dest)
    except Exception:
        for _f in _written:
            try: _f.unlink(missing_ok=True)
            except Exception: pass
        err(400, "Restore failed while reading the backup files.", "bad_backup",
            "Upload the backup ZIP again; nothing was restored.")
    def remap(old_path):
        if not old_path: return None
        parts = Path(old_path).parts
        # old: orgs/<oldorg>/rest...
        inside = str(Path(*parts[2:])) if len(parts) > 2 and parts[0] == "orgs" else old_path
        return file_map.get(inside)
    def _s(v, cap=2000):
        return str(v)[:cap] if isinstance(v, (str, int, float)) else ""
    def _i(v):
        try: return int(v)
        except (TypeError, ValueError): return 0
    def _f(v):
        try: return float(v)
        except (TypeError, ValueError): return 0.0
    id_map = {}
    imported = {"properties": 0, "brochures": 0, "images": 0, "profiles": 0}
    for p in payload.get("profiles", []):
        row = models.CompanyProfile(org_id=user.org_id, name=_s(p.get("name"), 200),
            tagline=_s(p.get("tagline"), 300),
            phones=[_s(x, 50) for x in p["phones"]][:20] if isinstance(p.get("phones"), list) else [],
            whatsapp=_s(p.get("whatsapp"), 50), email=_s(p.get("email"), 320),
            address=_s(p.get("address")), website=_s(p.get("website"), 500),
            social=p["social"] if isinstance(p.get("social"), dict) else {},
            colors=p["colors"] if isinstance(p.get("colors"), dict) else {},
            font=_s(p.get("font"), 100), footer=_s(p.get("footer")),
            language=p.get("language") if p.get("language") in ("en", "ur") else "en", default_template=brochure_mod.normalize_template_id(p.get("default_template")) or brochure_mod.DEFAULT_TEMPLATE_ID,
            logo_path=remap(p.get("logo_path")))
        db.add(row); db.flush(); id_map[p["id"]] = row.id
        imported["profiles"] += 1
    for p in payload.get("properties", []):
        row = models.Property(org_id=user.org_id,
            source_url=_s(p.get("source_url"), 2048) or None,
            status=p.get("status") if p.get("status") in ("review", "ready") else "review",
            fields=p.get("fields") or {}, features=p.get("features") or [], amenities=p.get("amenities") or [],
            nearby=p.get("nearby") or [], previous_branding=p.get("previous_branding") or {},
            warnings=p.get("warnings") or [], conflicts=p.get("conflicts") or [],
            completeness=min(1.0, max(0.0, _f(p.get("completeness")))),
            extra_specs=p.get("extra_specs") or [], extraction=p.get("extraction") or {},
            manual_photo_order=bool(p.get("manual_photo_order")))
        db.add(row); db.flush(); id_map[p["id"]] = row.id
        imported["properties"] += 1
    for i in payload.get("images", []):
        if i.get("property_id") not in id_map: continue
        fp = remap(i.get("file_path"))
        if not fp: continue
        db.add(models.PropertyImage(org_id=user.org_id, property_id=id_map[i["property_id"]],
            file_path=fp, original_path=remap(i.get("original_path")), thumb_path=remap(i.get("thumb_path")),
            width=_i(i.get("width")), height=_i(i.get("height")), bytes=_i(i.get("bytes")),
            caption=_s(i.get("caption"), 500), included=bool(i.get("included", True)),
            is_main=bool(i.get("is_main", False)), sort_order=_i(i.get("sort_order")),
            warnings=i.get("warnings") or [], phash=i.get("phash") or "", source=i.get("source") or "upload",
            source_url=i.get("source_url"), source_site=i.get("source_site") or "",
            content_hash=i.get("content_hash") or "",
            rights_status=wm.normalize_rights(i.get("rights_status")),
            auto_clean=i.get("auto_clean", True),
            clean_status=i.get("clean_status") or "none",
            clean_confidence=i.get("clean_confidence") or 0.0,
            clean_method=i.get("clean_method") or "",
            cleaned_path=remap(i.get("cleaned_path")),
            cleaned_thumb_path=remap(i.get("cleaned_thumb_path")),
            clean_coverage=_f(i.get("clean_coverage")),
            clean_regions=i.get("clean_regions") if isinstance(i.get("clean_regions"), list) else [],
            rights_confirmed_at=_parse_dt(i.get("rights_confirmed_at")),
            rights_confirmed_by=(user.id if i.get("rights_confirmed_at") else None),
            label=(photo_mod.normalize_room_label(i.get("room_label") or i.get("label")) or "other"),
            room_label=(photo_mod.normalize_room_label(i.get("room_label") or i.get("label")) or "other"),
            room_label_confidence=_f(i.get("room_label_confidence")),
            room_label_user_set=bool(i.get("room_label_user_set")),
            blur_score=_f(i.get("blur_score")), cover_score=_f(i.get("cover_score")),
            is_main_user_set=bool(i.get("is_main_user_set")),
            source_bbox=i.get("source_bbox") if isinstance(i.get("source_bbox"), dict) else {},
            detection_confidence=_f(i.get("detection_confidence")),
            wm_status=_s(i.get("wm_status"), 20), wm_class=_s(i.get("wm_class"), 20),
            wm_confidence=_f(i.get("wm_confidence")),
            wm_evidence=i.get("wm_evidence") if isinstance(i.get("wm_evidence"), dict) else {},
            wm_user_set=bool(i.get("wm_user_set")),
            replacement_status=_s(i.get("replacement_status"), 20),
            replacement_path=remap(i.get("replacement_path")),
            replacement_thumb_path=remap(i.get("replacement_thumb_path")),
            replacement_confidence=_f(i.get("replacement_confidence")),
            replacement_source=_s(i.get("replacement_source"), 80),
            enhanced_path=remap(i.get("enhanced_path")),
            enhanced_thumb_path=remap(i.get("enhanced_thumb_path")),
            enhance_applied=i.get("enhance_applied") if isinstance(i.get("enhance_applied"), list) else [],
            enhance_base=remap(i.get("enhance_base")) or "",
            enhance_override=i.get("enhance_override")
                if isinstance(i.get("enhance_override"), bool) else None,
            clean_error=_s(i.get("clean_error"), 2000),
            clean_error_code=_s(i.get("clean_error_code"), 40)))
        imported["images"] += 1
    for b in payload.get("brochures", []):
        if b.get("property_id") not in id_map: continue
        _settings = dict(b.get("settings") or {})
        _snap = _settings.get("profile_snapshot")
        if isinstance(_snap, dict):
            # Snapshot logo/id pointed at the source org: remap to the
            # restored copies or drop the logo, never keep a path into
            # another org (it 403'd the whole brochure render).
            _snap = dict(_snap)
            _snap["logo_path"] = remap(_snap.get("logo_path"))
            if _snap.get("id") in id_map:
                _snap["id"] = id_map[_snap["id"]]
            _settings["profile_snapshot"] = _snap
        row = models.Brochure(org_id=user.org_id, property_id=id_map[b["property_id"]],
            profile_id=id_map.get(b.get("profile_id")), template_id=brochure_mod.normalize_template_id(b.get("template_id")) or brochure_mod.DEFAULT_TEMPLATE_ID,
            layout=b.get("layout") if b.get("layout") in ("a4", "digital") else "a4",
            language=b.get("language") if b.get("language") in ("en", "ur") else "en",
            status=b.get("status") if b.get("status") in ("draft", "final") else "draft",
            title=_s(b.get("title"), 500), settings=_settings)
        db.add(row); db.flush(); add_revision(db, row, "restored")
        imported["brochures"] += 1
    # Exported settings were silently dropped on restore; apply them
    # through the same allow-list as PUT /api/settings (file paths in
    # old-logo/taught-marks records can never be set this way).
    if isinstance(payload.get("settings"), dict) and payload["settings"]:
        try:
            _apply_settings(db, user, payload["settings"])
        except ApiError:
            pass  # a bad settings value must not sink the whole restore
    audit(db, user, "restore", f"properties={imported['properties']}")
    db.commit()
    return {"message": "Restore complete (imported as new copies).",
            "properties": imported["properties"],
            "brochures": imported["brochures"],
            "images": imported["images"],
            "profiles": imported["profiles"]}

@app.post("/api/restore")
async def restore_ep(file: UploadFile = File(...), db: Session = Depends(get_db), user=Depends(current_user)):
    require_role(user, "owner", "admin")
    data = await _read_capped(file, 200 * 1024 * 1024)
    # Unzipping + importing a whole backup is heavy sync work.
    return await _offload(_restore_sync, db, user, data)

# ---------- AI / bookmarklet ----------
@app.post("/api/ai/polish")
def ai_polish(body: AiPolishIn, db: Session = Depends(get_db), user=Depends(current_user)):
    # Each call can occupy a worker for up to 120 s at the provider;
    # bound how often one account can start them.
    _rate_limit(f"ai-polish:{user.org_id}:{user.id}", 20)
    prop = org_get(db, models.Property, body.property_id, user, "Property")
    settings = get_settings(db, user.org_id)[1]
    ai_cfg = settings.get("ai") or {}
    if not ai_cfg.get("enabled") and not config.AI_PROVIDER:
        err(501, "AI polish is not configured on this server.", "ai_unconfigured",
            "An admin can enable it in Settings → AI (free local Ollama or a Hugging Face model), "
            "or use the built-in description, which needs no AI.")
    if config.AI_PROVIDER and not ai_cfg.get("provider"):
        ai_cfg = {"provider": config.AI_PROVIDER, "model": config.AI_MODEL, "base_url": config.AI_BASE_URL}
    # Server-configured only when the effective provider/model/base are
    # exactly the operator's env values; anything the org changed is
    # org-chosen (no global key, no private hosts for non-local providers).
    server_configured = bool(config.AI_PROVIDER) and \
        (ai_cfg.get("provider") or "") == config.AI_PROVIDER and \
        (ai_cfg.get("model") or "") == config.AI_MODEL and \
        (ai_cfg.get("base_url") or "") == config.AI_BASE_URL
    fields = prop.fields or {}
    source = str((fields.get("description_original") or fields.get("description_clean") or {}).get("value") or "")
    if not source:
        err(400, "There is no description to polish yet.", "no_description",
            "Add a description first, or generate one from the verified fields.")
    try:
        out = ai_mod.polish(ai_cfg, source, fields,
                            server_configured=server_configured)
    except ai_mod.AIUnconfigured as e:
        err(501, str(e), "ai_unconfigured",
            "Set a provider and model in Settings → AI (Ollama runs free locally), then try again.")
    except ai_mod.FactsLockViolation as e:
        err(422, str(e), "facts_lock",
            "The AI text was rejected to avoid invented facts. The original description was kept; try again or edit manually.")
    except Exception as e:
        err(502, "AI provider request failed.", "ai_failed",
            "Check the AI provider is running/reachable in Settings, or keep the built-in description.")
    new_fields = dict(fields)
    new_fields["description_clean"] = make_field(out, "ai_derived", ai_cfg.get("provider",""), 0.7)
    prop.fields = new_fields; audit(db, user, "ai_polish", ai_cfg.get("provider",""))
    _invalidate_rendered(db, property_id=prop.id)
    db.commit()
    return {"text": out, "ai_polished": True, "property": property_json(db, prop)}

@app.get("/api/bookmarklet")
def bookmarklet(user=Depends(current_user)):
    # The bookmarklet runs on the listing site, so it must never see or store
    # the app access token, and cross-origin fetch would be CORS-blocked.
    # Instead it downloads a capture JSON file; the user uploads that file in
    # the app (Upload tab) where they are already signed in.
    code = ("javascript:(function(){try{var imgs=[];"
            "document.querySelectorAll('img').forEach(function(i){"
            "var u=i.currentSrc||i.src||i.getAttribute('data-src')||'';"
            "if(u&&u.indexOf('data:')!==0&&imgs.indexOf(u)<0)imgs.push(u)});"
            "var data={source_url:location.href,title:document.title,"
            "html:document.documentElement.outerHTML,"
            "text:document.body?document.body.innerText:'',"
            "image_urls:imgs.slice(0,30),captured_at:new Date().toISOString()};"
            "var blob=new Blob([JSON.stringify(data)],{type:'application/json'});"
            "var a=document.createElement('a');a.href=URL.createObjectURL(blob);"
            "a.download='listing-capture.json';document.body.appendChild(a);a.click();"
            "setTimeout(function(){URL.revokeObjectURL(a.href);a.remove()},500);"
            "alert('Listing captured. Open the app, go to Create Brochure, Upload, "
            "and choose the downloaded listing-capture.json file.');"
            "}catch(e){alert('Capture failed: '+e+'. Copy the listing text and paste it in the app instead.')}})()")
    return {"code": code, "method": "bookmarklet_capture",
            "capture_format": {"source_url": "string", "title": "string",
                               "html": "string (optional)", "text": "string (optional)",
                               "image_urls": ["string"], "captured_at": "ISO date string"},
            "instructions": "Drag this to your bookmarks bar. On a listing page you are "
                            "allowed to use, click it: a listing-capture.json file downloads. "
                            "Then in the app choose Create Brochure, Upload, and select that "
                            "file. No password or token is ever asked for on the listing site."}

# ---------- job runner ----------
_runner_started = False
# Test/maintenance hook: while set, workers leave queued jobs queued.
_jobs_paused = threading.Event()

def _photo_progress(progress, base, span):
    """Map per-photo (done,total) onto a real progress slice."""
    def cb(done, total):
        pct = base + int(span * done / max(total, 1))
        progress(min(pct, base + span),
                 f"Saving photos… {done} of {total}")
    return cb

def _run_input_job(db, user, job, progress, cancelled):
    """paste/capture/screenshots/upload/screenshot as a background job."""
    payload = job.payload or {}
    method = payload.get("method") or ""
    input_path = abs_path(payload["input_file"], job.org_id)
    meta = json.loads(input_path.read_text())
    data_bytes = None
    if meta.get("data_file"):
        data_bytes = (input_path.parent / meta["data_file"]).read_bytes()
    merge_id = meta.get("merge_into_property_id")
    pre_ids = {r.id for r in db.scalars(select(models.Property).where(
        models.Property.org_id == user.org_id)).all()}
    photo_cb = _photo_progress(progress, 55, 43)
    try:
        if method == "paste":
            out = _paste_sync(db, user, meta, stage_cb=progress,
                              cancel_check=cancelled, progress_cb=photo_cb)
        elif method == "capture":
            out = _save_capture(db, user, meta,
                                method="bookmarklet_capture",
                                stage_cb=progress, cancel_check=cancelled,
                                progress_cb=photo_cb)
        elif method == "screenshots":
            out = _screenshots_sync(db, user, meta, stage_cb=progress,
                                    cancel_check=cancelled,
                                    progress_cb=photo_cb)
        elif method == "upload":
            out = _upload_sync(db, user, meta.get("filename") or "",
                               data_bytes or b"",
                               meta.get("source_url") or "", merge_id,
                               stage_cb=progress, cancel_check=cancelled,
                               progress_cb=photo_cb)
        elif method == "screenshot":
            target = _merge_target(db, user, merge_id)
            out = _save_screenshot(db, user, data_bytes or b"",
                                   meta.get("ocr_text") or "",
                                   meta.get("source_url"), target,
                                   stage_cb=progress,
                                   cancel_check=cancelled,
                                   progress_cb=photo_cb)
        else:
            raise ValueError(f"Unknown input method {method!r}")
    except InterruptedError:
        # Cancel mid-save: remove a half-saved NEW property; a merge
        # target is the user's existing property and is never deleted.
        db.rollback()
        if not merge_id:
            for prop in db.scalars(select(models.Property).where(
                    models.Property.org_id == user.org_id)).all():
                if prop.id not in pre_ids:
                    shutil.rmtree(
                        org_dir(user.org_id) / "images" / prop.id,
                        ignore_errors=True)
                    db.delete(prop)
            db.commit()
        raise
    finally:
        _discard_job_input(job)
    prop = out.get("property") or {}
    job.property_id = prop.get("id")
    job.result = out
    audit(db, user, "extract_input_done", method)
def _run_job(db, job):
    user = db.get(models.User, job.user_id) if job.user_id else None
    if not user:
        # fall back to any user in org (e.g. after restore)
        user = db.scalar(select(models.User).where(models.User.org_id == job.org_id))
    if not user:
        job.status = "failed"; job.error = "No user found for this job."; db.commit(); return
    def progress(pct, msg):
        db.refresh(job)
        if job.cancel_requested: raise InterruptedError("Cancelled by user.")
        job.progress = pct; job.message = msg; db.commit()
    try:
        if job.kind == "extract":
            result = extraction.extract_from_url(job.payload["url"], progress)
            progress(93, "Saving property and photos…")

            def _cancelled():
                db.refresh(job)
                return bool(job.cancel_requested)

            _pre_ids = {r.id for r in db.scalars(select(models.Property).where(
                models.Property.org_id == user.org_id,
                models.Property.source_url == job.payload["url"])).all()}
            _target_id = (job.payload or {}).get(
                "merge_into_property_id")
            _target = _merge_target(db, user, _target_id) \
                if _target_id else None
            try:
                prop = save_extracted(
                    db, user, result, job.payload["url"],
                    method="url", cancel_check=_cancelled,
                    merge_into=_target,
                    progress_cb=_photo_progress(progress, 93, 6))
            except InterruptedError:
                # Cancel during photo download: a newly created
                # property row was already committed — remove the
                # partial property so a cancelled job leaves nothing
                # half-saved. A merge target is the user's existing
                # property and is NEVER deleted; merged fields stay
                # (they only added, never erased).
                db.rollback()
                if _target is not None:
                    raise
                for _p in db.scalars(select(models.Property).where(
                        models.Property.org_id == user.org_id,
                        models.Property.source_url == job.payload["url"])).all():
                    if _p.id not in _pre_ids:
                        shutil.rmtree(org_dir(user.org_id) / "images" / _p.id,
                                      ignore_errors=True)
                        db.delete(_p)
                db.commit()
                raise
            job.property_id = prop.id
            _payload = property_json(db, prop)
            job.result = {"property_id": prop.id,
                          "extraction": _payload["extraction"],
                          "merge_report": _payload.get("merge_report")}
            audit(db, user, "extract_done", job.payload["url"])
        elif job.kind == "extract_input":
            def _cancelled_input():
                db.refresh(job)
                return bool(job.cancel_requested)
            _run_input_job(db, user, job, progress, _cancelled_input)
        elif job.kind == "preview":
            b = org_get_brochure(db, job.brochure_id, user)
            out = _preview_sync(db, user, b, stage_cb=progress)
            progress(95, "Preview ready…")
            job.result = out
            audit(db, user, "preview", f"brochure={b.id}")
        elif job.kind == "clean":
            wms = wm_settings(db, user.org_id)
            try:
                threshold = float(wms.get("confidence_threshold", wm.CONFIDENCE_THRESHOLD))
            except Exception:
                threshold = wm.CONFIDENCE_THRESHOLD
            wm.run_clean_job(db, job,
                             progress=lambda pct, msg: progress(int(pct * 100), msg),
                             threshold=threshold)
            db.refresh(job)
            if job.cancel_requested and job.status == "failed":
                # Cancelled while failing: honest status is cancelled.
                job.status = "cancelled"; job.message = "Cancelled"
                _reset_clean_after_cancel(db, job)
            elif job.cancel_requested and job.status == "done":
                # Cancel landed after the result committed: keep the
                # honest done result, but never leave the photo in
                # pending/cleaning.
                wm.reset_after_cancel(db, job)
            audit(db, user, "image_clean",
                  f"image={(job.payload or {}).get('image_id')} status={job.status}")
            db.commit()
            return
        elif job.kind == "ai_setup":
            wm.run_ai_setup_job(db, job,
                                progress=lambda pct, msg: progress(int(pct * 100), msg))
            db.refresh(job)
            if job.cancel_requested and job.status in ("done", "failed"):
                # The downloader reports a cancel as "failed"; the user
                # asked to stop, so the honest status is cancelled.
                job.status = "cancelled"; job.message = "Cancelled"
                job.error = None
            audit(db, user, "watermark_ai_setup_done", job.status)
            db.commit()
            return
        elif job.kind == "render":
            progress(20, "Building brochure…")
            b = org_get_brochure(db, job.brochure_id, user)
            # A conflict may have appeared after the job was queued:
            # never render a PDF from unresolved conflicting details.
            _prop = db.get(models.Property, b.property_id)
            if _prop is not None and _blocking_conflicts(_prop):
                _fields = ", ".join(sorted({
                    str(c.get("field") or "value")
                    for c in _blocking_conflicts(_prop)}))
                job.status = "failed"
                job.error = (f"Some details still conflict ({_fields}) — "
                             "open Check details and pick the correct "
                             "value before making the brochure or PDF.")
                job.fix = ("Open Check details, pick the correct value "
                           "for each highlighted field, then try again.")
                job.message = "Blocked by conflicting details"
                db.commit()
                return
            html_text, rhash = _brochure_html_and_hash(db, user, b)
            progress(50, "Rendering pages…")
            fmt = job.payload.get("format", "pdf")
            out_dir = org_dir(user.org_id) / "brochures" / b.id
            files = brochure_mod.render(html_text, out_dir, f"brochure-{fmt}", b.layout, fmt)
            rendered = dict(b.rendered or {}); rendered[fmt] = [rel(f) for f in files]
            hashes = _render_hashes(b)
            preview_hash = hashes.get("preview")
            hashes[fmt] = rhash; rendered["_hashes"] = hashes
            b.rendered = rendered
            def _render_cancelled():
                with SessionLocal() as _s2:
                    _j = _s2.get(models.Job, job.id)
                    return bool(_j and _j.cancel_requested)
            def _render_prog(pct, msg):
                if _render_cancelled():
                    raise InterruptedError("Cancelled by user.")
                progress(50 + int(pct) // 2, msg)
            files = brochure_mod.render(html_text, out_dir, f"brochure-{fmt}", b.layout, fmt,
                                        progress=_render_prog, cancel_check=_render_cancelled)
            rendered = dict(b.rendered or {}); rendered[fmt] = [rel(f) for f in files]; b.rendered = rendered
            add_revision(db, b, f"rendered {fmt}")
            job.result = {"format": fmt, "download_url": f"/api/brochures/{b.id}/download?format={fmt}",
                          "render_hash": rhash, "preview_render_hash": preview_hash,
                          "changed_since_preview": bool(preview_hash and preview_hash != rhash)}
            audit(db, user, "render", f"brochure={b.id} format={fmt}")
        # Commit before refresh: refresh would discard the uncommitted
        # property_id/result set above (URL jobs finished "done" with
        # no property for the UI to open).
        db.commit()
        db.refresh(job)
        if job.cancel_requested:
            job.status = "cancelled"; job.message = "Cancelled"; db.commit(); return
        job.status = "done"; job.progress = 100; job.message = "Done"; db.commit()
    except extraction.BlockedError as e:
        job.status = "blocked"; job.error = str(e); job.fix = e.fix; job.message = "Blocked"
        job.result = {"extraction": extraction.error_metadata(
            (job.payload or {}).get("url", ""), "url", status="access_restricted",
            error_code=e.code, error_message=str(e),
            block_type=getattr(e, "block_type", None))}
        db.commit()
    except extraction.FetchError as e:
        job.status = "failed"; job.error = str(e); job.fix = e.fix; job.message = "Failed"
        job.result = {"extraction": extraction.error_metadata(
            (job.payload or {}).get("url", ""), "url", status=e.status,
            error_code=e.code, error_message=str(e))}
        db.commit()
    except extraction.SSRFError as e:
        job.status = "failed"; job.error = str(e)
        job.fix = "Paste a public listing link, or use Paste/Upload instead."
        job.result = {"extraction": extraction.error_metadata(
            (job.payload or {}).get("url", ""), "url", status="invalid_url",
            error_code="invalid_url", error_message=str(e))}
        db.commit()
    except ApiError as e:
        db.rollback()
        job.status = "failed"; job.error = e.detail; job.fix = e.fix
        job.message = "Failed"
        if e.extraction is not None:
            job.result = {"extraction": e.extraction}
        db.commit()
    except InterruptedError:
        db.rollback()
        _reset_clean_after_cancel(db, job)
        job.status = "cancelled"; job.message = "Cancelled"; db.commit()
        if job.kind == "clean":
            try: wm.reset_after_cancel(db, job)
            except Exception: pass
    except Exception as e:
        job.status = "failed"; job.error = "The job failed on the server."
        job.fix = "Try again; if it keeps failing, use Paste/Upload or check the server log."
        if job.kind == "extract_input":
            _discard_job_input(job)
        if job.kind == "extract":
            import logging
            logging.getLogger("app").exception("Extract job failed")
            job.result = {"extraction": extraction.error_metadata(
                (job.payload or {}).get("url", ""), "url", status="failed",
                error_code="failed",
                error_message="The job failed on the server.")}
        db.commit()

def _runner_loop(lane="interactive"):
    kinds = JOB_LANES[lane]
    while True:
        try:
            if _jobs_paused.is_set():
                time.sleep(0.2)
                continue
            db = SessionLocal()
            try:
                queued = db.scalars(select(models.Job).where(
                    models.Job.status == "queued",
                    models.Job.kind.in_(kinds))).all()
                queued.sort(key=lambda j: (
                    JOB_PRIORITY.get(j.kind, 5), j.created_at, j.id))
                job = queued[0] if queued else None
                if job:
                    job.status = "running"
                    job.progress = max(job.progress, 1)
                    db.commit()
                    _run_job(db, job)
                else:
                    time.sleep(0.7)
            finally:
                db.close()
        except Exception:
            time.sleep(2)

def startup():
    global _runner_started
    init_db()
    db = SessionLocal()
    try:
        # Resumable: requeue jobs interrupted by a restart
        for job in db.scalars(select(models.Job).where(models.Job.status == "running")).all():
            job.status = "queued"; job.message = "Re-queued after restart"
        db.commit()
        # Retention: delete rendered outputs older than each org's setting.
        try:
            cutoff_by_org = {}
            for st in db.scalars(select(models.Settings)).all():
                days = int((st.data or {}).get("retention_days") or 0)
                if days > 0:
                    cutoff_by_org[st.org_id] = datetime.now(timezone.utc) - timedelta(days=days)
            if cutoff_by_org:
                for b in db.scalars(select(models.Brochure)).all():
                    cut = cutoff_by_org.get(b.org_id)
                    if cut and b.updated_at and _aware(b.updated_at) < cut and b.rendered:
                        _clear_rendered_files(b)
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()
    if not _runner_started and os.environ.get("BROCHURE_DISABLE_JOBS") != "1":
        _runner_started = True
        for _lane in ("interactive", "heavy"):
            threading.Thread(target=_runner_loop, args=(_lane,),
                             daemon=True,
                             name=f"job-runner-{_lane}").start()
    # Pay Chromium cold-start at app start, not on the first PDF.
    # Best-effort background thread; never blocks or breaks startup.
    if os.environ.get("BROCHURE_DISABLE_WARMUP") != "1":
        try:
            from .browser import warm_up_chromium
            warm_up_chromium()
        except Exception:
            pass

from contextlib import asynccontextmanager as _acm
@_acm
async def _lifespan(_app):
    startup()
    yield
app.router.lifespan_context = _lifespan

from fastapi.staticfiles import StaticFiles as _StaticFiles


class SpaStaticFiles(_StaticFiles):
    """Serve built assets, but fall back to index.html for client-side
    routes (/login, /create, …) so refresh/deep links work. API paths
    keep their real 404s."""

    async def get_response(self, path, scope):
        from starlette.exceptions import HTTPException as _StarletteHTTPException
        try:
            return await super().get_response(path, scope)
        except _StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith("api/") \
                    and scope.get("method") in ("GET", "HEAD"):
                return await super().get_response("index.html", scope)
            raise


if config.FRONTEND_DIST and Path(config.FRONTEND_DIST).exists():
    app.mount("/", SpaStaticFiles(directory=config.FRONTEND_DIST, html=True), name="frontend")
