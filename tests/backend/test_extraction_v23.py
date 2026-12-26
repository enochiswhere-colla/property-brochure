"""v2.3 extraction regression tests.

Each test pins a gap reproduced against the v2.2 code during the v2.3
diagnosis (wrong room counts, negation leaks, dropped bare rent prices,
false area conflicts, photo-variant duplicates, description truncation).
The no-invention rule holds throughout: missing stays missing, currency
is never assumed, negated features never appear.
"""
from pathlib import Path

from app import extraction, parser

FIX = Path(__file__).parent / "fixtures"


def fields_of(html, url=""):
    return extraction.extract_from_html(html, url)["fields"]


def val(fields, name):
    f = fields.get(name) or {}
    return f.get("value")


# --- G1: room-count adjacency -------------------------------------------
def test_bedrooms_bathrooms_adjacency():
    rooms = parser.parse_rooms("Bedrooms 3 Bathrooms 2")
    assert rooms["bedrooms"][0] == 3
    assert rooms["bathrooms"][0] == 2


def test_plus_bedrooms_reads_first_component():
    rooms = parser.parse_rooms("4+1 bedrooms")
    assert rooms["bedrooms"][0] == 4


# --- G2: negation --------------------------------------------------------
def test_not_available_is_not_a_feature():
    assert "Swimming Pool" not in parser.parse_features("Swimming Pool: Not available")
    assert "Gym" not in parser.parse_features("Gym is not available")
    assert "Swimming Pool" not in parser.parse_features("No sign of a pool")
    assert "Furnished" not in parser.parse_features("Semi-furnished apartment")


def test_canonical_feature_drops_negated_labels():
    assert parser.canonical_feature("Furnished: No") == ""
    assert parser.canonical_feature("Pool: Not available") == ""
    assert parser.canonical_feature("Furnished") == "Furnished"


def test_dom_feature_list_negation_leak():
    html = """<html><body><h1>House for sale in Lahore</h1>
    <ul class="features"><li>Furnished: No</li><li>Pool: Not available</li>
    <li>Garden</li></ul></body></html>"""
    r = extraction.extract_from_html(html, "")
    all_feats = r["features"] + r["amenities"] + r["nearby"]
    assert "Furnished: No" not in all_feats
    assert "Swimming Pool" not in all_feats
    assert "Garden" in all_feats


# --- G3: floors semantics via DOM ---------------------------------------
def test_dom_ground_plus_one_floors():
    html = """<html><body><h1>House</h1><table>
    <tr><td>Floors</td><td>Ground + 1</td></tr></table></body></html>"""
    assert val(fields_of(html), "floors") == 2
    html2 = """<html><body><h1>House</h1><table>
    <tr><td>Floors</td><td>G+2</td></tr></table></body></html>"""
    assert val(fields_of(html2), "floors") == 3


# --- G4: label-newline-value grids (paste / OCR) ------------------------
def test_label_newline_value_grid():
    r = parser.parse_text(
        "House for sale in Lahore\nBedrooms\n4\nBathrooms\n3\nKitchens\n2\n"
        "Price: PKR 25,000,000\nArea: 10 Marla")
    assert r["fields"]["bedrooms"]["value"] == 4
    assert r["fields"]["bathrooms"]["value"] == 3
    assert r["fields"]["kitchens"]["value"] == 2


# --- G5: value-first stat chips ------------------------------------------
def test_value_first_stat_chips():
    html = """<html><body><h1>House for sale</h1><ul>
    <li><span>4</span> Bedrooms</li><li>3 Bathrooms</li></ul></body></html>"""
    f = fields_of(html)
    assert val(f, "bedrooms") == 4
    assert val(f, "bathrooms") == 3


# --- G6: bare rent price ---------------------------------------------------
def test_bare_rent_price():
    p = parser.parse_price("Apartment for rent, 85,000 per month")
    assert p and p["amount"] == 85000 and p["period"] == "month"
    assert p["currency"] is None  # never invented
    p = parser.parse_price("Rent 85,000/month")
    assert p and p["amount"] == 85000


# --- G7: description completeness -----------------------------------------
def test_short_paragraph_description_kept():
    html = """<html><body><h1>House</h1>
    <p>Ideal location near the main road.</p>
    <p>Sunny rooms with a small garden.</p>
    <p>Ready to move in today.</p></body></html>"""
    f = fields_of(html)
    desc = val(f, "description_clean") or ""
    assert "Ideal location" in desc and "Ready to move" in desc


def test_long_structured_description_not_replaced_by_short_section():
    long_desc = " ".join(["A spacious family home with bright rooms."] * 30)
    html = f"""<html><head><script type="application/ld+json">
    {{"@type":"House","description":"{long_desc}"}}</script></head>
    <body><h1>House</h1><h2>Description</h2><p>Short teaser text here.</p>
    </body></html>"""
    f = fields_of(html)
    assert len(val(f, "description_clean") or "") > 500


# --- G8: unit-aware conflicts + covered area ------------------------------
def test_same_area_different_units_no_false_conflict():
    html = (FIX / "generic-jsonld.html").read_text()
    r = extraction.extract_from_html(html, "")
    area_conflicts = [c for c in r["conflicts"] if c["field"] == "area_value"]
    assert area_conflicts == [], r["conflicts"]


