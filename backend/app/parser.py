"""Deterministic EN/Urdu rule parser. Never invents: only values matched in text."""
import bisect
import re
from functools import lru_cache
from .utils import normalize_digits, field, format_pkr, format_money, area_conversions


@lru_cache(maxsize=256)
def _compiled(pat):
    return re.compile(r"(?:" + pat + r")", re.I)

NUM = r"(\d+(?:\.\d+)?)"
# Comma-grouped numbers ("1,450", "2,40,00,000") must be read whole: a bare
# \d+ pattern would silently turn 1,450 into 450.
NUMC = r"([\d,]+(?:\.\d+)?)"
WORD_NUM = {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,
            "ایک":1,"دو":2,"تین":3,"چار":4,"پانچ":5,"چھ":6,"سات":7,"آٹھ":8,"نو":9,"دس":10}
def _num(s):
    s = normalize_digits(str(s)).strip().lower()
    if s in WORD_NUM: return WORD_NUM[s]
    try: return float(s.replace(",", ""))
    except Exception: return None

PRICE_RE = [
    (re.compile(r"(?:pkr|rs\.?|rupay|rupaye|rupiya|روپے|روپیہ)?\s*" + NUM + r"\s*(crore|cr|کروڑ)\b", re.I), 1e7),
    (re.compile(r"(?:pkr|rs\.?|rupay|rupaye|rupiya|روپے)?\s*" + NUM + r"\s*(lakh|lac|لاکھ)\b", re.I), 1e5),
    (re.compile(r"(?:pkr|rs\.?|rupay|rupaye|rupiya|روپے)\s*([\d,]+(?:\.\d+)?)\s*(k|thousand|ہزار)?\b", re.I), None),
    (re.compile(r"([\d,]{5,})\s*(?:pkr|rs\.?|rupay|rupaye|rupiya|روپے)\b", re.I), 1),
]
AREA_UNITS = [("kanal", r"kanals?|کنال"), ("marla", r"marlas?|مرلہ|مرلے"),
              ("sqyd", r"sq\.?\s*(?:yds?|yards?)|square\s*yards?|گز|\bgaz\b|\bgaj\b"),
              ("sqm", r"sq\.?\s*(?:m|meters?|metres?)|square\s*(?:meters?|metres?)|m²|مربع\s*میٹر"),
              ("acre", r"acres?|ایکڑ"),
              ("sqft", r"sq\.?\s*(?:ft|feet|foot)|square\s*(?:feet|foot)|ft²|مربع\s*فٹ")]
CITIES = ["Lahore","Karachi","Islamabad","Rawalpindi","Faisalabad","Multan","Peshawar","Quetta",
          "Gujranwala","Sialkot","Hyderabad","Bahawalpur","Sargodha","Abbottabad","Murree","Gwadar",
          "Sahiwal","Sheikhupura","Jhelum","Gujrat","Kasur","Okara","Rahim Yar Khan","Mardan",
          "Mingora","Larkana","Sukkur","Nawabshah","Mirpur Khas","Dera Ghazi Khan","Wah Cantt",
          "Kamoke","Hafizabad","Kohat","Dera Ismail Khan","Muzaffarabad","Mirpur","Gilgit",
          "Chiniot","Jhang","Khanewal","Pakpattan","Vehari","Attock","Chakwal","Khushab",
          "لاہور","کراچی","اسلام آباد","راولپنڈی","فیصل آباد","ملتان","پشاور","کوئٹہ"]
CATEGORIES = [("penthouse", r"penthouse|پینٹ ہاؤس"), ("studio", r"studio\s*(?:apartment|flat)?|اسٹوڈیو"),
              ("townhouse", r"town\s*house|ٹاؤن ہاؤس"), ("duplex", r"duplex|ڈوپلیکس"),
              ("portion", r"(?:upper|lower)\s+portion|\bportion\b|پورشن"),
              ("apartment", r"apartment|flat|فلیٹ|اپارٹمنٹ"), ("plot", r"\bplots?\b|پلاٹ"),
              ("commercial", r"commercial|shop|office|plaza|دکان|دفتر|کمرشل"),
              ("farmhouse", r"farm\s*house|فارم ہاؤس"), ("house", r"\bhouses?\b|home|villa|مکان|گھر|کوٹھی")]
# canonical feature -> EN/Urdu keywords
TAXONOMY = {
 "Swimming Pool": ["swimming pool","pool","سوئمنگ پول","تالاب"],
 "Gym": ["gym","fitness","جم"], "Garden": ["garden","lawn","باغ","لان"],
 "Servant Quarter": ["servant quarter","servant room","ملازم کا کمرہ"],
 "Solar System": ["solar","سولر"], "Generator / UPS": ["generator","ups","جنریٹر"],
 "CCTV Security": ["cctv","security camera","سی سی ٹی وی"],
 "Gated Community": ["gated","گیٹڈ"], "Corner Plot": ["corner","کارنر"],
 "Park Facing": ["park facing","پارک کے سامنے"], "Main Boulevard": ["main boulevard","مین بلیوارڈ"],
 "Near School": ["near school","school nearby","اسکول کے قریب"],
 "Near Hospital": ["near hospital","ہسپتال کے قریب"], "Near Mosque": ["near mosque","مسجد کے قریب"],
 "Near Market": ["near market","بازار کے قریب","مارکیٹ کے قریب"],
 "Near Park": ["near park","park nearby","پارک کے قریب"],
 "Lounge": ["tv lounge","lounge","لاؤنج"],
 "Elevator": ["elevator","lift","لفٹ"], "Basement": ["basement","تہہ خانہ"],
 "Terrace": ["terrace","چھت"], "Balcony": ["balcony","بالکونی"],
 "Furnished": ["furnished","فرنشڈ"], "Gas Available": ["gas available","sui gas","گیس"],
 "Water Supply": ["water supply","bore water","پانی"], "Electricity": ["electricity","بجلی"],
 "Sewerage": ["sewerage","سیوریج"], "Boundary Wall": ["boundary wall","چار دیواری"],
 "Car Porch": ["car porch","porch","پورچ"], "Drawing Room": ["drawing room","ڈرائنگ روم"],
 "TV Lounge": ["tv lounge","ٹی وی لاؤنج"], "Store Room": ["store room","اسٹور"],
 "Laundry": ["laundry","لانڈری"], "Air Conditioning": ["air condition","a/c","اے سی"],
 "Heating": ["central heating","ہیٹنگ"], "Fireplace": ["fireplace","آتش دان"],
 "Smart Home": ["smart home","اسمارٹ"], "EV Charging": ["ev charging","charging point"],
 "Rooftop": ["rooftop","روف ٹاپ"], "Jacuzzi": ["jacuzzi","جکوزی"],
 "Sauna": ["sauna","سونا"], "Home Theatre": ["home theatre","home theater","تھیٹر"],
 "Study Room": ["study room","مطالعہ"], "Kids Play Area": ["play area","کھیل کا میدان"],
 "Jogging Track": ["jogging track","جاگنگ"], "Community Centre": ["community centre","community center"],
 "Underground Water Tank": ["water tank","پانی کی ٹنکی"], "Marble Flooring": ["marble","سنگ مرمر"],
 "Wooden Flooring": ["wooden floor","لکڑی کا فرش"], "False Ceiling": ["false ceiling","فالس سیلنگ"],
 "Powder Room": ["powder room"], "Open Kitchen": ["open kitchen"],
 "Lake Facing": ["lake facing"], "Sea Facing": ["sea facing"],
 "Near Metro": ["near metro","metro station"], "Near Airport": ["near airport"],
 "Near University": ["near university"], "Near Main Road": ["near main road","main road facing"],
}

CURRENCY_PATTERNS = [
    ("PKR", r"pkr|rs\.?|rupay|rupaye|rupiya|روپے|روپیہ"),
    ("USD", r"usd|us\$|\$|dollars?"),
    ("AED", r"aed|dirhams?"),
    ("GBP", r"gbp|£|pounds?"),
    ("EUR", r"eur|€|euros?"),
    ("INR", r"inr|₹|rupees?"),
]
def _currency_in(text):
    for code, pat in CURRENCY_PATTERNS:
        if re.search(r"(?<![A-Za-z])(?:" + pat + r")(?![A-Za-z])", text or "", re.I):
            return code
    return None

def _period_near(t, start, end):
    """Period only when it belongs to this price (same line / close by),
    never from an unrelated 'monthly maintenance' elsewhere in the text."""
    line_start = t.rfind("\n", 0, start) + 1
    line_end = t.find("\n", end)
    if line_end < 0: line_end = len(t)
    before = re.split(r"[.;]", t[line_start:start])[-1][-25:]
    after = re.split(r"[.;]", t[end:line_end])[0][:40]
    window = before + " " + after
    if re.search(r"(/month|per month|monthly|ماہانہ|فی مہینہ|/ماہ)", window, re.I):
        return "month"
    if re.search(r"(/year|per year|yearly|per annum|سالانہ)", window, re.I):
        return "year"
    return None

