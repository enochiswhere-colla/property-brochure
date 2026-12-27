"""Honest completeness for manual entry (and any fields+photos state).

Single reusable rule for main.py: a property is 100% only when every
core field for its category is really filled, there are no conflicts,
and at least one photo is actually saved. The demo property hardcoded
``completeness=1.0`` with zero photos (main.py:1081) -- that is exactly
the dishonesty this replaces: same fields, no photos -> 0.9, missing
``["photos"]``.

Scoring itself delegates to ``parser.completeness`` so manual entry,
extraction and the property editor can never drift apart; this module
adds plain-value field handling (manual form values, not just
provenance dicts), stricter "really filled" checks (whitespace, zero
price/area, one-word description do not count), photo counting from a
list of photo records, and an explainable result dict.
"""
from __future__ import annotations

from . import parser as _parser

# A description shorter than this is a stub, not a description.
MIN_DESCRIPTION_CHARS = 20
MIN_TITLE_CHARS = 3
_POSITIVE_NUMERIC = {"price_amount", "area_value", "bedrooms", "bathrooms"}


def _value_of(raw):
    if isinstance(raw, dict) and "value" in raw:
        return raw.get("value")
    return raw


def _really_filled(name: str, value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value > 0 if name in _POSITIVE_NUMERIC else True
    text = str(value).strip()
    if not text:
        return False
    if name == "title":
        return len(text) >= MIN_TITLE_CHARS
    if name == "description_clean":
        return len(text) >= MIN_DESCRIPTION_CHARS
    if name in _POSITIVE_NUMERIC:
        try:
            return float(text.replace(",", "")) > 0
        except ValueError:
            return False
    return True


def _photo_count(photos, photos_count) -> tuple[int, bool]:
    """(count, known). Explicit count wins; a photo list counts included
    photos only; neither given = honestly unknown, not zero-and-complete."""
    if photos_count is not None:
        try:
            return max(0, int(photos_count)), True
        except (TypeError, ValueError):
            return 0, True
    if photos is not None:
        count = 0
        for p in photos or []:
            included = p.get("included", True) if isinstance(p, dict) \
                else getattr(p, "included", True)
            if included is not False:
                count += 1
        return count, True
    return 0, False


def honest_completeness(fields, photos=None, photos_count=None,
                        conflicts=None, photos_failed=False) -> dict:
    """Explainable completeness for a fields dict + photo state.

    ``fields`` values may be provenance dicts (``{"value": ...}``) or
    plain manual-entry values. Pass ``photos`` (records) or
    ``photos_count``; with neither, photo state is unknown and the
    score is capped below 1.0 with ``photos`` listed missing.

    Returns {completeness, score (alias), percent, is_complete,
    missing, core_present, core_total, photos_count, photos_known,
    reasons}. ``missing`` uses core field names plus ``"photos"``.
    """
    fields = fields or {}
    # Normalise to provenance shape, blanking values that are not really
    # filled so the shared parser scorer/missing list agree with us.
    norm = {}
    for name, raw in fields.items():
        value = _value_of(raw)
        if _really_filled(name, value):
            norm[name] = {"value": value}
        elif name in _parser.CORE:
            norm[name] = {"value": None}
    count, known = _photo_count(photos, photos_count)
    score = _parser.completeness(
        norm, conflicts=conflicts, photos_count=count,
        photos_failed=photos_failed)
    missing = _parser.missing_fields(norm)
    reasons = []
    if missing:
        reasons.append("Missing: " + ", ".join(
            m.replace("_", " ") for m in missing) + ".")
    if not count:
        missing = missing + ["photos"]
        reasons.append("No photos saved yet." if known else
                       "Photo state unknown; add at least one photo.")
    if conflicts:
        reasons.append("Some values conflict and need checking.")
    if photos_failed:
        reasons.append("Some photos could not be brought in.")
    core = _parser._core_for(norm)
    present = sum(1 for k in core if norm.get(k, {}).get("value")
                  not in (None, ""))
    is_complete = score >= 1.0 and not missing and not conflicts \
        and not photos_failed and count > 0
    if not is_complete and score >= 1.0:
        score = 0.99  # belt and braces: never claim 100% dishonestly
    return {
        "completeness": score,
        "score": score,
        "percent": int(round(score * 100)),
        "is_complete": bool(is_complete),
        "missing": missing,
        "core_present": present,
        "core_total": len(core),
        "photos_count": count,
        "photos_known": known,
        "reasons": reasons,
    }


# Manual-entry naming for the coordinator's call site.
manual_entry_completeness = honest_completeness
