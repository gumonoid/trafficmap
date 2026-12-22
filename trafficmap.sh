#!/usr/bin/env bash
# trafficmap: start, stop and inspect the stack. Run from anywhere.
#
# Commands:
#   init     find the web server's logs and write .env (first time)
#   up       check .env and the logs, download GeoIP if missing, start
#   status   what is running (default)
#   stop     stop the containers, keep the data
#   geoip    download this month's DB-IP Lite files to ./geoip and restart
#            the log Alloy (run monthly from cron)
#   check    only the checks that `up` runs
#   test     send a test alert and a test digest to every channel in .env
#   cron     add the GeoIP update and the daily digest to your crontab
#            (cron --remove takes them out)
#   demo     the stack on 6 hours of generated traffic, at
#            http://localhost:3001, beside a real one (demo stop removes it)
#   digest   a plain-words summary of the last 24 hours; with --send, also
#            to the channels set in .env (Telegram gets it from the bot,
#            when the bot runs)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

env_value() {
  # Last assignment of $1 in .env, without quotes.
  [ -f .env ] || return 0
  sed -n "s/^$1=//p" .env | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

bot_enabled() {
  # The Telegram bot runs when a token is set, unless TELEGRAM_BOT=off.
  [ -n "$(env_value TELEGRAM_BOT_TOKEN)" ] && [ "$(env_value TELEGRAM_BOT)" != off ]
}

email_enabled() {
  # Mail goes out when a server, a sender and a recipient are set.
  [ -n "$(env_value SMTP_HOST)" ] && [ -n "$(env_value SMTP_FROM)" ] && [ -n "$(env_value EMAIL_TO)" ]
}

system_lang() {
  # The language of the system's locale (cron has no locale of its own).
  sed -n -E 's/^(LC_ALL|LC_MESSAGES|LANG)="?([a-zA-Z]+).*/\2/p' /etc/default/locale /etc/locale.conf 2>/dev/null | head -n 1
}

locale_lang() {
  # The language of this session's locale (over SSH it is usually the one of
  # your own computer), else the system's. For init only: a digest from cron
  # and one by hand must not differ.
  local v
  for v in "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}"; do
    case $v in '' | C | C.* | POSIX) ;; *) echo "${v%%[_.@]*}"; return 0 ;; esac
  done
  system_lang
}

ui_lang() {
  # en or ru, for the digest, the alert texts and the bot's first start:
  # TRAFFICMAP_LANG in .env, else BOT_LANG (older .env files), else the
  # system's locale.
  local l
  l=$(env_value TRAFFICMAP_LANG)
  [ -n "$l" ] || l=$(env_value BOT_LANG)
  [ -n "$l" ] || l=$(system_lang)
  case $l in ru*) echo ru ;; *) echo en ;; esac
}

