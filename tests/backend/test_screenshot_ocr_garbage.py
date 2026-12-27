"""Screenshot OCR garbage regression (2026-12-27).

Waleed's exact Zameen screenshots (Education Town, Lahore — PKR 2.75
Crore, 6 Beds, 5 Baths, 5 Marla) used to OCR as English+Urdu together:
Urdu-script garbage on English pages and the photo gallery, bedrooms=2
from an icon digit, a clipped title digit beating the spec chips,
home-loan figures beside the price, and browser chrome as description.

Fixtures below are the exact OCR outputs recorded from those images:
BEFORE = old default (eng+urd, no preprocessing), AFTER = new default
(eng only, upscale/contrast preprocess). The images themselves are also
exercised when present on this machine (skipped otherwise).
"""
import io
import shutil
from pathlib import Path

import pytest

from app import extraction, screenshot_ocr

BEFORE = [
 "٠د‎ MARLA HOUSE FOR SALE IN THE HEART OF LAHORE! J ©\n۔_۔-۔۱۱٭ب٢:۱۱ٹکجج ‏چو و و وو ہبؤ سے‎ PIE =\nCF ‏ےآ‎ PKR 2.75 Crore\n۱ ‏کے‎ 1 ۳۴ A © Education Town, Lahore >\nTERM CL 3\nRY ‏ہیں\"‎ \"ee Home Loan Down payment (30%)\n‏نون‎ 3 | nS PKR273Lakh/mo  PKR8250Lakh\n۶ 70 2\ni J 14 E Bi ۱ | ‏تچ‎ 85 68٥:  5دا8دامنح‎ 585۱۷۵۷۰\n۹ J 07 i 7: ۱\n' ‏ہر‎ ۱ ۱\n~~ ET\n| : ar If } = <a\nETS A\n‏نچ ھت چا کے‎ : 0 7 <£ =n cp CBSDeveloper\nNr i 3 5 ‏فان کس‎ A Samee Ullah\n۱ NE as ‏ئا‎ Show all\n۲ ON a ‏کی‎ 9 «call\n- 1-1 ‏جا‎ Rat\n0001-2090۰...\n‏داد‎ 2 Report this property © Safety tips",
 "Details\n\n@ Property Type House ‏رج‎ Purpose For Sale\n2 Bedrooms 6 Beds #5 Bathrooms 5 Baths\n‏کک‎ Area 5Marla ‏ت5‎ Posted On 28 November 2026\nProperty ID 55038956 ©\n\nDescription\n\n**5 MARLA HOUSE FOR SALE IN THE HEART OF LAHORE!**\n\nExperience comfortable living in a prime location with easy access to major landmarks.\n**Prime Location:**\n\n- Just 3 Minutes Away from Karim Block Market\n\n- Only 3 Minutes Away from Allama Igbal Town\n\n- Excellent Connectivity to Main Roads and Nearby Commercial Areas",
 "Rei ‏0111ا‎\n‎**5 MARLA HOUSE FOR SALE IN THE HEART OF LAHORE!**\nExperience comfortable living in a prime location with easy access to major landmarks.\n**Prime Location:**\n- Just 3 Minutes Away from Karim Block Market\n- Only 3 Minutes Away from Allama Igbal Town\n- Excellent Connectivity to Main Roads and Nearby Commercial Areas\n**Key Features:**\n- Electricity, Water & Sui Gas Available\n- Secure Gated Community\n- Ideal for Comfortable Family Living\n- Excellent Investment Opportunity\n**A Premium Project by CBS Developers™\n**Book Your Dream Home Today!**\n**CBS Developers Building Dreams, Creating Value. **\nShow Less ~",
 "Vf} 5MARLA HOUSE FORSALEINTH X = ‏سل۔‎ — 80 ×\n‏خ8 ) یح ے‎ hitps//www.zameen.com/Property/lahore_education town 5 marla_house for sale_in_the_heart of lahore-55038956-4382-1.html Be Glee ‏ا‎ & «~ Myo\n88 | £3 mportfavorites | ‏ا‎ Send page NEW\na\n5 Marla House for Sale 7 ©\n© Education Town, Lahore\n= Description 22 Amenities © Location Agency Details & Home Loan\nShow Less ~\nPKR 2.75 Crore\nAmenities © Education Town, Lahore >\nMain Features\n: : : Home Loan Down payment (30%)\n> Parking Spaces: 1 & Flooring PKR273Lakh/mo  PKR8250Lakh\nRooms\n: 6 Beds 5 Baths 5( 5 Marla\n‏تم‎ Bedrooms: 6 £5 Bathrooms: 5 Yq Drawing Room = & =\nCommunity Features.\n8 Community Lawn or Garden $2 Barbeque Area [5] Mosque\nOther Facilities cp CBSDeveloper\nA Samee Ullah\n‏تل‎ Maintenance Staff @ Security Staff\nLG Call\nShow Less ~\n‏مم‎ Report this property © Safety tips\nv\nam Se 444 0۸\n‏ىي تہئۓہ و9‎ ٥ ‏ےج 8غ ثت‎ NRE ADO p70 ©",
 "۱ ۲ ‏٭ت-‎ 1\n| Ch yy LL ] y ro.\n- ‏ود 223 . = لاو‎ i ‏ا‎ 4۔٦٢‎\n= x. dat ٦ 70 | ‏لا‎ We ‏ےد‎ MW\n\nchan, (A ‏ہہ کے تھے‎ = IE ‏ے‎ —\n‏رت‎ 7 od ‏ےے‎ ng ‏ہی‎\n‎١ ER — i\nht ‏.و‎ 4 | EER\ntm 0 0 ‏چ‎ f ‏ارس‎\n‎3 91 ad ® TT. 5 =~\n= <i ‏جا‎ = ۲ a ۳ ‏اس £ | ا‎ | 8\n= ۴ م٤‎ - ۷ =| 0\n1 FY ty Al —, BN : : ٰ"
]
AFTER = [
 "5 MARLA HOUSE FOR SALE IN THE HEART OF LAHORE! 9g ©\n- IE a —\nf\na 2 PKR 2.75 Crore\n: i © Education Town, Lahore >\nB Ss ‘ 3 4 Home Loan Down payment (30%) 5\niE ’ hy 3 R PKR 2.73 Lakh/mo PKR 82.50 Lakh\na SA Aar\nem [ Gy, - lf ¥\na E = 6 Beds £5 5 Baths @m 5 Marla\na = WE\nPS) 3 \\ BS 2 Samee Ullah\nC) +6\na Show all\nQL Call\n| \\ Sein\nNetaile Report this property © Safety tips",
 "Details\n\n@ Property Type House © Purpose For Sale\nA Bedrooms 6 Beds £5 Bathrooms 5 Baths\nmm Area 5Marla £5 Posted On 28 November 2026\nProperty ID 55038956 ©\n\nDescription\n\n**5 MARLA HOUSE FOR SALE IN THE HEART OF LAHORE!**\n\nExperience comfortable living in a prime location with easy access to major landmarks.\n**Prime Location:**\n\n- Just 3 Minutes Away from Karim Block Market\n\n- Only 3 Minutes Away from Allama Igbal Town\n\n- Excellent Connectivity to Main Roads and Nearby Commercial Areas",
 "TT COUT TpuIun\n**5 MARLA HOUSE FOR SALE IN THE HEART OF LAHORE!*\nExperience comfortable living in a prime location with easy access to major landmarks.\n**Prime Location:**\n- Just 3 Minutes Away from Karim Block Market\n- Only 3 Minutes Away from Allama Igbal Town\n- Excellent Connectivity to Main Roads and Nearby Commercial Areas\n**Key Features:**\n- Electricity, Water & Sui Gas Available\n- Secure Gated Community\n- Ideal for Comfortable Family Living\n- Excellent Investment Opportunity\n**A Premium Project by CBS Developers**\n**Book Your Dream Home Today!**\n**CBS Developers Building Dreams, Creating Value. **\nShow Less ~",
 "vf} 5MARLA HOUSE FORSALEIN TH! X | = m] X\n. . (J\n& CG |G https://www.zameen.com/Property/lahore_education_town_5_marla_house_for_sale_in_the_heart_of_lahore-55038956-4382-1.html Bw Slee WL C2 ve Ls) Chat\n88 | EJ Import favorites | @ Send page NEW\na\n5 Marla House for Sale 7 ©\n© Education Town, Lahore\n= Description “= Amenities © Location Agency Details i Home Loan\nShow Less ~\nPKR 2.75 Crore\nAmenities © Education Town, Lahore >\nMain Features\n. . . Home Loan Down payment (30%)\n©» Parking Spaces: 1 B8 Flooring PKR273Lakh/mo  PKR82.50Lakh\nRooms\n. 6 Beds 5 Baths #3 5 Marla\nA Bedrooms: 6 £5 Bathrooms: 5 Yq Drawing Room = & =\nCommunity Features\n8 Community Lawn or Garden 2 Barbeque Area 5 Mosque\nOther Facilities CD CBS Developer\nA Samee Ullah\n/% Maintenance Staff © Security Staff\n| U8 Call\nShowlLess ~\nP Report this property © Safety tips\nv\n1 | - A A 4:44 PM\nr moe DCEHBECEGO AR DN® rine ©",
 "a\n8 oy REErET 3 -\nlid i . i Wil i)\n\" . PES i - Eom\nER = gl iT | um\n= an = Res on ir bs p Lo -. fr\nZ ~ A=. He js\nRTA ag R- boa | \\ — 5 ? a or]\nBl be = ; 3 ¢ 19.4 So ZS | ? 0) \\ il I 7 1\nCe a : 2 = Ly WZ | il (\n+5 : ae | i. = 5 = —\nee — a)? & EY “= = | = |\nA SN 1A, - XE Ey Zh Ng b1 | |\ni IR AFT Wo afd’ BYES Xn | Ny / \\t \\ 57 oh |\nI oF fi Fo RE ] ‘ ee Eat da Ton\nLR A NPAC Ss x we : Sak eg\nof 7 i TRE ); S A | is, % ao\nim. pc } 7% AY RAL a | Ea aE\n™ + WEY Va = - ahs =\n- ROE {ol \\ — {eel\nBm, (= ky. va A EN ALL v | I I ls [\nes pd [ A L ; |\ng ) 7 [ - | | |\n- Lm Y \\ \\ N = A <2 | | =n 4\n¥ cull A N ie = [=\nJ l =\n— - I = |\nHN"
]


