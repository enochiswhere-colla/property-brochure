"""Audit fixes: manual-entry validation mirrored on the server.

extract_manual and patch_property must reject a too-short title,
non-positive price/area, and non-whole or negative room counts, while
accepting natural price writing ("2.5 crore", "85 lakh") and the manual
form's price period / covered area / features-amenities-nearby inputs.
"""
import pytest
from conftest import register


def _manual(client, h, fields, **kw):
    return client.post("/api/extract/manual", headers=h,
                       json={"fields": fields, **kw})


def _make(client, h):
    r = _manual(client, h, {"title": "5 Marla House", "price_amount": 25000000,
                            "area_value": 5, "area_unit": "marla",
                            "bedrooms": 4})
    assert r.status_code == 200, r.text
    return r.json()["property"]


def test_manual_accepts_crore_lakh_and_new_fields(client):
    h, _ = register(client, "ManualOk")
    r = _manual(client, h, {
        "title": "  Corner House  ", "price_amount": "2.5 crore",
        "price_currency": "PKR", "price_period": "month",
        "area_value": 10, "area_unit": "marla",
        "covered_area": 1800, "covered_area_unit": "sqft",
        "bedrooms": 0, "parking": 2},
        features=["Garden"], amenities=["Gym"], nearby=["Park"])
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    f = prop["fields"]
    assert f["title"]["value"] == "Corner House"
    assert f["price_amount"]["value"] == 25000000
    assert f["price_period"]["value"] == "month"
    assert f["covered_area"]["value"] == 1800
    assert f["covered_area_unit"]["value"] == "sqft"
    assert f["bedrooms"]["value"] == 0
    assert [x["value"] for x in prop["amenities"]] == ["Gym"]
    assert [x["value"] for x in prop["nearby"]] == ["Park"]

    r = _manual(client, h, {"title": "Small House", "price_amount": "85 lakh"})
    assert r.status_code == 200, r.text
    assert r.json()["property"]["fields"]["price_amount"]["value"] == 8500000


@pytest.mark.parametrize("fields", [
    {},                                            # title missing
    {"title": "ab"},                               # title too short
    {"title": "  ab  "},                           # trimmed title too short
    {"title": "   "},                              # title blank
    {"title": "House", "price_amount": 0},
    {"title": "House", "price_amount": -5000},
    {"title": "House", "price_amount": "abc"},
    {"title": "House", "price_amount": "2.5 million"},
    {"title": "House", "price_amount": True},
    {"title": "House", "area_value": 0},
    {"title": "House", "area_value": -5},
    {"title": "House", "covered_area": 0},
    {"title": "House", "bedrooms": -1},
    {"title": "House", "bedrooms": 2.5},
    {"title": "House", "bathrooms": "two"},
    {"title": "House", "floors": 1.5},
    {"title": "House", "parking": 1001},
    {"title": "House", "construction_year": 1700},
    {"title": "House", "latitude": 91},
    {"title": "House", "longitude": -181},
])
def test_manual_rejects_out_of_range(client, fields):
    h, _ = register(client, "ManualBad")
    r = _manual(client, h, fields)
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "validation"


@pytest.mark.parametrize("patch", [
    {"title": "ab"},
    {"price_amount": 0},
    {"price_amount": -1},
    {"price_amount": "lots"},
    {"area_value": 0},
    {"covered_area": -10},
    {"bedrooms": -1},
    {"bedrooms": 2.5},
    {"kitchens": "many"},
    {"parking": 1001},
    {"construction_year": 2200},
    {"latitude": -91},
])
def test_patch_rejects_out_of_range(client, patch):
    h, _ = register(client, "PatchBad")
    prop = _make(client, h)
    r = client.patch(f"/api/properties/{prop['id']}", headers=h,
                     json={"fields": patch})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "validation"


def test_patch_accepts_natural_price_zero_rooms_and_clearing(client):
    h, _ = register(client, "PatchOk")
    prop = _make(client, h)
    r = client.patch(f"/api/properties/{prop['id']}", headers=h, json={
        "fields": {"price_amount": {"value": "85 lakh"},
                   "bedrooms": {"value": 0},
                   "title": {"value": "  Renamed House  "}}})
    assert r.status_code == 200, r.text
    f = r.json()["fields"]
    assert f["price_amount"]["value"] == 8500000
    assert f["bedrooms"]["value"] == 0
    assert f["title"]["value"] == "Renamed House"
    # Clearing a field (Reject in Check details) stays allowed.
    r = client.patch(f"/api/properties/{prop['id']}", headers=h,
                     json={"fields": {"price_amount": {"value": ""}}})
    assert r.status_code == 200, r.text
