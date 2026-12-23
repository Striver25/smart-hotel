#!/usr/bin/env bash
# iVision StaySuite: install the PMS, StaySuite Ledger, StaySuite Connect (guest Wi-Fi), HTTPS and nightly backups
# on a fresh Ubuntu Server 24.04 LTS.
#
#   curl -fsSL https://raw.githubusercontent.com/Striver25/smart-hotel/main/deploy/ubuntu/install.sh -o install.sh
#   sudo bash install.sh
#
# Safe to run again: it keeps existing passwords, settings and data, and only fills in what is missing.
# Optional settings (put before the command, e.g.  sudo BACKUP_OFFSITE_DIR=/mnt/nas/staysuite bash install.sh):
#   HOTEL_NAME, HOTEL_PLACE             the hotel's name and town, e.g. HOTEL_NAME="Zuma Rock Resort" HOTEL_PLACE="Suleja, Niger State, Nigeria"
#   EDITION                             plan bought: essentials, professional or resort (default resort)
#   WIFI_SSID                           guest Wi-Fi network name (default GUEST-WIFI)
#   PMS_HOST, LEDGER_HOST, GUEST_HOST   names staff and guests use   (pms/accounts/guest.hotel.internal)
#                                       Not .local names: iPhones and Macs cannot open those. For a test before DNS is
#                                       ready, GUEST_HOST can be the server's IP address, e.g. GUEST_HOST=192.168.1.50
#   BACKUP_OFFSITE_DIR                  second copy of backups: a mounted NAS share or disk (strongly recommended)
#   SKIP_FIREWALL=1                     do not change the firewall (ufw)
#
# Guest Wi-Fi: StaySuite Connect is always installed, but stays off until the router is ready. To switch it on, put the
# router's API password in /etc/staysuite-connect.env (ZC_ROUTER_PASSWORD=...), save the router's certificate as
# /etc/staysuite-connect/router-ca.pem, and run this script again. See docs/WIFI-ROUTER.md.
#
# Smart rooms: StaySuite Room is always installed but stays off. To try it without hardware (simulated devices in
# three rooms):  sudo SMART_ROOM=sim bash install.sh    With Zigbee2MQTT installed:  sudo SMART_ROOM=mqtt bash install.sh
# Switch off again:  sudo SMART_ROOM=off bash install.sh    See docs/SMART-ROOM.md.
set -euo pipefail
shopt -s inherit_errexit          # a failure inside $(...) stops the script too

STAYSUITE_HOME="${STAYSUITE_HOME:-/opt/staysuite}"
REPO_URL="${REPO_URL:-https://github.com/Striver25/smart-hotel.git}"
BRANCH="${BRANCH:-main}"
# Names given on the command line are remembered in $STAYSUITE_HOME/install.conf for the next run.
INSTALL_CONF="${STAYSUITE_HOME:-/opt/staysuite}/install.conf"
saved() { [ -f "$INSTALL_CONF" ] && grep -E "^$1=" "$INSTALL_CONF" | head -1 | cut -d= -f2- || true; }
PMS_HOST="${PMS_HOST:-$(saved PMS_HOST)}";       PMS_HOST="${PMS_HOST:-pms.hotel.internal}"
LEDGER_HOST="${LEDGER_HOST:-$(saved LEDGER_HOST)}"; LEDGER_HOST="${LEDGER_HOST:-accounts.hotel.internal}"
GUEST_HOST="${GUEST_HOST:-$(saved GUEST_HOST)}";   GUEST_HOST="${GUEST_HOST:-guest.hotel.internal}"
BACKUP_OFFSITE_DIR="${BACKUP_OFFSITE_DIR:-}"
DB_PORT="${DB_PORT:-5432}"
# For testing this script outside a real server only:
SKIP_APT="${SKIP_APT:-0}"; SKIP_SYSTEMD="${SKIP_SYSTEMD:-0}"; SKIP_FIREWALL="${SKIP_FIREWALL:-0}"
PG_ADMIN_ARGS="${PG_ADMIN_ARGS:-}"

