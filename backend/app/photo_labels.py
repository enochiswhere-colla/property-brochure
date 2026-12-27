"""Canonical photo labels + cover/order arrangement (Agent B backend).

One vocabulary everywhere (API, brochure captions, frontend picker):
``front, lounge, bedroom, kitchen, bathroom, dining, study, terrace,
garden, parking, other``. Free-text captions from older rows / other
sources are normalised onto it (aliases + Urdu spellings); anything
unrecognised becomes ``other`` rather than leaking an arbitrary label
into a brochure. ``validate_photo_label`` is the strict variant for
API input, where a typo should be a 400, not a silent ``other``.

``arrange_photos`` is the single ordering rule: duplicates removed,
cover (``is_main``) first, then the caller's stable order, exactly one
cover among included photos -- and if the cover photo was deleted (or
excluded), the next included photo is promoted automatically so a
property with photos never ends up coverless.
"""
from __future__ import annotations

import re

CANONICAL_LABELS = (
    "front", "lounge", "bedroom", "kitchen", "bathroom", "dining",
    "study", "terrace", "garden", "parking", "floor_plan", "other",
)

LABELS_EN = {
    "front": "Front",
    "lounge": "Lounge",
    "bedroom": "Bedroom",
    "kitchen": "Kitchen",
    "bathroom": "Bathroom",
    "dining": "Dining",
    "study": "Study",
    "terrace": "Terrace",
    "garden": "Garden",
    "parking": "Parking",
    "floor_plan": "Floor plan",
    "other": "Other",
}

# Urdu strings for the coordinator/frontend picker (same keys/order).
LABELS_UR = {
    "front": "سامنے کا منظر",
    "lounge": "لاؤنج",
    "bedroom": "بیڈ روم",
    "kitchen": "باورچی خانہ",
    "bathroom": "باتھ روم",
    "dining": "کھانے کا کمرہ",
    "study": "مطالعے کا کمرہ",
    "terrace": "چھت / ٹیرس",
    "garden": "باغ",
    "parking": "پارکنگ",
    "floor_plan": "فلور پلان",
    "other": "دیگر",
}

# Ready-to-serve picker options: [{"value","en","ur"}, ...] canonical order.
LABEL_OPTIONS = [
    {"value": k, "en": LABELS_EN[k], "ur": LABELS_UR[k]}
    for k in CANONICAL_LABELS
]

_ALIASES = {
    # front / exterior
    "front elevation": "front", "elevation": "front", "exterior": "front",
    "outside": "front", "facade": "front", "façade": "front",
    "main": "front", "cover": "front", "front view": "front",
    "house front": "front", "building": "front",
    # lounge (drawing room has no canonical slot of its own)
    "living": "lounge", "living room": "lounge", "drawing": "lounge",
    "drawing room": "lounge", "tv lounge": "lounge", "sitting": "lounge",
    "sitting room": "lounge", "hall": "lounge",
    # bedroom
    "bed": "bedroom", "bed room": "bedroom", "master bedroom": "bedroom",
    "master bed": "bedroom", "guest bedroom": "bedroom",
    "kids bedroom": "bedroom", "children bedroom": "bedroom",
    # kitchen
    "kitchenette": "kitchen", "dirty kitchen": "kitchen",
    # bathroom
    "bath": "bathroom", "washroom": "bathroom", "wash room": "bathroom",
    "toilet": "bathroom", "wc": "bathroom", "ensuite": "bathroom",
    "en suite": "bathroom", "attached bath": "bathroom",
    # dining
    "dining room": "dining", "dining area": "dining",
    # study
    "study room": "study", "office": "study", "home office": "study",
    "library": "study",
    # terrace
    "balcony": "terrace", "rooftop": "terrace", "roof": "terrace",
    "roof top": "terrace", "veranda": "terrace", "verandah": "terrace",
    "porch": "terrace", "patio": "terrace", "deck": "terrace",
    # garden
    "lawn": "garden", "yard": "garden", "backyard": "garden",
    "courtyard": "garden", "green area": "garden",
    # parking
    "car parking": "parking", "garage": "parking", "car porch": "parking",
    "driveway": "parking",
    # other
    "": "other", "unknown": "other", "misc": "other",
    "miscellaneous": "other", "photo": "other", "image": "other",
    "floor plan": "floor_plan", "floorplan": "floor_plan", "map": "other",
}
# Urdu labels (and common spellings) normalise back to the canonical key.
for _k, _ur in LABELS_UR.items():
    _ALIASES.setdefault(_ur, _k)
_ALIASES.update({
    "سامنے": "front", "بیڈروم": "bedroom", "کچن": "kitchen",
    "باتھروم": "bathroom", "ڈائننگ": "dining", "اسٹڈی": "study",
    "ٹیرس": "terrace", "لاون": "garden", "گیراج": "parking",
})


def _key(value) -> str:
    s = str(value or "").strip().lower()
    s = re.sub(r"[\s_\-]+", " ", s).strip(" .")
    # "Bedroom 2" / "bathroom-1" -> base label.
    s = re.sub(r"\s+\d+$", "", s)
    return s


def normalize_photo_label(value, default: str = "other") -> str:
    """Any label/caption -> canonical label (never raises).

    Accepts canonical keys, English aliases, Urdu labels, and numbered
    variants ("Bedroom 2"). Unknown text -> ``default`` (validated)."""
    if default not in CANONICAL_LABELS:
        default = "other"
    k = _key(value)
    if k in CANONICAL_LABELS:
        return k
    if k in _ALIASES:
        return _ALIASES[k]
    # A canonical word inside a short caption ("Master Bedroom View").
    for word in k.split():
        if word in CANONICAL_LABELS and word != "other":
            return word
    return default


