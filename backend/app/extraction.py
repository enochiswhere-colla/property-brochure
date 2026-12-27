"""Extraction: SSRF guard, site-policy gate, robots, rate-limit/cache,
structured-data + adapters.

Never bypasses CAPTCHA/auth/paywalls/anti-bot/robots/site terms. Sites whose
terms prohibit automated reading are never fetched directly; their adapters
only parse HTML the user supplies themselves (paste/upload/capture/manual).
Blocked = stop + offer those alternatives. No stealth, no alternate UA.
"""
import ipaddress, json, re, socket, threading, time
from urllib.parse import urlparse, urljoin, urlunparse
from urllib.robotparser import RobotFileParser
import httpx
from bs4 import BeautifulSoup
from . import config
from .utils import field, normalize_digits, convert_area
from . import parser as rule_parser
from . import screenshot_ocr

ADAPTER_VERSION = "1.3"
_cache: dict = {}; _cache_lock = threading.Lock()
_last_fetch: dict = {}; _rate_lock = threading.Lock()
_robots_cache: dict = {}; _host_public_cache: dict = {}
MIN_DOMAIN_INTERVAL = 2.0  # seconds between requests to same domain
MAX_HTML_BYTES = 5 * 1024 * 1024
MAX_CACHE_ENTRIES = 50
ALTERNATIVES_FIX = ("Open the listing in your browser and use the one-click "
                    "“Send open page” capture on that page — everything else is "
                    "automatic, no copying. Or use a screenshot of the listing, "
                    "save the page (Ctrl+S) and upload the saved page, paste the "
                    "listing text, or enter the details by hand (manual). "
                    "We do not bypass logins, CAPTCHAs, robots rules or site terms.")


def http_client(**kw):
    """httpx client that survives malformed proxy env vars (e.g. an IPv6
    NO_PROXY entry httpx cannot parse) by falling back to a direct client."""
    try:
        return httpx.Client(**kw)
    except Exception:
        return httpx.Client(trust_env=False, **kw)


class BlockedError(Exception):
    """Access restricted (policy/robots/401/403/429/bot-check). Never bypassed.

    block_type classifies WHY, in plain terms the UI can act on:
    site_terms | robots | bot_wall | login_wall | rate_limit | http_block.
    Every block still ends in the one-click capture alternative, never a
    dead end."""
    def __init__(self, message, fix=ALTERNATIVES_FIX, code="access_restricted",
                 block_type="http_block"):
        super().__init__(message)
        self.fix = fix; self.code = code; self.status = "access_restricted"
        self.block_type = block_type


class FetchError(Exception):
    """Extraction failed / unsupported page (not an access restriction)."""
    def __init__(self, message, fix="Check the link, or paste/upload the listing instead.",
                 code="failed", status="failed"):
        super().__init__(message)
        self.fix = fix; self.code = code; self.status = status


class SSRFError(Exception):
    code = "invalid_url"; status = "invalid_url"


# ---------- URL validation / host matching / site policy ----------
def host_matches(host: str, domain: str) -> bool:
    """Exact or dot-suffix match only: notzameen.com and
    zameen.com.evil.example must NOT match zameen.com."""
    host = (host or "").lower().rstrip(".")
    domain = domain.lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


# (domain, site label, adapter name, direct fetch prohibited by site terms)
SITE_TABLE = [
    ("zameen.com", "zameen", "zameen", True),
    ("graana.com", "graana", "graana", True),
    ("olx.com.pk", "olx", "olx", True),
    ("olx.com", "olx", "olx", True),
    ("propertyonline.pk", "propertyonline", "propertyonline", True),
    ("ilaan.com", "ilaan", "ilaan", False),
]


def site_for_url(url: str):
    """Return (site, adapter_name, prohibited) for a URL/host."""
    host = (urlparse(url or "").hostname or "").lower()
    for domain, site, adapter, prohibited in SITE_TABLE:
        if host_matches(host, domain):
            return site, adapter, prohibited
    return (host or "unknown"), "generic", False


def policy_blocked(url: str) -> bool:
    return site_for_url(url)[2]


def normalize_url_syntax(url: str) -> str:
    """Syntax-only normalization/validation (no DNS, no fetching).
    Strips space, adds https:// when the scheme is missing, rejects
    credentials, bad/non-standard ports and over-long URLs."""
    u = (url or "").strip()
    if not u:
        raise SSRFError("The link is empty.")
    if len(u) > 2048:
        raise SSRFError("The link is too long.")
    if re.search(r"\s", u):
        raise SSRFError("The link contains spaces. Paste the full listing link only.")
    if u.startswith("//"):
        u = "https:" + u
    elif not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", u):
        if re.match(r"^[\w-]+(\.[\w-]+)+([/?#].*)?$", u):
            u = "https://" + u
        else:
            raise SSRFError("That does not look like a web link.")
    p = urlparse(u)
    if p.scheme not in ("http", "https"):
        raise SSRFError(f"Only http/https links are supported (got '{p.scheme or 'none'}').")
    if p.username or p.password:
        raise SSRFError("Links with a username/password inside them are not accepted.")
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        raise SSRFError("The link has no host name.")
    try:
        port = p.port
    except ValueError:
        raise SSRFError("The link has an invalid port number.")
    if port is not None and port not in (80, 443):
        raise SSRFError("Links with non-standard ports are not accepted.")
    if "%" in host:
        raise SSRFError("Links to local/private addresses are not allowed.")
    # IP literals first: a public IPv6 host has no dot, so the
    # single-label check below must not reject it as "local" (it did:
    # every IPv6 link was refused), and its netloc needs brackets.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if _ip_is_nonpublic(ip):
            raise SSRFError("Links to private/local network addresses are not allowed.")
        netloc_host = f"[{host}]" if ip.version == 6 else host
        netloc = netloc_host if port is None else f"{netloc_host}:{port}"
        return urlunparse((p.scheme, netloc, p.path or "/", p.params, p.query, ""))
    # Non-canonical numeric hosts (127.1, 0177.0.0.1, 0x7f.0.0.1) are
    # inet_aton spellings of IP addresses, not DNS names: resolvers and
    # browsers read them as IPs, so a syntax-only check must not wave
    # them through as public hostnames.
    labels = host.split(".")
    if all(re.fullmatch(r"0x[0-9a-f]+|\d+", lab) for lab in labels):
        raise SSRFError("Links to private/local network addresses are not allowed.")
    if host in ("localhost",) or host.endswith((".local", ".internal")) or "." not in host:
        raise SSRFError("Links to local/private addresses are not allowed.")
    netloc = host if port is None else f"{host}:{port}"
    return urlunparse((p.scheme, netloc, p.path or "/", p.params, p.query, ""))


_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _ip_is_nonpublic(ip) -> bool:
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified):
        return True
    if ip.version == 6:
        # ::ffff:127.0.0.1 and friends embed an IPv4 address.
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None:
            return _ip_is_nonpublic(mapped)
        return False
    # `in` across address families raises TypeError; CGNAT is IPv4-only.
    return ip in _CGNAT


def validate_source_url(url):
    """Validate a user-supplied source_url that is stored/shown but not
    fetched by us. Returns normalized URL or None; raises SSRFError."""
    if url is None or str(url).strip() == "":
        return None
    return normalize_url_syntax(str(url))