CODE="$STAYSUITE_HOME/smart-hotel"; VENV="$STAYSUITE_HOME/venv"; PY="$VENV/bin/python"
LOGINS=/root/staysuite-first-logins.txt

say()  { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mNOTE: %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }
secret() { openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c "${1:-48}"; }
as_staysuite() { runuser -u staysuite -- "$@"; }
psql_admin() { runuser -u postgres -- psql $PG_ADMIN_ARGS -v ON_ERROR_STOP=1 -tA "$@"; }
envget() { [ -f "$1" ] && grep -E "^$2=" "$1" | head -1 | cut -d= -f2- || true; }

[ "$(id -u)" = 0 ] || die "Run with sudo: sudo bash install.sh"
grep -q 'VERSION_ID="24.04"' /etc/os-release || warn "This script is written for Ubuntu 24.04 LTS; continuing anyway"

# 1. Packages ------------------------------------------------------------------------------------------
if [ "$SKIP_APT" != 1 ]; then
  say "1/9 Installing PostgreSQL 16, Python, Caddy and the Proxmox guest agent"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q postgresql python3-venv python3-dev git curl openssl caddy qemu-guest-agent ufw
  systemctl enable --now postgresql qemu-guest-agent >/dev/null 2>&1 || true
fi

# 2. Service account and folders --------------------------------------------------------------------------
say "2/9 Creating the staysuite service account and folders under $STAYSUITE_HOME"
id staysuite >/dev/null 2>&1 || useradd --system --home-dir "$STAYSUITE_HOME" --shell /usr/sbin/nologin staysuite
install -d -o staysuite -g staysuite -m 750 "$STAYSUITE_HOME" "$STAYSUITE_HOME/backup" "$STAYSUITE_HOME/backups" "$STAYSUITE_HOME/connect" \
  "$STAYSUITE_HOME/room"
install -d -o root -g staysuite -m 750 /etc/staysuite-connect
[ -n "$BACKUP_OFFSITE_DIR" ] && install -d -o staysuite -g staysuite "$BACKUP_OFFSITE_DIR"

# 3. Code ---------------------------------------------------------------------------------------------------
say "3/9 Getting the code from $REPO_URL ($BRANCH)"
if [ -d "$CODE/.git" ]; then
  as_staysuite git -C "$CODE" pull --ff-only
else
  as_staysuite git clone --branch "$BRANCH" "$REPO_URL" "$CODE"
fi

# 4. Python packages -------------------------------------------------------------------------------------------
say "4/9 Installing Python packages"
[ -x "$PY" ] || as_staysuite python3 -m venv "$VENV"
as_staysuite "$PY" -m pip install -q --upgrade pip
as_staysuite "$PY" -m pip install -q -r "$CODE/pms/requirements.txt" -r "$CODE/ledger/requirements.txt" -r "$CODE/staysuite-connect/requirements.txt" \
  -r "$CODE/staysuite-room/requirements.txt"

# 5. Databases and settings ---------------------------------------------------------------------------------------
say "5/9 Databases and settings"
if ! psql_admin -c "SELECT 1" >/dev/null 2>&1; then
  systemctl start postgresql 2>/dev/null || pg_ctlcluster 16 main start 2>/dev/null || true
  for i in $(seq 20); do psql_admin -c "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