grafana_url() {
  # The address you open Grafana at, ending in a slash.
  local u
  u=$(env_value GRAFANA_ROOT_URL)
  u=${u:-http://localhost:3000/}
  echo "${u%/}/"
}

dc() {
  local profiles=''
  bot_enabled && profiles=bot
  SERVER_NAME=${SERVER_NAME:-$(env_value SERVER_NAME)}
  # The host's UTC offset in minutes (+0300 -> 180), for the bot's clock.
  BOT_TZ_OFFSET_MIN=$(date +%z | awk '{ s = substr($0, 1, 1) == "-" ? -1 : 1; print s * (substr($0, 2, 2) * 60 + substr($0, 4, 2)) }') \
    SERVER_NAME=${SERVER_NAME:-$(hostname)} BOT_LANG=$(ui_lang) COMPOSE_PROFILES=$profiles docker compose "$@"
}

bot_secret() {
  # Grafana sends the alerts to the bot with this; made once, kept in .env.
  if [ -z "$(env_value BOT_WEBHOOK_SECRET)" ]; then
    printf '\n# Made by trafficmap.sh: Grafana uses it to send alerts to the bot.\nBOT_WEBHOOK_SECRET=%s\n' \
      "$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')" >>.env
  fi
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

metric_sum() {
  # Sum of one Prometheus metric in the text on stdin.
  awk -v m="$1" '$1 ~ "^"m"([{]|$)" { s += $NF } END { printf "%.0f", s }'
}

log_files() {
  # "<path on this host><tab><path in the log Alloy>" for each log there is.
  local dir files f
  dir=$(env_value WEB_LOG_DIR)
  files=$(env_value WEB_LOG_FILES); files=${files:-access.log}
  if [ -n "$dir" ] && [ -d "$dir" ]; then
    # eval: as in check, for a {a,b} glob.
    for f in $(cd "$dir" && eval "ls -1d $files" 2>/dev/null); do
      printf '%s\t%s\n' "$dir/$f" "/logs/web/$f"
    done
  fi
  for f in auth.log fail2ban.log crowdsec.log; do
    [ -f "/var/log/$f" ] && printf '%s\t%s\n' "/var/log/$f" "/host/var/log/$f"
  done
  return 0
}

log_bytes() {
  # Bytes in the logs Alloy reads, as this host sees them.
  local h c total=0
  while IFS=$'\t' read -r h c; do
    total=$((total + $(stat -c %s "$h" 2>/dev/null || echo 0)))
  done < <(log_files)
  echo "$total"
}

unreadable_logs() {
  # Like log_files, for the logs with data that the log Alloy ($1) cannot
  # open: it runs as its own user with the group LOG_GROUP_ID, which
  # `test -r` there checks exactly (ACLs and directory modes included).
  local h c
  docker exec "$1" test -e / 2>/dev/null || return 0
  while IFS=$'\t' read -r h c; do
    [ -s "$h" ] || continue
    docker exec "$1" test -r "$c" 2>/dev/null || printf '%s\t%s\n' "$h" "$c"
  done < <(log_files)
}

catch_up() {
  # On a first start Alloy reads the existing logs from the start. Wait until
  # it has read them, then make Loki flush: lines older than a few hours are
  # only found once they are on disk.
  local id metrics read size i
  id=$(dc ps -q alloy)
  [ -n "$id" ] || return 0
  # Empty or missing logs: nothing to wait for (Alloy would report 0 bytes
  # until the 10 minutes below run out).
  [ "$(log_bytes)" -gt 0 ] || return 0
  # Logs Alloy cannot open: say so now. When it can open none, there is
  # nothing to wait for either.
  local bad gid skip
  bad=$(unreadable_logs "$id")
  # Alloy reports the size of a file it cannot open, and never reads it:
  # leave those out of the sums below.
  skip=$(cut -f2 <<<"$bad" | sed 's/.*/path="&"/')
  if [ -n "$bad" ]; then
    gid=$(env_value LOG_GROUP_ID); gid=${gid:-4}
    echo "error: Alloy cannot read these logs, so their events will be missing:" >&2
    cut -f1 <<<"$bad" | sed 's/^/  /' >&2
    echo "  Make them readable by group $gid (Caddy: mode 0644 in its log output; Nginx and auth.log: group adm)," >&2
    echo "  or set LOG_GROUP_ID in .env to their group; then run ./trafficmap.sh up again." >&2
    [ "$(log_bytes)" -gt "$(cut -f1 <<<"$bad" | xargs -r -d '\n' stat -c %s | awk '{ s += $1 } END { print s + 0 }')" ] || return 0
  fi
  echo -n 'Reading the existing logs'
  for i in $(seq 1 120); do
    metrics=$(docker run --rm --network "container:$id" busybox:1.37 wget -qO- http://127.0.0.1:12345/metrics 2>/dev/null || true)
    [ -z "$skip" ] || metrics=$(grep -vF -f <(printf '%s\n' "$skip") <<<"$metrics" || true)
    read=$(metric_sum loki_source_file_read_bytes_total <<<"$metrics")
    size=$(metric_sum loki_source_file_file_bytes_total <<<"$metrics")
    if [ -n "$metrics" ] && [ "${size:-0}" -gt 0 ] && [ "$read" -ge "$size" ]; then
      echo " done ($(( size / 1024 )) KiB)"
      sleep 5
      docker run --rm --network trafficmap_trafficmap busybox:1.37 wget -qO- --post-data '' http://loki:3100/flush >/dev/null 2>&1 || true
      return 0
    fi
    [ "$i" = 1 ] || echo -n .
    sleep 5
  done
  echo ' still reading; older events appear within the hour'
}

# shellcheck disable=SC2016 # $VAR is for Grafana to expand, not the shell
write_alerting() {
  # Grafana's alert rules plus the notification channels set in .env. The
  # file names only the channels; their secrets stay in Grafana's env.
  local dir=${1:-state/alerting} f n=0 lang resolved
  f=$dir/notify.yaml
  mkdir -p "$dir"
  lang=$(ui_lang)
  if [ "$lang" = ru ]; then
    # The rules' summaries in Russian, by rule uid, from the file the bot
    # reads too. The rule titles stay: silences and the bot go by them.
    awk -F '\t' 'NR == FNR { if ($0 !~ /^#/ && NF >= 4) ru[$2] = grafana_text($4); next }
      match($0, /- uid: [a-z0-9-]+/) { uid = substr($0, RSTART + 7, RLENGTH - 7) }
      (uid in ru) && match($0, /^ +summary: /) { print substr($0, 1, RLENGTH) ru[uid]; next }
      { print }
      # {label} -> {{ $labels.label }}, {A} -> the rounded value of query A;
      # then a YAML double-quoted string.
      function grafana_text(t,   out, k) {
        out = ""
        while (match(t, /\{[A-Za-z_]+\}/)) {
          k = substr(t, RSTART + 1, RLENGTH - 2)
          out = out substr(t, 1, RSTART - 1) (k ~ /^[A-Z]$/ ? "{{ printf \"%.0f\" $values." k ".Value }}" : "{{ $labels." k " }}")
          t = substr(t, RSTART + RLENGTH)
        }
        out = out t
        gsub(/\\/, "\\\\", out); gsub(/"/, "\\\"", out)
        return "\"" out "\""
      }' config/i18n/alerts.ru.tsv config/grafana/alerting/rules.yaml >"$dir/rules.yaml"
    resolved='Решено'
  else
    cp config/grafana/alerting/rules.yaml "$dir/rules.yaml"
    resolved='Resolved'
  fi
  {
    echo 'apiVersion: 1'
    echo 'templates:'
    echo '  - orgId: 1'
    echo '    name: trafficmap'
    echo '    template: |'
    echo '      {{ define "tm.text" }}{{ range .Alerts.Firing }}🔴 {{ .Annotations.summary }}'
    echo "      {{ end }}{{ range .Alerts.Resolved }}✅ $resolved: {{ .Annotations.summary }}"
    # .ExternalURL is GRAFANA_ROOT_URL, with a slash at the end.
    echo '      {{ end }}Grafana: {{ .ExternalURL }}d/{{ if or (eq .CommonLabels.alertname "Disk almost full") (eq .CommonLabels.alertname "Memory almost full") }}trafficmap-server{{ else }}trafficmap-traffic{{ end }}{{ end }}'
    echo '      {{ define "tm.title" }}trafficmap: {{ template "tm.name" .CommonLabels.alertname }}{{ end }}'
    if [ "$lang" = ru ]; then
      awk -F '\t' '$0 !~ /^#/ && NF >= 4 { printf "%s eq . \"%s\" }}%s", (n++ ? "{{ else if" : "{{ if"), $1, $3 }
        BEGIN { printf "      {{ define \"tm.name\" }}" }
        END { print (n ? "{{ else }}{{ . }}{{ end }}" : "{{ . }}") "{{ end }}" }' config/i18n/alerts.ru.tsv
    else
      echo '      {{ define "tm.name" }}{{ . }}{{ end }}'
    fi
  } >"$f.tmp"
  {
    echo 'contactPoints:'
    echo '  - orgId: 1'
    echo '    name: trafficmap'
    echo '    receivers:'
    if bot_enabled && [ -n "$(env_value TELEGRAM_CHAT_ID)" ]; then
      # The bot posts the alerts itself, with buttons to mute them.
      n=$((n + 1))
      printf '      - uid: tm-bot\n        type: webhook\n        settings:\n          url: http://bot:8080/alert\n          authorization_scheme: Bearer\n          authorization_credentials: "$BOT_WEBHOOK_SECRET"\n'
    elif ! bot_enabled && [ -n "$(env_value TELEGRAM_BOT_TOKEN)" ] && [ -n "$(env_value TELEGRAM_CHAT_ID)" ]; then
      n=$((n + 1))
      # The chat ID is not a secret, and Grafana would turn an expanded
      # number into a number, which its Telegram settings refuse.
      printf '      - uid: tm-telegram\n        type: telegram\n        settings:\n          bottoken: "$TELEGRAM_BOT_TOKEN"\n          chatid: "%s"\n          message: %s\n' "$(env_value TELEGRAM_CHAT_ID | cut -d, -f1 | tr -cd '0-9@_a-zA-Z-')" "'{{ template \"tm.text\" . }}'"
    fi
    if [ -n "$(env_value DISCORD_WEBHOOK_URL)" ]; then
      n=$((n + 1))
      printf '      - uid: tm-discord\n        type: discord\n        settings:\n          url: "$DISCORD_WEBHOOK_URL"\n          title: %s\n          message: %s\n' "'{{ template \"tm.title\" . }}'" "'{{ template \"tm.text\" . }}'"
    fi
    if [ -n "$(env_value SLACK_WEBHOOK_URL)" ]; then
      n=$((n + 1))
      printf '      - uid: tm-slack\n        type: slack\n        settings:\n          url: "$SLACK_WEBHOOK_URL"\n          title: %s\n          text: %s\n' "'{{ template \"tm.title\" . }}'" "'{{ template \"tm.text\" . }}'"
    fi
    if [ -n "$(env_value NOTIFY_WEBHOOK_URL)" ]; then
      n=$((n + 1))
      printf '      - uid: tm-webhook\n        type: webhook\n        settings:\n          url: "$NOTIFY_WEBHOOK_URL"\n'
    fi
    if email_enabled; then
      case $(env_value SMTP_HOST) in
        *:[0-9]*) ;;
        *) echo 'alerts: SMTP_HOST needs a port, for example smtp.example.com:587' >&2 ;;
      esac
      n=$((n + 1))
      # Grafana's server settings (GF_SMTP_*) hold the mail server and its
      # password; the addresses are not secret.
      printf '      - uid: tm-email\n        type: email\n        settings:\n          addresses: "%s"\n          singleEmail: true\n          subject: %s\n          message: %s\n' \
        "$(env_value EMAIL_TO | tr ',' ';' | tr -cd 'A-Za-z0-9@._+;-')" "'{{ template \"tm.title\" . }}'" "'{{ template \"tm.text\" . }}'"
    fi
    echo 'policies:'
    echo '  - orgId: 1'
    echo '    receiver: trafficmap'
    echo '    group_by: [alertname]'
    echo '    group_wait: 30s'
    echo '    group_interval: 5m'
    echo '    repeat_interval: 12h'
  } >"$f.channels"
  if [ "$n" -gt 0 ]; then
    cat "$f.channels" >>"$f.tmp"
    echo "alerts: $n notification channel(s)"
  else
    echo 'alerts: no channel set in .env; alerts show in Grafana only'
  fi
  rm -f "$f.channels"
  mv -f "$f.tmp" "$f"
}

urlencode() {
  local s=$1 i c out=''
  for ((i = 0; i < ${#s}; i++)); do
    c=${s:i:1}
    case $c in
      [a-zA-Z0-9.~_-]) out+=$c ;;
      *) printf -v c '%%%02X' "'$c"; out+=$c ;;
    esac
  done
  printf '%s' "$out"
}

query() {
  # query loki|prometheus '<expr>': the JSON answer of an instant query.
  local host=$1 port=3100 path=/loki/api/v1/query
  [ "$host" = prometheus ] && { port=9090; path=/api/v1/query; }
  docker run --rm --network trafficmap_trafficmap busybox:1.37 \
    wget -qO- "http://$host:$port$path?query=$(urlencode "$2")" 2>/dev/null || true
}

scalar() {
  # The number in a one-series answer, rounded; 0 when there is none.
  local v
  v=$(query "$@" | grep -o '"value":\[[^]]*\]' | head -n 1 | sed 's/.*,"\([^"]*\)"\]/\1/')
  printf '%.0f' "${v:-0}" 2>/dev/null || printf 0
}

by_label() {
  # "label value, label value" for a `sum by (label)` answer, biggest first.
  local label=$1; shift
  # No series (no logins today, say) is no error.
  query "$@" | { grep -o "\"$label\":\"[^\"]*\"[^}]*},\"value\":\[[^]]*\]" || true; } \
    | sed "s/^\"$label\":\"\([^\"]*\)\".*,\"\([^\"]*\)\"\]$/\2 \1/" \
    | sort -rn | head -n 5 | awk '{ printf "%s%s (%s)", (NR > 1 ? ", " : ""), $2, $1 }'
}

digest() {
  local exposed attacks top ssh banned logins visits errors p95 disk mem ms
  exposed=$(by_label uri loki 'sum by (uri) (count_over_time({job="web", category="exposed"} | json uri="request.uri" [24h]))')
  attacks=$(scalar loki 'sum(count_over_time({job="web", category=~"web_probe|proxy|command|download_link"} [24h]))')
  top=$(by_label country loki 'sum by (country) (count_over_time({job="web", category=~"web_probe|proxy|command|download_link"} [24h]))')
  ssh=$(scalar loki 'sum(count_over_time({job="ssh", category=~"ssh_bruteforce|ssh_silent|ssh_garbage"} [24h]))')
  banned=$(scalar loki 'sum(count_over_time({category=~"ssh_banned|crowdsec_ban"} [24h]))')
  logins=$(by_label ip loki 'sum by (ip) (count_over_time({job="ssh", category="ssh_login"} [24h]))')
  visits=$(scalar loki 'sum(count_over_time({job="web", category="visit"} [24h]))')
  errors=$(scalar loki 'sum(count_over_time({job="web", category=~"visit|bot"} | json status="status" | status >= 500 [24h]))')
  p95=$(query loki 'quantile_over_time(0.95, {job="web", category="visit"} | json duration="duration" | unwrap duration | __error__="" [24h])' \
    | grep -o '"value":\[[^]]*\]' | head -n 1 | sed 's/.*,"\([^"]*\)"\]/\1/')
  disk=$(scalar prometheus '100 * (1 - max(node_filesystem_avail_bytes{mountpoint="/"}) / max(node_filesystem_size_bytes{mountpoint="/"}))')
  mem=$(scalar prometheus '100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))')
  if [ "$(ui_lang)" = ru ]; then
    ms=$(awk -v v="${p95:-0}" 'BEGIN { if (v + 0 < 0.001) printf "<1 мс"; else if (v + 0 < 1) printf "%.0f мс", v * 1000; else printf "%.2f с", v }')
    echo "trafficmap, $(hostname), за последние 24 часа"
    if [ -n "$exposed" ]; then
      echo "🔴 Отданы файлы с секретами: $exposed. Уберите их из web root и смените секреты, что в них были."
    else
      echo "✅ Файлы с секретами не утекали."
    fi
    echo "Веб-атаки: $attacks${top:+ (больше всего: $top)}"
    echo "SSH: попыток $ssh, забанено $banned${logins:+, входы с $logins}"
    echo "Посещения: $visits, 5xx: $errors, p95 ответа $ms"
    echo "Сервер: диск $disk%, память $mem%"
  else
    ms=$(awk -v v="${p95:-0}" 'BEGIN { if (v + 0 < 0.001) printf "<1 ms"; else if (v + 0 < 1) printf "%.0f ms", v * 1000; else printf "%.2f s", v }')
    echo "trafficmap, $(hostname), last 24 hours"
    if [ -n "$exposed" ]; then
      echo "🔴 Exposed files: $exposed. Remove them from the web root and rotate any secret they held."
    else
      echo "✅ No exposed files."
    fi
    echo "Web attacks: $attacks${top:+ (most from $top)}"
    echo "SSH: $ssh attempts, $banned banned${logins:+, logins from $logins}"
    echo "Visits: $visits, 5xx: $errors, p95 response $ms"
    echo "Server: disk $disk%, memory $mem%"
  fi
  echo "Grafana: $(grafana_url)d/trafficmap-traffic"
}

json_string() {
  # The text on stdin as one JSON string.
  sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/\t/\\t/g' | awk 'BEGIN { ORS = "" } { if (NR > 1) print "\\n"; print }' | sed 's/^/"/; s/$/"/'
}

send_digest() {
  # Each channel set in .env; secrets go to curl on stdin, not on its
  # command line, so they do not show in the process list.
  local text=$1 token chat url body name
  token=$(env_value TELEGRAM_BOT_TOKEN); chat=$(env_value TELEGRAM_CHAT_ID)
  # When the bot runs it sends Telegram its own daily summary.
  if [ -n "$token" ] && [ -n "$chat" ] && ! bot_enabled; then
    for chat in ${chat//,/ }; do
      printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" \
        | curl -fsS -K - --data-urlencode "chat_id=$chat" --data-urlencode "text=$text" -o /dev/null \
        && echo 'digest: sent to Telegram' || echo 'digest: could not send to Telegram' >&2
    done
  fi
  body="{\"content\":$(json_string <<<"$text"),\"text\":$(json_string <<<"$text")}"
  for var in DISCORD_WEBHOOK_URL SLACK_WEBHOOK_URL NOTIFY_WEBHOOK_URL; do
    url=$(env_value "$var")
    [ -n "$url" ] || continue
    case $var in DISCORD*) name=Discord ;; SLACK*) name=Slack ;; *) name=webhook ;; esac
    printf 'url = "%s"\n' "$url" \
      | curl -fsS -K - -H 'Content-Type: application/json' --data-binary "$body" -o /dev/null \
      && echo "digest: sent to $name" || echo "digest: could not send to $name" >&2
  done
  email_enabled && send_email "$text"
  return 0
}

