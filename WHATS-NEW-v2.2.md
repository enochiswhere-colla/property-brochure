# What's new in v2.2 (simple words)

## Photos: logos are removed automatically
- When you add property photos, the software now checks each photo by itself.
  If another company's logo or watermark is found, it is removed and the
  background is rebuilt, so the photo looks clean in your brochure.
- You do not paint or adjust anything. The software adjusts itself.
- Your original photo is always kept. Only a cleaned copy is used.
- If the software is not sure about a photo, it does not guess. It shows you
  "before / after" and asks you to choose. Until you choose, your brochure
  uses the original photo.
- The software asks whose photo it is (your listing / partner / permission /
  licensed / not sure). Logos are only removed from photos you own or have
  permission to reuse. If you are not sure, the photo is checked but nothing
  is removed until you confirm.
- Cleaning runs in the background with progress shown. The same photo is
  never cleaned twice.
- Optional "AI clean" for hard watermarks: a free AI model (about 198 MB,
  one time only) makes hard cleaning stronger. Without it, the fast
  clean still works. (Correction, v2.3: in v2.2 the Settings download
  button for this model was missing, so AI clean could not actually be
  switched on. v2.3 adds the button — see WHATS-NEW-v2.3.md.)
- Your own company logo, name and phone still print on every brochure,
  exactly as before.

## Reading property links: much more complete
- The reader now finds many more details by itself: price (including
  per-marla/per-sq-ft when the ad says so), location, beds, baths, area with
  the right unit, property type, sale/rent, description, features, agent name
  and phone when the ad shows them, and all photos (best quality copies, no
  duplicates).
- Fixed real mistakes: an area of 1,450 sq ft was read as 450; a price could
  lose its currency; "Furnished: No" was wrongly shown as a feature.
- Anything the reader cannot find stays empty and is clearly marked
  "Not found — fill in if you know it". The software never invents property
  facts.
- Each detail shows where it came from, so checking is quick.

## Screenshot reading works again
- You can add a screenshot of a listing. The phone app reads the words from
  the screenshot (English and Urdu) and fills the details for you to check.
- On the computer, screenshot reading happens in the browser itself
  (English and Urdu, on-device). If a screenshot cannot be read, the
  software tells you honestly and offers the other ways (paste text,
  upload saved page, type details).

## Easier to use
- Clear 4 steps at the top: 1. Add property → 2. Check details →
  3. Choose design → 4. Download.
- Plain labels in English and Urdu. Progress is shown while reading links,
  cleaning photos and making PDFs, so the software never looks stuck.
- Works well on phone screens with big, easy buttons.

## 5 new brochure designs (15 in total)
The 10 old designs were polished, and 5 completely new layouts were added —
not just new colours:
- **Magazine Split** — editorial split cover with oversized numbers.
- **Full-Bleed Photo Cover** — one great photo fills the cover; details sit
  on a dark panel.
- **Gallery Filmstrip** — filmstrip photo frames lead the design.
- **Classic Letterhead** — formal masthead with a specification table.
- **Price Hero Flyer** — giant price band for price-led sales and open houses.

All designs work in English and Urdu and print as proper A4 PDFs.

## Phone app and computer start
- The phone app now helps you connect: type the computer address once, tap
  "Test connection", and it explains any problem in plain words (computer
  off, wrong address, different Wi-Fi). It remembers the address.
- `start-windows.bat` now finds Python more reliably, shows the exact
  address to type in the phone app, and no longer closes silently if
  something goes wrong. A new `stop-windows.bat` stops the software cleanly.
- IMPORTANT (phone app update): the updated phone app must be signed with the
  same key as your current app to install over it. That key file was not in
  the project zip. Please provide the original `release.keystore` file and
  its password through the secure entry (never in chat), or ask the original
  developer for it. Until then, keep using your current phone app — it works
  with the updated computer software.

## Tests
- Before changes: 154 backend tests + 87 frontend tests passed.
- After changes: 182 backend tests + 100 frontend tests passed, including new
  tests for link reading, photo cleaning and the new designs.
- Still to prove on your own computer and phone: the Windows start file, the
  phone connection, and photo cleaning on your real ad photos. Send a few
  real ad photos and the cleaning will be tuned to them.
