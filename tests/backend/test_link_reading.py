"""Link-reading upgrade tests: rich structured data, per-field provenance,
image variants, price per-unit/range, split area labels, screenshot OCR."""
import io
from pathlib import Path

import pytest
from PIL import Image

from app import extraction
from app.parser import parse_area, parse_features, parse_price, parse_rooms, parse_text

FIX = Path(__file__).parent / "fixtures"


def vals(result):
    return {k: v["value"] for k, v in result["fields"].items()}


def test_zameen_nextdata_full_coverage():
    r = extraction.extract_from_html(
        (FIX / "zameen-nextdata.html").read_text(),
        "https://www.zameen.com/Property/house-for-sale-dha-1234567.html")
    f = vals(r)
    assert f["price_amount"] == 32500000 and f["price_currency"] == "PKR"
    assert f["price_per_unit"] == "sqft"
    assert f["area_value"] == 5 and f["area_unit"] == "marla"
    assert (f["bedrooms"], f["bathrooms"], f["kitchens"], f["floors"], f["parking"]) == (4, 5, 2, 2, 2)
    assert f["city"] == "Lahore" and f["area_name"] == "DHA Phase 6"
    assert f["address"] == "House 12, Street 5, DHA Phase 6"
    assert f["listing_id"] == "1234567"
    assert f["agent_name"] == "Ali Raza" and f["agency_name"] == "Skyline Properties"
    assert f["agent_phone"] == "03007654321"
    assert f["construction_year"] == 2023
    assert f["latitude"] == 31.47 and f["longitude"] == 74.39
    # 3 photos, largest variants only (no 400x300 / 800x600 duplicates)
    assert r["images"] == ["https://images.example.com/zameen/1234567/1-1600x1200.jpg",
                            "https://images.example.com/zameen/1234567/2-1600x1200.jpg",
                            "https://images.example.com/zameen/1234567/3.jpg?w=1920"]
    # verbatim feature list items survive, canonicalised where known
    assert "Powder Room" in r["features"] and "Imported Fittings" in r["features"]
    assert "CCTV Security" in r["amenities"] and "Near Park" in r["nearby"]
    # agent facts are also in previous_branding for the scrubbing flow
    assert "Ali Raza" in r["previous_branding"]["agent_names"]
    assert "03007654321" in r["previous_branding"]["phones"]


def test_graana_nextdata_area_and_photos():
    r = extraction.extract_from_html(
        (FIX / "graana-nextdata.html").read_text(),
        "https://www.graana.com/property/98765")
    f = vals(r)
    # 1,450 must not be read as 450
    assert f["area_value"] == 1450 and f["area_unit"] == "sqft"
    assert f["price_amount"] == 120000 and f["price_period"] == "month"
    assert f["parking"] == 1 and f["listing_id"] == "98765"
    assert f["agent_name"] == "Sara Khan" and f["agency_name"] == "Capital Homes"
    assert f["agent_phone"] == "03215551234"
    assert "https://cdn.example.com/graana/98765/main.jpg?width=1600" in r["images"]
    assert "https://cdn.example.com/graana/98765/kitchen.jpg" in r["images"]
    assert len(r["images"]) == 3


def test_olx_details_split_area_and_currency():
    r = extraction.extract_from_html(
        (FIX / "olx-details.html").read_text(),
        "https://www.olx.com.pk/item/5-marla-house-iid-99887766")
    f = vals(r)
    assert f["price_amount"] == 24000000 and f["price_currency"] == "PKR"
    assert f["area_value"] == 5 and f["area_unit"] == "marla"  # Area: 5 + Area unit: Marla
    assert f["bedrooms"] == 4 and f["bathrooms"] == 3
    assert f["listing_id"] == "99887766"
    assert f["agent_name"] == "Usman Tariq" and f["agent_phone"] == "03334445566"
    assert r["images"] == ["https://images.example.com/olx/99887766/1-1200x900.jpg",
                            "https://images.example.com/olx/99887766/2.jpg"]
    # "Furnished: No" must not become a Furnished feature
    assert "Furnished" not in r["features"] and "Furnished" not in r["amenities"]
    assert {"label": "Furnished", "value": "No"} in r["extra_specs"]
    # seller card text does not leak into the description
    assert "Show phone number" not in f["description_clean"]