def _price_result(amount, currency, period, original, per_unit=None, range_max=None):
    return {"amount": int(round(amount)), "currency": currency, "period": period,
            "per_unit": per_unit, "range_max": range_max,
            "formatted": format_money(amount, currency, period), "original": original}

_PER_UNIT_PATTERNS = [("sqft", r"per\s*sq\.?\s*(?:ft|feet)|/\s*sq\.?\s*ft|per\s*square\s*foot|فی\s*مربع\s*فٹ"),
                      ("sqyd", r"per\s*sq\.?\s*(?:yd|yards?)|per\s*square\s*yard|فی\s*گز"),
                      ("sqm", r"per\s*sq\.?\s*(?:m|meters?|metres?)|per\s*square\s*(?:meter|metre)"),
                      ("marla", r"per\s*marla|فی\s*مرلہ"), ("kanal", r"per\s*kanal|فی\s*کنال"),
                      ("acre", r"per\s*acre")]

def _per_unit_near(t, start, end):
    """Per-unit pricing only when stated right next to this price."""
    window = t[max(0, start - 30):end + 45]
    for unit, pat in _PER_UNIT_PATTERNS:
        if re.search(pat, window, re.I): return unit
    return None

def _explicit_currency_amounts(t):
    """All (amount, currency, start, end, original) with an explicit currency."""
    out = []
    for code, pat in CURRENCY_PATTERNS:
        for rx in (re.compile(r"(?<![A-Za-z])(?:" + pat + r")\s*([\d,]+(?:\.\d+)?)\s*(k|thousand|ہزار)?\b", re.I),
                   re.compile(r"([\d,]{4,}(?:\.\d+)?)\s*(?:" + pat + r")\b", re.I)):
            for m in rx.finditer(t):
                val = _num(m.group(1))
                if val is None: continue
                if m.lastindex and m.lastindex >= 2 and m.group(2): val *= 1000
                if val < 1000: continue
                out.append((val, code, m.start(), m.end(), m.group(0)))
    return out

def _labelled_first_amount(value, line):
    """Anchor a labelled price to its FIRST stated amount.

    "Rent: 85000, maintenance 5000 monthly" is a rent of 85,000; the
    unlabelled scan finds "5000 monthly" first (bare amount + period) and
    would report the maintenance charge as the rent. Returns a price dict
    for the first qualifying amount, or None when there is none / the
    caller should keep its own result (per-unit rate followed by a total).
    """
    sub = _parse_price_unlabelled(value)
    for m in re.finditer(r"([\d]+(?:,[\d]+)*(?:\.\d+)?)\s*(crore|cr|lakh|lac|million|billion|k|thousand|کروڑ|لاکھ|ہزار)?\b",
                         value, re.I):
        raw = _num(m.group(1))
        if raw is None:
            continue
        unit = (m.group(2) or "").lower()
        mult = {"crore": 1e7, "cr": 1e7, "کروڑ": 1e7, "lakh": 1e5, "lac": 1e5,
                "لاکھ": 1e5, "million": 1e6, "billion": 1e9,
                "k": 1e3, "thousand": 1e3, "ہزار": 1e3}.get(unit, 1)
        amount = raw * mult
        if amount < 1000:
            continue
        # A bare year / small count before the real price is not the price:
        # qualify only at the start of the value, at >=10,000, or with a
        # currency/unit stated right next to it.
        before = value[:m.start()].strip()
        near = value[max(0, m.start() - 20):m.end() + 20]
        if not (mult > 1 or amount >= 10000 or not before
                or _currency_in(near)):
            continue
        # A bare year at the start ("Price: 2024 built…, PKR 2 Crore")
        # is not the price when a real amount follows.
        adjacent = value[max(0, m.start() - 6):m.end() + 6]
        if mult == 1 and 1900 <= raw <= 2099 and not _currency_in(adjacent) \
                and sub and sub["amount"] != int(round(amount)):
            continue
        clause = re.split(r"[,;]", value[m.end():], maxsplit=1)[0]
        # Period/currency/per-unit only from this amount's own clause, never
        # from a following maintenance/other charge ("…, maintenance 5000
        # monthly" must not make the rent "monthly" by association).
        head = value[:m.end()] + clause
        per_unit = _per_unit_near(head, m.start(), m.end())
        if sub and sub["amount"] == int(round(amount)):
            # Same amount the scan found, but its period may have been
            # borrowed from a following charge clause — recompute it
            # from this amount's own clause when one follows.
            if re.search(r"[,;]", value[m.end():]):
                period = _period_near(head, m.start(), m.end())
                return {**sub, "period": period,
                        "formatted": format_money(amount, sub.get("currency"),
                                                  period)}
            return sub
        # "PKR 23,874 per Sq. Ft., total PKR 2 Crore": the first amount is
        # a rate and the scan already found the total — keep the total.
        if per_unit and sub and sub["amount"] > amount:
            return sub
        return _price_result(
            amount, _currency_in(value[max(0, m.start() - 20):m.end() + len(clause)]),
            _period_near(head, m.start(), m.end()), line.strip(), per_unit)
    return sub


_FINANCE_LINE_RE = re.compile(
    r"\b(home\s+loan|mortgage|loan\s+(amount|calculator)|down\s*payment|"
    r"monthly\s+(payment|instalment|installment)|emi|instalment|"
    r"installment|booking\s+(amount|price)|maintenance|service\s+charge)\b",
    re.I)


def parse_price(text):
    t = normalize_digits(text or "")
    # Finance-widget amounts (home-loan monthly payment, down payment,
    # loan amount, EMI, maintenance) are never the listing price. Drop
    # those lines before scanning, unless the line is itself the
    # labelled price/demand/rent line.
    if "\n" in t:
        t = "\n".join(
            line for line in t.splitlines()
            if not _FINANCE_LINE_RE.search(line)
            or re.match(r"\s*(?:[-•*]\s*)?(price|demand|rent|asking price|قیمت|کرایہ)\b",
                        line, re.I))
    # Price range ("PKR 1.2 - 1.5 Crore", "85 to 90 lakh"): keep the stated
    # lower bound as the amount and report the upper bound, never average.
    rm = re.search(NUMC + r"\s*(?:-|–|to)\s*" + NUMC + r"\s*(crore|cr|lakh|lac|کروڑ|لاکھ)\b", t, re.I)
    if rm:
        mult = 1e7 if rm.group(3).lower() in ("crore", "cr", "کروڑ") else 1e5
        lo = _num(rm.group(1)) * mult; hi = _num(rm.group(2)) * mult
        if lo and hi and hi > lo:
            cur = _currency_in(t[max(0, rm.start() - 20):rm.end() + 20])
            return _price_result(lo, cur, _period_near(t, rm.start(), rm.end()), rm.group(0),
                                 _per_unit_near(t, rm.start(), rm.end()), int(round(hi)))
    # Combined crore+lakh ("2 crore 50 lakh")
    m = re.search(NUM + r"\s*(?:crore|cr|کروڑ)\s*(?:and\s*)?" + NUM + r"\s*(?:lakh|lac|لاکھ)", t, re.I)
    if m:
        val = float(m.group(1)) * 1e7 + float(m.group(2)) * 1e5
        cur = _currency_in(t[max(0, m.start() - 20):m.end() + 20])
        return _price_result(val, cur, _period_near(t, m.start(), m.end()), m.group(0),
                             _per_unit_near(t, m.start(), m.end()))
    # Labelled price lines win over stray amounts (maintenance, related listings).
    labelled = []
    for line in t.splitlines():
        # "Rent: 85,000" and the colon-less "Rent 85,000/month" both count;
        # the value must still parse as an amount, so prose cannot slip in.
        lm = re.match(r"\s*(?:[-•*]\s*)?(price|demand|rent|asking price|قیمت|کرایہ)\s*(?:[:\-]\s*|\s+)(.+)$", line, re.I)
        if lm:
            is_rent = lm.group(1).lower() in ("rent", "کرایہ")
            sub = _labelled_first_amount(lm.group(2), line)
            if sub: labelled.append((is_rent, sub))
            else:
                bare = re.search(r"([\d,]{4,}(?:\.\d+)?)", lm.group(2))
                if bare:
                    labelled.append((is_rent, _price_result(float(bare.group(1).replace(",", "")),
                        _currency_in(lm.group(2)), _period_near(lm.group(2), bare.start(), bare.end()), line.strip(),
                        _per_unit_near(lm.group(2), bare.start(), bare.end()))))
    if labelled:
        non_rent = [p for r, p in labelled if not r]
        pool = non_rent or [p for _, p in labelled]
        return max(pool, key=lambda p: p["amount"])
    return _parse_price_unlabelled(t)

