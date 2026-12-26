"""Track E: watermark classification, replacement matching, enhancement.

Engine tests run on the hard fixtures (31 cases incl. the real Zameen
photo). The governing rules under test:

- false-clean = 0: a watermarked fixture NEVER classifies clean;
- clean controls classify clean (manual_review tolerated sparingly,
  rate asserted);
- classification is generic (any portal/agency/text mark), templates
  only raise confidence;
- own branding (profile logo / taught own marks) is kept, not removed;
- replacement offers only true same-photo originals;
- enhancement preserves geometry.
"""
import io
import json
import time
from pathlib import Path

import pytest

FIXTURES = Path.home() / "workspace" / "watermark-remover" / "tests" \
    / "hard_fixtures" / "fixtures"
OLD_TEMPLATE = Path.home() / "workspace" / "proactivity" \
    / "2026-12-21-afternoon" / "old-logo-template.png"

pytestmark = pytest.mark.skipif(
    not FIXTURES.exists(), reason="hard fixtures not present")

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def _index():
    return json.loads((FIXTURES / "index.json").read_text())


def _load(entry, key):
    return cv2.imread(str(FIXTURES / entry["name"] / entry[key]))


def _downscale(bgr, max_dim=640):
    h, w = bgr.shape[:2]
    k = min(1.0, max_dim / float(max(h, w)))
    if k >= 1.0:
        return bgr
    return cv2.resize(bgr, (int(round(w * k)), int(round(h * k))),
                      interpolation=cv2.INTER_AREA)


@pytest.fixture(scope="module")
def classifications():
    """Classify fixtures once (generic profile, no templates).

    Watermarked versions: all 27 (false-clean guard needs every one).
    Clean versions: the 3 controls plus one clean scene per style
    (false-positive guard). Images are downscaled to 640px -- the
    detector's thresholds are scale-relative, and full-resolution
    spot checks live in the dedicated tests below.
    """
    from app.watermark import classify as C
    out = {}
    seen_styles = set()
    for e in _index():
        out[(e["name"], "wm")] = C.classify_image(
            _downscale(_load(e, "watermarked_file")), {"use_ocr": False})
        if e["type"] == "clean_control" or e["type"] not in seen_styles:
            seen_styles.add(e["type"])
            out[(e["name"], "clean")] = C.classify_image(
                _downscale(_load(e, "clean_file")), {"use_ocr": False})
    return out


# ----------------------------------------------------------------------
# Classification: false-clean = 0, per-style accuracy
# ----------------------------------------------------------------------
def test_false_clean_zero(classifications):
    bad = []
    for e in _index():
        if e["type"] == "clean_control":
            continue
        r = classifications[(e["name"], "wm")]
        if r["status"] == "clean":
            bad.append(e["name"])
    assert bad == [], f"watermarked fixtures classified clean: {bad}"


def test_platform_styles_classify_platform(classifications):
    """Per-style platform accuracy, reported in the failure message."""
    by_style: dict[str, list] = {}
    for e in _index():
        if e["type"] == "clean_control":
            continue
        r = classifications[(e["name"], "wm")]
        by_style.setdefault(e["type"], []).append(
            (e["name"], r["status"], r["class"]))
    report = {s: f"{sum(1 for _n, st, cl in v if st == 'watermarked' and cl == 'platform')}/{len(v)}"
              for s, v in by_style.items()}
    # Every style must reach watermarked/platform for at least half its
    # cases; the rest may be manual_review (never clean, checked above).
    weak = {s: v for s, v in by_style.items()
            if sum(1 for _n, st, cl in v
                   if st == "watermarked" and cl == "platform") * 2 < len(v)}
    assert not weak, f"platform accuracy by style: {report}; weak: {weak}"


def test_clean_controls_classify_clean(classifications):
    controls = [e for e in _index() if e["type"] == "clean_control"]
    results = {e["name"]: classifications[(e["name"], "clean")]
               for e in controls}
    clean = [n for n, r in results.items() if r["status"] == "clean"]
    watermarked = [n for n, r in results.items()
                   if r["status"] == "watermarked"]
    assert watermarked == [], f"clean controls watermarked: {results}"
    # Allow manual_review sparingly: at least 2 of 3 fully clean.
    assert len(clean) >= 2, f"clean-control results: {results}"


