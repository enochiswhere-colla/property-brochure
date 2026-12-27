# PropDeck comparison — 2026-12-26

Source: https://github.com/guuskeunen/brochure-gen (MIT, 36 commits, 0 stars, Dubai/GCC).
Studied README/structure only; no code/branding/text copied. Ideas/patterns below;
any future code reuse must carry MIT attribution.

## Comparison

| Area | PropDeck | Ours | Better |
|---|---|---|---|
| Import | Link via Bayut RapidAPI/Reelly API/schema.org; blank start | Link, capture, paste text/HTML, saved page, screenshot OCR multi, manual; blocked-site honesty | Ours breadth; PropDeck API route where portals offer API |
| Templates | 1 brochure design, 3 A4 pages, sections hide when no data | 15 dark gradient designs, slide view | Ours variety; PropDeck section-hiding discipline |
| Branding | 8 curated colours or hex, 6 typography pairings, whole brochure + map marker follows, one click | Company profile/logo, fixed design palettes | **PropDeck** |
| Photos | OpenCV scoring picks cover, exclude/upload own | Watermark AI removal, main photo, reorder/crop/rotate | Ours cleaning; **PropDeck cover scoring** |
| Agent card | Headshot, WhatsApp link auto, featured-agent toggle | Company profile, contacts/QR | **PropDeck agent card + WhatsApp CTA** |
| Map | Brand-tinted OSM static map, landmarks, toggle | Map data extracted, weak presentation | **PropDeck** |
| Amenities | Top 8 with icons | Features list plain | **PropDeck icons/top-N** |
| Copy | Optional OpenAI headline/tagline/2-sentence; rule-based fluff strip fallback | AI polish optional, description as-is | **PropDeck rule-based fallback** |
| Extras | Payment-plan/floor-plan page, CTA band, demo listing one-click, config endpoint UI adapts | PDF/PNG/JPG/share, Urdu RTL, Android/installer, offline | Ours platform; PropDeck demo + payment page |
| Preview/PDF | Same HTML preview=PDF, zoom expand | Browser matches PDF, 15 designs | Equal-ish; PropDeck zoom |

## Ranked adoptions (integrate after current fix round + friend prompt)
1. Brand colour + typography pairing picker applied across chosen design (CSS variables), remembered in company profile. Small, high visible value.
2. Cover-photo scoring (OpenCV sharpness/brightness/composition) suggesting main photo; user override stays.
3. Agent card: headshot, name, phone, WhatsApp deep link auto, CTA band on brochure last page; toggle.
4. Amenities top-8 with icons (own icon set, no copied assets), section hides when empty — apply hide-empty-sections to all 15 designs.
5. Brand-tinted static map from extracted coordinates/address (OSM, $0), toggle; never invent location.
6. Rule-based description clean-up fallback (strip fluff) when no AI key; never invent facts.
7. Demo listing one-click for first-run testing; payment/installment page only if data present (Pakistan plots relevance).
8. Preview zoom-to-full-width control.

Not adopting: Bayut/Reelly APIs (paid keys, wrong market), OpenAI dependency, single-design limit, their branding/text/templates verbatim.

## Implementation note
Fix coordinator was actively editing frontend/backend on 2026-12-26; no code changed in this study to avoid conflicts. Implement 1–4 first as isolated design/profile features with tests + screenshots; 5–8 next round.
