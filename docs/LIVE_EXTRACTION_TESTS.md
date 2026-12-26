# Live extraction tests — 2026-12-18

Tested 2026-12-18 ~17:45–17:55 PKT (12:45–12:55 UTC) with the app's own
extraction pipeline (`app.extraction.extract_from_url`), honest user agent
`Mozilla/5.0 (compatible; BrochureGenerator/1.0; +self-hosted)`, ≥4 s between
requests to the same site. robots.txt and terms were checked **before** any
listing was fetched. Where automated fetching is disallowed by terms, or the
site answered with a block/challenge status, fetching stopped — no stealth,
no alternate user agent, no CAPTCHA solving, no retry tricks. Only field
names/counts are recorded here; no listing text or seller contact details are
copied into this report.

Environment note: the test VM's DNS returns private-range answers for public
hosts (proxy), which trips the app's SSRF DNS guard. The guard is unchanged in
the app and unit-tested; the test harness stubbed only that one check so the
real sites could be reached through the proxy. On a normal machine the guard
passes public hosts as designed.

## Summary

| Site | robots.txt (listing paths) | Terms on automated access | Result |
|---|---|---|---|
| Zameen.com | `/Property/…` allowed; city search paths disallowed (`Disallow: /Lahore*`, `/Karachi*`, `/Islamabad*`, …) | Main terms page itself returned HTTP 401 to the honest UA, so terms could not be verified | **Blocked** — HTTP 401 |
| Graana.com | Listing paths allowed (only `/api/`, `/account`, `/dashboard`, tracking params disallowed) | No automated-access ban found; terms do say "You will not copy and republish / advertise any content advertised at or produced by Graana.com" and restrict use to your own properties | **Blocked** — HTTP 403 on every listing |
| OLX Pakistan | Item paths allowed | **Automated scraping expressly prohibited** (quote below) | **Blocked-by-policy** — listings not fetched |
| Ilaan.com | `User-Agent: *` → `Allow: /` (GPTBot/ClaudeBot also explicitly allowed) | No prohibition found | **Works** — 11–15 fields per listing |
| PropertyOnline.pk | `Disallow:` (empty — all allowed) | "Scrape or copy content without authorization" is listed under Prohibited Activities | **Blocked-by-policy** — listings not fetched |

## Zameen.com — blocked (HTTP 401)

- robots.txt (359 lines): individual `/Property/…` pages are not disallowed;
  city/search paths are (`Disallow: /Lahore*` etc.).
- The terms page `https://www.zameen.com/terms.html` returned **HTTP 401**
  (empty body) to the app's honest user agent, so the terms could not be
  verified.
- One listing was then tried through the app pipeline to confirm:
  `https://www.zameen.com/Property/lahore_education_town_5_marla_house_for_sale_in_the_heart_of_lahore-55038956-4382-1.html`
  → **blocked, 0 fields, "The website returned HTTP 401 and did not share the
  listing publicly."**
- Fetching stopped there. The other four identified public listings were
  **not fetched** (same block expected; no bypass attempted):
  - `https://www.zameen.com/Property/ali_park_ali_park_-_block_f_4_marla_brand_new_house_for_sale-52721847-20190-1.html`
  - `https://www.zameen.com/Property/lahore_venus_housing_scheme_10_marla_facing_park_1_5_storey_house_for_sale-55063094-4562-1.html`
  - `https://www.zameen.com/Property/lahore_bankers_avenue_cooperative_housing_society_5_marla_brand_new_modren_design_house_for_sale_in_prime_location_near_park-55002506-8325-1.html`
  - `https://www.zameen.com/Property/lahore_formanites_housing_scheme_3_marla_corner_house_for_sale_original_pics_100_percent-55037049-1020-1.html`
- User path in the app: the blocked message tells the user to open the
  listing, copy its text or save the page, and use Paste/Upload.

## Graana.com — blocked (HTTP 403)

robots.txt allows listing paths. Terms (graana.com/terms/) contain no ban on
automated access, but do prohibit copying/republishing content and restrict
use to the user's own properties — end users should only use it for listings
they own or are authorised for. All five listings returned **HTTP 403** to
the honest user agent; 0 fields each; no bypass attempted.

| Listing | Outcome | Fields | Evidence |
|---|---|---|---|
| https://www.graana.com/property/10-marla-house-sale-walton-road-lahore-1574011/ | blocked | 0 | HTTP 403 |
| https://www.graana.com/property/11-marla-house-sale-bahria-town-lahore-1565147/ | blocked | 0 | HTTP 403 |
| https://www.graana.com/property/3-marla-house-sale-bismillah-housing-scheme-lahore-1566128/ | blocked | 0 | HTTP 403 |
| https://www.graana.com/property/10-marla-house-sale-lda-avenue-phase-1-lahore-1568415/ | blocked | 0 | HTTP 403 |
| https://www.graana.com/property/5-marla-house-sale-al-rehman-garden-phase-2-lahore-1569930/ | blocked | 0 | HTTP 403 |

## OLX Pakistan — blocked-by-policy (not fetched)

robots.txt allows item paths, but the OLX Pakistan Terms of Use
(help.olx.com.pk, "What are the terms of use?") state users agree not to:

> "use automated means, including spiders, robots, crawlers, data mining
> tools, or the like to download or scrape data from the Service, except for
> internet search engines (e.g,. Google) and non-commercial public archives
> (e.g. archive.org) that comply with our robots.txt file"

and prohibit "any use of data mining, robots, spiders, or similar data
gathering and extraction tools for any purpose unless expressly permitted by
OLX". Five real public listings were identified via search index only and
**not fetched**:

- https://www.olx.com.pk/item/5-marla-house-for-sale-in-al-ahmad-garden-lahore-iid-1121487331
- https://www.olx.com.pk/item/vip-10-marla-brand-new-luxury-ultra-modern-style-standard-demention-double-storey-double-unit-house-available-for-sale-in-architect-engineering-housing-society-near-ucp-university-joher-town-lahore-with-original-pics-iid-1121241623
- https://www.olx.com.pk/item/5-marla-brand-new-luxury-house-available-for-sale-in-new-lahore-city-iid-1086342492
- https://www.olx.com.pk/item/5-marla-house-for-sale-in-bismillah-housing-scheme-lahore-iid-1121487338
- http://olx.com.pk/item/one-kanal-stunning-bungalow-for-sale-iid-1113007809

For OLX the supported path is Paste page text / Upload saved page / manual
entry, which the app already offers with a friendly explanation.

## Other property websites

### Ilaan.com — works

robots.txt: `User-Agent: *` / `Allow: /` (only `/api/`, `/admin/`,
`/dashboard/`, login/register etc. disallowed; GPTBot, ClaudeBot,
PerplexityBot explicitly allowed). Five real public listings, taken from the
site's own public index page, read through the app pipeline:

| Listing | Outcome | Fields | Completeness | Images | Features | Warnings |
|---|---|---|---|---|---|---|
| https://www.ilaan.com/house-for-sale/5-marla-house-for-sale-in-dha-lahore-pid0fmhyx5f | ok (partly) | 13 | 0.78 | 20 | 6 | conflicting values — verify highlighted fields |
| https://www.ilaan.com/house-for-sale/2.75-marla-house-for-sale-in-misri-shah-lahore-pidfjtmk6sl | ok | 15 | 0.89 | 1 | 4 | conflicting values — verify highlighted fields |
| https://www.ilaan.com/house-for-sale/5-marla-house-for-sale-in-al-rehman-garden-lahore-pidx6uju96v | ok (partly) | 15 | 0.78 | 18 | 2 | — |
| https://www.ilaan.com/house-for-sale/31450-marla-house-for-sale-in-lahore-pidrxjfhdqp | ok | 15 | 1.00 | 0 | 1 | no photos found — upload your own |
| https://www.ilaan.com/plots-for-sale/4004-marla-land-for-sale-in-jallo-lahore-pid7qrpv1r5 | ok (partly) | 11 | 0.78 | 1 | 1 | — |

Fields extracted across these: title, price_amount, price_currency, purpose,
category, city, area_name, area_value, area_unit, bedrooms, bathrooms,
kitchens, floors, construction_status, construction_year, country,
latitude, longitude, description_original, description_clean.

Note: two listings carry implausible area figures in their own titles/slugs
(e.g. "31450 Marla"); the extractor reported the page's values faithfully and
flagged conflicts where sources disagreed — the review step is where the user
corrects them. Nothing was invented.

### PropertyOnline.pk — blocked-by-policy (not fetched)

robots.txt allows everything (`Disallow:` empty), but its Terms and
Conditions (propertyonline.pk/terms-and-coditions/, §6 Prohibited Activities)
say users must not "Scrape or copy content without authorization", and §7
bars reproducing content without prior written consent. Listings were
therefore not fetched. (Five public listing URLs were identified via search;
they are not reproduced here as test targets because they were not tested.)

## Paste page text (one big text box)

Realistic synthetic fixtures (written for the tests, not copied from any
site), parsed by `app.parser.parse_text` + title/description helpers:

- **English** pasted listing: **14 fields** — area_name, area_unit,
  area_value, bathrooms, bedrooms, category, city, construction_year,
  floors, kitchens, parking, price_amount, price_currency, purpose — plus
  **5 features**, a headline title, and a clean description with labelled
  spec lines and the contact line removed.
- **Urdu** pasted listing: **12 fields** — area_name, area_unit, area_value,
  bathrooms, bedrooms, category, city, floors, kitchens, price_amount,
  price_currency, purpose — plus **3 features**, title and clean description.
  Combined prices ("۱ کروڑ ۲۰ لاکھ" → 12,000,000) and Urdu labelled lines are
  handled.

Covered by `tests/backend/test_update_backend.py`
(`test_paste_parser_english_field_count`, `test_paste_parser_urdu_field_count`,
`test_paste_endpoint_end_to_end`).

## UNTESTED / honest limits

- Zameen and Graana listing **content** extraction is UNTESTED live because
  both block the honest user agent (401/403). Their adapters remain covered
  by fixture tests only. If a user pastes/uploads those pages, the paste
  parser above applies.
- OLX and PropertyOnline automated fetching is prohibited by their terms —
  deliberately not tested live.
- Results are a snapshot of 2026-12-18 from one network; sites may treat
  other networks/IPs differently. The app stops and offers Paste/Upload
  whenever a site blocks it.
