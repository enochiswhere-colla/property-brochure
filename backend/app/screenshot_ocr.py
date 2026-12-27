"""Screenshot OCR cleanup + field reconciliation.

Why this exists (2026-12-27, Waleed's real Zameen screenshots): OCR used to
run English+Urdu together by default, so English listings and even photo
galleries came back full of Urdu-script garbage, icon digits were read as
bedroom counts ("2 Bedrooms 6 Beds" -> bedrooms=2), the clipped title
"5 MARLA" was read as "9 MARLA" and beat the spec chips, home-loan figures
sat next to the price, and browser chrome became the description.

Rules here, in order:
1. English first. Urdu OCR runs only when the user selects it, or when the
   English pass finds almost no real words (detected Urdu) — see
   ``needs_urdu_retry`` / ``ocr_text_score``.
2. Upscale + grayscale/contrast preprocessing before OCR (small spec-chip
   text reads far better at ~2x).
3. Reject garbage lines (photo noise, symbol soup, stray-script fragments,
   browser chrome, home-loan figures) instead of handing them to the
   parser as if they were listing facts.
4. Reconcile the core fields from the cleaned text with context weights:
   a labelled spec ("Area 5 Marla", "Bedrooms: 6", the Beds/Baths/Marla
   chip row) outranks a title line, so one misread title digit cannot
   create a wrong value or a false blocking conflict. Nothing is invented:
   every value chosen was read somewhere in the screenshot text, and the
   user still checks everything in Check details.
"""
import re

from .utils import field, normalize_digits

# --------------------------------------------------------------------------
# Word quality scoring (English-first / detected-Urdu decision)
# --------------------------------------------------------------------------

_ABBREV = {"pkr", "cbs", "dha", "cd", "tv", "ac", "ups", "cctv", "id", "sq", "ft", "yd"}
_VOWEL = re.compile(r"[aeiouy]", re.I)
_LATIN_TOKEN = re.compile(r"[A-Za-z]+")
# Arabic-script LETTERS only: the full block also contains digits and
# punctuation that photo garbage is full of.
_ARABIC_TOKEN = re.compile(r"[\u0621-\u064A\u066E-\u06D3]+")


def _latin_real_words(line: str) -> list[str]:
    out = []
    for tok in _LATIN_TOKEN.findall(line or ""):
        low = tok.lower()
        if len(tok) >= 3 and (_VOWEL.search(tok) or low in _ABBREV):
            out.append(tok)
        elif low in _ABBREV:
            out.append(tok)
    return out


def _arabic_real_words(line: str) -> list[str]:
    return [t for t in _ARABIC_TOKEN.findall(line or "") if len(t) >= 3]


def ocr_text_score(text: str) -> int:
    """How many real words (English or Urdu) a raw OCR result contains.

    Photo-gallery garbage scores ~0; a real English or Urdu listing scores
    well into double figures. Used to decide whether an English-first pass
    found anything and whether an Urdu retry actually did better.
    """
    # Score only lines that survive garbage rejection: raw photo noise
    # contains enough accidental "words" to look readable otherwise.
    score = 0
    for line in clean_ocr_text(text).splitlines():
        score += len(_latin_real_words(line))
        arabic = _arabic_real_words(line)
        if len(arabic) >= 3:
            score += len(arabic)
    return score


def needs_urdu_retry(english_text: str) -> bool:
    """English pass found almost nothing real -> the screenshot may be Urdu
    (or a photo with no words; the retry result is then discarded by score
    and the screenshot is honestly reported as unreadable)."""
    return ocr_text_score(english_text) < 4


# --------------------------------------------------------------------------
# Line cleanup
# --------------------------------------------------------------------------

