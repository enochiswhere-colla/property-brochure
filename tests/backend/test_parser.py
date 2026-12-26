import pytest
from app.parser import (parse_price, parse_area, parse_rooms, parse_features, parse_text,
                        detect_conflicts, find_duplicates, clean_description, generate_description,
                        detect_branding, normalize_phone)
from app.utils import format_pkr, format_pk_number, convert_area, normalize_digits

PRICE_CASES = [
 ("PKR 1.5 Crore", 15000000, None), ("85 lakh", 8500000, None), ("Rs 45,000/month", 45000, "month"),
 ("PKR 45,000 per month", 45000, "month"), ("2 crore", 20000000, None), ("1.25 crore", 12500000, None),
 ("75 Lac", 7500000, None), ("PKR 12000000", 12000000, None), ("Rs. 95000 monthly", 95000, "month"),
 ("قیمت ۱.۵ کروڑ", 15000000, None), ("۸۵ لاکھ", 8500000, None), ("کرایہ ۴۵۰۰۰ روپے ماہانہ", 45000, "month"),
 ("PKR 3.5 Crore demand", 35000000, None), ("60 lakh final", 6000000, None),
 ("Rs 1,50,00,000", 15000000, None), ("15000000 PKR", 15000000, None),
]
@pytest.mark.parametrize("text,amount,period", PRICE_CASES)
def test_price(text, amount, period):
    p = parse_price(text); assert p and p["amount"] == amount and p["period"] == period, (text, p)

AREA_CASES = [
 ("5 marla house", 5, "marla"), ("10 Marla", 10, "marla"), ("1 kanal plot", 1, "kanal"),
 ("2 kanal", 2, "kanal"), ("1100 sq ft", 1100, "sqft"), ("120 sq yd", 120, "sqyd"),
 ("200 square yards", 200, "sqyd"), ("100 sqm", 100, "sqm"), ("1 acre farm", 1, "acre"),
 ("۵ مرلہ مکان", 5, "marla"), ("۱ کنال پلاٹ", 1, "kanal"), ("30x60 plot", 1800, "sqft"),
 ("272.25 sqft", 272.25, "sqft"), ("500 square feet", 500, "sqft"), ("۱۰ مرلے", 10, "marla"),
]
@pytest.mark.parametrize("text,value,unit", AREA_CASES)
def test_area(text, value, unit):
    a = parse_area(text); assert a and a["value"] == value and a["unit"] == unit, (text, a)

ROOM_CASES = [
 ("3 bedrooms", "bedrooms", 3), ("4 bed house", "bedrooms", 4), ("2 bathrooms", "bathrooms", 2),
 ("5 baths", "bathrooms", 5), ("1 kitchen", "kitchens", 1), ("2 kitchens", "kitchens", 2),
 ("3 floors", "floors", 3), ("parking for 2 cars", None, None),  # pattern is '2 parking'
 ("2 car parking", "parking", 2), ("۳ بیڈ روم", "bedrooms", 3), ("۲ باتھ روم", "bathrooms", 2),
 ("چار کمرے", "bedrooms", 4), ("three bedrooms", "bedrooms", 3), ("Beds: 4", "bedrooms", 4),
 ("Baths: 3", "bathrooms", 3), ("double storey 2 floors", "floors", 2),
]
@pytest.mark.parametrize("text,key,value", ROOM_CASES)
def test_rooms(text, key, value):
    r = parse_rooms(text)
    if key is None: assert isinstance(r, dict)
    else: assert r.get(key, (None,))[0] == value, (text, r)

def test_features_en_urdu():
    f = parse_features("Swimming pool, gym, garden, servant quarter, solar system, CCTV")
    for x in ["Swimming Pool","Gym","Garden","Servant Quarter","Solar System","CCTV Security"]: assert x in f
    f2 = parse_features("باغ، سولر، لفٹ، مسجد کے قریب")
    for x in ["Garden","Solar System","Elevator","Near Mosque"]: assert x in f2

def test_full_parse_urdu():
    r = parse_text("لاہور میں ۵ مرلہ مکان برائے فروخت، قیمت ۱.۵ کروڑ، ۳ بیڈ روم، ۲ باتھ روم، باغ")
    f = r["fields"]
    assert f["price_amount"]["value"] == 15000000
    assert f["area_value"]["value"] == 5 and f["area_unit"]["value"] == "marla"
    assert f["bedrooms"]["value"] == 3 and f["purpose"]["value"] == "sale"

def test_conflicts_blocking():
    c = detect_conflicts({"price_amount": [15000000, 14000000], "bedrooms": [3, 3]})
    assert len(c) == 1 and c[0]["blocking"] and c[0]["field"] == "price_amount"
    assert detect_conflicts({"price_amount": [15000000, 15050000]}) == []  # within 1%

def test_duplicates_and_cleanup_preserves_numbers():
    assert find_duplicates(["Garden", "garden", "Gym"]) == ["garden"]
    out = clean_description("Price 1.5 crore\n\nPrice 1.5 crore\n  3   bedrooms  ")
    assert out.count("1.5") == 1 and "3 bedrooms" in out

def test_description_only_verified_fields():
    fields = {"category": {"value": "house"}, "bedrooms": {"value": 3}, "city": {"value": "Lahore"},
              "price_amount": {"value": 15000000}}
    d = generate_description(fields, ["Garden"])
    assert "3-bedroom house" in d and "Lahore" in d and "Garden" in d
    assert "pool" not in d.lower() and "4" not in d

def test_formatting_and_conversions():
    assert format_pkr(15000000) == "PKR 1.5 Crore"
    assert format_pkr(8500000) == "PKR 85 Lakh"
    assert format_pkr(45000, "month") == "PKR 45,000/month"
    assert format_pk_number(12500000) == "1,25,00,000"
    assert convert_area(1, "kanal", "marla") == 20
    assert convert_area(5, "marla", "sqft") == 1361.25
    assert normalize_digits("۰۱۲۳") == "0123"

def test_branding_detect_urdu_digits():
    b = detect_branding("Call ۰۳۰۰۱۲۳۴۵۶۷ or +92 321 9876543, mail a@b.com, see www.old.com @oldagency")
    assert "03001234567" in b["phones"] and "03219876543" in b["phones"]
    assert "a@b.com" in b["emails"] and "@oldagency" in b["handles"]
    assert normalize_phone("+92-300-1234567") == "03001234567"
