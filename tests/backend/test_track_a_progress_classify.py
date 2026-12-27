"""Track A additional scope (2026-12-27): permitted-URL fetch/render
progress states, honest bot-check classification (no false "blocked"
for fetch/render problems or listing pages with a sign-in/CAPTCHA
widget), and plain restricted-site reasons with same-screen options.
"""
import httpx
import pytest

from app import extraction

LISTING = """<html><head><title>5 Marla House for Sale in Education Town, Lahore</title>
<script src="https://www.google.com/recaptcha/api.js"></script></head><body>
<nav><a href="/login">Sign in to continue</a></nav>
<h1>5 Marla House for Sale in Education Town, Lahore</h1>
<div>PKR 2.75 Crore</div><ul><li>6 Beds</li><li>5 Baths</li><li>5 Marla</li></ul>
<div class="g-recaptcha" data-sitekey="x"></div>
<p>Family house near the park.</p>
</body></html>"""

FULLER = LISTING.replace(
    "<p>Family house near the park.</p>",
    "<h2>Details</h2><table><tr><td>Type</td><td>House</td></tr>"
    "<tr><td>Price</td><td>PKR 2.75 Crore</td></tr>"
    "<tr><td>Beds</td><td>6</td></tr><tr><td>Baths</td><td>5</td></tr>"
    "<tr><td>Area</td><td>5 Marla</td></tr>"
    "<tr><td>Purpose</td><td>For Sale</td></tr>"
    "<tr><td>Location</td><td>Education Town, Lahore</td></tr></table>"
    "<h2>Description</h2><p>A well maintained family house in Education "
    "Town, Lahore with a spacious lounge, terrace and car porch, close "
    "to the park and schools.</p>"
    '<img src="https://example.com/house-1600x1200.jpg">')


def _permitted(monkeypatch, fetch=None, render=None):
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "robots_allowed", lambda u: True)
    if fetch is not None:
        monkeypatch.setattr(extraction, "fetch_url", fetch)
    if render is not None:
        monkeypatch.setattr(extraction, "render_deep", render)


def test_permitted_url_progress_states_in_order(monkeypatch):
    def fake_render(url, progress=lambda pct, msg: None):
        progress(30, "Opening the listing page in a browser…")
        progress(58, "Scrolling to load all photos…")
        progress(68, "Collecting photos, map and details…")
        return {"html": FULLER, "final_url": url, "network_json": [],
                "extra_images": [], "map_urls": [], "coords": [],
                "expanded": 1}
    _permitted(monkeypatch,
               fetch=lambda url, use_cache=True: (LISTING, url),
               render=fake_render)
    progress = []
    r = extraction.extract_from_url(
        "https://example.com/listing/12345",
        progress=lambda pct, msg: progress.append((pct, msg)))
    assert r["fields"]["price_amount"]["value"] == 27500000
    msgs = " | ".join(m for _p, m in progress)
    for stage in ("Searching", "Fetching", "Reading the listing details",
                  "Opening the listing page in a browser",
                  "Collecting photos", "Checking values for conflicts",
                  "Details ready"):
        assert stage in msgs, msgs
    pcts = [p for p, _m in progress]
    assert pcts == sorted(pcts), progress


@pytest.mark.parametrize("exc,code", [
    (httpx.ConnectTimeout("timed out"), "fetch_timeout"),
    (httpx.ReadTimeout("timed out"), "fetch_timeout"),
    (httpx.ConnectError("connection refused"), "fetch_failed"),
    (httpx.HTTPError("network down"), "fetch_failed"),
])
def test_fetch_problem_is_not_claimed_blocked(monkeypatch, exc, code):
    def boom(url, use_cache=True):
        raise exc
    _permitted(monkeypatch, fetch=boom)
    with pytest.raises(extraction.FetchError) as err:
        extraction.extract_from_url("https://example.com/listing/12345")
    assert not isinstance(err.value, extraction.BlockedError)
    assert err.value.code == code
    assert err.value.status == "failed"
    text = str(err.value).lower()
    assert "bot" not in text and "captcha" not in text
    assert "blocked" not in text and "refused" not in text.replace(
        "does not mean the site refused us", "")


def test_render_problem_warning_is_honest_not_blocked(monkeypatch):
    def boom_render(url, progress=lambda pct, msg: None):
        progress(30, "Opening the listing page in a browser…")
        raise RuntimeError("browser crashed")
    _permitted(monkeypatch,
               fetch=lambda url, use_cache=True: (LISTING, url),
               render=boom_render)
    r = extraction.extract_from_url("https://example.com/listing/12345")
    warnings = " ".join(r["warnings"]).lower()
    assert "render" in warnings
    assert "was blocked" not in warnings


def test_listing_page_with_signin_and_captcha_widget_not_blocked():
    assert extraction.classify_block(LISTING, 200) is None
    r = extraction.extract_from_html(
        LISTING, "https://example.com/listing/12345", method="upload_html")
    assert r["fields"]["price_amount"]["value"] == 27500000
    assert r["fields"]["bedrooms"]["value"] == 6


def test_wall_pages_classified_by_actual_wall_not_scripts():
    login = ("<html><head><title>Sign in</title>"
             '<script src="https://www.google.com/recaptcha/api.js"></script>'
             "</head><body><h1>Sign in to continue</h1>"
             "<p>Please log in to view this listing.</p></body></html>")
    assert extraction.classify_block(login, 200) == "login_wall"
    bot = ("<html><head><title>Just a moment...</title></head><body>"
           "<h1>Verify you are human</h1><p>Checking your browser.</p>"
           "</body></html>")
    assert extraction.classify_block(bot, 200) == "bot_wall"
    # A bare 403 is an access refusal, not proof of a bot/CAPTCHA check.
    assert extraction.classify_block("", 403) == "http_block"
    assert extraction.classify_block("", 401) == "login_wall"
    assert extraction.classify_block("", 429) == "rate_limit"
    assert extraction.classify_block("", 503) is None
    assert extraction.classify_block("", 404) is None


def test_restricted_reasons_plain_and_options_complete():
    for block_type in ("site_terms", "robots", "bot_wall", "login_wall",
                       "rate_limit", "http_block"):
        err = extraction._blocked(block_type)
        assert err.block_type == block_type
        assert len(str(err)) > 20
        fix = err.fix.lower()
        # Same-screen options the UI offers must all be named honestly.
        assert "one-click" in fix or "send" in fix
        assert "screenshot" in fix
        assert "save" in fix or "saved page" in fix or "upload" in fix
        assert "manual" in fix or "by hand" in fix
    # 403 wording must not claim a bot/CAPTCHA check happened.
    msg = extraction._BLOCK_MESSAGES["http_block"].lower()
    assert "showed a bot" not in msg and "captcha check" not in msg
