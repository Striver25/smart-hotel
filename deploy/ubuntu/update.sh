#!/usr/bin/env bash
# iVision StaySuite: update to the latest version.  sudo bash /opt/staysuite/smart-hotel/deploy/ubuntu/update.sh
# Backs up first, fetches the code, installs packages, restarts (database changes run at start-up), checks health.
set -euo pipefail
STAYSUITE_HOME="${STAYSUITE_HOME:-/opt/staysuite}"; CODE="$STAYSUITE_HOME/smart-hotel"; PY="$STAYSUITE_HOME/venv/bin/python"
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
echo "==> Backup before updating"
(cd "$STAYSUITE_HOME/backup" && runuser -u staysuite -- "$PY" "$CODE/ops/backup.py")
before=$(runuser -u staysuite -- git -C "$CODE" rev-parse --short HEAD)
echo "==> Fetching the code"
runuser -u staysuite -- git -C "$CODE" pull --ff-only
after=$(runuser -u staysuite -- git -C "$CODE" rev-parse --short HEAD)
echo "==> Python packages"
runuser -u staysuite -- "$PY" -m pip install -q -r "$CODE/pms/requirements.txt" -r "$CODE/ledger/requirements.txt" -r "$CODE/staysuite-connect/requirements.txt" \
  -r "$CODE/staysuite-room/requirements.txt"
echo "==> Database changes and new standard records (stores, ledger accounts and mappings)"
(cd "$CODE/pms" && runuser -u staysuite -- "$PY" -m app.seed >/dev/null)
(cd "$CODE/ledger" && runuser -u staysuite -- "$PY" -m staysuite_ledger.seed >/dev/null)
for unit in staysuite-pms.service staysuite-ledger.service staysuite-backup.service staysuite-backup.timer staysuite-report.service \
            staysuite-report.timer staysuite-connect.service staysuite-connect-sweep.service staysuite-connect-sweep.timer \
            staysuite-room.service staysuite-channex.service staysuite-channex.timer; do
  sed "s#/opt/staysuite#$STAYSUITE_HOME#g" "$CODE/deploy/linux/$unit" > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now staysuite-report.timer staysuite-channex.timer >/dev/null 2>&1 || true
echo "==> Restarting"
systemctl restart staysuite-pms staysuite-ledger
PORTS="8000 8100"
if systemctl is-enabled --quiet staysuite-connect 2>/dev/null; then       # guest Wi-Fi is on
  systemctl restart staysuite-connect; PORTS="$PORTS 8080"
fi
if systemctl is-enabled --quiet staysuite-room 2>/dev/null; then          # smart rooms are on
  systemctl restart staysuite-room; PORTS="$PORTS 8090"
fi
for port in $PORTS; do
  for i in $(seq 30); do curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break; sleep 1; done
  curl -fsS "http://127.0.0.1:$port/health" >/dev/null || { echo "Port $port is not healthy: journalctl -u staysuite-pms -u staysuite-ledger -u staysuite-connect -u staysuite-room -n 50"; exit 1; }
done
echo "Updated $before -> $after. All systems healthy."
echo "To go back: sudo runuser -u staysuite -- git -C $CODE checkout $before && sudo systemctl restart staysuite-pms staysuite-ledger staysuite-connect staysuite-room"
