"""Agent A: merging sources (link/capture/screenshot/manual) must never
erase an existing non-empty value; every field keeps
value/source/confidence/conflicts; images keep
file/source/type/order/rights through a merge."""
import copy

from app import source_merge as sm
from app.utils import field


def bundle(method, fields, **kw):
    raw = {"fields": fields}
    raw.update(kw)
    return sm.normalize_bundle(raw, method=method,
                               source_url=kw.get("source_url", ""))


# ---------- shared format ----------

def test_normalize_bare_and_dict_fields_to_shared_format():
    b = bundle("manual", {"title": "  5 Marla House ",
                          "bedrooms": field(5, "dom", "https://x.example/1", 0.9)})
    t = b["fields"]["title"]
    assert t["value"] == "5 Marla House"
    assert t["source"] == "manual" and t["method"] == "manual"
    assert t["confidence"] == 1.0 and t["verified_by_user"] is True
    assert t["conflicts"] == []
    bed = b["fields"]["bedrooms"]
    assert bed["value"] == 5 and bed["source"] == "dom"
    assert bed["source_ref"] == "https://x.example/1"
    assert bed["confidence"] == 0.9 and bed["method"] == "manual"


def test_method_aliases_normalize():
    for alias, canon in [("url", "url"), ("link", "url"),
                         ("bookmarklet_capture", "capture"),
                         ("extension_capture", "capture"),
                         ("screenshot_ocr", "screenshot"),
                         ("paste_html", "paste"), ("upload_html", "upload"),
                         ("in_app_browser", "in_app_browser")]:
        assert sm.normalize_method(alias) == canon


def test_empty_values_are_not_fields_and_zero_is_a_value():
    b = bundle("url", {"title": "  ", "city": None, "parking": 0})
    assert "title" not in b["fields"] and "city" not in b["fields"]
    assert b["fields"]["parking"]["value"] == 0


# ---------- never erase ----------

def test_merge_fills_gaps_and_never_erases_existing():
    link = bundle("url", {"title": field("House A", "dom", "u", 0.9),
                          "price_amount": field(27500000, "dom", "u", 0.9)})
    shot = bundle("screenshot",
                  {"title": field("", "screenshot_ocr", "", 0.6),
                   "bedrooms": field(5, "screenshot_ocr", "", 0.7),
                   "price_amount": field(47000000, "screenshot_ocr", "", 0.6)})
    out = sm.merge_bundles(link, shot)
    assert out["fields"]["title"]["value"] == "House A"
    assert out["fields"]["bedrooms"]["value"] == 5
    assert out["fields"]["bedrooms"]["method"] == "screenshot"
    # Differing price: existing stays primary, incoming is kept as a
    # conflict alternative with its provenance, and blocks the PDF gate.
    price = out["fields"]["price_amount"]
    assert price["value"] == 27500000
    assert [c["value"] for c in price["conflicts"]] == [47000000]
    assert price["conflicts"][0]["source"] == "screenshot_ocr"
    top = {c["field"]: c for c in out["conflicts"]}
    assert top["price_amount"]["blocking"] is True
    assert set(top["price_amount"]["values"]) == {"27500000", "47000000"}
    assert out["merge_report"]["added_fields"] == ["bedrooms"]
    assert out["merge_report"]["conflict_fields"] == ["price_amount"]


def test_equal_values_merge_without_conflict_and_keep_provenance():
    a = bundle("url", {"city": field("Lahore", "dom", "u", 0.9),
                       "bedrooms": field(5, "dom", "u", 0.9)})
    b = bundle("capture", {"city": field(" lahore ", "dom", "u", 0.85),
                           "bedrooms": field("5", "text", "u", 0.8)})
    out = sm.merge_bundles(a, b)
    assert out["conflicts"] == []
    assert out["fields"]["city"]["value"] == "Lahore"


