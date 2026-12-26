"""Company profile must print automatically on every brochure/template."""
from types import SimpleNamespace
from app import brochure as B

def _prop():
    return SimpleNamespace(fields={
        "title": {"value": "5 Marla House in DHA, Lahore"},
        "price_amount": {"value": 25000000}, "bedrooms": {"value": 4},
        "description_clean": {"value": "A bright family home near park."},
        "city": {"value": "Lahore"}},
        features=[{"value": "Terrace"}], amenities=[], source_url="https://example.com/l/1")

def _profile(**kw):
    base = dict(name="Sunrise Estates", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@sunrise.example", address="Main Boulevard, Lahore",
                website="https://sunrise.example",
                social={"facebook": "fb.com/sunrise", "instagram": "@sunrise"},
                colors={"primary": "#0f2a43", "secondary": "#e8eef6", "accent": "#c9a227"},
                font="", footer="Call us today")
    base.update(kw); return base

def _brochure(template="luxury-classic", layout="a4", language="en", settings=None):
    return SimpleNamespace(template_id=template, layout=layout, language=language,
                           settings=settings or {})

TEMPLATES = ["luxury-classic", "minimal-editorial", "corporate-grid",
             "organic-handmade", "magazine-asymmetric", "bold-poster"]

def test_profile_on_cover_footer_contact_all_templates():
    for t in TEMPLATES:
        for layout in ("a4", "digital"):
            html = B.build_html(_brochure(t, layout), _prop(), _profile(), [])
            assert "brand-bar" in html, (t, layout)
            assert "Sunrise Estates" in html
            assert "+92 300 1234567" in html
            assert "sunrise.example" in html
            assert "fb.com/sunrise" in html  # socials in Contact Us
            assert "Call us today" in html  # footer text

def test_multipage_footer_every_page_and_contact_page(tmp_path):
    from PIL import Image
    imgs = []
    for i in range(5):
        p = tmp_path / f"p{i}.jpg"; Image.new("RGB", (800, 600), (150, 120, 90)).save(p); imgs.append(p)
    html = B.build_html(_brochure(), _prop(), _profile(), imgs)
    pages = html.count('class="page ')
    assert pages >= 3
    assert html.count("page-footer") >= pages - 1  # every page except single-page contact
    assert "Contact Us" in html and "contact-page" in html

def test_visibility_toggles_hide_items():
    s = {"contact_visibility": {"phone": False, "email": False, "qr": False}}
    html = B.build_html(_brochure(settings=s), _prop(), _profile(), [])
    assert "hello@sunrise.example" not in html
    assert "Sunrise Estates" in html  # name still shown

def test_missing_logo_and_long_name_no_gap():
    html = B.build_html(_brochure(), _prop(),
                        _profile(name="A Very Long Company Name For Real Estate And Builders Private Limited"), [])
    assert "brand-name long" in html
    assert "<span class=\"logo-chip\">" not in html  # no empty logo gap

def test_urdu_contact_labels():
    html = B.build_html(_brochure(language="ur"), _prop(), _profile(), [])
    assert 'dir="rtl"' in html
    assert "Sunrise Estates" in html

def test_qr_targets():
    for choice in ("whatsapp", "phone", "website", "source"):
        html = B.build_html(_brochure(settings={"qr_target": choice}), _prop(), _profile(), [])
        assert "data:image/png;base64" in html, choice
