# trafficmap

[← Short README](../README.md)

**Tells you when your server leaks a file, who is attacking it and how it is doing, in plain words.** A self-hosted stack for one Linux server with a website. It reads the logs you already have and sends nothing anywhere.

- **Exposed files.** A request for `.env`, `.git/`, a key, a backup or a database dump that your server *answered* with the file is flagged at once. Sites that answer every path with their HTML page do not trigger it.
- **Alerts** to Telegram, Discord, Slack, email or a webhook for an exposed file, an SSH login, many 5xx errors, disk or memory almost full.
- **A Telegram bot** with all of it in buttons: summary, countries, web attacks, SSH, exposed files, server, alerts you can mute for an hour or a day, and a lookup of any IP address. It needs only a bot token from @BotFather.
- **A daily digest** in plain words: what was attacked from where, what got banned, who logged in, how fast the site was.
- **A map** of where requests come from, coloured by what they are: visits, bots, probes, open-proxy attempts, shell commands, malware links, SSH brute force, fail2ban and CrowdSec bans.
- **Performance**: requests per second, p95 response time per endpoint, an endpoint table.
- **Server**: CPU, memory, disk, network and every Docker container.
- **The last days at once.** On the first start it reads your existing logs, so the map is not empty.
- **Privacy by default.** Ordinary visitors' addresses are shortened to their network and kept 7 days; attacks keep the full address as evidence.

| Dark (default) | Light |
| --- | --- |
| ![Key numbers, exposed files and the map, dark theme](overview.png) | ![The same in the light theme](overview-light.png) |

![Requests per second, p95 by endpoint and the endpoint table](performance.png)

<sub>Screenshots with generated demo traffic.</sub>

## Try it first

```sh
git clone https://github.com/gumonoid/trafficmap && cd trafficmap
./trafficmap.sh demo
```

This starts the whole stack on 6 hours of generated traffic at <http://localhost:3001> (user `admin`, password `demo`): a leaked `.env`, scans, SSH brute force, bans, a slow API. It needs only Docker, reads no logs of the machine it runs on and sends no alerts, and it runs beside a real install without touching it. `./trafficmap.sh demo stop` removes it.

## Requirements

- Linux with Docker and the Compose plugin. The stack uses about 350 to 600 MB of RAM; `init` picks smaller limits on servers with less than 3 GB.
- A web server or proxy that writes a JSON access log: **Caddy** (its default), **Traefik**, **Nginx** or **Apache**, with the settings in [`examples/`](../examples/).
- Optional: sshd logging to `/var/log/auth.log` (Debian, Ubuntu), fail2ban, CrowdSec.

## Quick start

```sh
git clone --branch v0.4.0 https://github.com/gumonoid/trafficmap && cd trafficmap
./trafficmap.sh init    # finds your web server's log, writes .env with a Grafana password
./trafficmap.sh up      # downloads GeoIP, starts, reads the logs you already have
```

Then, from your computer:

```sh
ssh -L 3000:127.0.0.1:3000 you@your-server
```

and open <http://localhost:3000> (user `admin`, password in `.env`). Dashboards are in the **trafficmap** folder. Grafana is dark by default: `GRAFANA_THEME=light` or `system` (follows your browser and OS) in `.env` changes it for everyone, and each user can pick their own in Profile → Preferences.

Then, as the user that runs Docker:

```sh
./trafficmap.sh cron    # monthly GeoIP update and the daily digest, in your crontab
./trafficmap.sh test    # a test message to every alert and digest channel
```

`cron` puts these lines in your crontab, next to your own, and `up` keeps them in step with `.env`. The digest line is left out when the Telegram bot is the only channel, since the bot sends its own summary. `cron --remove` takes them out. Without `crontab`, add them to your scheduler yourself:

```cron
17 4 3 * * '/path/to/trafficmap/trafficmap.sh' geoip >/dev/null
5 8 * * * '/path/to/trafficmap/trafficmap.sh' digest --send >/dev/null
```

Other commands: `status`, `stop`, `check`, `digest` (prints it).

To update: `git fetch --tags && git checkout <new version> && ./trafficmap.sh up`. Changes are listed in [CHANGELOG.md](../CHANGELOG.md).