def test_manual_verified_wins_over_unverified_but_not_over_verified():
    link = bundle("url", {"bedrooms": field(2, "dom", "u", 0.98)})
    manual = bundle("manual", {"bedrooms": 5})
    out = sm.merge_bundles(link, manual)
    assert out["fields"]["bedrooms"]["value"] == 5
    assert out["fields"]["bedrooms"]["verified_by_user"] is True
    # The replaced unverified value is preserved, not erased.
    assert [c["value"] for c in out["fields"]["bedrooms"]["conflicts"]] == [2]

    out2 = sm.merge_bundles(out, bundle("manual", {"bedrooms": 6}))
    assert out2["fields"]["bedrooms"]["value"] == 5  # first verified kept
    assert 6 in [c["value"] for c in out2["fields"]["bedrooms"]["conflicts"]]


def test_unverified_never_replaces_verified():
    manual = bundle("manual", {"price_amount": 27500000})
    cap = bundle("capture",
                 {"price_amount": field(47000000, "dom", "u", 0.99)})
    out = sm.merge_bundles(manual, cap)
    assert out["fields"]["price_amount"]["value"] == 27500000
    assert out["conflicts"][0]["blocking"] is True


def test_area_pair_is_atomic_and_unit_aware():
    a = bundle("url", {"area_value": field(5, "dom", "u", 0.9),
                       "area_unit": field("marla", "dom", "u", 0.9)})
    same = bundle("screenshot",
                  {"area_value": field(1361, "screenshot_ocr", "", 0.7),
                   "area_unit": field("sqft", "screenshot_ocr", "", 0.7)})
    out = sm.merge_bundles(a, same)
    assert out["conflicts"] == []  # 5 marla == 1361.25 sq ft
    assert out["fields"]["area_value"]["value"] == 5
    assert out["fields"]["area_unit"]["value"] == "marla"

    diff = bundle("capture", {"area_value": field(10, "dom", "u", 0.9),
                              "area_unit": field("marla", "dom", "u", 0.9)})
    out2 = sm.merge_bundles(a, diff)
    assert out2["fields"]["area_value"]["value"] == 5
    assert out2["fields"]["area_unit"]["value"] == "marla"
    assert {c["field"] for c in out2["conflicts"]} == {"area_value"}


def test_different_listing_id_is_a_blocking_conflict():
    a = bundle("url", {"listing_id": field("55038956", "url", "u", 0.9)})
    b = bundle("capture", {"listing_id": field("999", "dom", "u", 0.9)})
    out = sm.merge_bundles(a, b)
    assert out["fields"]["listing_id"]["value"] == "55038956"
    assert out["conflicts"][0]["blocking"] is True
    assert "different listing" in out["merge_report"]["warnings"][0].lower()


def test_legacy_conflicts_survive_a_merge_that_does_not_resolve_them():
    a = bundle("url", {"price_amount": field(27500000, "dom", "u", 0.9)},
               conflicts=[{"field": "price_amount",
                           "values": ["27500000", "47000000"],
                           "blocking": True, "message": "verify"}])
    b = bundle("screenshot", {"bedrooms": field(5, "screenshot_ocr", "", 0.7)})
    out = sm.merge_bundles(a, b)
    assert [c["field"] for c in out["conflicts"]] == ["price_amount"]
    # A verified manual pick resolves it.
    out2 = sm.merge_bundles(out, bundle("manual", {"price_amount": 27500000}))
    assert out2["conflicts"] == []


def test_lists_union_with_provenance_and_no_duplicates():
    a = bundle("url", {}, features=[field("Terrace", "dom", "u", 0.8)],
               amenities=["Near Park"], warnings=["w1"])
    b = bundle("screenshot", {},
               features=[field("terrace", "screenshot_ocr", "", 0.7),
                         field("Gym", "screenshot_ocr", "", 0.7)],
               nearby=["Near School"], warnings=["w1", "w2"])
    out = sm.merge_bundles(a, b)
    assert [f["value"] for f in out["features"]] == ["Terrace", "Gym"]
    assert out["features"][1]["method"] == "screenshot"
    assert [f["value"] for f in out["amenities"]] == ["Near Park"]
    assert [f["value"] for f in out["nearby"]] == ["Near School"]
    assert out["warnings"] == ["w1", "w2"]