def _parse_price_unlabelled(t):
    # crore / lakh (currency only if explicitly stated near the amount, or
    # stated with the same amount elsewhere on the page, e.g. a headline
    # "Rs 2,40,00,000" plus a description saying "demand 2.4 crore")
    for unit_pat, mult in [(r"crore|cr|کروڑ", 1e7), (r"lakh|lac|لاکھ", 1e5)]:
        m = re.search(NUM + r"\s*(?:" + unit_pat + r")\b", t, re.I)
        if m:
            amount = float(m.group(1)) * mult
            cur = _currency_in(t[max(0, m.start() - 20):m.end() + 20])
            if not cur:
                for val, code, _s, _e, _o in _explicit_currency_amounts(t):
                    if amount and abs(val - amount) / amount <= 0.01:
                        cur = code; break
            return _price_result(amount, cur, _period_near(t, m.start(), m.end()), m.group(0),
                                 _per_unit_near(t, m.start(), m.end()))
    # million / billion with an explicit currency
    m = re.search(NUM + r"\s*(million|billion)\b", t, re.I)
    if m:
        cur = _currency_in(t[max(0, m.start() - 25):m.end() + 25])
        if cur:
            mult = 1e6 if m.group(2).lower() == "million" else 1e9
            return _price_result(float(m.group(1)) * mult, cur,
                                 _period_near(t, m.start(), m.end()), m.group(0),
                                 _per_unit_near(t, m.start(), m.end()))
    # Explicit-currency amounts: "PKR 45,000", "$500,000", "500,000 USD", "AED 1,200,000".
    # A per-unit rate ("PKR 23,874 per Sq. Ft.") is not the total price when a
    # larger non-rate amount exists; keep it only as the per-unit evidence.
    cands = []
    for val, code, s, e, orig in _explicit_currency_amounts(t):
        cands.append((s, _price_result(val, code, _period_near(t, s, e), orig,
                                       _per_unit_near(t, s, e))))
    if not cands:
        # Bare rent amounts ("85,000 per month") carry no currency word;
        # the amount+period pair is still a stated price. Currency stays
        # unstated (the caller warns) — never invented.
        m = re.search(r"([\d,]{4,}(?:\.\d+)?)\s*(?:/\s*month|per\s+month|monthly|/\s*year|per\s+year|per\s+annum)\b", t, re.I)
        if m:
            amount = float(m.group(1).replace(",", ""))
            if amount >= 1000:
                period = "year" if re.search(r"year|annum", m.group(0), re.I) else "month"
                return _price_result(amount, None, period,
                                     m.group(0), _per_unit_near(t, m.start(), m.end()))
        return None
    totals = [c for c in cands if not c[1]["per_unit"]]
    if totals:
        best = min(totals, key=lambda c: c[0])[1]
        rates = [c[1] for c in cands if c[1]["per_unit"]]
        if rates and not best["per_unit"]:
            best = {**best, "per_unit": rates[0]["per_unit"]}
        return best
    return min(cands, key=lambda c: c[0])[1]

def parse_area(text):
    t = normalize_digits(text or "")
    # Combined areas ("1 kanal 5 marla", "5 marla 100 sq ft") are one area.
    combo = re.search(NUMC + r"\s*kanals?(?:\s*(?:,|&|\+|and)\s*|\s+)" + NUMC + r"\s*marlas?\b", t, re.I)
    if combo:
        k, ml = _num(combo.group(1)), _num(combo.group(2))
        if k and ml is not None:
            v = k + ml / 20.0
            return {"value": v, "unit": "kanal", "original": combo.group(0),
                    "conversions": area_conversions(v, "kanal")}
    combo = re.search(NUMC + r"\s*marlas?(?:\s*(?:,|&|\+|and)\s*|\s+)" + NUMC + r"\s*(?:sq\.?\s*(?:ft|feet)|square\s*feet)\b", t, re.I)
    if combo:
        ml, sf = _num(combo.group(1)), _num(combo.group(2))
        if ml and sf is not None:
            v = ml + sf / 272.25
            return {"value": round(v, 4), "unit": "marla", "original": combo.group(0),
                    "conversions": area_conversions(v, "marla")}
    candidates = []  # (score, position, value, unit, original)
    for unit, pat in AREA_UNITS:
        for m in re.finditer(NUMC + r"\s*(?:" + pat + r")\b", t, re.I):
            v = _num(m.group(1))
            if not v: continue
            before = t[max(0, m.start() - 60):m.start()].lower()
            after = t[m.end():m.end() + 40].lower()
            line_before = before.rsplit("\n", 1)[-1]
            score = 0
            if re.search(r"(plot area|covered area|total area|area|size|رقبہ)\s*[:\-]?\s*$", line_before.strip()):
                score += 100
            elif re.search(r"\b(area|plot|house|apartment|flat|land)\b[^.\n]{0,25}$", line_before):
                score += 20
            # "near 1 Kanal park" / "1 kanal park" is the park's size, not the property's
            if re.search(r"\b(near|next to|opposite|facing)\s*$", line_before.strip()):
                score -= 80
            if re.match(r"\s*(park|garden|road|boulevard|masjid|mosque|school|market)\b", after):
                score -= 80
            if m.start() < 200: score += 10  # title / first mention
            candidates.append((score, -m.start(), v, unit, m.group(0)))
    if candidates:
        candidates.sort(reverse=True)
        _, _, v, unit, orig = candidates[0]
        return {"value": v, "unit": unit, "original": orig,
                "conversions": area_conversions(v, unit)}
    # Dimensions e.g. 30x60 — only with plot/dimension context, never room sizes.
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\b", t):
        ctx = t[max(0, m.start() - 60):m.end() + 40].lower()
        if re.search(r"\b(room|bedroom|bathroom|kitchen|lounge|drawing|store|garage)\b", ctx):
            continue
        whole = t.strip()
        if not (re.search(r"\b(plot|dimension|dimensions|size|area|front|depth)\b", ctx)
                or re.fullmatch(r"\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?\s*(?:ft|feet)?", whole, re.I)):
            continue
        # Plot dimensions in PK listings are stated in feet by convention
        # ("30x60 plot"); room dimensions are skipped above, and a bare
        # dimension with no plot/size context never reaches here.
        sqft = float(m.group(1)) * float(m.group(2))
        if 100 <= sqft <= 200000:
            return {"value": sqft, "unit": "sqft", "original": m.group(0) + " ft",
                    "conversions": area_conversions(sqft, "sqft")}
    return None

def _room_assignments(text, specs):
    """Assign numbers to room labels by token adjacency.

    A number between two labels ("Bedrooms 3 Bathrooms 2", "2 TV lounges
    1 drawing room") belongs to the label that does not already have a
    number of its own on its other side. Per-field regex order cannot
    express this, so assignments are computed globally.
    Returns {field: (value, original_text)}.
    """
    t = normalize_digits(text or "")
    labels = []  # (start, end, field)
    for field_name, pats in specs.items():
        for pat in pats:
            for m in _compiled(pat).finditer(t):
                labels.append((m.start(), m.end(), field_name))
    # Drop overlapping label matches, keeping the longest at each start.
    labels.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    kept = []
    for lab in labels:
        if kept and lab[0] < kept[-1][1]:
            continue
        kept.append(lab)
    labels = kept
    words = "|".join(re.escape(w) for w in WORD_NUM)
    numbers = []  # (start, end, value)
    for m in re.finditer(r"(?<![\d.])(\d+)\+\d+(?![\d.])", t):
        numbers.append((m.start(), m.end(), float(m.group(1))))
    # Both scans run left-to-right, so a moving pointer replaces the
    # old any()-over-all-ranges check (quadratic on long pasted text:
    # a 50 KB repeated listing took ~19 s in this function alone).
    taken = sorted((s, e) for s, e, _v in numbers)
    ti = 0
    for m in re.finditer(r"(?<![\d.+])(?:\d+(?:\.\d+)?|" + words + r")(?!\d|\.\d)", t, re.I):
        while ti < len(taken) and taken[ti][1] <= m.start():
            ti += 1
        if ti < len(taken) and taken[ti][0] <= m.start() < taken[ti][1]:
            continue
        v = _num(m.group(0))
        if v is not None:
            numbers.append((m.start(), m.end(), v))
    numbers.sort()

    # Labels are non-overlapping and sorted, numbers are sorted: the
    # only label that can be adjacent to a number is its nearest
    # neighbour on each side (any farther label's gap contains the
    # nearer label's letters, so it can never be a bare [ \t:\-]* gap).
    # Bisect to that neighbour instead of scanning every label/number
    # pair — same assignments, linearithmic instead of quadratic.
    label_starts = [ls for ls, _le, _f in labels]
    label_ends = [le for _ls, le, _f in labels]
    num_starts = [ns for ns, _ne, _v in numbers]
    num_ends = [ne for _ns, ne, _v in numbers]
    _gap_colon = re.compile(r"[ \t:\-]*")
    _gap_space = re.compile(r"[ \t]*")

    def label_before(ns):
        i = bisect.bisect_right(label_ends, ns) - 1
        if i < 0:
            return None
        lab = labels[i]
        return lab if _gap_colon.fullmatch(t[lab[1]:ns]) else None

    def label_after(ne):
        i = bisect.bisect_left(label_starts, ne)
        if i >= len(labels):
            return None
        lab = labels[i]
        return lab if _gap_space.fullmatch(t[ne:lab[0]]) else None

    def has_number_after(label):
        i = bisect.bisect_left(num_starts, label[1])
        return i < len(numbers) and bool(
            _gap_colon.fullmatch(t[label[1]:numbers[i][0]]))

    def has_number_before(label):
        i = bisect.bisect_right(num_ends, label[0]) - 1
        return i >= 0 and bool(_gap_space.fullmatch(t[numbers[i][1]:label[0]]))

    out = {}
    for ns, ne, v in numbers:
        if len(out) >= len(specs):
            break  # every field assigned; later numbers change nothing
        before = label_before(ns)
        after = label_after(ne)
        chosen = None
        if before and after:
            b_free = before[2] not in out
            a_free = after[2] not in out
            if b_free and not a_free:
                chosen = before
            elif a_free and not b_free:
                chosen = after
            elif b_free and a_free:
                if has_number_after(after):
                    chosen = before
                elif has_number_before(before):
                    chosen = after
                else:
                    # "Bedrooms 3 Bathrooms" (trailing label has no
                    # number): the number reads with the label before it.
                    chosen = before
        elif before or after:
            chosen = before or after
        if chosen is None:
            continue
        f = chosen[2]
        if f in out:
            continue
        orig = t[min(ns, chosen[0]):max(ne, chosen[1])]
        out[f] = (v, orig)
    return out

