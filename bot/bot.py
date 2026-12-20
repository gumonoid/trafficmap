"""trafficmap Telegram bot: everything trafficmap knows, in buttons.

Runs next to the stack (docker-compose.yml, service "bot"). Python standard
library only. It answers only in the chats listed in TELEGRAM_CHAT_ID; until
one is set it tells whoever writes to it their chat ID and nothing else.

What it does:
  - menu with sections: summary, countries, web attacks, SSH, exposed files,
    server, alerts, health, settings; each for the last hour, day or week
  - send an IP address (or /ip <address>) to see what it did and where it is
  - alerts from Grafana arrive here (webhook on :8080) with buttons to mute
  - a daily summary at the hour set in Settings

Environment: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (comma-separated IDs),
GRAFANA_ADMIN_PASSWORD, BOT_WEBHOOK_SECRET, GRAFANA_ROOT_URL, SERVER_NAME,
BOT_LANG (en or ru, the first-start default).
"""

import base64
import hmac
import html
import ipaddress
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API = os.environ.get("TELEGRAM_API_URL", "https://api.telegram.org").rstrip("/")
CHATS = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
LOKI = os.environ.get("LOKI_URL", "http://loki:3100")
PROM = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
GRAFANA = os.environ.get("GRAFANA_URL", "http://grafana:3000")
GRAFANA_PASSWORD = os.environ.get("GRAFANA_ADMIN_PASSWORD", "")
GRAFANA_PUBLIC = os.environ.get("GRAFANA_ROOT_URL", "").rstrip("/")
WEBHOOK_SECRET = os.environ.get("BOT_WEBHOOK_SECRET", "")
SERVER = os.environ.get("SERVER_NAME", "") or "server"
STATE_FILE = os.environ.get("BOT_STATE", "/data/state.json")

RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400}
ATTACKS = "web_probe|proxy|command|download_link"
SSH_TRIES = "ssh_bruteforce|ssh_silent|ssh_garbage"
TEXT_LIMIT = 3900  # Telegram allows 4096 characters

# ----------------------------------------------------------------- words ----