def vals(result):
    return {k: v["value"] for k, v in result["fields"].items()}


def assert_zameen_listing(result):
    f = vals(result)
    assert f["price_amount"] == 27500000
    assert f["price_currency"] == "PKR"
    assert f["bedrooms"] == 6
    assert f["bathrooms"] == 5
    assert float(f["area_value"]) == 5
    assert f["area_unit"] == "marla"
    assert f["city"] == "Lahore"
    assert f["area_name"] == "Education Town"
    assert f["category"] == "house"
    assert f["purpose"] == "sale"
    assert f["listing_id"] == "55038956"
    assert "5 MARLA HOUSE FOR SALE" in f["title"].upper()
    assert "9 MARLA" not in f["title"].upper()
    desc = f["description_clean"]
    assert "Prime Location" in desc and "Key Features" in desc
    assert "Sui Gas" in desc
    # No garbage/chrome/loan figures anywhere in the kept fields.
    blob = " ".join(str(v) for v in f.values())
    assert "Lakh/mo" not in blob and "Down payment" not in blob
    assert "Import favorites" not in blob and "Send page" not in blob
    assert not any("\u0600" <= ch <= "\u06ff" for ch in blob)
    assert result["conflicts"] == []


def test_before_ocr_garbage_now_parses_correctly():
    # Even the old eng+urd garbage output must reconcile to the truth.
    assert_zameen_listing(extraction.extract_from_screenshots(BEFORE))