fi
psql_admin -c "SELECT 1" >/dev/null || die "PostgreSQL is not answering: check  sudo systemctl status postgresql"
db_password() {  # $1 role, $2 existing password (may be empty), $3 "nodb" = no database -> prints the password
  local role=$1 pw=${2:-} has_role has_db
  [ -n "$pw" ] || pw=$(secret 32)
  has_role=$(psql_admin -c "SELECT count(*) FROM pg_roles WHERE rolname='$role'")
  if [ "$has_role" = 1 ]; then
    psql_admin -c "ALTER ROLE $role WITH LOGIN PASSWORD '$pw'" >/dev/null
  else
    psql_admin -c "CREATE ROLE $role WITH LOGIN PASSWORD '$pw'" >/dev/null
  fi
  if [ "${3:-}" != nodb ]; then
    has_db=$(psql_admin -c "SELECT count(*) FROM pg_database WHERE datname='$role'")
    [ "$has_db" = 1 ] || psql_admin -c "CREATE DATABASE $role OWNER $role" >/dev/null
  fi
  echo "$pw"
}
PMS_ENV="$CODE/pms/.env"; LEDGER_ENV="$CODE/ledger/.env"; BACKUP_ENV="$STAYSUITE_HOME/backup/.env"
url_pw() { envget "$1" "$2" | sed -n 's#.*://[^:]*:\([^@]*\)@.*#\1#p'; }
PMS_DB_PW=$(db_password staysuite_pms "$(url_pw "$PMS_ENV" PMS_DATABASE_URL)")
LEDGER_DB_PW=$(db_password staysuite_ledger "$(url_pw "$LEDGER_ENV" LEDGER_DATABASE_URL)")
PMS_URL="postgresql+psycopg://staysuite_pms:$PMS_DB_PW@127.0.0.1:$DB_PORT/staysuite_pms"
LEDGER_URL="postgresql+psycopg://staysuite_ledger:$LEDGER_DB_PW@127.0.0.1:$DB_PORT/staysuite_ledger"
RESTORE_PW=$(db_password staysuite_restore "$(url_pw "$BACKUP_ENV" RESTORE_TEST_URL)" nodb)
psql_admin -c "ALTER ROLE staysuite_restore CREATEDB" >/dev/null       # only for the monthly restore test
RESTORE_URL="postgresql://staysuite_restore:$RESTORE_PW@127.0.0.1:$DB_PORT"
HMS_KEY=$(envget "$LEDGER_ENV" LEDGER_HMS_API_KEY); HMS_KEY=${HMS_KEY:-$(secret 32)}
HMS_SECRET=$(envget "$LEDGER_ENV" LEDGER_HMS_SECRET); HMS_SECRET=${HMS_SECRET:-$(secret 48)}

printf 'PMS_HOST=%s\nLEDGER_HOST=%s\nGUEST_HOST=%s\n' "$PMS_HOST" "$LEDGER_HOST" "$GUEST_HOST" > "$INSTALL_CONF"
for h in "$PMS_HOST" "$LEDGER_HOST" "$GUEST_HOST"; do
  case "$h" in *.local) warn "$h ends in .local: iPhones and Macs cannot open it. Use .internal or a real domain instead";; esac
done

write_env() {  # $1 file; the rest are KEY=VALUE lines. Existing values win, so manual changes survive.
  local file=$1; shift
  touch "$file"
  for kv in "$@"; do
    local key=${kv%%=*}
    grep -qE "^$key=" "$file" || echo "$kv" >> "$file"
  done
  chown staysuite:staysuite "$file"; chmod 600 "$file"
}
setenv() {  # $1 file, $2 key, $3 value: replace the line, or add it
  if grep -qE "^$2=" "$1" 2>/dev/null; then sed -i "s#^$2=.*#$2=$3#" "$1"; else echo "$2=$3" >> "$1"; fi
}
# StaySuite Connect (guest Wi-Fi). Shared keys link it to the PMS; empty ones are filled in.
CONNECT_ENV=/etc/staysuite-connect.env
WIFI_HOOK=$(envget "$CONNECT_ENV" ZC_WEBHOOK_SECRET); WIFI_HOOK=${WIFI_HOOK:-$(secret 48)}
WIFI_KEY=$(envget "$CONNECT_ENV" ZC_STAFF_API_KEY); WIFI_KEY=${WIFI_KEY:-$(secret 32)}
write_env "$CONNECT_ENV" "ZC_ROUTER_URL=https://10.10.0.1" "ZC_ROUTER_USER=staysuite-connect" "ZC_ROUTER_PASSWORD=" \
  "ZC_ROUTER_CA_FILE=/etc/staysuite-connect/router-ca.pem" "ZC_HOTSPOT_SERVER=hs-guest" "ZC_HOTSPOT_DNS=10.20.0.1" \
  "ZC_DB_PATH=$STAYSUITE_HOME/connect/staysuite_connect.db" "ZC_TZ=Africa/Lagos" "ZC_CHECKOUT_HOUR=12" "ZC_GRACE_HOURS=2" \
  "ZC_SSID=${WIFI_SSID:-GUEST-WIFI}" "ZC_HOTEL_NAME=${HOTEL_NAME:-My Hotel}" "ZC_CODE_ONLY=1" "ZC_CODE_LENGTH=8"
