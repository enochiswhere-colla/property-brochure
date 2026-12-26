# What's new in v3.0 — fallback options proof

The link route stays first. If a link does not work, every other way in
was tested end-to-end to a generated brochure PDF:

- Paste property text (English, Urdu, Roman Urdu)
- Paste HTML code / upload a saved page (.html / .mhtml, embedded photos)
- Screenshot upload with on-device reading (English + Urdu)
- Upload photos + minimal manual details
- One-click capture from the open listing page
- Manual entry form

Fixes found by the testing:
- Room counts at the end of a sentence ("Bedrooms: 6. Bathrooms: 7.")
  were missed — now read.
- Urdu room labels without a space (بیڈروم / باتھروم) now read.
- "Description:" text is kept without its label; labelled spec lines no
  longer become the description.
- Agent and agency split correctly ("Ahmed Raza, Skyline Homes").
- Structured (JSON-LD) description is kept alongside page paragraphs.
- No invented description when only a title is entered.
- Blocked-link screen now also offers "Upload a screenshot" beside
  one-click capture, paste text, saved page and manual entry (EN + Urdu).

Nothing is invented: missing details stay empty and marked Not found.

## Scope of this proof (read plainly)

This was tested on the development machine with synthetic/sample
listings, end-to-end to PDF. It is not proof on a real Windows PC or
phone, and not live extraction from sites that block automated access
(those stay policy-gated: one-click capture / paste / upload / manual).
Installable desktop/Android packages came later; see
`docs/INSTALLABLE_APP.md` for their honest limits (unsigned installers,
test-signed APK).
