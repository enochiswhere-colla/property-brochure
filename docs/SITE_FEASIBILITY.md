# Real Estate Brochure Generator — Listing Site Feasibility

Checked **2026-12-18**. Method, deliberately minimal and polite: one
`robots.txt` fetch per site and one homepage `HEAD` request per site, with an
honest research user-agent. No listing pages were fetched, nothing was
scraped, and no protection was bypassed. Terms summaries come from the
sites' published terms pages as indexed that day; re-read the live terms
before relying on them — they change without notice.

## Findings per site

### Zameen.com

- `robots.txt` (HTTP 200, 359 lines): `User-agent: *` disallows `/account`,
  `/ads/`, `/international/`, `/property_listings/`, search/filter parameter
  URLs, and a long list of city/area landing paths (`/Lahore*`, `/Karachi*`,
  `/Islamabad*`, … — effectively all browse/search landing pages). Several
  named scraper bots are disallowed entirely (`Disallow: /`); Slurp gets
  `Crawl-delay: 300`, Facebook's crawler `Crawl-delay: 15`. Individual
  property detail URLs are **not** named in the disallow list, but that is
  absence of a robots prohibition, not permission.
- Homepage `HEAD`: **401** behind Cloudflare from this network — bot
  protection is active and automated requests may be challenged or refused.
  (A single HEAD from one network proves protection exists; it does not
  prove every request from every network is blocked.)
- Terms: the operator's published terms (e.g. MyZameen Terms of Use,
  effective November 2025, same group) prohibit using "software, devices,
  scripts, robots or any other means … to scrape the Platform and/or its
  Content", compiling collections/databases from content, bypassing robot
  exclusion headers, and commercial use of content without a licence. The
  forum terms likewise prohibit automated access. Treat automated
  extraction from Zameen as **not permitted by terms** unless the user has
  their own authorization (e.g. it is their own listing / agency feed).

### Graana.com

- `robots.txt` (HTTP 200): `User-agent: *` disallows `/api/`, `/account`,
  `/dashboard`, sort/UTM-parameter URLs; a long list of named bots is
  disallowed entirely. Public property pages are not disallowed for `*`.
  Sitemap index is published.
- Homepage `HEAD`: **403** behind Cloudflare from this network — same
  bot-protection caveat as above.
- Terms: Graana's Terms & Conditions state "You will not copy and
  republish / advertise any content advertised at or produced by
  Graana.com", restrict advertising to your own property (or with owner
  consent / separate agreement), and forbid removing copyright notices.
  Republishing extracted content into a brochure therefore needs the
  user's own rights/authorization.

### OLX Pakistan (olx.com.pk)

- `robots.txt` (HTTP 200): `User-agent: *` disallows `/api/`, `/post/`,
  `/edit/`, `/chat/`, `/profile/`, `/payments/`, `/account`, and
  filter-parameter search URLs (including real-estate filters such as
  bedrooms/bathrooms/surface). Individual ad pages are not disallowed for
  `*`. Sitemaps published.
- Homepage `HEAD`: **401** behind Cloudflare from this network — same
  bot-protection caveat as above.
- Terms: not fetched in this pass (homepage protection + minimal-fetch
  policy). OLX group terms generally restrict automated collection and
  reuse of ad content; **UNTESTED** for the current Pakistan text — read
  the live terms before enabling the adapter by default.

## What this means for the product

1. **Robots ≠ permission.** Robots.txt mostly leaves individual listing
   pages crawlable for generic agents, but the sites' terms restrict
   scraping and republishing. The product must not present URL extraction
   as automatically lawful for any listing.
2. **The lawful centre of gravity is user-supplied content**: paste
   text/HTML, upload `.html`/`.mhtml`, bookmarklet capture of a page the
   user is viewing, manual entry, and the user's own photos — all feeding
   the same review screen. URL fetch is a convenience for content the user
   is authorized to use, gated by the stored authorization attestation and
   copyright explanation.
3. **Expect blocks.** All three homepages sit behind Cloudflare and refused
   or challenged a plain automated request from this network. Adapters must
   treat 401/403/429/CAPTCHA as a hard stop — plain message, offer
   paste/upload — never stealth, CAPTCHA solving, or retry storms.

## Adapter strategy

- Plugin interface `BaseAdapter: can_handle / fetch / parse`; site adapters
  for Zameen/Graana/OLX plus a generic heuristic adapter.
- Pipeline order: validate/normalize URL + SSRF guard (block
  localhost/private/file/metadata, re-validate redirects) → fetch and obey
  `robots.txt` (cache it, honour crawl-delay) → per-domain rate limit +
  response cache + honest user-agent → HTTP fetch → structured data first
  (JSON-LD, Open Graph, microdata, embedded JSON via extruct) → Playwright
  only for public JS-rendered pages (no stealth) → site adapter, else
  generic heuristics → deterministic rule parser → partial results with
  provenance and warnings.
- Adapters are defensive and versioned, fixture-tested against saved sample
  pages, and surface "this adapter may be outdated" when expected markers
  disappear. Fields that cannot be found stay empty with a warning — never
  guessed.
- Blocked behaviour (401/403/429, CAPTCHA, login wall, robots disallow):
  stop immediately, job status `blocked`, plain-language message with the
  fix (paste the listing text, upload the saved page, use the bookmarklet,
  or enter manually). No bypass attempts of any kind.
- Live adapter verification (Phase 4 exit criterion: ≥5 listings/site
  *where permitted*) must use listings the tester is authorized to use and
  respect rate limits; where permission is unclear, fixtures + user-capture
  paths are the test basis and live fetching stays UNTESTED for that site.

## Honest limits of this check

One network, one day, two requests per site. Homepage HEAD responses show
bot protection exists; they do not measure how a normal browser-like
request from a user's own connection behaves, and listing-page structure
was intentionally not inspected. Adapter selectors must be built from
fixtures the project is entitled to use (user-captured pages) during
Phase 4, not from aggressive crawling.