setenv "$CONNECT_ENV" ZC_WEBHOOK_SECRET "$WIFI_HOOK"; setenv "$CONNECT_ENV" ZC_STAFF_API_KEY "$WIFI_KEY"
# On only when the router's password is in the file: until then the PMS runs without Wi-Fi codes.
WIFI_ON=0; [ -n "$(envget "$CONNECT_ENV" ZC_ROUTER_PASSWORD)" ] && WIFI_ON=1
[ "$WIFI_ON" = 1 ] && [ ! -f "$(envget "$CONNECT_ENV" ZC_ROUTER_CA_FILE)" ] && \
  warn "Router certificate $(envget "$CONNECT_ENV" ZC_ROUTER_CA_FILE) is missing: Wi-Fi codes will fail until it is there"
# StaySuite Room (smart rooms). Off until SMART_ROOM=sim (simulated devices) or SMART_ROOM=mqtt (Zigbee2MQTT).
ROOM_ENV=/etc/staysuite-room.env
ROOM_HOOK=$(envget "$ROOM_ENV" RM_WEBHOOK_SECRET); ROOM_HOOK=${ROOM_HOOK:-$(secret 48)}
ROOM_KEY=$(envget "$ROOM_ENV" RM_STAFF_API_KEY); ROOM_KEY=${ROOM_KEY:-$(secret 32)}
write_env "$ROOM_ENV" "RM_BUS=off" "RM_MQTT_HOST=127.0.0.1" "RM_MQTT_PORT=1883" "RM_MQTT_USER=" "RM_MQTT_PASSWORD=" \
  "RM_BASE_TOPIC=zigbee2mqtt" "RM_SIM_ROOMS=" "RM_DB_PATH=$STAYSUITE_HOME/room/staysuite_room.db" "RM_TZ=Africa/Lagos" \
  "RM_CHECKOUT_HOUR=12" "RM_GRACE_HOURS=2" "RM_WELCOME_SETPOINT=24" "RM_ECO_SETPOINT=27" "RM_AWAY_MINUTES=10" \
  "RM_DOOR_OPEN_MINUTES=2"
setenv "$ROOM_ENV" RM_WEBHOOK_SECRET "$ROOM_HOOK"; setenv "$ROOM_ENV" RM_STAFF_API_KEY "$ROOM_KEY"
case "${SMART_ROOM:-}" in
  "") ;;
  off|sim|mqtt) setenv "$ROOM_ENV" RM_BUS "$SMART_ROOM" ;;
  *) die "SMART_ROOM must be off, sim or mqtt" ;;
esac
ROOM_BUS=$(envget "$ROOM_ENV" RM_BUS); ROOM_ON=0
case "$ROOM_BUS" in sim|mqtt) ROOM_ON=1 ;; esac
sed -i "s#^PMS_DATABASE_URL=.*#PMS_DATABASE_URL=$PMS_URL#" "$PMS_ENV" 2>/dev/null || true
sed -i "s#^LEDGER_DATABASE_URL=.*#LEDGER_DATABASE_URL=$LEDGER_URL#" "$LEDGER_ENV" 2>/dev/null || true
write_env "$PMS_ENV" "PMS_DATABASE_URL=$PMS_URL" "PMS_SECRET_KEY=$(secret)" "PMS_SECURE_COOKIES=1" "PMS_TZ=Africa/Lagos" \
  "PMS_HOTEL_NAME=${HOTEL_NAME:-My Hotel}" "PMS_HOTEL_PLACE=${HOTEL_PLACE:-}" "PMS_EDITION=${EDITION:-resort}" "PMS_CASHIER_SHIFTS=1" "PMS_GUEST_APP_URL=https://$GUEST_HOST" "PMS_WIFI_SSID=${WIFI_SSID:-GUEST-WIFI}" \
  "PMS_WIFI_URL=" "PMS_LEDGER_URL=http://127.0.0.1:8100" "PMS_LEDGER_API_KEY=$HMS_KEY" "PMS_LEDGER_SECRET=$HMS_SECRET"
