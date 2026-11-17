#!/usr/bin/env bash
# First-time install on Raspberry Pi OS (64-bit). Safe to re-run.
# Usage (from a clone of the repo): sudo deploy/install.sh
set -euo pipefail

APP_DIR=/opt/retroradar
DATA_DIR=/var/lib/retroradar
ENV_DIR=/etc/retroradar
ENV_FILE=$ENV_DIR/retroradar.env
SRC_DIR=$(cd "$(dirname "$0")/.." && pwd)

if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi

echo "==> System packages"
apt-get update -qq
apt-get install -y -qq git rsync sqlite3 curl ca-certificates

echo "==> Service user and directories"
id retroradar &>/dev/null || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin retroradar
install -d -o retroradar -g retroradar -m 750 "$DATA_DIR" "$DATA_DIR/backups"
install -d -o root -g retroradar -m 750 "$ENV_DIR"

echo "==> Application code"
if [[ "$SRC_DIR" != "$APP_DIR" ]]; then
  rsync -a --delete --exclude .venv --exclude .python --exclude var --exclude .git "$SRC_DIR"/ "$APP_DIR"/
fi
chown -R retroradar:retroradar "$APP_DIR"

echo "==> uv + Python environment"
if ! command -v uv &>/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
fi
sudo -u retroradar env UV_PYTHON_INSTALL_DIR="$APP_DIR/.python" bash -c "cd $APP_DIR && uv sync --frozen --no-dev"

echo "==> Configuration"
if [[ ! -f "$ENV_FILE" ]]; then
  SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
  sed -e "s|^RETRORADAR_DATA_DIR=.*|RETRORADAR_DATA_DIR=$DATA_DIR|" \
      -e "s|^RETRORADAR_SECRET_KEY=.*|RETRORADAR_SECRET_KEY=$SECRET|" \
      -e "s|^RETRORADAR_HOST=.*|RETRORADAR_HOST=0.0.0.0|" \
      "$APP_DIR/.env.example" > "$ENV_FILE"
  chown root:retroradar "$ENV_FILE"; chmod 640 "$ENV_FILE"
  echo "    Created $ENV_FILE. Set the password hash before logging in:"
  echo "    sudo -u retroradar $APP_DIR/.venv/bin/retroradar hash-password"
fi

echo "==> Database migrations"
sudo -u retroradar bash -c "set -a; . $ENV_FILE; set +a; $APP_DIR/.venv/bin/retroradar migrate"

echo "==> systemd units"
install -m 644 "$APP_DIR/deploy/retroradar-web.service" "$APP_DIR/deploy/retroradar-worker.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now retroradar-web retroradar-worker
systemctl --no-pager --lines=0 status retroradar-web retroradar-worker || true

echo "Done. Open http://$(hostname -I | awk '{print $1}'):8080"