def test_generic_jsonld_graph_and_seller():
    r = extraction.extract_from_html(
        (FIX / "generic-jsonld.html").read_text(), "https://example.com/listing/42")
    f = vals(r)
    assert f["price_amount"] == 65000000 and f["price_currency"] == "PKR"
    assert f["purpose"] == "sale"  # schema.org businessFunction Sell
    assert f["listing_id"] == "VLT-42"
    assert f["agency_name"] == "Valencia Estates" and f["agent_phone"] == "03219998887"
    assert f["construction_year"] == 2021
    assert f["area_value"] == 5445 and f["area_unit"] == "sqft"
    assert "https://example.com/villa/pool.jpg" in r["images"]  # JSON-LD photo key
    assert "Swimming Pool" in r["amenities"] and "Home Theatre" in r["amenities"]


def test_per_field_provenance_kinds():
    r = extraction.extract_from_html(
        (FIX / "generic-jsonld.html").read_text(), "https://example.com/listing/42")
    srcs = {k: v["source"] for k, v in r["fields"].items()}
    assert srcs["price_amount"] == "json-ld"
    assert srcs["title"] in ("meta", "dom", "json-ld")
    assert set(srcs.values()) <= {"json-ld", "embedded-json", "microdata", "meta", "dom", "text", "url"}
    assert r["extraction"]["provenance"].get("json-ld", 0) >= 3
    r2 = extraction.extract_from_html(
        (FIX / "graana-nextdata.html").read_text(), "https://www.graana.com/property/98765")
    assert r2["extraction"]["method"] == "paste_html"


def test_price_per_unit_and_range():
    p = parse_price("PKR 3.25 Crore. PKR 23,874 per Sq. Ft.")
    assert p["amount"] == 32500000 and p["per_unit"] == "sqft"
    p = parse_price("Demand PKR 1.2 - 1.5 Crore")
    assert p["amount"] == 12000000 and p["range_max"] == 15000000
    r = parse_text("Plot for sale. Price: PKR 1.2 - 1.5 Crore. 5 marla in Lahore.")
    assert any("range" in w for w in r["warnings"])
    # a per-unit rate alone is kept as a rate, not silently dropped
    p = parse_price("PKR 12,500 per marla")
    assert p["amount"] == 12500 and p["per_unit"] == "marla"


def test_area_comma_and_combined():
    assert parse_area("Area: 1,450 Sq. Ft.")["value"] == 1450
    a = parse_area("1 kanal 5 marla house")
    assert a["unit"] == "kanal" and a["value"] == 1.25
    a = parse_area("5 marla 100 sq ft covered")
    assert a["unit"] == "marla" and abs(a["value"] - (5 + 100 / 272.25)) < 0.01


def test_rooms_compact_and_ground_plus():
    assert parse_rooms("3BHK flat for rent")["bedrooms"][0] == 3
    assert parse_rooms("Ground + 1 house")["floors"][0] == 2
    assert parse_rooms("G+2 building")["floors"][0] == 3


def test_feature_negation():
    assert "Furnished" not in parse_features("Furnished: No\n3 bedrooms")
    assert "Furnished" not in parse_features("Unfurnished apartment")
    assert "Furnished" in parse_features("Fully furnished apartment")
    assert "Gym" not in parse_features("No gym in building")


def test_text_agent_and_listing_id():
    r = parse_text("5 Marla House for Sale in Lahore\nListing ID: ABC-123\n"
                   "Agent: Ali Raza\nAgency: Skyline Properties\nCall: 0300-7654321\n"
                   "Price: PKR 2 Crore\n3 bedrooms")
    f = vals(r)
    assert f["listing_id"] == "ABC-123"
    assert f["agent_name"] == "Ali Raza" and f["agency_name"] == "Skyline Properties"
    assert f["agent_phone"] == "03007654321"


