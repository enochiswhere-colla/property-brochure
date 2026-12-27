"""Merging property data from several sources into one honest record.

Sources: a listing link (``url``), a one-click/extension capture
(``capture``), screenshots read by OCR (``screenshot``), pasted/uploaded
pages (``paste``/``upload``), the in-app visible browser
(``in_app_browser``, see docs/SOURCE-MERGE-AND-EXTRACT-PAGE.md) and
manual typing (``manual``).

Shared format (the contract every source is normalized into, and the
shape Agent B / the brochure side consumes):

    field = {"value", "unit", "source", "source_ref", "method",
             "confidence" (0..1), "verified_by_user", "original_text",
             "conflicts": [alternative field records that disagree]}
    bundle = {"method", "methods", "source_url", "captured_at",
              "fields": {name: field}, "features"/"amenities"/"nearby":
              [field], "extra_specs", "warnings", "conflicts":
              [{field, values, blocking, message}] (existing PDF-gate
              shape), "images": [image record], "previous_branding"}
    image = {"id", "file_path", "original_path", "thumb_path",
             "source", "source_url", "source_site", "type"
             (photo|floor_plan|map|logo|unknown), "room_label"
             (front|lounge|bedroom|kitchen|bathroom|floor_plan|other,
             separate from "type": what the photo shows, not what kind
             of file it is), "room_label_confidence",
             "room_label_user_set", "order", "is_main",
             "included", "caption", "width", "height", "bytes",
             "content_hash", "phash", "rights_status",
             "rights_confirmed_at", "rights_confirmed_by"}

``value/unit/source/source_ref/confidence/verified_by_user/
original_text`` are exactly the keys ``utils.field`` already produces
and the property PATCH endpoint already stores, so a merged bundle can
be saved into the existing Property JSON columns unchanged; ``method``
and per-field ``conflicts`` are additive.

Merge rules (the point of this module):

* An existing non-empty value is NEVER erased by a merge. An incoming
  empty value is ignored; an incoming differing value is preserved as
  a conflict alternative with its own provenance, and the field is
  listed in the top-level ``conflicts`` (blocking for the numeric
  fields the brochure must not guess: price, rooms, area, listing id).
* The one exception is the user themselves: an incoming
  verified/manual value replaces an *unverified* primary (the replaced
  value is still preserved as an alternative). A verified primary is
  never replaced by anything; a second differing verified value
  becomes a conflict for the user to pick in Check details.
* ``area_value``+``area_unit`` (and latitude+longitude) merge as one
  atomic pair, compared unit-aware: 5 marla vs 1,361 sq ft is the same
  area, not a conflict, and a differing incoming pair never leaves a
  value from one source with a unit from another.
* Lists (features/amenities/nearby) union by normalized value, keeping
  the first provenance seen. Warnings/extra_specs/branding union too.
* Images dedupe by content hash, then source URL, then file path.
  Existing images keep their file/source/type/order/rights exactly;
  new images append after the existing order in their incoming order.
  A duplicate may only *complete* a missing file path or *upgrade*
  rights (unknown -> permission/own); rights are never downgraded and
  a confirmed rights record is never touched.
* Pre-existing (legacy) top-level conflicts survive a merge unless a
  verified incoming value for that field resolves them.

This module is pure (no DB, no network, no extraction imports) so any
track can call it: ``normalize_bundle`` each source, ``merge_many``,
then ``to_property_update`` for the Property columns and
``merge_images``/the bundle ``images`` for the photo side.
"""
import copy
import ipaddress
import re
from urllib.parse import urlparse

# Canonical import methods; aliases match the names already used by
# extraction metadata / save_extracted in main.py.
METHOD_ALIASES = {
    "url": "url", "link": "url", "direct": "url",
    "capture": "capture", "bookmarklet_capture": "capture",
    "extension_capture": "capture", "one_click_capture": "capture",
    "screenshot": "screenshot", "screenshot_ocr": "screenshot",
    "screenshots": "screenshot",
    "manual": "manual",
    "paste": "paste", "paste_text": "paste", "paste_html": "paste",
    "pasted_text": "paste", "pasted_html": "paste",
    "upload": "upload", "upload_html": "upload", "mhtml": "upload",
    "in_app_browser": "in_app_browser", "visible_browser": "in_app_browser",
}

