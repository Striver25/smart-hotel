#!/usr/bin/env bash
# Zuma Rock: update to the latest version.  sudo bash /opt/zuma/smart-hotel/deploy/ubuntu/update.sh
# Backs up first, fetches the code, installs packages, restarts (database changes run at start-up), checks health.
set -euo pipefail
ZUMA_HOME="${ZUMA_HOME:-/opt/zuma}"; CODE="$ZUMA_HOME/smart-hotel"; PY="$ZUMA_HOME/venv/bin/python"
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
echo "==> Backup before updating"
(cd "$ZUMA_HOME/backup" && runuser -u zuma -- "$PY" "$CODE/ops/backup.py")
before=$(runuser -u zuma -- git -C "$CODE" rev-parse --short HEAD)
echo "==> Fetching the code"
runuser -u zuma -- git -C "$CODE" pull --ff-only
after=$(runuser -u zuma -- git -C "$CODE" rev-parse --short HEAD)
echo "==> Python packages"
runuser -u zuma -- "$PY" -m pip install -q -r "$CODE/pms/requirements.txt" -r "$CODE/ledger/requirements.txt" -r "$CODE/zuma-connect/requirements.txt"
echo "==> Database changes and new standard records (stores, ledger accounts and mappings)"
(cd "$CODE/pms" && runuser -u zuma -- "$PY" -m app.seed >/dev/null)
(cd "$CODE/ledger" && runuser -u zuma -- "$PY" -m zuma_ledger.seed >/dev/null)
for unit in zuma-pms.service zuma-ledger.service zuma-backup.service zuma-backup.timer zuma-report.service zuma-report.timer; do
  sed "s#/opt/zuma#$ZUMA_HOME#g" "$CODE/deploy/linux/$unit" > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now zuma-report.timer >/dev/null 2>&1 || true
echo "==> Restarting"
systemctl restart zuma-pms zuma-ledger
for port in 8000 8100; do
  for i in $(seq 30); do curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break; sleep 1; done
  curl -fsS "http://127.0.0.1:$port/health" >/dev/null || { echo "Port $port is not healthy: journalctl -u zuma-pms -u zuma-ledger -n 50"; exit 1; }
done
echo "Updated $before -> $after. Both systems healthy."
echo "To go back: sudo runuser -u zuma -- git -C $CODE checkout $before && sudo systemctl restart zuma-pms zuma-ledger"