_BIDI = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufffd]")
_KEYWORDS = re.compile(
    r"\b(details?|description|amenities|features?|bedrooms?|bathrooms?|beds|baths|"
    r"property|purpose|posted|price|demand|rent|marla|kanal|crore|lakh|lac|"
    r"house|plot|flat|apartment|villa|portion|penthouse|townhouse|farmhouse|"
    r"for sale|for rent|location|parking|flooring|drawing room|community|"
    r"mosque|maintenance|security|electricity|gated|kitchen|lounge|terrace|"
    r"balcony|garden|lawn|barbeque|barbecue|facilities|rooms|area|kitchens?|"
    r"floors?|storeys?|servant|drawing|dining|study|basement|rooftop|"
    r"furnished|solar|generator|water|gas available|sui gas)\b|"
    r"قیمت|کروڑ|لاکھ|مرلہ|مرلے|کنال|بیڈ|باتھ|مکان|فروخت|کرایہ|رقبہ|شہر|علاقہ|تفصیل|خصوصیات", re.I)
_SPEC = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:beds?|baths?|marla|kanal|crore|lakh|lac|sq\.?\s*(?:ft|yd|m)|"
    r"square\s+(?:feet|yards|meters|metres)|acres?)\b|"
    r"\bpkr\s*[\d,]+(?:\.\d+)?|"
    r"\b(?:bedrooms?|bathrooms?|kitchens?|floors?|parking(?:\s+spaces?)?|area|"
    r"property\s+(?:type|id)|purpose|posted\s+on)\s*:?\s*\d)", re.I)
_CHROME = re.compile(
    r"(import\s+favou?rites|send\s+page|report\s+this\s+property|safety\s+tips|"
    r"show\s+(?:less|all)\b|https?://|www\.|\.com/|\.pk/|"
    r"\bchat\b.*\bimport\b)", re.I)
_TAB_LABELS = ("description", "amenities", "location", "agency details", "home loan")


def _strip_loan_figures(line: str) -> str:
    """Home-loan / down-payment figures are finance chrome, not the price.
    Remove those segments; keep any real listing words sharing the line
    (e.g. "Parking Spaces: 1 Flooring PKR 2.73 Lakh/mo PKR 82.50 Lakh")."""
    if not re.search(r"home\s*loan|down\s*payment|lakh\s*/\s*mo", line, re.I):
        return line
    out = re.sub(r"pkr\s*[\d.]+\s*lakh\s*/\s*mo", " ", line, flags=re.I)
    out = re.sub(r"down\s*payment\s*\(\d+%\)", " ", out, flags=re.I)
    out = re.sub(r"home\s*loan", " ", out, flags=re.I)
    # The remaining PKR...Lakh on such a line is the down payment itself.
    out = re.sub(r"pkr\s*[\d.]+\s*lakh\b", " ", out, flags=re.I)
    return re.sub(r"\s+", " ", out).strip(" .|&")