# Numeric fields where two sources disagreeing must stop the brochure
# until the user picks (mirrors parser.detect_conflicts) plus
# listing_id: a different listing id means the merge may be mixing two
# different properties, which must never pass silently.
BLOCKING_FIELDS = {
    "price_amount", "bedrooms", "bathrooms", "kitchens", "floors",
    "parking", "lounges", "drawing_rooms", "servant_rooms",
    "area_value", "covered_area", "listing_id",
}
# Differing descriptions are usually a longer/shorter version of the
# same text: keep as an alternative, do not flag a conflict.
NO_CONFLICT_FIELDS = {"description_original", "description_clean"}

# Atomic groups: (value field, companion fields). Companions only move
# together with their value — a currency/unit/longitude from a source
# whose amount/area/latitude conflicts must never label the kept one.
ATOMIC_GROUPS = [("area_value", ("area_unit",)),
                 ("covered_area", ("covered_area_unit",)),
                 ("latitude", ("longitude",)),
                 ("price_amount", ("price_currency", "price_period",
                                   "price_per_unit"))]

# 1 marla = 272.25 sq ft (standard PK), 1 kanal = 20 marla — same table
# as utils.AREA_TO_SQFT, duplicated so this module stays import-free.
AREA_TO_SQFT = {"sqft": 1.0, "sqyd": 9.0, "sqm": 10.7639,
                "marla": 272.25, "kanal": 5445.0, "acre": 43560.0}

RIGHTS_RANK = {"unknown": 0, "partner": 1, "permission": 1,
               "licensed": 1, "own": 2}
IMAGE_TYPES = {"photo", "floor_plan", "map", "logo", "unknown"}
# Room label is separate from image type (Agent B arranging): a
# "photo" can show a bedroom; a "floor_plan" type is labelled
# floor_plan. Same enum as backend/app/photos.ROOM_LABELS / models.
ROOM_LABELS = {"front", "lounge", "bedroom", "kitchen", "bathroom",
               "dining", "study", "terrace", "garden", "parking",
               "floor_plan", "other"}


def normalize_method(method):
    return METHOD_ALIASES.get(str(method or "").strip().lower(),
                              str(method or "unknown").strip().lower()
                              or "unknown")