def validate_photo_label(value) -> str:
    """Strict API-input validation: canonical key or known alias only.

    Returns the canonical label; raises ValueError naming the allowed
    values for anything else (including empty)."""
    k = _key(value)
    if k in CANONICAL_LABELS:
        return k
    if k in _ALIASES and k:
        return _ALIASES[k]
    raise ValueError(
        "Photo label must be one of: " + ", ".join(CANONICAL_LABELS) + ".")


def label_caption(value, language: str = "en") -> str:
    """Display caption for a label in English or Urdu."""
    canon = normalize_photo_label(value)
    return LABELS_UR[canon] if str(language).lower().startswith("ur") \
        else LABELS_EN[canon]


# ---------------------------------------------------------------------------
# Dedupe + arrange
# ---------------------------------------------------------------------------

def _get(photo, name, default=None):
    if isinstance(photo, dict):
        return photo.get(name, default)
    return getattr(photo, name, default)


def _record(photo) -> dict:
    if isinstance(photo, dict):
        return dict(photo)
    rec = {}
    for name in ("id", "label", "caption", "is_main", "included",
                 "sort_order", "phash", "content_hash", "source_url",
                 "width", "height"):
        if hasattr(photo, name):
            rec[name] = getattr(photo, name)
    return rec


def _phash_close(a: str, b: str) -> bool:
    try:
        return len(a) == len(b) and bin(int(a, 16) ^ int(b, 16)).count("1") <= 5
    except Exception:
        return False


def _url_key(url) -> str:
    """Link identity ignoring size/tracking params (frontend rule)."""
    u = str(url or "").split("#")[0]
    if "?" not in u:
        return u.rstrip("/")
    base, query = u.split("?", 1)
    keep = [kv for kv in query.split("&") if kv and not re.match(
        r"(?i)(w|h|width|height|quality|q|fit|crop|auto|dpr|resize|thumb|"
        r"thumbnail|utm_.*|fbclid|gclid)=", kv)]
    return base.rstrip("/") + ("?" + "&".join(keep) if keep else "")


def arrange_photos(photos, cover_id=None) -> list[dict]:
    """Dedupe + order photos; cover first; exactly one reliable cover.

    Input: dicts or objects with any of id / label|caption / is_main /
    included / sort_order / phash / content_hash / source_url. Inputs
    are not mutated; returned records are dicts with ``label``
    normalised (``caption`` left untouched), ``is_main`` and
    ``sort_order`` reassigned (0..n-1 in returned order). This mirrors
    the frontend photo-arrange invariants so both sides agree.

    Rules, in order:
    1. Duplicates dropped: same id, same content_hash, same
       size-insensitive source_url, or near-identical phash
       (distance <= 5). First copy wins, inheriting is_main/included
       from a dropped duplicate so dedupe never loses the cover.
    2. Stable base order = (sort_order, input position).
    3. Cover = explicit ``cover_id`` if it still exists and is
       included; else included is_main; else first included ``front``;
       else first included; else (all excluded) existing is_main or
       first photo. Exactly one cover whenever any photo exists, so a
       deleted/excluded cover promotes the next photo, never none.
    4. Returned order: cover, remaining included in base order, then
       excluded in base order.
    """
    items = []
    for idx, photo in enumerate(photos or []):
        rec = _record(photo)
        rec["label"] = normalize_photo_label(
            rec.get("label") if rec.get("label") is not None
            else rec.get("caption"))
        rec["included"] = True if rec.get("included") is None \
            else bool(rec.get("included"))
        dup = None
        for _, _, kept in items:
            if rec.get("id") not in (None, "") and kept.get("id") == rec.get("id"):
                dup = kept; break
            if rec.get("content_hash") and \
                    kept.get("content_hash") == rec.get("content_hash"):
                dup = kept; break
            if rec.get("source_url") and _url_key(rec.get("source_url")) \
                    == _url_key(kept.get("source_url")):
                dup = kept; break
            if rec.get("phash") and kept.get("phash") and \
                    _phash_close(str(rec["phash"]), str(kept["phash"])):
                dup = kept; break
        if dup is not None:
            if rec.get("is_main"):
                dup["is_main"] = True
            if rec["included"]:
                dup["included"] = True
            continue
        try:
            order = int(rec.get("sort_order"))
        except (TypeError, ValueError):
            order = idx
        items.append((order, idx, rec))
    items.sort(key=lambda t: (t[0], t[1]))
    ordered = [rec for _, _, rec in items]
    included = [r for r in ordered if r["included"]]
    excluded = [r for r in ordered if not r["included"]]

    cover = None
    if cover_id is not None:
        cover = next((r for r in included if r.get("id") == cover_id), None)
    if cover is None:
        cover = next((r for r in included if r.get("is_main")), None)
    if cover is None:
        cover = next((r for r in included if r["label"] == "front"), None)
    if cover is None and included:
        cover = included[0]
    if cover is None and ordered:  # all excluded: still exactly one
        cover = next((r for r in ordered if r.get("is_main")), ordered[0])

    rest = [r for r in included if r is not cover]
    tail = [r for r in excluded if r is not cover]
    result = ([cover] if cover is not None else []) + rest + tail
    for i, rec in enumerate(result):
        rec["sort_order"] = i
        rec["is_main"] = rec is cover
    return result


def ensure_cover(photos, deleted_id=None) -> list[dict]:
    """arrange_photos after a deletion: the deleted id is removed and a
    surviving included photo is guaranteed to be cover (if any remain)."""
    remaining = [p for p in (photos or [])
                 if _get(p, "id") != deleted_id] if deleted_id is not None \
        else list(photos or [])
    return arrange_photos(remaining)