def _normalize_line(line: str) -> str:
    ln = _BIDI.sub("", line or "")
    ln = _strip_loan_figures(ln.strip())
    # Icon glyphs read as £5 / #5 directly before a spec label or value.
    ln = re.sub(r"(?<![A-Za-z0-9])[£#]\d+\s+(?=\d+\s*(?:beds|baths|marla|kanal)\b|"
                r"bedrooms|bathrooms|area\b|posted|purpose|property)",
                "", ln, flags=re.I)
    ln = re.sub(r"(?<![A-Za-z0-9])[©®™](?![A-Za-z0-9])", " ", ln)
    ln = re.sub(r"([A-Za-z])™", r"\1", ln)
    # Glued digit+unit / currency ("6Beds", "5Marla", "PKR2.75", "5MARLA").
    ln = re.sub(r"(\d)(beds|baths|marla|kanal|crore|lakh)\b", r"\1 \2", ln, flags=re.I)
    ln = re.sub(r"\b(pkr)(\d)", r"\1 \2", ln, flags=re.I)
    # Glued agency names ("CBSDeveloper" -> "CBS Developer").
    ln = re.sub(r"\b([A-Z]{2,})([A-Z][a-z]{2,})\b", r"\1 \2", ln)
    # Bed/bath icon read as a digit before the label, when the real value
    # also appears on the line ("2 Bedrooms 6 Beds", "(2 Bedrooms: 6").
    # Never strip a labelled value itself ("Bedrooms: 6 Bathrooms: 5").
    def _icon_digit(m):
        before = ln[:m.start()].rstrip()
        if re.search(r"(?:bedrooms|bathrooms)\s*:$", before, re.I):
            return m.group(0)
        return m.group(1)
    # Only when the label itself is immediately followed by its value;
    # "3 bedrooms, 2 bathrooms" keeps its real counts.
    ln = re.sub(r"(^|\s)\(?\d{1,2}\s+(?=(?:bedrooms|bathrooms)\s*:?\s*\d)",
                _icon_digit, ln, flags=re.I)
    ln = re.sub(r"^\d{1,2}\s+(?=(?:property\s+type|purpose|posted\s+on|property\s+id|area)\b)",
                "", ln, flags=re.I)
    # Drop pure-symbol tokens ("{=", "|", "~~", "£") but keep list markers.
    # Stray Arabic-script fragments inside an English line are icon/photo
    # noise; a real Urdu line (3+ real Arabic words) is kept whole.
    if len(_latin_real_words(ln)) >= 2 and len(_arabic_real_words(ln)) < 3:
        ln = re.sub(r"[\u0600-\u06FF]+\d*", " ", ln)
    tokens = []
    for tok in ln.split():
        if re.fullmatch(r"[$#£]\d{1,2}|\[\d+\]|\d+\(|@[A-Za-z]{1,2}|[A-Za-z]="
                        r"|[A-Za-z]\d|\d[A-Za-z]", tok):
            continue  # icon glyphs: "$2", "[5]", "5(", "@m", "f=", "B8", "9g"
        if re.search(r"[A-Za-z0-9\u0600-\u06FF]", tok):
            tokens.append(tok.strip("|~^`"))
        elif tok in ("-", "•", "*", "**", "&", ":", "/", "(", ")", "+", "%"):
            tokens.append(tok)
    ln = " ".join(t for t in tokens if t)
    return re.sub(r"\s+", " ", ln).strip()


def _trim_leading_junk(line: str) -> str:
    """Drop junk tokens before the first real word/spec on a mixed line
    ("i J 14 E Bi b MP 6 Beds..." -> "6 Beds..."). A genuinely Urdu line
    (3+ real Arabic words) is never trimmed."""
    if len(_arabic_real_words(line)) >= 3:
        return line
    tokens = line.split()
    if len(tokens) < 3:
        return line
    for i, tok in enumerate(tokens):
        core = tok.strip("*-•:.,()")
        is_real = bool(_latin_real_words(core)) or bool(
            re.fullmatch(r"\d+(?:\.\d+)?", core)) and i + 1 < len(tokens) and bool(
            re.match(r"(?i)(beds|baths|marla|kanal|crore|lakh|minutes|bedrooms|bathrooms)\b",
                     tokens[i + 1].strip("*-•:.,()")))
        is_marker = tok in ("-", "•", "*") or tok.startswith("**")
        if is_real or is_marker:
            # Only trim when what follows is substantial listing text.
            rest = " ".join(tokens[i:])
            if len(_latin_real_words(rest)) >= 2 or _SPEC.search(rest):
                return rest
            return line
    return line


def _is_chrome(line: str) -> bool:
    low = line.lower()
    if _CHROME.search(line):
        return True
    tabs = sum(1 for t in _TAB_LABELS if t in low)
    if tabs >= 3:  # listing tab bar, not listing facts
        return True
    if re.fullmatch(r"(?:\S+\s+)?call", low) and len(_latin_real_words(line)) <= 2:
        return True
    if re.search(r"\b\d{1,2}:\d{2}\s*(?:am|pm)\b", low) and len(_latin_real_words(line)) <= 3:
        return True  # Windows taskbar clock
    if re.fullmatch(r"[\d/\- ]{6,}", line) and "/" in line:
        return True
    return False