ROOM_RANGES = {"bedrooms": 30, "bathrooms": 30, "kitchens": 10, "floors": 20,
               "parking": 50, "lounges": 10, "drawing_rooms": 10, "servant_rooms": 10}

_ROOM_TOTAL_LABELS = {"bedrooms": r"bed(?:room)?s?", "bathrooms": r"bath(?:room)?s?",
                      "kitchens": r"kitchens?"}


_FLOOR_MARKER = re.compile(
    r"\b(ground|first|second|third|fourth|upper|lower|basement|top)"
    r"\s*(?:floor|storey|story)?\b|\b(per)\s+floor\b", re.I)


def per_floor_room_parts(text):
    """Per-floor room counts: {field: [part, ...]}, one part per floor.

    "Ground Floor: 2 Bedrooms, 2 Bathrooms" + "First Floor: 3
    Bedrooms, 4 Bathrooms" -> bedrooms [2, 3], bathrooms [2, 4].
    The same floor stated twice (chip list + description line) is
    one part, not two. A floor heading on its own line ("Ground
    Floor" then "2 Bedrooms" / "2 Bathrooms" chips) carries to the
    lines under it. Within one sentence a floor marker carries to
    following comma clauses ("Ground Floor: 2 Bedrooms, 2
    Bathrooms" — both counts belong to the ground floor)."""
    t = normalize_digits(text or "")
    if not _FLOOR_MARKER.search(t):
        return {}  # no per-floor breakdown mentioned at all
    by_floor = {}  # floor label -> {field: count} (first value wins)
    heading_floor, heading_ttl = None, 0
    for line in t.splitlines():
        stripped = line.strip()
        # A heading that is not a floor ends the floor-chip section.
        if re.match(r"(?i)(details|description|overview|features|"
                    r"amenities|facilities|location|map|agent|contact)\b",
                    stripped):
            heading_floor, heading_ttl = None, 0
        m_head = _FLOOR_MARKER.fullmatch(stripped.rstrip(":")) \
            if stripped else None
        if m_head:
            heading_floor = (m_head.group(1) or m_head.group(2)).lower()
            # Chips sit right under their floor heading; the heading
            # must not claim room counts far below it (details rows).
            heading_ttl = 8
            continue
        if heading_ttl > 0:
            heading_ttl -= 1
            if heading_ttl == 0:
                heading_floor = None
        for sentence in re.split(r"[.;]", line):
            clauses = re.split(r",|\s+and\s+", sentence, flags=re.I)
            sentence_floor = None
            for clause in clauses:
                m = _FLOOR_MARKER.search(clause)
                if m:
                    sentence_floor = (m.group(1) or m.group(2)).lower()
                floor = sentence_floor or heading_floor
                if not floor:
                    continue
                for name, pat in _ROOM_TOTAL_LABELS.items():
                    mm = re.search(r"(\d+)\s*(?:" + pat + r")\b",
                                   clause, re.I) or \
                        re.search(r"(?:" + pat + r")\s*[:\-]?\s*(\d+)",
                                  clause, re.I)
                    if not mm:
                        continue
                    n = int(mm.group(1))
                    if 0 < n <= ROOM_RANGES[name]:
                        by_floor.setdefault(floor, {}).setdefault(name, n)
    parts = {}
    for floor_counts in by_floor.values():
        for name, n in floor_counts.items():
            parts.setdefault(name, []).append(n)
    return parts


def _per_floor_room_totals(text):
    """Room totals from per-floor breakdowns and explicit totals.

    "Ground floor 2 beds 2 baths, first floor 3 beds 3 baths" is
    5 beds / 5 baths — not the first floor's 2. "Bedrooms: 2+3" is 5.
    An explicitly stated total ("Bedrooms: 5", "total 5 bedrooms")
    wins over the breakdown sum when both are given.
    Returns {field: (total, original_text)}."""
    t = normalize_digits(text or "")
    out = {}
    # Explicit sums: labelled "Bedrooms: 2+3", or "2+3 beds" in a
    # per-floor/total context. A bare "4+1 bedrooms" is a configuration
    # (4 bedrooms + 1 other room) and reads as 4, never summed.
    for name, pat in _ROOM_TOTAL_LABELS.items():
        m = re.search(r"(?:" + pat + r")[ \t]*[:\-][ \t]*"
                      r"(\d+(?:[ \t]*\+[ \t]*\d+)+)", t, re.I)
        if not m:
            for cand in re.finditer(
                    r"(\d+(?:[ \t]*\+[ \t]*\d+)+)[ \t]*(?:" + pat + r")\b",
                    t, re.I):
                line = t[t.rfind("\n", 0, cand.start()) + 1:
                         t.find("\n", cand.end()) if "\n" in t[cand.end():]
                         else len(t)]
                if re.search(r"per\s+floor|floor|total", line, re.I):
                    m = cand
                    break
        if m:
            total = sum(int(x) for x in re.findall(r"\d+", m.group(1)))
            if 0 < total <= ROOM_RANGES[name]:
                out[name] = (total, m.group(0))
    # Per-floor breakdown: parts sum to the total (one part per
    # floor, so a floor stated twice is never double-counted).
    for name, parts in per_floor_room_parts(t).items():
        total = sum(parts)
        if len(parts) >= 2 and name not in out \
                and 0 < total <= ROOM_RANGES[name]:
            out[name] = (total, "per-floor total")
    # Explicit stated totals beat a breakdown sum.
    for name, pat in _ROOM_TOTAL_LABELS.items():
        m = re.search(r"\btotal\s+(?:of\s+)?(\d+)\s*(?:" + pat + r")\b", t, re.I) \
            or re.search(r"\b(\d+)\s*(?:" + pat + r")\s+in\s+total\b", t, re.I) \
            or re.search(r"(?m)^\s*(?:total\s+)?(?:" + pat + r")\s*[:\-]\s*(\d+)\s*$",
                         t, re.I) \
            or re.search(r"\btotal\s+(?:" + pat + r")\s*[:\-]?\s*(\d+)", t, re.I)
        if m:
            total = int(m.group(1))
            if 0 < total <= ROOM_RANGES[name]:
                out[name] = (total, m.group(0).strip())
    return out

