# RetroRadar

A self-hosted, single-user buying assistant for vintage audio. It finds broken, undervalued and repairable
cassette decks and Walkmans, verifies honestly whether each listing is still available, estimates the
contribution margin for resale in Romania, and emails a digest every morning at 08:00 (Europe/Bucharest).

Designed to run 24/7 on a Raspberry Pi 4. The full product plan, decisions and milestones are in
[docs/PLAN.md](docs/PLAN.md).

**Status: milestone M1 (collection), running locally.** Collects from OLX.ro, Publi24.ro and LaJumate.ro,
tracks price changes and verifies availability on each ad's own page. Dashboard, Deals (filters) and Sources
pages. Next: browser capture for Okazii/Vinted/Facebook, model recognition, then valuations. The Raspberry Pi
deployment and the 08:00 newsletter come after that.

## Principles
- Never invent listings, prices, sales or availability. Show "Insufficient data" instead.
- Use only permitted access: official APIs, or low-frequency fetching of pages robots.txt allows.
  No CAPTCHA bypassing, proxies or stealth. Sources that can't be automated are listed as capture-only.
- Failures are visible: source health and worker status are always shown.

## Marketplaces
| Source | How | Notes |
|---|---|---|
| OLX.ro | automated | Radio-casetofon + Playere & Receivere feeds (newest first), plus ~27 model/keyword searches once a day |
| Publi24.ro | automated | Audio-Video category feed (robots.txt forbids its keyword search) |
| LaJumate.ro | automated | Audio Hi-Fi + Home Cinema & Audio feeds (robots.txt forbids its search) |
| Okazii, Vinted, Facebook Marketplace | capture only | Anti-bot protection or terms forbid automation; browser capture is next |
| eBay, Kleinanzeigen, Leboncoin, … | capture only / planned | See the Sources page for the reason per site |

Requests go one at a time, 4–6 s apart, with an honest User-Agent, and only to paths robots.txt allows.

## Run it locally (Windows, macOS or Linux)
Requires [uv](https://docs.astral.sh/uv/). uv installs the pinned Python (3.12) automatically.

One-time setup:
```sh
uv sync                                   # install dependencies
cp .env.example .env                      # then edit it:
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"   # → RETRORADAR_SECRET_KEY
uv run retroradar hash-password           # → RETRORADAR_PASSWORD_HASH (or RETRORADAR_AUTH=0: no login, localhost only)
uv run retroradar migrate                 # create/upgrade the database in ./var
```

Every time:
```sh
uv run retroradar web                     # terminal 1 → http://127.0.0.1:8080
uv run retroradar worker                  # terminal 2: runs "Run sweep now" requests and the 07:00 sweep
```

Collect on command, either way:
- **In the app:** Sources (or Dashboard) → **Run sweep now**. Progress and results show on the page.
- **In a terminal:** `uv run retroradar sweep`. Prints progress as it goes. Options:
  `--source olx` (repeatable), `--daily` / `--no-daily` (force or skip the once-a-day model searches),
  `--no-verify`, `--verify-cap 25`.

A sweep stops reading a feed as soon as a page brings nothing new, so running it again soon after costs only a
few requests. The first sweep of each day also runs the model searches. If the worker wasn't running at 07:00,
it catches up when started before 11:00. `uv run retroradar recheck <id>` re-checks one listing.

```sh
uv run pytest                             # offline test suite (recorded pages, no network)
```

Demo mode (`RETRORADAR_DEMO=1`) uses a separate `demo.db` and shows a DEMO banner, so sample data can never
mix with real listings.

After changing models: `uv run retroradar makemigration "describe change"`, then review the file in
`src/retroradar/migrations/versions/`. The test suite fails if models and migrations drift apart.

## Raspberry Pi deployment
Pi OS Lite 64-bit (Bookworm), preferably booted from a USB SSD.

```sh
git clone https://github.com/cristiangabriel88/tapeDealRadar.git && cd tapeDealRadar
sudo deploy/install.sh                                         # user, dirs, venv, env file, migrations, systemd
sudo -u retroradar /opt/retroradar/.venv/bin/retroradar hash-password
sudoedit /etc/retroradar/retroradar.env                         # paste the hash
sudo systemctl restart retroradar-web retroradar-worker
```

Updates: `git pull && sudo deploy/update.sh`. Logs: `journalctl -u retroradar-web -u retroradar-worker -f`.
Both services start automatically after a reboot. Data lives in `/var/lib/retroradar`; secrets in
`/etc/retroradar/retroradar.env` (mode 640, never in the repo).

## Layout
```
src/retroradar/   config, db, models, jobs (worker), web (FastAPI + Jinja + HTMX), migrations
tests/            unit + integration (offline)
deploy/           systemd units, install/update scripts
docs/PLAN.md      approved plan
```
