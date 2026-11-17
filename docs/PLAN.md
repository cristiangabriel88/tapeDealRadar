# RetroRadar: Final Implementation Plan (STEP 7)

Status: **approved 2026-11-17**. Built milestone by milestone; see section 11.
Repo: `tapeDealRadar` (empty, README only). Greenfield. Development on Windows, deployment to a Pi 4.

## Changes since approval
- **2026-11-17, local first.** Run and refine locally first. The Raspberry Pi deployment and the 08:00
  newsletter (M5) come after the local app is useful.
- **2026-11-17, more Romanian sources in M1.** Publi24 (Audio-Video category feed) and LaJumate (audio
  category feeds) moved from Phase 2 into M1, alongside OLX. Okazii (Cloudflare challenge), Vinted (DataDome)
  and Facebook (terms) stay capture-only, so the bookmarklet is the next milestone item. Retrospace (dealer
  prices) and Anuntul.ro (low volume) are registered as planned.
- **2026-11-17, sweep on command.** Added `retroradar sweep` and the "Run sweep now" button. Repeat sweeps stop
  at already-known listings; model searches run once per day.
- **2026-11-17, sources outside Romania.** The user asked for every marketplace that can be collected, in Romania
  and abroad. Re-checked: Vinted's robots.txt allows its catalog and it served plain requests, so it is automated
  (vinted.ro already includes buyable PL/CZ/HU/GR/HR items). Added Anuntul.ro, OLX.bg/.pl/.pt, Kleinanzeigen.de,
  Marktplaats.nl, 2dehands.be, Bazoš.cz/.sk, Aukro.cz, Bolha.com, ss.com, DBA.dk and Tori.fi. Not automated:
  Blocket (robots.txt requires written permission), Njuškalo, Okazii, Milanuncios, Skelbiu, Okidoki (bot
  protection), Sbazar and Vatera (robots.txt). Non-EU markets (UK, CH, NO, RS, UA) were left out: customs and
  import VAT would eat the margin.
  Rules: outside Romania, listings that say pickup only are hidden (structured delivery field first, then ad text
  in each language); comparables come from Romanian listings only; prices convert at the ECB's daily rates
  (BNR's XML feed no longer exists); up to four sites are swept side by side.
- **Plain CSS** (custom properties) instead of Tailwind: no build step.

## Context
A single-user, self-hosted buying assistant on a Raspberry Pi 4. It finds broken, undervalued, or repairable full-size
cassette decks and Sony Walkman DD/Pro units, primarily on OLX.ro. It verifies availability with evidence and estimates
the contribution margin for **resale in Romania** from comparables with explicit provenance. It ranks opportunities
with explanations and emails a Romania/Europe digest at 08:00 Europe/Bucharest. It must stay useful where automation
isn't permitted (browser capture, alert emails) and must never fabricate listings, prices, sales, or availability.

## 1. Decisions (locked)
| Topic | Decision |
|---|---|
| OLX access | One **morning sweep at 07:00** Europe/Bucharest; sequential, 4–6 s spacing, ≈100–150 requests; robots.txt obeyed (`/api/`, `*/rss/`, `*/ajax/` never touched); honest User-Agent; kill switch. "Recheck" is a manual single request. |
| Resale channel | **Romania only**. RO price levels, RO fees/shipping. |
| Catalog focus | **Full-size decks + Walkman DD/Pro** (MiniDisc and others are later data additions). |
| Hardware | Pi 4 4–8 GB, **USB SSD boot**, Pi OS Lite 64-bit (Bookworm), LAN + **Tailscale**, app login. |
| Deployment | **systemd-native** (no Docker), uv-managed venv. |
| Email | **Dedicated Gmail account**: SMTP (app password) sends the digest to the main address; IMAP reads forwarded alerts. |
| Language | **English UI/digest**; listing text stays original; seller-question and resale templates in **Romanian**. |
| AI | No AI in core. Image ID = **local Tesseract OCR first, Claude vision fallback on demand** with a hard monthly cap; works with no API key. |
| eBay | Not in scope now (production access is partner-gated). The adapter interface leaves room. eBay/Kleinanzeigen **saved-search emails** come in through IMAP ingestion. |

## 2. Final scope by phase
**Core (spec-required, across phases):** evidence-based availability, explainable score (Why / What could go wrong),
max-bid calculator, manual comps, source health, nightly backups, filters + presets, price history and price-drop
detection, digest dedupe/resurface, CSV export, separate demo DB.

| Phase | Contents |
|---|---|
| **1 MVP** | OLX daily adapter · **browser-capture bookmarklet** · URL import · catalog seed (decks + Walkman DD/Pro) · model ID with **misspelling + lot detection** · multilingual defect lexicon · **pickup distance from Bucharest** · availability state machine · FX (BNR/ECB) · comps (manual + observed asking) · valuation range · profit scenarios + EV + max bid · score + labels + reasons · UI: Dashboard, Deals (filters/sort/presets), Listing detail (Overview/Valuation/Profit/History/Notes), Watchlist (followed models + saved listings), Catalog editor, Sources health, Settings · 08:00 digest (RO/EU) · systemd deploy · backups |
| **2 Deal intelligence** | **Liquidity tracker** (days-on-market per model from own observations) · **Fault KB + repair checklists + tests + RO seller questions** (Repair tab) · **IMAP alert ingestion** (OLX, Publi24, eBay, Kleinanzeigen alert-email parsers) · Publi24/LaJumate category-page adapters · Retrospace dealer reference prices |
| **3 Business** | Purchase/repair **pipeline** (FOUND…SOLD + REJECTED/CANCELLED/UNREPAIRABLE/PARTED OUT/RETURNED) with costs, hours, parts · **Capital & expected-vs-actual dashboard** · **Donor/parts-unit finder** (mechanism-family matching) · **Restoration journal + printable test report** · **Romanian resale listing generator** (templated) |
| **4 Image ID** | Tesseract OCR on listing photos for brand-matched/unidentified candidates → Claude vision fallback (on-demand button + optional auto for high-potential), cached, monthly cap, results labeled "Possible identification (confidence)" |

Deferred / not doing: eBay API, Reverb, Kleinanzeigen/Marktplaats scraping, ntfy push, general Claude text assist,
headless browsers, any FB/Okazii/Vinted automation, ML ranking, seller reliability scoring, auto-messaging, image caching.

## 3. Architecture
Python 3.11+ · FastAPI + Jinja2 + HTMX · SQLite (WAL, `busy_timeout=5000`, `synchronous=NORMAL`, FK on) ·
SQLAlchemy 2 + Alembic · HTTPX + selectolax · Pydantic Settings · APScheduler 3 · rapidfuzz · bleach · premailer ·
Tailwind standalone CLI (built CSS committed) · uPlot · pytest. Later: pytesseract + Pillow (P4), anthropic SDK (P4, optional).

**Processes:** `retroradar-web` (uvicorn, 1 worker) and `retroradar-worker` (APScheduler + `job_requests` poller every 5 s).
They share one SQLite DB. The web does only short writes (marks, settings, captures, job requests). The worker writes
in short batched transactions. A hung adapter can't freeze the UI.

**Data flow**
```
OLX sweep · Bookmarklet capture · URL/CSV import · (P2) IMAP alerts · (P2) Publi24/LaJumate
        ▼  adapter: fetch → classify_response → RawListing + Evidence   [rate limiter · robots gate · circuit breaker · health]
Normalize (price, currency incl. "LEI"→RON, city, condition text) → content_hash
        ▼  upsert by (source, source_listing_id); observation row only on price/state/hash change
Identify (aliases, model regex normalization GX-F91/GXF91, rapidfuzz misspellings, lot detection) → confidence
Defects (RO with/without diacritics, EN, DE, FR, IT, ES, NL, PL lexicon) → symptom tags
Geo (offline RO locality table → km from home coords)
        ▼  (only new/changed listings, or when catalog/comps/settings change → inputs_hash)
Valuation (tiered comps) → Profit (3 scenarios + EV + max bid) → Score + labels + reasons
        ▼
Web UI (HTMX)          08:00 Digest (RO / EU)          Sources health
```

**Source adapter interface** (`sources/base.py`)
```python
class SourceAdapter(Protocol):
    key: str; region: Literal["RO","EU"]; capabilities: set[Capability]  # SEARCH, DETAIL, AVAILABILITY, IMPORT
    def search(self, spec: SearchSpec, stop_at: set[str]) -> Iterator[RawListing]
    def fetch_detail(self, ref: ListingRef) -> DetailResult          # RawListing | None + AvailabilityResult
    def classify_response(self, resp) -> AvailabilityResult          # state, http_status, evidence, method
```
Shared `http.py`: per-source min interval, robots.txt cache (24 h) gate, retries with jittered backoff for
timeouts/5xx only, a circuit breaker (N consecutive failures → source DEGRADED, then SUSPENDED until the next
scheduled run), and challenge/block detection (403/429/Cloudflare/DataDome markers → BLOCKED). All exceptions are
contained per adapter and per page, and recorded in `source_runs`.

**Availability states:** VERIFIED ACTIVE (source detail fetched with explicit active evidence: OLX
`__PRERENDERED_STATE__` `status:"active"`/`isActive:true`) · LIKELY ACTIVE (seen in source search results or a source
alert email at T) · USER-CAPTURED (bookmarklet at T) · UNVERIFIED (URL import, never fetched) · SOLD / EXPIRED /
REMOVED (explicit evidence: OLX 404 + `{"ad":{"statusCode":404}}`; recently deactivated OLX variants captured as
fixtures when first seen) · ACCESS BLOCKED (never overwrites the last real state) · UNKNOWN. HTTP 200 alone is never
active. Every check is stored in `availability_checks` (method, status, evidence snippet, timestamp).

**Valuation:** comparable tiers `confirmed_sale`, `completed_hidden_price` (price never used),
`asking_active` (observed), `disappeared_listing` (labeled outcome unknown, low weight), `reference` (dealer = ceiling),
`estimate` (never shown as a comp). Per model × condition tier (defective/untested/working/serviced): IQR outlier
removal → weighted median → asking→transaction discount (a configurable assumption, labeled) → P25/median/P75 +
confidence (N, dispersion, recency, tier mix). Below the threshold → **Insufficient data**.

**Profit:** landed = price·(1+fx_fee) + inbound_ship + import_costs; after_costs = parts + consumables + service +
outbound_ship + packaging + selling_fees + return_reserve + risk_reserve(difficulty);
margin per scenario; EV = p_success·margin_exp + (1−p_success)·(salvage − landed − sunk_parts);
max_bid = (resale_exp − after_costs − target_margin − inbound_ship − import_costs)/(1+fx_fee).
Labor shown separately; tax shown separately; "contribution margin", never "net profit". All inputs are editable per
listing with provenance.

**Score:** margin vs. target 22 · EV 13 · margin/h 10 · ROI 10 · repair success 15 · valuation confidence 10 ·
liquidity 8 (neutral until P2 tracker) · price vs. market 7 · availability freshness 5 · bounded preference boost ±10
from explicit likes/ignores. Gates: INSUFFICIENT DATA / HIGH RISK / LOW MARGIN, then EXCELLENT ≥80, PROMISING 65–79,
WORTH INVESTIGATING 50–64, else NOT RECOMMENDED. Score breakdown stored as JSON; the top contributors are shown.

## 4. Data model (SQLAlchemy + Alembic)
- **Sources:** `sources` (key, region, enabled, mode AUTO/CAPTURE_ONLY, health, last_success_at, next_run_at),
  `source_runs` (started/finished, requests, new, changed, errors JSON, status), `search_specs` (source, kind
  category/query, params, enabled, priority, last_seen_ids).
- **Listings:** `listings` (source, source_listing_id, canonical_url, original_url, title, description_clean, price,
  currency, price_ron, fx_rate_id, city, region, country, distance_km, posted_at, first_seen_at, last_seen_at,
  last_verified_at, availability_state, verification_method, shipping_available, is_lot, content_hash; UNIQUE(source,
  source_listing_id)), `listing_observations`, `availability_checks`, `listing_images` (url, position, thumb_path NULL).
- **Catalog:** `brands`, `models` (brand, name, variants, category, features JSON, mechanism_family, desirability,
  priority, followed, notes, verified flag), `model_aliases`, `misspellings`, `defect_terms` (lang, pattern, symptom,
  severity), `listing_identifications` (model_id, confidence, method, is_primary), `listing_defects`. P2:
  `model_faults` (symptom → cause, difficulty, parts, tools, tests, sources, verified), `seller_question_templates`.
- **Valuation & analysis:** `comparables` (model, tier, price, currency, date, condition, url, source, note, entered_by),
  `valuations` (model, condition tier, p25/median/p75 RON, n, confidence, computed_at), `analyses` (listing,
  scenarios JSON, ev, max_bid, score, label, breakdown JSON, inputs_hash, engine_version), `fx_rates` (date, source,
  currency, rate, fetched_at).
- **User:** `user_marks` (listing, saved/ignored/interesting/reviewed, note), `ignore_rules` (seller id/keyword),
  `filter_presets`, `settings` (key → JSON, typed via Pydantic).
- **Digest & jobs:** `digest_runs` (UNIQUE local_date, status, attempts, message_id, error, counts), `digest_items`
  (run, listing, section, price_at_send, score_at_send), `job_requests` (kind, payload, status, timestamps).
- **P3:** `pipeline_items`, `pipeline_events`, `pipeline_costs`, `journal_entries`, `test_measurements`, `attachments`.
  **P4:** `ai_usage` (month, tokens, cost), `image_reads` (listing_image, engine, text, model_guess, confidence).
- **Demo data** lives in a separate `demo.db`, selected with `RETRORADAR_DEMO=1` and shown with a permanent "DEMO" banner.

## 5. Background jobs (Europe/Bucharest via zoneinfo)
| When | Job | Notes |
|---|---|---|
| 07:00 | `morning_sweep` | OLX newest-first category feeds until reaching known IDs (cap pages/feed) → daily model/brand/defect query sweep (page 1) → detail re-verification of digest candidates + saved items (cap ≈50) → analyze → done. Soft deadline 07:50, hard stop 07:58. Missed (Pi off): runs on boot if before 11:00. |
| 08:00 | `send_digest` | Waits for the sweep to finish or reach its hard stop. Idempotent (below). Catch-up on boot until 12:00, 3 retries (5/15/45 min). |
| 13:30 + boot | `refresh_fx` | BNR `curs.bnr.ro/nbrfxrates.xml` → ECB fallback; flag rates older than 4 days as stale in the UI. |
| 03:30 | `backup` + `retention` | `sqlite3 .backup` → `/var/lib/retroradar/backups` (7 daily / 4 weekly) → rclone to the dedicated Google Drive; prune observations for listings gone > N days (keep listing + last state); weekly VACUUM/ANALYZE. |
| every 5 s | `job_requests` | Manual: run sweep, recheck one listing (1 request), resend/test digest, recompute analyses. |
| P2 every 15 min | `imap_ingest` | Gmail label `retroradar-alerts`; Message-ID dedupe; parsed links → LIKELY ACTIVE (from alert at T). |

APScheduler uses an in-memory store. Idempotency and catch-up live in our own tables (`digest_runs`, `source_runs`).
The worker unit has `After=time-sync.target network-online.target`.

## 6. Newsletter
- **Selection:** per region (RO: source country RO; EU: other), states ∈ {VERIFIED ACTIVE, LIKELY ACTIVE, USER-CAPTURED};
  UNVERIFIED excluded from Top (optional "uncertain" block if enabled). Sections: Top opportunities · New interesting
  · Significant price drops · Rare/new-to-catalog models. Thresholds: min score, min margin, max items, categories,
  countries.
- **Dedupe/resurface:** skip listings already in `digest_items` unless price dropped ≥ X% or ≥ Y RON, score rose ≥ Z,
  or state upgraded to VERIFIED (all configurable).
- **Idempotency:** `INSERT … ON CONFLICT(local_date) DO NOTHING` claims the day; state machine
  pending→sending→sent/failed. Deterministic `Message-ID <digest-YYYY-MM-DD@retroradar>`. A second run for a date
  already in `sent` is a no-op. Delivery history is shown in Sources/Settings.
- **Render:** Jinja → premailer (inline CSS), 600 px table layout, light theme for client compatibility, compact cards
  (thumbnail hot-linked from the source CDN, model, price orig + RON, source, defect, margin, score, "Verified 07:14",
  direct canonical link) + `text/plain` alternative. The header has a source-health line; the footer says
  "Estimates, not guarantees".
- **Empty days:** a short "no qualifying deals" report or a skip, per setting. Partial sources are noted, never hidden.
- **Transport:** `smtp.gmail.com:587` STARTTLS, app password from env.
- **Europe section in P1:** populated only by captures. It says so explicitly until P2 IMAP adds eBay/Kleinanzeigen alerts.

## 7. UI structure
- **Design tokens** (`frontend/input.css`): warm near-black background, graphite surfaces, aluminum neutrals, single
  amber accent; status colors reserved; Inter + JetBrains Mono (tabular numerals); dark primary, light via toggle.
- **Layout:** `base.html` (left rail desktop, bottom bar phone, top health strip, DEMO banner).
- **Partials/macros:** `listing_card`, `compact_row`, `state_pill` (state + "checked 07:14"), `score_meter`
  (10-segment), `price` (orig + RON + FX date), `kpi_tile`, `filter_panel` (sheet on mobile), `chips`, `comps_table`
  (tier badges), `profit_waterfall`, `reasons_list`, `price_chart` (uPlot), `timeline`, `empty_state` ("Insufficient
  data"), `health_badge`, `toast`.
- **Routes:** `/` dashboard · `/deals` (+ `/deals/results` HTMX partial, URL-encoded filters, presets) ·
  `/listing/{id}` (tabs) · `/watchlist` · `/catalog` (brands/models/aliases/keywords/defect terms, priorities) ·
  `/sources` (health, runs, run-now, disable) · `/settings` (General, Costs & fees, Scoring weights, Digest, Email,
  Backup) · `/capture` (bookmarklet landing + confirm) · `/import` (URL/CSV) · `/export.csv` · `/login`.
- **Actions** (`hx-post`, return the refreshed card): save, ignore, interesting, reviewed, recheck, add note, follow model.
  External links use `rel="noopener noreferrer"`, and `href` always comes from stored `canonical_url`.
- **Bookmarklet:** reads `location.href`, JSON-LD, OpenGraph meta and the selected text on the page the user is
  viewing, then opens `https://<pi-tailnet-name>/capture#<payload>` (top-level navigation, so no CORS/mixed-content
  issue). The capture page pre-fills a form; the user confirms; state = USER-CAPTURED. It also has a "Save as
  comparable" mode (e.g., eBay sold page → `confirmed_sale` or `completed_hidden_price`, user-chosen).
- Wireframes are as drafted in STEP 4 (dashboard, deals + filter panel, card, analysis tabs, watchlist, pipeline
  kanban (P3), settings tabs, sources health, digest).

## 8. Directory structure
```
tapeDealRadar/
  pyproject.toml  uv.lock  alembic.ini  .env.example  .gitignore  .pre-commit-config.yaml (gitleaks)  README.md
  src/retroradar/
    config.py  db.py  logging.py  timeutil.py  security.py
    models/        listing.py source.py catalog.py valuation.py digest.py user.py jobs.py (pipeline.py P3)
    sources/       base.py http.py robots.py registry.py capture.py url_import.py olx/{adapter,parse}.py
                   (P2: imap/ publi24/ lajumate/ retrospace/)
    pipeline/      normalize.py dedupe.py identify.py lots.py defects.py geo.py availability.py ingest.py
    valuation/     comps.py estimator.py fx.py
    profit/        engine.py maxbid.py
    scoring/       score.py labels.py explain.py
    digest/        select.py render.py send.py
    jobs/          worker.py sweep.py digest_job.py fx_job.py backup.py retention.py requests.py
    web/           app.py auth.py deps.py routes/*.py templates/{base.html,pages/,partials/} static/{css,js,img}
    (P4: vision/   ocr.py claude_fallback.py budget.py)
  catalog/         brands.yaml models_decks.yaml models_walkman.yaml defect_terms.yaml misspellings.yaml
                   lot_terms.yaml ro_localities.csv (GeoNames, CC-BY attribution)
  migrations/      versions/
  frontend/        input.css tailwind.config.js
  deploy/          retroradar-web.service retroradar-worker.service install.sh update.sh backup-offsite.sh ufw.sh
  scripts/         record_fixture.py seed_demo.py restore_backup.py
  tests/           unit/ integration/ fixtures/{olx,fx,email}/ conftest.py
```
The catalog seed YAML carries `verified: false` on any spec or price note not checked against a source. Seeded fault
entries are labeled "hypothesis".

## 9. Raspberry Pi deployment
Pi OS Lite 64-bit on a USB SSD; user `retroradar`; code in `/opt/retroradar`; data in `/var/lib/retroradar` (db,
backups, thumbs); secrets in `/etc/retroradar/retroradar.env` (root:retroradar 640). `install.sh` does: apt
(python3, sqlite3, rclone; tesseract in P4) → uv sync → `alembic upgrade head` → install units →
`systemctl enable --now`. `update.sh` does: git pull → uv sync → migrate → restart. The web binds port 8080; ufw allows
only the LAN subnet + `tailscale0`; optional `tailscale serve` for HTTPS. Logs go to journald (JSON) with a size cap.
Memory budget: web ≈120 MB, worker ≈150 MB (OCR spikes later ≈250 MB). Manual recovery: `restore_backup.py` +
README runbook.

## 10. Test strategy & acceptance criteria
pytest with recorded fixtures (sanitized of seller personal data, via `scripts/record_fixture.py`) and HTTPX
MockTransport. No live network in CI. Time is frozen with time-machine. Fake SMTP (aiosmtpd) and fake IMAP.

| # | Acceptance criterion | Test |
|---|---|---|
| 1 | OLX adapter collects real listings, or reports unavailability clearly | Integration on fixtures + one manual live run on the Pi (logged in source_runs) |
| 2 | Listings normalized and stored | Parse fixtures → DB assertions (price, currency, ID, URL, city) |
| 3 | Repeated collection creates no duplicates | Run ingest twice → same row count; observations unchanged |
| 4 | Price reduction detected | Two fixtures with differing price → observation + "price drop" flag |
| 5 | Unavailable listing never VERIFIED ACTIVE | 404 fixture → REMOVED; 200 without active marker → UNKNOWN |
| 6 | Block ≠ removal | 403/challenge fixture → ACCESS BLOCKED; prior state preserved; source DEGRADED |
| 7 | Cards link to the correct original URLs | Render card → `href == canonical_url`; no constructed URLs (grep test) |
| 8 | RO/EU filter separation | Filter queries on mixed data |
| 9 | Profit math correct | Golden-value tests for scenarios, EV, max bid, import costs |
| 10 | Sold vs. asking distinguished | Valuation with mixed tiers → tier labels; hidden-price comps excluded from price |
| 11 | Digest separates RO/EU | Render → section membership |
| 12 | 08:00 Bucharest incl. DST | Next-fire-time tests across the last Sunday of March/October transitions |
| 13 | No duplicate emails | Concurrent/repeated `send_digest` → exactly 1 SMTP message |
| 14 | Auto-start after reboot | Pi runbook check: `reboot` → both units active, digest catch-up works |
| 15 | UI usable when an adapter fails | Adapter raises → other jobs complete; dashboard shows failure banner |
| 16 | No secrets in repo | gitleaks pre-commit + test that `.env` is ignored |
| 17 | Fixtures/mocks offline | CI runs with network disabled |
| 18 | Unsupported sources visible | Sources page lists CAPTURE-ONLY sources with the reason |
| + | Robots gate blocks disallowed paths; rate limiter spacing; HTML/script sanitization; FX stale flag; UNVERIFIED excluded from Top; resurface rules; misspelling/lot detection cases; distance lookup with/without diacritics; Alembic upgrade from empty DB; backup → restore drill; bookmarklet payload validation | Unit/integration |

## 11. Milestones
| Milestone | Deliverable | Done when |
|---|---|---|
| **M0 Skeleton** | uv project, config/env, DB + Alembic, logging, login, base layout + design tokens, systemd units, demo DB, CI (pytest + gitleaks) | App boots locally with login; empty dashboard; tests green |
| **M1 Ingestion** | HTTP layer (robots, rate limit, breaker), OLX adapter + fixtures, normalize/upsert/observations, availability state machine, source_runs + Sources page, URL import, bookmarklet capture | Criteria 1–7, 15, 18 pass |
| **M2 Recognition** | Catalog seed YAML + loader + Catalog editor, model ID + misspellings + lots, defect lexicon, RO localities + distance | Identification test corpus passes; Catalog editable in UI |
| **M3 Economics** | FX job, comps (manual + observed asking), estimator, profit engine, max bid, score + labels + reasons, Costs/Weights settings | Criteria 9, 10 pass; detail page Valuation/Profit tabs |
| **M4 UI complete** | Dashboard sections, Deals filters/sort/presets, card actions, detail tabs incl. History chart, Watchlist, CSV export, mobile layouts | Manual UX review on desktop + phone; criterion 8 |
| **M5 Digest & deploy** | Morning sweep orchestration, digest render/send/idempotency/catch-up, backup + retention, install on Pi, Tailscale, ufw | Criteria 11–14, 16, 17; one week of real daily digests |
| P2.1–P2.4 | Liquidity tracker · Fault KB + Repair tab + seller questions · IMAP ingestion · Publi24/LaJumate/Retrospace adapters | Each behind a source/feature toggle with fixtures |
| P3.1–P3.4 | Pipeline · capital & expected-vs-actual · donor finder · journal/test report + RO resale generator | Realized-margin report from real items |
| P4 | OCR + Claude fallback with monthly cap | Budget-cap test; cached results; labels show "Possible identification" |

## 12. Operating costs
Electricity ≈3–5 W (a few RON/month) · Gmail, Tailscale (personal), GeoNames, BNR/ECB: free · Google Drive 15 GB on the
dedicated account for off-device backups: free · Claude fallback (P4): capped by setting (default e.g. $3/month; $0
without a key) · One-time: USB SSD.

## 13. Major risks & mitigations
| Risk | Mitigation |
|---|---|
| OLX HTML/JSON structure changes | Parser isolated in `olx/parse.py`, fixture-driven tests, health alert when 0 parsed / schema mismatch |
| OLX ToS (unverified) or blocking | Daily-only, polite, kill switch; capture/IMAP fallbacks; BLOCKED never corrupts listing states |
| Valuations thin early | "Insufficient data" honesty; bookmarklet comps from eBay sold pages; own sales feed back in P3 |
| Catalog/fault data unverified | `verified` flags, hypothesis labels, sources per entry; user curation UI |
| Europe section sparse in P1 | Stated in digest; IMAP alerts in P2 (can be moved into P1 if wanted) |
| SQLite lock contention | WAL + busy_timeout + short transactions + single scheduler process |
| Missed digest (outage) | Catch-up window, retries, delivery history visible |
| Scope creep | Phase gates; each phase usable on its own |

## 14. Verification (end-to-end)
1. Local: `uv run pytest` (offline), `uv run alembic upgrade head`, run web + worker, trigger "Run sweep now" →
   Sources page shows run stats; Deals shows real OLX listings with VERIFIED/LIKELY states and timestamps.
2. Open several cards → each lands on the actual OLX ad; recheck a known-removed ad → REMOVED with 404 evidence.
3. "Send test digest" → Gmail receives HTML + text; resend → no duplicate.
4. Pi: install, reboot, confirm units are active, check the 07:00 sweep and 08:00 digest over one week; run a restore drill from backup.