T = {
    "en": {
        "range.1h": "1 h", "range.24h": "24 h", "range.7d": "7 days",
        "menu": "☰ Menu", "refresh": "🔄", "back": "☰ Menu",
        "b.summary": "📋 Summary", "b.countries": "🌍 Countries", "b.attacks": "🛡 Attacks",
        "b.ssh": "🔐 SSH", "b.exposed": "🔴 Exposed files", "b.server": "🖥 Server",
        "b.alerts": "🔔 Alerts", "b.health": "🩺 Health", "b.settings": "⚙️ Settings",
        "b.grafana": "📊 Open Grafana", "b.ip": "🔎 IP lookup",
        "welcome": "👋 The buttons below the chat open the main sections; /menu has them all.",
        "menu.title": "📡 <b>trafficmap</b> · {server}",
        "menu.line": "Last 24 h: 👥 {visits} visits · 🛡 {attacks} attacks · 🔐 {ssh} SSH tries",
        "menu.exposed": "🔴 <b>Exposed files: {n}</b>. Open «Exposed files».",
        "menu.hint": "Send an IP address to look it up.",
        "sum.title": "📋 <b>Summary</b> · {range} · {server}",
        "sum.exposed": "🔴 <b>Exposed files</b>: {list}. Remove them from the web root and rotate any secret they held.",
        "sum.noexposed": "✅ No exposed files",
        "sum.visits": "👥 Visits: <b>{n}</b>", "sum.bots": "🤖 Bots: {n}",
        "sum.attacks": "🛡 Web attacks: <b>{n}</b>", "sum.most": "most from {list}",
        "sum.ssh": "🔐 SSH: <b>{n}</b> tries, {b} banned",
        "sum.logins": "🔑 SSH logins: {list}",
        "sum.errors": "⚠️ 5xx: {n} · p95 response {p95}",
        "sum.server": "🖥 CPU {cpu}% · memory {mem}% · disk {disk}%",
        "co.title": "🌍 <b>Countries</b> · {range}",
        "co.visits": "<b>Visitors</b>", "co.attacks": "<b>Attackers</b> (web and SSH)",
        "none": "none",
        "at.title": "🛡 <b>Web attacks</b> · {range}: <b>{n}</b>",
        "at.kinds": "By kind", "at.paths": "<b>Most wanted paths</b>", "at.ips": "<b>Top addresses</b>",
        "cat.web_probe": "probes", "cat.proxy": "open proxy", "cat.command": "commands",
        "cat.download_link": "malware links", "cat.ssh_bruteforce": "wrong password or user",
        "cat.ssh_silent": "connected, did not log in", "cat.ssh_garbage": "not SSH",
        "cat.ssh_banned": "fail2ban bans", "cat.crowdsec_ban": "CrowdSec bans",
        "cat.ssh_login": "logins", "cat.visit": "visits", "cat.bot": "bots", "cat.exposed": "exposed files",
        "ssh.title": "🔐 <b>SSH</b> · {range}: <b>{n}</b> tries",
        "ssh.bans": "🚫 Banned: {list}", "ssh.logins": "🔑 <b>Logins</b>", "ssh.nologins": "🔑 No logins",
        "ssh.users": "<b>User names tried</b>",
        "ex.title": "🔴 <b>Exposed files</b> · {range}",
        "ex.none": "✅ No file with secrets was served. trafficmap flags a .env, .git, backup or key file that was answered with 2xx and not as an HTML page.",
        "ex.advice": "Remove these files from the web root, rotate every secret they held (passwords, API keys, tokens) and check the web server's access rules.",
        "sv.title": "🖥 <b>Server</b> · {server}",
        "sv.cpu": "CPU <b>{cpu}%</b> · load {load} per core",
        "sv.mem": "Memory <b>{mem}%</b> ({used} of {total})",
        "sv.disk": "Disk / <b>{disk}%</b> ({free} free)",
        "sv.net": "Network ↓ {rx}/s ↑ {tx}/s",
        "sv.up": "Up for {up}",
        "sv.ctop": "<b>Containers by memory</b>",
        "al.title": "🔔 <b>Alerts</b>",
        "al.none": "✅ Nothing is firing.",
        "al.muted": "<b>Muted</b>", "al.until": "until {t}",
        "al.mute1": "🔕 1 h", "al.mute24": "🔕 24 h", "al.unmute": "🔔 Unmute: {name}",
        "al.firing": "🔴 <b>{name}</b>", "al.resolved": "✅ <b>Resolved: {name}</b>",
        "al.mutedok": "Muted until {t}", "al.unmutedok": "Unmuted", "al.gone": "That alert is no longer known",
        "al.nograf": "Grafana did not answer: {err}",
        "he.title": "🩺 <b>Health</b>",
        "he.ok": "✅ {name}", "he.bad": "❌ {name}: {err}",
        "he.logs": "<b>Lines in the last hour</b>",
        "he.lastweb": "Last web request: {ago} ago",
        "he.noweb": "⚠️ No web request in 24 h: check WEB_LOG_DIR and WEB_LOG_FILES in .env",
        "he.targets": "⚠️ Metrics not collected: {list}",
        "ip.title": "🔎 <b>{ip}</b>",
        "ip.where": "{flag} {place}", "ip.org": "Network: {org}",
        "ip.none": "Not seen in the last 7 days.",
        "ip.events": "<b>Last 7 days</b>", "ip.last": "<b>Latest</b>",
        "ip.bad": "That is not an IP address. Send one like 203.0.113.7 or 2001:db8::1.",
        "ip.ask": "Send me an IP address, for example 203.0.113.7.",
        "ip.abuse": "AbuseIPDB",
        "ip.net": "ℹ️ Visitors are kept only by network ({net}), so this may include its other addresses.",
        "st.title": "⚙️ <b>Settings</b>",
        "st.digest": "Daily summary: <b>{state}</b>, at {time} (UTC{tz})",
        "st.on": "on", "st.off": "off", "st.lang": "Language: English",
        "st.toggle_on": "🔕 Turn off the daily summary", "st.toggle_off": "📨 Turn on the daily summary",
        "st.hour": "🕘 {time}", "st.send": "📨 Send the summary now", "st.langb": "🇷🇺 Русский",
        "st.chat": "This chat: <code>{chat}</code>", "st.minus": "−1 h", "st.plus": "+1 h",
        "err": "⚠️ Could not get the data: {err}",
        "pair": "👋 This is the trafficmap bot.\n\nYour chat ID: <code>{chat}</code>\n\nOn the server, put it into .env:\n<code>TELEGRAM_CHAT_ID={chat}</code>\nthen run <code>./trafficmap.sh up</code>.",
        "digest.title": "📋 <b>Daily summary</b> · {server}",
        "ago.s": "{n} s", "ago.m": "{n} min", "ago.h": "{n} h", "ago.d": "{n} d",
        "kb.summary": "📋 Summary", "kb.attacks": "🛡 Attacks", "kb.server": "🖥 Server", "kb.menu": "☰ Menu",
        "cmd.menu": "All sections", "cmd.summary": "Summary", "cmd.attacks": "Web attacks",
        "cmd.ssh": "SSH", "cmd.exposed": "Exposed files", "cmd.countries": "Countries",
        "cmd.server": "Server", "cmd.alerts": "Alerts and mutes", "cmd.health": "Is everything running",
        "cmd.ip": "Look up an IP address", "cmd.settings": "Daily summary, language",
    },
    "ru": {
        "range.1h": "1 ч", "range.24h": "24 ч", "range.7d": "7 дней",
        "menu": "☰ Меню", "refresh": "🔄", "back": "☰ Меню",
        "b.summary": "📋 Сводка", "b.countries": "🌍 Страны", "b.attacks": "🛡 Атаки",
        "b.ssh": "🔐 SSH", "b.exposed": "🔴 Утечки", "b.server": "🖥 Сервер",
        "b.alerts": "🔔 Тревоги", "b.health": "🩺 Состояние", "b.settings": "⚙️ Настройки",
        "b.grafana": "📊 Открыть Grafana", "b.ip": "🔎 Проверить IP",
        "welcome": "👋 Кнопки под чатом открывают главные разделы, а /menu показывает все.",
        "menu.title": "📡 <b>trafficmap</b> · {server}",
        "menu.line": "За 24 ч: 👥 {visits} визитов · 🛡 {attacks} атак · 🔐 {ssh} попыток SSH",
        "menu.exposed": "🔴 <b>Утёкших файлов: {n}</b>. Откройте «Утечки».",
        "menu.hint": "Пришлите IP-адрес, чтобы узнать, кто это.",
        "sum.title": "📋 <b>Сводка</b> · {range} · {server}",
        "sum.exposed": "🔴 <b>Утёкшие файлы</b>: {list}. Уберите их из web root и смените все секреты, что в них были.",
        "sum.noexposed": "✅ Утёкших файлов нет",
        "sum.visits": "👥 Визиты: <b>{n}</b>", "sum.bots": "🤖 Боты: {n}",
        "sum.attacks": "🛡 Веб-атаки: <b>{n}</b>", "sum.most": "больше всего из {list}",
        "sum.ssh": "🔐 SSH: <b>{n}</b> попыток, {b} банов",
        "sum.logins": "🔑 Входы по SSH: {list}",
        "sum.errors": "⚠️ 5xx: {n} · p95 ответа {p95}",
        "sum.server": "🖥 CPU {cpu}% · память {mem}% · диск {disk}%",
        "co.title": "🌍 <b>Страны</b> · {range}",
        "co.visits": "<b>Посетители</b>", "co.attacks": "<b>Атакующие</b> (веб и SSH)",
        "none": "нет",
        "at.title": "🛡 <b>Веб-атаки</b> · {range}: <b>{n}</b>",
        "at.kinds": "По типу", "at.paths": "<b>Что чаще всего ищут</b>", "at.ips": "<b>Самые активные адреса</b>",
        "cat.web_probe": "пробы", "cat.proxy": "открытый прокси", "cat.command": "команды",
        "cat.download_link": "ссылки на вредоносы", "cat.ssh_bruteforce": "неверный пароль или пользователь",
        "cat.ssh_silent": "подключились и ушли", "cat.ssh_garbage": "не SSH",
        "cat.ssh_banned": "баны fail2ban", "cat.crowdsec_ban": "баны CrowdSec",
        "cat.ssh_login": "входы", "cat.visit": "визиты", "cat.bot": "боты", "cat.exposed": "утечки",
        "ssh.title": "🔐 <b>SSH</b> · {range}: <b>{n}</b> попыток",
        "ssh.bans": "🚫 Забанено: {list}", "ssh.logins": "🔑 <b>Входы</b>", "ssh.nologins": "🔑 Входов не было",
        "ssh.users": "<b>Какие логины пробуют</b>",
        "ex.title": "🔴 <b>Утечки</b> · {range}",
        "ex.none": "✅ Ни один файл с секретами не был отдан. trafficmap отмечает .env, .git, бэкапы и ключи, на которые сервер ответил 2xx и не HTML-страницей.",
        "ex.advice": "Уберите эти файлы из web root, смените все секреты из них (пароли, API-ключи, токены) и проверьте правила доступа веб-сервера.",
        "sv.title": "🖥 <b>Сервер</b> · {server}",
        "sv.cpu": "CPU <b>{cpu}%</b> · нагрузка {load} на ядро",
        "sv.mem": "Память <b>{mem}%</b> ({used} из {total})",
        "sv.disk": "Диск / <b>{disk}%</b> (свободно {free})",
        "sv.net": "Сеть ↓ {rx}/с ↑ {tx}/с",
        "sv.up": "Работает {up}",
        "sv.ctop": "<b>Контейнеры по памяти</b>",
        "al.title": "🔔 <b>Тревоги</b>",
        "al.none": "✅ Сейчас тревог нет.",
        "al.muted": "<b>Заглушены</b>", "al.until": "до {t}",
        "al.mute1": "🔕 1 ч", "al.mute24": "🔕 24 ч", "al.unmute": "🔔 Включить: {name}",
        "al.firing": "🔴 <b>{name}</b>", "al.resolved": "✅ <b>Прошло: {name}</b>",
        "al.mutedok": "Заглушено до {t}", "al.unmutedok": "Снова включено", "al.gone": "Эта тревога уже неизвестна",
        "al.nograf": "Grafana не ответила: {err}",
        "he.title": "🩺 <b>Состояние</b>",
        "he.ok": "✅ {name}", "he.bad": "❌ {name}: {err}",
        "he.logs": "<b>Строк за последний час</b>",
        "he.lastweb": "Последний веб-запрос: {ago} назад",
        "he.noweb": "⚠️ За 24 ч нет ни одного веб-запроса: проверьте WEB_LOG_DIR и WEB_LOG_FILES в .env",
        "he.targets": "⚠️ Метрики не собираются: {list}",
        "ip.title": "🔎 <b>{ip}</b>",
        "ip.where": "{flag} {place}", "ip.org": "Сеть: {org}",
        "ip.none": "За последние 7 дней не появлялся.",
        "ip.events": "<b>За 7 дней</b>", "ip.last": "<b>Последнее</b>",
        "ip.bad": "Это не IP-адрес. Пришлите, например, 203.0.113.7 или 2001:db8::1.",
        "ip.ask": "Пришлите IP-адрес, например 203.0.113.7.",
        "ip.abuse": "AbuseIPDB",
        "ip.net": "ℹ️ Посетителей trafficmap хранит только по сети ({net}), поэтому здесь могут быть и другие её адреса.",
        "st.title": "⚙️ <b>Настройки</b>",
        "st.digest": "Ежедневная сводка: <b>{state}</b>, в {time} (UTC{tz})",
        "st.on": "вкл", "st.off": "выкл", "st.lang": "Язык: русский",
        "st.toggle_on": "🔕 Выключить ежедневную сводку", "st.toggle_off": "📨 Включить ежедневную сводку",
        "st.hour": "🕘 {time}", "st.send": "📨 Прислать сводку сейчас", "st.langb": "🇬🇧 English",
        "st.chat": "Этот чат: <code>{chat}</code>", "st.minus": "−1 ч", "st.plus": "+1 ч",
        "err": "⚠️ Не удалось получить данные: {err}",
        "pair": "👋 Это бот trafficmap.\n\nID вашего чата: <code>{chat}</code>\n\nНа сервере впишите его в .env:\n<code>TELEGRAM_CHAT_ID={chat}</code>\nи запустите <code>./trafficmap.sh up</code>.",
        "digest.title": "📋 <b>Ежедневная сводка</b> · {server}",
        "ago.s": "{n} с", "ago.m": "{n} мин", "ago.h": "{n} ч", "ago.d": "{n} д",
        "kb.summary": "📋 Сводка", "kb.attacks": "🛡 Атаки", "kb.server": "🖥 Сервер", "kb.menu": "☰ Меню",
        "cmd.menu": "Все разделы", "cmd.summary": "Сводка", "cmd.attacks": "Веб-атаки",
        "cmd.ssh": "SSH", "cmd.exposed": "Утёкшие файлы", "cmd.countries": "Страны",
        "cmd.server": "Сервер", "cmd.alerts": "Тревоги и заглушки", "cmd.health": "Всё ли работает",
        "cmd.ip": "Проверить IP-адрес", "cmd.settings": "Сводка, язык",
    },
}