def test_clean_scenes_not_watermarked(classifications):
    """Clean scenes (one per style + controls) must not come back
    watermarked (false-positive guard)."""
    bad = []
    for (name, kind), r in classifications.items():
        if kind != "clean":
            continue
        if r["status"] == "watermarked":
            bad.append((name, r["class"], r["confidence"]))
    assert bad == [], f"clean scenes classified watermarked: {bad}"


def test_real_zameen_generic_and_template():
    from app.watermark import classify as C
    bgr = cv2.imread(str(FIXTURES / "real-zameen-z-01" / "watermarked.png"))
    r = C.classify_image(bgr, {"use_ocr": False})
    assert r["status"] != "clean", r
    if OLD_TEMPLATE.exists():
        from app.watermark import logo_template as lt
        tpl = lt.load_logo(str(OLD_TEMPLATE))
        r2 = C.classify_image(bgr, {
            "use_ocr": False,
            "platform_templates": [("old_logo", tpl)]})
        assert r2["status"] == "watermarked" and r2["class"] == "platform", r2
        assert r2["evidence"]["template_matches"], r2["evidence"]


def test_platform_template_raises_confidence():
    from app.watermark import classify as C, logo_template as lt
    logo = FIXTURES.parent / "old_company_logo.png"
    if not logo.exists():
        pytest.skip("old_company_logo fixture missing")
    tpl = lt.load_logo(str(logo))
    entry = next(e for e in _index()
                 if e["name"] == "b1_centred_logo_a030_facade")
    r = C.classify_image(_load(entry, "watermarked_file"), {
        "use_ocr": False, "platform_templates": [("old_company", tpl)]})
    assert r["status"] == "watermarked" and r["class"] == "platform", r
    assert r["evidence"]["template_matches"], r["evidence"]