setenv "$PMS_ENV" PMS_GUEST_APP_URL "https://$GUEST_HOST"     # always the name Caddy serves the guest app on
[ -n "$BACKUP_OFFSITE_DIR" ] && setenv "$BACKUP_ENV" BACKUP_OFFSITE_DIR "$BACKUP_OFFSITE_DIR" 2>/dev/null || true
setenv "$PMS_ENV" PMS_WIFI_URL "$( [ "$WIFI_ON" = 1 ] && echo http://127.0.0.1:8080 )"
setenv "$PMS_ENV" PMS_WIFI_WEBHOOK_SECRET "$WIFI_HOOK"; setenv "$PMS_ENV" PMS_WIFI_STAFF_KEY "$WIFI_KEY"
setenv "$PMS_ENV" PMS_ROOM_URL "$( [ "$ROOM_ON" = 1 ] && echo http://127.0.0.1:8090 )"
setenv "$PMS_ENV" PMS_ROOM_WEBHOOK_SECRET "$ROOM_HOOK"; setenv "$PMS_ENV" PMS_ROOM_STAFF_KEY "$ROOM_KEY"
# Channel manager (Channex): off until the key and property ID from channex.io are filled in. See docs/CHANNEX.md.
write_env "$PMS_ENV" "PMS_CHANNEX_URL=https://staging.channex.io/api/v1" "PMS_CHANNEX_API_KEY=" "PMS_CHANNEX_PROPERTY_ID=" \
  "PMS_CHANNEX_DAYS=500"
write_env "$LEDGER_ENV" "LEDGER_DATABASE_URL=$LEDGER_URL" "LEDGER_SECRET_KEY=$(secret)" "LEDGER_SECURE_COOKIES=1" \
  "LEDGER_TZ=Africa/Lagos" "LEDGER_COMPANY_NAME=${HOTEL_NAME:-My Hotel}" "LEDGER_HMS_API_KEY=$HMS_KEY" "LEDGER_HMS_SECRET=$HMS_SECRET"
sed -i "s#^PMS_DATABASE_URL=.*#PMS_DATABASE_URL=$PMS_URL#; s#^LEDGER_DATABASE_URL=.*#LEDGER_DATABASE_URL=$LEDGER_URL#; s#^RESTORE_TEST_URL=.*#RESTORE_TEST_URL=$RESTORE_URL#" "$BACKUP_ENV" 2>/dev/null || true
write_env "$BACKUP_ENV" "PMS_DATABASE_URL=$PMS_URL" "LEDGER_DATABASE_URL=$LEDGER_URL" "BACKUP_DIR=$STAYSUITE_HOME/backups" \
  "BACKUP_KEEP_DAYS=30" "BACKUP_OFFSITE_DIR=$BACKUP_OFFSITE_DIR" "RESTORE_TEST_URL=$RESTORE_URL" \
  "ZC_DB_PATH=$STAYSUITE_HOME/connect/staysuite_connect.db" "RM_DB_PATH=$STAYSUITE_HOME/room/staysuite_room.db"

# 6. Tables, rooms and first accounts ------------------------------------------------------------------------------
say "6/9 Creating tables, loading the room list and the first accounts"
(cd "$CODE/pms" && as_staysuite "$PY" -m app.migrate)
(cd "$CODE/ledger" && as_staysuite "$PY" -m staysuite_ledger.migrate)
if [ ! -f "$STAYSUITE_HOME/.first-accounts-made" ]; then
  PMS_ADMIN_PW=$(secret 16); FC_PW=$(secret 16)
  (cd "$CODE/pms" && as_staysuite "$PY" -m app.seed --admin-user itadmin --admin-password "$PMS_ADMIN_PW")
  (cd "$CODE/ledger" && as_staysuite "$PY" -m staysuite_ledger.seed --admin-user fc --admin-password "$FC_PW")
  umask 077
  cat > "$LOGINS" <<EOF
