# Bundled font licences

All fonts in this folder are open-licensed under the SIL Open Font License 1.1
(OFL). The full licence text for each family is in the matching `OFL-*.txt`
file next to the font. No font is loaded from a CDN at runtime.
`manifest.json` (generated from `FONT_MANIFEST` in `backend/app/brochure.py`
by `templates/generate_catalogue.py`) lists every face with its real weight:
static faces declare their single weight, variable TTFs their axis range.

| File | Family | Weight | Source | Licence file |
|---|---|---|---|---|
| `Inter.ttf` (variable) | Inter | 100–900 | google/fonts repository, `ofl/inter/` | `OFL-inter.txt` |
| `Montserrat.ttf` (variable) | Montserrat | 100–900 | google/fonts repository, `ofl/montserrat/` | `OFL-montserrat.txt` |
| `PlayfairDisplay.ttf` (variable) | Playfair Display | 400–900 | google/fonts repository, `ofl/playfairdisplay/` | `OFL-playfairdisplay.txt` |
| `CormorantGaramond.ttf` (variable) | Cormorant Garamond | 300–700 | google/fonts repository, `ofl/cormorantgaramond/` | `OFL-cormorantgaramond.txt` |
| `NotoNastaliqUrdu.ttf` (variable) | Noto Nastaliq Urdu | 400–700 | google/fonts repository, `ofl/notonastaliqurdu/` | `OFL-notonastaliqurdu.txt` |
| `Anton-400.woff2` | Anton | 400 | Google Fonts (OFL), `ofl/anton/` | `OFL-anton.txt` |
| `ArchivoBlack-400.woff2` | Archivo Black | 400 | Google Fonts (OFL), `ofl/archivoblack/` | `OFL-archivoblack.txt` |
| `BebasNeue-400.woff2` | Bebas Neue | 400 | Google Fonts (OFL), `ofl/bebasneue/` | `OFL-bebasneue.txt` |
| `Caveat-700.woff2` | Caveat | 700 | Google Fonts (OFL), `ofl/caveat/` | `OFL-caveat.txt` |
| `DMSerif-400.woff2` | DM Serif Display | 400 | Google Fonts (OFL), `ofl/dmserifdisplay/` | `OFL-dmserifdisplay.txt` |
| `JetBrainsMono-500.woff2`, `JetBrainsMono-700.woff2` | JetBrains Mono | 500, 700 | Google Fonts (OFL), `ofl/jetbrainsmono/` | `OFL-jetbrainsmono.txt` |
| `Nunito-600.woff2`, `Nunito-800.woff2` | Nunito | 600, 800 | Google Fonts (OFL), `ofl/nunito/` | `OFL-nunito.txt` |
| `Poppins-600.woff2`, `Poppins-700.woff2` | Poppins | 600, 700 | Google Fonts (OFL), `ofl/poppins/` | `OFL-poppins.txt` |
| `SpaceGrotesk-500.woff2`, `SpaceGrotesk-700.woff2` | Space Grotesk | 500, 700 | Google Fonts (OFL), `ofl/spacegrotesk/` | `OFL-spacegrotesk.txt` |

The five variable TTFs were downloaded 2026-12-18; the woff2 faces were
bundled 2026-12-23 for the v2.5 template replacement from the owner-approved
preview font set (all SIL OFL). If a font file is missing at runtime, themes
fall back to system stacks (`"Noto Serif"`, `"Noto Sans"`, `"Noto Sans
Arabic"`, serif / sans-serif); Urdu text uses `"Noto Nastaliq Urdu"` first,
then `"Noto Sans Arabic"`, `"Noto Naskh Arabic"`, serif.
