#!/usr/bin/env bash
# trafficmap: start, stop and inspect the stack. Run from anywhere.
#
# Commands:
#   up       check .env and the logs, download GeoIP if missing, start
#   status   what is running (default)
#   stop     stop the containers, keep the data
#   geoip    download this month's DB-IP Lite files to ./geoip and restart
#            the log Alloy (run monthly from cron)
#   check    only the checks that `up` runs
set -euo pipefail
cd "$(dirname "$0")"

dc() { docker compose "$@"; }

env_value() {
  # Last assignment of $1 in .env, without quotes.
  sed -n "s/^$1=//p" .env | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

geoip() {
  # DB-IP Lite (CC BY 4.0) publishes a new file each month; early in the
  # month the new one may not exist yet, so fall back to the previous one.
  local dir=geoip name month tmp ok
  mkdir -p "$dir"
  for name in city asn; do
    ok=
    for month in "$(date -u +%Y-%m)" "$(date -u -d "$(date -u +%Y-%m-01) -1 month" +%Y-%m)"; do
      tmp=$(mktemp "$dir/.dbip-$name.XXXXXX")
      # Keep only a file that looks like a whole MaxMind DB: at least 1 MB,
      # with the metadata marker near its end.
      if curl -fsS --proto =https --max-time 300 "https://download.db-ip.com/free/dbip-$name-lite-$month.mmdb.gz" | gunzip >"$tmp" \
        && [ "$(stat -c %s "$tmp")" -ge 1000000 ] \
        && LC_ALL=C grep -aq $'\xab\xcd\xefMaxMind.com' < <(tail -c 131072 "$tmp"); then
        chmod 644 "$tmp"
        mv -f "$tmp" "$dir/dbip-$name-lite.mmdb"
        echo "geoip: dbip-$name-lite $month"
        ok=1
        break
      fi
      rm -f "$tmp"
    done
    [ -n "$ok" ] || { echo "geoip: could not download dbip-$name-lite" >&2; return 1; }
  done
}

readable_by_group() {
  # True when $1 is world-readable, or group-readable by gid $2.
  local mode gid
  mode=$(( 8#$(stat -c %a "$1") ))
  gid=$(stat -c %g "$1")
  (( mode & 8#004 )) || { [ "$gid" = "$2" ] && (( mode & 8#040 )); }
}

check() {
  local fail='' dir files gid f found
  [ -f .env ] || { echo 'No .env: cp .env.example .env and fill it in' >&2; return 2; }
  [ -n "$(env_value GRAFANA_ADMIN_PASSWORD)" ] || { echo 'Set GRAFANA_ADMIN_PASSWORD in .env (openssl rand -hex 16)' >&2; fail=1; }
  dir=$(env_value WEB_LOG_DIR)
  files=$(env_value WEB_LOG_FILES); files=${files:-access.log}
  gid=$(env_value LOG_GROUP_ID); gid=${gid:-4}
  if [ -z "$dir" ] || [ ! -d "$dir" ]; then
    echo "WEB_LOG_DIR '$dir' is not a directory on this host" >&2; fail=1
  else
    found=
    # eval: WEB_LOG_FILES may hold a {a,b} glob, which only eval expands;
    # .env is the operator's own file.
    for f in $(cd "$dir" && eval "ls -1d $files" 2>/dev/null); do
      found=1
      readable_by_group "$dir/$f" "$gid" || echo "warning: $dir/$f is not readable by group $gid; Alloy will not see it (Caddy: mode 0644 in the log output; Nginx: group adm)" >&2
    done
    [ -n "$found" ] || echo "warning: no file matches '$files' in $dir yet" >&2
  fi
  for f in /var/log/auth.log /var/log/fail2ban.log; do
    if [ -e "$f" ] && ! readable_by_group "$f" "$gid"; then
      echo "warning: $f is not readable by group $gid; its events will be missing" >&2
    fi
  done
  [ -z "$fail" ]
}

case "${1:-status}" in
  up)
    check
    if [ ! -s geoip/dbip-city-lite.mmdb ] || [ ! -s geoip/dbip-asn-lite.mmdb ]; then
      geoip
    fi
    dc up -d
    dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
    echo "Grafana: ssh -L $(env_value GRAFANA_PORT | sed 's/^$/3000/'):127.0.0.1:$(env_value GRAFANA_PORT | sed 's/^$/3000/') <this server>, then $(env_value GRAFANA_ROOT_URL | sed 's#^$#http://localhost:3000/#')"
    ;;
  check)
    check && echo 'check: ok'
    ;;
  status)
    dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
    ;;
  stop)
    dc stop
    ;;
  geoip)
    geoip
    if [ -n "$(dc ps -q alloy 2>/dev/null)" ]; then
      dc restart alloy
    fi
    ;;
  *)
    echo "Usage: $0 {up|status|stop|geoip|check}" >&2
    exit 2
    ;;
esac
