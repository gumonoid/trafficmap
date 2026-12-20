# Changelog

## v0.4.0 (2026-12-20)

- **Demo**: `./trafficmap.sh demo` starts the stack on 6 hours of generated traffic at http://localhost:3001, beside a real install and without sending alerts; `demo stop` removes it.
- **Tests** for `trafficmap.sh`, run in CI. They found a digest query that failed on a day without SSH logins; it did no harm where the script calls it, and no longer fails anywhere.
- Russian alert names and texts are in one file, `config/i18n/alerts.ru.tsv`, read by both Grafana's rules and the bot.

Upgrading: `git fetch --tags && git checkout v0.4.0 && ./trafficmap.sh up`; nothing to change in `.env`.

## v0.3.0 (2026-12-20)

- **Email**: alerts and the daily digest by email, through your SMTP server (`SMTP_HOST`, `EMAIL_TO` and the rest in `.env`).
- **`test`**: sends a test alert and a test digest to every channel and says which ones failed and why.
- **`cron`**: puts the GeoIP update and the daily digest in your crontab (`cron --remove` takes them out); `up` keeps the lines in step with `.env`.
- **Language**: `TRAFFICMAP_LANG` (en or ru) for the digest, the alert texts and the bot; `init` sets it from your locale. `BOT_LANG` in an older `.env` still works.
- **Theme**: `GRAFANA_THEME` sets Grafana's look: `dark` (the default), `light` or `system`, which follows your browser and OS. Exposed files keep a visible colour in either theme.
- **Links to Grafana** in every alert and in the digest, at `GRAFANA_ROOT_URL`.
- **Faster first start**: `up` no longer waits 10 minutes when the logs are still empty, or when Alloy cannot open some of them: it names those files and says how to fix their permissions.
- The digest no longer goes to Telegram when the bot runs: the bot sends its own summary.

### Upgrading from v0.2.0

`git fetch --tags && git checkout v0.3.0 && ./trafficmap.sh up`. Your `.env` keeps working as it is. New settings, all optional: `SMTP_*` and `EMAIL_TO`, `TRAFFICMAP_LANG`, `GRAFANA_THEME` (see `.env.example`). Then run `./trafficmap.sh cron` (it replaces the cron lines you added by hand: remove those) and `./trafficmap.sh test`.

## v0.2.0 (2026-12-18)

First release.

### What it tells you

- **Exposed files.** A request for `.env`, `.git/`, a key, a backup or a database dump that the server answered with the file (2xx, not an HTML page) is its own category, `exposed`. Sites that answer every path with their HTML page do not trigger it.
- **Alerts** to Telegram, Discord, Slack or any webhook: exposed file served, SSH login, more than 5% 5xx, disk or memory almost full.
- **Daily digest** in plain words: `./trafficmap.sh digest --send`.
- **Telegram bot** with everything in buttons: summary, countries, web attacks, SSH, exposed files, server, alerts with mute buttons, health and settings, each for the last hour, day or week; an IP lookup; the daily summary at a chosen hour; English and Russian. Setup is a token from @BotFather: the bot tells you the chat ID.
- **Traffic dashboard**: key numbers, the exposed files table, a world map with dashed country borders, Crimea as part of Ukraine (the most serious category on top), events over time, requests per second, p95 per endpoint, an endpoint table, the top sources, the request list, the SSH, fail2ban and CrowdSec log.
- **Server dashboard**: CPU, memory, disk, network, load, and CPU and memory per Docker container (also with Docker's containerd image store).

### Inputs

- Web: Caddy, Traefik, Nginx and Apache JSON access logs (settings in `examples/`).
- SSH from `/var/log/auth.log`, fail2ban bans, CrowdSec bans.
- On the first start the existing logs are read with their own times, so the last days show at once.

### Setup

- `./trafficmap.sh init` finds the web server's log, writes `.env` with a generated Grafana password and picks small memory limits on servers under 3 GB.
- `./trafficmap.sh up` downloads DB-IP Lite, starts the stack and waits until the existing logs are read.
- About 350 to 600 MB of RAM.

### Security and privacy

- Grafana listens on 127.0.0.1 only, refuses to start without a password and downloads no plugins.
- Internal Docker network; Loki's delete API off; no Docker socket for Alloy.
- The log reader runs as non-root without secrets; host metrics run in a separate container that reads no logs.
- Ordinary visitors: address shortened to its network, query string removed, kept 7 days. Attacks and SSH: full address, 30 days.
