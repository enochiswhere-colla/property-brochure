"""Agent B: templates distinctness, preview=export, long-text safety,
export progress/cancel state machine.

Ownership: backend/app/brochure.py, templates/, Pages.tsx, checker.tsx.
"""
import itertools
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import brochure as B

ROOT = Path(__file__).resolve().parents[2]
ALL = [t["id"] for t in B.BUILTIN_TEMPLATES]
LONG_WORD = "Supercalifragilisticexpialidocious" * 3


def _prop(desc=None, feats=6, title=None, **over):
    F = lambda v: {"value": v}
    fields = {
        "title": F(title or "5 Marla House in DHA Phase 6"),
        "category": F("house"), "purpose": F("sale"),
        "price_amount": F(25000000), "price_currency": F("PKR"),
        "city": F("Lahore"), "area_name": F("DHA Phase 6"),
        "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "bedrooms": F(4), "bathrooms": F(3), "kitchens": F(1),
        "floors": F(2), "parking": F(2),
        "description_clean": F(desc if desc is not None else
                               "A bright family home near the park. " * 10),
    }
    fields.update(over)
    return SimpleNamespace(
        fields=fields,
        features=[F(f"Feature number {i} with a fairly long name")
                  for i in range(feats)],
        amenities=[], nearby=[F("Near School")], extra_specs=[],
        source_url="https://example.com/l/1")


def _profile():
    # End-user company data supplied by the test, never demo data shipped
    # in templates/code.
    return dict(name="Test Estates", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={}, colors={}, font="",
                footer="Call us today")


def _bro(tid, lang="en", layout="a4", settings=None):
    return SimpleNamespace(template_id=tid, layout=layout, language=lang,
                           settings=settings or {})


def _imgs(tmp_path, n):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (900, 650), (90 + i * 9 % 120, 120, 90)).save(p)
        out.append(p)
    return out