def is_empty(value):
    """Empty means 'no value stated'. 0 and False are real values."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _clamp_confidence(raw, default):
    try:
        return round(min(1.0, max(0.0, float(raw))), 2)
    except (TypeError, ValueError):
        return default


def normalize_field(name, raw, method="unknown", source_ref=""):
    """One raw value (bare or an existing field dict) -> shared format,
    or None when it states no value."""
    method = normalize_method(method)
    if isinstance(raw, dict) and "value" in raw:
        value = raw.get("value")
        if is_empty(value):
            return None
        source = str(raw.get("source") or method)
        verified = bool(raw.get("verified_by_user"))
        return {
            "value": value.strip() if isinstance(value, str) else value,
            "unit": raw.get("unit"),
            "source": source,
            "source_ref": str(raw.get("source_ref") or source_ref or ""),
            "method": normalize_method(raw.get("method") or method),
            "confidence": _clamp_confidence(
                raw.get("confidence"), 1.0 if verified else 0.5),
            "verified_by_user": verified,
            "original_text": str(raw.get("original_text")
                                 or ("" if value is None else value)),
            "conflicts": [c for c in (raw.get("conflicts") or [])
                          if isinstance(c, dict) and not is_empty(c.get("value"))],
        }
    if is_empty(raw):
        return None
    manual = method == "manual"
    return {
        "value": raw.strip() if isinstance(raw, str) else raw,
        "unit": None,
        "source": method,
        "source_ref": str(source_ref or ""),
        "method": method,
        "confidence": 1.0 if manual else 0.5,
        "verified_by_user": manual,
        "original_text": str(raw),
        "conflicts": [],
    }


def _norm_text(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _as_number(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def values_equal(name, a, b):
    """Do two stated values for one field agree? Numeric fields compare
    numerically (price/area within 1%, room counts exactly); text
    compares case/punctuation-insensitively."""
    if is_empty(a) or is_empty(b):
        return is_empty(a) and is_empty(b)
    na, nb = _as_number(a), _as_number(b)
    if na is not None and nb is not None and (
            name in BLOCKING_FIELDS or name in ("latitude", "longitude",
                                                "construction_year")):
        if name in ("price_amount", "area_value", "covered_area"):
            return max(na, nb) > 0 and abs(na - nb) / max(na, nb) <= 0.01
        return na == nb
    return _norm_text(a) == _norm_text(b)


def _area_sqft(value, unit):
    num = _as_number(value)
    factor = AREA_TO_SQFT.get(str(unit or "").strip().lower())
    if num is None or factor is None:
        return None
    return num * factor


# ---------- images ----------

def normalize_image(raw, method="unknown", order=0, source_site=""):
    """One image (URL string, extraction dict, or PropertyImage JSON)
    -> shared image record. Nothing is invented: a URL-only image has
    no file yet and rights 'unknown' until the user confirms them."""
    method = normalize_method(method)
    if isinstance(raw, str):
        raw = {"source_url": raw}
    raw = raw if isinstance(raw, dict) else {}
    source_url = raw.get("source_url") or raw.get("url") \
        if not str(raw.get("url") or "").startswith("/api/") else raw.get("source_url")
    caption = str(raw.get("caption") or "")
    img_type = str(raw.get("type") or "").strip().lower()
    if img_type not in IMAGE_TYPES:
        img_type = "floor_plan" if caption.strip().lower() == "floor plan" \
            else "photo"
    room_label = str(raw.get("room_label") or "").strip().lower() \
        .replace(" ", "_").replace("-", "_")
    if room_label not in ROOM_LABELS:
        room_label = "floor_plan" if img_type == "floor_plan" else "other"
    rights = str(raw.get("rights_status") or "unknown").strip().lower()
    if rights not in RIGHTS_RANK:
        rights = "unknown"
    # source_site is the listing site the photo came from, not the CDN
    # host serving the file (same meaning as PropertyImage.source_site).
    source_site = str(raw.get("source_site") or source_site or "")
    if not source_site and source_url:
        source_site = (urlparse(str(source_url)).hostname or "").lower()
    return {
        "id": raw.get("id"),
        "file_path": raw.get("file_path"),
        "original_path": raw.get("original_path"),
        "thumb_path": raw.get("thumb_path"),
        "source": str(raw.get("source") or method),
        "source_url": source_url,
        "source_site": source_site,
        "type": img_type,
        "room_label": room_label,
        "room_label_confidence": _clamp_confidence(
            raw.get("room_label_confidence"), 0.0),
        "room_label_user_set": bool(raw.get("room_label_user_set")),
        "order": int(raw.get("order", raw.get("sort_order", order)) or 0),
        "is_main": bool(raw.get("is_main")),
        "included": raw.get("included", True) is not False,
        "caption": caption,
        "width": int(raw.get("width") or 0),
        "height": int(raw.get("height") or 0),
        "bytes": int(raw.get("bytes") or 0),
        "content_hash": str(raw.get("content_hash") or ""),
        "phash": str(raw.get("phash") or ""),
        "rights_status": rights,
        "rights_confirmed_at": raw.get("rights_confirmed_at"),
        "rights_confirmed_by": raw.get("rights_confirmed_by"),
    }


def _image_keys(img):
    keys = []
    if img.get("content_hash"):
        keys.append(("hash", img["content_hash"]))
    if img.get("source_url"):
        keys.append(("url", str(img["source_url"]).strip().rstrip("/").lower()))
    if img.get("file_path"):
        keys.append(("file", str(img["file_path"])))
    if img.get("id"):
        keys.append(("id", str(img["id"])))
    return keys


def merge_images(existing, incoming):
    """Append genuinely new images; never disturb existing ones.

    Returns (images, {"added_images", "duplicate_images"}). Existing
    order/file/source/type/rights/main are preserved exactly; a
    duplicate may only fill a missing file path or upgrade unconfirmed
    rights. New images keep their incoming relative order, renumbered
    after the existing maximum order."""
    merged = [copy.deepcopy(i) for i in (existing or [])]
    by_key = {}
    for img in merged:
        for key in _image_keys(img):
            by_key.setdefault(key, img)
    added = duplicates = 0
    next_order = max((i.get("order") or 0 for i in merged), default=-1) + 1
    have_main = any(i.get("is_main") for i in merged)
    for raw in sorted(incoming or [], key=lambda i: i.get("order") or 0):
        img = copy.deepcopy(raw)
        match = next((by_key[k] for k in _image_keys(img) if k in by_key),
                     None)
        if match is not None:
            duplicates += 1
            for key in ("file_path", "original_path", "thumb_path",
                        "content_hash", "phash", "source_url"):
                if not match.get(key) and img.get(key):
                    match[key] = img[key]
            # Room label: a specific/user-set incoming label completes
            # an unlabelled existing copy; a user-set label is never
            # overwritten by a classifier guess.
            if not match.get("room_label_user_set") and (
                    img.get("room_label_user_set")
                    or (match.get("room_label") in (None, "", "other")
                        and img.get("room_label") not in (None, "", "other"))):
                match["room_label"] = img.get("room_label") or "other"
                match["room_label_confidence"] = \
                    img.get("room_label_confidence") or 0.0
                match["room_label_user_set"] = bool(
                    img.get("room_label_user_set"))
            if not match.get("rights_confirmed_at") and \
                    RIGHTS_RANK.get(img.get("rights_status"), 0) > \
                    RIGHTS_RANK.get(match.get("rights_status"), 0):
                match["rights_status"] = img["rights_status"]
                match["rights_confirmed_at"] = img.get("rights_confirmed_at")
                match["rights_confirmed_by"] = img.get("rights_confirmed_by")
            continue
        img["order"] = next_order
        next_order += 1
        if have_main:
            img["is_main"] = False
        elif img.get("is_main"):
            have_main = True
        merged.append(img)
        for key in _image_keys(img):
            by_key.setdefault(key, img)
        added += 1
    if merged and not any(i.get("is_main") for i in merged):
        merged[0]["is_main"] = True
    return merged, {"added_images": added, "duplicate_images": duplicates}


# ---------- bundles ----------

def _normalize_list(items, method, source_ref):
    out, seen = [], set()
    for item in items or []:
        f = normalize_field("feature", item, method, source_ref)
        if f is None:
            continue
        key = _norm_text(f["value"])
        if key and key not in seen:
            seen.add(key)
            out.append(f)
    return out


def normalize_bundle(raw, method="unknown", source_url=""):
    """Any source's result -> shared bundle.

    Accepts an extraction result dict (fields + image URL lists +
    floor_plan_images), a property_json dict (fields + image records),
    a manual dict of bare values, or an already-normalized bundle."""
    raw = raw if isinstance(raw, dict) else {}
    method = normalize_method(method if method != "unknown"
                              else raw.get("method") or "unknown")
    source_url = source_url or raw.get("source_url") or ""
    fields = {}
    for name, value in (raw.get("fields") or {}).items():
        f = normalize_field(name, value, method, source_url)
        if f is not None:
            fields[name] = f
    images = []
    order = 0
    listing_site = (urlparse(source_url).hostname or "").lower() \
        if source_url else ""
    for img in raw.get("images") or []:
        images.append(normalize_image(img, method, order,
                                      source_site=listing_site))
        order += 1
    known_urls = {i["source_url"] for i in images if i["source_url"]}
    for url in raw.get("floor_plan_images") or []:
        if url in known_urls:
            continue
        images.append(normalize_image(
            {"source_url": url, "type": "floor_plan"}, method, order,
            source_site=listing_site))
        order += 1
    return {
        "method": method,
        "methods": [method],
        "source_url": source_url or None,
        "captured_at": raw.get("captured_at"),
        "fields": fields,
        "features": _normalize_list(raw.get("features"), method, source_url),
        "amenities": _normalize_list(raw.get("amenities"), method, source_url),
        "nearby": _normalize_list(raw.get("nearby"), method, source_url),
        "extra_specs": [copy.deepcopy(s) for s in raw.get("extra_specs") or []
                        if isinstance(s, dict)],
        "warnings": list(dict.fromkeys(
            str(w) for w in raw.get("warnings") or [] if w)),
        "conflicts": [copy.deepcopy(c) for c in raw.get("conflicts") or []
                      if isinstance(c, dict) and c.get("field")],
        "images": images,
        "previous_branding": copy.deepcopy(raw.get("previous_branding") or {}),
    }


def _alternative(f):
    return {k: copy.deepcopy(f.get(k)) for k in
            ("value", "unit", "source", "source_ref", "method",
             "confidence", "verified_by_user", "original_text")}


def _add_alternative(field_rec, alt):
    for existing in field_rec["conflicts"]:
        if values_equal("", existing.get("value"), alt.get("value")) and \
                existing.get("source") == alt.get("source"):
            return
    field_rec["conflicts"].append(_alternative(alt))


def _top_conflicts(fields, legacy, resolved):
    """Top-level conflicts in the existing {field, values, blocking,
    message} shape, derived from per-field alternatives plus any
    legacy conflict this merge did not resolve."""
    out, by_field = [], {}

    def put(name, values, blocking):
        entry = by_field.get(name)
        if entry is None:
            entry = {"field": name, "values": [], "blocking": blocking,
                     "message": ""}
            by_field[name] = entry
            out.append(entry)
        entry["blocking"] = entry["blocking"] or blocking
        for v in values:
            if str(v) not in entry["values"]:
                entry["values"].append(str(v))

    for name, f in fields.items():
        alts = [c for c in f.get("conflicts") or []
                if not values_equal(name, c.get("value"), f.get("value"))]
        if alts and name not in NO_CONFLICT_FIELDS:
            put(name, [f["value"]] + [c["value"] for c in alts],
                name in BLOCKING_FIELDS)
    for c in legacy or []:
        name = c.get("field")
        if name in resolved:
            continue
        # A legacy conflict whose values now all agree with the
        # primary (or whose field is gone) no longer blocks anything.
        current = (fields.get(name) or {}).get("value")
        vals = [v for v in c.get("values") or []]
        if current is not None and vals and all(
                values_equal(name, v, current) for v in vals):
            continue
        put(name, vals, bool(c.get("blocking")))
    for entry in out:
        entry["message"] = (
            f"Conflicting {entry['field'].replace('_', ' ')} values found: "
            f"{', '.join(entry['values'])}. Please verify the correct one.")
    return out


def merge_bundles(existing, incoming):
    """Merge one incoming bundle into an existing bundle.

    Both inputs are normalized bundles (see normalize_bundle); neither
    is mutated. The result carries a ``merge_report``."""
    existing = copy.deepcopy(existing)
    incoming = copy.deepcopy(incoming)
    fields = existing["fields"]
    report = {"added_fields": [], "kept_fields": [], "conflict_fields": [],
              "added_list_items": 0, "warnings": []}
    resolved = set()

    # Atomic groups first, so a companion (unit/currency/longitude)
    # never merges separately from the value it belongs to.
    paired = set()
    for value_name, companions in ATOMIC_GROUPS:
        inc_val = incoming["fields"].get(value_name)
        if inc_val is None:
            continue
        paired.update((value_name,) + companions)
        cur_val = fields.get(value_name)
        inc_comps = {c: incoming["fields"][c] for c in companions
                     if c in incoming["fields"]}

        def take_companions(only_missing=False):
            for comp_name, comp in inc_comps.items():
                if only_missing and comp_name in fields and \
                        not values_equal(comp_name,
                                         fields[comp_name]["value"],
                                         comp["value"]):
                    _add_alternative(fields[comp_name], comp)
                    continue
                fields[comp_name] = comp

        if cur_val is None:
            fields[value_name] = inc_val
            take_companions()
            report["added_fields"].append(value_name)
            continue
        if value_name in ("area_value", "covered_area"):
            unit_name = companions[0]
            cur_sqft = _area_sqft(cur_val["value"],
                                  (fields.get(unit_name) or {}).get("value"))
            inc_sqft = _area_sqft(
                inc_val["value"],
                (inc_comps.get(unit_name) or {}).get("value"))
            agree = cur_sqft is not None and inc_sqft is not None and \
                max(cur_sqft, inc_sqft) > 0 and \
                abs(cur_sqft - inc_sqft) / max(cur_sqft, inc_sqft) <= 0.01
            if not agree and (cur_sqft is None or inc_sqft is None):
                agree = values_equal(value_name, cur_val["value"],
                                     inc_val["value"])
        else:  # price/latitude: the value itself must agree
            agree = values_equal(value_name, cur_val["value"],
                                 inc_val["value"])
        if agree:
            # Same value: companions may fill gaps, never overwrite a
            # differing existing companion (that becomes a conflict).
            # Area units are the exception: 5 marla agreeing with
            # 1,361 sq ft must not flag marla-vs-sqft as a conflict.
            if value_name in ("area_value", "covered_area"):
                unit_name = companions[0]
                if unit_name not in fields and unit_name in inc_comps:
                    fields[unit_name] = inc_comps[unit_name]
            else:
                take_companions(only_missing=True)
            if inc_val.get("verified_by_user") and \
                    not cur_val.get("verified_by_user"):
                cur_val["verified_by_user"] = True
                resolved.add(value_name)
            report["kept_fields"].append(value_name)
            continue
        if inc_val.get("verified_by_user") and \
                not cur_val.get("verified_by_user"):
            _add_alternative(inc_val, cur_val)
            fields[value_name] = inc_val
            take_companions()
            resolved.add(value_name)
            report["kept_fields"].append(value_name)
            continue
        _add_alternative(cur_val, inc_val)
        report["conflict_fields"].append(value_name)

    for name, inc in incoming["fields"].items():
        if name in paired:
            continue
        cur = fields.get(name)
        if cur is None:
            fields[name] = inc
            report["added_fields"].append(name)
            continue
        if values_equal(name, cur["value"], inc["value"]):
            # Same fact from another source: keep the primary, and a
            # verified confirmation upgrades trust in place.
            if inc.get("verified_by_user") and not cur.get("verified_by_user"):
                cur["verified_by_user"] = True
                cur["confidence"] = max(cur["confidence"], inc["confidence"])
                resolved.add(name)
            report["kept_fields"].append(name)
            continue
        if inc.get("verified_by_user") and not cur.get("verified_by_user"):
            _add_alternative(inc, cur)
            fields[name] = inc
            resolved.add(name)
            report["kept_fields"].append(name)
            continue
        _add_alternative(cur, inc)
        if name not in NO_CONFLICT_FIELDS:
            report["conflict_fields"].append(name)
        if name == "listing_id":
            report["warnings"].append(
                "The new source has a different listing ID — it may be "
                "a different listing. Check before using the merged "
                "details.")

    for key in ("features", "amenities", "nearby"):
        seen = {_norm_text(f["value"]) for f in existing[key]}
        for f in incoming[key]:
            if _norm_text(f["value"]) not in seen:
                seen.add(_norm_text(f["value"]))
                existing[key].append(f)
                report["added_list_items"] += 1

    seen_specs = {(s.get("label"), s.get("value"))
                  for s in existing["extra_specs"]}
    for s in incoming["extra_specs"]:
        if (s.get("label"), s.get("value")) not in seen_specs:
            seen_specs.add((s.get("label"), s.get("value")))
            existing["extra_specs"].append(s)
    existing["warnings"] = list(dict.fromkeys(
        existing["warnings"] + incoming["warnings"]))
    for key, vals in (incoming["previous_branding"] or {}).items():
        bucket = existing["previous_branding"].setdefault(key, [])
        for v in vals or []:
            if v not in bucket:
                bucket.append(v)

    images, image_report = merge_images(existing["images"],
                                        incoming["images"])
    existing["images"] = images
    report.update(image_report)
    report["conflict_fields"] = sorted(set(report["conflict_fields"]))

    legacy = existing["conflicts"] + [
        c for c in incoming["conflicts"]
        if c not in existing["conflicts"]]
    existing["conflicts"] = _top_conflicts(fields, legacy, resolved)
    if not existing.get("source_url"):
        existing["source_url"] = incoming.get("source_url")
    for m in incoming.get("methods") or [incoming["method"]]:
        if m not in existing["methods"]:
            existing["methods"].append(m)
    existing["merge_report"] = report
    return existing


def merge_many(bundles):
    """Merge bundles in order (e.g. link, capture, screenshot, manual).
    Earlier non-empty values are the primaries later sources fill
    around; manual/verified values still win over unverified ones."""
    bundles = [b for b in bundles if b]
    if not bundles:
        return normalize_bundle({}, method="manual")
    out = copy.deepcopy(bundles[0])
    out.setdefault("methods", [out["method"]])
    for bundle in bundles[1:]:
        out = merge_bundles(out, bundle)
    return out


def to_property_update(bundle):
    """Bundle -> values for the existing Property JSON columns.
    Images are deliberately excluded: saving photo files/rights is the
    image track's job; it consumes ``bundle["images"]`` records."""
    return {
        "fields": bundle["fields"],
        "features": bundle["features"],
        "amenities": bundle["amenities"],
        "nearby": bundle["nearby"],
        "extra_specs": bundle["extra_specs"],
        "warnings": bundle["warnings"],
        "conflicts": bundle["conflicts"],
        "previous_branding": bundle["previous_branding"],
        "source_url": bundle.get("source_url"),
    }