# Russian alert texts; English ones come from the rule's summary.
def load_alerts_ru():
    """Alert names and texts in Russian, by rule title, from the file that
    trafficmap.sh reads too (config/i18n/alerts.ru.tsv; /app in the
    container). Without it the alerts stay in English."""
    here = os.path.dirname(os.path.abspath(__file__))
    names, texts = {}, {}
    for path in (os.path.join(here, "alerts.ru.tsv"), os.path.join(here, "..", "config", "i18n", "alerts.ru.tsv")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    cols = line.rstrip("\n").split("\t")
                    if line.startswith("#") or len(cols) < 4:
                        continue
                    names[cols[0]], texts[cols[0]] = cols[2], cols[3]
            break
        except OSError:
            continue
    return names, texts


ALERT_NAMES_RU, ALERTS_RU = load_alerts_ru()

# ----------------------------------------------------------------- state ----

_lock = threading.Lock()
state = {"lang": os.environ.get("BOT_LANG", "en") if os.environ.get("BOT_LANG") in T else "en",
         "digest_on": True, "digest_hour": 9, "tz_min": int(os.environ.get("BOT_TZ_OFFSET_MIN") or 0), "digest_done": "", "alerts": {}}


def load_state():
    try:
        with open(STATE_FILE) as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            state.update({k: v for k, v in saved.items() if k in state})
    except (OSError, ValueError):
        pass


def save_state():
    with _lock:
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(state, f)
            os.replace(tmp, STATE_FILE)
        except OSError as e:
            log(f"could not save the settings: {e}")


def t(key, **kw):
    s = T[state["lang"]].get(key) or T["en"].get(key, key)
    return s.format(**kw) if kw else s


def log(msg):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg, flush=True)


# ---------------------------------------------------------------- format ----

e = html.escape


def num(v):
    v = int(round(v or 0))
    return f"{v:,}".replace(",", " ")


def flag(cc):
    cc = (cc or "").upper()
    if len(cc) != 2 or not cc.isalpha():
        return "🏳"
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc)


