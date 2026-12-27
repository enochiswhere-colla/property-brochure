"""Agent B backend: screenshot photos, photo labels/arrange, brush
clean (rights-gated, versioned, undoable), honest manual completeness.
Synthetic fixtures are generated in-test; no binary fixtures, no cv2
required (Pillow fallback path is exercised when cv2 is absent)."""
import io
import random
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image, ImageDraw

from app.manual_completeness import honest_completeness
from app.photo_labels import (CANONICAL_LABELS, LABEL_OPTIONS, LABELS_UR,
                              arrange_photos, ensure_cover,
                              normalize_photo_label, validate_photo_label)
from app.screenshot_photos import (detect_photo_regions,
                                   extract_photos_from_screenshots,
                                   extract_screenshot_photos)
from app import watermark_service as wm


# ---------------------------------------------------------------------------
# Synthetic listing screenshot
# ---------------------------------------------------------------------------

def _photo(w, h, seed):
    rng = random.Random(seed)
    im = Image.new("RGB", (w, h), (170, 130, 90))
    d = ImageDraw.Draw(im)
    for y in range(h // 3):  # flat sky band (hard case: no texture)
        d.line([(0, y), (w, y)], fill=(100 + y // 2, 160, 220))
    for _ in range(160):
        x, y = rng.randrange(w), rng.randrange(h // 3, h)
        r = rng.randrange(6, 46)
        d.rectangle([x, y, x + r, y + r],
                    fill=tuple(rng.randrange(256) for _ in range(3)))
    return im


def _screenshot():
    shot = Image.new("RGB", (1080, 1600), (255, 255, 255))
    d = ImageDraw.Draw(shot)
    d.rectangle([0, 0, 1080, 90], fill=(20, 80, 160))       # UI header
    d.text((30, 35), "Listing  Call  Chat", fill=(255, 255, 255))
    shot.paste(_photo(980, 620, 1), (50, 120))              # main photo
    for i, t in enumerate([
            "5 Marla House for Sale in DHA Lahore",
            "PKR 2.75 Crore   6 Beds   5 Baths   5 Marla",
            "Bedrooms: 6  Bathrooms: 5  Area: 5 Marla",
            "A bright house near the park with a terrace."]):
        d.text((50, 780 + i * 45), t, fill=(20, 20, 20))    # text block
    d.rectangle([50, 980, 500, 1050], fill=(0, 170, 80))    # button strip
    d.text((80, 1005), "Call Now", fill=(255, 255, 255))
    shot.paste(_photo(470, 340, 2), (50, 1100))             # gallery pair
    shot.paste(_photo(470, 340, 3), (560, 1100))
    buf = io.BytesIO()
    shot.save(buf, "PNG")
    return buf.getvalue()


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union


def test_screenshot_extracts_photos_not_text_or_ui():
    crops = extract_screenshot_photos(_screenshot())
    assert len(crops) == 3
    expected = [(50, 120, 1030, 740), (50, 1100, 520, 1440),
                (560, 1100, 1030, 1440)]
    for want in expected:
        assert max(_iou(c["box"], want) for c in crops) > 0.8
    for c in crops:  # API-ready payload
        assert 0 < c["confidence"] <= 1
        assert c["phash"] and len(c["sha256"]) == 64
        img = Image.open(io.BytesIO(c["image_bytes"]))
        assert img.size == (c["width"], c["height"])
        assert c["bbox"]["width"] == c["width"]


def test_text_only_and_ui_only_screenshots_yield_no_photos():
    text = Image.new("RGB", (900, 1200), (255, 255, 255))
    d = ImageDraw.Draw(text)
    for i in range(30):
        d.text((40, 40 + i * 35),
               "Bedrooms 6 Bathrooms 5 Price PKR 2 Crore description",
               fill=(0, 0, 0))
    assert detect_photo_regions(text) == []
    ui = Image.new("RGB", (900, 1200), (255, 255, 255))
    d = ImageDraw.Draw(ui)
    d.rectangle([0, 0, 900, 90], fill=(20, 80, 160))
    d.rectangle([40, 200, 860, 280], fill=(0, 170, 80))
    d.rectangle([40, 320, 860, 400], fill=(240, 240, 240))
    assert detect_photo_regions(ui) == []


def test_screenshot_dedupe_across_shots_and_against_saved():
    data = _screenshot()
    result = extract_photos_from_screenshots([data, data, b"not an image"])
    assert result["stats"] == {"screenshots": 3, "unreadable": 1,
                               "found": 6, "kept": 3, "duplicates": 3}
    saved = [c["phash"] for c in result["photos"]]
    assert extract_screenshot_photos(data, existing_phashes=saved) == []
    with pytest.raises(Exception):
        extract_screenshot_photos(b"not an image")


# ---------------------------------------------------------------------------
# Photo labels + arrange
# ---------------------------------------------------------------------------

def test_label_vocabulary_and_urdu_strings():
    assert CANONICAL_LABELS == (
        "front", "lounge", "bedroom", "kitchen", "bathroom", "dining",
        "study", "terrace", "garden", "parking", "floor_plan", "other")
    assert [o["value"] for o in LABEL_OPTIONS] == list(CANONICAL_LABELS)
    assert all(o["en"] and o["ur"] for o in LABEL_OPTIONS)
    assert LABELS_UR["kitchen"] == "باورچی خانہ"


@pytest.mark.parametrize("raw,want", [
    ("Front Elevation", "front"), ("living room", "lounge"),
    ("Master Bedroom 2", "bedroom"), ("washroom", "bathroom"),
    ("balcony", "terrace"), ("lawn", "garden"), ("garage", "parking"),
    ("باورچی خانہ", "kitchen"), ("something else", "other"),
    ("", "other"), (None, "other"),
])
def test_normalize_photo_label(raw, want):
    assert normalize_photo_label(raw) == want


def test_validate_photo_label_strict():
    assert validate_photo_label("Kitchen") == "kitchen"
    assert validate_photo_label("living room") == "lounge"
    with pytest.raises(ValueError):
        validate_photo_label("swimming pool")
    with pytest.raises(ValueError):
        validate_photo_label("")


def test_arrange_cover_first_stable_and_deduped():
    photos = [
        {"id": "b", "label": "bedroom", "sort_order": 1, "phash": "aa"},
        {"id": "a", "label": "front", "sort_order": 0, "is_main": True},
        {"id": "b", "label": "bedroom", "sort_order": 2},          # dup id
        {"id": "c", "label": "kitchen", "sort_order": 3, "phash": "aa"},
        {"id": "d", "caption": "Lounge", "sort_order": 2},
    ]
    out = arrange_photos(photos)
    assert [p["id"] for p in out] == ["a", "b", "d"]  # c: dup phash of b
    assert out[0]["is_main"] and sum(p["is_main"] for p in out) == 1
    assert [p["sort_order"] for p in out] == [0, 1, 2]
    assert out[2]["label"] == "lounge"
    assert photos[1]["sort_order"] == 0  # input not mutated


def test_arrange_cover_survives_cover_deletion_and_exclusion():
    photos = [
        {"id": "cover", "label": "front", "is_main": True, "sort_order": 0},
        {"id": "next", "label": "lounge", "sort_order": 1},
        {"id": "last", "label": "kitchen", "sort_order": 2},
    ]
    out = ensure_cover(photos, deleted_id="cover")
    assert [p["id"] for p in out] == ["next", "last"]
    assert out[0]["is_main"]
    # Stale cover_id (already deleted) and excluded cover both promote.
    assert arrange_photos(photos[1:], cover_id="cover")[0]["is_main"]
    excluded = [dict(photos[0], included=False), photos[1]]
    out = arrange_photos(excluded)
    assert out[0]["id"] == "next" and out[0]["is_main"]
    assert out[-1]["included"] is False and not out[-1]["is_main"]
    # All excluded -> still exactly one cover (frontend invariant).
    out = arrange_photos([dict(photos[1], included=False),
                          dict(photos[2], included=False)])
    assert sum(p["is_main"] for p in out) == 1 and out[0]["is_main"]
    # No flag at all -> front photo becomes cover.
    out = arrange_photos([{"id": "x", "label": "kitchen"},
                          {"id": "y", "label": "front"}])
    assert out[0]["id"] == "y" and out[0]["is_main"]


# ---------------------------------------------------------------------------
# Brush clean: rights gate, versioning, undo, concurrency
# ---------------------------------------------------------------------------

def _own_photo(tmp_path):
    img = Image.new("RGB", (600, 400), (200, 180, 150))
    d = ImageDraw.Draw(img)
    for y in range(400):
        d.line([(0, y), (600, y)], fill=(180 + y // 8, 170, 150))
    d.rectangle([420, 320, 580, 380], fill=(10, 10, 160))  # "old logo"
    d.text((440, 340), "OLD LOGO", fill=(255, 255, 255))
    path = tmp_path / "photo.jpg"
    img.save(path, "JPEG", quality=92)
    return path


_STROKES = [{"points": [[430, 350], [570, 350]], "radius": 34}]


@pytest.mark.parametrize("confirmation", [
    None, False, "unknown", "", {"confirmed": False, "basis": "own"},
    {"confirmed": True, "basis": "unknown"}, True,  # bare True, unconfirmed
])
def test_brush_rejected_without_rights_confirmation(tmp_path, confirmation):
    path = _own_photo(tmp_path)
    before = path.read_bytes()
    with pytest.raises(wm.RightsConfirmationRequired):
        wm.brush_clean_photo(path, strokes=_STROKES,
                             rights_confirmation=confirmation)
    assert path.read_bytes() == before
    assert wm.brush_state(path)["version"] == 0  # nothing written


def test_brush_clean_versioned_undo_redo(tmp_path):
    path = _own_photo(tmp_path)
    original = path.read_bytes()
    result = wm.brush_clean_photo(
        path, strokes=_STROKES,
        rights_confirmation={"confirmed": True, "basis": "own"},
        expected_version=0)
    assert result["version"] == 1 and result["can_undo"]
    assert result["before_path"] == str(path)
    assert result["after_path"] != str(path)
    assert result["method"] in ("opencv_inpaint", "pillow_blur_fill")
    assert path.read_bytes() == original  # original never overwritten
    cleaned = Image.open(result["after_path"]).convert("RGB")
    r, g, b = cleaned.getpixel((500, 350))
    assert not (b > 120 and r < 60)  # blue logo block filled in
    # Stale editor conflicts instead of overwriting.
    with pytest.raises(wm.VersionConflictError) as exc:
        wm.brush_clean_photo(path, strokes=_STROKES,
                             rights_confirmation="own", expected_version=0)
    assert exc.value.current_version == 1
    # Undo restores the original; redo needs rights again.
    undone = wm.undo_brush_clean(path, expected_version=1)
    assert undone["kind"] == "original" and undone["path"] == str(path)
    assert undone["version"] == 2 and undone["can_redo"]
    with pytest.raises(wm.RightsConfirmationRequired):
        wm.redo_brush_clean(path)
    redone = wm.redo_brush_clean(path, rights_confirmation="permission",
                                 expected_version=2)
    assert redone["after_path"] == result["after_path"]
    with pytest.raises(ValueError):
        wm.redo_brush_clean(path, rights_confirmation="own")


def test_brush_concurrent_edit_one_wins_one_conflicts(tmp_path):
    path = _own_photo(tmp_path)
    barrier = threading.Barrier(2)

    def edit():
        barrier.wait(timeout=10)
        try:
            return ("ok", wm.brush_clean_photo(
                path, strokes=_STROKES, rights_confirmation="own",
                expected_version=0)["version"])
        except wm.VersionConflictError as e:
            return ("conflict", e.current_version)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(lambda _: edit(), range(2)))
    assert outcomes == [("conflict", 1), ("ok", 1)]
    assert wm.brush_state(path)["version"] == 1


def test_brush_frontend_normalised_strokes(tmp_path):
    # Frontend contract (clean.tsx): POST clean-mask {confirm_rights,
    # strokes:[{points:[{x,y} 0..1], radius: fraction of width}]}.
    path = _own_photo(tmp_path)
    result = wm.brush_clean_photo(
        path,
        strokes=[{"points": [{"x": 0.72, "y": 0.875},
                             {"x": 0.95, "y": 0.875}],
                  "radius": 34 / 600}],
        rights_confirmation="own")
    cleaned = Image.open(result["after_path"]).convert("RGB")
    r, g, b = cleaned.getpixel((500, 350))
    assert not (b > 120 and r < 60)


def test_brush_mask_validation(tmp_path):
    path = _own_photo(tmp_path)
    with pytest.raises(ValueError):
        wm.brush_clean_photo(path, strokes=[], rights_confirmation="own")
    with pytest.raises(ValueError):  # wrong-size mask
        wm.brush_clean_photo(path, mask=Image.new("L", (10, 10), 255),
                             rights_confirmation="own")
    with pytest.raises(ValueError):  # paints over everything
        wm.brush_clean_photo(path, mask=Image.new("L", (600, 400), 255),
                             rights_confirmation="own")


# ---------------------------------------------------------------------------
# Honest completeness (fields + photos)
# ---------------------------------------------------------------------------

_DEMO_FIELDS = {  # same shape as the demo property at main.py:1081
    "title": "Sample: 5 Marla House for Sale in DHA Phase 6, Lahore",
    "category": "house", "purpose": "sale", "price_amount": 25000000,
    "city": "Lahore", "area_value": 5, "bedrooms": 4, "bathrooms": 4,
    "description_clean": "Sample description with enough words in it.",
}


def test_completeness_no_photos_never_100():
    result = honest_completeness(_DEMO_FIELDS, photos_count=0)
    assert result["completeness"] == 0.9
    assert result["missing"] == ["photos"]
    assert not result["is_complete"]
    # Unknown photo state is capped too, never silently complete.
    assert honest_completeness(_DEMO_FIELDS)["completeness"] < 1.0
    full = honest_completeness(_DEMO_FIELDS, photos_count=3)
    assert full["completeness"] == 1.0 and full["is_complete"]
    assert full["missing"] == [] and full["percent"] == 100


def test_completeness_really_filled_and_photo_list():
    fields = dict(_DEMO_FIELDS, title="  ", price_amount=0,
                  description_clean="nice")
    result = honest_completeness(
        fields, photos=[{"included": True}, {"included": False}])
    assert result["photos_count"] == 1
    assert {"title", "price_amount", "description_clean"} <= set(
        result["missing"])
    assert result["completeness"] < 0.9
    # Provenance-dict fields and plot category (no beds/baths needed).
    plot = {k: {"value": v} for k, v in _DEMO_FIELDS.items()
            if k not in ("bedrooms", "bathrooms")}
    plot["category"] = {"value": "plot"}
    assert honest_completeness(plot, photos_count=1)["is_complete"]
    conflicted = honest_completeness(
        _DEMO_FIELDS, photos_count=1,
        conflicts=[{"field": "price_amount", "values": ["1", "2"]}])
    assert conflicted["completeness"] < 1.0
    assert not conflicted["is_complete"]
