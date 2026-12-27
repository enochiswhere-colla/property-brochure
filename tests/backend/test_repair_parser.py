"""Repair tests: parser context, currency honesty, new room counts."""
from app.parser import parse_price, parse_area, parse_rooms, parse_text, strip_contact_lines
from app.utils import format_money


def test_area_near_park_not_property_area():
    a = parse_area("5 Marla house for sale near 1 Kanal park in Lahore")
    assert a["value"] == 5 and a["unit"] == "marla"


def test_room_dimensions_not_plot_area():
    assert parse_area("bedroom room size 12x14 with attached bath") is None
    a = parse_area("30x60 plot for sale")
    assert a["value"] == 1800 and a["unit"] == "sqft"


def test_labelled_area_wins():
    a = parse_area("Near 1 Kanal park. Plot Area: 5 Marla")
    assert a["value"] == 5 and a["unit"] == "marla"


def test_price_period_bound_to_price():
    p = parse_price("Maintenance PKR 5000 monthly. House for sale PKR 2 Crore")
    assert p["amount"] == 20000000 and p["period"] is None
    p = parse_price("Rent: PKR 85,000 monthly")
    assert p["amount"] == 85000 and p["period"] == "month"


def test_currency_only_when_stated():
    assert parse_price("2 crore")["currency"] is None
    assert parse_price("PKR 2 crore")["currency"] == "PKR"
    assert parse_price("$500,000")["currency"] == "USD"
    assert parse_price("AED 1,200,000")["amount"] == 1200000
    assert parse_price("£450,000")["currency"] == "GBP"
    # Friend prompt 2026-12-26: Crore/Lakh on a Pakistan-context
    # listing fills PKR as a marked, low-confidence check — never
    # silently, and parse_price itself still invents nothing.
    r = parse_text("House for sale in Lahore, 2 crore, 3 bedrooms")
    cur = r["fields"]["price_currency"]
    assert cur["value"] == "PKR" and cur["confidence"] <= 0.6
    assert cur["verified_by_user"] is False
    assert any("PKR has been filled in as a check" in w
               for w in r["warnings"])


def test_format_money_never_assumes_pkr():
    assert format_money(20000000, None) == "20,000,000"
    assert format_money(500000, "USD") == "$500,000"
    assert format_money(15000000, "PKR") == "PKR 1.5 Crore"


def test_floors_decimal_and_double_storey():
    assert parse_rooms("1.5 storey house")["floors"][0] == 1.5
    assert parse_rooms("double storey house")["floors"][0] == 2
    assert parse_rooms("90 bedrooms") == {} or "bedrooms" not in parse_rooms("90 bedrooms")


def test_new_room_counts_and_parking():
    r = parse_rooms("2 TV lounges, 1 drawing room, 1 servant room, parking for 2 cars")
    assert r["lounges"][0] == 2 and r["drawing_rooms"][0] == 1
    assert r["servant_rooms"][0] == 1 and r["parking"][0] == 2
    # presence without a count does not invent a number
    assert "lounges" not in parse_rooms("TV lounge and drawing room")


def test_city_category_purpose_context():
    r = parse_text("House for sale in Karachi. Agency office Lahore. 3 bedrooms")
    f = r["fields"]
    assert f["city"]["value"] == "Karachi" and f["category"]["value"] == "house"
    r = parse_text("house for sale, previously for rent, in Lahore")
    assert r["fields"]["purpose"]["value"] == "sale"


def test_labelled_type_purpose_and_extra_specs():
    r = parse_text("Type: Apartment\nPurpose: For Rent\nCity: Islamabad\nFacing: Park\n3 bedrooms")
    f = r["fields"]
    assert f["category"]["value"] == "apartment"
    assert f["purpose"]["value"] == "rent" and f["city"]["value"] == "Islamabad"
    assert {"label": "Facing", "value": "Park"} in r["extra_specs"]


def test_amenities_nearby_split():
    r = parse_text("House with garden, swimming pool, gym, near school and near mosque")
    assert "Garden" in r["features"]
    assert "Swimming Pool" in r["amenities"] and "Gym" in r["amenities"]
    assert "Near School" in r["nearby"] and "Near Mosque" in r["nearby"]


def test_strip_contact_sentences():
    out = strip_contact_lines("Nice house. Call Old Agency 0300-1234567 now. Big garden.")
    assert "0300" not in out and "Nice house" in out and "Big garden" in out