def _keep_line(line: str) -> bool:
    if not line:
        return False
    if re.fullmatch(r"\d{1,4}", line):
        return True  # spec-grid value on its own line ("Bedrooms\n6")
    if _is_chrome(line):
        return False
    arabic = _arabic_real_words(line)
    latin = _latin_real_words(line)
    if len(arabic) >= 3 and len(latin) <= len(arabic):
        return True  # real Urdu line
    if len(arabic) >= 2 and not latin:
        # Short Urdu spec line ("قیمت: 2.75 کروڑ") — mostly Arabic letters.
        non_space = re.sub(r"\s", "", line)
        alpha = len(re.findall(r"[\u0621-\u064A\u066E-\u06D3]", line))
        if non_space and alpha / len(non_space) >= 0.5:
            return True
    # Glued all-caps gibberish token ("FORSALEINTH", "DCEHBECEGO") marks
    # the whole line as tab/taskbar/photo noise, keywords or not.
    if any(len(w) >= 9 and w.isupper() and w.lower() not in _ABBREV
           for w in _LATIN_TOKEN.findall(line)):
        return False
    if _SPEC.search(line) or _KEYWORDS.search(line):
        # A keyword buried in symbol soup is still soup.
        non_space = re.sub(r"\s", "", line)
        alpha = len(re.findall(r"[A-Za-z\u0600-\u06FF]", line))
        return bool(non_space) and alpha / len(non_space) >= 0.4
    tokens = line.split()
    if len(latin) >= 3 and len(latin) / max(len(tokens), 1) >= 0.35:
        # Mostly-gibberish tokens (mixed-case soup, vowel-less all-caps)
        # are photo noise even when a few accidental words appear.
        gibberish = sum(1 for w in latin
                        if re.search(r"[a-z][A-Z]", w)
                        or (w.isupper() and len(w) >= 3
                            and w.lower() not in _ABBREV
                            and not _KEYWORDS.search(w)))
        return gibberish < len(latin) / 2

    if len(latin) == 2 and len(tokens) <= 3:
        # Two-word lines survive only as clean names/headings
        # ("Samee Ullah", "CBS Developer"), not gibberish ("Rei ipLiun").
        words = _LATIN_TOKEN.findall(line)
        non_space = re.sub(r"\s", "", line)
        alpha = len(re.findall(r"[A-Za-z]", line))
        if (len(words) == 2 and non_space and alpha / len(non_space) >= 0.75
                and any(re.fullmatch(r"[A-Z][a-z]+", w) for w in words)
                and all(re.fullmatch(r"[A-Z][a-z]+", w)
                        or w.lower() in _ABBREV for w in words)):
            return True
    return False


def clean_ocr_text(text: str) -> str:
    """Raw OCR -> only the lines that look like real listing words.

    Photo-gallery screenshots clean to "" (honest empty), English listings
    lose their Urdu-script fragments, icon digits, loan figures and
    browser chrome, and real Urdu lines are kept whole.
    """
    out = []
    for raw in (text or "").splitlines():
        line = _trim_leading_junk(_normalize_line(raw))
        if _keep_line(line):
            out.append(line)
    return "\n".join(out).strip()


# --------------------------------------------------------------------------
# Preprocessing (backend OCR path; the frontend mirrors this on a canvas)
# --------------------------------------------------------------------------