def test_inputs_are_not_mutated():
    a = bundle("url", {"title": field("A", "dom", "u", 0.9)})
    b = bundle("capture", {"title": field("B", "dom", "u", 0.9)})
    a0, b0 = copy.deepcopy(a), copy.deepcopy(b)
    sm.merge_bundles(a, b)
    assert a == a0 and b == b0


def test_merge_many_link_capture_screenshot_manual():
    out = sm.merge_many([
        bundle("url", {"title": field("House", "dom", "u", 0.9)}),
        bundle("capture", {"bedrooms": field(5, "dom", "u", 0.9)}),
        bundle("screenshot", {"bathrooms": field(6, "screenshot_ocr", "", 0.7)}),
        bundle("manual", {"city": "Lahore"}),
    ])
    assert {k: v["value"] for k, v in out["fields"].items()} == {
        "title": "House", "bedrooms": 5, "bathrooms": 6, "city": "Lahore"}
    assert out["methods"] == ["url", "capture", "screenshot", "manual"]


# ---------- images ----------

def test_image_records_keep_file_source_type_order_rights():
    existing = [sm.normalize_image(
        {"id": "i1", "file_path": "org/images/p/a.jpg",
         "original_path": "org/images/p/a-orig.jpg", "source": "upload",
         "type": "photo", "sort_order": 0, "is_main": True,
         "rights_status": "own", "rights_confirmed_at": "2026-12-27T00:00:00Z",
         "content_hash": "abc", "caption": "Front"}, method="manual")]
    incoming = [
        sm.normalize_image("https://cdn.example.com/a.jpg", method="capture",
                           order=0),
        sm.normalize_image({"source_url": "https://cdn.example.com/plan.jpg",
                            "type": "floor_plan", "source": "url",
                            "rights_status": "unknown"}, method="capture",
                           order=1),
    ]
    # Same photo arriving again by content hash must not duplicate or
    # downgrade rights/order/main.
    incoming[0]["content_hash"] = "abc"
    merged, report = sm.merge_images(existing, incoming)
    assert len(merged) == 2
    first, plan = merged
    assert first["file_path"] == "org/images/p/a.jpg"
    assert first["rights_status"] == "own"
    assert first["rights_confirmed_at"] == "2026-12-27T00:00:00Z"
    assert first["is_main"] is True and first["order"] == 0
    assert plan["type"] == "floor_plan" and plan["order"] == 1
    assert plan["source_url"] == "https://cdn.example.com/plan.jpg"
    assert plan["rights_status"] == "unknown"
    assert report["duplicate_images"] == 1 and report["added_images"] == 1


def test_extraction_result_images_become_typed_records():
    b = sm.normalize_bundle(
        {"fields": {}, "images": ["https://cdn.example.com/1.jpg",
                                 "https://cdn.example.com/2.jpg"],
         "floor_plan_images": ["https://cdn.example.com/plan.jpg"]},
        method="capture", source_url="https://site.example/listing/1")
    assert [(i["type"], i["order"], i["source"]) for i in b["images"]] == [
        ("photo", 0, "capture"), ("photo", 1, "capture"),
        ("floor_plan", 2, "capture")]
    assert all(i["rights_status"] == "unknown" for i in b["images"])
    assert b["images"][0]["source_site"] == "site.example"


def test_duplicate_image_can_complete_missing_file_but_not_downgrade_rights():
    existing = [sm.normalize_image(
        {"source_url": "https://cdn.example.com/1.jpg", "source": "url",
         "rights_status": "permission"}, method="url", order=3)]
    incoming = [sm.normalize_image(
        {"source_url": "https://cdn.example.com/1.jpg",
         "file_path": "org/images/p/1.jpg", "source": "capture",
         "rights_status": "unknown"}, method="capture", order=0)]
    merged, _ = sm.merge_images(existing, incoming)
    assert len(merged) == 1
    assert merged[0]["file_path"] == "org/images/p/1.jpg"
    assert merged[0]["rights_status"] == "permission"
    assert merged[0]["order"] == 3