def parse_rooms(text):
    out = {}
    specs = {"bedrooms": [r"bed(?:room)?s?", r"beds?", r"bhk", r"سونے کے کمرے", r"بیڈ ?روم", r"کمرے"],
             "bathrooms": [r"bath(?:room)?s?", r"baths?", r"باتھ ?روم", r"غسل خانے"],
             "kitchens": [r"kitchens?", r"کچن", r"باورچی خانے"],
             "floors": [r"floors?", r"storeys?", r"stories", r"manzil(?:ein|en)?", r"منزلیں", r"منزل"],
             "parking": [r"(?:car\s*)?parking(?:\s+for)?(?:\s*spaces?)?", r"garages?", r"پارکنگ", r"گیراج"],
             "lounges": [r"(?:tv\s*)?lounges?", r"ٹی وی لاؤنج", r"لاؤنج"],
             "drawing_rooms": [r"drawing\s*rooms?", r"ڈرائنگ روم"],
             "servant_rooms": [r"servant\s*(?:rooms?|quarters?)", r"ملازم کا کمرہ", r"ملازم کے کمرے"]}
    for k, (v, orig) in _room_assignments(text, specs).items():
        if v is not None and 0 < v <= ROOM_RANGES[k]:
            out[k] = (v if k == "floors" and v != int(v) else int(v), orig)
    # "Ground Floor: 2 Bedrooms" — the 2 is bedrooms, not floors.
    _t = normalize_digits(text or "")
    _explicit_floors = re.search(
        r"\b(?:floors|storeys|stories|number of floors)\s*[:\-]?\s*\d"
        r"|\b\d+\s*(?:floors|storeys|stories)\b"
        r"|\b(?:double|triple|single)[-\s]storey\b", _t, re.I)
    if "floors" in out and not _explicit_floors and re.search(
            r"\b(?:ground|first|second|third|upper|lower|basement|top|per)"
            r"\s*(?:floor|storey)?\b[^.\n]{0,30}\b\d+\s*(?:bed|bath)"
            r"|\bfloor\s*[:\-]\s*\d+\s*(?:bed|bath)", _t, re.I):
        del out["floors"]
    # Per-floor breakdowns / explicit totals beat first-floor counts.
    for k, (v, orig) in _per_floor_room_totals(text).items():
        out[k] = (v, orig)
    # "parking for 2 cars"
    if "parking" not in out:
        m = re.search(r"parking\s+for\s+(?<![\d.])(\d+)", normalize_digits(text or ""), re.I)
        if m and 0 < int(m.group(1)) <= ROOM_RANGES["parking"]:
            out["parking"] = (int(m.group(1)), m.group(0))
    # double / triple / single storey words
    if "floors" not in out:
        m = re.search(r"\b(double|triple|single)[-\s]storey\b", text or "", re.I)
        if m:
            out["floors"] = ({"double": 2, "triple": 3, "single": 1}[m.group(1).lower()], m.group(0))
    # "Ground + 1" / "G+2" means ground floor plus that many upper floors.
    if "floors" not in out:
        m = re.search(r"\b(?:ground|g)\s*\+\s*(\d+)\b", normalize_digits(text or ""), re.I)
        if m and 0 < int(m.group(1)) + 1 <= ROOM_RANGES["floors"]:
            out["floors"] = (int(m.group(1)) + 1, m.group(0))
    # Compact counts: "3BHK", "4BR", "2BHK flat"
    if "bedrooms" not in out:
        m = re.search(r"(?<![\d.])(\d+)\s*(?:bhk|br)\b", normalize_digits(text or ""), re.I)
        if m and 0 < int(m.group(1)) <= ROOM_RANGES["bedrooms"]:
            out["bedrooms"] = (int(m.group(1)), m.group(0))
    return out

AMENITY_FEATURES = {"Swimming Pool", "Gym", "Elevator", "Generator / UPS", "CCTV Security",
                    "Gated Community", "Community Centre", "Jogging Track", "Kids Play Area",
                    "Sauna", "Jacuzzi", "Home Theatre", "EV Charging", "Smart Home"}
NEARBY_FEATURES = {"Near School", "Near Hospital", "Near Mosque", "Near Market", "Near Park",
                   "Near Metro", "Near Airport", "Near University", "Near Main Road"}

def _negated(low, start, end):
    """'Furnished: No', 'no gym', 'unfurnished' must not become features."""
    before = low[max(0, start - 30):start]
    after = low[end:end + 30]
    # "no gym", "no sign of a pool", "without a gym"
    if re.search(r"\b(no|not|without|none)\s+(?:\w+\s+){0,3}$", before): return True
    if before.rstrip().endswith("un"): return True
    # "semi-furnished" is not the bare "Furnished" claim.
    if re.search(r"\bsemi[-\s]$", before): return True
    # "Pool: Not available", "Gym is not available", "Furnished: No"
    if re.match(r"\s*(?:[:\-]\s*)?(?:is\s+)?(not available|not provided|unavailable|no|none|false)\b", after): return True
    # Table-cell shape after text flattening: "Furnished\nNo"
    if re.match(r"\s{1,3}(no|none|false)\b", after): return True
    return False

def _kw_spans(low, kw):
    """Whole-word/phrase spans for a taxonomy keyword (never substring:
    "carpool" must not yield Swimming Pool, "uplift" not Elevator)."""
    pat = r"(?<![a-z])" + re.escape(kw.lower()) + r"(?![a-z])"
    return [(m.start(), m.end()) for m in re.finditer(pat, low)]

def parse_features(text):
    t = normalize_digits(text or ""); low = t.lower(); found = []
    for canon, kws in TAXONOMY.items():
        for kw in kws:
            hit = any(not _negated(low, a, b) for a, b in _kw_spans(low, kw))
            if hit:
                found.append(canon); break
    # "near school and market" states two nearby facts in one phrase.
    _near_map = {"school": "Near School", "market": "Near Market",
                 "hospital": "Near Hospital", "mosque": "Near Mosque",
                 "park": "Near Park", "metro": "Near Metro",
                 "university": "Near University", "airport": "Near Airport"}
    for m in re.finditer(r"\bnear\s+(?:\w+\s+and\s+)?(school|market|hospital|mosque|park|metro|university|airport)\b", low):
        canon = _near_map[m.group(1)]
        if canon not in found and not _negated(low, m.start(), m.end()):
            found.append(canon)
    return found

def canonical_feature(name):
    """Map a verbatim feature label to its canonical taxonomy name when one
    clearly matches; otherwise return the cleaned label unchanged."""
    cleaned = re.sub(r"\s+", " ", str(name or "")).strip(" .•-*✓")
    if not cleaned: return ""
    low = cleaned.lower()
    # A negated label ("Furnished: No", "Pool: Not available") is not a
    # feature at all; the label path keeps it as an extra spec instead.
    if re.search(r"(?:[:\-]|\bis\b)\s*(no|none|false|not available|not provided|unavailable)\s*$", low):
        return ""
    for canon, kws in TAXONOMY.items():
        if low == canon.lower(): return canon
        for kw in kws:
            if kw.lower() == low: return canon
    for canon, kws in TAXONOMY.items():
        for kw in kws:
            if len(kw) >= 4:
                spans = _kw_spans(low, kw)
                if spans:
                    if _negated(low, spans[0][0], spans[0][1]):
                        return ""
                    return canon
    return cleaned

def split_features(items):
    """Separate property features / amenities / nearby, preserving order."""
    features, amenities, nearby = [], [], []
    for item in items or []:
        name = item.get("value") if isinstance(item, dict) else item
        if not name: continue
        if name in NEARBY_FEATURES or re.match(r"(?i)near\s+", str(name)):
            if name not in nearby: nearby.append(name)
        elif name in AMENITY_FEATURES:
            if name not in amenities: amenities.append(name)
        elif name not in features:
            features.append(name)
    return features, amenities, nearby


_GRID_LABELS = {
    "bedrooms", "bedroom", "beds", "bathrooms", "bathroom", "baths", "kitchens",
    "kitchen", "floors", "floor", "storeys", "parking", "lounges", "lounge",
    "drawing rooms", "drawing room", "servant rooms", "servant room",
    "price", "rent", "demand", "asking price", "area", "plot area",
    "covered area", "total area", "location", "type", "property type",
    "purpose", "city", "agent", "agency", "phone", "contact", "whatsapp",
    "mobile", "listing id", "ad id", "property id", "title", "category",
    "status", "finish", "address", "area unit", "unit",
    "قیمت", "کرایہ", "رقبہ", "شہر", "علاقہ", "قسم", "مقصد",
}


