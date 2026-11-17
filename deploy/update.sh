#!/usr/bin/env bash
# Update an installed RetroRadar from a fresh clone/pull of the repo: sudo deploy/update.sh
set -euo pipefail

APP_DIR=/opt/retroradar
ENV_FILE=/etc/retroradar/retroradar.env
SRC_DIR=$(cd "$(dirname "$0")/.." && pwd)

if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi

if [[ "$SRC_DIR" != "$APP_DIR" ]]; then
  rsync -a --delete --exclude .venv --exclude .python --exclude var --exclude .git "$SRC_DIR"/ "$APP_DIR"/
fi
chown -R retroradar:retroradar "$APP_DIR"
sudo -u retroradar env UV_PYTHON_INSTALL_DIR="$APP_DIR/.python" bash -c "cd $APP_DIR && uv sync --frozen --no-dev"
sudo -u retroradar bash -c "set -a; . $ENV_FILE; set +a; $APP_DIR/.venv/bin/retroradar migrate"
install -m 644 "$APP_DIR/deploy/retroradar-web.service" "$APP_DIR/deploy/retroradar-worker.service" /etc/systemd/system/
systemctl daemon-reload
systemctl restart retroradar-web retroradar-worker
echo "Updated and restarted."