def test_covered_area_is_its_own_field():
    html = """<html><body><h1>House</h1><table>
    <tr><td>Plot Area</td><td>1 Kanal</td></tr>
    <tr><td>Covered Area</td><td>6,200 sq ft</td></tr></table></body></html>"""
    r = extraction.extract_from_html(html, "")
    f = r["fields"]
    assert val(f, "area_value") == 1 and val(f, "area_unit") == "kanal"
    assert val(f, "covered_area") == 6200 and val(f, "covered_area_unit") == "sqft"
    assert [c for c in r["conflicts"] if c["field"] == "area_value"] == []


def test_bare_covered_area_surfaces_as_extra_spec():
    r = parser.parse_text("House\nCovered Area: 2000\nArea: 5 Marla")
    assert "covered_area" not in r["fields"]
    assert any(s["label"] == "Covered Area" for s in r["extra_specs"])


# --- G9: photo variant dedupe ---------------------------------------------
def test_photo_variant_dedupe_shapes():
    cands = [
        ("https://cdn.example.com/photos/a-400.jpg", 0),
        ("https://cdn.example.com/photos/a-1600.jpg", 0),
        ("https://cdn.example.com/photos/a.jpg", 0),
        ("https://cdn.example.com/400x300/b.jpg", 0),
        ("https://cdn.example.com/1600x1200/b.jpg", 0),
        ("https://cdn.example.com/cdn-cgi/image/width=400/photos/c.jpg", 0),
        ("https://cdn.example.com/cdn-cgi/image/width=1600/photos/c.jpg", 0),
        ("https://cdn.example.com/photos/d-thumb.jpg", 0),
        ("https://cdn.example.com/photos/d.jpg", 0),
    ]
    out = extraction._dedupe_image_variants(cands)
    assert len(out) == 4, out
    assert "https://cdn.example.com/photos/a-1600.jpg" in out
    assert "https://cdn.example.com/photos/d.jpg" in out


def test_gallery_images_structured_key_and_data_lazy():
    html = """<html><head><script type="application/ld+json">
    {"@type":"House","galleryImages":["https://cdn.example.com/g1.jpg"]}
    </script></head><body><h1>House</h1>
    <img data-lazy="https://cdn.example.com/lazy1.jpg" src="https://cdn.example.com/px.jpg">
    </body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/listing/1")
    assert any("g1.jpg" in u for u in r["images"]), r["images"]
    assert any("lazy1.jpg" in u for u in r["images"]), r["images"]


def test_cid_sources_skipped():
    html = """<html><body><h1>House</h1>
    <img src="cid:photo1"><img src="https://cdn.example.com/real.jpg">
    </body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/listing/1")
    assert not any(u.startswith("cid:") for u in r["images"])


# --- G10/G11/G12/G14/G16 ---------------------------------------------------
def test_area_combo_separators_and_gaj():
    a = parser.parse_area("1 kanal, 5 marla")
    assert a and a["value"] == 1.25 and a["unit"] == "kanal"
    a = parser.parse_area("1 kanal & 5 marla")
    assert a and a["value"] == 1.25
    a = parser.parse_area("120 gaj plot")
    assert a and a["unit"] == "sqyd" and a["value"] == 120


def test_dotted_unit_not_area_name():
    r = parser.parse_text("House\nArea: 1,450 Sq. Ft.")
    assert r["fields"]["area_value"]["value"] == 1450
    assert r["fields"].get("area_name", {}).get("value") != "1,450 Sq. Ft"


def test_city_beyond_short_list():
    r = parser.parse_text("House for sale in Sahiwal with 4 bedrooms")
    assert r["fields"]["city"]["value"] == "Sahiwal"
    r = parser.parse_text("Location: Model City, Chakwal\nPrice: PKR 9,000,000")
    assert r["fields"]["city"]["value"] == "Chakwal"


def test_listing_id_not_in_description():
    desc = parser.description_from_paste(
        "Beautiful house near park.\nListing ID: 1234567\nCall for visit.")
    assert "1234567" not in desc


def test_near_school_and_market():
    feats = parser.parse_features("Located near school and market, quiet street")
    assert "Near School" in feats and "Near Market" in feats


# --- G13: sparse structured area -------------------------------------------
def test_sparse_jsonld_area_size():
    html = """<html><head><script type="application/ld+json">
    {"@type":"House","name":"House","areaSize":1450,"areaUnit":"Sq. Ft."}
    </script></head><body><h1>House</h1></body></html>"""
    f = fields_of(html)
    assert val(f, "area_value") == 1450 and val(f, "area_unit") == "sqft"


# --- Fixture majority-fill (the prompt's acceptance bar) -------------------
def test_fixtures_fill_majority_of_stated_fields():
    expectations = {
        "zameen-nextdata.html": ["price_amount", "price_currency", "city",
                                 "area_name", "bedrooms", "bathrooms",
                                 "area_value", "category", "purpose",
                                 "description_clean", "agent_name",
                                 "agent_phone", "listing_id"],
        "graana-nextdata.html": ["price_amount", "city", "bedrooms",
                                 "bathrooms", "area_value", "category",
                                 "purpose", "agent_name", "listing_id"],
        "olx-details.html": ["price_amount", "city", "bedrooms", "bathrooms",
                             "area_value", "category", "agent_name",
                             "agent_phone", "listing_id"],
        "generic-jsonld.html": ["price_amount", "city", "bedrooms",
                                "bathrooms", "area_value", "description_clean",
                                "listing_id"],
    }
    for name, wanted in expectations.items():
        r = extraction.extract_from_html((FIX / name).read_text(), "")
        missing = [k for k in wanted if val(r["fields"], k) in (None, "")]
        assert missing == [], f"{name} missing {missing}"
        assert r["completeness"] >= 0.8, (name, r["completeness"])
