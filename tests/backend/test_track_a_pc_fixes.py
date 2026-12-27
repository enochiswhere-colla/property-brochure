"""Track A PC-test fixes (2026-12-27).

1) A pasted Zameen/Graana/OLX/PropertyOnline link must get a real
   "Searching..." attempt (backend checks whether direct reading is
   allowed, never fetches a terms-blocked site) before the blocked
   message -- not an instant refusal.
2) Main-listing isolation on a realistic Zameen page (listing
   55038956, facts from Waleed's screenshots): header PKR 2.75 Crore,
   Education Town, Lahore, 6 Beds / 5 Baths / 5 Marla; a Home Loan
   widget (PKR 2.73 Lakh/mo, down payment PKR 82.50 Lakh), details
   rows, similar-listing cards at other prices, and agency
   CBS Developer / Samee Ullah must not pollute fields, candidates
   or conflicts. Completeness must be honest: never 100% when core
   fields are missing, values conflict, or photos failed/missing.
"""
import pytest

from app import extraction

ZAMEEN_URL = ("https://www.zameen.com/Property/"
              "lahore_education_town_5_marla_house_for_sale-55038956-4382-1.html")

# Realistic captured-page structure: obfuscated classes, header chips,
# gallery, home-loan widget with label/value rows, details grid (div
# rows, not a table), description, agency card, similar listings as
# anchor cards under a plain div heading, JSON-LD for the main listing
# (addressLocality = the locality, Education Town) plus embedded
# similarProperties.
PAGE = """<html><head>
<title>5 Marla House for Sale in Education Town, Lahore | Zameen.com</title>
<meta property="og:title" content="5 Marla House for Sale in Education Town, Lahore">
<meta property="og:image" content="https://images.zameen.com/55038956/main-1600x1200.jpg">
<script type="application/ld+json">{"@type":"House",
"name":"5 Marla House for Sale in Education Town, Lahore",
"url":"https://www.zameen.com/Property/lahore_education_town_5_marla_house_for_sale-55038956-4382-1.html",
"offers":{"price":27500000,"priceCurrency":"PKR"},
"numberOfBedrooms":6,"numberOfBathroomsTotal":5,
"floorSize":{"value":5,"unitText":"Marla"},
"address":{"@type":"PostalAddress","addressLocality":"Education Town",
"addressRegion":"Lahore","addressCountry":"Pakistan"},
"image":["https://images.zameen.com/55038956/main-1600x1200.jpg"]}</script>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{
"listing":{"id":55038956,"price":27500000,"bedrooms":6,"bathrooms":5,
"areaSize":5,"areaUnit":"Marla","city":"Lahore","locality":"Education Town"},
"similarProperties":[
{"id":55038901,"price":19300000,"bedrooms":5,"bathrooms":4,"areaSize":5,"areaUnit":"Marla"},
{"id":55038902,"price":47000000,"bedrooms":5,"bathrooms":5,"areaSize":10,"areaUnit":"Marla"},
{"id":55038903,"price":62600000,"bedrooms":7,"bathrooms":6,"areaSize":10,"areaUnit":"Marla"},
{"id":55038904,"price":81900000,"bedrooms":8,"bathrooms":7,"areaSize":1,"areaUnit":"Kanal"}]}}}
</script>
</head><body>
<nav><a href="/">Home</a> <a href="/Homes/Lahore-1-1.html">Lahore</a></nav>
<div class="_a1b2">
  <h1>5 Marla House for Sale in Education Town, Lahore</h1>
  <div class="_c3d4"><span>PKR 2.75 Crore</span></div>
  <div class="_e5f6">Education Town, Lahore</div>
  <ul class="_g7h8"><li>6 Beds</li><li>5 Baths</li><li>5 Marla</li></ul>
</div>
<div class="_gallery9">
  <img src="https://images.zameen.com/55038956/main-1600x1200.jpg" width="1600" height="1200">
  <img src="https://images.zameen.com/55038956/2-1200x900.jpg" width="1200" height="900">
  <img src="https://images.zameen.com/55038956/3-1200x900.jpg" width="1200" height="900">
</div>
<aside class="_loan1">
  <h2>Home Loan</h2>
  <div class="_row"><span>Monthly payment</span><span>PKR 2.73 Lakh/mo</span></div>
  <div class="_row"><span>Down payment</span><span>PKR 82.50 Lakh</span></div>
  <div class="_row"><span>Loan amount</span><span>PKR 1.93 Crore</span></div>
  <p>Calculate your home loan instalment for this house.</p>
</aside>
<h2>Details</h2>
<div class="_details">
  <div class="_row"><span>Type</span><span>House</span></div>
  <div class="_row"><span>Price</span><span>PKR 2.75 Crore</span></div>
  <div class="_row"><span>Beds</span><span>6</span></div>
  <div class="_row"><span>Baths</span><span>5</span></div>
  <div class="_row"><span>Area</span><span>5 Marla</span></div>
  <div class="_row"><span>Purpose</span><span>For Sale</span></div>
  <div class="_row"><span>Location</span><span>Education Town, Lahore</span></div>
</div>
<h2>Description</h2>
<p>A well maintained family house in Education Town, Lahore with a
spacious TV lounge, terrace and car porch, close to the park, schools
and the main boulevard. Ideal for a family looking for a quiet street.</p>
<div class="_agentcard">
  <div class="agent-name">Samee Ullah</div>
  <div class="agency-name">CBS Developer</div>
  <a href="tel:+923001234567">Call</a>
</div>
<div class="_simwrap">
  <div class="_simhead">Similar listings in Education Town</div>
  <div class="_carousel">
    <a href="/Property/lahore_education_town_house_for_sale-55038901-4382-1.html">
      <img src="https://images.zameen.com/55038901/main-1200x900.jpg">
      <div>PKR 1.93 Crore</div><div>5 Beds</div><div>4 Baths</div><div>5 Marla</div>
      <div>Education Town, Lahore</div></a>
    <a href="/Property/lahore_education_town_house_for_sale-55038902-4382-1.html">
      <img src="https://images.zameen.com/55038902/main-1200x900.jpg">
      <div>PKR 4.70 Crore</div><div>5 Beds</div><div>5 Baths</div><div>10 Marla</div>
      <div>Education Town, Lahore</div></a>
    <a href="/Property/lahore_johar_town_house_for_sale-55038903-4382-1.html">
      <img src="https://images.zameen.com/55038903/main-1200x900.jpg">
      <div>PKR 6.26 Crore</div><div>7 Beds</div><div>6 Baths</div><div>10 Marla</div>
      <div>Johar Town, Lahore</div></a>
    <a href="/Property/lahore_dha_house_for_sale-55038904-4382-1.html">
      <img src="https://images.zameen.com/55038904/main-1200x900.jpg">
      <div>PKR 8.19 Crore</div><div>8 Beds</div><div>7 Baths</div><div>1 Kanal</div>
      <div>DHA, Lahore</div></a>
  </div>
</div>
<footer><div>PKR 9.99 Crore</div><p>Zameen.com footer links</p></footer>
</body></html>"""