curl_quote() {
  # $1 as a quoted curl config value.
  printf '"%s"' "$(printf %s "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
}

mime_word() {
  # $1 as an RFC 2047 header word, so a non-ASCII server name is valid.
  printf '=?UTF-8?B?%s?=' "$(printf %s "$1" | base64 -w0)"
}

send_email() {
  # Port 465 is TLS from the start, any other port must offer STARTTLS:
  # the password never goes out in the clear. It reaches curl through a
  # pipe, not its command line. --crlf: mail servers refuse bare newlines.
  local text=$1 host user from rcpt args=()
  host=$(env_value SMTP_HOST); user=$(env_value SMTP_USER); from=$(env_value SMTP_FROM)
  case $host in
    *:465) args+=(--url "smtps://$host") ;;
    *:[0-9]*) args+=(--url "smtp://$host" --ssl-reqd) ;;
    *) echo 'digest: SMTP_HOST needs a port, for example smtp.example.com:587' >&2; return 0 ;;
  esac
  for rcpt in $(env_value EMAIL_TO | tr ',' ' '); do args+=(--mail-rcpt "$rcpt"); done
  if curl -fsS --crlf -K <([ -z "$user" ] || printf 'user = %s\n' "$(curl_quote "$user:$(env_value SMTP_PASSWORD)")") \
    "${args[@]}" --mail-from "$from" -T - -o /dev/null <<EOF_MAIL