def preprocess_for_ocr(img):
    """Upscale small screenshots (~2x, capped) + grayscale contrast stretch
    + white quiet-zone border. Measured on Waleed's screenshots: spec
    chips go from "6Beds £5 5Baths" / "PKR273Lakh/mo" to clean
    "6 Beds 5 Baths 5 Marla" / "PKR 2.73 Lakh/mo"."""
    from PIL import Image, ImageOps
    im = img.convert("RGB")
    scale = min(2.0, 3400 / max(im.width, 1))
    if im.width < 2400 and scale > 1.05:
        im = im.resize((int(im.width * scale), int(im.height * scale)),
                       Image.LANCZOS)
    im = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1).convert("RGB")
    return ImageOps.expand(im, border=16, fill=(255, 255, 255))


# --------------------------------------------------------------------------
# Field reconciliation from cleaned screenshot text
# --------------------------------------------------------------------------

_AREA_PAT = r"(\d+(?:\.\d+)?)\s*(marla|kanal|sq\.?\s*ft|sq\.?\s*yd|square\s+feet|square\s+yards|acres?)\b"
_UNIT_NORM = {"marla": "marla", "kanal": "kanal", "acre": "acre", "acres": "acre"}


def _unit_norm(u: str) -> str:
    u = re.sub(r"\s+", " ", u.lower().strip())
    if u in _UNIT_NORM:
        return _UNIT_NORM[u]
    if "yd" in u or "yard" in u:
        return "sqyd"
    return "sqft"


def _weighted_pick(candidates):
    """candidates: list of (value_key, weight, payload). Highest total
    weight wins; ties break toward the earliest strong mention."""
    totals, best_weight, payloads = {}, {}, {}
    for key, weight, payload in candidates:
        totals[key] = totals.get(key, 0) + weight
        best_weight[key] = max(best_weight.get(key, 0), weight)
        payloads.setdefault(key, payload)
    if not totals:
        return None
    key = max(totals, key=lambda k: (totals[k], best_weight[k]))
    return payloads[key]


def _area_from_text(text: str):
    cands = []
    for line in text.splitlines():
        chip = bool(re.search(r"\bbeds\b", line, re.I)
                    and re.search(r"\bbaths\b", line, re.I))
        for m in re.finditer(_AREA_PAT, line, re.I):
            value, unit = float(m.group(1)), _unit_norm(m.group(2))
            if value <= 0:
                continue
            weight = 1
            if re.match(r"\s*(?:\S+\s+)?area\s*:?\s*$", line[:m.start()], re.I) \
                    or re.search(r"\barea\s*:?\s*$", line[:m.start()], re.I):
                weight = 5  # labelled spec: "Area 5 Marla"
            elif chip:
                weight = 4  # spec chip row: "6 Beds 5 Baths 5 Marla"
            elif re.match(r"\s*(?:house|plot|flat|apartment|villa|home)\b",
                          line[m.end():], re.I):
                weight = 3  # title shape: "5 Marla House for Sale"
            if unit in ("marla", "kanal"):
                weight += 2  # plot size beats covered sq-ft mentions
            cands.append(((value, unit), weight, (value, unit, m.group(0))))
    return _weighted_pick(cands)


def _rooms_from_text(text: str, label: str, short: str):
    cands = []
    for m in re.finditer(rf"\b{label}\s*:?\s*(\d{{1,2}})\b", text, re.I):
        cands.append((int(m.group(1)), 5, int(m.group(1))))
    for m in re.finditer(rf"\b(\d{{1,2}})\s*{short}\b", text, re.I):
        cands.append((int(m.group(1)), 4, int(m.group(1))))
    for m in re.finditer(rf"\b(\d{{1,2}})\s*{label}\b", text, re.I):
        cands.append((int(m.group(1)), 2, int(m.group(1))))
    picked = _weighted_pick([c for c in cands if 1 <= c[0] <= 30])
    return picked