StaySuite first logins (created $(date '+%d %b %Y %H:%M')). Change both passwords at first sign-in, then delete this file.
PMS          https://$PMS_HOST       user: itadmin   password: $PMS_ADMIN_PW
StaySuite Ledger  https://$LEDGER_HOST   user: fc        password: $FC_PW
EOF
  touch "$STAYSUITE_HOME/.first-accounts-made"
else
  (cd "$CODE/pms" && as_staysuite "$PY" -m app.seed >/dev/null)
  (cd "$CODE/ledger" && as_staysuite "$PY" -m staysuite_ledger.seed >/dev/null)
fi
if [ "$ROOM_BUS" = sim ] && [ -z "$(envget "$ROOM_ENV" RM_SIM_ROOMS)" ]; then   # simulate the first three rooms
  SIM=$(psql_admin -d staysuite_pms -c "SELECT string_agg(number, ',' ORDER BY id) FROM (SELECT id, number FROM rooms ORDER BY id LIMIT 3) t")
  setenv "$ROOM_ENV" RM_SIM_ROOMS "$SIM"
fi

# 7. Services ----------------------------------------------------------------------------------------------------
say "7/9 Installing the services"
if [ "$SKIP_SYSTEMD" != 1 ]; then
  for unit in staysuite-pms.service staysuite-ledger.service staysuite-backup.service staysuite-backup.timer staysuite-report.service \
              staysuite-report.timer staysuite-connect.service staysuite-connect-sweep.service staysuite-connect-sweep.timer \
              staysuite-room.service staysuite-channex.service staysuite-channex.timer; do
    sed "s#/opt/staysuite#$STAYSUITE_HOME#g" "$CODE/deploy/linux/$unit" > "/etc/systemd/system/$unit"
  done
  systemctl daemon-reload
  systemctl enable staysuite-pms staysuite-ledger staysuite-backup.timer staysuite-report.timer staysuite-channex.timer >/dev/null
  if [ "$WIFI_ON" = 1 ]; then
    systemctl enable staysuite-connect staysuite-connect-sweep.timer >/dev/null
    systemctl restart staysuite-connect; systemctl start staysuite-connect-sweep.timer
  else
    systemctl disable --now staysuite-connect staysuite-connect-sweep.timer >/dev/null 2>&1 || true
  fi
  if [ "$ROOM_ON" = 1 ]; then
    systemctl enable staysuite-room >/dev/null; systemctl restart staysuite-room
  else
    systemctl disable --now staysuite-room >/dev/null 2>&1 || true
  fi
  systemctl restart staysuite-pms staysuite-ledger
  systemctl start staysuite-backup.timer staysuite-report.timer staysuite-channex.timer
else
  warn "SKIP_SYSTEMD=1: starting the servers directly (testing only)"
  (cd "$CODE/pms" && nohup runuser -u staysuite -- "$VENV/bin/uvicorn" app.main:create_app --factory --host 127.0.0.1 --port 8000 >"$STAYSUITE_HOME/pms.log" 2>&1 &)
  (cd "$CODE/ledger" && nohup runuser -u staysuite -- "$VENV/bin/uvicorn" staysuite_ledger.main:create_app --factory --host 127.0.0.1 --port 8100 >"$STAYSUITE_HOME/ledger.log" 2>&1 &)
  [ "$ROOM_ON" = 1 ] && (set -a; . "$ROOM_ENV"; cd "$CODE/staysuite-room" && nohup runuser -u staysuite -- "$VENV/bin/uvicorn" staysuite_room.main:create_app --factory --host 127.0.0.1 --port 8090 >"$STAYSUITE_HOME/room.log" 2>&1 &)
fi

# 8. HTTPS and firewall -------------------------------------------------------------------------------------------
say "8/9 HTTPS (Caddy) and firewall"
CADDYFILE=/etc/caddy/Caddyfile
[ "$SKIP_SYSTEMD" = 1 ] && CADDYFILE="$STAYSUITE_HOME/Caddyfile"
sed "s#pms.hotel.internal#$PMS_HOST#; s#accounts.hotel.internal#$LEDGER_HOST#; s#guest.hotel.internal#$GUEST_HOST#" \
  "$CODE/deploy/Caddyfile" > "$CADDYFILE"
