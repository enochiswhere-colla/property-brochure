# Brochures — Installation

## Option A: Docker (easiest)
Needs Docker Desktop (Windows/macOS) or Docker Engine (Linux).
```bash
docker compose up --build
```
Open http://localhost:8000. Data persists in the `brochure-data` volume.
Phones on the same Wi-Fi: `http://<computer-IP>:8000` → Install app /
Add to Home Screen. Note: full PWA install + service worker need HTTPS or
localhost in most browsers; on plain LAN HTTP some install features are
limited — the app still works in the browser. For office use, put it behind
HTTPS (see HOSTING.md).

## Option B: No Docker (one command)
Needs Python 3.11+ and Node 20+.

Windows: double-click `start-windows.bat` in the project folder. It sets
everything up on first run and opens http://localhost:8000. If Python or
Node is missing, it says where to get it. Keep its window open while using
the software; Ctrl+C stops it.

macOS/Linux:
```bash
./scripts/run-local.sh
```
First run installs backend dependencies, Playwright Chromium, and builds the
frontend. Then open http://localhost:8000. The backend serves the built
frontend itself, so refresh/deep links such as http://localhost:8000/login
and /create work. After updating the code, just start again:
`run-local.sh` (and `start-windows.bat`) check the
`frontend/dist/version.txt` stamp (version + source hash) and source
timestamps, rebuild stale screens when Node 20+ is available, and
stop with a plain message instead of running stale screens when it
is not. A present, fresh `frontend/dist` needs no Node.

## Option C: Hosted (multi-organization)
See HOSTING.md. Set `DATABASE_URL=postgresql+psycopg://…` (install `psycopg`),
a long random `BROCHURE_SECRET`, `BROCHURE_ENV=production`, and serve behind
HTTPS. Chromium rendering needs roughly 1 GB RAM.

## First run
1. Create account + organization (you become owner).
2. Company Profile: name, logo, phone, WhatsApp, email, address, website,
   socials, brand colors. These print automatically on every brochure:
   cover logo+name, footer on every page, full Contact Us on the last page.
3. Create Brochure → paste a listing URL (sites that block automated
   reading, e.g. Zameen/Graana/OLX, are refused politely — use browser
   capture/paste/upload/manual for those, see docs/BLOCKED_SITE_IMPORT.md),
   or paste text/source, upload a saved page, use the bookmarklet, or
   enter manually → review the extraction result → images →
   branding changes → template → preview → download PDF.

## Configuration
Copy `.env.example`. Secrets only on the server. Optional SMTP for password
reset email; without SMTP, reset tokens are written to
`data/password-reset.log` on the server (local mode only). Optional AI
(Ollama/Hugging Face) is off by default and never required.