def test_text_split_area_labels():
    r = parse_text("House for sale in Lahore\nArea unit: Marla\nArea: 5\nPrice: PKR 2 Crore")
    f = vals(r)
    assert f["area_value"] == 5 and f["area_unit"] == "marla"
    assert f.get("area_name") != "5"


def test_image_variant_dedupe():
    html = """<html><body><h1>House with photos for sale</h1>
    <img src="https://example.com/p/1-300x225.jpg">
    <img src="https://example.com/p/1-1200x900.jpg">
    <img src="https://example.com/p/2.jpg?w=400">
    <img src="https://example.com/p/2.jpg?w=1600">
    <img src="https://example.com/p/3.jpg">
    </body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/l")
    assert r["images"] == ["https://example.com/p/1-1200x900.jpg",
                            "https://example.com/p/2.jpg?w=1600",
                            "https://example.com/p/3.jpg"]


def test_missing_fields_stay_missing_with_fallbacks():
    r = extraction.extract_from_html(
        "<html><body><h1>A house somewhere</h1><p>Some text about a house.</p></body></html>",
        "https://example.com/x")
    assert "price_amount" in r["extraction"]["missing"]
    assert "price_amount" not in r["fields"]
    assert r["extraction"]["status"] in ("partial", "manual_review")
    assert "manual" in r["extraction"]["fallbacks"]


def test_screenshot_ocr_text_path():
    buf = io.BytesIO(); Image.new("RGB", (800, 600), (240, 240, 240)).save(buf, "PNG")
    text = ("5 Marla House for Sale in DHA Lahore\nPrice: PKR 1.5 Crore\n"
            "3 bedrooms, 2 bathrooms, garden and solar system.")
    r = extraction.extract_from_screenshot(buf.getvalue(), ocr_text=text)
    f = vals(r)
    assert f["price_amount"] == 15000000 and f["bedrooms"] == 3
    assert r["fields"]["price_amount"]["source"] == "screenshot_ocr"
    assert r["extraction"]["method"] == "screenshot_ocr"
    assert any("screenshot" in w.lower() for w in r["warnings"])


def test_screenshot_ocr_unavailable_is_honest(monkeypatch):
    buf = io.BytesIO(); Image.new("RGB", (800, 600), (240, 240, 240)).save(buf, "PNG")
    import shutil as _sh
    monkeypatch.setattr(_sh, "which", lambda *_: None)
    with pytest.raises(extraction.FetchError) as e:
        extraction.extract_from_screenshot(buf.getvalue())
    assert e.value.code in ("ocr_unavailable", "ocr_empty")
    assert "paste" in e.value.fix.lower() or "hand" in e.value.fix.lower()


def test_screenshot_endpoint_and_upload_routing(client):
    from conftest import register
    headers, _ = register(client, "ShotOrg")
    buf = io.BytesIO(); Image.new("RGB", (800, 600), (240, 240, 240)).save(buf, "PNG")
    data = buf.getvalue()
    text = "5 Marla House for Sale in DHA Lahore. Price PKR 1.5 Crore. 3 bedrooms, 2 bathrooms."
    r = client.post("/api/extract/screenshot", headers=headers,
                    files={"file": ("shot.png", data, "image/png")},
                    data={"ocr_text": text})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert prop["fields"]["price_amount"]["value"] == 15000000
    assert prop["extraction"]["method"] == "screenshot_ocr"
    # same screenshot via the generic upload box is routed to OCR too
    r = client.post("/api/extract/upload-html", headers=headers,
                    files={"file": ("shot.png", data, "image/png")})
    assert r.status_code in (200, 422), r.text  # 422 when no OCR engine on this machine
    if r.status_code == 422:
        assert r.json()["code"] in ("ocr_unavailable", "ocr_empty")
        assert r.json()["fix"]