def size(b):
    b = float(b or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or unit == "TB":
            return f"{b:.0f} {unit}" if unit in ("B", "KB") else f"{b:.1f} {unit}"
        b /= 1024
    return ""


def duration(sec):
    sec = max(0, int(sec or 0))
    if sec < 60:
        return t("ago.s", n=sec)
    if sec < 3600:
        return t("ago.m", n=sec // 60)
    if sec < 2 * 86400:
        return t("ago.h", n=sec // 3600)
    return t("ago.d", n=sec // 86400)


def ms(v):
    if v is None or v < 0.001:
        return "<1 ms"
    return f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"


BARS = "▁▂▃▄▅▆▇█"


def spark(values):
    if not values or max(values) <= 0:
        return ""
    top = max(values)
    return "".join(BARS[min(7, int(v / top * 7.999))] for v in values)


def short(s, n=60):
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def local_time(ts):
    return datetime.fromtimestamp(ts, timezone(timedelta(minutes=state["tz_min"])))


def tz_label():
    m = state["tz_min"]
    sign = "+" if m >= 0 else "−"
    h, mm = divmod(abs(m), 60)
    return f"{sign}{h}" + (f":{mm:02d}" if mm else "")


def clip(text):
    return text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT].rsplit("\n", 1)[0] + "\n…"


# ------------------------------------------------------------------ HTTP ----


def http(url, data=None, headers=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body) if body else None


class QueryError(Exception):
    pass


def _query(base, path, params, timeout=40):
    url = f"{base}{path}?{urllib.parse.urlencode(params)}"
    try:
        r = http(url, timeout=timeout)
    except urllib.error.HTTPError as err:
        detail = err.read(300).decode("utf-8", "replace").strip()
        raise QueryError(f"{base.split('//')[-1]}: {err.code} {detail}") from None
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise QueryError(f"{base.split('//')[-1]}: {getattr(err, 'reason', err)}") from None
    if not r or r.get("status") != "success":
        raise QueryError(f"{base.split('//')[-1]}: {r and r.get('error')}")
    return r["data"]


def vector(base, expr):
    """[(labels, value)] of an instant query."""
    path = "/loki/api/v1/query" if base == LOKI else "/api/v1/query"
    data = _query(base, path, {"query": expr, "time": f"{time.time():.3f}"})
    return [(s.get("metric", {}), float(s["value"][1])) for s in data.get("result", [])]


def scalar(base, expr):
    return sum(v for _, v in vector(base, expr))


def top(base, expr, label, n=5):
    rows = [(m.get(label, ""), v) for m, v in vector(base, expr) if v > 0]
    return sorted(rows, key=lambda r: -r[1])[:n]


def series(expr, rng):
    """Values per step of a Loki metric query over the range, oldest first."""
    sec = RANGES[rng]
    step = {"1h": 300, "24h": 3600, "7d": 6 * 3600}[rng]
    end = int(time.time()) // step * step + step
    start = end - sec
    data = _query(LOKI, "/loki/api/v1/query_range", {
        "query": expr.replace("$step", f"{step}s"), "start": start, "end": end, "step": step})
    points = {}
    for s in data.get("result", []):
        for ts, v in s.get("values", []):
            points[int(float(ts))] = points.get(int(float(ts)), 0) + float(v)
    return [points.get(start + step * (i + 1), 0) for i in range(sec // step)]


def lines(expr, rng="7d", limit=5):
    end = time.time_ns()
    data = _query(LOKI, "/loki/api/v1/query_range", {
        "query": expr, "start": end - RANGES[rng] * 10**9, "end": end,
        "limit": limit, "direction": "backward"})
    out = []
    for s in data.get("result", []):
        for ts, line in s.get("values", []):
            out.append((int(ts) / 1e9, s.get("stream", {}), line))
    return sorted(out, key=lambda r: -r[0])[:limit]


def grafana(path, data=None, method=None):
    auth = base64.b64encode(f"admin:{GRAFANA_PASSWORD}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
    body = json.dumps(data).encode() if data is not None else None
    try:
        return http(GRAFANA + path, body, headers, method, timeout=20)
    except urllib.error.HTTPError as err:
        raise QueryError(f"grafana: {err.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise QueryError(f"grafana: {getattr(err, 'reason', err)}") from None


# -------------------------------------------------------------- Telegram ----


def tg(method, **params):
    data = json.dumps(params).encode()
    try:
        r = http(f"{API}/bot{TOKEN}/{method}", data, {"Content-Type": "application/json"},
                 timeout=params.get("timeout", 0) + 30)
        return r.get("result") if r else None
    except urllib.error.HTTPError as err:
        try:
            desc = json.loads(err.read(2000)).get("description", "")
        except ValueError:
            desc = ""
        if "message is not modified" not in desc:
            log(f"telegram {method}: {err.code} {desc}")
        if err.code == 429:
            time.sleep(3)
    except (urllib.error.URLError, OSError, ValueError) as err:
        log(f"telegram {method}: {getattr(err, 'reason', err)}")
    return None


def send(chat, text, kb=None, reply_kb=None):
    params = {"chat_id": chat, "text": clip(text), "parse_mode": "HTML",
              "link_preview_options": {"is_disabled": True}}
    if kb is not None:
        params["reply_markup"] = {"inline_keyboard": kb}
    elif reply_kb is not None:
        params["reply_markup"] = reply_kb
    return tg("sendMessage", **params)


def edit(chat, message_id, text, kb):
    return tg("editMessageText", chat_id=chat, message_id=message_id, text=clip(text),
              parse_mode="HTML", link_preview_options={"is_disabled": True},
              reply_markup={"inline_keyboard": kb})


def btn(text, data):
    return {"text": text, "callback_data": data[:64]}


def public_url(path=""):
    """A link button target, only for an address a phone can open."""
    u = urllib.parse.urlparse(GRAFANA_PUBLIC)
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    if u.hostname in ("localhost", "127.0.0.1", "::1") or u.hostname.endswith(".localhost"):
        return None
    return GRAFANA_PUBLIC + path


def nav(view, rng):
    """Range buttons, refresh and menu under a view."""
    row = [btn(("• " if r == rng else "") + t("range." + r), f"v:{view}:{r}") for r in RANGES]
    return [row, [btn(t("refresh"), f"v:{view}:{rng}"), btn(t("back"), "v:menu:24h")]]


def reply_keyboard():
    return {"keyboard": [[{"text": t("kb.summary")}, {"text": t("kb.attacks")}],
                         [{"text": t("kb.server")}, {"text": t("kb.menu")}]],
            "resize_keyboard": True, "is_persistent": True}


def set_commands():
    names = ["menu", "summary", "attacks", "ssh", "exposed", "countries", "server", "alerts",
             "health", "ip", "settings"]
    # The command list in both languages: Telegram shows each person the one
    # of their app's language (English for any language but Russian).
    for lang, code in (("en", None), ("ru", "ru")):
        cmds = [{"command": n, "description": T[lang]["cmd." + n]} for n in names]
        if code:
            tg("setMyCommands", commands=cmds, language_code=code)
        else:
            tg("setMyCommands", commands=cmds)


# ----------------------------------------------------------------- views ----


def view_menu(rng="24h"):
    lines_ = [t("menu.title", server=e(SERVER))]
    try:
        visits = scalar(LOKI, 'sum(count_over_time({job="web", category="visit"} [24h]))')
        attacks = scalar(LOKI, f'sum(count_over_time({{job="web", category=~"{ATTACKS}"}} [24h]))')
        ssh = scalar(LOKI, f'sum(count_over_time({{job="ssh", category=~"{SSH_TRIES}"}} [24h]))')
        exposed = len(vector(LOKI, 'sum by (uri) (count_over_time({job="web", category="exposed"} | json uri="request.uri" [7d]))'))
        lines_.append(t("menu.line", visits=num(visits), attacks=num(attacks), ssh=num(ssh)))
        if exposed:
            lines_.append(t("menu.exposed", n=exposed))
    except QueryError as err:
        lines_.append(t("err", err=e(str(err))))
    lines_.append("")
    lines_.append(t("menu.hint"))
    kb = [[btn(t("b.summary"), "v:sum:24h"), btn(t("b.countries"), "v:co:24h")],
          [btn(t("b.attacks"), "v:at:24h"), btn(t("b.ssh"), "v:ssh:24h")],
          [btn(t("b.exposed"), "v:ex:7d"), btn(t("b.server"), "v:sv:24h")],
          [btn(t("b.alerts"), "v:al:24h"), btn(t("b.health"), "v:he:24h")],
          [btn(t("b.ip"), "ask:ip"), btn(t("b.settings"), "v:st:24h")],
          [btn(("• " if state["lang"] == "en" else "") + "🇬🇧 English", "lang:en"),
           btn(("• " if state["lang"] == "ru" else "") + "🇷🇺 Русский", "lang:ru")]]
    url = public_url()
    if url:
        kb.append([{"text": t("b.grafana"), "url": url}])
    return "\n".join(lines_), kb


def summary_text(rng):
    r = rng
    exposed = top(LOKI, f'sum by (uri) (count_over_time({{job="web", category="exposed"}} | json uri="request.uri" [{r}]))', "uri")
    visits = series('sum(count_over_time({job="web", category="visit"} [$step]))', rng)
    bots = scalar(LOKI, f'sum(count_over_time({{job="web", category="bot"}} [{r}]))')
    attacks = series(f'sum(count_over_time({{job="web", category=~"{ATTACKS}"}} [$step]))', rng)
    most = top(LOKI, f'sum by (country) (count_over_time({{job="web", category=~"{ATTACKS}"}} [{r}]))', "country", 3)
    ssh = scalar(LOKI, f'sum(count_over_time({{job="ssh", category=~"{SSH_TRIES}"}} [{r}]))')
    banned = scalar(LOKI, f'sum(count_over_time({{category=~"ssh_banned|crowdsec_ban"}} [{r}]))')
    logins, login_cc = top_ips('{job="ssh", category="ssh_login"}', r)
    errors = scalar(LOKI, f'sum(count_over_time({{job="web", category=~"visit|bot"}} | json status="status" | status >= 500 [{r}]))')
    p95 = vector(LOKI, f'quantile_over_time(0.95, {{job="web", category="visit"}} | json duration="duration" | unwrap duration | __error__="" [{r}])')
    out = []
    if exposed:
        out.append(t("sum.exposed", list=", ".join(f"<code>{e(short(u, 50))}</code> ({num(n)})" for u, n in exposed)))
    else:
        out.append(t("sum.noexposed"))
    out.append(t("sum.visits", n=num(sum(visits))) + "  " + spark(visits))
    out.append(t("sum.bots", n=num(bots)))
    line = t("sum.attacks", n=num(sum(attacks))) + "  " + spark(attacks)
    if most:
        line += "\n    " + t("sum.most", list=", ".join(f"{flag(c)} {e(c)} {num(n)}" for c, n in most))
    out.append(line)
    out.append(t("sum.ssh", n=num(ssh), b=num(banned)))
    if logins:
        out.append(t("sum.logins", list=", ".join(
            f"<code>{e(ip)}</code> {flag(login_cc.get(ip))} ×{num(n)}" for ip, n in logins)))
    out.append(t("sum.errors", n=num(errors), p95=ms(p95[0][1] if p95 else None)))
    try:
        cpu = scalar(PROM, '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])))')
        mem = scalar(PROM, "100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))")
        disk = scalar(PROM, '100 * (1 - max(node_filesystem_avail_bytes{mountpoint="/"}) / max(node_filesystem_size_bytes{mountpoint="/"}))')
        out.append(t("sum.server", cpu=f"{cpu:.0f}", mem=f"{mem:.0f}", disk=f"{disk:.0f}"))
    except QueryError:
        pass
    return "\n".join(out)


def view_sum(rng):
    text = t("sum.title", range=t("range." + rng), server=e(SERVER)) + "\n\n" + summary_text(rng)
    return text, nav("sum", rng)


def country_rows(rows):
    if not rows:
        return "  " + t("none")
    return "\n".join(f"  {flag(c)} {e(c) or '—'}  {num(n)}" for c, n in rows)


def view_co(rng):
    visits = top(LOKI, f'sum by (country) (count_over_time({{job="web", category=~"visit|bot"}} [{rng}]))', "country", 10)
    attacks = top(LOKI, f'sum by (country) (count_over_time({{category=~"{ATTACKS}|{SSH_TRIES}"}} [{rng}]))', "country", 10)
    text = "\n".join([t("co.title", range=t("range." + rng)), "", t("co.visits"), country_rows(visits),
                      "", t("co.attacks"), country_rows(attacks)])
    return text, nav("co", rng)


def ip_rows(rows, cc):
    return "\n".join(f"  {i}. {flag(cc.get(ip))} <code>{e(ip)}</code>  {num(n)}" for i, (ip, n) in enumerate(rows, 1))


def ip_buttons(ips):
    row, kb = [], []
    for ip in ips:
        row.append(btn("🔎 " + short(ip, 20), "ip:" + ip))
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    return kb


def top_ips(selector, rng, n=5):
    v = vector(LOKI, f"sum by (ip, country) (count_over_time({selector} [{rng}]))")
    totals, cc = {}, {}
    for m, val in v:
        ip = m.get("ip", "")
        if ip:
            totals[ip] = totals.get(ip, 0) + val
            cc[ip] = m.get("country", "")
    return sorted(totals.items(), key=lambda r: -r[1])[:n], cc


def view_at(rng):
    sel = f'{{job="web", category=~"{ATTACKS}"}}'
    kinds = top(LOKI, f"sum by (category) (count_over_time({sel} [{rng}]))", "category", 10)
    paths = top(LOKI, f'topk(7, sum by (path) (count_over_time({sel} | regexp `"uri":"(?P<path>[^"?]*)` [{rng}])))', "path", 7)
    ips, cc = top_ips(sel, rng)
    out = [t("at.title", range=t("range." + rng), n=num(sum(n for _, n in kinds))), ""]
    if kinds:
        out.append(t("at.kinds") + ": " + " · ".join(f"{t('cat.' + k)} {num(n)}" for k, n in kinds))
    if paths:
        out += ["", t("at.paths")] + [f"  <code>{e(short(p, 50))}</code>  {num(n)}" for p, n in paths]
    if ips:
        out += ["", t("at.ips"), ip_rows(ips, cc)]
    return "\n".join(out), ip_buttons([ip for ip, _ in ips]) + nav("at", rng)


def view_ssh(rng):
    tries = top(LOKI, f'sum by (category) (count_over_time({{job="ssh", category=~"{SSH_TRIES}"}} [{rng}]))', "category", 5)
    bans = top(LOKI, f'sum by (category) (count_over_time({{category=~"ssh_banned|crowdsec_ban"}} [{rng}]))', "category", 5)
    logins, lcc = top_ips('{job="ssh", category="ssh_login"}', rng, 10)
    users = top(LOKI, 'topk(8, sum by (user) (count_over_time({job="ssh", category=~"ssh_bruteforce"} '
                      f'| regexp `(?:[Ii]nvalid user |Failed \\S+ for (?:invalid user )?)(?P<user>\\S+) from` [{rng}])))',
                "user", 8)
    ips, cc = top_ips(f'{{job="ssh", category=~"{SSH_TRIES}"}}', rng)
    out = [t("ssh.title", range=t("range." + rng), n=num(sum(n for _, n in tries)))]
    if tries:
        out.append(" · ".join(f"{t('cat.' + k)} {num(n)}" for k, n in tries))
    out.append("")
    out.append(t("ssh.bans", list=", ".join(f"{t('cat.' + k)} {num(n)}" for k, n in bans) or t("none")))
    if logins:
        out += [t("ssh.logins"), ip_rows(logins, lcc)]
    else:
        out.append(t("ssh.nologins"))
    if users:
        out += ["", t("ssh.users"), "  " + ", ".join(f"<code>{e(short(u, 24))}</code> {num(n)}" for u, n in users)]
    if ips:
        out += ["", t("at.ips"), ip_rows(ips, cc)]
    kb = ip_buttons([ip for ip, _ in logins][:2] + [ip for ip, _ in ips][:4]) + nav("ssh", rng)
    return "\n".join(out), kb


def view_ex(rng):
    rows = top(LOKI, f'sum by (uri) (count_over_time({{job="web", category="exposed"}} | json uri="request.uri" [{rng}]))', "uri", 15)
    out = [t("ex.title", range=t("range." + rng)), ""]
    if rows:
        out += [f"  <code>{e(short(u, 70))}</code>  ×{num(n)}" for u, n in rows]
        ips, cc = top_ips('{job="web", category="exposed"}', rng)
        out += ["", t("ex.advice")]
        if ips:
            out += ["", t("at.ips"), ip_rows(ips, cc)]
        return "\n".join(out), ip_buttons([ip for ip, _ in ips][:4]) + nav("ex", rng)
    out.append(t("ex.none"))
    return "\n".join(out), nav("ex", rng)


CONTAINERS = ('sum by (container_name) (sum by (container_id) ({m}) * on (container_id) group_left (container_name) '
              '(max by (container_id, container_name) (up{{job="docker_names"}}) * 0 + 1))')


def view_sv(rng):
    q = lambda x: scalar(PROM, x)  # noqa: E731
    cpu = q('100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])))')
    load = q("max(node_load1) / count(count by (cpu) (node_cpu_seconds_total))")
    total = q("sum(node_memory_MemTotal_bytes)")
    avail = q("sum(node_memory_MemAvailable_bytes)")
    disk = q('100 * (1 - max(node_filesystem_avail_bytes{mountpoint="/"}) / max(node_filesystem_size_bytes{mountpoint="/"}))')
    free = q('max(node_filesystem_avail_bytes{mountpoint="/"})')
    rx = q('sum(rate(node_network_receive_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[5m]))')
    tx = q('sum(rate(node_network_transmit_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[5m]))')
    up = q("max(time() - node_boot_time_seconds)")
    mem = top(PROM, CONTAINERS.format(m="container_memory_working_set_bytes"), "container_name", 8)
    cpus = dict(top(PROM, CONTAINERS.format(m="rate(container_cpu_usage_seconds_total[5m])"), "container_name", 50))
    out = [t("sv.title", server=e(SERVER)), "",
           t("sv.cpu", cpu=f"{cpu:.0f}", load=f"{load:.2f}"),
           t("sv.mem", mem=f"{100 * (1 - avail / total):.0f}" if total else "?", used=size(total - avail), total=size(total)),
           t("sv.disk", disk=f"{disk:.0f}", free=size(free)),
           t("sv.net", rx=size(rx), tx=size(tx)),
           t("sv.up", up=duration(up))]
    if mem:
        out += ["", t("sv.ctop")] + [
            f"  {e(short(n.lstrip('/'), 28))}  {size(v)} · CPU {100 * cpus.get(n, 0):.0f}%" for n, v in mem]
    return "\n".join(out), [[btn(t("refresh"), "v:sv:24h"), btn(t("back"), "v:menu:24h")]]


def alert_name(labels):
    name = labels.get("alertname", "?")
    return ALERT_NAMES_RU.get(name, name) if state["lang"] == "ru" else name


def alert_text(a):
    labels, ann = a.get("labels", {}), a.get("annotations", {})
    name = labels.get("alertname", "")
    if state["lang"] == "ru" and name in ALERTS_RU:
        vals = {k: (f"{v:.0f}" if isinstance(v, (int, float)) else v) for k, v in (a.get("values") or {}).items()}
        try:
            return ALERTS_RU[name].format(**{**labels, **vals})
        except (KeyError, IndexError, ValueError):
            pass
    return ann.get("summary") or ann.get("description") or ""


def remember_alert(labels):
    """Keep the labels for the mute buttons; callback data holds 64 bytes."""
    key = hmac.new(b"tm", json.dumps(labels, sort_keys=True).encode(), "sha256").hexdigest()[:16]
    with _lock:
        state["alerts"][key] = {k: v for k, v in labels.items() if not k.startswith("__")}
        while len(state["alerts"]) > 300:
            state["alerts"].pop(next(iter(state["alerts"])))
    return key


def alert_buttons(labels):
    key = remember_alert(labels)
    kb = [[btn(t("al.mute1"), f"mute:{key}:1"), btn(t("al.mute24"), f"mute:{key}:24")]]
    if labels.get("ip"):
        kb[0].append(btn("🔎 " + short(labels["ip"], 20), "ip:" + labels["ip"]))
    return kb


def view_al(rng):
    try:
        alerts = grafana("/api/alertmanager/grafana/api/v2/alerts?active=true&silenced=false&inhibited=false") or []
        silences = [s for s in grafana("/api/alertmanager/grafana/api/v2/silences") or []
                    if s.get("status", {}).get("state") == "active"]
    except QueryError as err:
        return t("al.nograf", err=e(str(err))), [[btn(t("refresh"), "v:al:24h"), btn(t("back"), "v:menu:24h")]]
    out, kb = [t("al.title"), ""], []
    if not alerts:
        out.append(t("al.none"))
    for a in alerts[:8]:
        labels = a.get("labels", {})
        out += [t("al.firing", name=e(alert_name(labels))), e(alert_text(a)), ""]
        b = alert_buttons(labels)[0]
        b[0]["text"] = short(alert_name(labels), 16) + " " + b[0]["text"]
        kb.append(b[:2])
    if silences:
        out.append(t("al.muted"))
        for s in silences[:8]:
            m = {x["name"]: x["value"] for x in s.get("matchers", [])}
            name = alert_name(m)
            extra = m.get("ip") or m.get("uri") or ""
            end = local_time(parse_time(s.get("endsAt"))).strftime("%d.%m %H:%M")
            out.append(f"  🔕 {e(name)} {e(short(extra, 30))} — {t('al.until', t=end)}")
            kb.append([btn(t("al.unmute", name=short(name + (' ' + extra if extra else ''), 30)), "unmute:" + s["id"])])
    kb.append([btn(t("refresh"), "v:al:24h"), btn(t("back"), "v:menu:24h")])
    return "\n".join(out), kb


def parse_time(s):
    try:
        return datetime.fromisoformat((s or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def mute(key, hours):
    labels = state["alerts"].get(key)
    if not labels:
        return t("al.gone")
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=hours)
    grafana("/api/alertmanager/grafana/api/v2/silences", {
        "matchers": [{"name": k, "value": v, "isRegex": False, "isEqual": True} for k, v in labels.items()],
        "startsAt": now.isoformat(), "endsAt": end.isoformat(),
        "createdBy": "trafficmap bot", "comment": "Muted from Telegram"}, "POST")
    return t("al.mutedok", t=local_time(end.timestamp()).strftime("%d.%m %H:%M"))


def view_he(rng):
    out = [t("he.title"), ""]
    for name, url in (("Loki", LOKI + "/ready"), ("Prometheus", PROM + "/-/ready"), ("Grafana", GRAFANA + "/api/health")):
        try:
            urllib.request.urlopen(url, timeout=10).read()
            out.append(t("he.ok", name=name))
        except (urllib.error.URLError, OSError) as err:
            out.append(t("he.bad", name=name, err=e(str(getattr(err, "reason", err)))))
    try:
        jobs = top(LOKI, 'sum by (job) (count_over_time({job=~".+"} [1h]))', "job", 10)
        out += ["", t("he.logs"), "  " + (" · ".join(f"{e(j)} {num(n)}" for j, n in jobs) or t("none"))]
        last = lines('{job="web"}', "24h", 1)
        out.append(t("he.lastweb", ago=duration(time.time() - last[0][0])) if last else t("he.noweb"))
    except QueryError as err:
        out.append(t("err", err=e(str(err))))
    try:
        down = [m.get("job", "?") for m, v in vector(PROM, 'up{job!="docker_names"} == 0')]
        if down:
            out.append(t("he.targets", list=", ".join(e(d) for d in down)))
    except QueryError:
        pass
    return "\n".join(out), [[btn(t("refresh"), "v:he:24h"), btn(t("back"), "v:menu:24h")]]


def view_st(rng, chat=""):
    on = state["digest_on"]
    hhmm = f"{state['digest_hour']:02d}:00"
    text = "\n".join([t("st.title"), "",
                      t("st.digest", state=t("st.on") if on else t("st.off"), time=hhmm, tz=tz_label()),
                      t("st.lang"), t("st.chat", chat=e(str(chat)))])
    kb = [[btn(t("st.toggle_on") if on else t("st.toggle_off"), "set:digest")],
          [btn(t("st.minus"), "set:h-"), btn(t("st.hour", time=hhmm), "set:noop"), btn(t("st.plus"), "set:h+")],
          [btn("UTC −30m", "set:tz-"), btn("UTC" + tz_label(), "set:noop"), btn("UTC +30m", "set:tz+")],
          [btn(t("st.langb"), "set:lang"), btn(t("st.send"), "set:send")],
          [btn(t("back"), "v:menu:24h")]]
    return text, kb


IP_NET = re.compile(r"^([0-9a-fA-F]+(?::[0-9a-fA-F]+){0,2}):[0-9a-fA-F:.]*$")


def stored_forms(ip):
    """The address, and its network as trafficmap stores it for visitors."""
    if ip.version == 4:
        return [str(ip), str(ip).rsplit(".", 1)[0] + ".0"]
    s = ip.compressed
    return [s, IP_NET.sub(r"\1::", s)]


def describe_line(stream, line):
    try:
        j = json.loads(line)
    except ValueError:
        j = None
    if isinstance(j, dict) and isinstance(j.get("request"), dict):
        r = j["request"]
        return f"{r.get('method', '')} {short(str(r.get('uri', '')), 50)} → {j.get('status', '')}"
    m = re.search(r"(?:sshd(?:-session)?\[\d+\]: |\] |: )(.*)$", line)
    return short(m.group(1) if m else line, 70)


def view_ip(raw):
    try:
        ip = ipaddress.ip_address(raw.strip())
    except ValueError:
        return t("ip.bad"), [[btn(t("back"), "v:menu:24h")]]
    forms = list(dict.fromkeys(stored_forms(ip)))
    flt = " or ".join(f'ip="{f}"' for f in forms)
    cats = top(LOKI, f'sum by (category) (count_over_time({{job=~".+"}} | {flt} [7d]))', "category", 15)
    out = [t("ip.title", ip=e(str(ip)))]
    recent = lines(f'{{job=~".+"}} | {flt}', "7d", 6) if cats else []
    if recent:
        s = recent[0][1]
        place = ", ".join(x for x in (s.get("city"), s.get("country_name")) if x)
        if place:
            out.append(t("ip.where", flag=flag(s.get("country")), place=e(place)))
        if s.get("org"):
            out.append(t("ip.org", org=e(s.get("org")) + (f" (AS{e(s['asn'])})" if s.get("asn") else "")))
    if any(s.get("ip") != str(ip) for _, s, _ in recent):
        out.append(t("ip.net", net=e(forms[1])))
    out.append("")
    if not cats:
        out.append(t("ip.none"))
    else:
        out.append(t("ip.events") + ": " + " · ".join(f"{t('cat.' + c)} {num(n)}" for c, n in cats))
        out += ["", t("ip.last")]
        for ts, s, line in recent:
            out.append(f"  {local_time(ts).strftime('%d.%m %H:%M')} {t('cat.' + s.get('category', ''))}: "
                       f"<code>{e(describe_line(s, line))}</code>")
    kb = []
    if not ip.is_private:
        kb.append([{"text": t("ip.abuse"), "url": f"https://www.abuseipdb.com/check/{ip}"}])
    kb.append([btn(t("refresh"), "ip:" + str(ip)), btn(t("back"), "v:menu:24h")])
    return "\n".join(out), kb


VIEWS = {"menu": view_menu, "sum": view_sum, "co": view_co, "at": view_at, "ssh": view_ssh,
         "ex": view_ex, "sv": view_sv, "al": view_al, "he": view_he, "st": view_st}


def render(view, rng, chat=""):
    if rng not in RANGES:
        rng = "24h"
    try:
        if view == "st":
            return view_st(rng, chat)
        return VIEWS.get(view, view_menu)(rng)
    except QueryError as err:
        return t("err", err=e(str(err))), [[btn(t("refresh"), f"v:{view}:{rng}"), btn(t("back"), "v:menu:24h")]]


# -------------------------------------------------------------- handlers ----

COMMANDS = {"start": "menu", "menu": "menu", "help": "menu", "summary": "sum", "countries": "co",
            "attacks": "at", "ssh": "ssh", "exposed": "ex", "server": "sv", "alerts": "al",
            "health": "he", "settings": "st"}
_paired_hint = {}


def allowed(chat):
    return str(chat) in CHATS


def on_message(msg):
    chat = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    if chat is None:
        return
    if not allowed(chat):
        # Until a chat is set, tell whoever writes their chat ID, at most once
        # a minute per chat; once one is set, say nothing to strangers.
        if not CHATS and time.time() - _paired_hint.get(chat, 0) > 60:
            _paired_hint[chat] = time.time()
            send(chat, t("pair", chat=chat))
        log(f"message from chat {chat} ignored: not in TELEGRAM_CHAT_ID")
        return
    if not text:
        return
    if text.startswith("/"):
        cmd, _, arg = text[1:].partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "ip":
            if arg.strip():
                return send(chat, *view_ip(arg))
            return send(chat, t("ip.ask"))
        view = COMMANDS.get(cmd, "menu")
        if cmd == "start":
            send(chat, t("welcome"), reply_kb=reply_keyboard())
        rng = arg.strip() if arg.strip() in RANGES else ("7d" if view == "ex" else "24h")
        return send(chat, *render(view, rng, chat))
    for lang in T.values():
        for key, view in (("kb.summary", "sum"), ("kb.attacks", "at"), ("kb.server", "sv"), ("kb.menu", "menu")):
            if text == lang[key]:
                return send(chat, *render(view, "24h", chat))
    candidate = text.strip("[]")
    try:
        ipaddress.ip_address(candidate)
        return send(chat, *view_ip(candidate))
    except ValueError:
        pass
    send(chat, *render("menu", "24h", chat))


def on_callback(cb):
    msg = cb.get("message") or {}
    chat = msg.get("chat", {}).get("id")
    data = cb.get("data") or ""
    if chat is None or not allowed(chat):
        tg("answerCallbackQuery", callback_query_id=cb["id"])
        return
    toast = ""
    kind, _, rest = data.partition(":")
    text = kb = None
    try:
        if kind == "v":
            view, _, rng = rest.partition(":")
            text, kb = render(view, rng, chat)
        elif kind == "ip":
            text, kb = view_ip(rest)
        elif kind == "ask":
            toast = t("ip.ask")
        elif kind == "mute":
            key, _, hours = rest.partition(":")
            toast = mute(key, 1 if hours == "1" else 24)
            if msg.get("text", "").startswith("🔔"):
                text, kb = view_al("24h")
            else:
                # The alert message itself: say it is muted, drop the buttons.
                text = e(msg.get("text", "")) + "\n\n🔕 " + e(toast)
                kb = [[btn(t("b.alerts"), "v:al:24h"), btn(t("menu"), "v:menu:24h")]]
        elif kind == "unmute":
            if re.fullmatch(r"[0-9a-fA-F-]{1,64}", rest):
                grafana(f"/api/alertmanager/grafana/api/v2/silence/{rest}", method="DELETE")
                toast = t("al.unmutedok")
            text, kb = view_al("24h")
        elif kind == "lang" and rest in T:
            if rest != state["lang"]:
                with _lock:
                    state["lang"] = rest
                save_state()
                send(chat, t("st.lang"), reply_kb=reply_keyboard())
            text, kb = view_menu()
        elif kind == "set":
            toast = settings(rest, chat)
            text, kb = view_st("24h", chat)
    except QueryError as err:
        toast = short(str(err), 180)
    tg("answerCallbackQuery", callback_query_id=cb["id"], text=toast[:190])
    if text is not None:
        edit(chat, msg.get("message_id"), text, kb)


def settings(action, chat):
    with _lock:
        if action == "digest":
            state["digest_on"] = not state["digest_on"]
        elif action == "h+":
            state["digest_hour"] = (state["digest_hour"] + 1) % 24
        elif action == "h-":
            state["digest_hour"] = (state["digest_hour"] - 1) % 24
        elif action == "tz+":
            state["tz_min"] = min(14 * 60, state["tz_min"] + 30)
        elif action == "tz-":
            state["tz_min"] = max(-12 * 60, state["tz_min"] - 30)
        elif action == "lang":
            state["lang"] = "en" if state["lang"] == "ru" else "ru"
        elif action == "send":
            pass
        else:
            return ""
        if action in ("h+", "h-", "tz+", "tz-") and due():
            # Moving the hour onto the current one should not send at once.
            state["digest_done"] = today_key()
    save_state()
    if action == "lang":
        send(chat, t("st.lang"), reply_kb=reply_keyboard())
    if action == "send":
        send_digest([chat])
    return ""


# ---------------------------------------------------------------- digest ----


def today_key():
    return local_time(time.time()).strftime("%Y-%m-%d")


def due():
    now = local_time(time.time())
    return now.hour == state["digest_hour"] or (now.hour == (state["digest_hour"] + 1) % 24 and now.minute < 30)


def send_digest(chats):
    try:
        text = t("digest.title", server=e(SERVER)) + "\n\n" + summary_text("24h")
    except QueryError as err:
        text = t("digest.title", server=e(SERVER)) + "\n\n" + t("err", err=e(str(err)))
    kb = [[btn(t("b.attacks"), "v:at:24h"), btn(t("b.ssh"), "v:ssh:24h")],
          [btn(t("b.server"), "v:sv:24h"), btn(t("menu"), "v:menu:24h")]]
    for chat in chats:
        send(chat, text, kb)


def scheduler():
    while True:
        try:
            if CHATS and state["digest_on"] and due() and state["digest_done"] != today_key():
                with _lock:
                    state["digest_done"] = today_key()
                save_state()
                send_digest(CHATS)
        except Exception as err:  # keep the loop alive
            log(f"digest: {err}")
        time.sleep(30)


# --------------------------------------------------------------- webhook ----


def on_alerts(payload):
    """Grafana's webhook body: one message per alert, with mute buttons."""
    for a in (payload.get("alerts") or [])[:20]:
        labels = a.get("labels") or {}
        resolved = a.get("status") == "resolved"
        if resolved and labels.get("event") == "true":
            continue  # an exposed file or a login happened; nothing to resolve
        name = e(alert_name(labels))
        head = t("al.resolved", name=name) if resolved else t("al.firing", name=name)
        text = f"{head}\n{e(alert_text(a))}\n<i>{e(SERVER)}</i>"
        kb = None if resolved else alert_buttons(labels)
        if kb is not None:
            kb.append([btn(t("b.alerts"), "v:al:24h"), btn(t("menu"), "v:menu:24h")])
        for chat in CHATS:
            send(chat, text, kb)
    save_state()


class Hook(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def do_POST(self):
        got = self.headers.get("Authorization", "")
        if self.path != "/alert" or not WEBHOOK_SECRET or not hmac.compare_digest(
                got.encode(), f"Bearer {WEBHOOK_SECRET}".encode()):
            self.send_response(403)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 1 << 20:
            self.send_response(413)
            self.end_headers()
            return
        try:
            payload = json.loads(self.rfile.read(n))
        except ValueError:
            self.send_response(400)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        threading.Thread(target=on_alerts, args=(payload,), daemon=True).start()

    def log_message(self, *args):
        pass


# ------------------------------------------------------------------ main ----


def poll():
    offset = 0
    while True:
        updates = tg("getUpdates", offset=offset, timeout=50, allowed_updates=["message", "callback_query"])
        if updates is None:
            time.sleep(5)
            continue
        for u in updates:
            offset = max(offset, u["update_id"] + 1)
            try:
                if "message" in u:
                    on_message(u["message"])
                elif "callback_query" in u:
                    on_callback(u["callback_query"])
            except Exception as err:  # one bad update must not stop the bot
                log(f"update {u.get('update_id')}: {type(err).__name__}: {err}")


def main():
    if not TOKEN:
        log("TELEGRAM_BOT_TOKEN is not set")
        sys.exit(1)
    load_state()
    me = tg("getMe")
    if not me:
        log("Telegram did not accept the token or cannot be reached; retrying")
    else:
        log(f"bot @{me.get('username')} for chat(s) {', '.join(CHATS) or 'none yet: send it any message'}")
    set_commands()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    poll()


if __name__ == "__main__":
    main()
