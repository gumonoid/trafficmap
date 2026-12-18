"""Tests for bot.py without Telegram, Loki or Grafana: python3 -m unittest
discover -s bot"""

import ipaddress
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

os.environ.update({"TELEGRAM_BOT_TOKEN": "1:test", "TELEGRAM_CHAT_ID": "42, 43",
                   "BOT_WEBHOOK_SECRET": "s3cret", "BOT_STATE": tempfile.mktemp()})
import bot  # noqa: E402


class Sent:
    """Records what the bot would send to Telegram."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, **params):
        self.calls.append((method, params))
        return {"message_id": 1}

    def texts(self):
        return [p["text"] for m, p in self.calls if m in ("sendMessage", "editMessageText")]


class Base(unittest.TestCase):
    def setUp(self):
        self.sent = Sent()
        self.orig = (bot.tg, bot.vector, bot.lines, bot.series, bot.CHATS[:])
        bot.tg = self.sent
        bot.state["lang"] = "en"

    def tearDown(self):
        bot.tg, bot.vector, bot.lines, bot.series, chats = self.orig
        bot.CHATS[:] = chats


class Format(unittest.TestCase):
    def test_flag(self):
        self.assertEqual(bot.flag("de"), "🇩🇪")
        self.assertEqual(bot.flag(""), "🏳")
        self.assertEqual(bot.flag("<b>"), "🏳")

    def test_numbers(self):
        self.assertEqual(bot.num(1234567.4), "1 234 567")
        self.assertEqual(bot.size(1536), "2 KB")
        self.assertEqual(bot.size(3 * 1024**3), "3.0 GB")
        self.assertEqual(bot.ms(None), "<1 ms")
        self.assertEqual(bot.ms(0.25), "250 ms")
        self.assertEqual(bot.ms(1.5), "1.50 s")

    def test_spark(self):
        self.assertEqual(bot.spark([0, 0]), "")
        self.assertEqual(bot.spark([0, 5, 10]), "▁▄█")

    def test_stored_forms(self):
        self.assertEqual(bot.stored_forms(ipaddress.ip_address("203.0.113.7")), ["203.0.113.7", "203.0.113.0"])
        self.assertEqual(bot.stored_forms(ipaddress.ip_address("2001:db8:1:2::5")), ["2001:db8:1:2::5", "2001:db8:1::"])

    def test_describe_line(self):
        line = json.dumps({"request": {"method": "GET", "uri": "/.env"}, "status": 200})
        self.assertEqual(bot.describe_line({}, line), "GET /.env → 200")
        self.assertEqual(bot.describe_line({}, "Dec 1 host sshd[9]: Invalid user x from 1.2.3.4"),
                         "Invalid user x from 1.2.3.4")

    def test_public_url(self):
        for url, ok in (("http://localhost:3000/", False), ("http://127.0.0.1:3000", False),
                        ("https://grafana.example.org/", True), ("", False)):
            bot.GRAFANA_PUBLIC = url.rstrip("/")
            self.assertEqual(bool(bot.public_url()), ok, url)


class Access(Base):
    def test_stranger_is_ignored_once_a_chat_is_set(self):
        bot.on_message({"chat": {"id": 999}, "text": "/menu"})
        self.assertEqual(self.sent.calls, [])

    def test_stranger_gets_the_chat_id_before_one_is_set(self):
        bot.CHATS[:] = []
        bot._paired_hint.clear()
        bot.on_message({"chat": {"id": 999}, "text": "hi"})
        bot.on_message({"chat": {"id": 999}, "text": "hi again"})
        self.assertEqual(len(self.sent.texts()), 1)
        self.assertIn("TELEGRAM_CHAT_ID=999", self.sent.texts()[0])

    def test_stranger_button_does_nothing(self):
        bot.on_callback({"id": "c", "data": "set:lang", "message": {"chat": {"id": 999}, "message_id": 5}})
        self.assertEqual([m for m, _ in self.sent.calls], ["answerCallbackQuery"])
        self.assertEqual(bot.state["lang"], "en")


class Views(Base):
    def test_log_text_is_escaped(self):
        bot.vector = lambda base, expr: [({"uri": "/<script>.env", "ip": "1.2.3.4", "country": "DE"}, 3.0)]
        text, _ = bot.view_ex("7d")
        self.assertIn("&lt;script&gt;", text)
        self.assertNotIn("<script>", text)

    def test_ip_lookup(self):
        bot.vector = lambda base, expr: [({"category": "web_probe"}, 4.0)]
        bot.lines = lambda expr, rng="7d", limit=5: [
            (1.7e9, {"ip": "203.0.113.7", "country": "NL", "country_name": "Netherlands", "city": "Amsterdam",
                     "org": "Example", "asn": "64500", "category": "web_probe"},
             json.dumps({"request": {"method": "GET", "uri": "/wp-login.php"}, "status": 404}))]
        bot.on_message({"chat": {"id": 42}, "text": "203.0.113.7"})
        text = self.sent.texts()[0]
        self.assertIn("Amsterdam, Netherlands", text)
        self.assertIn("probes 4", text)
        self.assertIn("/wp-login.php", text)

    def test_not_an_ip(self):
        text, _ = bot.view_ip("1.2.3")
        self.assertEqual(text, bot.t("ip.bad"))

    def test_query_error_is_shown(self):
        def fail(*a, **k):
            raise bot.QueryError("loki:3100: connection refused")
        bot.vector = bot.series = fail
        text, kb = bot.render("sum", "24h")
        self.assertIn("connection refused", text)
        self.assertEqual(kb[0][0]["callback_data"], "v:sum:24h")

    def test_callback_data_fits(self):
        bot.vector = lambda base, expr: [({"ip": "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff", "country": "DE",
                                           "category": "web_probe", "path": "/x"}, 3.0)]
        bot.series = lambda expr, rng: [1.0] * 24
        for view in ("at", "ssh", "ex"):
            _, kb = bot.render(view, "24h")
            for row in kb:
                for b in row:
                    self.assertLessEqual(len(b.get("callback_data", "").encode()), 64)


class Language(Base):
    def test_menu_switches_language(self):
        bot.vector = lambda base, expr: []
        bot.on_callback({"id": "c", "data": "lang:ru", "message": {"chat": {"id": 42}, "message_id": 5}})
        self.assertEqual(bot.state["lang"], "ru")
        menu = [p for m, p in self.sent.calls if m == "editMessageText"][0]
        self.assertIn("Сводка", json.dumps(menu, ensure_ascii=False))
        bot.on_callback({"id": "c", "data": "lang:en", "message": {"chat": {"id": 42}, "message_id": 5}})
        self.assertEqual(bot.state["lang"], "en")

    def test_commands_in_both_languages(self):
        bot.set_commands()
        langs = [p.get("language_code") for m, p in self.sent.calls if m == "setMyCommands"]
        self.assertEqual(langs, [None, "ru"])


class Alerts(Base):
    def test_resolved_event_is_not_sent(self):
        bot.on_alerts({"alerts": [
            {"status": "resolved", "labels": {"alertname": "SSH login", "event": "true"}},
            {"status": "resolved", "labels": {"alertname": "Disk almost full"}, "annotations": {"summary": "Disk / is 91% full."}},
            {"status": "firing", "labels": {"alertname": "SSH login", "ip": "198.51.100.1", "country": "US", "event": "true"},
             "annotations": {"summary": "SSH login from 198.51.100.1 (US)."}}]})
        texts = self.sent.texts()
        self.assertEqual(len(texts), 4)  # two alerts, two chats
        self.assertTrue(any("Resolved: Disk almost full" in x for x in texts))
        firing = [p for m, p in self.sent.calls if "198.51.100.1" in p.get("text", "")][0]
        datas = [b.get("callback_data") for row in firing["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("ip:198.51.100.1", datas)
        self.assertTrue(any(d and d.startswith("mute:") for d in datas))

    def test_russian_text(self):
        bot.state["lang"] = "ru"
        a = {"labels": {"alertname": "Disk almost full"}, "values": {"B": 93.4}, "annotations": {"summary": "x"}}
        self.assertEqual(bot.alert_text(a), "Диск / заполнен на 93%.")

    def test_webhook_needs_the_secret(self):
        got = []
        orig = bot.on_alerts
        bot.on_alerts = got.append
        server = ThreadingHTTPServer(("127.0.0.1", 0), bot.Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/alert"
        body = json.dumps({"alerts": []}).encode()
        try:
            for auth, code in (("", 403), ("Bearer wrong", 403), ("Bearer s3cret", 200)):
                req = urllib.request.Request(url, body, {"Authorization": auth} if auth else {})
                try:
                    status = urllib.request.urlopen(req, timeout=5).status
                except urllib.error.HTTPError as err:
                    status = err.code
                self.assertEqual(status, code, auth)
        finally:
            server.shutdown()
            bot.on_alerts = orig
        for _ in range(50):
            if got:
                break
            threading.Event().wait(0.05)
        self.assertEqual(got, [{"alerts": []}])


class Digest(Base):
    def test_due_once_a_day(self):
        bot.state.update({"tz_min": 0, "digest_hour": bot.local_time(bot.time.time()).hour, "digest_done": ""})
        self.assertTrue(bot.due())
        bot.state["digest_hour"] = (bot.state["digest_hour"] + 12) % 24
        self.assertFalse(bot.due())


if __name__ == "__main__":
    unittest.main()