def _price_from_text(text: str):
    cands = []
    for m in re.finditer(r"\bpkr\s*([\d,]+(?:\.\d+)?)\s*(crore|lakh|lac)\b", text, re.I):
        amount = float(m.group(1).replace(",", "")) * (1e7 if m.group(2).lower() == "crore" else 1e5)
        cands.append((int(round(amount)), 5, (int(round(amount)), m.group(0))))
    for m in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(crore)\b", text, re.I):
        amount = int(round(float(m.group(1)) * 1e7))
        cands.append((amount, 3, (amount, m.group(0))))
    return _weighted_pick(cands)


_CITY_ALT = ("Lahore|Karachi|Islamabad|Rawalpindi|Faisalabad|Multan|Peshawar|"
             "Quetta|Gujranwala|Sialkot|Hyderabad|Sahiwal|Bahawalpur|Sargodha|"
             "Abbottabad|Murree|Gwadar|Sheikhupura|Jhelum|Gujrat|Kasur|Okara|"
             "Rahim Yar Khan|Mardan|Larkana|Sukkur|Mirpur|Gilgit|Attock|Chakwal")


def _locality_from_text(text: str):
    """'Education Town, Lahore' on its own line -> (area_name, city)."""
    for line in text.splitlines():
        m = re.search(rf"^([A-Z][A-Za-z0-9&' -]{{2,40}}?),\s*({_CITY_ALT})\b", line)
        if not m:
            continue
        name = m.group(1).strip(" .>")
        # Title lines ("5 Marla House for Sale, Lahore") are not localities.
        if re.search(r"\b(house|plot|flat|apartment|villa|sale|rent|marla|kanal|"
                     r"amenities|description|details)\b", name, re.I):
            # "Amenities Education Town, Lahore" (merged columns): keep the
            # trailing place words after the heading word.
            name = re.sub(r"^(?:amenities|description|details)\s+", "", name, flags=re.I)
            if re.search(r"\b(house|plot|flat|apartment|villa|sale|rent|marla|kanal)\b",
                         name, re.I):
                continue
        if len(name.split()) <= 5:
            return name, m.group(2)
    return None


_TITLE_CAT = re.compile(
    r"\b(house|plot|flat|apartment|villa|portion|penthouse|townhouse|"
    r"farmhouse|commercial|shop|office|home)\b", re.I)


def _title_from_text(text: str, area=None) -> str:
    best, best_score = "", -10**9
    for raw in text.splitlines():
        line = raw.strip(" *-•")
        if not (10 <= len(line) <= 140) or line.startswith("-"):
            continue
        if re.search(r"\b(amenities|description|details|bedrooms|bathrooms|"
                     r"property type|posted on|parking spaces)\b", line, re.I):
            continue
        if not _TITLE_CAT.search(line):
            continue
        if not re.search(r"\b(for sale|for rent|marla|kanal|sq\.?\s*(?:ft|yd))\b", line, re.I):
            continue
        score = 0
        if re.search(r"\bfor (?:sale|rent)\b", line, re.I):
            score += 4
        m = re.search(_AREA_PAT, line, re.I)
        if m and area and float(m.group(1)) == area[0] and _unit_norm(m.group(2)) == area[1]:
            score += 6
        elif m:
            score += 1
        words = _LATIN_TOKEN.findall(line)
        titlecase = sum(1 for w in words if re.fullmatch(r"[A-Z][a-z]+|[A-Z]{2,}", w))
        if words and titlecase / len(words) >= 0.6:
            score += 2
        for tok in line.split():
            core = tok.strip("*-•:.,()!")
            if len(core) > 13 or re.search(r"[a-z][A-Z]", core):
                score -= 4  # glued gibberish token ("FORSALEINTH")
            elif len(core) >= 4 and core.isalpha() and not _VOWEL.search(core) \
                    and core.lower() not in _ABBREV:
                score -= 2
        if score > best_score:
            best, best_score = line, score
    if not best:
        return ""
    title = re.sub(r"\*+", "", best).strip(" -•")
    title = " ".join(t for t in title.split()
                     if not re.search(r"[<>{}\[\]\\|~^`]", t))
    # Trailing junk tokens ("... for Sale 7", "... LAHORE! J").
    title = re.sub(r"(?:\s+(?:\d|[A-Za-z]))+$", "", title).strip()
    if area:
        title = fix_title_area(title, area[0], area[1])
    return title[:160].strip()


