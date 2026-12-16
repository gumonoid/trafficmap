# trafficmap

See where your server's traffic comes from, what it wants, and how the server is doing. One `docker compose` stack on your own server; nothing is sent anywhere.

- **Map** of requests by place, coloured by what they are: visits, bots, probes for `.env` or `wp-login`, open-proxy attempts, shell commands, links to malware, SSH brute force, fail2ban bans.
- **When and what**: events over time by category.
- **Performance**: requests per second by status, p95 response time per endpoint, an endpoint table (requests, rps, p50, p95, max, 5xx).
- **Who**: top sources with country, city and network; the raw request list; the SSH and fail2ban log.
- **Server**: CPU, memory, disk, network, load, and CPU and memory per Docker container.

![Map of where requests come from and events over time](docs/traffic-map.png)

![Requests per second, p95 by endpoint and the endpoint table](docs/performance.png)

<sub>Screenshots with generated demo traffic.</sub>

Built on Grafana Alloy, Loki, Prometheus and Grafana, with IP geolocation from [DB-IP Lite](https://db-ip.com).

## Requirements

- Linux with Docker and the Compose plugin; about 2.5 GB of RAM to spare (memory limits: Loki 1 GB, Prometheus 1 GB, Grafana 512 MB, Alloy 640 MB).
- A web server that writes a JSON access log: **Caddy** (its default), **Nginx** with the `log_format` in [`examples/nginx.conf`](examples/nginx.conf) or **Apache** with the `LogFormat` in [`examples/apache.conf`](examples/apache.conf).
- Optional: sshd logging to `/var/log/auth.log` (Debian, Ubuntu) and fail2ban.

## Quick start

```sh
git clone https://github.com/gumonoid/trafficmap && cd trafficmap
cp .env.example .env
# edit .env: WEB_LOG_DIR, WEB_LOG_FILES, GRAFANA_ADMIN_PASSWORD (openssl rand -hex 16)
./trafficmap.sh up
```

`up` checks `.env` and that the logs are readable, downloads the GeoIP files if they are missing and starts the stack. Then, from your computer:

```sh
ssh -L 3000:127.0.0.1:3000 you@your-server
```

and open <http://localhost:3000> (user `admin`). Dashboards are in the **trafficmap** folder.

Refresh the GeoIP files monthly (DB-IP publishes a new file each month):

```cron
17 4 3 * * /path/to/trafficmap/trafficmap.sh geoip >>/var/log/trafficmap-geoip.log 2>&1
```

Other commands: `./trafficmap.sh status`, `stop`, `check`.

## Web server setup

**Caddy**: add the `log` block from [`examples/Caddyfile`](examples/Caddyfile) to each site. Keep `mode 0644`: the log reader is not root. Caddy in Docker: point `WEB_LOG_DIR` at the host path of its log volume (`docker volume inspect <volume>`).

**Nginx**: add the `log_format` and `access_log` from [`examples/nginx.conf`](examples/nginx.conf), then set `WEB_LOG_DIR=/var/log/nginx` and `WEB_LOG_FILES=access.json.log`. Lines that are not this JSON (for example the default combined log, if it goes to the same file) are dropped.

**Apache**: add the `LogFormat` and `CustomLog` from [`examples/apache.conf`](examples/apache.conf), then set `WEB_LOG_DIR=/var/log/apache2` and `WEB_LOG_FILES=access.json.log`.

Behind a CDN or load balancer, make the web server log the real client address (Caddy: `trusted_proxies`; Nginx: `real_ip_header`), or every request comes from the proxy.

`WEB_LOG_FILES` is a glob of the live log files, for example `{site1,site2}.log`. Do not match rolled copies (`access-2026-01-01T00-00-00.000.log`, `access.log.1`): they would be read again.

## Categories

| Category | Meaning |
| --- | --- |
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

The rules are regular expressions at the top of [`config/alloy/logs.alloy`](config/alloy/logs.alloy). Endpoints fold IDs into `{id}` and long tokens into `{token}`; add your own rules in the `route` template there.

## Security

The stack reads data that attackers write (request lines, user agents, SSH user names) and holds a log of your visitors, so it is locked down by default:

- **Grafana is not on the internet.** It listens on `127.0.0.1:3000`; use an SSH tunnel. It refuses to start without `GRAFANA_ADMIN_PASSWORD` (Grafana would otherwise fall back to `admin`/`admin`). If you publish it anyway, put it behind your own reverse proxy with TLS and an IP allowlist or SSO, on its own hostname.
- **Internal network.** All services share an internal Docker network with no way out; only Grafana's port is published. Loki and Prometheus have no auth of their own, so do not publish them. Loki's delete API is off.
- **Two Alloys.** `alloy` parses the logs: it runs as a non-root user, has no secrets and sees only the web logs, `/var/log` and the GeoIP files. `alloy-metrics` needs root and the host's `/`, `/proc`, `/sys` and cgroups read-only for host and container metrics; it reads no logs and listens on no port.
- **No Docker socket for Alloy.** Container metrics come from the cgroup tree; only the names come from [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy), which allows only GET requests for the container and network lists. A container's details include its environment, so only `alloy-metrics` can reach the proxy.
- **GeoIP downloads** are https only and used only if they look like a whole MaxMind DB.

## Privacy

What is kept, on your server only:

| Data | Ordinary visits and bots | Attacks and SSH |
| --- | --- | --- |
| IP address | shortened to its network (`1.2.3.0`, `2001:db8:1::`) after the place lookup | full |
| Query string | removed | kept (it is the evidence) |
| Path, method, status, size, time, user agent, country, city, network | kept | kept |
| Retention (Loki) | 7 days | 30 days |

The web server's own log file is outside trafficmap; the Caddy example keeps rolled files at most 3 days. Change the retention in [`config/loki.yaml`](config/loki.yaml). If your site has visitors in the EU, mention the access log, its purpose (security and performance) and its retention in your privacy policy.

## Limits

- No alerting yet, and one server per stack.
- IP geolocation is approximate.

## Development

Dashboards are generated: edit [`tools/dashboards.py`](tools/dashboards.py) and run `python3 tools/dashboards.py`. CI checks the compose file, Alloy formatting, the dashboards, the shell script and the examples.

## License

MIT, see [LICENSE](LICENSE). The stack runs unmodified images of Grafana and Loki (AGPL-3.0), Alloy and Prometheus (Apache-2.0) and docker-socket-proxy (Apache-2.0). IP geolocation by [DB-IP](https://db-ip.com), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the dashboard shows this credit, keep it.