def test_after_ocr_parses_correctly():
    assert_zameen_listing(extraction.extract_from_screenshots(AFTER))


def test_photo_gallery_screenshot_contributes_nothing():
    # Gallery alone: honestly empty, never invented details.
    for texts in ([BEFORE[4]], [AFTER[4]]):
        with pytest.raises(extraction.FetchError) as e:
            extraction.extract_from_screenshots(texts)
        assert e.value.code == "ocr_empty"
    # Gallery among real screenshots must not poison the merge.
    assert_zameen_listing(
        extraction.extract_from_screenshots(AFTER[:4] + [AFTER[4]]))


def test_single_amenities_screenshot_core_fields():
    f = vals(extraction.extract_from_screenshots([AFTER[3]]))
    assert f["price_amount"] == 27500000
    assert f["bedrooms"] == 6 and f["bathrooms"] == 5
    assert float(f["area_value"]) == 5 and f["area_unit"] == "marla"
    assert f["city"] == "Lahore" and f["area_name"] == "Education Town"
    # Amenities are not a description.
    assert "description_clean" not in f


def test_clean_ocr_text_rejects_garbage_keeps_facts():
    cleaned = screenshot_ocr.clean_ocr_text(BEFORE[0])
    assert "PKR 2.75 Crore" in cleaned
    assert "Education Town, Lahore" in cleaned
    assert "Lakh/mo" not in cleaned and "TERM CL" not in cleaned
    assert not any("\u0600" <= ch <= "\u06ff" for ch in cleaned)
    assert screenshot_ocr.clean_ocr_text(BEFORE[4]) == ""
    assert screenshot_ocr.clean_ocr_text(AFTER[4]) == ""


