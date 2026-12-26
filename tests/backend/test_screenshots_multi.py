"""Multi-screenshot import: several screenshots of ONE listing, each OCR'd
on-device, parsed separately and merged into Check details.

Merge rules under test: first non-empty field wins, longest description
wins, lists union, differing later values are flagged as conflicts (never
silently used), and missing details stay missing (never invented).
"""
import pytest

from app import extraction
from conftest import register

SHOT_TOP = ("5 Marla House for Sale in DHA Lahore\n"
            "Price: PKR 1.5 Crore\n"
            "3 bedrooms\n"
            "Description: A sunny house.")
SHOT_MIDDLE = ("Bedrooms: 3\n"
               "Bathrooms: 2\n"
               "Kitchens: 1\n"
               "Description: A sunny corner house near the park with a wide "
               "road, full sunlight all day and a quiet family street.")
SHOT_BOTTOM = ("Features:\n"
               "- Solar system\n"
               "- Servant quarter\n"
               "Agent: Ali Raza\n"
               "Phone: 0300 1234567")


def vals(result):
    return {k: v["value"] for k, v in result["fields"].items()}


def test_merge_fills_gaps_from_later_screenshots():
    r = extraction.extract_from_screenshots([SHOT_TOP, SHOT_MIDDLE, SHOT_BOTTOM])
    f = vals(r)
    assert f["price_amount"] == 15000000
    assert f["bedrooms"] == 3 and f["bathrooms"] == 2 and f["kitchens"] == 1
    assert f["city"] == "Lahore"
    assert r["extraction"]["method"] == "screenshot_ocr"
    assert all(v["source"] == "screenshot_ocr" for v in r["fields"].values())
    assert any("3 screenshot" in w for w in r["warnings"])
    feats = " ".join(r["features"]).lower()
    assert "solar" in feats and "servant" in feats


def test_longest_description_wins():
    r = extraction.extract_from_screenshots([SHOT_TOP, SHOT_MIDDLE])
    desc = vals(r)["description_clean"]
    assert "quiet family street" in desc
    # Order does not matter for the description: longest still wins.
    r2 = extraction.extract_from_screenshots([SHOT_MIDDLE, SHOT_TOP])
    assert vals(r2)["description_clean"] == desc


def test_first_non_empty_wins_and_conflict_is_flagged():
    later = "Price: PKR 1.6 Crore\nBedrooms: 4"
    r = extraction.extract_from_screenshots([SHOT_TOP, later])
    f = vals(r)
    assert f["price_amount"] == 15000000  # first screenshot wins
    assert f["bedrooms"] == 3
    conflict_fields = {c["field"] for c in r["conflicts"]}
    assert "price_amount" in conflict_fields
    assert "bedrooms" in conflict_fields
    assert r["extraction"]["status"] == "manual_review"


def test_same_area_in_different_units_is_not_a_conflict():
    a = "10 Marla plot for sale in DHA Lahore. Price PKR 2 Crore."
    b = "Area: 2723 sq ft\nBathrooms: 1"
    r = extraction.extract_from_screenshots([a, b])
    assert not any(c["field"] == "area_value" for c in r["conflicts"])
    c = "Area: 20 Marla\nBathrooms: 1"
    r2 = extraction.extract_from_screenshots([a, c])
    assert any(x["field"] == "area_value" for x in r2["conflicts"])
    assert vals(r2)["area_value"] == 10  # first wins


def test_missing_details_stay_missing_never_invented():
    r = extraction.extract_from_screenshots([SHOT_TOP])
    f = vals(r)
    assert "bathrooms" not in f and "kitchens" not in f
    assert "bathrooms" in r["extraction"]["missing"]


def test_empty_and_garbage_screenshots_fail_honestly():
    for texts in ([], ["", "   "], ["x"]):
        with pytest.raises(extraction.FetchError) as e:
            extraction.extract_from_screenshots(texts)
        assert e.value.code == "ocr_empty"
        assert e.value.fix


def test_description_only_screenshot_still_contributes():
    prose = ("Description: This well-kept family home sits on a quiet "
             "street near schools, markets and the main boulevard, with "
             "bright rooms and a small garden at the back of the house.")
    r = extraction.extract_from_screenshots([SHOT_TOP, prose])
    assert "small garden" in vals(r)["description_clean"]


def test_merge_helper_directly():
    def fld(v):
        return {"value": v, "source": "screenshot_ocr", "confidence": 0.8}
    fields, candidates = extraction.merge_screenshot_fields([
        {"price_amount": fld(100), "city": fld(""), "description_clean": fld("short")},
        {"price_amount": fld(200), "city": fld("Lahore"),
         "description_clean": fld("a much longer description here")},
        {"description_clean": fld("mid length desc")},
    ])
    assert fields["price_amount"]["value"] == 100
    assert fields["city"]["value"] == "Lahore"  # empty first value skipped
    assert fields["description_clean"]["value"] == "a much longer description here"
    assert candidates["price_amount"] == [100, 200]


def test_screenshots_endpoint_merges_into_one_property(client):
    headers, _ = register(client, "MultiShotOrg")
    r = client.post("/api/extract/screenshots", headers=headers, json={
        "ocr_texts": [SHOT_TOP, SHOT_MIDDLE, SHOT_BOTTOM]})
    assert r.status_code == 200, r.text
    body = r.json()
    prop = body["property"]
    assert prop["fields"]["price_amount"]["value"] == 15000000
    assert prop["fields"]["bathrooms"]["value"] == 2
    assert prop["fields"]["price_amount"]["source"] == "screenshot_ocr"
    assert prop["extraction"]["method"] == "screenshot_ocr"
    assert body["screenshots"] == {"count": 3, "used": 3}


def test_screenshots_endpoint_rejects_empty_and_too_many(client):
    headers, _ = register(client, "MultiShotCapOrg")
    r = client.post("/api/extract/screenshots", headers=headers,
                    json={"ocr_texts": []})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "ocr_empty"
    r = client.post("/api/extract/screenshots", headers=headers,
                    json={"ocr_texts": [SHOT_TOP] * 13})
    assert r.status_code == 413, r.text
    r = client.post("/api/extract/screenshots", json={"ocr_texts": [SHOT_TOP]})
    assert r.status_code == 401, r.text
