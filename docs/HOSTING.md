# Real Estate Brochure Generator — Hosting & Deployment

Researched 2026-12-18 (provider pages via search summaries dated
Sep–Dec 2026; re-check before committing — free tiers change, sometimes
without announcement). **Free is never unlimited**, and this product has one
heavy dependency: headless Chromium (Playwright) for JS-page extraction and
PDF/PNG rendering needs roughly **1 GB RAM** while rendering, plus CPU
bursts. Any host below ~1 GB RAM will fail or crawl at render time no
matter what its marketing says.

## Mode A — Local / self-hosted (recommended default)

One office PC or small server; phones on the same LAN install the PWA.

- **Docker Compose**: app + (optional) Postgres; volumes for database and
  private file storage; one `docker compose up`.
- **Non-Docker one command**: Python virtualenv + built frontend served by
  the backend; SQLite database file; Playwright Chromium installed by the
  setup script.
- SQLite is deliberate here: zero administration, trivial backup (copy the
  data folder / use in-app export). Write concurrency suits a small team;
  it is not a multi-office hosted database.
- LAN access: bind to the LAN interface, print the local URL/QR for phones.
  PWA install + service worker need a secure context — on LAN that means
  HTTPS with a locally trusted certificate or `localhost` on the host
  itself; plain-HTTP LAN use works in-browser but install/offline features
  may be limited by the browser. Document this honestly in the install
  guide; do not promise install over plain HTTP.
- Cost: the electricity of a machine the office already owns. Data never
  leaves the building.

## Mode B — Hosted multi-organisation

Same codebase with PostgreSQL, object/file storage on a persistent volume,
HTTPS via reverse proxy, scheduled backups, SMTP for password reset.
Render/extraction jobs run in the same process group with a concurrency
cap sized to RAM (one Chromium render ≈ 1 GB; budget ~1.5–2 GB total for a
small deployment, more for parallel renders).

### Free tiers as of Dec 2026 — what actually fits

| Provider | Free offer (checked) | Fits this app? |
|---|---|---|
| **Oracle Cloud Always Free** | Ampere A1 ARM: 1,500 OCPU-hours + 9,000 GB-hours/month = **2 OCPUs / 12 GB RAM** always-on (halved from 4/24 in June 2026 without announcement); 2× AMD micro VMs (1 GB each); 200 GB block storage; 10 TB egress/month; home region only; idle instances may be reclaimed; A1 capacity often unavailable at signup | **Yes — the only genuinely sufficient free option.** 12 GB runs app + Postgres + Chromium comfortably. Caveats: ARM image, card required at signup, capacity lottery, terms can change (they just did), you administer the VM |
| Render | 750 instance-hours/month, **512 MB RAM**, sleeps after 15 min idle (~1 min wake); free Postgres expires after 30 days; 5 GB bandwidth | No — 512 MB cannot run Chromium renders; sleep breaks job polling UX; expiring DB |
| Railway | $5 usage/month free plan, ≤0.5 GB RAM/service, sleeps after 5–10 min | No — RAM far below Chromium; credit exhausts under render load |
| Koyeb | 1 free web service, 512 MB / 0.1 vCPU, scales to zero after 1 h; card + $29 hold; new accounts pushed to Pro | No — RAM; single service, no worker/volume on free |
| Fly.io | Free plan $5 usage/month with card ($1/7 days without); smallest machine 256 MB | No for free — a 1–2 GB machine exceeds the credit; viable as cheap paid |
| Google Cloud Run | Monthly free tier (180k vCPU-s, 360k GiB-s, 2M requests), scale-to-zero | Marginal — request-based billing suits short renders poorly (long jobs, cold starts, no persistent disk; needs Cloud SQL/storage, which leave the free tier) |
| Neon / Supabase (DB only) | Free Postgres tiers exist with compute/storage caps and pausing | Useful only paired with compute elsewhere; pausing/cold starts affect first request |

Conclusion: **Oracle Always Free (2 OCPU / 12 GB) is the one free hosted
route that honestly runs the full product**, with the caveats above. Every
512 MB-class free tier is a demo at best and will fail PDF rendering —
say so rather than letting users discover it.

### Paid hosted (separate from free, for planning)

- Small VPS (2 vCPU / 4 GB RAM / 40+ GB disk) from any provider:
  roughly US$5–12/month — comfortable for one agency, several orgs.
- 4 vCPU / 8 GB: roughly US$15–25/month — parallel renders, many orgs.
- Domain ~US$10–15/year; TLS free (Let's Encrypt). SMTP: free tiers exist
  with daily caps; a transactional provider is a few dollars/month at
  volume. Object storage/backup bucket: ~US$1–5/month at brochure scale.
- Prices are indicative Dec 2026 ranges, not quotes; verify at purchase.

## Operational notes

- Backups: in-app export ZIP (JSON + files) works in both modes; hosted
  mode adds scheduled DB + volume backups and a tested restore.
- Moving modes: export from local, restore into hosted (SQLite → Postgres
  via the export format, not raw DB files).
- Resource guardrails: render queue concurrency = floor((RAM − 1 GB) /
  1 GB), image size caps, job timeouts with retry/backoff/cancel, storage
  usage shown in Settings.
- Never market any tier — free or paid — as unlimited storage, users or
  renders; show usage and caps in the UI.