def test_clean_ocr_text_keeps_real_urdu():
    urdu = "قیمت: 2.75 کروڑ\n5 مرلہ مکان برائے فروخت لاہور\n6 بیڈ روم 5 باتھ روم"
    cleaned = screenshot_ocr.clean_ocr_text(urdu)
    assert "کروڑ" in cleaned and "لاہور" in cleaned
    assert screenshot_ocr.ocr_text_score(urdu) >= 4
    assert not screenshot_ocr.needs_urdu_retry(urdu)


def test_english_first_score_and_retry_decision():
    assert not screenshot_ocr.needs_urdu_retry(AFTER[1])   # English details
    assert screenshot_ocr.needs_urdu_retry(AFTER[4])       # photo gallery
    assert screenshot_ocr.ocr_text_score(AFTER[4]) == 0


def _png_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (240, 240, 240)).save(buf, "PNG")
    return buf.getvalue()


def test_ocr_image_bytes_english_first_no_urdu_for_english(monkeypatch):
    calls = []

    def fake_ocr(img, langs):
        calls.append(langs)
        return AFTER[1]

    monkeypatch.setattr(extraction, "_ocr_with_langs", fake_ocr)
    text = extraction.ocr_image_bytes(_png_bytes())
    assert calls == ["eng"]  # Urdu never runs for a readable English shot
    assert "Bedrooms 6 Beds" in text


def test_ocr_image_bytes_urdu_only_when_detected(monkeypatch):
    calls = []
    urdu = "قیمت: 2.75 کروڑ\n5 مرلہ مکان برائے فروخت لاہور\n6 بیڈ روم 5 باتھ روم"

    def fake_ocr(img, langs):
        calls.append(langs)
        return AFTER[4] if langs == "eng" else urdu

    monkeypatch.setattr(extraction, "_ocr_with_langs", fake_ocr)
    text = extraction.ocr_image_bytes(_png_bytes())
    assert calls == ["eng", "eng+urd"]
    assert "کروڑ" in text


def test_ocr_image_bytes_gallery_is_honestly_empty(monkeypatch):
    monkeypatch.setattr(extraction, "_ocr_with_langs",
                        lambda img, langs: AFTER[4])
    with pytest.raises(extraction.FetchError) as e:
        extraction.ocr_image_bytes(_png_bytes())
    assert e.value.code == "ocr_empty"


def test_preprocess_upscales_small_screenshots():
    from PIL import Image
    out = screenshot_ocr.preprocess_for_ocr(Image.new("RGB", (1093, 736)))
    assert out.width > 2000  # ~2x + border, capped at 3400


EXACT_IMAGES = [
    Path.home() / "workspace/user/media_library/image" / name
    for name in ("image-075c05ce.png", "image-4a202f90.png",
                 "image-d10cfb7e.png", "image-31cb7548.png",
                 "image-7c6b3d27.png")
]


@pytest.mark.skipif(not all(p.exists() for p in EXACT_IMAGES),
                    reason="Waleed's exact screenshots not on this machine")
def test_exact_screenshot_images_preprocess():
    from PIL import Image
    for path in EXACT_IMAGES:
        img = Image.open(path).convert("RGB")
        out = screenshot_ocr.preprocess_for_ocr(img)
        assert out.width >= img.width


@pytest.mark.skipif(not all(p.exists() for p in EXACT_IMAGES),
                    reason="Waleed's exact screenshots not on this machine")
@pytest.mark.skipif(shutil.which("tesseract") is None,
                    reason="tesseract binary not installed here; "
                           "fixture OCR tests above cover parsing")
def test_exact_screenshot_images_ocr_end_to_end():
    texts = []
    for path in EXACT_IMAGES:
        try:
            texts.append(extraction.ocr_image_bytes(path.read_bytes()))
        except extraction.FetchError as e:
            assert e.code == "ocr_empty"  # the photo gallery
    assert_zameen_listing(extraction.extract_from_screenshots(texts))


def test_csp_allows_tesseract_wasm_worker(client):
    """Screenshot OCR compiles WebAssembly in a same-origin worker; the
    server CSP (which also governs the Tauri desktop webview, served by
    this sidecar) must allow it without a service-worker rewrite."""
    r = client.get("/api/health")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self' 'wasm-unsafe-eval'" in csp
    assert "worker-src 'self'" in csp
    assert "'unsafe-eval'" not in csp.replace("'wasm-unsafe-eval'", "")
