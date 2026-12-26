# What's new in v2.3 (simple words)

## Photo cleaning: fixed, and it now explains itself
- In v2.2, photo cleaning could say "not available" and do nothing. We
  found why: on some computers the cleaning engine failed silently, and
  once the app marked cleaning "not available" it never checked again.
- Now cleaning works, and every photo card tells you plainly what is
  happening: "Cleaning…", "Cleaned", "Needs your confirmation", or
  "Not available — reason: …" with the exact fix. No bare dead ends.
- The start file (`start-windows.bat`) now checks the cleaning packages
  itself and repairs them if needed.
- **AI clean can really be switched on now.** In Settings there is a
  download button for the free AI model (about 198 MB, one time, with
  progress shown and the file checked). It makes hard watermarks
  cleaner. Without it, normal cleaning still works.
- Your original photo is always kept. If cleaning is unsure, you see
  before/after and choose; your brochure keeps the original until you do.

## Reading listings: fills in much more by itself
- The reader was tested against Zameen-style, Graana-style, OLX-style and
  general listing pages. It now reads rooms written in grids and chips
  ("4 Beds", "Beds: 4", label-on-one-line/value-on-next), rent prices
  without a currency word, "Ground + 1" floors, covered area, and many
  more city names.
- Fixed wrong readings: "Furnished: No" no longer becomes a feature,
  long descriptions are no longer cut short, the same photo in different
  sizes is no longer counted twice, and an area like "10 Marla" no
  longer conflicts with "5,445 sq ft".
- Plots and shops no longer ask for bedrooms. Anything truly missing
  stays empty and marked "Not found" — the software never invents facts.
- Note: Zameen, Graana, OLX and PropertyOnline do not allow the app to
  fetch their links directly (their rules). Use the browser capture,
  paste, or upload-a-saved-page options for those sites — they read the
  full listing.

## Designs: now truly different, not just different colours
- All 15 designs were checked page by page. The 5 newer designs now
  differ in layout, photo placement, headings and type — split covers,
  a full-photo cover, filmstrip frames with sprocket holes, a formal
  letterhead, and a giant-price flyer.
- The elegant display fonts now actually load (before, they silently
  fell back). Your font choice in Edit now changes the headings too.
- Long details no longer get cut off: features, description and
  location flow onto extra pages instead of being clipped.
- Design previews in the picker now show the real design, and each
  design keeps its own colours until you change them.
- The section order you set, the map/address block and the QR toggle
  now really change the brochure.

## Reliability and honesty fixes (extra sweep)
- Long jobs (reading, cleaning, PDF) show progress and can be cancelled;
  they no longer look stuck.
- Sharing now sends the brochure PDF itself, never the source listing
  link. Download makes the PDF first if it is not made yet.
- Editing a property or brochure clears old PDFs, so you never download
  a stale brochure. Manual entry no longer submits untouched example
  values as if they were facts.
- Password reset now accepts the code from your email (or the local log)
  directly in the app.
- Many small safety fixes: uploads are size-checked, account data is
  never cached by the browser, and error messages say what to do next,
  in English and Urdu.

## Tests
- Backend and frontend test suites were run in full before packaging;
  exact counts are in the fix report that comes with this release.
- Still to prove on your own computer and phone: the Windows first run,
  the phone connection, and photo cleaning on your real ad photos.
  Send a few real ad photos and the cleaning will be tuned to them.