def vals(result):
    return {k: v["value"] for k, v in result["fields"].items()}


def candidate_set(result, name):
    return {str(v) for v in (result.get("_candidates") or {}).get(name, [])}


def test_main_listing_isolated_from_loan_and_similar():
    r = extraction.extract_from_html(PAGE, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    f = vals(r)
    assert f["price_amount"] == 27500000, f
    assert f["price_currency"] == "PKR"
    # No loan / down-payment / similar / footer price is even a
    # candidate, so none can conflict or be picked in Check details.
    assert candidate_set(r, "price_amount") == {"27500000"}, r["_candidates"]
    for bad in (273000, 8250000, 19300000, 47000000, 62600000,
                81900000, 99900000):
        assert str(bad) not in candidate_set(r, "price_amount")
    assert f["city"] == "Lahore" and f["area_name"] == "Education Town", f
    assert candidate_set(r, "city") == {"Lahore"}, r["_candidates"]
    assert f["bedrooms"] == 6 and f["bathrooms"] == 5
    assert candidate_set(r, "bedrooms") == {"6"}, r["_candidates"]
    assert candidate_set(r, "bathrooms") == {"5"}, r["_candidates"]
    assert f["area_value"] == 5 and f["area_unit"] == "marla"
    assert r["conflicts"] == [], r["conflicts"]
    # Agency card is this listing's, read correctly.
    assert f.get("agency_name") == "CBS Developer", f
    assert f.get("agent_name") == "Samee Ullah", f
    # Only this listing's photos.
    assert r["images"] and all("55038956" in u for u in r["images"]), r["images"]
    # Everything core + photos present and no conflicts: 100% is honest.
    assert r["completeness"] == 1.0, r["completeness"]


def test_completeness_not_100_when_photos_missing():
    html = PAGE.replace(
        '<img src="https://images.zameen.com/55038956/main-1600x1200.jpg" width="1600" height="1200">', ""
    ).replace(
        '<img src="https://images.zameen.com/55038956/2-1200x900.jpg" width="1200" height="900">', ""
    ).replace(
        '<img src="https://images.zameen.com/55038956/3-1200x900.jpg" width="1200" height="900">', ""
    ).replace(
        '<meta property="og:image" content="https://images.zameen.com/55038956/main-1600x1200.jpg">', ""
    ).replace('"image":["https://images.zameen.com/55038956/main-1600x1200.jpg"]',
              '"image":[]')
    r = extraction.extract_from_html(html, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    assert r["images"] == [], r["images"]
    assert r["completeness"] < 1.0, r["completeness"]
    assert r["extraction"]["status"] != "successful"


def test_completeness_not_100_when_conflict_or_missing():
    conflicted = PAGE.replace(
        "<div class=\"_row\"><span>Beds</span><span>6</span></div>",
        "<div class=\"_row\"><span>Beds</span><span>5</span></div>")
    r = extraction.extract_from_html(conflicted, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    assert any(c["field"] == "bedrooms" for c in r["conflicts"]), r["conflicts"]
    assert r["completeness"] < 1.0, r["completeness"]

    missing = PAGE.replace("<h2>Description</h2>", "<h2>Notes</h2>").replace(
        "A well maintained family house in Education Town, Lahore with a\n"
        "spacious TV lounge, terrace and car porch, close to the park, schools\n"
        "and the main boulevard. Ideal for a family looking for a quiet street.",
        "Call for details.")
    r2 = extraction.extract_from_html(missing, ZAMEEN_URL,
                                      method="bookmarklet_capture")
    if "description_clean" not in vals(r2):
        assert r2["completeness"] < 1.0


def test_saved_property_completeness_not_100_when_photos_failed(
        client, org_a, monkeypatch):
    # Capture brought photo links but no photo bytes, downloads on:
    # every photo fails (terms-blocked host) -> saved completeness
    # must not claim 100%.
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    headers, _ = org_a
    resp = client.post("/api/extract/capture", headers=headers, json={
        "source_url": ZAMEEN_URL,
        "title": "5 Marla House for Sale in Education Town, Lahore",
        "html": PAGE,
        "image_urls": [
            "https://images.zameen.com/55038956/main-1600x1200.jpg",
            "https://images.zameen.com/55038956/2-1200x900.jpg",
        ],
        "image_data": [],
        "photo_failures": [{"reason": "blocked by site"}],
        "photo_report": {"failed": 1, "collected": 0},
    })
    assert resp.status_code == 200, resp.text
    prop = resp.json()["property"]
    assert prop["images"] == [], prop["images"]
    assert prop["completeness"] < 1.0, prop["completeness"]


@pytest.mark.parametrize("url", [
    "https://www.zameen.com/Property/x-55038956.html",
    "https://www.graana.com/property/1",
    "https://www.olx.com.pk/item/1",
    "https://propertyonline.pk/listing/1",
])
def test_blocked_link_searching_attempt_before_refusal(url, monkeypatch):
    # The attempt is real (progress reports Searching/checking first)
    # but a terms-blocked site is never fetched.
    def forbidden_fetch(*a, **k):
        raise AssertionError("terms-blocked site must never be fetched")
    monkeypatch.setattr(extraction, "fetch_url", forbidden_fetch)
    monkeypatch.setattr(extraction, "render_deep", forbidden_fetch)
    progress = []
    with pytest.raises(extraction.BlockedError) as exc:
        extraction.extract_from_url(
            url, progress=lambda pct, msg: progress.append((pct, msg)))
    assert exc.value.block_type == "site_terms"
    assert progress, "no searching/attempt progress was reported"
    first = progress[0][1].lower()
    assert "searching" in first, progress