# ----------------------------------------------------------------------
# Own branding
# ----------------------------------------------------------------------
def _badge_bytes():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (300, 130), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 296, 126], radius=18, fill=(16, 90, 60, 255))
    d.ellipse([22, 32, 86, 96], fill=(255, 210, 60, 255))
    try:
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 36)
    except Exception:
        font = ImageFont.load_default()
    d.text((100, 42), "MY CO", font=font, fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _paste_badge(bgr, xy=(680, 580), scale=1.0, opacity=1.0):
    from PIL import Image
    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    badge = Image.open(io.BytesIO(_badge_bytes()))
    if scale != 1.0:
        badge = badge.resize((int(badge.width * scale),
                              int(badge.height * scale)), Image.LANCZOS)
    if opacity < 1.0:
        badge.putalpha(badge.getchannel("A").point(
            lambda v: int(v * opacity)))
    base.alpha_composite(badge, dest=xy)
    return cv2.cvtColor(np.array(base.convert("RGB")), cv2.COLOR_RGB2BGR)


def test_own_branding_kept():
    from app.watermark import classify as C, logo_template as lt
    entry = next(e for e in _index() if e["name"] == "z1_clean_control_facade")
    clean = _load(entry, "clean_file")
    tpl = lt.load_logo(_badge_bytes())
    for xy, scale, opacity in (((680, 580), 1.0, 1.0),
                               ((60, 60), 0.8, 0.85)):
        photo = _paste_badge(clean, xy=xy, scale=scale, opacity=opacity)
        r = C.classify_image(photo, {
            "use_ocr": False, "own_templates": [("my_co", tpl)]})
        assert r["status"] == "clean" and r["class"] == "own_branding", \
            (xy, scale, opacity, r)


def test_own_plus_platform_is_watermarked():
    from app.watermark import classify as C, logo_template as lt
    entry = next(e for e in _index()
                 if e["name"] == "c1_corner_badge_solid_exterior")
    photo = _paste_badge(_load(entry, "watermarked_file"), xy=(60, 580))
    tpl = lt.load_logo(_badge_bytes())
    r = C.classify_image(photo, {
        "use_ocr": False, "own_templates": [("my_co", tpl)]})
    assert r["status"] != "clean", r


def test_ocr_platform_hit_blocks_clean():
    from app.watermark import classify as C
    entry = next(e for e in _index() if e["name"] == "z2_clean_control_interior")
    r = C.classify_image(_load(entry, "clean_file"), {"use_ocr": False},
                         ocr_text="Listed on zameen.com")
    assert r["status"] == "manual_review" and r["class"] == "platform", r


def test_batch_of_20_completes(classifications):
    """Batch behaviour: 20 photos classify with valid verdicts and no
    false-clean (uses the module-scope batch of 62 classifications)."""
    entries = [e for e in _index() if e["type"] != "clean_control"][:20]
    assert len(entries) == 20
    for e in entries:
        r = classifications[(e["name"], "wm")]
        assert r["status"] in ("watermarked", "manual_review"), (e["name"], r)
        assert r["class"] in ("platform", "uncertain"), (e["name"], r)
        assert 0.0 <= r["confidence"] <= 1.0


# ----------------------------------------------------------------------
# Replacement matching
# ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def pairs():
    from app.watermark import replace_match as rm
    cleans = {e["name"]: _load(e, "clean_file") for e in _index()}
    true_pairs, false_pairs = [], []
    for e in _index():
        if e["type"] == "clean_control":
            continue
        w = _load(e, "watermarked_file")
        true_pairs.append((e["name"], rm.compare_pair(w, cleans[e["name"]])))
        for other_name, other_clean in cleans.items():
            if other_name == e["name"]:
                continue
            # Fixtures reuse base scenes; a clean sharing the same base
            # scene IS a valid original. False pairs are different scenes.
            inl, _g = rm.pixel_agreement(cleans[e["name"]], other_clean)
            if inl >= 0.90:
                continue
            false_pairs.append((e["name"], other_name,
                                rm.compare_pair(w, other_clean)))
    return true_pairs, false_pairs


def test_replacement_true_pairs_offer(pairs):
    true_pairs, _ = pairs
    missed = [(n, t) for n, t in true_pairs if not t["offer"]]
    assert missed == [], f"true pairs not offered: {missed}"


def test_replacement_false_pairs_never_offer(pairs):
    _, false_pairs = pairs
    bad = [(n, o, f) for n, o, f in false_pairs if f["offer"]]
    assert bad == [], f"false pairs offered: {bad[:5]}"


def test_replacement_match_original_and_aspect():
    from app.watermark import replace_match as rm
    entry = next(e for e in _index()
                 if e["name"] == "c2_corner_badge_a060_facade")
    w = _load(entry, "watermarked_file")
    clean = _load(entry, "clean_file")
    other = _load(next(e for e in _index()
                       if e["name"] == "z3_clean_control_exterior"),
                  "clean_file")
    m = rm.match_original(w, [("other", other), ("mine", clean)])
    assert m["offer"] and m["candidate_id"] == "mine", m
    # Resized + recompressed original still matches.
    small = cv2.resize(clean, None, fx=0.5, fy=0.5,
                       interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
    small = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    m2 = rm.match_original(w, [("small", small)])
    assert m2["offer"], m2
    # Stretched (wrong shape) original is flagged, not offered.
    stretched = cv2.resize(clean, (int(clean.shape[1] * 1.3),
                                   clean.shape[0]))
    m3 = rm.match_original(w, [("stretched", stretched)])
    assert not m3["offer"] and m3["reason"] == "aspect_mismatch", m3


# ----------------------------------------------------------------------
# Enhancement
# ----------------------------------------------------------------------
def test_enhancement_preserves_geometry():
    from app.watermark import enhance as en, replace_match as rm
    entry = next(e for e in _index() if e["name"] == "z1_clean_control_facade")
    img = _load(entry, "clean_file")
    out, applied = en.enhance_image(img)
    assert out.shape == img.shape
    assert "denoise" in applied and "sharpen" in applied
    assert rm.ssim(img, out) >= 0.80
    _inl, gcorr = rm.pixel_agreement(img, out)
    assert gcorr >= 0.85, gcorr
    # All steps off: identity.
    out2, applied2 = en.enhance_image(
        img, {"exif": False, "exposure": False, "denoise": False,
              "sharpen": False})
    assert applied2 == [] and np.array_equal(out2, img)
    # EXIF orientation 6 rotates (dimensions swap), nothing else warps.
    out3, applied3 = en.enhance_image(
        img, {"denoise": False, "sharpen": False, "exposure": False},
        exif_orientation=6)
    assert applied3 == ["exif"]
    assert out3.shape[0] == img.shape[1] and out3.shape[1] == img.shape[0]


def test_enhancement_dark_photo_lifts():
    from app.watermark import enhance as en
    entry = next(e for e in _index() if e["name"] == "z3_clean_control_exterior")
    img = _load(entry, "clean_file")
    dark = np.clip(img.astype(np.float32) * 0.45, 0, 255).astype(np.uint8)
    out, applied = en.enhance_image(
        dark, {"denoise": False, "sharpen": False})
    assert "exposure" in applied
    assert float(np.mean(out)) > float(np.mean(dark))
    assert out.shape == dark.shape