From: trafficmap <$from>
To: $(env_value EMAIL_TO)
Subject: $(mime_word "$(head -n 1 <<<"$text")")
Date: $(LC_ALL=C date -R)
Message-ID: <$(date +%s).$$.trafficmap@${from##*@}>
MIME-Version: 1.0
Content-Type: text/plain; charset=utf-8
Content-Transfer-Encoding: 8bit

$text
EOF_MAIL
  then echo 'digest: sent by email'; else echo 'digest: could not send by email' >&2; fi
}

digest_channels() {
  # True when the digest has somewhere to go besides the bot.
  email_enabled || [ -n "$(env_value DISCORD_WEBHOOK_URL)$(env_value SLACK_WEBHOOK_URL)$(env_value NOTIFY_WEBHOOK_URL)" ] \
    || { ! bot_enabled && [ -n "$(env_value TELEGRAM_BOT_TOKEN)" ] && [ -n "$(env_value TELEGRAM_CHAT_ID)" ]; }
}

py() {
  # Python for the JSON steps: this host's, else the bot's image.
  if command -v python3 >/dev/null; then
    python3 -I -c "$1"
  else
    docker run --rm -i python:3.13-alpine python -I -c "$1"
  fi
}

grafana_api() {
  # grafana_api METHOD PATH [BODY]: Grafana's answer, as admin. The password
  # reaches curl through a pipe, not its command line.
  local host port out code
  host=$(env_value GRAFANA_BIND)
  case $host in '' | 0.0.0.0 | '::') host=127.0.0.1 ;; *:*) host="[$host]" ;; esac
  port=$(env_value GRAFANA_PORT)
  out=$(curl -sS -m 60 -K <(printf 'user = %s\n' "$(curl_quote "admin:$(env_value GRAFANA_ADMIN_PASSWORD)")") \
    -X "$1" -H 'Content-Type: application/json' ${3:+--data-binary "$3"} -w '\n%{http_code}' \
    "http://$host:${port:-3000}$2" 2>/dev/null) || { echo '  Grafana does not answer: start the stack with ./trafficmap.sh up' >&2; return 1; }
  code=${out##*$'\n'}
  if [ "$code" = 401 ]; then
    echo '  Grafana refused the admin password in .env (Grafana uses it on its first start only): put the current one in GRAFANA_ADMIN_PASSWORD' >&2
    return 1
  fi
  printf '%s\n' "${out%$'\n'*}"
}