# Test mode (GUEST_HOST is an IP address): phones can't use a hosts file, so staff also get the PMS at
# https://<IP>:8443 and the finance team the Ledger at https://<IP>:8444 until the router's DNS is set up.
# Rerun with a name as GUEST_HOST to remove them.
STAFF_TEST_URL=""; LEDGER_TEST_URL=""
if [[ "$GUEST_HOST" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  STAFF_TEST_URL="https://$GUEST_HOST:8443"; LEDGER_TEST_URL="https://$GUEST_HOST:8444"
  printf '\n# Staff on phones before DNS (test only)\n%s:8443 {\n\ttls internal\n\treverse_proxy 127.0.0.1:8000\n}\n' \
    "$GUEST_HOST" >> "$CADDYFILE"
  printf '\n# Accounts app on phones before DNS (test only)\n%s:8444 {\n\ttls internal\n\treverse_proxy 127.0.0.1:8100\n}\n' \
    "$GUEST_HOST" >> "$CADDYFILE"
fi
# Staff app installer kit (iPhone profile, Windows zip, Android certificate) on plain HTTP, port 8081, so a device
# can fetch the certificate before it trusts the server. It holds nothing secret (docs/STAFF-APP.md).
STAFF_KIT=/var/www/staysuite-staff
printf '\n# Staff app installer page: phones and PCs fetch the certificate and icons here\nhttp://:8081 {\n\troot * %s\n\t@profile path *.mobileconfig\n\theader @profile Content-Type application/x-apple-aspen-config\n\t@cert path *.crt\n\theader @cert Content-Type application/x-x509-ca-cert\n\tfile_server\n}\n' \
  "$STAFF_KIT" >> "$CADDYFILE"
if command -v caddy >/dev/null; then
  caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1 || die "Caddyfile is not valid: caddy validate --config $CADDYFILE"
  if [ "$SKIP_SYSTEMD" != 1 ]; then
    systemctl enable caddy >/dev/null; systemctl restart caddy
    for i in $(seq 20); do [ -f /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt ] && break; sleep 1; done
    cp /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt "$STAYSUITE_HOME/staysuite-root.crt" 2>/dev/null \
      || warn "Caddy's root certificate is not there yet; run this script again in a minute"
  fi
fi
STAFF_APP_URL="${STAFF_TEST_URL:-https://$PMS_HOST}"
LEDGER_APP_URL="${LEDGER_TEST_URL:-https://$LEDGER_HOST}"
if [ -f "$STAYSUITE_HOME/staysuite-root.crt" ]; then
  [ "$SKIP_SYSTEMD" = 1 ] && STAFF_KIT="$STAYSUITE_HOME/staff-kit"
  install -d -m 755 "$STAFF_KIT"
  python3 "$CODE/ops/staff_app_kit.py" --cert "$STAYSUITE_HOME/staysuite-root.crt" --url "$STAFF_APP_URL" \
    --ledger-url "$LEDGER_APP_URL" --hotel "$(envget "$PMS_ENV" PMS_HOTEL_NAME)" --out "$STAFF_KIT" | sed 's/^/  /' || warn "The staff app installer page was not built"
  chmod -R a+rX "$STAFF_KIT"
fi
if [ "$SKIP_FIREWALL" != 1 ] && command -v ufw >/dev/null; then
  ufw allow OpenSSH >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
  for p in 8443 8444; do      # test-mode staff and accounts apps
    if [ -n "$STAFF_TEST_URL" ]; then ufw allow $p/tcp >/dev/null; else ufw delete allow $p/tcp >/dev/null 2>&1 || true; fi
  done
  ufw allow 8081/tcp >/dev/null      # staff app installer page
  ufw default deny incoming >/dev/null; ufw --force enable >/dev/null
fi

# 9. Check, back up, prove the backup restores ---------------------------------------------------------------------
say "9/9 Checking the servers, taking the first backup and testing that it restores"
ok=1
PORTS="8000 8100"; [ "$WIFI_ON" = 1 ] && [ "$SKIP_SYSTEMD" != 1 ] && PORTS="$PORTS 8080"
[ "$ROOM_ON" = 1 ] && PORTS="$PORTS 8090"
for port in $PORTS; do
  for i in $(seq 30); do curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break; sleep 1; done
  if curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then echo "  port $port: healthy"; else echo "  port $port: NOT answering"; ok=0; fi
done
if [ "$WIFI_ON" = 1 ] && [ "$SKIP_SYSTEMD" != 1 ]; then
  echo "  Router check (read-only):"
  systemd-run --pipe --wait --quiet -p User=staysuite -p EnvironmentFile="$CONNECT_ENV" \
    --working-directory="$CODE/staysuite-connect" "$PY" -m staysuite_connect.check --read-only | sed 's/^/    /' \
    || warn "The router is not ready for StaySuite yet; the PMS works without Wi-Fi codes until it is (docs/WIFI-ROUTER.md)"
fi
(cd "$STAYSUITE_HOME/backup" && as_staysuite "$PY" "$CODE/ops/backup.py" && as_staysuite "$PY" "$CODE/ops/backup.py" --test) || ok=0

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
cat <<EOF

========================================================================================================
 StaySuite is installed on this server ($IP)
   PMS            https://$PMS_HOST
   StaySuite Ledger    https://$LEDGER_HOST
   Guest app      https://$GUEST_HOST
$( [ -n "$STAFF_TEST_URL" ] && echo "   Staff phones   $STAFF_TEST_URL   (test only, until the router's DNS is set up)" )
$( [ -n "$LEDGER_TEST_URL" ] && echo "   Accounts app   $LEDGER_TEST_URL   (finance phones, test only, until the router's DNS is set up)" )
   Staff app      http://$IP:8081   install page for the staff and accounts apps: open it on each device
   First logins   $LOGINS   (read it with: sudo cat $LOGINS)
   Guest Wi-Fi    $( [ "$WIFI_ON" = 1 ] && echo "ON: StaySuite Connect is linked to the router at $(envget "$CONNECT_ENV" ZC_ROUTER_URL)" \
                     || echo "OFF until the router is ready: set ZC_ROUTER_PASSWORD in $CONNECT_ENV, then run this script again" )
   Smart rooms    $( case "$ROOM_BUS" in sim) echo "SIMULATOR: rooms $(envget "$ROOM_ENV" RM_SIM_ROOMS) have simulated devices (testing)";;
                     mqtt) echo "ON: Zigbee2MQTT on $(envget "$ROOM_ENV" RM_MQTT_HOST):$(envget "$ROOM_ENV" RM_MQTT_PORT)";;
                     *) echo "OFF (try it with simulated devices: sudo SMART_ROOM=sim bash install.sh)";; esac )
 Still to do:
   1. DNS on the MikroTik (management network):
        /ip dns static add name=$PMS_HOST address=$IP
        /ip dns static add name=$LEDGER_HOST address=$IP
$( [[ "$GUEST_HOST" =~ ^[0-9.]+$ ]] || echo "        /ip dns static add name=$GUEST_HOST address=$IP" )
   2. On every staff phone, tablet and PC open http://$IP:8081 and follow the steps: it installs the
      certificate and the StaySuite icon (iPhone profile, Windows installer, Android steps)
   3. $( [ -n "$BACKUP_OFFSITE_DIR" ] && echo "Off-site backups go to $BACKUP_OFFSITE_DIR" || echo "Set an off-site backup folder: sudo BACKUP_OFFSITE_DIR=/mnt/nas/staysuite bash install.sh" )
   4. Turn on Proxmox backups of this VM (snapshot mode, nightly)
 Updates later:  sudo bash $CODE/deploy/ubuntu/update.sh
========================================================================================================
EOF
[ "$ok" = 1 ] || die "Something did not pass; read the messages above (logs: journalctl -u staysuite-pms -u staysuite-ledger)"
