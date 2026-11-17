# RetroRadar

A self-hosted, single-user buying assistant for vintage audio. It finds broken, undervalued and repairable
cassette decks and Walkmans, verifies honestly whether each listing is still available, estimates the
contribution margin for resale in Romania, and emails a digest every morning at 08:00 (Europe/Bucharest).

Designed to run 24/7 on a Raspberry Pi 4. The full product plan, decisions and milestones are in
[docs/PLAN.md](docs/PLAN.md).

**Status: milestone M0 (skeleton).** Login, dashboard and sources shells, database and migrations, background
worker with a UI → worker job queue, deployment units. No marketplace collection yet; that starts in M1.

## Principles
- Never invent listings, prices, sales or availability. Show "Insufficient data" instead.
- Use only permitted access: official APIs, or low-frequency fetching of pages robots.txt allows.
  No CAPTCHA bypassing, proxies or stealth. Sources that can't be automated are listed as capture-only.
- Failures are visible: source health and worker status are always shown.

## Development (Windows, macOS or Linux)
Requires [uv](https://docs.astral.sh/uv/). uv installs the pinned Python (3.12) automatically.

```sh
uv sync                                   # install dependencies
cp .env.example .env                      # then edit it:
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"   # → RETRORADAR_SECRET_KEY
uv run retroradar hash-password           # → RETRORADAR_PASSWORD_HASH
uv run retroradar migrate                 # create/upgrade the database in ./var
uv run retroradar web                     # http://127.0.0.1:8080
uv run retroradar worker                  # in a second terminal
uv run pytest                             # offline test suite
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
