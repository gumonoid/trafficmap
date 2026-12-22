# trafficmap

**Tells you when your server leaks a file, who is attacking it and how it is doing, in plain words.** Self-hosted, for one Linux server with a website. It reads the logs you already have.

- **Exposed files**: flags a `.env`, `.git/`, key or backup your server actually served.
- **Map and dashboards**: visits and attacks by country, SSH, bans, performance, CPU, memory, disk, containers.
- **Alerts and a daily digest**: Telegram (bot with buttons), email, Slack, Discord or a webhook; English or Russian.
- **Private**: runs on your server, visitors' addresses are shortened.

| Dark | Light |
| --- | --- |
| ![Dashboard, dark theme](docs/overview.png) | ![Dashboard, light theme](docs/overview-light.png) |

## Try it

Needs only Docker. Generated traffic, no real logs, no alerts:

```sh
git clone https://github.com/gumonoid/trafficmap && cd trafficmap
./trafficmap.sh demo
```

Open <http://localhost:3001> (`admin` / `demo`). Remove it with `./trafficmap.sh demo stop`.

## Install

Linux with Docker Compose, 350 to 600 MB of RAM, and a JSON access log from Caddy, Traefik, Nginx or Apache ([examples](examples/)).

```sh
git clone --branch v0.4.0 https://github.com/gumonoid/trafficmap && cd trafficmap
./trafficmap.sh init    # finds your log, writes .env with a Grafana password
./trafficmap.sh up
./trafficmap.sh cron    # GeoIP updates and the daily digest
./trafficmap.sh test    # checks every alert channel
```

Grafana listens on the server only. From your computer:

```sh
ssh -L 3000:127.0.0.1:3000 you@your-server
```

Then open <http://localhost:3000> (user `admin`, password in `.env`).

## Where alerts go

Alerts: an exposed file, an SSH login, many 5xx errors, disk or memory almost full. The daily digest goes to the same places. Set any of these in `.env`, run `up`, then `test`:

| Channel | `.env` |
| --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| Email | `SMTP_HOST` (`host:port`), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `EMAIL_TO` |
| Slack | `SLACK_WEBHOOK_URL` |
| Discord | `DISCORD_WEBHOOK_URL` |
| Your own service | `NOTIFY_WEBHOOK_URL` (JSON webhook) |

Put a password with a `$` in single quotes. With no channel set, alerts show in Grafana only.

## Full documentation

**[Full README](docs/README.full.md)**: every setting, alerts, the Telegram bot, web server setup, security and privacy. Also: [changelog](CHANGELOG.md), [security policy](SECURITY.md).

MIT ([LICENSE](LICENSE)). IP geolocation by [DB-IP](https://db-ip.com), CC BY 4.0.
