import re

URDU_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
_TRANS = {ord(c): str(i) for i, c in enumerate(URDU_DIGITS)}
_TRANS.update({ord(c): str(i) for i, c in enumerate(ARABIC_DIGITS)})
_TRANS[ord("٫")] = "."; _TRANS[ord("٬")] = ","

def normalize_digits(s: str) -> str:
    return (s or "").translate(_TRANS)

def field(value, source="manual", source_ref="", confidence=0.5, unit=None, original_text="", verified=False):
    return {"value": value, "unit": unit, "source": source, "source_ref": source_ref,
            "confidence": round(float(confidence), 2), "verified_by_user": bool(verified),
            "original_text": original_text or ("" if value is None else str(value))}

def format_pkr(amount, period=None) -> str:
    if amount is None: return ""
    try: amount = float(amount)
    except Exception: return str(amount)
    if amount >= 1e7:
        v = amount / 1e7; s = f"PKR {v:.2f}".rstrip("0").rstrip(".") + " Crore"
    elif amount >= 1e5:
        v = amount / 1e5; s = f"PKR {v:.2f}".rstrip("0").rstrip(".") + " Lakh"
    else:
        s = "PKR " + f"{amount:,.0f}"
    if period: s += f"/{period}"
    return s

CURRENCY_SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "AED": "AED "}

def format_money(amount, currency=None, period=None) -> str:
    """Format a price only with a currency that was actually seen.
    Unknown/absent currency -> plain grouped number, never assumed PKR."""
    if amount is None: return ""
    cur = str(currency or "").strip().upper()
    if cur == "PKR":
        return format_pkr(amount, period)
    try: amount = float(amount)
    except Exception: return str(amount)
    num = f"{amount:,.0f}" if amount == int(amount) else f"{amount:,.2f}".rstrip("0").rstrip(".")
    if cur in CURRENCY_SYMBOLS:
        s = CURRENCY_SYMBOLS[cur] + num
    elif cur:
        s = f"{cur} {num}"
    else:
        s = num
    if period: s += f"/{period}"
    return s

def format_pk_number(n) -> str:
    """Pakistani/Indian digit grouping: 1,25,00,000"""
    if n is None: return ""
    neg = n < 0; s = str(int(abs(n)))
    if len(s) <= 3: out = s
    else:
        head, tail = s[:-3], s[-3:]; parts = []
        while len(head) > 2: parts.insert(0, head[-2:]); head = head[:-2]
        if head: parts.insert(0, head)
        out = ",".join(parts + [tail])
    return ("-" if neg else "") + out

# Area conversions to sq ft. 1 marla = 272.25 sq ft (standard PK), 1 kanal = 20 marla.
AREA_TO_SQFT = {"sqft": 1.0, "sqyd": 9.0, "sqm": 10.7639, "marla": 272.25,
                "kanal": 5445.0, "acre": 43560.0}
def convert_area(value, from_unit, to_unit):
    if value is None or from_unit not in AREA_TO_SQFT or to_unit not in AREA_TO_SQFT: return None
    return round(float(value) * AREA_TO_SQFT[from_unit] / AREA_TO_SQFT[to_unit], 4)

def area_conversions(value, unit) -> dict:
    return {u: convert_area(value, unit, u) for u in AREA_TO_SQFT}

def safe_slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:80] or "item"