def _join_label_lines(text: str) -> str:
    """Copied spec grids and OCR put the label on one line and the value on
    the next ("Bedrooms\\n4"). Join exact-label lines with the following
    line as "Label: value" so the normal parsers can read them."""
    lines = (text or "").splitlines()
    out = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip().strip("•-*").strip()
        key = stripped.rstrip(":").strip().lower()
        if key in _GRID_LABELS and i + 1 < len(lines):
            nxt = lines[i + 1].strip()
            nxt_key = nxt.rstrip(":").strip().lower()
            if nxt and nxt_key not in _GRID_LABELS and not re.match(
                    r"[A-Za-z\u0600-\u06FF ]{2,24}\s*[:\-]\s*\S", nxt):
                out.append(f"{stripped.rstrip(':').strip()}: {nxt}")
                i += 2
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def parse_text(text, source="pasted_text", source_ref=""):
    """Return dict of provenance fields + features + warnings/conflicts/completeness."""
    raw = _join_label_lines(text or ""); t = normalize_digits(raw)
    fields = {}; warnings = []
    def put(name, value, conf=0.8, unit=None, orig=""):
        if name in ("agent_name", "agency_name") and is_junk_party_name(value):
            return
        if value is not None and value != "":
            fields[name] = field(value, source, source_ref, conf, unit, orig or str(value))
    price = parse_price(t)
    if price:
        put("price_amount", price["amount"], 0.9, orig=price["original"])
        if price.get("currency"):
            put("price_currency", price["currency"], 0.9, orig=price["original"])
        else:
            warnings.append("A price amount was found but no currency was stated; please add the currency.")
        if price["period"]: put("price_period", price["period"], 0.9, orig=price["original"])
        if price.get("per_unit"): put("price_per_unit", price["per_unit"], 0.85, orig=price["original"])
        if price.get("range_max"):
            warnings.append(f"The price was given as a range (up to {price['range_max']:,}); "
                            "the lower figure is shown — please confirm the exact price.")
    area = parse_area(t)
    if area:
        put("area_value", area["value"], 0.9, unit=area["unit"], orig=area["original"])
        put("area_unit", area["unit"], 0.9, orig=area["original"])
    for k, (v, orig) in parse_rooms(t).items():
        put(k, v, 0.85, orig=orig)
    # Category/city/purpose by context (earliest/title mention wins),
    # not by list order; agency-office mentions are penalised.
    def _context_score(pos, before=""):
        score = 1000 - min(pos, 1000)
        if pos < 250: score += 500
        if re.search(r"(agency|agent|our office|office in|head office|branch)\W{0,20}$", before.lower()):
            score -= 800
        return score
    best_cat = None
    for cat, pat in CATEGORIES:
        for m in re.finditer(pat, t, re.I):
            before = t[max(0, m.start() - 40):m.start()]
            if cat == "commercial" and re.search(r"(agency|agent|our|head|branch)\s*$", before.lower()):
                continue
            sc = _context_score(m.start(), before)
            if best_cat is None or sc > best_cat[0]: best_cat = (sc, cat, m.group(0))
    if best_cat: put("category", best_cat[1], 0.7, orig=best_cat[2])
    purpose_hits = []
    for val, pat in [("rent", r"for rent|to let|for lease|available for rent|baraye\s+kiraya|barai\s+kiraya|کرائے کے لیے|کرایہ"), ("sale", r"for sale|available for sale|baraye\s+farokht|barai\s+farokht|برائے فروخت|فروخت کے لیے")]:
        for m in re.finditer(pat, t, re.I):
            if re.search(r"previously|earlier|was\s*$", t[max(0, m.start() - 20):m.start()].lower()):
                continue
            purpose_hits.append((m.start(), val, m.group(0)))
    if purpose_hits:
        purpose_hits.sort(); put("purpose", purpose_hits[0][1], 0.85, orig=purpose_hits[0][2])
    elif price and price["period"]: put("purpose", "rent", 0.6)
    best_city = None
    for city in CITIES:
        for m in re.finditer(re.escape(city), t, re.I):
            before = t[max(0, m.start() - 40):m.start()]
            sc = _context_score(m.start(), before)
            if best_city is None or sc > best_city[0]: best_city = (sc, city, m.group(0))
    if best_city: put("city", best_city[1], 0.75, orig=best_city[2])
    m = re.search(r"(?:built|construction year|year built|تعمیر)\D{0,20}((?:19|20)\d{2})", t, re.I)
    if not m: m = re.search(r"((?:19|20)\d{2})\s*(?:built|constructed|model)\b", t, re.I)
    if m: put("construction_year", int(m.group(1)), 0.7, orig=m.group(0))
    # Listing / ad reference stated in the text itself.
    m = re.search(r"(?:listing\s*(?:id|no\.?|number)|ad\s*id|property\s*id|reference|ref\.?)\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9\-]{2,30})", t, re.I)
    if m: put("listing_id", m.group(1), 0.8, orig=m.group(0))
    if re.search(r"under construction|زیر تعمیر", t, re.I): put("construction_status", "under_construction", 0.8)
    elif re.search(r"ready to move|فوری قبضہ", t, re.I): put("construction_status", "ready", 0.8)
    # Labelled lines ("Location: DHA Phase 6, Lahore", "Type: House", …) —
    # the common shape of a big pasted listing text box, EN and Urdu.
    _labels = {
        "title": ("title", "عنوان"), "category": ("type", "property type", "category", "قسم"),
        "purpose": ("purpose", "for", "مقصد"), "city": ("city", "شہر"),
        "area_name": ("area", "locality", "علاقہ"), "address": ("address", "پتہ"),
        "finish": ("finish", "finishing"), "construction_status": ("status", "حالت"),
        "listing_id": ("listing id", "ad id", "property id", "reference", "ref"),
        "agent_name": ("agent", "seller", "listed by", "contact person"),
        "agency_name": ("agency", "dealer", "company"),
        "agent_phone": ("phone", "call", "whatsapp", "contact", "mobile"),
    }
    _area_unit_label = None; _area_number_label = None; _covered_number_label = None
    extra_specs = []
    _known_labels = {n for names in _labels.values() for n in names} | {
        "location", "located in", "محل وقوع", "price", "demand", "rent", "area", "plot area",
        "covered area", "bedrooms", "beds", "bathrooms", "baths", "kitchens", "floors",
        "parking", "lounges", "lounge", "drawing rooms", "drawing room", "servant rooms",
        "servant room", "features", "amenities", "contact", "call", "phone", "whatsapp",
        "email", "website", "agent", "agency", "قیمت", "کرایہ", "رقبہ",
        "listing id", "ad id", "property id", "reference", "ref", "area unit", "unit",
        "seller", "listed by", "dealer", "company", "mobile", "contact person", "title"}
    for line in raw.splitlines():
        m = re.match(r"\s*[-•*]?\s*([A-Za-z\u0600-\u06FF ]{2,24})\s*[:\-]\s*(.+)$", line)
        if not m: continue
        key, val = m.group(1).strip().lower(), m.group(2).strip(" .")
        if not val or len(val) > 200: continue
        # Split area labels ("Area unit: Marla" + "Area: 5") combine into
        # one area; a bare number is never a locality name.
        if key in ("area unit", "unit"):
            for unit, pat in AREA_UNITS:
                if re.fullmatch(pat, val, re.I): _area_unit_label = unit; break
            continue
        # Covered (built) area is its own fact, distinct from plot area:
        # conflating them created false conflicts and lost one figure.
        if key == "covered area":
            ca = parse_area(val)
            if ca:
                put("covered_area", ca["value"], 0.9, unit=ca["unit"], orig=line.strip())
                put("covered_area_unit", ca["unit"], 0.9, orig=line.strip())
            elif re.fullmatch(r"[\d,]+(?:\.\d+)?", val):
                _covered_number_label = (val, line.strip())
            continue
        if key in ("area", "plot area", "total area") and re.fullmatch(r"[\d,]+(?:\.\d+)?", val):
            _area_number_label = (val, line.strip()); continue
        if key == "agent_phone" or key in ("phone", "call", "whatsapp", "contact", "mobile"):
            phones = detect_branding(val)["phones"]
            if phones: put("agent_phone", phones[0], 0.9, orig=line.strip())
            continue
        if key not in _known_labels and not detect_branding(val)["phones"]:
            item = {"label": m.group(1).strip(), "value": val}
            if item not in extra_specs and len(extra_specs) < 30: extra_specs.append(item)
        for field_name, names in _labels.items():
            if key in names:  # labelled value beats free-text heuristic
                v = val
                if field_name == "category":
                    for cat, pat in CATEGORIES:
                        if re.search(pat, val, re.I): v = cat; break
                if field_name == "purpose":
                    v = "rent" if re.search(r"rent|kiraya|کرای", val, re.I) else \
                        "sale" if re.search(r"sale|farokht|فروخت", val, re.I) else val.lower()
                if field_name == "area_name" and parse_area(val) and re.fullmatch(
                        r"[\d.,]+\s*[A-Za-z. ]+", val):
                    continue
                if field_name == "agent_name" and "," in v:
                    who, _, firm = v.partition(",")
                    if who.strip() and firm.strip():
                        put("agency_name", firm.strip(), 0.85, orig=line.strip())
                        v = who.strip()
                put(field_name, v, 0.9, orig=line.strip())
        if key in ("location", "located in", "محل وقوع"):
            parts = [x.strip() for x in re.split(r"[,،]", val) if x.strip()]
            city_found = next((c for c in CITIES if any(c.lower() == x.lower() for x in parts)), None)
            rest = [x for x in parts if not city_found or x.lower() != city_found.lower()]
            # "DHA Phase 6, Sahiwal": with 2+ parts the last is the city
            # even when it is not in the known-city list (mirrors the DOM
            # path). A single part stays an area name, never a guessed city.
            if not city_found and len(parts) >= 2 and not parse_area(parts[-1]):
                city_found = parts[-1]
                rest = parts[:-1]
            if rest: put("area_name", ", ".join(rest), 0.9, orig=line.strip())
            if city_found: put("city", city_found, 0.9, orig=line.strip())
    if _area_number_label and _area_unit_label and "area_value" not in fields:
        v = _num(_area_number_label[0])
        if v:
            put("area_value", v, 0.9, unit=_area_unit_label, orig=_area_number_label[1])
            put("area_unit", _area_unit_label, 0.9, orig=_area_number_label[1])
    if _covered_number_label:
        v = _num(_covered_number_label[0])
        if v and _area_unit_label:
            put("covered_area", v, 0.9, unit=_area_unit_label, orig=_covered_number_label[1])
            put("covered_area_unit", _area_unit_label, 0.9, orig=_covered_number_label[1])
        elif v:
            # A bare covered-area number with no stated unit is surfaced
            # verbatim, never guessed into a unit.
            extra_specs.append({"label": "Covered Area",
                                "value": f"{_covered_number_label[0]} (unit not stated)"})
    # Agent/agency/phone stated in the listing text (kept as reviewable
    # facts; the brochure still prints the user's own company profile).
    _brand = detect_branding(raw)
    if _brand["agent_names"] and "agent_name" not in fields:
        put("agent_name", _brand["agent_names"][0], 0.7)
    if _brand["company_names"] and "agency_name" not in fields:
        put("agency_name", _brand["company_names"][0], 0.7)
    if _brand["phones"] and "agent_phone" not in fields:
        put("agent_phone", _brand["phones"][0], 0.7)
    # Well-known locality shapes mentioned inline ("in DHA Phase 6, Lahore")
    if "area_name" not in fields:
        m = re.search(r"\b(DHA(?:\s+Phase)?\s*\d+|Bahria Town(?:\s+Phase\s*\d+)?|"
                      r"Bahria Orchard|Lake City|Valencia Town|Wapda Town|Johar Town|"
                      r"Gulberg(?:\s*[IVX0-9]+)?|Model Town|Cantt|Clifton|Gulshan(?:-e-\w+)?|"
                      r"North Nazimabad|F-\d+|G-\d+|E-\d+|I-\d+|B-\d+)\b", t)
        if m: put("area_name", m.group(1).strip(), 0.75, orig=m.group(0))
    if re.search(r"grey structure|gray structure|گرے اسٹرکچر", t, re.I):
        put("construction_status", "grey_structure", 0.8)
    elif re.search(r"brand new|newly built|نیا تعمیر", t, re.I) and "construction_status" not in fields:
        put("construction_status", "newly_built", 0.7)
    feats = parse_features(t)
    # Bullet lines under a Features/Amenities heading become features verbatim.
    in_feats = False
    for line in raw.splitlines():
        stripped = line.strip()
        if re.match(r"(features|amenities|خصوصیات|سہولتیں)\s*:?$", stripped, re.I):
            in_feats = True; continue
        if in_feats:
            m = re.match(r"^[-•*✓]\s*(.{3,60})$", stripped)
            if m:
                item = m.group(1).strip(" .")
                if item and not detect_branding(item)["phones"] and item not in feats:
                    feats.append(item)
            elif stripped and not re.match(r"^[-•*✓]", stripped):
                in_feats = False
    features, amenities, nearby = split_features(feats)
    # Crore/Lakh price with no currency on a Pakistan-context listing
    # (PK city, marla/kanal area, Pakistan/Urdu wording): fill PKR at
    # low confidence and say so — a marked check, never a silent guess.
    # Without that context the currency stays missing with its warning.
    if price and "price_currency" not in fields \
            and re.search(r"crore|lakh|lac|کروڑ|لاکھ", price.get("original") or "", re.I):
        pk_context = (
            (fields.get("city") or {}).get("value") in CITIES
            or (fields.get("area_unit") or {}).get("value") in ("marla", "kanal")
            or re.search(r"pakistan|پاکستان|marlas?\b|kanals?\b", t, re.I))
        if pk_context:
            put("price_currency", "PKR", 0.55, orig=price["original"])
            warnings = [w for w in warnings if "no currency was stated" not in w]
            warnings.append(
                "Currency was not stated with the Crore/Lakh price; PKR has "
                "been filled in as a check — please confirm it.")
    return {"fields": fields, "features": features, "amenities": amenities,
            "nearby": nearby, "extra_specs": extra_specs, "warnings": warnings}