def validate_url(url: str) -> str:
    """Full validation incl. DNS: every resolved address must be public.
    Returns the normalized URL. (Residual DNS-rebinding TOCTOU between this
    check and connect is a documented accepted risk for self-hosted use;
    redirect hops and browser subresources are re-validated.)"""
    u = normalize_url_syntax(url)
    p = urlparse(u)
    host = p.hostname or ""
    try:
        dns_host = host.encode("idna").decode()
    except Exception:
        dns_host = host
    try:
        infos = socket.getaddrinfo(dns_host, p.port or (443 if p.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise SSRFError(f"Could not resolve host '{host}'. Check the link and your internet connection.")
    if not infos:
        raise SSRFError(f"Could not resolve host '{host}'.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _ip_is_nonpublic(ip) \
                or str(ip) in ("169.254.169.254", "100.100.100.200"):
            raise SSRFError("Links to private/local network addresses are not allowed.")
    return u


def _host_is_public(url: str) -> bool:
    """Cached SSRF check for browser subresources."""
    host = (urlparse(url or "").hostname or "").lower()
    now = time.time()
    cached = _host_public_cache.get(host)
    if cached and now - cached[0] < 300:
        return cached[1]
    try:
        validate_url(url); ok = True
    except Exception:
        ok = False
    if len(_host_public_cache) > 500:
        _host_public_cache.clear()
    _host_public_cache[host] = (now, ok)
    return ok


def _rate_limit(host: str, min_interval: float | None = None):
    interval = MIN_DOMAIN_INTERVAL if min_interval is None else max(MIN_DOMAIN_INTERVAL, min_interval)
    while True:
        with _rate_lock:
            wait = interval - (time.time() - _last_fetch.get(host, 0))
            if wait <= 0:
                if len(_last_fetch) > 500:
                    cutoff = time.time() - 3600
                    for h in [h for h, t in _last_fetch.items() if t < cutoff]:
                        _last_fetch.pop(h, None)
                _last_fetch[host] = time.time()
                return
        time.sleep(min(wait, 10))  # sleep outside the lock


def _read_capped(resp, cap: int) -> bytes:
    chunks, total = [], 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > cap:
            raise FetchError("That page is too large to read safely.",
                             "Save the listing page and upload it, or paste its text instead.",
                             code="too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _decode_body(data: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    for enc in ([m.group(1)] if m else []) + ["utf-8", "cp1256"]:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


def _robots(url: str):
    """(allowed, crawl_delay). Cached 1h per host, follows <=3 redirects
    with SSRF re-validation, product-token matching."""
    p = urlparse(url)
    host = f"{p.scheme}://{p.netloc}".lower()
    now = time.time()
    cached = _robots_cache.get(host)
    if cached and now - cached[0] < 3600:
        rp, delay = cached[1], cached[2]
        return (True if rp is None else rp.can_fetch("Brochures", url)), delay
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    rp, delay = None, None
    try:
        current = robots_url
        for _ in range(4):
            validate_url(current)
            with http_client(timeout=8, follow_redirects=False,
                             headers={"User-Agent": config.USER_AGENT}) as c:
                with c.stream("GET", current) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        current = urljoin(current, r.headers["location"]); continue
                    if r.status_code in (401, 403):
                        _robots_cache[host] = (now, _DenyAll(), None)
                        return False, None
                    if r.status_code != 200:
                        break
                    text = _read_capped(r, 512 * 1024).decode("utf-8", "replace")
                    rp = RobotFileParser(); rp.parse(text.splitlines())
                    try:
                        delay = rp.crawl_delay("Brochures")
                        if delay: delay = min(float(delay), 30.0)
                    except Exception:
                        delay = None
                    break
    except SSRFError:
        raise
    except Exception:
        rp, delay = None, None  # unreachable robots.txt: proceed cautiously, still rate-limited
    if len(_robots_cache) > 500:
        _robots_cache.clear()
    _robots_cache[host] = (now, rp, delay)
    return (True if rp is None else rp.can_fetch("Brochures", url)), delay


class _DenyAll:
    def can_fetch(self, *_a): return False


def robots_allowed(url: str) -> bool:
    return _robots(url)[0]


BLOCKED_MARKERS = ["captcha", "are you a robot", "verify you are human", "cf-challenge",
                   "attention required", "access denied", "please enable javascript and cookies",
                   "checking your browser", "bot detection", "unusual traffic"]
_STRONG_MARKERS = ["verify you are human", "are you a robot", "checking your browser",
                   "attention required", "access denied", "bot detection", "unusual traffic",
                   "please enable javascript and cookies", "sign in to continue",
                   "log in to continue"]


def _listing_signal_count(visible: str, title: str, h1: str) -> int:
    """How much this page already looks like a readable listing. A
    listing page with a sign-in link and a reCAPTCHA widget (very
    common) is readable, not a bot/login wall."""
    text = f"{title} {h1} {visible}"
    signals = 0
    if re.search(r"(?i)\b(pkr|rs\.?|usd|aed|\$)\s*[\d,]+"
                 r"|\b[\d,.]+\s*(crore|lakh|lac)\b", text):
        signals += 1
    if re.search(r"(?i)\b\d+\s*(beds?|bedrooms?|baths?|bathrooms?)\b", text):
        signals += 1
    if re.search(r"(?i)\b[\d,.]+\s*(marlas?|kanals?|sq\.?\s*(ft|yd)|"
                 r"square\s+(feet|yards|meters|metres))\b", text):
        signals += 1
    if re.search(r"(?i)\b(house|flat|apartment|plot|villa|portion|shop|"
                 r"office)\b[^.]{0,60}\b(for sale|for rent|to let)\b", text):
        signals += 1
    return signals


def _wall_kind(html: str) -> str | None:
    """'bot_wall' / 'login_wall' / None from the VISIBLE page only.

    Script tags (reCAPTCHA loaders, cf-challenge plumbing) never
    classify a page by themselves, and a page that already shows
    listing facts is readable even with a sign-in/CAPTCHA widget."""
    soup = _soup(html)
    title = (soup.title.get_text(" ", strip=True) if soup.title else "").lower()
    h1 = " ".join(h.get_text(" ", strip=True) for h in soup.find_all("h1")[:3]).lower()
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    visible = re.sub(r"\s+", " ", soup.get_text(" ").lower()).strip()
    if _listing_signal_count(visible, title, h1) >= 2:
        return None
    login_markers = ["sign in to continue", "log in to continue",
                     "sign in to view", "log in to view",
                     "login to continue", "please log in", "please sign in"]
    bot_markers = ["verify you are human", "are you a robot",
                   "checking your browser", "attention required",
                   "access denied", "bot detection", "unusual traffic",
                   "please enable javascript and cookies",
                   "just a moment"]
    head = f"{title} {h1}"
    # The heading says what the wall is; body text only counts on a
    # short wall page (a long listing mentioning these words in prose
    # or nav is not a wall).
    for marker in login_markers:
        if marker in head:
            return "login_wall"
    for marker in bot_markers + ["captcha"]:
        if marker in head:
            return "bot_wall"
    if len(visible) < 3000:
        for marker in login_markers:
            if marker in visible:
                return "login_wall"
        for marker in bot_markers:
            if marker in visible:
                return "bot_wall"
        if re.search(r"(complete|solve|enter|pass)\s+(the\s+)?captcha",
                     visible):
            return "bot_wall"
        if "cf-challenge" in (html or "")[:50000].lower():
            return "bot_wall"
    return None


def detect_blocked(html: str, status: int) -> str | None:
    """Strong signals only: a listing page that merely loads a reCAPTCHA
    script or shows a sign-in link is NOT a bot-check page."""
    if status in (401, 403, 429):
        return f"The website returned HTTP {status} and did not share the listing publicly."
    kind = _wall_kind(html)
    if kind == "login_wall":
        return "The website showed a login check. We do not bypass those checks."
    if kind == "bot_wall":
        return "The website showed a bot/CAPTCHA check. We do not bypass those checks."
    return None


def _fetch_error(exc: Exception) -> FetchError:
    """A network/fetch problem is a reading problem, never claimed as
    the site blocking us."""
    if isinstance(exc, httpx.TimeoutException):
        return FetchError(
            "The website did not answer in time, so the listing could "
            "not be fetched. This is a reading problem; it does not "
            "mean the site refused us.",
            fix=ALTERNATIVES_FIX, code="fetch_timeout", status="failed")
    return FetchError(
        "The listing page could not be fetched (connection problem). "
        "This is a reading problem; it does not mean the site refused us.",
        fix=ALTERNATIVES_FIX, code="fetch_failed", status="failed")


def fetch_url(url: str, use_cache: bool = True) -> tuple[str, str]:
    """Returns (html, final_url). Policy + SSRF re-checked on every hop,
    streamed with a size cap and content-type check."""
    with _cache_lock:
        cached = _cache.get(url) if use_cache else None
        if cached and time.time() - cached[0] < 3600:
            html, final = cached[1], cached[2]
        else:
            html = final = None
    if html is not None:
        # Policy/robots are re-checked on a cache hit: a site that has
        # since disallowed automated reading (or a stale/poisoned entry
        # pointing at a policy-blocked final URL) must not be served
        # from cache as if nothing changed.
        if policy_blocked(url) or policy_blocked(final):
            raise _blocked("site_terms")
        if not robots_allowed(final):
            raise _blocked("robots")
        return html, final
    current = url
    for _ in range(6):
        if policy_blocked(current):
            raise _blocked("site_terms")
        current = validate_url(current)
        # robots.txt is honoured on every redirect hop, not just the
        # first URL: a redirect may land on a disallowed host/path.
        allowed, delay = _robots(current)
        if not allowed:
            raise _blocked("robots")
        host = urlparse(current).hostname or ""
        _rate_limit(host, delay)
        try:
            return _fetch_hop(url, current)
        except _Redirect as redir:
            current = redir.url
            continue
    raise FetchError("Too many redirects.", code="too_many_redirects")


class _Redirect(Exception):
    def __init__(self, url):
        self.url = url


def _fetch_hop(original_url, current):
    """One fetch hop; returns (html, final) or raises _Redirect."""
    try:
        with http_client(timeout=20, follow_redirects=False,
                          headers={"User-Agent": config.USER_AGENT, "Accept-Language": "en-PK,en;q=0.9,ur;q=0.8", "Accept": "text/html,application/xhtml+xml"}) as c:
            with c.stream("GET", current) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    raise _Redirect(urljoin(current, r.headers["location"]))
                ctype = (r.headers.get("content-type") or "").lower()
                if r.status_code in (401, 403, 429):
                    raise _blocked(classify_block("", r.status_code) or "http_block")
                if r.status_code >= 400:
                    raise FetchError(f"The website returned HTTP {r.status_code}.",
                                     code=f"http_{r.status_code}")
                if ctype and not any(t in ctype for t in
                                     ("text/html", "application/xhtml", "text/plain")):
                    raise FetchError("That link did not return a web page.",
                                     code="unsupported", status="unsupported")
                html = _decode_body(_read_capped(r, MAX_HTML_BYTES), ctype)
        block = classify_block(html, 200)
        if block:
            raise _blocked(block)
        with _cache_lock:
            _cache[original_url] = (time.time(), html, current)
            while len(_cache) > MAX_CACHE_ENTRIES:
                _cache.pop(next(iter(_cache)))
        return html, current
    except httpx.HTTPError as exc:
        raise _fetch_error(exc) from exc


def render_with_playwright(url: str) -> str:
    """Public JS page render, no stealth. Every subresource/redirect is
    SSRF-checked; main-frame status is honoured; final URL re-validated."""
    url = validate_url(url)
    if policy_blocked(url):
        raise _blocked("site_terms")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        from .browser import launch_chromium
        browser = launch_chromium(pw)
        try:
            context = browser.new_context(user_agent=config.USER_AGENT, accept_downloads=False)
            page = context.new_page()
            page.on("popup", lambda p: p.close())
            page.on("download", lambda d: d.cancel())

            def _route(route):
                req_url = route.request.url
                if route.request.resource_type in ("media", "font"):
                    return route.abort()
                if req_url.startswith(("data:", "blob:", "about:")):
                    return route.continue_()
                if not req_url.startswith(("http://", "https://")) or not _host_is_public(req_url):
                    return route.abort()
                return route.continue_()

            page.route("**/*", _route)
            response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            status = response.status if response else 0
            if status in (401, 403, 429):
                raise _blocked(classify_block("", status) or "http_block")
            if status >= 400:
                raise FetchError(f"The website returned HTTP {status}.", code=f"http_{status}")
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(800)
            except Exception:
                pass
            final = page.url
            if final and final != url:
                validate_url(final)
                if policy_blocked(final) or not robots_allowed(final):
                    raise _blocked("robots")
            html = page.content()
            if len(html.encode("utf-8", "ignore")) > MAX_HTML_BYTES * 2:
                raise FetchError("That page is too large to read safely.", code="too_large")
        finally:
            browser.close()
    block = classify_block(html, 200)
    if block:
        raise _blocked(block)
    return html


# ---------- deep rendered fetch (JS pages, Read More, lazy photos) ----------
# Legitimate rendered-browser route: full JS rendering like a normal
# visitor, honest UA, Pakistan locale/timezone, patient loading, expand
# Read-More/show-more sections, scroll for lazy content, and keep the
# public JSON the page itself loads. No stealth, no fingerprint evasion,
# no CAPTCHA/login bypass: a bot/login wall is detected, classified and
# handed to the one-click capture route instead.
# Expand clicks are restricted to safe disclosure controls only:
# <summary>/<details>, aria-expanded="false" toggles, and non-submit
# <button>s outside any <form> whose label says read/show more. Generic
# div/span/[role=button] and every <a> are never clicked — a "Read more"
# styled div or link can equally be a save/favourite/contact/navigation
# action, and triggering site actions is not reading a listing.
_EXPAND_JS = r"""
() => {
  const wanted = /^(read more|show more|see more|view more|load more|more details|show all|view all|expand|مزید|مزید دیکھیں|اور دیکھیں)\b/i;
  let clicked = 0;
  const safe = el => {
    if (!el || el.disabled || el.getAttribute('aria-disabled') === 'true') return false;
    if (el.closest && el.closest('form')) return false;
    const tag = (el.tagName || '').toLowerCase();
    if (tag === 'a') return false;
    // Explicit submit buttons are never clicked. (A <button> with no type
    // attribute reports type "submit" in the DOM even outside a form;
    // outside a form it submits nothing, and it is the common read-more
    // shape, so only the explicit attribute / a form owner excludes it.)
    if (tag === 'button' && ((el.getAttribute('type') || '').toLowerCase() === 'submit'
        || el.form)) return false;
    if (el.getAttribute && el.getAttribute('href')) return false;
    return true;
  };
  const visible = el => !!(el.getClientRects && el.getClientRects().length);
  const done = new Set();
  // aria-expanded disclosure toggles (accordions / read-more widgets).
  for (const el of document.querySelectorAll('[aria-expanded="false"]')) {
    if (clicked >= 25) break;
    if (!safe(el) || !visible(el)) continue;
    const txt = (el.innerText || el.textContent || '').trim();
    if (txt.length > 60) continue;
    try { el.click(); clicked++; done.add(el); } catch (e) {}
  }
  // Non-submit buttons outside forms + <summary>, labelled as expanders.
  for (const el of document.querySelectorAll('button, summary')) {
    if (clicked >= 25) break;
    if (!safe(el) || !visible(el) || done.has(el)) continue;
    if (el.getAttribute && el.getAttribute('aria-expanded') === 'true') continue;
    const txt = (el.innerText || el.textContent || '').trim();
    if (!txt || txt.length > 40 || !wanted.test(txt)) continue;
    try { el.click(); clicked++; } catch (e) {}
  }
  // <details> sections open directly, no click needed.
  document.querySelectorAll('details:not([open])').forEach(d => { d.open = true; clicked++; });
  return clicked;
}
"""

_COLLECT_JS = r"""
() => {
  const imgs = new Set();
  const add = u => { if (u && /^https?:\/\//.test(u)) imgs.add(u); };
  // Other listings' cards, maps, icons, avatars and ads are not this
  // listing's photos; tiny rendered images (<200px either side, when
  // the browser knows the natural size) are icons/thumbnails of junk.
  const junkCtx = /similar|related|recommend|other[-_ ]?(listing|propert)|you[-_ ]?may[-_ ]?also|map|logo|icon|avatar|sprite|sponsored|advertisement|agent|seller|profile|breadcrumb|social|share/i;
  const junkEl = el => {
    const hasLarge = el.getAttribute && ['data-large','data-full','data-zoom','data-original']
      .some(a => el.getAttribute(a));
    if (!hasLarge && el.naturalWidth && el.naturalHeight &&
        (el.naturalWidth < 200 || el.naturalHeight < 200)) return true;
    let node = el;
    for (let i = 0; node && i < 7; i++, node = node.parentElement) {
      const ident = ((node.id || '') + ' ' + (node.className || '') + ' ' +
                     (node.getAttribute && node.getAttribute('aria-label') || ''));
      if (junkCtx.test(ident)) return true;
      if (node.tagName === 'NAV' || node.tagName === 'FOOTER') return true;
    }
    return junkCtx.test(el.alt || '');
  };
  document.querySelectorAll('img, source').forEach(el => {
    if (junkEl(el)) return;
    add(el.currentSrc); add(el.src);
    for (const a of ['data-src','data-large','data-full','data-zoom','data-original','data-lazy-src','data-bg'])
      add(el.getAttribute && el.getAttribute(a));
    const ss = el.getAttribute && el.getAttribute('srcset');
    if (ss) ss.split(',').forEach(p => add(p.trim().split(/\s+/)[0]));
  });
  document.querySelectorAll('[style*="background"]').forEach(el => {
    const m = (el.getAttribute('style') || '').match(/url\(["']?(https?:[^"')]+)/);
    if (m) add(m[1]);
  });
  const maps = [];
  document.querySelectorAll('iframe[src], a[href]').forEach(el => {
    const u = el.src || el.href || '';
    if (/google\.[^/]+\/maps|maps\.google|openstreetmap\.org|bing\.com\/maps/i.test(u)) maps.push(u);
  });
  const coords = [];
  document.querySelectorAll('[data-lat],[data-latitude],[data-lng],[data-longitude]').forEach(el => {
    const lat = el.getAttribute('data-lat') || el.getAttribute('data-latitude');
    const lng = el.getAttribute('data-lng') || el.getAttribute('data-longitude');
    if (lat && lng) coords.push([lat, lng]);
  });
  return {images: [...imgs].slice(0, 200), maps: maps.slice(0, 10), coords: coords.slice(0, 5)};
}
"""


def classify_block(html: str, status: int) -> str | None:
    """Plain-words block type, or None when the page looks readable.

    Honest classification: a bare HTTP 403 is an access refusal
    (http_block), not proof a bot/CAPTCHA check happened; fetch and
    render problems never reach here (they are FetchError, not
    blocked)."""
    if status == 429:
        return "rate_limit"
    if status == 401:
        return "login_wall"
    if status == 403:
        return "http_block"
    if status and status >= 400:
        return None  # 404/5xx etc: a fetch problem, not a block
    return _wall_kind(html)


_BLOCK_MESSAGES = {
    "site_terms": "This website's terms do not allow automated reading of its listings, so we did not fetch it.",
    "robots": "This website's robots.txt asks automated tools not to read that page, so we stopped.",
    "bot_wall": "This website showed a bot/CAPTCHA check to automated reading. We do not bypass those checks.",
    "login_wall": "This listing needs a login to view. We never use your login details.",
    "rate_limit": "This website asked us to slow down (rate limit), so we stopped instead of pushing it.",
    "http_block": "This website refused the direct read (HTTP access refusal) and did not share the listing publicly. That does not prove a bot check happened.",
}


def _blocked(block_type: str) -> BlockedError:
    return BlockedError(_BLOCK_MESSAGES.get(block_type, _BLOCK_MESSAGES["http_block"]),
                        block_type=block_type)


def render_deep(url: str, progress=lambda pct, msg: None) -> dict:
    """Render a public listing page fully and interact like a reader:
    wait for JS, expand Read More, scroll for lazy photos, collect the
    page's own public JSON + photo/map candidates.

    Returns {html, final_url, network_json, extra_images, map_urls,
    coords, expanded}. Raises BlockedError (classified) on walls."""
    url = validate_url(url)
    if policy_blocked(url):
        raise _blocked("site_terms")
    from playwright.sync_api import sync_playwright
    network_json: list = []
    with sync_playwright() as pw:
        from .browser import launch_chromium
        browser = launch_chromium(pw)
        try:
            context = browser.new_context(
                user_agent=config.USER_AGENT, accept_downloads=False,
                locale="en-PK", timezone_id="Asia/Karachi",
                viewport={"width": 1366, "height": 900},
                extra_http_headers={"Accept-Language": "en-PK,en;q=0.9,ur;q=0.8"})
            page = context.new_page()
            page.on("popup", lambda p: p.close())
            page.on("download", lambda d: d.cancel())

            def _route(route):
                req_url = route.request.url
                if route.request.resource_type in ("media", "font"):
                    return route.abort()
                if req_url.startswith(("data:", "blob:", "about:")):
                    return route.continue_()
                if not req_url.startswith(("http://", "https://")) or not _host_is_public(req_url):
                    return route.abort()
                return route.continue_()

            page.route("**/*", _route)

            def _on_response(resp):
                # Keep the public JSON the page itself loads (listing APIs
                # the site serves to any visitor). Same-site only, >=3
                # listing signals, body capped before parse — see
                # _accept_network_json. Cross-site tracker/ad JSON and
                # signal-free payloads are never treated as listing data.
                try:
                    if len(network_json) >= 12:
                        return
                    if not _host_is_public(resp.url):
                        return
                    obj = _accept_network_json(
                        url, resp.url, resp.status, resp.headers, resp.body)
                    if obj is not None:
                        network_json.append(obj)
                except Exception:
                    pass

            page.on("response", _on_response)
            progress(30, "Opening the listing page in a browser…")
            response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = response.status if response else 0
            if status in (401, 403, 429):
                raise _blocked(classify_block("", status) or "http_block")
            if status >= 400:
                raise FetchError(f"The website returned HTTP {status}.", code=f"http_{status}")
            try:
                page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass
            # A bot/login wall is classified BEFORE any expand click or
            # scroll interaction: we never poke at a challenge page.
            early_block = classify_block(page.content(), 200)
            if early_block:
                raise _blocked(early_block)
            progress(45, "Opening “Read more” sections…")
            expanded = 0
            for _ in range(3):
                try:
                    n = page.evaluate(_EXPAND_JS)
                except Exception:
                    break
                expanded += int(n or 0)
                if not n:
                    break
                page.wait_for_timeout(900)
            progress(58, "Scrolling to load all photos…")
            try:
                height = page.evaluate("document.body ? document.body.scrollHeight : 0")
                steps = max(1, min(14, int(height // 800) + 1))
                for i in range(steps):
                    page.evaluate(f"window.scrollTo(0, {(i + 1) * 800})")
                    page.wait_for_timeout(450)
                page.evaluate("window.scrollTo(0, 0)")
                page.wait_for_timeout(600)
            except Exception:
                pass
            # Expand again after lazy sections appear.
            try:
                expanded += int(page.evaluate(_EXPAND_JS) or 0)
                page.wait_for_timeout(700)
            except Exception:
                pass
            progress(68, "Collecting photos, map and details…")
            collected = {"images": [], "maps": [], "coords": []}
            try:
                collected = page.evaluate(_COLLECT_JS) or collected
            except Exception:
                pass
            final = page.url
            if final and final != url:
                validate_url(final)
                if policy_blocked(final):
                    raise _blocked("site_terms")
                if not robots_allowed(final):
                    raise _blocked("robots")
            html = page.content()
            if len(html.encode("utf-8", "ignore")) > MAX_HTML_BYTES * 2:
                raise FetchError("That page is too large to read safely.", code="too_large")
        finally:
            browser.close()
    block = classify_block(html, 200)
    if block:
        raise _blocked(block)
    return {"html": html, "final_url": final, "network_json": network_json,
            "extra_images": collected.get("images") or [],
            "map_urls": collected.get("maps") or [],
            "coords": collected.get("coords") or [], "expanded": expanded}


def _inject_network_json(html: str, network_json: list) -> str:
    """Append the page's own public JSON as embedded-JSON script tags so
    the existing structured parser reads it with full provenance."""
    if not network_json:
        return html
    tags = []
    for obj in network_json[:12]:
        try:
            payload = json.dumps(obj).replace("</", "<\\/")
        except Exception:
            continue
        if len(payload) > 2 * 1024 * 1024:
            continue
        tags.append(f'<script type="application/json" data-source="page-json">{payload}</script>')
    if not tags:
        return html
    joined = "".join(tags)
    if "</body>" in html:
        return html.replace("</body>", joined + "</body>", 1)
    return html + joined


def merge_results(base: dict, extra: dict) -> dict:
    """Merge two extraction passes (static + rendered, or capture passes)
    field-wise: higher priority/confidence wins, longer description wins,
    lists/photos union. Candidates union so conflicts stay honest."""
    if not base:
        return extra
    if not extra:
        return base
    out = dict(base)
    fields = dict(base.get("fields") or {})
    prio = dict(base.get("_priorities") or {})
    for name, f in (extra.get("fields") or {}).items():
        if not isinstance(f, dict) or f.get("value") in (None, ""):
            continue
        cur = fields.get(name)
        if cur is None or cur.get("value") in (None, ""):
            fields[name] = f
            prio[name] = (extra.get("_priorities") or {}).get(name, 50)
            continue
        if name in ("description_original", "description_clean"):
            if len(str(f["value"])) > len(str(cur["value"])):
                fields[name] = f
            continue
        ep = (extra.get("_priorities") or {}).get(name, 50)
        bp = prio.get(name, 50)
        if ep > bp or (ep == bp and (f.get("confidence") or 0) > (cur.get("confidence") or 0)):
            fields[name] = f
            prio[name] = ep
    out["fields"] = fields
    out["_priorities"] = prio
    cand = {k: list(v) for k, v in (base.get("_candidates") or {}).items()}
    for k, vals in (extra.get("_candidates") or {}).items():
        for v in vals:
            if v not in cand.setdefault(k, []):
                cand[k].append(v)
    out["_candidates"] = cand
    cand_prio = {k: list(v) for k, v in (base.get("_candidate_priorities") or {}).items()}
    for k, vals in (extra.get("_candidate_priorities") or {}).items():
        for entry in vals:
            if entry not in cand_prio.setdefault(k, []):
                cand_prio[k].append(entry)
    out["_candidate_priorities"] = cand_prio
    for key in ("features", "amenities", "nearby"):
        merged = list(base.get(key) or [])
        for item in extra.get(key) or []:
            if item not in merged:
                merged.append(item)
        out[key] = merged
    specs = list(base.get("extra_specs") or [])
    seen = {(s.get("label"), s.get("value")) for s in specs if isinstance(s, dict)}
    for s in extra.get("extra_specs") or []:
        if isinstance(s, dict) and (s.get("label"), s.get("value")) not in seen and len(specs) < 30:
            specs.append(s)
            seen.add((s.get("label"), s.get("value")))
    out["extra_specs"] = specs
    imgs = [(u, 0) for u in (base.get("images") or [])] + \
           [(u, 0) for u in (extra.get("images") or [])]
    out["images"] = _dedupe_image_variants(imgs, limit=60)
    out["floor_plan_images"] = list(dict.fromkeys(
        (base.get("floor_plan_images") or []) + (extra.get("floor_plan_images") or [])))[:10]
    out["warnings"] = list(dict.fromkeys(
        (base.get("warnings") or []) + (extra.get("warnings") or [])))
    branding = {k: list(v) for k, v in (base.get("previous_branding") or {}).items()}
    for k, vals in (extra.get("previous_branding") or {}).items():
        for v in vals or []:
            if v not in branding.setdefault(k, []):
                branding[k].append(v)
    out["previous_branding"] = branding
    if len(extra.get("raw_text") or "") > len(base.get("raw_text") or ""):
        out["raw_text"] = extra["raw_text"]
    return out



# ---------- extraction metadata (frontend contract) ----------
def extraction_metadata(site="unknown", adapter="generic", method="url", fields=None,
                        photos_count=0, conflicts=None, status=None,
                        error_code=None, error_message=None, completeness=None,
                        block_type=None):
    fields = fields or {}
    fields_count = sum(1 for k, f in fields.items()
                       if k != "description_original"
                       and isinstance(f, dict) and f.get("value") not in (None, ""))
    comp = rule_parser.completeness(
        fields, conflicts=conflicts, photos_count=photos_count,
    ) if completeness is None else completeness
    if status is None:
        if conflicts:
            status = "manual_review"
        elif comp >= 0.75 and photos_count:
            status = "successful"
        elif comp >= 0.35:
            # No photos yet is at most partial, never "successful".
            status = "partial"
        else:
            status = "manual_review"
    provenance = {}
    for f in fields.values():
        if isinstance(f, dict) and f.get("value") not in (None, ""):
            provenance[f.get("source") or "unknown"] = provenance.get(f.get("source") or "unknown", 0) + 1
    meta = {"site": site, "adapter": adapter, "method": method, "status": status,
            "completeness": comp,
            "fields_count": fields_count, "photos_count": int(photos_count or 0),
            "missing": rule_parser.missing_fields(fields),
            "conflicts": conflicts or [],
            "error_code": error_code, "error_message": error_message,
            "block_type": block_type,
            "provenance": provenance}
    if status != "successful":
        # Honest next steps for partial/blocked reads — never fabrication.
        meta["fallbacks"] = ["one_click_capture", "paste_text", "upload_html", "screenshot", "manual"]
    return meta


def error_metadata(url="", method="url", status="failed", error_code="failed",
                   error_message="", adapter=None, block_type=None):
    site, site_adapter, _ = site_for_url(url or "")
    return extraction_metadata(site=site, adapter=adapter or site_adapter, method=method,
                               status=status, error_code=error_code,
                               error_message=error_message, block_type=block_type)


def _conflict_candidates(result) -> dict:
    """Candidates that may legitimately create a conflict.

    A value read from the visible listing header (price/spec chips,
    priority 98) or a labelled details row (90) is not made "ambiguous"
    by a clearly lower-priority source disagreeing — structured data
    for a similar listing (86 and below), the free-text scan (50) or
    the URL (45). Only candidates within 9 priority points of the
    strongest source for that field are compared, so a labelled row
    vs structured data (90 vs 86) still conflicts honestly, while a
    header value vs similar-listing structured data does not.
    Area-unit differences (5 Marla vs 1,361 sq ft) are the same area
    stated two ways, never a conflict by themselves."""
    cand = result.get("_candidates") or {}
    prios = result.get("_candidate_priorities") or {}
    if not prios:
        out = {k: list(v) for k, v in cand.items()}
    else:
        out = {}
        for name, vals in cand.items():
            entries = prios.get(name) or []
            if not entries:
                out[name] = list(vals)
                continue
            strongest = max(p for _v, p in entries)
            out[name] = [v for v, p in entries if p >= strongest - 9]
    if out.get("area_value_sqft"):
        # The sq-ft comparison already covers real area disagreement;
        # marla-vs-sqft wording alone must not flag the field.
        out.pop("area_unit", None)
    return out


def _reconcile_per_floor_parts(result):
    """Per-floor room counts are parts of the total, never the total.

    "Ground Floor: 2 Bedrooms, 2 Bathrooms" + "First Floor: 3
    Bedrooms, 4 Bathrooms" with a details table / structured total
    of 5 beds / 6 baths used to save 2/2: the per-floor chips are
    read as header chips (priority 98) and beat the details row
    (90) and structured data (86), and the parts then "conflicted"
    with the total. Here, once every source has been read, part
    values are removed from the candidates and the field is the
    strongest stated total (details/structured/header) when one
    exists, otherwise the parts' sum. A stated total that disagrees
    with the parts' sum stays a real conflict for Check details."""
    parts_map = rule_parser.per_floor_room_parts(result.get("raw_text") or "")
    if not parts_map:
        return
    fields = result.setdefault("fields", {})
    cand = result.setdefault("_candidates", {})
    cand_prio = result.setdefault("_candidate_priorities", {})
    prios = result.setdefault("_priorities", {})

    def _as_int(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    for name, parts in parts_map.items():
        if len(parts) < 2:
            continue
        total = sum(parts)
        if not 0 < total <= rule_parser.ROOM_RANGES[name]:
            continue
        entries = list(cand_prio.get(name) or
                       [(v, 50) for v in cand.get(name) or []])
        strong = [(v, p) for v, p in entries
                  if _as_int(v) is not None and _as_int(v) not in parts
                  and p >= 82]
        if strong:
            chosen_v, chosen_p = max(strong, key=lambda e: e[1])
            chosen = _as_int(chosen_v)
        else:
            chosen = total
            chosen_p = max([p for v, p in entries if _as_int(v) == total]
                           + [90])
        retained = [(v, p) for v, p in entries if _as_int(v) not in parts]
        if not any(_as_int(v) == total and p >= 82 for v, p in retained):
            # The parts' sum is a real candidate: it agrees with the
            # stated total (no conflict) or disagrees (honest
            # conflict for the user to pick, never silently dropped).
            retained.append((total, 86 if strong else chosen_p))
        cand[name] = [v for v, _p in retained]
        cand_prio[name] = retained
        current = fields.get(name) or {}
        if _as_int(current.get("value")) != chosen:
            fields[name] = field(
                chosen, current.get("source") or "dom",
                current.get("source_ref") or result.get("source_url") or "",
                0.9, original_text=(
                    f"per-floor total {'+'.join(str(p) for p in parts)}"
                    if chosen == total else str(chosen)))
            prios[name] = chosen_p


def _finalize(result, method, source_url=""):
    """Recompute conflicts/completeness/metadata after any adapter merge."""
    fields = result.get("fields") or {}
    # Geo backstop, whatever route produced the fields (structured, DOM,
    # deep-render merge): a lone coordinate, 0,0, or an out-of-range pair
    # is a placeholder, not a location — drop it rather than store it.
    if "latitude" in fields or "longitude" in fields:
        lat = (fields.get("latitude") or {}).get("value")
        lng = (fields.get("longitude") or {}).get("value")
        if not _valid_coords(lat, lng):
            fields.pop("latitude", None); fields.pop("longitude", None)
            for k in ("latitude", "longitude"):
                (result.get("_candidates") or {}).pop(k, None)
                (result.get("_candidate_priorities") or {}).pop(k, None)
                (result.get("_priorities") or {}).pop(k, None)
            result.setdefault("warnings", []).append(
                "The page gave invalid map coordinates, so no map location "
                "was saved from them.")
    _reconcile_per_floor_parts(result)
    fields = result.get("fields") or {}
    # City/area backstop: a locality read as "city" (Education Town)
    # must not conflict with the real city (Lahore) when the same
    # value is the area name and a known-city candidate exists.
    _area_val = str((fields.get("area_name") or {}).get("value") or "").strip()
    _city_cands = (result.get("_candidates") or {}).get("city") or []
    _known = {c.lower() for c in rule_parser.CITIES}
    if _area_val and any(str(v).strip().lower() == _area_val.lower()
                         for v in _city_cands) and any(
            str(v).strip().lower() in _known
            and str(v).strip().lower() != _area_val.lower()
            for v in _city_cands):
        result["_candidates"]["city"] = [
            v for v in _city_cands
            if str(v).strip().lower() != _area_val.lower()]
        result["_candidate_priorities"]["city"] = [
            e for e in (result.get("_candidate_priorities") or {}).get("city", [])
            if str(e[0]).strip().lower() != _area_val.lower()]
        if str((fields.get("city") or {}).get("value") or "").strip().lower() \
                == _area_val.lower():
            _real_city = next(
                str(v) for v in result["_candidates"]["city"]
                if str(v).strip().lower() in _known)
            fields["city"] = field(_real_city, "dom",
                                   result.get("source_url") or "", 0.88,
                                   original_text=_real_city)
    result["conflicts"] = rule_parser.detect_conflicts(_conflict_candidates(result))
    _photos = len(result.get("images") or []) \
        + len(result.get("embedded_images") or [])
    result["completeness"] = rule_parser.completeness(
        fields, conflicts=result["conflicts"], photos_count=_photos)
    warnings = list(dict.fromkeys(result.get("warnings") or []))
    if not result["conflicts"]:
        # A previous pass may have flagged a conflict that this pass
        # resolved (e.g. per-floor parts); do not keep warning about it.
        warnings = [w for w in warnings if not w.startswith(
            "Some values conflict between sources")]
    if result["conflicts"] and not any("conflict" in w.lower() for w in warnings):
        warnings.append("Some values conflict between sources — please verify the highlighted fields.")
    result["warnings"] = warnings
    site, site_adapter, _ = site_for_url(source_url or result.get("source_url") or "")
    result["extraction"] = extraction_metadata(
        site=site, adapter=result.get("adapter") or site_adapter, method=method,
        fields=fields, photos_count=len(result.get("images") or [])
        + len(result.get("embedded_images") or []),
        conflicts=result["conflicts"], completeness=result["completeness"])
    return result


# ---------- HTML parsing ----------
def _soup(html): return BeautifulSoup(html or "", "lxml")


def _ident_text(el) -> str:
    """Element identity (id/class/aria/data-*) as spaced lower-case words,
    so similarProperties / similar-listings / similar_listings all read
    as "similar properties" / "similar listings"."""
    if el is None or not hasattr(el, "get"):
        return ""
    parts = [str(el.get(a) or "") for a in
             ("id", "aria-label", "data-testid", "data-test", "role")]
    parts += [str(c) for c in (el.get("class") or [])]
    raw = " ".join(parts)
    raw = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", raw)
    return re.sub(r"[^a-z0-9]+", " ", raw.lower()).strip()


# Sections that show OTHER listings. Their prices/beds/photos must never
# be read as this listing's — on Zameen the similar cards below the
# description were overwriting the visible header (2.75 Crore / 6 Beds
# became a similar card's 4.7 Crore / 5 Beds, with false conflicts).
_SIMILAR_RE = re.compile(
    r"\bsimilar\b|\brecommended\b|\brecommendations?\b"
    r"|\brelated\s+(listings?|properties|homes?|houses?|ads?)\b"
    r"|\b(other|more|nearby|suggested)\s+(listings?|properties|homes?|houses?|ads?)\b"
    r"|\byou\s+may\s+also\s+like\b|\balso\s+like\b|\bmore\s+like\s+this\b"
    r"|\b(listings?|properties)\s+by\s+(this|the\s+same|same)\s+(agent|seller|agency)\b"
    r"|\bsponsored\b|\badvertisements?\b", re.I)


# Finance widgets (home loan / mortgage / EMI calculators) show loan
# amounts, monthly payments and down payments next to the header.
# Those amounts are never this listing's price (Zameen listing
# 55038956: PKR 2.73 Lakh/mo and PKR 82.50 Lakh down payment were
# read as price candidates and conflicted with PKR 2.75 Crore).
_FINANCE_RE = re.compile(
    r"\b(home\s+loan|mortgage|loan\s+(calculator|amount|instalment|"
    r"installment|payment)|emi\s*(calculator)?|instalment\s+calculator|"
    r"installment\s+calculator|down\s*payment|monthly\s+payment|"
    r"financing\s+(options|calculator))\b", re.I)
_FINANCE_IDENT_RE = re.compile(
    r"\b(loan|mortgage|emi|instalment|installment|financing)\b", re.I)


def _prune_heading_led(soup, pattern):
    """Prune sections led by a heading matching ``pattern``.

    Real listing pages often use a plain <div> as the section heading
    ("Similar listings in Education Town", "Home Loan") with obfuscated
    classes, so heading-like div/span/p elements count too -- short
    text only, never a price/spec card. The block that contains the
    listing's own <h1> is never pruned."""
    for head in list(soup.find_all(["h2", "h3", "h4", "div", "span", "p"])):
        if getattr(head, "parent", None) is None:
            continue  # already removed with an ancestor
        if head.find("h1"):
            continue
        heading = re.sub(r"\s+", " ", head.get_text(" ", strip=True)).strip()
        if not heading or len(heading) > 80 or not pattern.search(heading):
            continue
        if re.search(r"(?i)\b(pkr|rs\.?)\s*[\d,]|\b\d+\s*(beds?|baths?|marlas?)\b",
                     heading):
            continue  # a card/spec line, not a section heading
        if head.name in ("div", "span", "p") and head.find(
                ["div", "section", "article", "ul", "ol", "table", "img", "a"]):
            continue  # container that merely contains the heading text
        # Climb to the section wrapper whose text starts with this
        # heading (and which holds no other section heading / the h1).
        container, node = None, head.parent
        while node is not None and getattr(node, "name", None) not in (
                None, "[document]", "html", "body", "main"):
            if node.find("h1"):
                break
            text = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
            if not text.lower().startswith(heading.lower()):
                break
            other_h2 = [h for h in node.find_all("h2") if h is not head]
            if other_h2:
                break
            if node.name in ("section", "div", "aside", "article", "ul", "ol"):
                container = node
            node = node.parent
        if container is not None:
            container.decompose()
            continue
        # Flat layout: drop the heading and following siblings up to
        # the next heading of the same or higher level.
        level = int(head.name[1]) if head.name in ("h2", "h3", "h4") else 2
        sib = head.next_sibling
        head.decompose()
        while sib is not None:
            nxt = sib.next_sibling
            if getattr(sib, "name", None) in ("h2", "h3", "h4") \
                    and int(sib.name[1]) <= level:
                break
            if hasattr(sib, "decompose"):
                sib.decompose()
            sib = nxt


def _prune_other_listing_cards(soup, main_id):
    """Cards linking to a DIFFERENT listing id are other listings,
    whatever heading/class the page gives them. Prune the card (the
    anchor itself, or the smallest card ancestor holding only that
    one other listing); never the block containing the main <h1>."""
    if not main_id:
        return
    for a in list(soup.find_all("a", href=True)):
        if getattr(a, "parent", None) is None:
            continue
        other_id = _listing_id_from_url(a.get("href") or "")
        if not other_id or other_id == main_id:
            continue
        card, node = a, a.parent
        while node is not None and getattr(node, "name", None) not in (
                None, "[document]", "html", "body", "main"):
            if node.find("h1"):
                break
            text = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
            if len(text) > 600:
                break
            ids = {_listing_id_from_url(x.get("href") or "")
                   for x in node.find_all("a", href=True)}
            ids.discard(None)
            if ids - {other_id}:
                break  # container of several listings, not one card
            if node.name in ("div", "li", "article", "section"):
                card = node
            node = node.parent
        if card is not None and getattr(card, "parent", None) is not None \
                and not card.find("h1"):
            card.decompose()


def _prune_unrelated_sections(soup, url=""):
    """Remove similar/related/recommended/other-listings, sponsored
    and finance-widget sections before any field, text or photo
    extraction. The block that contains the listing's own <h1> is
    never pruned."""
    for el in list(soup.find_all(["section", "div", "aside", "article", "ul", "ol"])):
        if getattr(el, "parent", None) is None:
            continue  # already removed with an ancestor
        if el.find("h1"):
            continue
        ident = _ident_text(el)
        if _SIMILAR_RE.search(ident) or _FINANCE_IDENT_RE.search(ident):
            el.decompose()
    _prune_heading_led(soup, _SIMILAR_RE)
    _prune_heading_led(soup, _FINANCE_RE)
    # Main listing id: the source URL, else the page's own canonical /
    # og:url (pasted/uploaded HTML without a source link).
    main_id = _listing_id_from_url(url or "")
    if not main_id:
        canonical = soup.find("link", rel=lambda v: v and "canonical" in v,
                              href=True)
        og_url = soup.find("meta", attrs={"property": "og:url"})
        for cand in ((canonical or {}).get("href") if canonical else "",
                     (og_url or {}).get("content") if og_url else ""):
            main_id = _listing_id_from_url(cand or "")
            if main_id:
                break
    _prune_other_listing_cards(soup, main_id)
    return soup


def _listing_id_from_url(url: str):
    m = re.search(r"(?:iid-|[-_/])(\d{5,})(?:\.html?)?(?:[/?#]|$)",
                  urlparse(url or "").path)
    return m.group(1) if m else None


_SIMILAR_STRUCT_KEY_RE = re.compile(
    r"similar|recommend|related(listing|propert|ad|home)"
    r"|(other|more|suggested|nearby)(listing|propert|home)"
    r"|youmayalsolike|morelikethis", re.I)


def _structured_node_ids(obj) -> list:
    """Digit ids a structured node claims for itself (id/url/@id…)."""
    ids = []
    for k, v in (obj or {}).items():
        if _norm_key(k) in ("id", "listingid", "propertyid", "adid",
                            "reference", "sku", "url", "@id") \
                and isinstance(v, (str, int)):
            ids += re.findall(r"\d{5,}", str(v))
    return ids


def _strip_similar_structured(obj, main_id=None, depth=0):
    """Drop similar/related subtrees from JSON-LD / embedded JSON, and
    listing nodes that identify as a DIFFERENT listing than the page
    URL (ItemList of similar homes, embedded similarProperties, …).
    Returns None for a dropped node. A node with no id is kept — the
    visible header still outranks it and it cannot create a conflict."""
    if depth > 12:
        return obj
    if isinstance(obj, list):
        out = []
        for item in obj:
            kept = _strip_similar_structured(item, main_id, depth + 1)
            if kept is not None:
                out.append(kept)
        return out
    if not isinstance(obj, dict):
        return obj
    type_val = str(obj.get("@type") or obj.get("type") or "")
    if "itemlist" in re.sub(r"[^a-z]", "", type_val.lower()):
        elements = obj.get("itemListElement") or []
        kept = [e for e in elements
                if isinstance(e, dict) and main_id
                and main_id in _structured_node_ids(
                    e.get("item") if isinstance(e.get("item"), dict) else e)]
        if not kept:
            return None  # a list of other listings, not this listing
        return {**obj, "itemListElement": [
            _strip_similar_structured(e, main_id, depth + 1) for e in kept]}
    if main_id and _listing_signals(obj) >= 2:
        ids = _structured_node_ids(obj)
        if ids and main_id not in ids:
            return None
    out = {}
    for k, v in obj.items():
        if _SIMILAR_STRUCT_KEY_RE.search(_norm_key(k)):
            continue
        kept = _strip_similar_structured(v, main_id, depth + 1)
        if kept is not None:
            out[k] = kept
    return out


def _balanced_json(text, start):
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
        elif ch == '"': in_str = True
        elif ch == "{": depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try: return json.loads(text[start:i + 1])
                except Exception: return None
    return None


def structured_data(html: str, base_url: str) -> dict:
    """JSON-LD, OpenGraph (all images), Twitter cards, microdata, embedded JSON."""
    out = {"jsonld": [], "og": {}, "og_images": [], "microdata": [], "embedded": []}
    soup = _soup(html)
    seen_ld = set()
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            obj = json.loads(tag.string or "{}")
            key = json.dumps(obj, sort_keys=True, default=str)
            if key not in seen_ld:
                seen_ld.add(key); out["jsonld"].append(obj)
        except Exception:
            pass
    try:
        import extruct
        data = extruct.extract(html, base_url=base_url or "https://example.com/",
                               syntaxes=["json-ld", "opengraph", "microdata"])
        for obj in data.get("json-ld", []) or []:
            key = json.dumps(obj, sort_keys=True, default=str)
            if key not in seen_ld:
                seen_ld.add(key); out["jsonld"].append(obj)
        for og in data.get("opengraph", []) or []:
            for k, v in (og.get("properties") or []):
                if k == "og:image":
                    if v not in out["og_images"]: out["og_images"].append(v)
                out["og"].setdefault(k, v)
        out["microdata"] = data.get("microdata", []) or []
    except Exception:
        pass
    for tag in soup.find_all("meta"):
        prop = tag.get("property") or tag.get("name") or ""
        content = tag.get("content") or ""
        if not content:
            continue
        if prop.startswith("og:"):
            out["og"].setdefault(prop, content)
            if prop in ("og:image", "og:image:secure_url", "og:image:url") \
                    and content not in out["og_images"]:
                out["og_images"].append(content)
        if prop in ("twitter:image", "twitter:image:src") and content not in out["og_images"]:
            out["og_images"].append(content)
        if prop in ("twitter:title", "twitter:description"):
            out["og"].setdefault(prop, content)
    base_tag = soup.find("base", href=True)
    if base_tag:
        out["base_href"] = urljoin(base_url or "", base_tag["href"])
    # The page's own canonical / og:url resolves relative photo links
    # when HTML was pasted/uploaded without a source link.
    canonical = soup.find("link", rel=lambda v: v and "canonical" in v, href=True)
    if canonical:
        out["canonical_url"] = urljoin(base_url or "", canonical["href"])
    if out["og"].get("og:url"):
        out["og_url"] = urljoin(base_url or "", out["og"]["og:url"])
    for tag in soup.find_all("script"):
        txt = tag.string or ""
        tag_id = tag.get("id") or ""
        if tag.get("type") == "application/json" or tag_id in ("__NEXT_DATA__", "__NUXT__"):
            try:
                out["embedded"].append(json.loads(txt))
                continue
            except Exception:
                pass
        for marker in ("window.__INITIAL_STATE__", "window.__NUXT__", "window.__data",
                       "window.__APOLLO_STATE__", "__INITIAL_STATE__",
                       "window.__PRELOADED_STATE__", "__PRELOADED_STATE__",
                       "window.__REDUX_STATE__", "window.dataLayer"):
            idx = txt.find(marker)
            if idx >= 0:
                brace = txt.find("{", idx)
                if brace >= 0:
                    obj = _balanced_json(txt, brace)
                    if obj is not None:
                        out["embedded"].append(obj)
                break
        # Next.js App Router streams data as escaped JSON inside
        # self.__next_f.push([1,"..."]) chunks; unescape and parse any
        # chunk that contains a JSON object with listing-shaped keys.
        if "__next_f" in txt and len(txt) < 500000:
            for chunk in re.findall(r'"((?:\\.|[^"\\]){40,})"', txt):
                if "price" not in chunk and "bedroom" not in chunk.lower():
                    continue
                try:
                    unescaped = json.loads('"' + chunk + '"')
                except Exception:
                    continue
                brace = unescaped.find("{")
                while brace >= 0:
                    obj = _balanced_json(unescaped, brace)
                    if isinstance(obj, dict) and _listing_signals(obj) >= 2:
                        out["embedded"].append(obj)
                        break
                    brace = unescaped.find("{", brace + 1)
    # Similar/related structured subtrees (and nodes identifying as a
    # different listing) are other people's listings — strip them here
    # so no field or photo candidate is ever read from them.
    main_id = _listing_id_from_url(base_url or "")
    for key in ("jsonld", "embedded", "microdata"):
        stripped = _strip_similar_structured(out.get(key) or [], main_id)
        out[key] = stripped if isinstance(stripped, list) else []
    return out


_WALK_KEYS = {"name", "title", "price", "pricecurrency", "currency", "description",
              "addresslocality", "addressregion", "streetaddress", "postalcode",
              "addresscountry", "latitude", "longitude", "numberofrooms",
              "numberofbedrooms", "bedrooms", "beds", "numberofbathrooms",
              "bathrooms", "baths", "kitchens", "numberoffloors", "floors",
              "storeys", "parking", "parkings", "lounges", "drawingrooms",
              "servantrooms", "floorsize", "area", "city", "address", "locality",
              "image", "images", "geo", "offers", "@type", "type", "category",
              # listing identity / agent / richer structured shapes
              "listingid", "propertyid", "adid", "reference", "sku", "productid",
              "agent", "seller", "broker", "listedby", "telephone", "phone",
              "whatsapp", "agency", "agencyname", "company", "organization",
              "photo", "photos", "gallery", "media", "thumbnailurl", "contenturl",
              "imageurl", "mainimage", "coverimage", "galleryimages", "imageurls",
              "propertyimages", "features", "amenities",
              "amenityfeature", "facilities", "highlights", "yearbuilt",
              "constructionyear", "built", "businessfunction", "offertype",
              "purpose", "listingtype", "transactiontype", "propertytype",
              "areasize", "areaunit", "coveredarea", "plotarea", "landarea",
              "totalarea", "size", "unit", "bedroomcount", "bathroomcount",
              "parkingspaces", "carparking", "garages", "amount", "period",
              "perunit", "priceperunit", "pricespecification", "location",
              "value", "unittext", "unitcode", "mapurl", "maplink", "googlemapsurl"}


def _walk(obj, found=None, depth=0):
    """Collect key -> [values] incl. dict/list values (address/geo/offers/
    floorSize/image) and @graph nesting. First values are not privileged."""
    found = found if found is not None else {}
    if depth > 10:
        return found
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = re.sub(r"[^a-z@]", "", str(k).lower())
            if lk in _WALK_KEYS and v not in (None, "", [], {}):
                found.setdefault(lk, []).append(v)
            _walk(v, found, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found, depth + 1)
    return found


_LISTING_SIGNAL_KEYS = {"price", "bedrooms", "numberofbedrooms", "bathrooms",
                        "numberofbathrooms", "area", "areasize", "floorsize",
                        "title", "name", "address", "city", "images", "photos",
                        "description", "purpose", "propertytype", "category"}


def _norm_key(k):
    return re.sub(r"[^a-z@]", "", str(k).lower())


def _listing_signals(obj) -> int:
    if not isinstance(obj, dict):
        return 0
    return sum(1 for k in obj if _norm_key(k) in _LISTING_SIGNAL_KEYS)


def _max_listing_signals(obj, depth=0) -> int:
    """Strongest listing-signal count at any node (wrapped payloads like
    {"data": {"listing": {...}}} count at the listing node itself)."""
    if depth > 8:
        return 0
    if isinstance(obj, dict):
        return max([_listing_signals(obj)]
                   + [_max_listing_signals(v, depth + 1) for v in obj.values()]
                   or [0])
    if isinstance(obj, list):
        return max([_max_listing_signals(v, depth + 1) for v in obj] or [0])
    return 0


# Common two-label public suffixes, so www.example.co.uk and
# api.example.co.uk are same-site but example.co.uk.evil.com is not.
_TWO_LABEL_SUFFIXES = {"co.uk", "org.uk", "com.pk", "org.pk", "net.pk",
                       "com.au", "net.au", "co.nz", "com.bd", "com.np",
                       "co.in", "com.lk", "com.sg", "com.my", "co.za",
                       "com.br", "com.mx", "com.tr", "co.jp", "co.kr"}


def _registrable_domain(host: str) -> str:
    host = (host or "").lower().rstrip(".")
    labels = [x for x in host.split(".") if x]
    if len(labels) <= 2:
        return host
    try:
        ipaddress.ip_address(host)
        return host  # IP literal: only itself is same-site
    except ValueError:
        pass
    if ".".join(labels[-2:]) in _TWO_LABEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _same_site(url_a: str, url_b: str) -> bool:
    a = _registrable_domain(urlparse(url_a or "").hostname or "")
    b = _registrable_domain(urlparse(url_b or "").hostname or "")
    return bool(a) and a == b


MAX_NETWORK_JSON_BYTES = 2 * 1024 * 1024


def _accept_network_json(page_url, resp_url, status, headers, body_loader):
    """Gate for JSON the rendered page itself loaded. Same-site
    (registrable domain) only — a tracker/ad JSON from another host is
    never listing data; at least 3 listing signals at some node; body
    capped BEFORE parsing (content-length checked before the body is
    even read). Returns the parsed object or None."""
    if status != 200:
        return None
    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    if "json" not in (headers.get("content-type") or "").lower():
        return None
    if not _same_site(page_url, resp_url):
        return None
    try:
        declared = int(headers.get("content-length") or 0)
    except (TypeError, ValueError):
        declared = 0
    if declared > MAX_NETWORK_JSON_BYTES:
        return None
    try:
        body = body_loader()
    except Exception:
        return None
    if not body or len(body) > MAX_NETWORK_JSON_BYTES:
        return None
    try:
        obj = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(obj, (dict, list)) or _max_listing_signals(obj) < 3:
        return None
    return obj


def _find_listing_nodes(obj, out=None, depth=0):
    """Dicts that look like one listing record (price/rooms/area/title…),
    so contextual keys (id, area{value,unit}, agent{...}) can be read
    from the right object instead of guessed from a global key soup."""
    out = out if out is not None else []
    if depth > 10:
        return out
    if isinstance(obj, dict):
        if _listing_signals(obj) >= 3:
            out.append(obj)
        for v in obj.values():
            _find_listing_nodes(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _find_listing_nodes(v, out, depth + 1)
    return out


def _node_get(node, *names):
    """Case/punctuation-insensitive key lookup on one dict."""
    wanted = {_norm_key(n) for n in names}
    for k, v in (node or {}).items():
        if _norm_key(k) in wanted and v not in (None, "", [], {}):
            return v
    return None


def _clean_text(soup) -> str:
    for t in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        t.decompose()
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()


def _srcset_best(srcset: str) -> str:
    if not srcset:
        return ""
    best, best_w = "", -1
    for m in re.finditer(r"([^\s]+)\s+(\d+)w\b", srcset):
        url = m.group(1).rstrip(",")
        if int(m.group(2)) > best_w:
            best, best_w = url, int(m.group(2))
    if best:
        return best
    for m in re.finditer(r"([^\s]+)\s+([\d.]+)x\b", srcset):
        url = m.group(1).rstrip(",")
        if float(m.group(2)) > best_w:
            best, best_w = url, float(m.group(2))
    if best:
        return best
    parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
    return parts[-1] if parts else ""


_SIZE_QUERY_KEYS = {"w", "h", "width", "height", "resize", "quality", "q", "fit",
                    "crop", "size", "thumb", "thumbnail"}


def _image_width_hint(url, explicit=0):
    """Best-known pixel width for an image URL (0 = unknown)."""
    if explicit:
        try:
            return int(explicit)
        except Exception:
            pass
    m = re.search(r"[-_/](\d{2,5})x(\d{2,5})(?=[-_./?#]|$)", url or "")
    if m:
        return int(m.group(1))
    # Bare width suffixes: photo-1600.jpg, photo_400.jpg
    m = re.search(r"[-_](\d{3,5})(?=[-_.]|$)", urlparse(url or "").path)
    if m:
        return int(m.group(1))
    m = re.search(r"cdn-cgi/image/[^/]*?width=(\d{2,5})", url or "")
    if m:
        return int(m.group(1))
    q = urlparse(url or "").query
    for pair in q.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if k.lower() in ("w", "width") and v.isdigit():
                return int(v)
    return 0


def _image_variant_key(url):
    """Group key for size variants of one photo: same host+path with size
    tokens (1-400x300.jpg, ?width=600, -thumb) removed."""
    p = urlparse(url or "")
    path = p.path.lower()
    path = re.sub(r"/cdn-cgi/image/[^/]+/", "/", path)
    path = re.sub(r"[-_/]\d{2,5}x\d{2,5}(?=[-_./]|$)", "", path)
    path = re.sub(r"[-_]\d{3,5}(?=[-_.]|$)", "", path)
    path = re.sub(r"[-_.](thumb|thumbnail|small|medium|large|mini|preview)(?=[-_.]|$)", "", path)
    keep = []
    for pair in p.query.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if k.lower() not in _SIZE_QUERY_KEYS:
                keep.append(pair)
    return (p.netloc.lower(), path, "&".join(sorted(keep)))


def _image_url_dims(url):
    """(width, height) the URL itself declares (0 = unknown per side):
    96x96 / 1600x1200 tokens, ?w=&h= / ?width=&height= parameters."""
    w = h = 0
    m = re.search(r"[-_/](\d{2,5})x(\d{2,5})(?=[-_./?#]|$)", url or "")
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    for pair in urlparse(url or "").query.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if v.isdigit() and k.lower() in ("w", "width"):
                w = int(v)
            elif v.isdigit() and k.lower() in ("h", "height"):
                h = int(v)
    return w, h


_JUNK_IMAGE_TOKENS = {"logo", "icon", "icons", "sprite", "avatar", "placeholder",
                      "favicon", "map", "maps", "staticmap", "sponsored",
                      "advertisement", "badge", "spinner",
                      "loading", "blank", "pixel", "tracking"}


def _is_junk_image_url(url, width_hint=0) -> bool:
    """Map/icon/logo/avatar/ad images and known-tiny (<200px either
    declared side) variants are not listing photos."""
    p = urlparse(url or "")
    path = p.path.lower()
    if path.endswith(".svg"):
        return True
    tokens = set(re.split(r"[^a-z0-9]+", path)) - {""}
    if tokens & _JUNK_IMAGE_TOKENS:
        return True
    if re.search(r"(location|static|google|street)[-_/]?map|map[-_/]?(thumb|image|pin|marker)",
                 path):
        return True
    if "banner" in tokens and tokens & {"ad", "ads", "promo", "sponsored"}:
        return True
    w, h = _image_url_dims(url)
    if width_hint:
        try:
            w = int(width_hint) or w
        except Exception:
            pass
    if (w and w < 200) or (h and h < 200):
        return True
    return False


_IMAGE_JUNK_CTX_RE = re.compile(
    r"\b(similar|related|recommended|recommendations?|map|maps|logo|icon|icons|"
    r"avatar|sprite|sponsored|advertisements?|agent|seller|profile|breadcrumb|"
    r"social|share)\b|\b(other|more|suggested)\s+(listings?|properties)\b", re.I)
_IMAGE_GALLERY_CTX_RE = re.compile(
    r"\b(gallery|photos?|slider|carousel|thumbnails?|lightbox)\b", re.I)


def _image_context_junk(el) -> bool:
    """True when the <img> sits in a similar-listings / map / agent /
    logo / ad / nav / footer context, or is labelled as one."""
    if el is None or not hasattr(el, "get"):
        return False
    label = " ".join(str(el.get(a) or "") for a in ("alt", "title", "aria-label"))
    if re.search(r"\b(logo|icon|avatar|map|profile\s+(photo|picture)|"
                 r"agent\s+(photo|picture))\b", label, re.I):
        return True
    node, depth = el, 0
    while node is not None and getattr(node, "name", None) not in (None, "[document]") \
            and depth < 8:
        if node.name in ("nav", "footer"):
            return True
        if _IMAGE_JUNK_CTX_RE.search(_ident_text(node)):
            return True
        node, depth = node.parent, depth + 1
    return False


def _image_in_gallery(el) -> bool:
    node, depth = el, 0
    while node is not None and getattr(node, "name", None) not in (None, "[document]") \
            and depth < 8:
        if _IMAGE_GALLERY_CTX_RE.search(_ident_text(node)):
            return True
        node, depth = node.parent, depth + 1
    return False


def _dedupe_image_variants(candidates, limit=30):
    """candidates: [(url, width_hint)] in discovery order. One entry per
    photo, keeping the largest known variant; order by first appearance.
    Junk (map/icon/logo/avatar/ad) and known-tiny (<200px) variants are
    dropped outright — a 96x96 icon is never a listing photo, even when
    it is the only candidate."""
    groups = {}
    order = []
    for url, hint in candidates:
        if not url or _is_junk_image_url(url, hint):
            continue
        key = _image_variant_key(url)
        w = _image_width_hint(url, hint)
        # An unsized original (no WxH token, no width param) is usually the
        # full-size file; rank it above sized variants of unknown width.
        # Thumbnail-named files lose ties against the plain original.
        unsized = 1 if (w == 0 and not re.search(r"\d{2,5}x\d{2,5}", url)) else 0
        thumb_named = 1 if re.search(r"[-_.](thumb|thumbnail|small|mini|preview)(?=[-_.]|$)",
                                     urlparse(url).path.lower()) else 0
        rank = (w, unsized, -thumb_named)
        if key not in groups:
            groups[key] = (url, rank, w)
            order.append(key)
        elif rank > groups[key][1]:
            groups[key] = (url, rank, w)
    picked = [groups[k] for k in order]
    # Known-tiny variants (<200px wide) are icons/thumbnail junk, not
    # photos — dropped even when they are all there is, so the honest
    # "no photos found" path runs instead of importing a 96px icon.
    picked = [p for p in picked if p[2] == 0 or p[2] >= 200]
    return [p[0] for p in picked[:limit]]


def _looks_like_image_url(url):
    path = urlparse(url or "").path.lower()
    return bool(re.search(r"\.(jpe?g|png|webp|gif|bmp|avif)$", path)) or \
        bool(re.search(r"(images?|photos?|media|uploads?|cdn)", path))


def _images(soup, base_url, limit=30, extra=None):
    candidates, relative_skipped = [], 0

    def add(src, el=None, width_hint=0, trust_el_dims=True):
        nonlocal relative_skipped
        if not src or not isinstance(src, str):
            return
        src = src.strip()
        # cid: references (saved-page embeds) are delivered as embedded
        # bytes separately; as URLs they only produce download failures.
        if not src or src.startswith(("data:", "javascript:", "blob:", "cid:")):
            return
        if el is not None and _image_context_junk(el):
            return  # similar-card / map / logo / avatar / ad / agent photo
        if el is not None and trust_el_dims:
            try:
                w, h = int(el.get("width") or 0), int(el.get("height") or 0)
            except Exception:
                w = h = 0
            url_w, url_h = _image_url_dims(src)
            known_w = width_hint or url_w
            # Known-tiny rendered image (<200px either side) with no
            # larger variant behind it is an icon/map thumbnail. A
            # gallery thumbnail whose file is actually larger (URL or
            # srcset declares >=200px) is a real photo and stays.
            if ((w and w < 200) or (h and h < 200)) \
                    and not (known_w and known_w >= 200) \
                    and not (url_h and url_h >= 200) \
                    and not _image_in_gallery(el):
                return
            if w >= 200 and not width_hint:
                width_hint = w  # display size of a kept gallery thumb
                # (<200) must not condemn the larger file behind it
        if not base_url and not src.startswith(("http://", "https://", "//")):
            relative_skipped += 1
            return
        full = urljoin(base_url or "", src).split("#")[0]
        if _is_junk_image_url(full, width_hint):
            return
        candidates.append((full, width_hint))

    def add_srcset(srcset, el=None):
        for m in re.finditer(r"([^\s,]+)\s+(\d+)w\b", srcset or ""):
            add(m.group(1), el, int(m.group(2)))
        if not re.search(r"\d+w\b", srcset or ""):
            best = _srcset_best(srcset or "")
            if best:
                add(best, el)

    for src in extra or []:
        if isinstance(src, tuple):
            add(src[0], None, src[1] if len(src) > 1 else 0)
        else:
            add(src)
    for el in soup.find_all(["img", "source"]):
        for attr in ("data-large", "data-full", "data-zoom", "data-original",
                     "data-src", "data-lazy-src", "data-lazy", "data-bg", "src"):
            if el.get(attr):
                # data-large/full/zoom/original name the full-size file
                # behind a thumbnail: the thumbnail's display size must
                # not condemn it.
                add(el.get(attr), el,
                    trust_el_dims=attr not in ("data-large", "data-full",
                                               "data-zoom", "data-original"))
        for attr in ("srcset", "data-srcset"):
            if el.get(attr):
                add_srcset(el.get(attr), el)
        # A thumbnail wrapped in a link to the full photo: take the link too.
        parent_a = el.find_parent("a")
        if parent_a and parent_a.get("href") and _looks_like_image_url(parent_a["href"]):
            add(parent_a["href"], el, trust_el_dims=False)
    for el in soup.find_all("video"):
        if el.get("poster"):
            add(el.get("poster"), el)
    for el in soup.find_all(attrs={"style": re.compile(r"background", re.I)}):
        for m in re.finditer(r"background(?:-image)?\s*:\s*url\(['\"]?([^'\")]+)", el.get("style", ""), re.I):
            add(m.group(1), el)
    for el in soup.find_all(attrs={"data-background": True}):
        add(el.get("data-background"), el)
    return _dedupe_image_variants(candidates, limit), relative_skipped


def _to_int(v):
    try:
        n = float(str(v).replace(",", ""))
        return int(n) if n == int(n) else n
    except Exception:
        m = re.search(r"\d+(?:\.\d+)?", normalize_digits(str(v)))
        return float(m.group()) if m else None


def _category_of(val):
    for cat, pat in rule_parser.CATEGORIES:
        if re.search(pat, str(val), re.I):
            return cat
    low = str(val).lower()
    return {"apartment": "apartment", "house": "house", "singlefamilyresidence": "house",
            "residence": "house", "land": "plot", "plot": "plot",
            "realestatelisting": None, "product": None, "offer": None}.get(
                re.sub(r"[^a-z]", "", low))


def _purpose_of(val):
    if re.search(r"rent|lease|kiraya|کرای", str(val), re.I):
        return "rent"
    if re.search(r"sale|sell|farokht|فروخت", str(val), re.I):
        return "sale"
    return None


_UNIT_MAP = {"sqft": "sqft", "ftk": "sqft", "square feet": "sqft", "sq ft": "sqft",
             "sq.ft": "sqft", "sq. ft.": "sqft", "square foot": "sqft",
             "sqm": "sqm", "mtk": "sqm", "square meters": "sqm", "square metres": "sqm",
             "sqyd": "sqyd", "ydk": "sqyd", "square yards": "sqyd", "sq yd": "sqyd",
             "marla": "marla", "marlas": "marla", "kanal": "kanal", "kanals": "kanal",
             "acre": "acre", "acres": "acre", "acr": "acre"}


def _unit_of(raw):
    if raw is None:
        return None
    key = re.sub(r"\s+", " ", str(raw).strip().lower())
    if key in _UNIT_MAP:
        return _UNIT_MAP[key]
    a = rule_parser.parse_area(f"1 {raw}")
    return a["unit"] if a else None


_LABEL_FIELDS = [
    (r"beds?|bedrooms?", "bedrooms"), (r"baths?|bathrooms?", "bathrooms"),
    (r"kitchens?", "kitchens"), (r"floors?|storeys?|stories", "floors"),
    (r"(?:tv\s*)?lounges?", "lounges"), (r"drawing\s*rooms?", "drawing_rooms"),
    (r"servant\s*(?:rooms?|quarters?)", "servant_rooms"),
    (r"parking(?:\s*spaces?)?", "parking"),
]
_COUNT_LABELS = {name for _, name in _LABEL_FIELDS}


def _valid_coords(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if lat == 0 and lng == 0:
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def _range_warning(pr) -> str | None:
    """Honest price-range warning, shared by every DOM/structured path
    (the text parser already emits the same wording)."""
    if pr and pr.get("range_max"):
        return (f"The price was given as a range (up to {pr['range_max']:,}); "
                "the lower figure is shown — please confirm the exact price.")
    return None


def _coords_from_map_url(u: str):
    """Coordinates a map link/embed itself publishes (q=lat,lng, @lat,lng,
    center=, ll=, mlat/mlon). Never geocoded or guessed."""
    if not u:
        return None
    for pat in (r"[?&](?:q|query|center|ll|destination)=(-?\d+\.\d+)[,%2C]+(-?\d+\.\d+)",
                r"@(-?\d+\.\d+),(-?\d+\.\d+)",
                r"[?&]mlat=(-?\d+\.\d+).*?[?&]mlon=(-?\d+\.\d+)",
                r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)"):
        m = re.search(pat, u)
        if m:
            got = _valid_coords(m.group(1), m.group(2))
            if got:
                return got
    return None


def _map_and_floorplan(soup, base_url):
    """Map link/coords + floor-plan images the page itself shows."""
    map_url, coords = "", None
    for el in soup.find_all(["iframe", "a"], src=True) + soup.find_all("a", href=True):
        u = el.get("src") or el.get("href") or ""
        if re.search(r"google\.[^/]+/maps|maps\.google|openstreetmap\.org|bing\.com/maps", u, re.I):
            if not map_url:
                map_url = urljoin(base_url or "", u)
            coords = coords or _coords_from_map_url(u)
    if coords is None:
        for el in soup.find_all(attrs={"data-lat": True}):
            coords = _valid_coords(el.get("data-lat"),
                                   el.get("data-lng") or el.get("data-longitude"))
            if coords:
                break
    floor_plans = []
    for img in soup.find_all("img"):
        label = " ".join(str(img.get(a) or "") for a in ("alt", "title", "class", "id"))
        src = img.get("data-large") or img.get("data-full") or img.get("src") or ""
        if src and re.search(r"floor[\s_-]?plan|layout[\s_-]?plan|نقشہ", label + " " + src, re.I):
            full = urljoin(base_url or "", src)
            if full.startswith(("http://", "https://")) and full not in floor_plans \
                    and not _is_junk_image_url(full) \
                    and not _image_context_junk(img):
                floor_plans.append(full)
    return map_url, coords, floor_plans[:10]


def _mismatched_structured_image_urls(sd, fields, priorities=None) -> set:
    """Photo URLs from structured listing nodes that disagree with the
    visible header (different price/beds/baths/area): that node is a
    similar listing, so its photos are not this listing's photos.
    Only true header-chip values (priority 98) count — a title-derived
    area must not condemn the listing's own structured photos."""
    def val(name):
        if priorities is not None and priorities.get(name, 0) < 98:
            return None
        return (fields.get(name) or {}).get("value")
    header_price, header_beds = val("price_amount"), val("bedrooms")
    header_baths = val("bathrooms")
    header_sqft = convert_area(val("area_value"), val("area_unit") or "", "sqft") \
        if val("area_value") and val("area_unit") else None
    if not any(v not in (None, "") for v in
               (header_price, header_beds, header_baths, header_sqft)):
        return set()
    bad = set()
    for blob in (sd.get("jsonld") or [], sd.get("embedded") or [],
                 sd.get("microdata") or []):
        for node in _find_listing_nodes(blob):
            found_n = _walk(node)
            mismatch = False
            for v in found_n.get("price", []):
                amount = None
                if isinstance(v, dict):
                    amount = _to_int(_node_get(v, "amount", "value", "price"))
                elif isinstance(v, (int, float, str)):
                    pr = rule_parser.parse_price(str(v))
                    amount = pr["amount"] if pr else _to_int(v)
                if amount and header_price and abs(amount - header_price) \
                        / max(amount, header_price) > 0.01:
                    mismatch = True
            for keys, header_v in ((("numberofbedrooms", "bedrooms", "beds"),
                                     header_beds),
                                    (("numberofbathrooms", "bathrooms", "baths"),
                                     header_baths)):
                if header_v in (None, ""):
                    continue
                for key in keys:
                    for v in found_n.get(key, []):
                        n = _to_int(v.get("value") if isinstance(v, dict) else v)
                        if n is not None and int(n) != int(header_v):
                            mismatch = True
            if header_sqft:
                for key in ("floorsize", "area", "areasize", "plotarea",
                            "landarea", "totalarea"):
                    for v in found_n.get(key, []):
                        sqft = None
                        if isinstance(v, dict):
                            unit = _unit_of(_node_get(v, "unitText", "unitCode", "unit"))
                            n = _to_int(_node_get(v, "value", "amount"))
                            if n and unit:
                                sqft = convert_area(n, unit, "sqft")
                        elif isinstance(v, str):
                            a = rule_parser.parse_area(v)
                            if a:
                                sqft = convert_area(a["value"], a["unit"], "sqft")
                        if sqft and abs(sqft - header_sqft) / max(sqft, header_sqft) > 0.01:
                            mismatch = True
            if not mismatch:
                continue
            for key in ("image", "images", "photo", "photos", "gallery",
                        "media", "thumbnailurl", "contenturl", "imageurl",
                        "mainimage", "coverimage", "galleryimages",
                        "imageurls", "propertyimages"):
                for v in found_n.get(key, []):
                    for item in (v if isinstance(v, list) else [v]):
                        if isinstance(item, dict):
                            item = item.get("url") or item.get("contentUrl") or ""
                        if isinstance(item, str) and item:
                            bad.add(item)
    return bad


class BaseAdapter:
    name = "generic"; version = ADAPTER_VERSION; hosts: tuple = ()

    def can_handle(self, url):
        host = (urlparse(url or "").hostname or "").lower()
        return any(host_matches(host, h) for h in self.hosts)

    def parse(self, html, url, method="url"):
        return generic_parse(html, url, self.name, method)


def generic_parse(html, url, adapter="generic", method="url"):
    soup = _prune_unrelated_sections(_soup(html), url)
    sd = structured_data(html, url)
    fields, warnings, candidates, priorities = {}, [], {}, {}
    candidate_priorities = {}
    # Per-field provenance: source says WHERE the value was read from
    # (json-ld / embedded-json / microdata / meta / dom / text / url);
    # the extraction method (url/paste/upload/capture) stays in the
    # extraction metadata, as before.
    def put(name, value, conf, orig="", priority=50, source_kind="dom",
            candidate_priority=None):
        if value in (None, ""):
            return
        if name in ("agent_name", "agency_name") \
                and rule_parser.is_junk_party_name(value):
            return  # "Similar Properties" is a heading, not an agency
        candidates.setdefault(name, []).append(value)
        candidate_priorities.setdefault(name, []).append(
            (value, priority if candidate_priority is None else candidate_priority))
        if name not in fields or priority > priorities.get(name, 0) \
                or (priority == priorities.get(name, 0) and conf > fields[name]["confidence"]):
            fields[name] = field(value, source_kind, url or adapter, conf,
                                 original_text=orig or str(value))
            priorities[name] = priority

    def put_area(value, unit, conf, orig="", priority=50, source_kind="dom",
                 covered=False, candidate_priority=None):
        """Write an area value+unit pair and record a sq-ft candidate so
        conflict detection compares like with like (10 marla == 5445 sq ft
        is the same area, not a conflict). Covered (built) area is its own
        field, never conflated with plot area."""
        if value in (None, "") or not unit:
            return
        if covered:
            put("covered_area", value, conf, orig, priority, source_kind,
                candidate_priority=candidate_priority)
            put("covered_area_unit", unit, conf, orig, priority, source_kind,
                candidate_priority=candidate_priority)
            return
        sqft = convert_area(value, unit, "sqft")
        if sqft is not None:
            candidates.setdefault("area_value_sqft", []).append(sqft)
            candidate_priorities.setdefault("area_value_sqft", []).append(
                (sqft, priority if candidate_priority is None
                 else candidate_priority))
        put("area_value", value, conf, orig, priority, source_kind,
            candidate_priority=candidate_priority)
        put("area_unit", unit, conf, orig, priority, source_kind,
            candidate_priority=candidate_priority)

    # --- structured-data images first, then DOM images ---
    found_by_source = {"json-ld": _walk(sd["jsonld"]),
                       "embedded-json": _walk(sd["embedded"]),
                       "microdata": _walk(sd["microdata"])}
    found = _walk({"jsonld": sd["jsonld"], "embedded": sd["embedded"],
                   "microdata": sd["microdata"]})
    structured_images = [(u, 0) for u in sd["og_images"]]
    for key in ("image", "images", "photo", "photos", "gallery", "media",
                "thumbnailurl", "contenturl", "imageurl", "mainimage", "coverimage",
                "galleryimages", "imageurls", "propertyimages"):
        for v in found.get(key, []):
            vals = v if isinstance(v, list) else [v]
            for item in vals:
                hint = 0
                if isinstance(item, dict):
                    hint = _to_int(item.get("width")) or 0
                    item = item.get("url") or item.get("contentUrl") or item.get("contenturl") or ""
                if isinstance(item, str) and item and not re.search(
                        r"\.(html?|php|aspx?|jsp)$", urlparse(item).path, re.I):
                    structured_images.append((item, int(hint) if hint else 0))
    base_url = url or sd.get("base_href") or ""
    if not base_url:
        for _cand in (sd.get("canonical_url"), sd.get("og_url")):
            if _cand and _cand.startswith(("http://", "https://")):
                base_url = _cand
                break
    dom_images, relative_skipped = _images(soup, base_url, limit=60)
    resolved_structured = []
    for u, h in structured_images:
        if not isinstance(u, str) or not u.strip() \
                or u.strip().startswith(("data:", "javascript:", "blob:", "cid:")):
            continue
        if not base_url and not u.startswith(("http://", "https://", "//")):
            relative_skipped += 1
            continue
        resolved_structured.append((urljoin(base_url or "", u.strip()).split("#")[0], h))
    images = _dedupe_image_variants(
        resolved_structured + [(u, 0) for u in dom_images], limit=60)
    map_url, map_coords, floor_plan_images = _map_and_floorplan(soup, base_url)

    # --- visible listing header (highest priority) ---
    # The price/spec chips a visitor sees under the title ("PKR 2.75
    # Crore · 6 Beds · 5 Baths · 5 Marla") are this listing's facts.
    # They outrank labelled details rows (90), adapter rows (95) and
    # structured data (86 and below, which may describe a similar
    # listing), and lower sources disagreeing with them do not create
    # conflicts (see _conflict_candidates). Only standalone price/chip
    # shapes in the header region qualify — a labelled "Price:" row in
    # the details table stays a details row, so a genuine labelled-vs-
    # structured disagreement still surfaces as a conflict.
    _all_els = soup.find_all(True)
    _el_index = {id(el): i for i, el in enumerate(_all_els)}
    _cutoff = len(_all_els)
    for _el in _all_els:
        if _el.name in ("h2", "h3") and re.match(
                r"(?i)\s*(description|overview|about|details|features|amenities|"
                r"facilities|location|map|agent|contact|mortgage|calculator|"
                r"home\s+loan|loan|similar|recommended)\b",
                _el.get_text(" ", strip=True)):
            _cutoff = _el_index[id(_el)]
            break
    _scope_ids = set()
    _h1 = soup.find("h1")
    if _h1 is not None:
        _node, _scope_root = _h1.parent, None
        while _node is not None and getattr(_node, "name", None) not in (
                None, "[document]", "html", "body"):
            if len(_node.get_text(" ", strip=True)) > 3000:
                break
            _scope_root = _node
            _node = _node.parent
        if _scope_root is not None:
            _scope_ids = {id(e) for e in _scope_root.find_all(True)}
            _scope_ids.add(id(_scope_root))
    _HEADER_PRIO = 98
    _main_id = _listing_id_from_url(url or "") or _listing_id_from_url(
        sd.get("canonical_url") or sd.get("og_url") or "")
    for _el in _all_els:
        if _el.name in ("script", "style", "noscript", "svg", "nav", "footer",
                        "table", "form", "select", "input", "button", "a"):
            continue
        if _el.find_parent(["nav", "footer", "form", "table", "dl"]):
            continue  # details-table rows are labelled rows, not header chips
        if _el.get("itemprop"):
            continue  # microdata is structured data, handled as such
        if len(_el.find_all(True, limit=26)) > 25:
            continue  # container, not a chip/price element; descendants
            # are scanned individually (bounds cost on huge saved pages)
        _txt = re.sub(r"\s+", " ", _el.get_text(" ", strip=True)).strip()
        if not _txt or len(_txt) > 90:
            continue
        _in_scope = id(_el) in _scope_ids
        _before = _el_index[id(_el)] < _cutoff
        _ident = _ident_text(_el)
        _ctx = _ident
        _anc = _el.parent
        for _ in range(4):
            if _anc is None or getattr(_anc, "name", None) in (None, "[document]"):
                break
            _ctx += " " + _ident_text(_anc)
            _anc = _anc.parent
        if re.search(r"\b(mortgage|calculator|loan|emi|instalment|"
                     r"installment|financing|agent|seller|similar|related|"
                     r"recommended|sponsored)\b", _ctx):
            continue
        # A price chip inside a card linking to a different listing is
        # that listing's price, never this one's (pruning normally
        # removes the card; this is the backstop).
        _anchor = _el.find_parent("a", href=True)
        if _main_id and _anchor is not None:
            _anchor_id = _listing_id_from_url(_anchor.get("href") or "")
            if _anchor_id and _anchor_id != _main_id:
                continue
        _low = _txt.lower()
        # Price: standalone amount, amount-led price block, price-class
        # element, or a labelled price inside the header container.
        _standalone_price = bool(re.fullmatch(
            r"(?:pkr|rs\.?|₨)?\s*[\d,]+(?:\.\d+)?\s*"
            r"(?:crore|lakh|lac|cr)?(?:\s*/\s*(?:month|year))?", _low)) and bool(
            re.search(r"pkr|rs\.?|crore|lakh|lac|\bcr\b", _low))
        _price_like = _standalone_price or (
            _el.name != "p" and len(_txt) <= 70 and bool(re.match(
                r"(?i)(pkr|rs\.?)\s*[\d,]", _txt))) or (
            "price" in _ident.split() and len(_txt) <= 70 and bool(
                re.search(r"(?i)pkr|rs\.?|crore|lakh", _txt))) or (
            _in_scope and bool(re.match(r"(?i)(price|demand|rent)\s*[:\-]", _txt)))
        # Standalone amounts anywhere on the page are not the header:
        # loan widgets and similar cards below the details carry their
        # own standalone prices. Only the header region qualifies.
        _parent_txt = ""
        if _el.parent is not None and hasattr(_el.parent, "get_text"):
            _parent_txt = re.sub(
                r"\s+", " ", _el.parent.get_text(" ", strip=True)).lower()
        if _price_like and (_in_scope or _before) \
                and not re.search(r"maintenance|service charge|booking|"
                                  r"down payment|instalment|installment|"
                                  r"monthly payment|home loan|loan amount|"
                                  r"mortgage|\bemi\b",
                                  _low) \
                and not (len(_parent_txt) <= 120 and re.search(
                    r"down payment|monthly payment|home loan|loan amount|"
                    r"mortgage|instalment|installment|\bemi\b",
                    _parent_txt)):
            _pr = rule_parser.parse_price(_txt)
            if _pr and _pr.get("amount"):
                if _pr.get("per_unit") and _pr["amount"] < 1000000 \
                        and not re.search(r"crore|lakh", _low):
                    put("price_per_unit", _pr["per_unit"], 0.9, _txt,
                        _HEADER_PRIO)
                else:
                    put("price_amount", _pr["amount"], 0.97, _txt, _HEADER_PRIO)
                    if _pr.get("currency"):
                        put("price_currency", _pr["currency"], 0.97, _txt,
                            _HEADER_PRIO)
                    if _pr.get("period"):
                        put("price_period", _pr["period"], 0.95, _txt,
                            _HEADER_PRIO)
                    if _pr.get("per_unit"):
                        put("price_per_unit", _pr["per_unit"], 0.9, _txt,
                            _HEADER_PRIO)
                    if _range_warning(_pr):
                        warnings.append(_range_warning(_pr))
        if not (_in_scope or _before):
            continue
        # Beds / baths chips: "6 Beds", "Beds: 6", a combined chip row,
        # an aria-labelled chip, an icon-class chip, or the title itself.
        _aria = (_el.get("aria-label") or "").strip().lower()
        # A combined chip row is ONLY chips ("6 Beds 5 Baths 5 Marla"),
        # never a container that happens to mention beds and baths.
        _combined_chip = bool(re.fullmatch(
            r"(?:\d+(?:\+\d+)?\s*(?:beds?|bedrooms?|baths?|bathrooms?|"
            r"marlas?|kanals?|sq\.?\s*(?:ft|feet|yd|yards?))[\s·|,/]*)+",
            _low))
        for _pat, _name in ((r"beds?|bedrooms?", "bedrooms"),
                            (r"baths?|bathrooms?", "bathrooms")):
            _n = None
            _m = re.fullmatch(r"(\d+(?:\+\d+)?)\s*(?:" + _pat + r")", _low) \
                or re.fullmatch(
                    r"(?:" + _pat + r")\s*[:\-]?\s*(\d+(?:\+\d+)?)", _low)
            if _m:
                _n = sum(int(x) for x in _m.group(1).split("+"))
            elif _el.name == "h1" or _combined_chip:
                _m = re.search(r"\b(\d+(?:\+\d+)?)\s*(?:" + _pat + r")\b", _low)
                if _m:
                    _n = sum(int(x) for x in _m.group(1).split("+"))
            elif re.fullmatch(_pat, _aria) and re.fullmatch(r"\d+", _txt):
                _n = int(_txt)
            elif re.fullmatch(r"\d+", _txt) and re.search(
                    r"\b" + _pat.split("|")[0].rstrip("s?") + r"\b", _ident):
                _n = int(_txt)
            if _n is not None and 0 < _n <= rule_parser.ROOM_RANGES[_name]:
                # Title-derived specs rank below structured/details
                # representations and never create a conflict against
                # them; the chips themselves are the header.
                put(_name, _n, 0.97, _txt,
                    85 if _el.name == "h1" else _HEADER_PRIO,
                    candidate_priority=70 if _el.name == "h1" else None)
        # Area chip: "5 Marla" alone, in a combined chip row, aria-
        # labelled, labelled inside the header container, or in the
        # title. Covered area is a different field and never this chip.
        if "covered" not in _low:
            _area_chip = bool(re.fullmatch(
                r"[\d,]+(?:\.\d+)?\s*(?:marlas?|kanals?|sq\.?\s*(?:ft|feet|yd|yards?)|"
                r"square\s+(?:feet|yards?|meters?|metres?)|acres?)", _low))
            if _area_chip or _combined_chip or _el.name == "h1" \
                    or _aria == "area" \
                    or (_in_scope and re.match(r"(?i)area\s*[:\-]", _txt)):
                _a = rule_parser.parse_area(_txt)
                if _a:
                    put_area(_a["value"], _a["unit"], 0.97, _txt,
                             85 if _el.name == "h1" else _HEADER_PRIO,
                             candidate_priority=70 if _el.name == "h1" else None)
    # Structured photos belonging to a node that disagrees with the
    # header are a similar listing's photos — drop them unless the
    # same photo is also in this listing's own gallery / og:image.
    _bad_structured_imgs = _mismatched_structured_image_urls(sd, fields, priorities)
    if _bad_structured_imgs:
        _keep_urls = set(dom_images) | set(sd.get("og_images") or [])
        _bad_resolved = {urljoin(base_url or "", u).split("#")[0]
                         for u in _bad_structured_imgs}
        _bad_keys = {_image_variant_key(u) for u in _bad_resolved}
        _keep_keys = {_image_variant_key(u) for u in _keep_urls}
        images = [u for u in images
                  if _image_variant_key(u) not in _bad_keys
                  or _image_variant_key(u) in _keep_keys]
        floor_plan_images = [u for u in floor_plan_images
                             if _image_variant_key(u) not in _bad_keys]

    # --- labelled spec rows (strongest source) ---
    extra_specs, branding_extra = [], {"company_names": [], "agent_names": []}
    _dom_area = {"unit": None, "number": None, "orig": ""}

    def handle_label(label, val, orig):
        label_l = re.sub(r"\s+", " ", label.strip().lower())
        val = val.strip()
        if not val or len(val) > 300:
            return
        if label_l in ("area unit", "unit"):
            unit = _unit_of(val)
            if unit:
                _dom_area["unit"] = unit
            return
        if label_l in ("listing id", "ad id", "property id", "reference", "ref", "id"):
            put("listing_id", val, 0.9, orig, 90)
            return
        if label_l in ("seller", "contact person"):
            put("agent_name", val, 0.85, orig, 88)
            if val not in branding_extra["agent_names"]:
                branding_extra["agent_names"].append(val)
            return
        if label_l in ("phone", "call", "whatsapp", "mobile", "contact"):
            phones = rule_parser.detect_branding(val)["phones"]
            if phones:
                put("agent_phone", phones[0], 0.9, orig, 90)
            return
        for pat, name in _LABEL_FIELDS:
            if re.fullmatch(pat, label_l):
                # Room semantics first ("Ground + 1" floors = 2, "G+2" = 3);
                # a bare first-number read gets these wrong.
                rooms = rule_parser.parse_rooms(f"{label}: {val}")
                if name in rooms:
                    v, _o = rooms[name]
                    put(name, v, 0.9, orig, 90)
                    return
                n = _to_int(normalize_digits(val))
                if n is not None and 0 < n <= rule_parser.ROOM_RANGES[name]:
                    put(name, n if name == "floors" and n != int(n) else int(n), 0.9, orig, 90)
                return
        if label_l in ("area", "plot area", "covered area", "total area", "land area"):
            covered = label_l == "covered area"
            if re.fullmatch(r"[\d,]+(?:\.\d+)?", val):
                if covered:
                    _dom_area["covered_number"] = val; _dom_area["covered_orig"] = orig
                else:
                    _dom_area["number"] = val; _dom_area["orig"] = orig
                return
            a = rule_parser.parse_area(val) or rule_parser.parse_area("plot " + val)
            if a:
                put_area(a["value"], a["unit"], 0.9, orig, 90, covered=covered)
            return
        if label_l in ("price", "demand", "rent", "asking price"):
            pr = rule_parser.parse_price(f"Price: {val}")
            if pr:
                put("price_amount", pr["amount"], 0.9, orig, 90)
                if pr.get("currency"):
                    put("price_currency", pr["currency"], 0.9, orig, 90)
                if pr.get("period"):
                    put("price_period", pr["period"], 0.9, orig, 90)
                if pr.get("per_unit"):
                    put("price_per_unit", pr["per_unit"], 0.85, orig, 90)
                if _range_warning(pr):
                    warnings.append(_range_warning(pr))
            return
        if label_l in ("type", "property type", "category"):
            cat = _category_of(val)
            if cat:
                put("category", cat, 0.9, orig, 90)
            return
        if label_l in ("purpose", "for"):
            pur = _purpose_of(val)
            if pur:
                put("purpose", pur, 0.9, orig, 90)
            return
        if label_l in ("location", "located in"):
            parts = [x.strip() for x in val.split(",") if x.strip()]
            if parts:
                put("area_name", ", ".join(parts[:-1]) if len(parts) > 1 else parts[0], 0.85, orig, 90)
            if len(parts) > 1:
                put("city", parts[-1], 0.85, orig, 90)
            return
        if label_l == "city":
            put("city", val, 0.9, orig, 90); return
        if label_l == "address":
            put("address", val, 0.9, orig, 90); return
        if label_l in ("agency", "agent", "dealer", "listed by"):
            key = "company_names" if label_l in ("agency", "dealer") else "agent_names"
            if val not in branding_extra[key]:
                branding_extra[key].append(val)
            put("agency_name" if key == "company_names" else "agent_name", val, 0.85, orig, 88)
            return
        if label_l in ("status", "construction status"):
            put("construction_status",
                re.sub(r"\s+", "_", val.lower()), 0.85, orig, 90); return
        if label_l in ("built", "construction year", "year built"):
            n = _to_int(val)
            if n and 1800 <= n <= 2100:
                put("construction_year", int(n), 0.85, orig, 90)
            return
        if label_l in ("finish", "finishing"):
            put("finish", val, 0.85, orig, 90); return
        if label_l in ("added", "posted", "updated"):
            return
        if len(label_l.split()) <= 3 and not rule_parser.detect_branding(val)["phones"]:
            item = {"label": label.strip().title(), "value": val}
            if item not in extra_specs and len(extra_specs) < 30:
                extra_specs.append(item)

    for el in soup.find_all(["li", "tr", "div", "p"]):
        txt = el.get_text(" ", strip=True)
        if len(txt) > 200:
            continue
        m = re.match(r"([A-Za-z][A-Za-z /]{1,30}?)\s*[:\-]\s*(.+)", txt)
        if m:
            handle_label(m.group(1), m.group(2), txt)
    for dt in soup.find_all("dt"):
        dd = dt.find_next_sibling("dd")
        if dd:
            handle_label(dt.get_text(" ", strip=True), dd.get_text(" ", strip=True),
                         dt.get_text(" ", strip=True) + ": " + dd.get_text(" ", strip=True))
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if len(cells) >= 2:
            handle_label(cells[0].get_text(" ", strip=True), cells[1].get_text(" ", strip=True),
                         tr.get_text(" ", strip=True))
    for el in soup.find_all(attrs={"aria-label": True}):
        aria = el["aria-label"].strip()
        m = re.match(r"([A-Za-z][A-Za-z /]{1,30}?)\s*[:\-]\s*(.+)", aria)
        if m:
            handle_label(m.group(1), m.group(2), aria)
        else:
            handle_label(aria, el.get_text(" ", strip=True), aria)

    # Two-cell spec rows without colons ("<div>Bedrooms</div><div>3</div>",
    # the common grid layout on modern listing sites). Stat chips often
    # reverse the order (value over label: "<span>4</span> Bedrooms").
    for el in soup.find_all(["div", "li", "section"]):
        kids = [c for c in el.find_all(recursive=False) if c.get_text(" ", strip=True)]
        if len(kids) == 2:
            lab = kids[0].get_text(" ", strip=True)
            val = kids[1].get_text(" ", strip=True)
            if re.fullmatch(r"[A-Za-z][A-Za-z /]{1,28}", lab) and len(val) <= 80:
                handle_label(lab, val, lab + ": " + val)
            elif re.fullmatch(r"[A-Za-z][A-Za-z /]{1,28}", val) and len(lab) <= 80:
                handle_label(val, lab, val + ": " + lab)
    # Value-first single-cell chips ("<li>4 Bedrooms</li>").
    for el in soup.find_all(["li", "div", "span"]):
        txt = el.get_text(" ", strip=True)
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s+(Bedrooms?|Beds?|Bathrooms?|Baths?|Kitchens?|Floors?|Storeys?|Parking|Lounges?|Drawing Rooms?|Servant Rooms?)", txt, re.I)
        if m:
            handle_label(m.group(2), m.group(1), txt)
    # Icon/class spec chips ("<li class=bed>4</li>") with no visible label.
    _CLASS_SPECS = [(r"bed", "bedrooms"), (r"bath", "bathrooms"), (r"kitchen", "kitchens"),
                    (r"parking|garage", "parking"), (r"floor|storey", "floors")]
    for el in soup.find_all(attrs={"class": True}):
        cls = " ".join(el.get("class") or []).lower()
        txt = el.get_text(" ", strip=True)
        if len(txt) > 30:
            continue
        for pat, name in _CLASS_SPECS:
            if re.search(pat, cls):
                n = _to_int(normalize_digits(txt))
                if n is not None and 0 < n <= rule_parser.ROOM_RANGES[name]:
                    put(name, n if name == "floors" and n != int(n) else int(n), 0.8, txt, 84)
                break
        if re.search(r"area|size", cls):
            a = rule_parser.parse_area(txt)
            if a:
                put_area(a["value"], a["unit"], 0.8, txt, 84)
    if _dom_area["number"] and _dom_area["unit"]:
        v = _to_int(_dom_area["number"])
        if v:
            put_area(v, _dom_area["unit"], 0.9, _dom_area["orig"], 90)
    if _dom_area.get("covered_number"):
        v = _to_int(_dom_area["covered_number"])
        if v and _dom_area["unit"]:
            put_area(v, _dom_area["unit"], 0.9, _dom_area["covered_orig"], 90,
                     covered=True)
        elif v:
            extra_specs.append({"label": "Covered Area",
                                "value": f"{_dom_area['covered_number']} (unit not stated)"})
    # Breadcrumb trail (Home > Lahore > DHA Phase 6 > Houses for Sale).
    for nav in soup.find_all(["nav", "ol", "ul"]):
        label = (nav.get("aria-label") or "") + " " + " ".join(nav.get("class") or [])
        if "breadcrumb" not in label.lower():
            continue
        crumbs = [c.get_text(" ", strip=True) for c in nav.find_all(["li", "a", "span"])
                  if c.get_text(" ", strip=True)]
        crumbs = list(dict.fromkeys(crumbs))
        city_at = None
        for i, crumb in enumerate(crumbs):
            if any(crumb.lower() == c.lower() for c in rule_parser.CITIES):
                city_at = i
                put("city", crumb, 0.8, " > ".join(crumbs), 80)
            cat = _category_of(crumb)
            if cat and re.search(r"(?i)\b(houses?|apartments?|flats?|plots?|villas?|shops?|offices?)\b", crumb):
                put("category", cat, 0.7, crumb, 72)
        if city_at is not None and city_at + 1 < len(crumbs):
            nxt = crumbs[city_at + 1]
            if not _category_of(nxt) and nxt.lower() not in ("home", "pakistan"):
                put("area_name", nxt, 0.75, " > ".join(crumbs), 78)
        break
    # Direct microdata (backup when extruct misses it).
    for el in soup.find_all(attrs={"itemprop": True}):
        prop = (el.get("itemprop") or "").lower()
        content = el.get("content") or el.get_text(" ", strip=True)
        if not content:
            continue
        if prop == "price":
            pr = rule_parser.parse_price(str(content))
            amount = pr["amount"] if pr else _to_int(content)
            if amount:
                put("price_amount", int(amount), 0.85, str(content), 82, "microdata")
                if _range_warning(pr):
                    warnings.append(_range_warning(pr))
        elif prop == "pricecurrency":
            put("price_currency", str(content).upper(), 0.85, str(content), 82, "microdata")
        elif prop == "name" and len(str(content)) > 8:
            put("title", str(content), 0.7, str(content), 64, "microdata")
        elif prop == "description" and len(str(content)) > 20:
            put("description_original", str(content)[:8000], 0.75, "", 68, "microdata")
        elif prop == "telephone":
            phones = rule_parser.detect_branding(str(content))["phones"]
            if phones:
                put("agent_phone", phones[0], 0.85, str(content), 82, "microdata")
    # Agent/seller card + call/WhatsApp links (facts for the review screen;
    # the brochure itself prints the user's own company profile).
    tel_phones = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        m = re.match(r"(?:tel:|https?://wa\.me/|https?://api\.whatsapp\.com/send\?phone=)(.+)", href, re.I)
        if m:
            digits = re.sub(r"\D", "", m.group(1))
            cand = rule_parser.normalize_phone(digits)
            phones = [cand] if cand.startswith("0") and 10 <= len(cand) <= 12 \
                else rule_parser.detect_branding(digits)["phones"]
            tel_phones += [p for p in phones if p not in tel_phones]
    if tel_phones:
        put("agent_phone", tel_phones[0], 0.85, tel_phones[0], 86)
    for el in soup.find_all(attrs={"class": re.compile(r"agent|seller|broker", re.I)}):
        name_el = el.find(attrs={"class": re.compile(r"(agent|seller)[-_ ]?name|^name$", re.I)})
        agency_el = el.find(attrs={"class": re.compile(r"agency|company|organisation|organization", re.I)})
        if name_el and name_el.get_text(" ", strip=True):
            nm = name_el.get_text(" ", strip=True)[:80]
            put("agent_name", nm, 0.8, nm, 84)
            if nm not in branding_extra["agent_names"]:
                branding_extra["agent_names"].append(nm)
        if agency_el and agency_el.get_text(" ", strip=True):
            ag = agency_el.get_text(" ", strip=True)[:120]
            put("agency_name", ag, 0.8, ag, 84)
            if ag not in branding_extra["company_names"]:
                branding_extra["company_names"].append(ag)

    # --- structured data mapping (beds/baths/kitchens/floors/parking/
    #     currency/address/floorSize/type/geo — previously thrown away) ---
    structured_features = []

    def add_feature(raw):
        name = rule_parser.canonical_feature(raw)
        if name and len(name) <= 80 and not rule_parser.detect_branding(name)["phones"] \
                and name not in structured_features and len(structured_features) < 40:
            structured_features.append(name)

    def structured_from(found_s, kind, prio):
        def first(key):
            vals = found_s.get(key) or []
            return vals[0] if vals else None

        for keys, name in [(("numberofbedrooms", "bedrooms", "beds", "bedroomcount"), "bedrooms"),
                           (("numberofbathrooms", "bathrooms", "baths", "bathroomcount"), "bathrooms"),
                           (("kitchens",), "kitchens"),
                           (("numberoffloors", "floors", "storeys"), "floors"),
                           (("parking", "parkings", "parkingspaces", "carparking", "garages"), "parking"),
                           (("lounges",), "lounges"), (("drawingrooms",), "drawing_rooms"),
                           (("servantrooms",), "servant_rooms")]:
            for key in keys:
                for v in found_s.get(key, []):
                    if isinstance(v, dict):
                        v = v.get("value")
                    n = _to_int(v) if v is not None else None
                    if n is not None and 0 < n <= rule_parser.ROOM_RANGES[name]:
                        put(name, n if name == "floors" and n != int(n) else int(n),
                            0.88, str(v), prio, kind)
        for v in found_s.get("price", []):
            if isinstance(v, dict):  # price {amount, currency, period, perUnit}
                amount = _to_int(_node_get(v, "amount", "value", "price"))
                if amount:
                    put("price_amount", int(amount), 0.9, str(v)[:120], prio, kind)
                cur = _node_get(v, "currency", "priceCurrency")
                if isinstance(cur, str) and re.fullmatch(r"[A-Za-z]{3}", cur.strip()):
                    put("price_currency", cur.strip().upper(), 0.9, cur, prio, kind)
                per = _node_get(v, "period", "pricePeriod")
                if isinstance(per, str) and per.lower() in ("month", "monthly", "year", "yearly"):
                    put("price_period", "month" if "month" in per.lower() else "year", 0.88, per, prio, kind)
                pu = _unit_of(_node_get(v, "perUnit", "per_unit", "pricePerUnit"))
                if pu:
                    put("price_per_unit", pu, 0.85, str(v)[:120], prio, kind)
                continue
            if isinstance(v, list):
                continue
            pr = rule_parser.parse_price(str(v))
            amount = pr["amount"] if pr else _to_int(v)
            if amount:
                put("price_amount", int(amount), 0.9, str(v), prio, kind)
                if pr and pr.get("currency"):
                    put("price_currency", pr["currency"], 0.9, str(v), prio, kind)
                if pr and pr.get("per_unit"):
                    put("price_per_unit", pr["per_unit"], 0.85, str(v), prio, kind)
                if _range_warning(pr):
                    warnings.append(_range_warning(pr))
        for key in ("pricecurrency", "currency"):
            for v in found_s.get(key, []):
                if isinstance(v, str) and re.fullmatch(r"[A-Za-z]{3}", v.strip()):
                    put("price_currency", v.strip().upper(), 0.9, v, prio, kind)
        for v in found_s.get("address", []):
            if isinstance(v, dict):
                street = _node_get(v, "streetAddress")
                locality = _node_get(v, "addressLocality")
                region = _node_get(v, "addressRegion")
                country = _node_get(v, "addressCountry")
                if isinstance(country, dict):
                    country = country.get("name")
                addr = ", ".join(str(x) for x in [street, locality, region] if x)
                if addr:
                    put("address", addr, 0.88, addr, prio, kind)
                # addressLocality is the locality, not always the city:
                # Zameen gives "Education Town" there with Lahore as the
                # region. Reading it as city made a false city conflict
                # (Education Town vs Lahore). A known city stays city;
                # anything else is the area name.
                _known_cities = {c.lower() for c in rule_parser.CITIES}
                _region_is_city = bool(region) and \
                    str(region).strip().lower() in _known_cities and \
                    str(region).strip().lower() != \
                    str(locality or "").strip().lower()
                if locality:
                    if _region_is_city and \
                            str(locality).strip().lower() not in _known_cities:
                        put("area_name", str(locality), 0.85,
                            str(locality), prio, kind)
                    else:
                        put("city", str(locality), 0.88, str(locality), prio, kind)
                if _region_is_city:
                    put("city", str(region), 0.88, str(region), prio, kind)
                if country:
                    put("country", str(country), 0.88, str(country), prio, kind)
            elif isinstance(v, str) and len(v) > 3:
                put("address", v, 0.8, v, prio - 5, kind)
        if first("streetaddress"):
            put("address", str(first("streetaddress")), 0.85, str(first("streetaddress")), prio - 3, kind)
        if first("addresslocality"):
            _loc = str(first("addresslocality"))
            _reg = str(first("addressregion") or "")
            _known = {c.lower() for c in rule_parser.CITIES}
            if _reg.strip().lower() in _known \
                    and _reg.strip().lower() != _loc.strip().lower() \
                    and _loc.strip().lower() not in _known:
                put("area_name", _loc, 0.85, _loc, prio, kind)
            else:
                put("city", _loc, 0.88, _loc, prio, kind)
        if first("addressregion"):
            _reg = str(first("addressregion"))
            if _reg.strip().lower() in {c.lower() for c in rule_parser.CITIES}:
                put("city", _reg, 0.88, _reg, prio, kind)
        if first("city") and isinstance(first("city"), str):
            put("city", str(first("city")), 0.85, str(first("city")), prio - 3, kind)
        if first("locality") and isinstance(first("locality"), str):
            put("area_name", str(first("locality")), 0.8, str(first("locality")), prio - 5, kind)
        for v in found_s.get("geo", []):
            if isinstance(v, dict):
                # 0,0 / out-of-range structured geo is a placeholder, not
                # a location: validated as a pair, never stored raw.
                got = _valid_coords(_node_get(v, "latitude"),
                                    _node_get(v, "longitude"))
                if got:
                    put("latitude", got[0], 0.9, str(got[0]), prio, kind)
                    put("longitude", got[1], 0.9, str(got[1]), prio, kind)
        got = _valid_coords(first("latitude"), first("longitude"))
        if got:
            put("latitude", got[0], 0.9, str(got[0]), prio, kind)
            put("longitude", got[1], 0.9, str(got[1]), prio, kind)
        # Covered (built) area is tracked separately from plot/total area;
        # bare numbers with no stated unit surface as extra specs, never
        # guessed into a unit.
        for key, covered in (("floorsize", False), ("area", False),
                             ("areasize", False), ("size", False),
                             ("plotarea", False), ("landarea", False),
                             ("totalarea", False), ("coveredarea", True)):
            for v in found_s.get(key, []):
                if isinstance(v, dict):
                    value = _node_get(v, "value", "amount")
                    unit = _unit_of(_node_get(v, "unitText", "unitCode", "unit"))
                    n = _to_int(value) if value is not None else None
                    if n and unit:
                        put_area(n, unit, 0.88, f"{value} {unit}", prio, kind,
                                 covered=covered)
                    elif n:
                        extra_specs.append({
                            "label": "Covered Area" if covered else "Area",
                            "value": f"{value} (unit not stated)"})
                elif isinstance(v, (int, float)):
                    if v:
                        # Sibling "areaUnit" at the same node level pairs
                        # with a bare areaSize/size number.
                        sib_unit = None
                        for uv in found_s.get("areaunit", []) + found_s.get("unit", []):
                            sib_unit = _unit_of(uv)
                            if sib_unit:
                                break
                        if sib_unit and not covered:
                            put_area(v, sib_unit, 0.85, f"{v:g} {sib_unit}",
                                     prio - 3, kind)
                        else:
                            extra_specs.append({
                                "label": "Covered Area" if covered else "Area",
                                "value": f"{v:g} (unit not stated)"})
                elif isinstance(v, str):
                    a = rule_parser.parse_area(v)
                    if a:
                        put_area(a["value"], a["unit"], 0.85, v, prio - 3, kind,
                                 covered=covered)
                    elif not covered and len(v) > 2 and not re.fullmatch(r"[\d,. ]+", v):
                        # "area": "DHA Phase 6" is a locality, not a measurement.
                        put("area_name", v, 0.7, v, prio - 12, kind)
        for key in ("@type", "type", "category", "propertytype"):
            for v in found_s.get(key, []):
                if isinstance(v, str):
                    cat = _category_of(v)
                    if cat:
                        put("category", cat, 0.75, v, prio - 20, kind)
        for key in ("businessfunction", "offertype", "purpose", "listingtype", "transactiontype"):
            for v in found_s.get(key, []):
                if isinstance(v, str):
                    pur = _purpose_of(v)
                    if pur:
                        put("purpose", pur, 0.85, v, prio - 5, kind)
        for key in ("yearbuilt", "constructionyear"):
            for v in found_s.get(key, []):
                n = _to_int(v)
                if n and 1800 <= n <= 2100:
                    put("construction_year", int(n), 0.85, str(v), prio - 3, kind)
        for key in ("listingid", "propertyid", "adid", "reference", "sku", "productid"):
            for v in found_s.get(key, []):
                if isinstance(v, (str, int)) and str(v).strip():
                    put("listing_id", str(v).strip(), 0.88, str(v), prio, kind)
        # Agent / seller / agency objects and bare contact values.
        for key in ("agent", "seller", "broker", "listedby"):
            for v in found_s.get(key, []):
                if isinstance(v, dict):
                    nm = _node_get(v, "name")
                    tel = _node_get(v, "telephone", "phone", "whatsapp", "mobile")
                    org = _node_get(v, "agency", "agencyName", "company", "organization", "organisation")
                    if isinstance(org, dict):
                        org = _node_get(org, "name")
                    if nm:
                        is_org = str(_node_get(v, "@type") or "").lower() in ("organization", "realestateagent")
                        if is_org:
                            put("agency_name", str(nm), 0.85, str(nm), prio - 2, kind)
                        else:
                            put("agent_name", str(nm), 0.85, str(nm), prio - 2, kind)
                    if org:
                        put("agency_name", str(org), 0.85, str(org), prio - 2, kind)
                    if tel:
                        phones = rule_parser.detect_branding(str(tel))["phones"]
                        if phones:
                            put("agent_phone", phones[0], 0.88, str(tel), prio - 2, kind)
                elif isinstance(v, str) and v.strip():
                    put("agent_name", v.strip(), 0.75, v, prio - 8, kind)
        for key in ("agency", "agencyname", "company"):
            for v in found_s.get(key, []):
                if isinstance(v, str) and v.strip():
                    put("agency_name", v.strip(), 0.8, v, prio - 5, kind)
        for key in ("telephone", "phone", "whatsapp"):
            for v in found_s.get(key, []):
                if isinstance(v, str):
                    phones = rule_parser.detect_branding(v)["phones"]
                    if phones:
                        put("agent_phone", phones[0], 0.85, v, prio - 5, kind)
        for key in ("mapurl", "maplink", "googlemapsurl"):
            for v in found_s.get(key, []):
                if isinstance(v, str) and v.startswith(("http://", "https://")):
                    put("map_url", v, 0.85, v, prio - 2, kind)
                    coords = _coords_from_map_url(v)
                    if coords:
                        put("latitude", coords[0], 0.85, str(coords[0]), prio - 2, kind)
                        put("longitude", coords[1], 0.85, str(coords[1]), prio - 2, kind)
        # Feature/amenity arrays (strings or LocationFeatureSpecification).
        for key in ("features", "amenities", "amenityfeature", "facilities", "highlights"):
            for v in found_s.get(key, []):
                items = v if isinstance(v, list) else [v]
                for item in items:
                    if isinstance(item, dict):
                        if item.get("value") is False:
                            continue
                        item = _node_get(item, "name", "title", "value")
                    if isinstance(item, str) and item.strip():
                        add_feature(item)

    for kind, prio in (("json-ld", 86), ("embedded-json", 84), ("microdata", 82)):
        structured_from(found_by_source[kind], kind, prio)

    # Listing-node context: id / area-size+unit / location dicts that only
    # make sense inside the listing object itself.
    for kind, blob_s, prio in (("json-ld", sd["jsonld"], 87), ("embedded-json", sd["embedded"], 85)):
        for node in _find_listing_nodes(blob_s):
            lid = _node_get(node, "id", "listingId", "propertyId", "reference", "sku")
            if lid is not None and str(lid).strip():
                put("listing_id", str(lid).strip(), 0.85, str(lid), prio, kind)
            size = _node_get(node, "areaSize", "size", "totalArea")
            unit = _unit_of(_node_get(node, "areaUnit", "unit", "area_unit"))
            n = _to_int(size) if size is not None else None
            if n and unit:
                put_area(n, unit, 0.88, f"{size} {unit}", prio, kind)
            elif n:
                extra_specs.append({"label": "Area",
                                    "value": f"{size} (unit not stated)"})
            loc = _node_get(node, "location")
            if isinstance(loc, dict):
                if _node_get(loc, "address"):
                    put("address", str(_node_get(loc, "address")), 0.85, str(_node_get(loc, "address")), prio - 2, kind)
                if _node_get(loc, "area", "locality", "areaName"):
                    put("area_name", str(_node_get(loc, "area", "locality", "areaName")), 0.85,
                        str(_node_get(loc, "area", "locality", "areaName")), prio - 2, kind)
                if _node_get(loc, "city"):
                    put("city", str(_node_get(loc, "city")), 0.88, str(_node_get(loc, "city")), prio - 2, kind)
                got = _valid_coords(_node_get(loc, "latitude", "lat"),
                                    _node_get(loc, "longitude", "lng", "lon"))
                if got:
                    put("latitude", got[0], 0.9, str(got[0]), prio - 2, kind)
                    put("longitude", got[1], 0.9, str(got[1]), prio - 2, kind)
            year = _node_get(node, "constructionYear", "yearBuilt", "builtYear")
            n = _to_int(year) if year is not None else None
            if n and 1800 <= n <= 2100:
                put("construction_year", int(n), 0.85, str(year), prio - 2, kind)

    # --- title / description candidates ---
    og = sd["og"]
    if og.get("og:title"):
        put("title", og["og:title"].strip(), 0.85, og["og:title"], 72, "meta")
    if og.get("twitter:title"):
        put("title", og["twitter:title"].strip(), 0.8, og["twitter:title"], 68, "meta")
    h1 = soup.find("h1")
    if h1 and len(h1.get_text(strip=True)) > 8:
        put("title", h1.get_text(strip=True), 0.82, h1.get_text(strip=True), 70)
    if soup.title and soup.title.string and len(soup.title.string.strip()) > 8:
        raw_title = soup.title.string.strip()
        # Strip the site-name suffix ("… | Zameen.com", "… - OLX") — the
        # listing title is the fact; the suffix is the website's branding.
        site_label, _, _ = site_for_url(url or "")
        clean_title = re.sub(r"\s*[|\-–—]\s*[^|\-–—]{2,40}$", "", raw_title).strip() \
            if re.search(r"(?i)(zameen|graana|olx|ilaan|propertyonline)", raw_title) else raw_title
        put("title", clean_title or raw_title, 0.7, raw_title, 60, "meta")
    title_cands = []
    for kind, prio in (("json-ld", 69), ("embedded-json", 68)):
        for key in ("name", "title"):
            for v in found_by_source[kind].get(key, []):
                if isinstance(v, str) and len(v.strip()) > 8:
                    title_cands.append((len(v.strip()), prio, kind, v.strip()))
    if title_cands:
        _, prio, kind, best_title = max(title_cands)
        put("title", best_title, 0.75, best_title, prio, kind)
    desc_candidates = [og.get("og:description") or "", og.get("twitter:description") or ""]
    meta_desc = soup.find("meta", attrs={"name": "description"})
    if meta_desc:
        desc_candidates.append(meta_desc.get("content", ""))
    for v in found.get("description", []):
        if isinstance(v, str):
            desc_candidates.append(v)
    desc = max(desc_candidates, key=len) if desc_candidates else ""
    # Description section under its own heading beats stray paragraphs.
    for head in soup.find_all(["h2", "h3", "h4"]):
        if re.match(r"(?i)\s*(description|overview|about( this)?( property| listing)?|details)\s*:?\s*$",
                    head.get_text(" ", strip=True)):
            chunks = []
            for sib in head.find_next_siblings():
                if sib.name in ("h2", "h3", "h4"):
                    break
                if sib.name == "table":
                    continue  # a details table is specs, not prose
                sib_cls = " ".join(sib.get("class") or []).lower()
                if re.search(r"seller|agent|contact|price|spec|gallery|photo", sib_cls):
                    continue
                t = sib.get_text(" ", strip=True)
                # Spec-grid text ("Type House Price … Beds 6 …") under a
                # "Details" heading is not the description either.
                if len(re.findall(r"\b(type|price|beds?|baths?|area|purpose|"
                                  r"location|kitchens?|floors?)\b\s*[:\-]?\s*"
                                  r"(?=[\dA-Z])", t, re.I)) >= 4 \
                        and t.count(".") < 2:
                    continue
                if t and len(t) > 30:
                    chunks.append(t)
                if sum(len(c) for c in chunks) > 8000:
                    break
            joined = "\n\n".join(chunks).strip()
            # The heading section wins only when it is actually richer;
            # it must never replace a longer structured description.
            # A "Details" heading over a spec table yields nothing here,
            # so keep looking for the real Description heading after it.
            _explicit = bool(re.match(
                r"(?i)\s*(description|overview|about)\b",
                head.get_text(" ", strip=True)))
            if len(joined) > max(30 if _explicit else 80, len(desc)):
                desc = joined
                break

    # Description in a plain div: many listing pages put the prose in a
    # <div class="description"> or a bare leaf <div> with no <p> and no
    # heading, which the paragraph scan below would miss entirely. Only
    # verbatim page text is taken, and only when it is richer than what
    # structured/meta sources already gave. Chrome (nav/footer/agent/
    # similar-listings) and spec grids are excluded so a neighbouring
    # block can never be passed off as this listing's description.
    _bad_ident = re.compile(
        r"nav|footer|header|sidebar|similar|related|recommend|agent|seller|"
        r"contact|cookie|modal|popup|breadcrumb|gallery|photo|price|spec|"
        r"features?|amenit", re.I)
    def _ident_of(el):
        return " ".join([str(el.get("id") or "")] +
                        [str(c) for c in (el.get("class") or [])]).lower()
    def _in_chrome(el):
        node = el
        while node is not None and getattr(node, "name", None) not in (None, "[document]"):
            if node.name in ("nav", "footer", "header", "aside", "form"):
                return True
            if _bad_ident.search(_ident_of(node)):
                return True
            node = node.parent
        return False
    _labelled_divs, _plain_divs = [], []
    for el in soup.find_all(["div", "section", "article"]):
        ident = _ident_of(el)
        # A description-labelled element is exempt from the chrome check
        # on itself (its own class says what it is); ancestors still count.
        labelled = bool(re.search(
            r"description|overview|about[-_ ]?(this|the|property|listing)|"
            r"(listing|property)[-_ ]?desc", ident))
        if _in_chrome(el if not labelled else el.parent) if el.parent else False:
            continue
        if el.find(["h1", "table", "form", "nav", "select", "input"]):
            continue
        t = el.get_text(" ", strip=True)
        if not (80 < len(t) <= 8000):
            continue
        if len(re.findall(r"(bedrooms?|bathrooms?|price|area|type|purpose|"
                          r"beds?|baths?)\s*:", t, re.I)) >= 3:
            continue  # spec grid, not prose
        if labelled:
            _labelled_divs.append(re.sub(
                r"(?i)^\s*(description|overview|about( this)?( property| listing)?)\s*:?\s*",
                "", t).strip())
        elif el.name == "div" and not el.find(
                ["div", "p", "ul", "ol", "table", "section", "article"]):
            # Bare leaf div: require real prose (length + sentences) so
            # badges, addresses and card snippets never qualify.
            if len(t) >= 160 and t.count(".") >= 2:
                _plain_divs.append(t)
    _div_desc = ""
    if _labelled_divs:
        _div_desc = max(_labelled_divs, key=len)
    elif _plain_divs and len(desc) < 160:
        _div_desc = max(_plain_divs, key=len)
    if _div_desc and len(_div_desc) > max(80, len(desc)):
        desc = _div_desc

    # --- visible text + rule parser (weakest source) ---
    # Short paragraphs are real description text too ("Ideal location."
    # style listings): keep paragraphs over ~20 chars (outside nav/footer
    # chrome) and accumulate; the joined text must reach description
    # length before it can win.
    paras = []
    for p in soup.find_all("p"):
        if p.find_parent(["nav", "footer", "header", "aside"]):
            continue
        ptxt = p.get_text(" ", strip=True)
        if len(ptxt) > 20:
            paras.append(ptxt)
    text = _clean_text(soup)
    title_val = (fields.get("title") or {}).get("value", "")
    parsed = rule_parser.parse_text(
        (title_val or "") + "\n" + (desc or "") + "\n" + text[:20000], "text", url or adapter)
    for k, f in parsed["fields"].items():
        put(k, f["value"], f["confidence"], f.get("original_text", ""), 50, "text")
    for w in parsed.get("warnings") or []:
        if w not in warnings:
            warnings.append(w)
    for item in parsed.get("extra_specs") or []:
        if item not in extra_specs and len(extra_specs) < 30:
            extra_specs.append(item)
    # Verbatim feature lists from the page (headings / feature-class lists),
    # canonicalised where a known feature clearly matches.
    dom_features = []
    def add_dom_feature(raw):
        name = rule_parser.canonical_feature(raw)
        if name and 2 < len(name) <= 80 and not rule_parser.detect_branding(name)["phones"] \
                and name not in dom_features and len(dom_features) < 40:
            dom_features.append(name)
    for head in soup.find_all(["h2", "h3", "h4"]):
        if re.search(r"(?i)features|amenities|facilities|highlights|خصوصیات|سہولتیں",
                     head.get_text(" ", strip=True)):
            lst = head.find_next(["ul", "ol"])
            if lst:
                for li in lst.find_all("li"):
                    add_dom_feature(li.get_text(" ", strip=True))
    for lst in soup.find_all(["ul", "ol"], attrs={"class": re.compile(r"feature|amenit|facilit", re.I)}):
        for li in lst.find_all("li"):
            add_dom_feature(li.get_text(" ", strip=True))
    for name in structured_features:
        add_dom_feature(name)
    # Facts stated by the listing URL itself (id in the path, rent/sale and
    # property-type segments) — weakest structured evidence, fills gaps only.
    if url:
        path = urlparse(url).path
        m = re.search(r"(?:iid-|[-_/])(\d{5,})(?:\.html?)?(?:[/?#]|$)", path)
        if m:
            put("listing_id", m.group(1), 0.7, url, 45, "url")
        low_path = path.lower()
        if re.search(r"(^|[/\-_])rent([/\-_]|$)", low_path):
            put("purpose", "rent", 0.6, url, 40, "url")
        elif re.search(r"(^|[/\-_])(sale|buy)([/\-_]|$)", low_path):
            put("purpose", "sale", 0.6, url, 40, "url")
        for seg, cat in (("house", "house"), ("apartment", "apartment"), ("flat", "apartment"),
                         ("plot", "plot"), ("villa", "house"), ("penthouse", "penthouse"),
                         ("shop", "commercial"), ("office", "commercial")):
            if re.search(r"(^|[/\-_])" + seg + r"s?([/\-_]|$)", low_path):
                put("category", cat, 0.55, url, 38, "url")
                break

    if paras:
        joined_paras = ""
        for p in paras:
            joined_paras = (joined_paras + "\n\n" + p).strip()
            if len(joined_paras) >= 8000:
                break
        if len(joined_paras) > max(80, len(desc)):
            if desc and desc.strip() not in joined_paras:
                joined_paras = desc.strip() + "\n\n" + joined_paras
            desc = joined_paras
    if desc:
        put("description_original", desc[:8000], 0.8, "", 70)
        clean = rule_parser.strip_contact_lines(desc)
        if clean:
            put("description_clean", clean[:8000], 0.75, "", 70)
    # No silent invented currency/country defaults. The one marked
    # exception: a Crore/Lakh price on a Pakistan-context listing gets
    # PKR at low confidence with a check warning (friend prompt).
    if "price_amount" in fields and "price_currency" not in fields:
        _price_orig = str((fields.get("price_amount") or {}).get(
            "original_text") or "")
        _pk_context = adapter in ("zameen", "graana", "olx", "ilaan",
                                  "propertyonline") \
            or (fields.get("city") or {}).get("value") in rule_parser.CITIES \
            or (fields.get("area_unit") or {}).get("value") in ("marla", "kanal")
        if _pk_context and re.search(r"crore|lakh|lac|کروڑ|لاکھ",
                                     _price_orig + " " + text[:5000], re.I):
            put("price_currency", "PKR", 0.55, _price_orig, 60)
            warnings.append(
                "Currency was not stated with the Crore/Lakh price; PKR has "
                "been filled in as a check — please confirm it.")
        else:
            warnings.append("A price amount was found but no currency was stated; please add the currency.")
    if not images:
        if relative_skipped:
            warnings.append("Photos were found but need the original listing link to download; "
                            "add the source link or upload photos yourself.")
        else:
            warnings.append("No photos were found on the page. You can upload your own photos.")
    if len(text) < 200:
        warnings.append("Very little text was found; the page may need JavaScript or login. "
                        "Partial data is shown — please review and fill gaps manually.")
    branding = rule_parser.detect_branding(text)
    for key in ("company_names", "agent_names"):
        branding[key] = [n for n in branding[key]
                         if not rule_parser.is_junk_party_name(n)]
        for name in branding_extra[key]:
            if name not in branding[key] \
                    and not rule_parser.is_junk_party_name(name):
                branding[key].append(name)
    for p in tel_phones:
        if p not in branding["phones"]:
            branding["phones"].append(p)
    # Structured-data agent facts belong in previous_branding too, so the
    # branding-replacement flow can scrub them from the brochure.
    for fname, bkey in (("agent_name", "agent_names"), ("agency_name", "company_names")):
        v = (fields.get(fname) or {}).get("value")
        if v and v not in branding[bkey]:
            branding[bkey].append(v)
    v = (fields.get("agent_phone") or {}).get("value")
    if v and v not in branding["phones"]:
        branding["phones"].append(v)
    if "listing_id" not in fields:
        m = re.search(r"(?:listing\s*id|ad\s*id|reference(?:\s*(?:no|number|#))?|ref\s*#|حوالہ نمبر)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-]{2,30})",
                      text, re.I)
        if m:
            put("listing_id", m.group(1), 0.85, m.group(0), 82)
    if map_url:
        put("map_url", map_url, 0.85, map_url, 80)
    if map_coords:
        put("latitude", map_coords[0], 0.85, str(map_coords[0]), 80)
        put("longitude", map_coords[1], 0.85, str(map_coords[1]), 80)
    # Merge text-taxonomy features with verbatim page feature lists.
    all_feats = list(parsed["features"]) + list(parsed.get("amenities") or []) \
        + list(parsed.get("nearby") or [])
    for name in dom_features:
        if name not in all_feats:
            all_feats.append(name)
    feats_split, amen_split, near_split = rule_parser.split_features(all_feats)
    result = {"fields": fields, "features": feats_split,
              "amenities": amen_split,
              "nearby": near_split,
              "extra_specs": extra_specs,
              "warnings": warnings, "conflicts": [], "images": images,
              "floor_plan_images": floor_plan_images,
              "previous_branding": branding, "adapter": adapter,
              "adapter_version": ADAPTER_VERSION, "completeness": 0.0,
              "raw_text": text[:30000], "_candidates": candidates,
              "_candidate_priorities": candidate_priorities,
              "_priorities": priorities}
    return _finalize(result, method, url)


def _adapter_put(result, name, value, conf, orig, url):
    """Adapter writes record candidates so conflicts/completeness stay
    true. Priority 95: a labelled details row never overwrites the
    visible header (98) — previously the last row scanned won, so a
    similar-listing card at the page foot replaced the header price."""
    if value in (None, ""):
        return
    if name in ("agent_name", "agency_name") \
            and rule_parser.is_junk_party_name(value):
        return
    result.setdefault("_candidates", {}).setdefault(name, []).append(value)
    result.setdefault("_candidate_priorities", {}).setdefault(name, []).append(
        (value, 95))
    if result.setdefault("_priorities", {}).get(name, 0) > 95:
        return
    result["fields"][name] = field(value, "dom", url, conf, original_text=orig or str(value))
    result["_priorities"][name] = 95


class ZameenAdapter(BaseAdapter):
    """Labelled-row heuristics for user-supplied Zameen/Graana/OLX HTML.
    Direct fetching of these sites is policy-blocked (see SITE_TABLE)."""
    name = "zameen"; hosts = ("zameen.com",)

    def parse(self, html, url, method="url"):
        r = generic_parse(html, url, self.name, method)
        # Same pruning as generic_parse: similar/related/recommended
        # cards are other listings, never this one's details rows.
        soup = _prune_unrelated_sections(_soup(html), url)
        for el in soup.find_all(attrs={"aria-label": True}):
            self._spec(r, el["aria-label"].lower(), el.get_text(" ", strip=True), url)
        for row in soup.find_all(["li", "tr", "div"]):
            txt = row.get_text(" ", strip=True)
            m = re.match(r"(Type|Price|Location|Baths?|Beds?|Covered Area|Area|Purpose|Kitchens?|Floors?|"
                         r"Parking|Lounges?|Drawing Rooms?|Servant Rooms?|Agency|Listing ID)\s*[:\-]?\s*(.+)",
                         txt, re.I)
            if m and len(txt) < 200:
                self._spec(r, m.group(1).lower(), m.group(2), url)
        return _finalize(r, method, url)

    def _spec(self, r, label, val, url):
        val = (val or "").strip()
        if not val:
            return
        if "price" in label:
            p = rule_parser.parse_price(f"Price: {val}")
            if p:
                _adapter_put(r, "price_amount", p["amount"], 0.95, val, url)
                if p.get("currency"):
                    _adapter_put(r, "price_currency", p["currency"], 0.95, val, url)
                if p.get("per_unit"):
                    _adapter_put(r, "price_per_unit", p["per_unit"], 0.9, val, url)
                if _range_warning(p):
                    r.setdefault("warnings", []).append(_range_warning(p))
        elif "listing id" in label or label.strip() in ("ad id", "reference", "ref"):
            _adapter_put(r, "listing_id", val, 0.95, val, url)
        elif "covered area" in label:
            a = rule_parser.parse_area(val)
            if a:
                _adapter_put(r, "covered_area", a["value"], 0.95, val, url)
                _adapter_put(r, "covered_area_unit", a["unit"], 0.95, val, url)
        elif "area" in label:
            a = rule_parser.parse_area(val)
            if a:
                sqft = convert_area(a["value"], a["unit"], "sqft")
                if sqft is not None:
                    r.setdefault("_candidates", {}).setdefault(
                        "area_value_sqft", []).append(sqft)
                    r.setdefault("_candidate_priorities", {}).setdefault(
                        "area_value_sqft", []).append((sqft, 95))
                _adapter_put(r, "area_value", a["value"], 0.95, val, url)
                _adapter_put(r, "area_unit", a["unit"], 0.95, val, url)
        elif label.startswith("bed"):
            # "2+3" per-floor beds total 5, never the first floor's 2.
            rooms = rule_parser.parse_rooms(f"Bedrooms: {val}")
            n = rooms.get("bedrooms", (None,))[0] or _to_int(normalize_digits(val))
            if n: _adapter_put(r, "bedrooms", int(n), 0.95, val, url)
        elif label.startswith("bath"):
            rooms = rule_parser.parse_rooms(f"Bathrooms: {val}")
            n = rooms.get("bathrooms", (None,))[0] or _to_int(normalize_digits(val))
            if n: _adapter_put(r, "bathrooms", int(n), 0.95, val, url)
        elif label.startswith("kitchen"):
            rooms = rule_parser.parse_rooms(f"Kitchens: {val}")
            n = rooms.get("kitchens", (None,))[0] or _to_int(normalize_digits(val))
            if n: _adapter_put(r, "kitchens", int(n), 0.95, val, url)
        elif label.startswith("floor"):
            n = _to_int(normalize_digits(val))
            if n: _adapter_put(r, "floors", n, 0.95, val, url)
        elif label.startswith("parking"):
            n = _to_int(normalize_digits(val))
            if n: _adapter_put(r, "parking", int(n), 0.95, val, url)
        elif "lounge" in label:
            n = _to_int(normalize_digits(val))
            if n: _adapter_put(r, "lounges", int(n), 0.95, val, url)
        elif "drawing" in label:
            n = _to_int(normalize_digits(val))
            if n: _adapter_put(r, "drawing_rooms", int(n), 0.95, val, url)
        elif "servant" in label:
            n = _to_int(normalize_digits(val))
            if n: _adapter_put(r, "servant_rooms", int(n), 0.95, val, url)
        elif label.startswith("type"):
            cat = _category_of(val)
            if cat: _adapter_put(r, "category", cat, 0.95, val, url)
        elif label.startswith("purpose"):
            pur = _purpose_of(val)
            if pur: _adapter_put(r, "purpose", pur, 0.95, val, url)
        elif "location" in label:
            parts = [p.strip() for p in val.split(",") if p.strip()]
            if parts:
                _adapter_put(r, "area_name",
                             ", ".join(parts[:-1]) if len(parts) > 1 else parts[0], 0.9, val, url)
            if len(parts) > 1:
                _adapter_put(r, "city", parts[-1], 0.9, val, url)
        elif "agency" in label:
            if rule_parser.is_junk_party_name(val):
                return
            names = r["previous_branding"].setdefault("company_names", [])
            if val not in names:
                names.append(val)
            _adapter_put(r, "agency_name", val, 0.9, val, url)


class GraanaAdapter(ZameenAdapter):
    name = "graana"; hosts = ("graana.com",)


class OLXAdapter(ZameenAdapter):
    name = "olx"; hosts = ("olx.com.pk", "olx.com")


class IlaanAdapter(BaseAdapter):
    name = "ilaan"; hosts = ("ilaan.com",)


class PropertyOnlineAdapter(BaseAdapter):
    name = "propertyonline"; hosts = ("propertyonline.pk",)


ADAPTERS = [ZameenAdapter(), GraanaAdapter(), OLXAdapter(), IlaanAdapter(),
            PropertyOnlineAdapter(), BaseAdapter()]


def adapter_for(url):
    for a in ADAPTERS:
        if a.can_handle(url):
            return a
    return ADAPTERS[-1]


def _amp_variant(html: str, base_url: str) -> str:
    """AMP/print variant the page itself publishes via <link rel=amphtml>."""
    soup = _soup(html)
    tag = soup.find("link", rel=lambda v: v and "amphtml" in v)
    if tag and tag.get("href"):
        return urljoin(base_url or "", tag["href"])
    return ""


def extract_from_url(url: str, progress=lambda pct, msg: None) -> dict:
    """Paste-URL pipeline (the main route): static fetch + structured
    data, then a full rendered-browser pass (JS, Read More expansion,
    lazy photos, page JSON) merged field-wise. 2–3 minutes is acceptable
    when it buys completeness; every stage reports honest progress.
    Blocks are classified and end in the one-click capture alternative."""
    # Honest attempt state first (Waleed's PC test: the app refused
    # before searching). Searching = checking the site and whether an
    # allowed direct read is possible; a terms-blocked site is then
    # refused without ever being fetched (no bypass).
    progress(5, "Searching… checking the site and whether direct "
                "reading is allowed…")
    normalized = normalize_url_syntax(url)
    site, _, prohibited = site_for_url(normalized)
    if prohibited:
        raise _blocked("site_terms")
    validate_url(normalized)
    allowed, delay = _robots(normalized)
    if not allowed:
        raise _blocked("robots")
    progress(15, "Fetching the public listing page…")
    result, final, static_error = None, normalized, None
    try:
        html, final = fetch_url(normalized)
        adapter = adapter_for(final)
        progress(25, f"Reading the listing details ({adapter.name} adapter)…")
        result = adapter.parse(html, final, method="url")
        # AMP variant the page publishes sometimes carries cleaner data.
        amp = _amp_variant(html, final)
        if amp and amp != final and not policy_blocked(amp):
            try:
                # robots_allowed can raise SSRFError (AMP host/redirect
                # resolving private): that must not sink an extraction
                # that already succeeded from the main page.
                if not robots_allowed(amp):
                    raise _blocked("robots")
                amp_html, amp_final = fetch_url(amp)
                result = merge_results(result, adapter.parse(amp_html, amp_final, method="url"))
            except Exception:
                pass
    except httpx.HTTPError as exc:
        raise _fetch_error(exc) from exc
    except BlockedError as e:
        static_error = e
        if e.block_type == "rate_limit":
            progress(20, "Website asked us to slow down — waiting, then retrying once…")
            time.sleep(min(20, max(5, delay or 10)))
            try:
                html, final = fetch_url(normalized, use_cache=False)
            except httpx.HTTPError as exc:
                raise _fetch_error(exc) from exc
            adapter = adapter_for(final)
            progress(25, f"Reading the listing details ({adapter.name} adapter)…")
            result = adapter.parse(html, final, method="url")
            static_error = None
    if static_error is not None:
        # The static fetch was blocked (bot/login wall, HTTP block, site
        # terms, robots). A deep-render retry would be a second automated
        # attempt against a site that just refused automated reading —
        # with expand clicks on top. Never do that: stop honestly and
        # hand over to the one-click capture alternative. (Rate limit is
        # the one exception, handled above with a single patient retry;
        # the deep pass below is only for a JS-shell / incomplete static
        # SUCCESS.)
        raise static_error
    adapter = adapter_for(final)
    # Rendered pass: always, unless static already found everything core
    # plus photos and a long description. Completeness beats speed here.
    fields = (result or {}).get("fields") or {}
    desc_len = len(str((fields.get("description_clean") or {}).get("value") or ""))
    already_full = bool(result) and result.get("completeness", 0) >= 1.0 \
        and len(result.get("images") or []) >= 5 and desc_len >= 400
    if not already_full:
        progress(28, "Rendering the page in a browser to load everything…")
        try:
            deep = render_deep(final, progress)
            progress(75, "Reading everything the page loaded…")
            html2 = _inject_network_json(deep["html"], deep["network_json"])
            r2 = adapter.parse(html2, deep["final_url"], method="url")
            extra_imgs = [(u, 0) for u in deep["extra_images"]
                          if _looks_like_image_url(u)]
            if extra_imgs:
                r2["images"] = _dedupe_image_variants(
                    [(u, 0) for u in r2["images"]] + extra_imgs, limit=60)
            for mu in deep["map_urls"]:
                coords = _coords_from_map_url(mu)
                if coords and "latitude" not in r2["fields"]:
                    r2["fields"]["latitude"] = field(coords[0], "dom", deep["final_url"], 0.85)
                    r2["fields"]["longitude"] = field(coords[1], "dom", deep["final_url"], 0.85)
                if "map_url" not in r2["fields"]:
                    r2["fields"]["map_url"] = field(mu, "dom", deep["final_url"], 0.85)
            for lat, lng in deep["coords"]:
                got = _valid_coords(lat, lng)
                if got and "latitude" not in r2["fields"]:
                    r2["fields"]["latitude"] = field(got[0], "dom", deep["final_url"], 0.85)
                    r2["fields"]["longitude"] = field(got[1], "dom", deep["final_url"], 0.85)
            final = deep["final_url"]
            result = merge_results(result, r2) if result else r2
            if deep["expanded"]:
                result["warnings"].append(
                    f"Opened {deep['expanded']} “Read more” section(s) on the page "
                    "so the full description and details are included.")
        except BlockedError:
            if result is None:
                raise
            result["warnings"].append(
                "The browser pass was blocked by the website, so some details "
                "may be missing. The one-click capture on the open page can "
                "complete them.")
        except Exception as e:
            if result is None:
                if static_error:
                    raise static_error
                raise FetchError(
                    "The page could not be rendered in a browser, so "
                    "the listing could not be read. This is a reading "
                    "problem; it does not mean the site refused us.",
                    fix=ALTERNATIVES_FIX, code="render_failed",
                    status="failed") from e
            result["warnings"].append(
                f"Browser rendering failed ({type(e).__name__}); showing the "
                "details that could be read. Partial data is marked as such. "
                "This was a rendering problem, not the site refusing us.")
    if result is None:
        if static_error:
            raise static_error
        raise FetchError("No listing details could be read from that page.",
                         code="unsupported", status="unsupported")
    if adapter.name not in ("generic", "ilaan"):
        result["warnings"].append(
            f"Parsed with the {adapter.name} adapter v{adapter.version}; "
            "if fields look wrong the site layout may have changed (adapter may be outdated).")
    progress(88, "Checking values for conflicts…")
    result["source_url"] = final
    result = _finalize(result, "url", final)
    if result["extraction"]["fields_count"] == 0 and not result["images"]:
        raise FetchError("No listing details could be read from that page. "
                         "It may be an unsupported website or need login/JavaScript.",
                         code="unsupported", status="unsupported")
    progress(92, "Details ready — please check and confirm them…")
    return result


def extract_from_html(html: str, source_url: str = "", method: str = "paste_html") -> dict:
    source_url = validate_source_url(source_url) or ""
    block = classify_block(html, 200)
    if block:
        raise BlockedError(_BLOCK_MESSAGES.get(block, _BLOCK_MESSAGES["http_block"]),
                           "That saved page shows a "
                           + ("login check" if block == "login_wall"
                              else "bot/CAPTCHA check")
                           + ", not the listing itself. " + ALTERNATIVES_FIX,
                           block_type=block)
    adapter = adapter_for(source_url) if source_url else ADAPTERS[-1]
    r = adapter.parse(html, source_url, method=method)
    # Field sources are per-field provenance (json-ld/meta/dom/text/…);
    # the import method is recorded in the extraction metadata.
    r["source_url"] = source_url or None
    return _finalize(r, method, source_url)


def _is_junk_embed(ctype: str, location: str, payload: bytes) -> bool:
    """Saved-page embeds that are not listing photos: SVG icons/sprites,
    logo/icon/avatar/map/placeholder files, tracking pixels and tiny
    images (under 200px on either side — a 96x96 icon or map thumbnail
    is never a listing photo). Unparseable payloads are kept here — the
    image pipeline validates them downstream and reports failures."""
    if "svg" in (ctype or ""):
        return True
    if location and _is_junk_image_url(location):
        return True
    try:
        from PIL import Image
        import io as _io
        with Image.open(_io.BytesIO(payload)) as img:
            w, h = img.size
        if w < 200 or h < 200:
            return True
    except Exception:
        pass
    return False


def extract_from_mhtml_parts(data: bytes) -> dict:
    """HTML + embedded photo bytes + source URL from an .mhtml archive."""
    import email
    from email import policy
    msg = email.message_from_bytes(data, policy=policy.default)
    html_text, images, source_url = None, [], ""
    _seen_digests = set()
    _seen_variants = {}
    for part in msg.walk():
        ctype = part.get_content_type()
        location = part.get("Content-Location") or ""
        if ctype == "text/html" and html_text is None:
            payload = part.get_payload(decode=True)
            if payload:
                html_text = payload.decode(part.get_content_charset() or "utf-8", "replace")
                if location and not source_url:
                    source_url = location
        elif ctype.startswith("image/") and len(images) < 30:
            payload = part.get_payload(decode=True)
            if payload and len(payload) <= config.MAX_IMAGE_BYTES \
                    and not _is_junk_embed(ctype, location, payload):
                import hashlib
                digest = hashlib.sha256(payload).hexdigest()
                # Size variants of one embedded photo (same Content-Location
                # modulo size tokens) keep only the largest copy.
                vkey = _image_variant_key(location) if location else None
                if digest in _seen_digests:
                    continue
                if vkey and vkey in _seen_variants:
                    idx = _seen_variants[vkey]
                    if len(payload) > len(images[idx]):
                        _seen_digests.discard(hashlib.sha256(images[idx]).hexdigest())
                        images[idx] = payload
                        _seen_digests.add(digest)
                    continue
                _seen_digests.add(digest)
                if vkey:
                    _seen_variants[vkey] = len(images)
                images.append(payload)
    if not source_url:
        source_url = msg.get("Snapshot-Content-Location") or msg.get("Content-Location") or ""
    if html_text is None:
        raise ValueError("No HTML part found in that .mhtml file. Save the page again as "
                         "'Webpage, Complete' or paste its text.")
    return {"html": html_text, "embedded_images": images, "source_url": source_url}


def extract_from_mhtml(data: bytes) -> str:
    """Extract HTML part from an .mhtml (MIME) archive (compat wrapper)."""
    return extract_from_mhtml_parts(data)["html"]


# ---------- screenshot reading (OCR) ----------
def _ocr_with_langs(img, langs: str) -> str:
    """One Tesseract pass in exactly ``langs`` (pytesseract or CLI)."""
    try:
        import pytesseract
        return pytesseract.image_to_string(img, lang=langs, timeout=90) or ""
    except ImportError:
        return _tesseract_cli(img, langs)


def ocr_image_bytes(data: bytes, langs: str = "eng") -> str:
    """Read text from a listing screenshot. English first: Urdu OCR runs
    only when selected (``langs``) or when the English pass finds almost
    no real words (detected Urdu) — running eng+urd together filled
    English listings and photo galleries with Urdu-script garbage. The
    image is upscaled/contrast-stretched first and the result is
    garbage-cleaned. Raises FetchError with an honest fallback when OCR
    is not available — screenshot facts are never guessed."""
    if not data:
        raise FetchError("That screenshot file is empty.", code="bad_file", status="failed")
    if len(data) > config.MAX_IMAGE_BYTES:
        raise FetchError("That screenshot is too large to read safely.",
                         "Use a smaller screenshot, or paste the listing text instead.",
                         code="too_large")
    # Validate it really is an image before handing it to OCR.
    try:
        from PIL import Image
        import io as _io
        img = Image.open(_io.BytesIO(data)); img.verify()
        img = Image.open(_io.BytesIO(data))
        if img.width * img.height > 60_000_000:
            raise FetchError("That screenshot is too large to read safely.",
                             "Use a smaller screenshot, or paste the listing text instead.",
                             code="too_large")
        img = screenshot_ocr.preprocess_for_ocr(img.convert("RGB"))
    except FetchError:
        raise
    except Exception:
        raise FetchError("That file is not a readable screenshot image (PNG, JPEG or WebP).",
                         "Upload a screenshot of the listing, or paste its text instead.",
                         code="bad_file")
    text = _ocr_with_langs(img, langs)
    if langs == "eng" and screenshot_ocr.needs_urdu_retry(text):
        # Detected-Urdu retry: keep it only if it truly read more words
        # (a photo gallery stays honestly empty either way).
        try:
            retry = _ocr_with_langs(img, "eng+urd")
        except Exception:
            retry = ""
        if screenshot_ocr.ocr_text_score(retry) > screenshot_ocr.ocr_text_score(text):
            text = retry
    text = screenshot_ocr.clean_ocr_text(text)
    if len(text) < 20:
        raise FetchError("No readable listing text was found in that screenshot.",
                         "Try a clearer, larger screenshot, or paste the listing text instead.",
                         code="ocr_empty", status="failed")
    return text


def _tesseract_cli(img, langs: str = "eng") -> str:
    """Tesseract command-line fallback when pytesseract is not installed."""
    import io as _io
    import shutil
    import subprocess
    exe = shutil.which("tesseract")
    if not exe:
        raise FetchError(
            "Screenshot reading (OCR) is not installed on this computer, so the "
            "screenshot could not be read here.",
            "Paste the listing text, upload the saved page, use the browser "
            "capture, or enter the details by hand instead. (Free Tesseract "
            "OCR can be installed later to enable screenshot reading.)",
            code="ocr_unavailable", status="failed")
    buf = _io.BytesIO(); img.save(buf, "PNG")
    for lang in (langs,):
        try:
            r = subprocess.run([exe, "stdin", "stdout", "-l", lang],
                               input=buf.getvalue(), capture_output=True, timeout=90)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.decode("utf-8", "replace")
        except Exception:
            continue
    return ""


def _parse_screenshot_text(text: str, source_url: str = "") -> dict:
    """Parse ONE screenshot's OCR text into fields/lists. Garbage lines
    (photo noise, stray-script fragments, chrome, loan figures) are
    rejected first; core fields are then reconciled by context weight so
    a labelled spec/chip row beats a misread title digit. Never invents:
    only values actually read in this screenshot appear."""
    cleaned = screenshot_ocr.clean_ocr_text(text)
    parsed = rule_parser.parse_text(cleaned, "screenshot_ocr", source_url or "")
    fields = dict(parsed["fields"])
    for f in fields.values():
        f["source"] = "screenshot_ocr"
    extras = screenshot_ocr.reconcile_screenshot_fields(
        fields, cleaned, text, source_url or "")
    if "title" not in fields:
        title = rule_parser.title_from_paste(cleaned)
        if title:
            fields["title"] = field(title, "screenshot_ocr", source_url or "", 0.6)
    features, amenities, nearby = rule_parser.split_features(
        list(parsed["features"]) + extras)
    return {"fields": fields,
            "features": _union_preserving_order(
                [features, parsed["features"]]),
            "amenities": _union_preserving_order(
                [amenities, parsed.get("amenities") or []]),
            "nearby": _union_preserving_order(
                [nearby, parsed.get("nearby") or []]),
            "extra_specs": parsed.get("extra_specs") or [],
            "warnings": list(parsed.get("warnings") or []),
            "cleaned_text": cleaned,
            "previous_branding": rule_parser.detect_branding(cleaned)}


# Description fields merge by "longest wins" (scrolling screenshots repeat
# the same description, sometimes cut off); every other field merges by
# "first non-empty wins" so screenshot order is the user's priority order.
_LONGEST_WINS_FIELDS = ("description_clean",)


def merge_screenshot_fields(field_sets: list[dict]) -> tuple[dict, dict]:
    """Merge per-screenshot field dicts. Returns (fields, candidates).

    First non-empty value wins, except description_clean where the longest
    non-empty description wins. Later differing values are recorded as
    candidates so _finalize can flag honest conflicts for Check details —
    they never silently overwrite the first value, and nothing is invented.
    """
    fields: dict = {}
    candidates: dict = {}
    for field_set in field_sets:
        for name, f in (field_set or {}).items():
            if not isinstance(f, dict):
                continue
            value = f.get("value")
            if value in (None, "") or (isinstance(value, str) and not value.strip()):
                continue
            candidates.setdefault(name, []).append(value)
            if name in _LONGEST_WINS_FIELDS:
                current = (fields.get(name) or {}).get("value") or ""
                if len(str(value)) > len(str(current)):
                    fields[name] = f
            elif name not in fields:
                fields[name] = f
        # Area conflicts compare like with like (sq ft), so "10 marla" in
        # one screenshot and "5445 sq ft" in another is not a false alarm.
        area = (field_set or {}).get("area_value") or {}
        unit = ((field_set or {}).get("area_unit") or {}).get("value")
        if area.get("value") not in (None, "") and unit:
            sqft = convert_area(area["value"], str(unit).lower(), "sqft")
            if sqft:
                candidates.setdefault("area_value_sqft", []).append(sqft)
    return fields, candidates


def _union_preserving_order(lists) -> list:
    out, seen = [], set()
    for items in lists:
        for item in items or []:
            key = str(item).strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(item)
    return out


def extract_from_screenshots(ocr_texts: list[str],
                             source_url: str = "") -> dict:
    """Several screenshots of ONE listing -> one merged property result.

    Everything rarely fits in one screenshot, so the user scrolls and
    captures more. Each screenshot's on-device OCR text is parsed on its
    own, then merged: first non-empty field wins, longest description
    wins, feature/amenity/nearby lists union, differing later values are
    flagged as conflicts (never silently used, never invented). A
    screenshot that alone holds no details (e.g. only description prose)
    still contributes what it has; the import only fails when NO
    screenshot yielded any listing detail at all.
    """
    # Screenshots whose words are all garbage (e.g. a photo gallery) clean
    # to nothing and contribute nothing — they must not poison the merge.
    texts = [screenshot_ocr.clean_ocr_text(t) for t in (ocr_texts or [])
             if isinstance(t, str) and t.strip()]
    texts = [t for t in texts if t]
    if not texts:
        raise FetchError(
            "No words could be read from those screenshots.",
            "Try clearer screenshots of the listing details, or paste the text.",
            code="ocr_empty", status="failed")
    parts = [_parse_screenshot_text(t, source_url) for t in texts]
    fields, candidates = merge_screenshot_fields([p["fields"] for p in parts])
    # A title from an early screenshot may carry a misread/clipped area
    # digit; the merged spec area (labelled/chip evidence) corrects it.
    if "title" in fields and "area_value" in fields and "area_unit" in fields:
        fixed = screenshot_ocr.fix_title_area(
            str(fields["title"].get("value") or ""),
            fields["area_value"].get("value"),
            str(fields["area_unit"].get("value") or ""))
        if fixed != fields["title"].get("value"):
            fields["title"] = field(fixed, "screenshot_ocr", source_url or "",
                                    0.75, original_text=fixed)
    detail_fields = {k: v for k, v in fields.items()
                     if k not in ("description_clean", "description_original")}
    if not detail_fields and len("\n".join(texts)) < 80:
        raise FetchError(
            "No listing details could be read from those screenshots.",
            "Try clearer screenshots of the listing details, or paste the text.",
            code="ocr_empty", status="failed")
    # The original wording of every screenshot is kept as the source record
    # (never printed); only the clean description follows longest-wins.
    fields["description_original"] = field(
        "\n\n".join(texts)[:24000], "screenshot_ocr", source_url or "", 0.7)
    # (texts above are the cleaned words actually parsed, not raw garbage)
    extra_specs, seen_specs = [], set()
    for part in parts:
        for spec in part["extra_specs"]:
            key = (str(spec.get("label", "")).lower(),
                   str(spec.get("value", "")).lower())
            if key not in seen_specs:
                seen_specs.add(key)
                extra_specs.append(spec)
    branding: dict = {}
    for part in parts:
        for key, values in (part["previous_branding"] or {}).items():
            if isinstance(values, list):
                branding[key] = _union_preserving_order(
                    [branding.get(key) or [], values])
            elif values and not branding.get(key):
                branding[key] = values
    site, adapter, _ = site_for_url(source_url or "")
    result = {"fields": fields,
              "features": _union_preserving_order([p["features"] for p in parts]),
              "amenities": _union_preserving_order([p["amenities"] for p in parts]),
              "nearby": _union_preserving_order([p["nearby"] for p in parts]),
              "extra_specs": extra_specs,
              "warnings": _union_preserving_order(
                  [p["warnings"] for p in parts]) + [
                  f"Details were read from {len(texts)} screenshot(s) by OCR "
                  "— please check every value against the listing before "
                  "using it."],
              "conflicts": [], "images": [],
              "previous_branding": branding,
              "adapter": adapter, "adapter_version": ADAPTER_VERSION,
              "completeness": rule_parser.completeness(fields),
              "raw_text": "\n\n".join(texts)[:30000],
              "_candidates": candidates, "_priorities": {}}
    return _finalize(result, "screenshot_ocr", source_url or "")


def extract_from_screenshot(data: bytes, ocr_text: str | None = None,
                            source_url: str = "") -> dict:
    """Screenshot -> property result. ``ocr_text`` may be supplied by an
    on-device reader (the phone app's built-in OCR); otherwise the server
    OCRs the image itself. The screenshot itself is attached as a photo
    only when the caller asks for it — facts come from the read text."""
    text = (ocr_text or "").strip()
    if not text:
        text = ocr_image_bytes(data)
    text = screenshot_ocr.clean_ocr_text(text)
    part = _parse_screenshot_text(text, source_url)
    fields = part["fields"]
    if not {k for k in fields if k != "description_clean"}:
        raise FetchError("No listing details could be read from that screenshot.",
                         "Try a clearer screenshot of the listing details, or paste the text.",
                         code="ocr_empty", status="failed")
    fields["description_original"] = field(text[:8000], "screenshot_ocr", source_url or "", 0.7)
    site, adapter, _ = site_for_url(source_url or "")
    result = {"fields": fields, "features": part["features"],
              "amenities": part["amenities"],
              "nearby": part["nearby"],
              "extra_specs": part["extra_specs"],
              "warnings": list(part["warnings"]) + [
                  "Details were read from a screenshot by OCR — please check "
                  "every value against the listing before using it."],
              "conflicts": [], "images": [],
              "previous_branding": part["previous_branding"],
              "adapter": adapter, "adapter_version": ADAPTER_VERSION,
              "completeness": rule_parser.completeness(fields),
              "raw_text": text[:30000], "_candidates": {}, "_priorities": {}}
    return _finalize(result, "screenshot_ocr", source_url or "")
