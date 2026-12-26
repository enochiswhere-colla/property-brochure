# What's new in v2.9 — paste a link, get every detail

The main job of this software is saving your time: paste a property link
and it finds the data. v2.9 makes that route complete and honest.

## Paste-URL now reads like a person

- The page is opened in a real browser (JavaScript fully rendered, with
  Pakistan language/timezone settings and patient loading), "Read more"
  sections are opened, and the page is scrolled so every photo loads.
  Taking a little time is fine — progress shows each stage honestly:
  opening the page, opening Read-More, collecting photos/map/details,
  then "please check and confirm".
- Everything is collected and merged: title, price + currency + period /
  per-unit, location, beds/baths/kitchens/floors/lounges/parking, area
  (marla/kanal/sq ft) and covered area, type, sale/rent, the FULL
  description (including behind Read More), features/amenities, agent /
  agency / phone, listing ID, year built, all photos (largest versions,
  up to 60), map link + coordinates, and floor-plan pictures (labelled
  "Floor plan"). Data the site itself publishes (structured data,
  embedded JSON, the page's own public JSON, AMP variant) is all read.
- Nothing is invented: a detail that is not on the page stays empty and
  marked "Not found". Conflicting values are flagged for your check.

## When a website blocks automated reading

Some sites (for example Zameen, Graana, OLX) do not allow automated
reading in their terms, show a bot check, need a login, or rate-limit.
The app never bypasses those, never uses your login, and never solves
CAPTCHAs. Instead it tells you plainly which kind of block happened and
offers the one-click route — never a dead end:

## One-click capture (set up once, then one click per listing)

1. Create Brochure → Bookmarklet tab: drag **Send page to Brochures**
   onto your bookmarks bar (once).
2. Open any listing page and click that bookmark once. It opens
   Read-More sections, scrolls to load all photos, collects every detail
   and photo, and sends them to the app automatically.
3. Switch to the app tab and check the details. No copying, no file
   upload. (A capture file downloads only if the app tab cannot open.)

Your app login is never stored on the listing site.

## Proof

- 10 varied test listings (Zameen-style, Graana rent, OLX plot, agency,
  JS-heavy, Urdu, sparse, luxury villa, commercial shop, bot-wall):
  every expected field found on every readable listing; the bot-wall
  page is detected and classified, never read as a listing.
- Watermark removal and the 15 dark gradient templates are unchanged.
