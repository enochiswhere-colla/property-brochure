"""v3.2 fix-round regressions: plain-div description, Plots category
normalisation, Roman Urdu purpose/floors/currency. Verbatim-only: every
expected value is stated in the input text."""
from app.parser import parse_price, parse_rooms, parse_text
from app.extraction import extract_from_html

DESC = ("This well kept family home sits on a quiet street near the main "
        "park and the bazaar. It has a bright drawing room, a large "
        "kitchen with marble counters, and a sunny terrace that catches "
        "the evening breeze. Water, gas and electricity are all connected "
        "and the street is fully paved with a new sewerage line.")


def _desc(html):
    r = extract_from_html(html, "https://example.com/listing/42")
    return str((r["fields"].get("description_clean") or {}).get("value") or "")


def test_description_in_class_div_without_paragraph():
    html = ("<html><head><title>5 Marla House for Sale in Lahore</title></head>"
            "<body><h1>5 Marla House for Sale in Lahore</h1>"
            f'<div class="property-description">{DESC}</div>'
            "</body></html>")
    assert "quiet street" in _desc(html)


def test_description_in_plain_leaf_div():
    html = ("<html><head><title>5 Marla House for Sale in Lahore</title></head>"
            "<body><h1>5 Marla House for Sale in Lahore</h1>"
            f"<div>{DESC}</div>"
            "</body></html>")
    assert "quiet street" in _desc(html)


def test_similar_listings_div_is_not_the_description():
    html = ("<html><head><title>5 Marla House for Sale in Lahore</title></head>"
            "<body><h1>5 Marla House for Sale in Lahore</h1>"
            '<div class="similar-listings"><div>' + DESC + "</div></div>"
            "</body></html>")
    assert "quiet street" not in _desc(html)


def test_spec_grid_div_is_not_the_description():
    grid = ("Bedrooms: 4 Bathrooms: 3 Price: PKR 2 Crore Area: 5 Marla "
            "Type: House Purpose: Sale. " + DESC)
    html = ("<html><head><title>House</title></head><body>"
            "<h1>5 Marla House for Sale in Lahore</h1>"
            f'<div class="description">{grid}</div>'
            "</body></html>")
    assert "quiet street" not in _desc(html)


def test_plots_category_normalised():
    r = parse_text("Plots for sale in DHA Lahore. 10 marla. PKR 1.5 crore.")
    assert r["fields"]["category"]["value"] == "plot"
    r = parse_text("Type: Plots\nLocation: DHA, Lahore\nArea: 10 marla")
    assert r["fields"]["category"]["value"] == "plot"
    # Plots have no bedrooms to miss.
    from app.parser import missing_fields
    assert "bedrooms" not in missing_fields(r["fields"])


def test_roman_urdu_purpose():
    r = parse_text("5 marla plot baraye farokht hai, DHA Lahore. "
                   "Qeemat 85 lakh rupay.")
    assert r["fields"]["purpose"]["value"] == "sale"
    r = parse_text("2 bedroom flat baraye kiraya, Gulberg Lahore. "
                   "Kiraya 45000 rupay mahana.")
    assert r["fields"]["purpose"]["value"] == "rent"


def test_roman_urdu_floors_manzil():
    assert parse_rooms("yeh ghar 2 manzil hai")["floors"][0] == 2
    assert parse_rooms("Manzil: 3")["floors"][0] == 3


def test_roman_urdu_rupay_currency():
    p = parse_price("Qeemat: 85 lakh rupay")
    assert p and p["amount"] == 8500000 and p["currency"] == "PKR", p
    p = parse_price("Demand 15000000 rupay")
    assert p and p["amount"] == 15000000 and p["currency"] == "PKR", p
    p = parse_price("rupay 45000 mahana")
    assert p and p["amount"] == 45000 and p["currency"] == "PKR", p


# --- watermark auto-clean regressions (v3.2) ---
# Root causes fixed: sun/cloud scene shapes verified as badges,
# opaque plate bodies shrunk away by alpha-evidence refinement,
# banner strip evicted by an overlapping band region, suspect
# whiteness repainting a far cloud, weak architecture probes
# blocking a clean verdict.

def _decode(data):
    import cv2
    import numpy as np
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def test_clean_scene_with_sun_and_cloud_not_detected():
    from test_watermark_integration import clean_bytes
    from app.watermark.autodetect import detect_watermark_mask
    from app.watermark.classify import classify_image
    # Uploads are recompressed JPEG q88; that form triggered
    # diagonal-band false text on roofline/horizon rows.
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.open(io.BytesIO(clean_bytes())).convert("RGB").save(
        buf, "JPEG", quality=88, optimize=True)
    img = _decode(buf.getvalue())
    det = detect_watermark_mask(img)
    assert not det.detected, det.regions
    cls = classify_image(img, det)
    assert cls["status"] == "clean", cls


def test_corner_badge_plate_detected_and_verified():
    from test_watermark_integration import corner_logo_bytes
    from app.watermark.autodetect import detect_watermark_mask
    from app.watermark.classify import classify_image
    img = _decode(corner_logo_bytes())
    det = detect_watermark_mask(img)
    assert det.detected
    plates = [r for r in det.regions if r.fill_box]
    assert plates, det.regions
    cls = classify_image(img, det)
    assert cls["status"] == "watermarked", cls
    assert cls["evidence"]["verified_regions"], cls


def test_banner_strip_region_retained():
    from test_watermark_integration import banner_bytes
    from app.watermark.autodetect import detect_watermark_mask
    img = _decode(banner_bytes())
    det = detect_watermark_mask(img)
    strips = [r for r in det.regions
              if r.fill_box and r.w >= 0.9 * img.shape[1]]
    assert strips, det.regions