# ---------- 1. structurally distinct templates (pairwise) ----------
def _effective_decls(css):
    """selector+property -> value, last wins, colour-only dropped."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        sel = " ".join(sel.split())
        for decl in body.split(";"):
            if ":" not in decl:
                continue
            k, v = decl.split(":", 1)
            k, v = k.strip(), " ".join(v.split())
            if ("color" in k or k.startswith("--") or k in
                    ("background", "background-color", "fill", "stroke",
                     "border-color", "box-shadow", "text-shadow")):
                continue
            v = re.sub(r"#[0-9a-fA-F]{3,8}", "#C", v)
            v = re.sub(r"rgba?\([^)]*\)", "RGB", v)
            v = re.sub(r"(linear|radial)-gradient\(.*\)", "GRAD", v)
            out[(sel, k)] = v
    return out


def test_all_15_pairwise_structurally_distinct_not_just_colour():
    assert len(ALL) == 15
    decls = {tid: _effective_decls((ROOT / "templates" / f"{tid}.css")
                                   .read_text()) for tid in ALL}
    # Shared scaffold = declarations identical in every template; what
    # remains is each design's own layout/typography/photo treatment.
    common = set.intersection(*[set(d.items()) for d in decls.values()])
    own = {tid: {k: v for k, v in d.items() if (k, v) not in common}
           for tid, d in decls.items()}
    for tid in ALL:
        assert len(own[tid]) >= 15, (tid, len(own[tid]))
    worst = []
    for a, b in itertools.combinations(ALL, 2):
        keys = set(own[a]) | set(own[b])
        diff = [k for k in keys if own[a].get(k) != own[b].get(k)]
        selectors = {sel for sel, _ in diff}
        worst.append((len(diff), len(selectors), a, b))
        # Near-duplicate guard: many structural declarations across many
        # selectors must differ (observed minimum is ~52 / ~25).
        assert len(diff) >= 25, (a, b, len(diff))
        assert len(selectors) >= 12, (a, b, len(selectors))
    assert min(worst)[0] >= 25


def test_templates_differ_in_structure_font_or_page2_metadata():
    sigs = {(t["structure"], t["head_font"], t["body_font"],
             t["label_font"], t["align"], t["page2"], t["price_style"])
            for t in B.BUILTIN_TEMPLATES}
    assert len(sigs) == 15
    assert len({t["page2"] for t in B.BUILTIN_TEMPLATES}) == 15


def test_no_product_name_or_demo_company_in_templates_or_html(tmp_path):
    imgs = _imgs(tmp_path, 2)
    for tid in ALL:
        css = (ROOT / "templates" / f"{tid}.css").read_text().lower()
        html = B.build_html(_bro(tid), _prop(), _profile(), imgs).lower()
        for banned in ("codexfuse", "propdeck", "lorem", "sample company",
                       "demo company", "your company name"):
            assert banned not in css, (tid, banned)
            assert banned not in html, (tid, banned)


# ---------- 2. preview = export ----------
@pytest.mark.parametrize("tid", ["minimal-editorial", "bold-poster",
                                 "sidebar-navigator"])
def test_preview_html_is_export_html_plus_shell_only(tmp_path, tid):
    imgs = _imgs(tmp_path, 6)
    caps = [f"Caption {i}" for i in range(6)]
    export = B.export_html(_bro(tid), _prop(), _profile(), imgs,
                           captions=caps)
    preview = B.build_preview_html(_bro(tid), _prop(), _profile(), imgs,
                                   captions=caps)
    assert B.PREVIEW_SHELL_MARKER in preview
    assert B.strip_preview_shell(preview) == export
    # Same title/price/photos/order/labels/company in both.
    for needle in ("5 Marla House", "2.5 Crore", "Test Estates",
                   "+92 300 1234567", "Specifications", "Gallery",
                   "Caption 2", "Caption 5"):
        assert needle in export and needle in preview, needle
    photo_order = [m for m in re.findall(r"img(\d)\.jpg", export)]
    assert photo_order == [m for m in re.findall(r"img(\d)\.jpg", preview)]


def test_preview_clicking_style_changes_template_same_data(tmp_path):
    imgs = _imgs(tmp_path, 3)
    a = B.build_preview_html(_bro("minimal-editorial"), _prop(),
                             _profile(), imgs)
    b = B.build_preview_html(_bro("dark-tech"), _prop(), _profile(), imgs)
    assert 'data-template="minimal-editorial"' in a
    assert 'data-template="dark-tech"' in b
    for needle in ("5 Marla House", "Test Estates"):
        assert needle in a and needle in b


def test_urdu_rtl_preserved_in_preview_and_export():
    for html in (B.export_html(_bro("bold-poster", lang="ur"), _prop(),
                               _profile(), []),
                 B.build_preview_html(_bro("bold-poster", lang="ur"),
                                      _prop(), _profile(), [])):
        assert 'dir="rtl"' in html and "Noto Nastaliq Urdu" in html


# ---------- long text: wrap/chunk, no silent clipping ----------
def test_long_description_chunks_across_pages_not_truncated():
    desc = " ".join(f"Sentence{i} about this lovely home." for i in range(400))
    html = B.build_html(_bro("minimal-editorial"), _prop(desc=desc),
                        _profile(), [])
    assert "Sentence0" in html and "Sentence399" in html  # tail present
    assert html.count('class="page') >= 4  # paginated, not one clipped page
    assert "overflow-wrap:anywhere" in html
    assert "break-after:page" in html


def test_many_features_and_specs_chunk():
    prop = _prop(feats=40)
    prop.extra_specs = [{"label": f"Extra {i}", "value": LONG_WORD}
                        for i in range(30)]
    html = B.build_html(_bro("corporate-grid"), prop, _profile(), [])
    assert "Feature number 39" in html and "Extra 29" in html
    assert html.count("Features &amp; Amenities") >= 3  # continuation chunks


def test_long_title_gets_long_class_and_wraps():
    title = "A Very Long " + LONG_WORD + " House Title " * 4
    # Force via settings (otherwise title is generated from fields).
    html = B.build_html(_bro("swiss-grid", settings={"title_override": title}),
                        _prop(), _profile(), [])
    # Merged Dean pagination uses title-xlong for >110 chars (smaller).
    assert "title title-xlong" in html
    assert ".title.title-xlong{font-size:17pt" in html.replace(" ", "")


def test_ellipsis_only_for_photo_captions():
    html = B.build_html(_bro("minimal-editorial"), _prop(), _profile(), [])
    # The only line-clamp/ellipsis rule targets figcaption overlays.
    for m in re.finditer(r"([^{}]*)\{([^{}]*text-overflow:ellipsis[^{}]*)\}",
                         html):
        assert "figcaption" in m.group(1), m.group(1)
    # Merged Dean captions shrink (caption-long) instead of clamping:
    # no text is hidden behind an ellipsis anywhere.
    assert "-webkit-line-clamp" not in html


# ---------- 3. progress / cancel ----------
def test_export_state_machine_progress_monotonic_and_clamped():
    st = B.ExportState()
    assert st.snapshot()["status"] == "queued"
    st.start()
    assert st.report(50, "half")["progress"] == 50
    assert st.report(20)["progress"] == 50       # never backwards
    assert st.report(999)["progress"] == 100     # clamped
    assert st.finish("done")["status"] == "done"
    assert st.report(10)["progress"] == 100      # terminal immutable
    assert st.cancel()["status"] == "done"       # cannot cancel done


def test_export_state_cancel_queued_immediate_running_via_check():
    q = B.ExportState(); q.cancel()
    assert q.snapshot()["status"] == "cancelled"
    r = B.ExportState(); r.start(); r.report(40)
    snap = r.cancel()
    assert snap["status"] == "running" and snap["cancel_requested"]
    with pytest.raises(B.RenderCancelled):
        r.check_cancelled()
    with pytest.raises(B.RenderCancelled):
        r.report(60)
    assert r.finish("done")["status"] == "cancelled"  # cancel wins


def test_render_cancelled_before_start_raises_without_work(tmp_path):
    with pytest.raises(B.RenderCancelled):
        B.render("<html></html>", tmp_path, "x", "a4", "pdf",
                 cancel_check=lambda: True)
    assert not list(tmp_path.glob("x*"))


def test_render_progress_stages_and_cancel_mid_pages(tmp_path):
    imgs = _imgs(tmp_path, 6)
    html = B.build_html(_bro("minimal-editorial"), _prop(), _profile(), imgs)
    seen = []
    files = B.render(html, tmp_path / "out", "pages", "a4", "png",
                     progress=lambda pct, msg: seen.append(pct))
    assert files and all(f.exists() for f in files)
    assert seen == sorted(seen) and seen[-1] == 100 and len(seen) >= 4

    # Cancel after the first page: stops, raises, partial pages removed.
    state = {"pages": 0}
    def prog(pct, msg):
        if msg.startswith("Page 2"):
            state["pages"] += 1
            raise B.RenderCancelled("stop")
    with pytest.raises(B.RenderCancelled):
        B.render(html, tmp_path / "out2", "pages", "a4", "png", progress=prog)
    assert state["pages"] == 1
    assert not list((tmp_path / "out2").glob("pages-page*.png"))


def test_start_render_background_completes_with_state(tmp_path):
    html = B.build_html(_bro("soft-rounded"), _prop(), _profile(), [])
    future, state = B.start_render(html, tmp_path / "bg", "bg", "a4", "pdf")
    files = future.result(timeout=120)
    assert files and files[0].suffix == ".pdf"
    snap = state.snapshot()
    assert snap["status"] == "done" and snap["progress"] == 100