test_notify() {
  # A test alert through each channel Grafana sends alerts to, then a test
  # message through each channel the digest goes to.
  local title text cfg body result fail=0 out
  [ -f .env ] || { echo 'No .env: run ./trafficmap.sh init first' >&2; return 2; }
  if [ "$(ui_lang)" = ru ]; then
    title='trafficmap: проверка'
    text="Тестовое сообщение от trafficmap с $(hostname): уведомления работают. Это не настоящий алерт."
  else
    title='trafficmap: test'
    text="Test message from trafficmap on $(hostname): notifications work. This is not a real alert."
  fi
  echo 'Alerts (sent by Grafana):'
  if cfg=$(grafana_api GET /api/alertmanager/grafana/config/api/v1/alerts); then
    # Grafana's test sends with the secrets it holds, but not with our
    # message templates: the test text goes in their place.
    body=$(printf '{"title":%s,"text":%s,"config":%s}' "$(json_string <<<"$title")" "$(json_string <<<"$text")" "$cfg" | py '
import json, sys
d = json.load(sys.stdin)
rs = [r for r in d["config"].get("alertmanager_config", {}).get("receivers", []) if r.get("name") == "trafficmap"]
ints = rs[0].get("grafana_managed_receiver_configs") or [] if rs else []
for i in ints:
    i.pop("provenance", None)
    for k, v in list(i.get("settings", {}).items()):
        if isinstance(v, str) and "{{" in v:
            i["settings"][k] = d["title"] if k in ("title", "subject") else d["text"]
if ints:
    print(json.dumps({"receivers": [{"name": "trafficmap", "grafana_managed_receiver_configs": ints}],
                      "alert": {"labels": {"alertname": d["title"]}, "annotations": {"summary": d["text"]}}}))')
    if [ -z "$body" ]; then
      echo '  no channel set in .env (or ./trafficmap.sh up not run since): alerts show in Grafana only'
    elif result=$(grafana_api POST /api/alertmanager/grafana/config/api/v1/receivers/test "$body"); then
      out=$(py '
import json, sys
names = {"tm-bot": "Telegram (the bot)", "tm-telegram": "Telegram", "tm-discord": "Discord",
         "tm-slack": "Slack", "tm-webhook": "webhook", "tm-email": "email"}
try:
    d = json.load(sys.stdin)
except ValueError:
    d = {}
cs = [c for r in d.get("receivers") or [] for c in r.get("grafana_managed_receiver_configs") or []]
for c in cs:
    ok = c.get("status") == "ok"
    print("  %s: %s" % (names.get(c.get("uid"), c.get("uid")), "sent" if ok else "FAILED: " + str(c.get("error", ""))))
if not cs:
    print("  FAILED: " + str(d.get("message") or "no answer from Grafana"))' <<<"$result")
      echo "$out"
      grep -q FAILED <<<"$out" && fail=1
    else
      fail=1
    fi
  else
    fail=1
  fi
  echo 'Digest (sent by this script, as from cron):'
  if digest_channels; then
    out=$(send_digest "$title"$'\n'"$text" 2>&1)
    out=${out//digest: /}
    printf '  %s\n' "${out//$'\n'/$'\n'  }"
    grep -q 'could not' <<<"$out" && fail=1
  else
    echo '  no channel besides the bot, which sends its own summary'
  fi
  [ "$fail" = 0 ]
}

cron_lines() {
  # This script's crontab lines; the marker lets `cron` replace them.
  local self
  self="$(pwd)/trafficmap.sh"
  echo "17 4 3 * * '$self' geoip >/dev/null # trafficmap: GeoIP data, published monthly"
  if digest_channels; then
    echo "5 8 * * * '$self' digest --send >/dev/null # trafficmap: the daily digest"
  fi
}

cron_install() {
  # Puts this script's lines in the crontab of the user running it (the one
  # that runs Docker), in place of earlier ones; --remove takes them out.
  local current
  command -v crontab >/dev/null || { echo 'cron: no crontab command here; add the lines from docs/README.full.md to your scheduler' >&2; return 1; }
  current=$(crontab -l 2>/dev/null | grep -vF '# trafficmap' || true)
  if [ "${1:-}" = --remove ]; then
    { [ -z "$current" ] || printf '%s\n' "$current"; } | crontab -
    echo 'cron: removed the trafficmap lines'
    return 0
  fi
  { [ -z "$current" ] || printf '%s\n' "$current"; cron_lines; } | crontab -
  echo 'cron: in your crontab now:'
  cron_lines | sed 's/^/  /'
  digest_channels || echo '  (no daily digest: no channel besides the Telegram bot, which sends its own)'
}

cron_installed() {
  command -v crontab >/dev/null && grep -qF '# trafficmap' < <(crontab -l 2>/dev/null)
}

demo_dc() {
  # The demo's own Compose project: its own containers, volumes and .env.
  docker compose -p trafficmap-demo --env-file demo/.env -f docker-compose.yml -f tools/demo.compose.yml "$@"
}

demo() {
  # The stack on generated logs, to look around without a server. It reads
  # no logs of this host and sends no alerts: no channel is set.
  local port demo_lang
  if [ "${1:-}" = stop ]; then
    [ -f demo/.env ] && demo_dc --profile bot down -v
    rm -rf demo
    echo 'demo: removed'
    return 0
  fi
  port=${DEMO_PORT:-3001}
  demo_lang=$(ui_lang)
  if [ ! -s geoip/dbip-city-lite.mmdb ] || [ ! -s geoip/dbip-asn-lite.mmdb ]; then
    geoip
  fi
  # Again: start over, as Alloy would read the new logs on top of the old.
  [ -f demo/.env ] && demo_dc --profile bot down -v >/dev/null 2>&1
  mkdir -p demo/logs demo/alerting
  if command -v python3 >/dev/null; then
    python3 -I tools/demo_traffic.py demo/logs
  else
    docker run --rm -v "$PWD:/w" -w /w -u "$(id -u):$(id -g)" python:3.13-alpine python -I tools/demo_traffic.py demo/logs
  fi
  printf 'WEB_LOG_DIR=%s\nGRAFANA_ADMIN_PASSWORD=demo\nGRAFANA_PORT=%s\nGRAFANA_ROOT_URL=http://localhost:%s/\nGRAFANA_THEME=%s\n' \
    "$PWD/demo/logs" "$port" "$port" "${GRAFANA_THEME:-dark}" >demo/.env
  # The alert rules without channels: the real .env is not read for them.
  (env_value() { [ "$1" = TRAFFICMAP_LANG ] && echo "$demo_lang"; return 0; }; write_alerting demo/alerting >/dev/null)
  demo_dc up -d
  echo "demo: http://localhost:$port (user admin, password demo), the last 6 hours; the dashboards fill within a minute"
  echo "  On a server: ssh -L $port:127.0.0.1:$port <server>, then open the same address."
  echo '  ./trafficmap.sh demo again makes fresh traffic; ./trafficmap.sh demo stop removes it.'
}

is_trafficmap_json() {
  # True when the file's first lines are JSON access log lines we read.
  grep -Eq '"request":\{"|"DownstreamStatus":' < <(head -c 8192 "$1" 2>/dev/null)
}

find_web_log() {
  # Prints "<dir> <file glob> <server>" for the first JSON access log found.
  local f
  for f in /var/log/caddy/*.log /var/lib/docker/volumes/*caddy*/_data/*.log \
    /var/log/traefik/*.log /var/lib/docker/volumes/*traefik*/_data/*.log \
    /var/log/nginx/access.json.log /var/log/apache2/access.json.log /var/log/httpd/access.json.log; do
    [ -f "$f" ] || continue
    case $f in *-[0-9][0-9][0-9][0-9]-*) continue ;; esac  # a rolled copy
    if is_trafficmap_json "$f"; then
      case $f in */nginx/*) echo "$(dirname "$f") $(basename "$f") Nginx" ;;
        */apache2/* | */httpd/*) echo "$(dirname "$f") $(basename "$f") Apache" ;;
        *traefik*) echo "$(dirname "$f") $(basename "$f") Traefik" ;;
        *) echo "$(dirname "$f") $(basename "$f") Caddy" ;; esac
      return 0
    fi
  done
  return 1
}

init() {
  local found dir file server pw mem_kb
  if [ -f .env ]; then
    echo '.env exists already; edit it or remove it to start over' >&2
    return 2
  fi
  cp .env.example .env
  chmod 600 .env
  if found=$(find_web_log); then
    read -r dir file server <<<"$found"
    sed -i "s#^WEB_LOG_DIR=.*#WEB_LOG_DIR=$dir#; s#^WEB_LOG_FILES=.*#WEB_LOG_FILES=$file#" .env
    echo "web log: $server, $dir/$file"
  else
    echo 'web log: no JSON access log found. Set up your web server with one of'
    echo '  examples/Caddyfile, examples/nginx.conf, examples/apache.conf, examples/traefik.yml'
    echo 'then set WEB_LOG_DIR and WEB_LOG_FILES in .env.'
    [ -f /var/log/nginx/access.log ] && echo '  (found /var/log/nginx/access.log, but it is not JSON: see examples/nginx.conf)'
    [ -f /var/log/apache2/access.log ] && echo '  (found /var/log/apache2/access.log, but it is not JSON: see examples/apache.conf)'
  fi
  case $(locale_lang) in ru*) sed -i 's/^TRAFFICMAP_LANG=.*/TRAFFICMAP_LANG=ru/' .env ;; *) sed -i 's/^TRAFFICMAP_LANG=.*/TRAFFICMAP_LANG=en/' .env ;; esac
  echo "language: $(env_value TRAFFICMAP_LANG) (TRAFFICMAP_LANG in .env, from your locale)"
  pw=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
  sed -i "s#^GRAFANA_ADMIN_PASSWORD=.*#GRAFANA_ADMIN_PASSWORD=$pw#" .env
  echo "Grafana: user admin, password in .env (GRAFANA_ADMIN_PASSWORD)"
  mem_kb=$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo 2>/dev/null || echo 0)
  if [ "${mem_kb:-0}" -gt 0 ] && [ "$mem_kb" -lt 3000000 ]; then
    sed -i -E 's/^(LOKI_MEMORY)=.*/\1=384m/; s/^(PROMETHEUS_MEMORY)=.*/\1=256m/; s/^(GRAFANA_MEMORY)=.*/\1=256m/; s/^(ALLOY_MEMORY)=.*/\1=192m/; s/^(ALLOY_METRICS_MEMORY)=.*/\1=192m/; s/^(PROMETHEUS_RETENTION_TIME)=.*/\1=15d/; s/^(PROMETHEUS_RETENTION_SIZE)=.*/\1=1GB/' .env
    echo "memory: $((mem_kb / 1024)) MB on this server, using the small-server limits"
  fi
  echo 'Next: optional Telegram bot token and alert channels in .env, then ./trafficmap.sh up'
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
  [ -f .env ] || { echo 'No .env: run ./trafficmap.sh init (or cp .env.example .env and fill it in)' >&2; return 2; }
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

# Sourced (by the tests): the functions only.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

case "${1:-status}" in
  init)
    init
    ;;
  up)
    check
    if [ ! -s geoip/dbip-city-lite.mmdb ] || [ ! -s geoip/dbip-asn-lite.mmdb ]; then
      geoip
    fi
    bot_enabled && bot_secret
    write_alerting
    dc up -d
    if ! bot_enabled; then
      COMPOSE_PROFILES=bot docker compose rm -sf bot bot-init >/dev/null 2>&1 || true
    fi
    # Grafana reads the alerting files on start only.
    dc restart grafana >/dev/null
    catch_up
    # Keep the crontab lines in step with .env (the digest line depends on
    # the channels).
    if cron_installed; then
      cron_install >/dev/null || true
    fi
    dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
    if bot_enabled && [ -z "$(env_value TELEGRAM_CHAT_ID)" ]; then
      echo 'Telegram: send any message to your bot; it answers with the chat ID to put in .env'
    elif bot_enabled; then
      echo 'Telegram: the bot is running; send it /start'
    fi
    port=$(env_value GRAFANA_PORT); port=${port:-3000}
    url=$(env_value GRAFANA_ROOT_URL); url=${url:-http://localhost:3000/}
    echo "Grafana: ssh -L $port:127.0.0.1:$port <this server>, then open $url"
    cron_installed || echo 'Schedule: ./trafficmap.sh cron adds the monthly GeoIP update and the daily digest to your crontab'
    echo 'Notifications: ./trafficmap.sh test sends a test message to every channel'
    ;;
  check)
    check && echo 'check: ok'
    ;;
  test)
    test_notify
    ;;
  demo)
    demo "${2:-}"
    ;;
  cron)
    cron_install "${2:-}"
    ;;
  digest)
    text=$(digest)
    echo "$text"
    if [ "${2:-}" = --send ]; then
      send_digest "$text"
    fi
    ;;
  status)
    dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
    ;;
  stop)
    COMPOSE_PROFILES=bot docker compose stop
    ;;
  geoip)
    geoip
    if [ -n "$(dc ps -q alloy 2>/dev/null)" ]; then
      dc restart alloy
    fi
    ;;
  *)
    echo "Usage: $0 {init|up|status|stop|geoip|check|test|cron [--remove]|demo [stop]|digest [--send]}" >&2
    exit 2
    ;;
esac