## Alerts and the digest

Set one or more channels in `.env`, run `./trafficmap.sh up` again, then `./trafficmap.sh test`: it sends a test alert through Grafana and a test digest through each channel, and says which ones failed and why.

| Channel | `.env` |
| --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: see [Telegram bot](#telegram-bot) |
| Discord | `DISCORD_WEBHOOK_URL` |
| Slack | `SLACK_WEBHOOK_URL` |
| Email | `SMTP_HOST` (`host:port`), `SMTP_USER`, `SMTP_PASSWORD` (in single quotes if it has a `$`: `SMTP_PASSWORD='pa$word'`), `SMTP_FROM` (the address only), `EMAIL_TO` (comma-separated). Port 465 uses TLS, other ports must offer STARTTLS. Gmail: `smtp.gmail.com:587` with an [app password](https://myaccount.google.com/apppasswords). |
| Anything else | `NOTIFY_WEBHOOK_URL`: Grafana's JSON alert webhook; the digest posts `{"text": ...}` |

Alerts:

| Alert | When |
| --- | --- |
| Exposed file served | a secret, repository or backup path got a 2xx answer that was not an HTML page |
| SSH login | any successful login, with the address and country |
| Many server errors | more than 5% of requests failed with 5xx for 5 minutes (at least 10) |
| Disk almost full | `/` above 90% for 10 minutes |
| Memory almost full | above 90% for 15 minutes |

The rules are in [`config/grafana/alerting/rules.yaml`](../config/grafana/alerting/rules.yaml). Without a channel the alerts show in Grafana only. Tokens stay in Grafana's environment and are never written to a file by trafficmap. Each alert and the digest end with a link to the dashboard at `GRAFANA_ROOT_URL`: through the SSH tunnel it is `http://localhost:3000/`; set your own address there if Grafana is behind a proxy with a login.

**Language.** The digest, the alert texts and the bot speak English or Russian: `TRAFFICMAP_LANG=en` or `ru` in `.env`. `init` sets it from your locale; over SSH that is usually the locale of your own computer. When it is empty, the server's locale decides (`/etc/default/locale`, as cron has no locale of its own). The alert names in Grafana stay in English.

The digest looks like this:

```text
trafficmap, web-1, last 24 hours
🔴 Exposed files: /backup.sql (1). Remove them from the web root and rotate any secret they held.
Web attacks: 900 (most from VN (111), SG (109), CN (109), RU (107), BR (102))
SSH: 260 attempts, 17 banned, logins from 95.42.1.2 (1)
Visits: 2615, 5xx: 30, p95 response 0.02 s
Server: disk 78%, memory 6%
Grafana: http://localhost:3000/d/trafficmap-traffic
```

## Telegram bot

Everything trafficmap shows, in a chat, with buttons:

| Section | What it shows |
| --- | --- |
| 📋 Summary | exposed files, visits and attacks with a graph, SSH tries, bans and logins, 5xx, p95, CPU, memory and disk |
| 🌍 Countries | where visitors and attackers come from |
| 🛡 Attacks | attacks by kind, the paths they look for, the busiest addresses |
| 🔐 SSH | tries by kind, fail2ban and CrowdSec bans, logins, the user names tried |
| 🔴 Exposed files | the files that were served, who got them, what to do |
| 🖥 Server | CPU, load, memory, disk, network, uptime, containers by memory and CPU |
| 🔔 Alerts | what is firing and what is muted, with buttons to mute or unmute |
| 🩺 Health | Loki, Prometheus and Grafana, lines read in the last hour, the last web request |
| ⚙️ Settings | the daily summary (on or off, hour, time zone) and the language |

The menu is in English and Russian: the 🇬🇧 English and 🇷🇺 Русский buttons under it switch at once, and the command list follows the language of your Telegram app. Each section switches between the last hour, day and week. Send an IP address (or `/ip <address>`) to see where it is, its network, what it did in the last 7 days and its latest requests; every address in a list has a 🔎 button for the same. Alerts arrive with 🔕 1 h and 🔕 24 h buttons, and the bot sends the summary every day at the hour set in Settings.

Setup, about two minutes:

1. In Telegram, open @BotFather, send `/newbot` and copy the token.
2. Put it in `.env` as `TELEGRAM_BOT_TOKEN=...` (the bot starts in the language of `TRAFFICMAP_LANG`), then run `./trafficmap.sh up`.
3. Send your bot any message. It answers with your chat ID: put it in `.env` as `TELEGRAM_CHAT_ID=...` and run `./trafficmap.sh up` again. Send `/start`.

`TELEGRAM_CHAT_ID` can hold several IDs separated by commas; a group's ID works too, and then everyone in the group can use the bot. The bot answers only those chats; once one is set it ignores everyone else. To use the token only for plain alert messages, without the bot, set `TELEGRAM_BOT=off`.

## Web server setup

`init` finds a JSON access log of Caddy or Traefik (also in Docker volumes), Nginx or Apache. If it finds none:

- **Caddy**: add the `log` block from [`examples/Caddyfile`](../examples/Caddyfile) to each site. Keep `mode 0644` (the log reader is not root) and keep the response headers (the Content-Type tells a leaked file from a page). Caddy in Docker: point `WEB_LOG_DIR` at the host path of its log volume.
- **Traefik**: turn on the JSON access log as in [`examples/traefik.yml`](../examples/traefik.yml), keeping only the User-Agent and Content-Type headers, then set `WEB_LOG_DIR` to the log's directory on the host and `WEB_LOG_FILES=access.json.log`. trafficmap rewrites Traefik's fields into the common format.
- **Nginx**: add the `log_format` and `access_log` from [`examples/nginx.conf`](../examples/nginx.conf), then set `WEB_LOG_DIR=/var/log/nginx` and `WEB_LOG_FILES=access.json.log`.
- **Apache**: add the `LogFormat` and `CustomLog` from [`examples/apache.conf`](../examples/apache.conf), then set `WEB_LOG_DIR=/var/log/apache2` and `WEB_LOG_FILES=access.json.log`.

Behind a CDN or load balancer, make the web server log the real client address (Caddy: `trusted_proxies`; Nginx: `real_ip_header`; Apache: `mod_remoteip`), or every request comes from the proxy.

`WEB_LOG_FILES` is a glob of the live log files, for example `{site1,site2}.log`. Do not match rolled copies (`access-2026-01-01T00-00-00.000.log`, `access.log.1`): they would be read again.

## Categories

| Category | Meaning |
| --- | --- |
| `exposed` | a secret, repository or backup path was answered with 2xx and not as an HTML page |
| `visit` | a normal request |
| `bot` | a crawler, scanner or script, by user agent |
| `web_probe` | a path of software you probably do not run (`.env`, `.git`, `wp-login`, `phpmyadmin`, `../`) |
| `proxy` | `CONNECT` or an absolute URL: looking for an open proxy |
| `command` | shell commands in the request |
| `download_link` | a URL of a script or binary in the request |
| `ssh_login` | a successful SSH login |
| `ssh_bruteforce` | a failed or invalid SSH login |
| `ssh_silent` | an SSH connection closed before login |
| `ssh_garbage` | bytes that are not SSH |
| `ssh_banned` | fail2ban banned the address |
| `crowdsec_ban` | CrowdSec banned the address (from `/var/log/crowdsec.log`) |

The rules are regular expressions at the top of [`config/alloy/logs.alloy`](../config/alloy/logs.alloy). Endpoints fold IDs into `{id}` and long tokens into `{token}`; add your own rules in the `route` template there.

## How it fits with other tools

- **GoAccess** gives a fast report of one access log with very little memory. trafficmap adds SSH, bans, server and container metrics, alerts and the exposed-file check, at the cost of a Docker stack.
- **CrowdSec** and **fail2ban** block attackers. trafficmap does not block; it shows their bans on the map and in the digest, next to what was attacked.
- **Netdata** shows far more system metrics. trafficmap shows the server's basics next to who is knocking.
- **Plausible** and **Umami** count visitors for marketing. trafficmap is about security and health, and keeps visitors' addresses short and briefly.

## Security

The stack reads data that attackers write (request lines, user agents, SSH user names) and holds a log of your visitors, so it is locked down by default:

- **Grafana is not on the internet.** It listens on `127.0.0.1:3000`; use an SSH tunnel. It refuses to start without `GRAFANA_ADMIN_PASSWORD` (Grafana would otherwise fall back to `admin`/`admin`). If you publish it anyway, put it behind your own reverse proxy with TLS and an IP allowlist or SSO, on its own hostname.
- **Internal network.** All services share an internal Docker network with no way out; only Grafana's port is published, and Grafana's own network is used only to send notifications. It does not download plugins. Loki and Prometheus have no auth of their own, so do not publish them. Loki's delete API is off.
- **Two Alloys.** `alloy` parses the logs: it runs as a non-root user, has no secrets and sees only the web logs, `/var/log` and the GeoIP files. `alloy-metrics` needs root and the host's `/`, `/proc`, `/sys` and cgroups read-only for host and container metrics; it reads no logs and listens on no port.
- **No Docker socket for Alloy.** Container metrics come from the cgroup tree; only the names come from [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy), which allows only GET requests for the container and network lists. A container's details include its environment, so only `alloy-metrics` can reach the proxy.
- **Telegram bot.** A separate container, read-only, without capabilities, as user `nobody`, on the internal network plus its own network to reach Telegram. It answers only the chats in `TELEGRAM_CHAT_ID`, escapes everything that comes from the logs, and uses Grafana's admin password only for the alert and mute API. Grafana sends it alerts on its port 8080 with a random secret (`BOT_WEBHOOK_SECRET`, made by `up`); the port is not published.
- **Secrets.** `.env` is created with mode 600. Notification tokens are passed to Grafana and curl through the environment and stdin, not in files or on command lines.
- **GeoIP downloads** are https only and used only if they look like a whole MaxMind DB.

Report a vulnerability as described in [SECURITY.md](../SECURITY.md).

## Privacy

What is kept, on your server only:

| Data | Ordinary visits and bots | Attacks and SSH |
| --- | --- | --- |
| IP address | shortened to its network (`1.2.3.0`, `2001:db8:1::`) after the place lookup | full |
| Query string | removed | kept (it is the evidence) |
| Path, method, status, size, time, user agent, country, city, network | kept | kept |
| Retention (Loki) | 7 days | 30 days |

The web server's own log file is outside trafficmap; the Caddy example keeps rolled files at most 3 days. Change the retention in [`config/loki.yaml`](../config/loki.yaml). If your site has visitors in the EU, mention the access log, its purpose (security and performance) and its retention in your privacy policy.

## Limits

- One server per stack, no blocking of its own.
- SSH lines in the classic syslog format (`Dec  6 18:16:12`) have no time zone and are read as UTC.
- IP geolocation is approximate. Crimea and Sevastopol are Ukraine on the map and in the country of an address (DB-IP gives many of their networks RU).

## Development

Dashboards are generated: edit [`tools/dashboards.py`](../tools/dashboards.py) and run `python3 tools/dashboards.py`. The dashed country borders come from [`tools/borders.py`](../tools/borders.py) (Natural Earth 1:10m countries, Ukrainian point of view, simplified). The bot is one file of standard-library Python, [`bot/bot.py`](../bot/bot.py); its tests run with `python3 -m unittest discover -s bot`. The script's tests, `python3 -m unittest discover -s tests`, source `trafficmap.sh` with fake `docker`, `curl` and `crontab` commands. Russian alert names and texts are in one file for Grafana and the bot, [`config/i18n/alerts.ru.tsv`](../config/i18n/alerts.ru.tsv); the demo traffic comes from [`tools/demo_traffic.py`](../tools/demo_traffic.py). CI checks the compose file, Alloy formatting, the dashboards, the shell script and its tests, the bot and the examples.

## License

MIT, see [LICENSE](../LICENSE). The stack runs unmodified images of Grafana and Loki (AGPL-3.0), Alloy and Prometheus (Apache-2.0) docker-socket-proxy (Apache-2.0) and the official Python image for the bot. IP geolocation by [DB-IP](https://db-ip.com), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the dashboard shows this credit, keep it. Country borders from [Natural Earth](https://www.naturalearthdata.com) (public domain).