CORE = ["title","price_amount","city","area_value","bedrooms","bathrooms","category","purpose","description_clean"]

def _core_for(fields: dict) -> list:
    """Plots and commercial units have no bedrooms/bathrooms to find;
    counting them as 'missing' makes complete extractions look partial."""
    cat = str((fields or {}).get("category", {}).get("value") or "").lower()
    if cat in ("plot", "plots", "commercial"):
        return [k for k in CORE if k not in ("bedrooms", "bathrooms")]
    return CORE

def completeness(fields: dict, conflicts=None, photos_count=None,
                 photos_failed=False) -> float:
    """Honest completeness: 100% only when every core field is present,
    no value conflicts, and (when photo state is known) at least one
    photo arrived and none failed. A conflicted core field counts
    half; photos count as one more core item when their state is
    known, so a listing with no photos can never claim 100%."""
    core = _core_for(fields)
    have = sum(1 for k in core if fields.get(k, {}).get("value") not in (None, ""))
    total = len(core)
    if photos_count is not None:
        total += 1
        if photos_count:
            have += 1
    conflicted = {str(c.get("field")) for c in (conflicts or [])
                  if isinstance(c, dict) and c.get("field") in core}
    have -= 0.5 * len(conflicted)
    score = max(0.0, have) / total if total else 0.0
    if photos_failed:
        # Some photos could not be brought in: complete-looking fields
        # must not hide that.
        score = min(score, 0.94)
    if conflicted or (photos_count is not None and not photos_count):
        score = min(score, 0.99)
    return round(score, 2)

def missing_fields(fields: dict) -> list:
    return [k for k in _core_for(fields) if (fields or {}).get(k, {}).get("value") in (None, "")]

def detect_conflicts(candidates: dict) -> list:
    """candidates: field -> list of distinct values seen from different sources."""
    out = []
    # Area conflicts are unit-aware: candidates recorded as sq-ft
    # (area_value_sqft) compare like with like, so "10 marla" vs
    # "5445 sq ft" (the same area) is not a false blocking conflict.
    sqft_vals = [float(v) for v in (candidates.get("area_value_sqft") or [])
                 if v not in (None, "")]
    if len(set(round(v, 1) for v in sqft_vals)) > 1:
        if not (max(sqft_vals) > 0 and (max(sqft_vals) - min(sqft_vals)) / max(sqft_vals) <= 0.01):
            shown = ", ".join(f"{v:,.0f} sq ft" for v in sorted(set(round(v) for v in sqft_vals)))
            out.append({"field": "area_value",
                        "values": [str(int(round(v))) for v in sorted(set(sqft_vals))],
                        "blocking": True,
                        "message": f"Conflicting area values found: {shown}. Please verify the correct one."})
    for name in ("price_amount", "bedrooms", "bathrooms", "kitchens",
                 "floors", "parking", "lounges", "drawing_rooms", "servant_rooms"):
        vals = [v for v in candidates.get(name, []) if v not in (None, "")]
        uniq = sorted(set(str(v) for v in vals))
        if len(uniq) > 1:
            # numeric tolerance 1%
            try:
                nums = [float(v) for v in uniq]
                if max(nums) > 0 and (max(nums) - min(nums)) / max(nums) <= 0.01: continue
            except Exception: pass
            out.append({"field": name, "values": uniq, "blocking": True,
                        "message": f"Conflicting {name.replace('_',' ')} values found: {', '.join(uniq)}. Please verify the correct one."})
    # Descriptive conflicts are surfaced for review but do not block like
    # conflicting numbers do (e.g. structured data says "house", a breadcrumb
    # says "plot" — the user picks, the brochure never guesses silently).
    for name in ("category", "purpose", "city", "area_unit", "price_currency"):
        vals = [str(v).strip() for v in candidates.get(name, []) if v not in (None, "")]
        uniq = sorted({v.lower() for v in vals})
        if len(uniq) > 1:
            shown = sorted({v for v in vals})
            out.append({"field": name, "values": shown, "blocking": False,
                        "message": f"Conflicting {name.replace('_',' ')} values found: {', '.join(shown)}. Please verify the correct one."})
    return out

def find_duplicates(items: list) -> list:
    seen, dups = {}, []
    for it in items:
        key = re.sub(r"\W+", "", str(it).lower())
        if key in seen: dups.append(it)
        seen[key] = it
    return dups

def clean_description(text: str) -> str:
    """Cleanup whitespace/repeated lines only; never changes numbers or meaning."""
    lines, seen = [], set()
    for ln in (text or "").splitlines():
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if not ln: continue
        key = ln.lower()
        if key in seen: continue
        seen.add(key); lines.append(ln)
    out = "\n".join(lines)
    out = re.sub(r"([.!?])\s+", r"\1 ", out)
    return out.strip()