# ---------- in-app visible browser interface ----------
# The window itself is a Tauri shell feature (design doc); these pure
# helpers are the backend side of its contract and are testable here.

def validate_extract_url(url):
    """A page the user may open in the in-app browser and extract.

    Only public http/https pages: never file:, never loopback/private
    (the extract window must not become a way to read the app's own
    loopback API or the home network), never credentials-in-URL.
    Raises ValueError with a plain-words reason."""
    u = (url or "").strip()
    if not u:
        raise ValueError("The link is empty.")
    if len(u) > 2048 or re.search(r"\s", u):
        raise ValueError("That link is not valid.")
    p = urlparse(u)
    if p.scheme not in ("http", "https"):
        raise ValueError("Only http/https pages can be opened here.")
    if p.username or p.password:
        raise ValueError("Links with a username/password inside them "
                         "are not accepted.")
    host = (p.hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".local",
                                                         ".internal")):
        raise ValueError("Local/private addresses cannot be opened here.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
        if "." not in host or all(
                re.fullmatch(r"0x[0-9a-f]+|\d+", lab)
                for lab in host.split(".")):
            raise ValueError("Local/private addresses cannot be "
                             "opened here.")
    if ip is not None and (ip.is_private or ip.is_loopback
                           or ip.is_link_local or ip.is_multicast
                           or ip.is_reserved or ip.is_unspecified):
        raise ValueError("Local/private addresses cannot be opened here.")
    return u


def bundle_from_capture_payload(payload, method="in_app_browser"):
    """Capture payload (same shape the bookmarklet/extension sends:
    source_url/title/html/text/image_urls/captured_at) -> bundle with
    the title and photo links already in shared format.

    The html/text still go through the existing extraction parser
    (owned by the extraction track); this only normalizes what the
    capture itself states, so the result can be merged with
    ``merge_bundles`` once parsed."""
    payload = payload if isinstance(payload, dict) else {}
    method = normalize_method(method)
    source_url = payload.get("source_url") or ""
    fields = {}
    title = normalize_field("title", payload.get("title"), method,
                            source_url)
    if title is not None:
        title["confidence"] = 0.7
        fields["title"] = title
    bundle = normalize_bundle(
        {"fields": fields, "images": payload.get("image_urls") or [],
         "captured_at": payload.get("captured_at")},
        method=method, source_url=source_url)
    return bundle