def test_property_update_shape_matches_existing_columns():
    out = sm.merge_bundles(
        bundle("url", {"title": field("House", "dom", "u", 0.9)}),
        bundle("manual", {"city": "Lahore"}))
    upd = sm.to_property_update(out)
    assert set(upd) == {"fields", "features", "amenities", "nearby",
                        "extra_specs", "warnings", "conflicts",
                        "previous_branding", "source_url"}
    assert upd["fields"]["city"]["value"] == "Lahore"


# ---------- in-app browser interface helpers ----------

def test_extract_browser_url_safety():
    assert sm.validate_extract_url("https://www.zameen.com/Property/x-1.html")
    for bad in ["file:///etc/passwd", "http://127.0.0.1:8000/api",
                "http://localhost/admin", "http://192.168.1.1/",
                "javascript:alert(1)", "https://user:pass@example.com/",
                ""]:
        try:
            sm.validate_extract_url(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted unsafe URL {bad!r}")


def test_capture_payload_becomes_in_app_browser_bundle():
    payload = {"source_url": "https://site.example/listing/1",
               "title": "5 Marla House", "html": "<html>…</html>",
               "image_urls": ["https://cdn.example.com/1.jpg"],
               "captured_at": "2026-12-27T12:00:00Z"}
    b = sm.bundle_from_capture_payload(payload, method="in_app_browser")
    assert b["method"] == "in_app_browser"
    assert b["source_url"] == payload["source_url"]
    assert b["fields"]["title"]["method"] == "in_app_browser"
    assert b["images"][0]["source"] == "in_app_browser"
    assert b["captured_at"] == "2026-12-27T12:00:00Z"


def test_price_currency_never_taken_from_a_conflicting_price():
    a = bundle("url", {"price_amount": field(27500000, "dom", "u", 0.9)})
    b = bundle("capture", {"price_amount": field(47000000, "dom", "u", 0.9),
                           "price_currency": field("PKR", "dom", "u", 0.9)})
    out = sm.merge_bundles(a, b)
    assert out["fields"]["price_amount"]["value"] == 27500000
    assert "price_currency" not in out["fields"]
    # Agreeing price: currency fills the gap.
    c = bundle("capture", {"price_amount": field(27500000, "dom", "u", 0.9),
                           "price_currency": field("PKR", "dom", "u", 0.9)})
    out2 = sm.merge_bundles(a, c)
    assert out2["fields"]["price_currency"]["value"] == "PKR"
    assert out2["conflicts"] == []


def test_image_room_label_separate_from_type():
    img = sm.normalize_image(
        {"source_url": "https://cdn.example.com/bed.jpg",
         "type": "photo", "room_label": "Bedroom",
         "room_label_confidence": 0.9, "room_label_user_set": True},
        method="capture")
    assert img["type"] == "photo"
    assert img["room_label"] == "bedroom"
    assert img["room_label_confidence"] == 0.9
    assert img["room_label_user_set"] is True
    # Unlabelled photo defaults to other (never a guessed room);
    # a floor-plan type is labelled floor_plan; junk labels dropped.
    assert sm.normalize_image("https://x.example/a.jpg")["room_label"] \
        == "other"
    plan = sm.normalize_image({"source_url": "https://x.example/p.jpg",
                               "type": "floor_plan"})
    assert plan["room_label"] == "floor_plan"
    junk = sm.normalize_image({"source_url": "https://x.example/j.jpg",
                               "room_label": "swimming pool"})
    assert junk["room_label"] == "other"


def test_merge_duplicate_completes_room_label_never_overwrites_user():
    url = "https://cdn.example.com/bed.jpg"
    existing = [sm.normalize_image({"source_url": url}, method="url")]
    incoming = [sm.normalize_image(
        {"source_url": url, "room_label": "bedroom",
         "room_label_confidence": 0.9}, method="capture")]
    merged, report = sm.merge_images(existing, incoming)
    assert report["duplicate_images"] == 1
    assert merged[0]["room_label"] == "bedroom"
    # User-set label survives a later classifier guess.
    existing[0].update(room_label="lounge", room_label_user_set=True,
                       room_label_confidence=1.0)
    merged, _ = sm.merge_images(existing, incoming)
    assert merged[0]["room_label"] == "lounge"
    assert merged[0]["room_label_user_set"] is True