def generate_description(fields: dict, features: list) -> str:
    """Template description from verified/present fields ONLY."""
    def v(k):
        f = fields.get(k) or {}; return f.get("value")
    facts = [k for k in ("category", "purpose", "area_value", "price_amount",
             "bedrooms", "bathrooms", "city", "area_name") if v(k)]
    if len(facts) < 2:
        return ""
    parts = []
    cat = v("category") or "property"; purpose = v("purpose")
    beds, baths = v("bedrooms"), v("bathrooms")
    area_v, area_u = v("area_value"), v("area_unit")
    city, area_name = v("city"), v("area_name")
    lead = "This"
    if beds: lead += f" {beds}-bedroom"
    lead += f" {cat}"
    if area_v and area_u: lead += f" of {area_v:g} {area_u}" if isinstance(area_v,(int,float)) else f" of {area_v} {area_u}"
    loc = ", ".join(str(x) for x in [area_name, city] if x)
    if loc: lead += f" in {loc}"
    if purpose: lead += f" is available for {purpose}"
    parts.append(lead + ".")
    bits = []
    if baths: bits.append(f"{baths} bathroom{'s' if baths != 1 else ''}")
    if v("kitchens"): bits.append(f"{v('kitchens')} kitchen{'s' if v('kitchens') != 1 else ''}")
    if v("floors"): bits.append(f"{v('floors')} floor{'s' if v('floors') != 1 else ''}")
    if v("parking"): bits.append(f"parking for {v('parking')} car{'s' if v('parking') != 1 else ''}")
    if v("lounges"): bits.append(f"{v('lounges')} lounge{'s' if v('lounges') != 1 else ''}")
    if v("drawing_rooms"): bits.append(f"{v('drawing_rooms')} drawing room{'s' if v('drawing_rooms') != 1 else ''}")
    if v("servant_rooms"): bits.append(f"{v('servant_rooms')} servant room{'s' if v('servant_rooms') != 1 else ''}")
    if bits: parts.append("It includes " + ", ".join(bits) + ".")
    if features: parts.append("Features include " + ", ".join(features[:10]) + ".")
    if v("price_amount"):
        parts.append("Price: " + format_money(v("price_amount"), v("price_currency"), v("price_period")) + ".")
    return " ".join(parts)

def strip_contact_lines(text: str) -> str:
    """Remove contact/branding sentences (phone/email/url/handle) from a
    description, keeping the seller's other wording and all numbers."""
    keep = []
    for line in (text or "").splitlines():
        sentences = re.split(r"(?<=[.!?])\s+", line.strip())
        good = []
        for sent in sentences:
            if not sent.strip(): continue
            b = detect_branding(sent)
            if b["phones"] or b["emails"] or b["urls"] or b["handles"]:
                continue
            if re.search(r"(?i)\b(contact|call|whatsapp)\b[^.]{0,40}\b(agent|agency|dealer)\b", sent):
                continue
            # Contact call-to-action with no number attached ("Contact
            # Ahmed for details", "Call now", "WhatsApp us today") is
            # still the previous seller's contact line, not description.
            # Anchored patterns keep "a call bell is installed" etc.
            if re.search(r"(?i)^\s*(please\s+)?(contact|call|whatsapp|message|"
                         r"reach out|get in touch)\b", sent) \
                    or re.search(r"(?i)\b(contact|call|whatsapp|message)\s+"
                                 r"(us|me|now|today|the seller|the owner|"
                                 r"our (team|office|agent))\b", sent) \
                    or re.search(r"(?i)\bfor\s+(more\s+)?(info|information|"
                                 r"details|a visit|viewing|booking)\b[^.]{0,30}"
                                 r"\b(contact|call|whatsapp)\b", sent):
                continue
            good.append(sent.strip())
        if good: keep.append(" ".join(good))
    return clean_description("\n".join(keep))

# ---------- Branding detection ----------
PHONE_RE = re.compile(r"(?:\+92|0092|0)?[\s\-]?3\d{2}[\s\-]?\d{7}\b|(?:\+92|0)\d{2,4}[\s\-]?\d{6,8}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"]+", re.I)
HANDLE_RE = re.compile(r"@[A-Za-z0-9_.]{3,30}\b")

def is_junk_party_name(name) -> bool:
    """Section headings that must never be saved as an agency/agent:
    "Similar Properties", "Related Listings", "Recommended Homes", …"""
    norm = re.sub(r"[^a-z ]+", " ", str(name or "").lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return True
    if norm in ("properties", "listings", "homes", "houses", "real estate",
                "agency", "agent", "seller", "contact", "description",
                "details", "features", "amenities", "location", "price",
                "similar", "related", "recommended"):
        return True
    return bool(re.match(
        r"(similar|related|recommended|recommendations|other|more|nearby|"
        r"suggested|popular|featured|latest|best|top)\b.*\b"
        r"(properties|listings|homes|houses|ads)\b", norm))


def normalize_phone(p: str) -> str:
    d = re.sub(r"\D", "", normalize_digits(p))
    if d.startswith("0092"): d = d[2:]
    if d.startswith("92") and len(d) == 12: d = "0" + d[2:]
    return d

def detect_branding(text: str, extra: dict | None = None) -> dict:
    t = normalize_digits(text or "")
    phones = sorted({normalize_phone(m.group(0)) for m in PHONE_RE.finditer(t)})
    phones = [p for p in phones if 10 <= len(p) <= 12]
    emails = sorted(set(EMAIL_RE.findall(t)))
    # Handles are scanned with emails removed so "old@example.com" does not
    # also report a bogus "@example.com" social handle.
    no_emails = EMAIL_RE.sub(" ", t)
    out = {"phones": phones, "emails": emails,
           "urls": sorted(set(URL_RE.findall(t))), "handles": sorted(set(HANDLE_RE.findall(no_emails))),
           "company_names": [], "agent_names": []}
    # Name patterns run on single-line text so a name on one line and an
    # agency on the next are not glued into one bogus company name.
    flat = re.sub(r"\n+", ". ", text or "")
    for pat, key in [(r"(?:contact|call|agent|dealing by|listed by|seller|رابطہ)[:\s]+([A-Z][A-Za-z]+(?:\s[A-Z][A-Za-z]+){0,2})", "agent_names"),
                     (r"([A-Z][A-Za-z&]+(?:\s[A-Z][A-Za-z&]+){0,3}\s(?:Real Estate|Properties|Builders|Developers|Associates|Estate))", "company_names")]:
        for m in re.finditer(pat, flat):
            name = m.group(1).strip()
            # "Contact Old Agency Real Estate" is the agency, not "Contact…"
            name = re.sub(r"^(?:Contact|Call|Listed by|The|By)\s+", "", name)
            if name and not is_junk_party_name(name) and name not in out[key]:
                out[key].append(name)
    if extra:
        for k, v in extra.items():
            if not v: continue
            if isinstance(v, list):
                cur = out.get(k) or []
                out[k] = sorted(set(cur) | {str(x) for x in v if x})
            elif k not in out or not out[k]:
                out[k] = v
    return out


_LABEL_LINE = re.compile(  # label lines stripped from descriptions
    r"^\s*(price|demand|rent|area|plot area|covered area|bedrooms?|beds?|bathrooms?|baths?|"
    r"kitchens?|floors?|parking(?: for \d+ cars?)?|built|features|amenities|description|details|type|property type|purpose|city|location|address|contact|call|"
    r"phone|whatsapp|email|website|agent|agency|dealer|seller|listed by|listing id|ad id|property id|reference|ref|قیمت|کرایہ|رقبہ|بیڈ ?روم|باتھ ?روم|شہر|پتہ|رابطہ|تفصیل)"
    r"\s*[:\-]", re.I)

def title_from_paste(text: str) -> str:
    """First meaningful headline line of a pasted listing (not a price/label/
    contact line). Returns '' when nothing looks like a title."""
    for line in (text or "").splitlines():
        ln = re.sub(r"\s+", " ", line).strip(" -•*")
        if not (8 <= len(ln) <= 160): continue
        if _LABEL_LINE.match(ln): continue
        b = detect_branding(ln)
        if b["phones"] or b["emails"] or b["urls"]: continue
        if parse_price(ln) and len(ln) < 40: continue
        if not re.search(r"[A-Za-z\u0600-\u06FF]{3,}", ln): continue
        return ln
    return ""

def description_from_paste(text: str) -> str:
    """Description paragraphs from a pasted listing: drops the title, labelled
    spec lines and contact/branding lines, keeps the seller's own wording."""
    title = title_from_paste(text)
    keep = []
    for line in (text or "").splitlines():
        ln = line.strip()
        if not ln: continue
        if title and ln.strip(" -•*") == title: continue
        dm = re.match(r"(?i)(?:description|details|تفصیل)\s*[:\-]\s*(.+)$", ln)
        if dm:
            keep.append(dm.group(1).strip()); continue
        if _LABEL_LINE.match(ln): continue
        b = detect_branding(ln)
        if b["phones"] or b["emails"] or b["urls"] or b["handles"]: continue
        if re.match(r"^[-•*✓]\s*.{3,60}$", ln): continue  # feature bullets
        keep.append(ln)
    return clean_description("\n".join(keep))