def fix_title_area(title: str, value, unit: str) -> str:
    """Correct a title's leading area against the reconciled spec area:
    a clipped title digit misreads ("5 MARLA" -> "9 MARLA" / "MARLA"),
    while the labelled spec / chip row states the true area."""
    if not title or value is None or not unit:
        return title
    shown = str(int(value)) if float(value).is_integer() else str(value)
    m = re.match(rf"^(\d+(?:\.\d+)?)\s+({unit})\b", title, re.I)
    if m and float(m.group(1)) != float(value):
        return shown + title[m.end(1):]
    if re.match(rf"^{unit}\b", title, re.I):
        return f"{shown} " + title
    return title


def _description_from_text(text: str, title: str = "") -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title_norm = re.sub(r"\W+", " ", title.lower()).strip()

    def is_title_line(ln):
        norm = re.sub(r"\W+", " ", ln.lower()).strip()
        return bool(norm) and (norm == title_norm
                               or (len(norm) > 15 and norm in title_norm)
                               or (len(title_norm) > 15 and title_norm in norm))

    # Preferred: the seller's own Description section.
    for i, ln in enumerate(lines):
        if re.fullmatch(r"description\s*:?", ln, re.I):
            kept = []
            for nxt in lines[i + 1:]:
                if re.fullmatch(r"(amenities|details)\s*:?", nxt, re.I):
                    break
                if is_title_line(nxt):
                    continue
                kept.append(nxt)
            desc = "\n".join(kept).strip()
            if len(desc) >= 40:
                return desc[:8000]
            break
    # Otherwise: prose + feature-bullet lines only. Spec grids, amenity
    # chips and chrome never become the description.
    kept = []
    for ln in lines:
        if is_title_line(ln):
            continue
        if re.fullmatch(r"(description|amenities|details|main features|rooms|"
                        r"community features|other facilities)\s*:?", ln, re.I):
            continue
        real = len(_latin_real_words(ln)) + len(_arabic_real_words(ln))
        bullet = bool(re.match(r"^[-•*]\s+", ln))
        prose = real >= 8 or (real >= 6 and re.search(r"[.!:]\s*$", ln))
        heading = bool(re.match(r"^\*\*.+:\*\*$", ln)) and real >= 2
        if prose or heading or (bullet and real >= 3):
            if _SPEC.search(ln) and real < 8 and not bullet:
                continue
            kept.append(ln)
    desc = "\n".join(kept).strip()
    return desc[:8000] if len(desc) >= 40 else ""


_AMENITY_PHRASES = [
    ("Community Lawn or Garden", r"community\s+(?:lawn|garden)"),
    ("Barbeque Area", r"barbe?que\s+area|bbq\s+area"),
    ("Mosque", r"\bmosque\b"),
    ("Maintenance Staff", r"maintenance\s+staff"),
    ("Security Staff", r"security\s+staff"),
    ("Flooring", r"\bflooring\b"),
    ("Parking", r"parking\s+spaces?\s*:?\s*\d|car\s+parking"),
    ("Drawing Room", r"drawing\s+room"),
    ("Gated Community", r"gated\s+community|secure\s+gated"),
    ("Electricity", r"\belectricity\b"),
    ("Water Supply", r"water\s+(?:supply|available)|electricity,\s*water"),
    ("Gas Available", r"sui\s+gas|gas\s+available"),
]


def reconcile_screenshot_fields(fields: dict, cleaned: str, raw: str,
                                source_url: str = "") -> dict:
    """Override/fill core fields from cleaned OCR text by context weight.

    ``fields`` comes from the general rule parser; screenshot-specific
    evidence (labelled specs, chip rows) wins over title-line reads.
    Returns extra amenity/feature phrases found verbatim in the text.
    """
    def put(name, value, conf, orig, unit=None):
        fields[name] = field(value, "screenshot_ocr", source_url or "",
                             conf, unit, orig)

    area = _area_from_text(cleaned)
    if area:
        value, unit, orig = area
        put("area_value", value, 0.9, orig, unit=unit)
        put("area_unit", unit, 0.9, orig)
    beds = _rooms_from_text(cleaned, "bedrooms", "beds")
    if beds:
        put("bedrooms", beds, 0.9, f"{beds} Beds")
    baths = _rooms_from_text(cleaned, "bathrooms", "baths")
    if baths:
        put("bathrooms", baths, 0.9, f"{baths} Baths")
    price = _price_from_text(cleaned)
    if price:
        amount, orig = price
        put("price_amount", amount, 0.9, orig)
        put("price_currency", "PKR", 0.9, orig)
        # A loan period must never stick to the listing price.
        fields.pop("price_period", None)
    locality = _locality_from_text(cleaned)
    if locality:
        name, city = locality
        if "area_name" not in fields or not str(
                fields["area_name"].get("value") or "").strip():
            put("area_name", name, 0.85, f"{name}, {city}")
        put("city", city, 0.85, f"{name}, {city}")
    title = _title_from_text(cleaned, area[:2] if area else None)
    if title:
        put("title", title, 0.75, title)
    desc = _description_from_text(cleaned, title)
    if desc:
        put("description_clean", desc, 0.7, desc[:120])
    elif "description_clean" in fields:
        # Parser description built from chrome/spec lines is worse than none.
        current = str(fields["description_clean"].get("value") or "")
        if len(_latin_real_words(current)) < 8 or _CHROME.search(current):
            del fields["description_clean"]
    # Listing ID stated in the page URL visible in the screenshot.
    if "listing_id" not in fields:
        m = re.search(r"[-_/](\d{6,})[-_/]", normalize_digits(raw or ""))
        if m:
            put("listing_id", m.group(1), 0.7, m.group(0))
    # Agent name directly under an agency/developer line.
    if "agent_name" not in fields:
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        for i, ln in enumerate(lines[:-1]):
            if re.search(r"\b(developer|developers|real\s+estate|properties|"
                         r"agency|associates|builders)\b", ln, re.I):
                nxt = lines[i + 1]
                words = nxt.split()
                if 2 <= len(words) <= 3 and all(
                        re.fullmatch(r"[A-Z][a-z]+", w) for w in words) \
                        and not _KEYWORDS.search(nxt):
                    put("agent_name", nxt, 0.6, nxt)
                    break
    extras = [name for name, pat in _AMENITY_PHRASES
              if re.search(pat, cleaned, re.I)]
    return extras


# --------------------------------------------------------------------------
# Photo extraction from screenshots (Agent B; implementation in
# screenshot_photos.py, re-exported here so screenshot import has one
# entry point). Crops carry no reuse rights: save rights unknown.
# --------------------------------------------------------------------------

def extract_screenshot_photos(source, max_photos: int = 12,
                              existing_phashes=()):
    """Large photo regions cropped from a listing screenshot:
    [{image_bytes, bbox, width, height, confidence, phash, sha256}].
    Text/UI strips rejected, duplicates removed. [] if none found."""
    from .screenshot_photos import extract_screenshot_photos as _extract
    return _extract(source, max_photos=max_photos,
                    existing_phashes=existing_phashes)


def extract_photos_from_screenshots(sources, max_photos: int = 24,
                                    existing_phashes=()):
    """Several screenshots -> {"photos": [...deduped...], "stats": {...}}."""
    from .screenshot_photos import extract_photos_from_screenshots as _extract
    return _extract(sources, max_photos=max_photos,
                    existing_phashes=existing_phashes)
