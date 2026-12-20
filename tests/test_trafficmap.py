"""Tests for trafficmap.sh without Docker, a mail server or cron:
python3 -m unittest discover -s tests

Each test sources the script in a scratch copy of the repository, with
fake docker, curl and crontab commands first in PATH that record how they
were called."""

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

FAKES = {
    # curl: records its arguments, its stdin and the config it read with -K.
    "curl": r"""#!/usr/bin/env bash
log="$FAKE_DIR/curl.$(date +%s%N)"
args=("$@"); i=0
for a in "$@"; do
  i=$((i + 1))
  if [ "$a" = -K ] && [ "${args[$i]}" != - ]; then cat "${args[$i]}" >"$log.config"; fi
done
printf '%s\n' "$@" >"$log.args"
case " $* " in *" -T - "* | *" -K - "*) cat >"$log.stdin" ;; esac
exit "${FAKE_CURL_EXIT:-0}"
""",
    # docker exec <id> test -r <path>: fails for the paths in FAKE_UNREADABLE.
    "docker": r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/docker.log"
if [ "$1" = exec ] && [ "$3" = test ] && [ "$4" = -r ]; then
  case " ${FAKE_UNREADABLE:-} " in *" $5 "*) exit 1 ;; esac
fi
exit 0
""",
    # crontab: kept in a file.
    "crontab": r"""#!/usr/bin/env bash
f="$FAKE_DIR/crontab"
case "$1" in
  -l) [ -f "$f" ] && cat "$f" || { echo "no crontab for $USER" >&2; exit 1; } ;;
  -) cat >"$f" ;;
esac
""",
    "hostname": "#!/bin/sh\necho web-1\n",
}

ENV = """\
WEB_LOG_DIR={logs}
WEB_LOG_FILES=access.log
GRAFANA_ADMIN_PASSWORD=pw
"""


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        shutil.copy(ROOT / "trafficmap.sh", self.repo)
        shutil.copy(ROOT / ".env.example", self.repo)
        shutil.copytree(ROOT / "config", self.repo / "config")
        shutil.copytree(ROOT / "tools", self.repo / "tools")
        self.fake = self.tmp / "fake"
        (self.fake / "bin").mkdir(parents=True)
        for name, body in FAKES.items():
            p = self.fake / "bin" / name
            p.write_text(body)
            p.chmod(0o755)
        self.logs = self.tmp / "logs"
        self.logs.mkdir()
        self.env(ENV.format(logs=self.logs))

    def env(self, text):
        (self.repo / ".env").write_text(textwrap.dedent(text))

    def add_env(self, text):
        with open(self.repo / ".env", "a") as f:
            f.write(textwrap.dedent(text))

    def sh(self, code, ok=True, **env):
        """Runs code after sourcing the script; returns (stdout, stderr, status)."""
        e = {"PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE_DIR": str(self.fake),
             "HOME": str(self.tmp), "LANG": "C.UTF-8"}
        e.update(env)
        r = subprocess.run(["bash", "-c", f"source ./trafficmap.sh\n{code}"], cwd=self.repo, env=e,
                           capture_output=True, text=True, timeout=60)
        if ok and r.returncode != 0:
            self.fail(f"exit {r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        return r.stdout, r.stderr, r.returncode

    def calls(self, prog):
        """The fake calls of curl: [{args, stdin, config}] in order."""
        out = []
        for a in sorted(self.fake.glob(f"{prog}.*.args")):
            base = str(a)[:-len(".args")]
            read = lambda s: pathlib.Path(base + s).read_text() if pathlib.Path(base + s).exists() else ""
            out.append({"args": a.read_text().splitlines(), "stdin": read(".stdin"), "config": read(".config")})
        return out


class Settings(Script):
    def test_env_value_takes_the_last_assignment_without_quotes(self):
        self.add_env("SMTP_USER=first\nSMTP_USER='second'\nSMTP_FROM=\"a@b.test\"\n")
        out, _, _ = self.sh("env_value SMTP_USER; env_value SMTP_FROM; echo \"[$(env_value MISSING)]\"")
        self.assertEqual(out, "second\na@b.test\n[]\n")

    def test_language_from_env_then_bot_lang_then_system(self):
        sys_ru = "system_lang() { echo ru; }; "
        self.assertEqual(self.sh(sys_ru + "ui_lang")[0], "ru\n")
        self.add_env("BOT_LANG=en\n")
        self.assertEqual(self.sh(sys_ru + "ui_lang")[0], "en\n")
        self.add_env("TRAFFICMAP_LANG=ru\n")
        self.assertEqual(self.sh("ui_lang")[0], "ru\n")

    def test_the_session_locale_counts_for_init_only(self):
        self.assertEqual(self.sh("system_lang() { echo en; }; locale_lang", LANG="ru_RU.UTF-8")[0], "ru\n")
        self.assertEqual(self.sh("system_lang() { echo en; }; ui_lang", LANG="ru_RU.UTF-8")[0], "en\n")
        self.assertEqual(self.sh("system_lang() { echo de; }; locale_lang", LANG="C.UTF-8")[0], "de\n")

    def test_grafana_url_ends_in_one_slash(self):
        self.assertEqual(self.sh("grafana_url")[0], "http://localhost:3000/\n")
        self.add_env("GRAFANA_ROOT_URL=https://grafana.example.test\n")
        self.assertEqual(self.sh("grafana_url")[0], "https://grafana.example.test/\n")

    def test_helpers(self):
        out, _, _ = self.sh("""json_string <<<$'a "b"\\\\\\n\\tc'; echo; curl_quote 'p"a\\s'; echo; mime_word 'Привет'""")
        lines = out.splitlines()
        self.assertEqual(lines[0], r'"a \"b\"\\\n\tc"')
        self.assertEqual(lines[1], r'"p\"a\\s"')
        self.assertEqual(lines[2], "=?UTF-8?B?0J/RgNC40LLQtdGC?=")

    def test_check_wants_a_grafana_password(self):
        self.env(f"WEB_LOG_DIR={self.logs}\nGRAFANA_ADMIN_PASSWORD=\n")
        _, err, code = self.sh("check", ok=False)
        self.assertNotEqual(code, 0)
        self.assertIn("GRAFANA_ADMIN_PASSWORD", err)

    def test_init_takes_the_language_from_the_session(self):
        (self.repo / ".env").unlink()
        out, _, _ = self.sh("init", LANG="ru_RU.UTF-8")
        self.assertIn("language: ru", out)
        env = (self.repo / ".env").read_text()
        self.assertIn("TRAFFICMAP_LANG=ru", env)
        self.assertRegex(env, r"GRAFANA_ADMIN_PASSWORD=[0-9a-f]{48}")
        self.assertEqual((self.repo / ".env").stat().st_mode & 0o777, 0o600)


class Alerting(Script):
    def notify(self):
        return (self.repo / "state/alerting/notify.yaml").read_text()

    def test_channels_name_secrets_but_do_not_hold_them(self):
        self.add_env("TELEGRAM_BOT_TOKEN=123:secret-token\nTELEGRAM_CHAT_ID=42\nTELEGRAM_BOT=off\n"
                     "SLACK_WEBHOOK_URL=https://hooks.example.test/secret\n"
                     "SMTP_HOST=smtp.example.test:587\nSMTP_FROM=a@example.test\nEMAIL_TO=x@example.test, y@example.test\n")
        out, _, _ = self.sh("write_alerting")
        self.assertIn("3 notification channel(s)", out)
        n = self.notify()
        for uid in ("tm-telegram", "tm-slack", "tm-email"):
            self.assertIn(f"uid: {uid}", n)
        self.assertNotIn("secret", n)
        self.assertIn('bottoken: "$TELEGRAM_BOT_TOKEN"', n)
        self.assertIn('addresses: "x@example.test;y@example.test"', n)

    def test_bot_gets_the_alerts_when_it_runs(self):
        self.add_env("TELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_CHAT_ID=42\n")
        self.sh("write_alerting")
        self.assertIn("url: http://bot:8080/alert", self.notify())
        self.assertNotIn("tm-telegram", self.notify())

    def test_messages_link_to_grafana(self):
        self.sh("write_alerting")
        n = self.notify()
        self.assertIn("Grafana: {{ .ExternalURL }}d/", n)
        self.assertIn("trafficmap-server", n)

    def test_english_rules_are_copied_as_they_are(self):
        self.sh("write_alerting")
        self.assertEqual((self.repo / "state/alerting/rules.yaml").read_text(),
                         (ROOT / "config/grafana/alerting/rules.yaml").read_text())

    def test_russian_rules_and_names(self):
        self.add_env("TRAFFICMAP_LANG=ru\n")
        self.sh("write_alerting")
        rules = (self.repo / "state/alerting/rules.yaml").read_text()
        summaries = re.findall(r"^ +summary: (.*)$", rules, re.M)
        self.assertEqual(len(summaries), len(re.findall(r"- uid: ", rules)))
        for s in summaries:
            self.assertRegex(s, "[а-я]", s)
            self.assertNotRegex(s, r"\{[A-Za-z]+\}", "a placeholder was left: " + s)
        self.assertIn(r'{{ printf \"%.0f\" $values.B.Value }}%', rules)
        self.assertIn("{{ $labels.uri }}", rules)
        n = self.notify()
        self.assertIn("Решено", n)
        self.assertIn('{{ if eq . "Exposed file served" }}Утёк файл', n)


class Translations(unittest.TestCase):
    def test_every_rule_has_a_russian_line_with_its_title(self):
        rules = (ROOT / "config/grafana/alerting/rules.yaml").read_text()
        pairs = re.findall(r"- uid: (\S+)\n +title: (.+)", rules)
        rows = [l.split("\t") for l in (ROOT / "config/i18n/alerts.ru.tsv").read_text().splitlines()
                if l and not l.startswith("#")]
        self.assertTrue(all(len(r) == 4 for r in rows), "4 tab-separated columns")
        self.assertEqual(sorted((r[1], r[0]) for r in rows), sorted(pairs))


class Digest(Script):
    QUERY = r"""
query() {
  case $2 in
    *'category="exposed"'*) echo '{"result":[{"metric":{"uri":"/.env"},"value":[1,"2"]}]}' ;;
    *'by (country)'*) echo '{"result":[{"metric":{"country":"CN"},"value":[1,"7"]},{"metric":{"country":"DE"},"value":[1,"3"]}]}' ;;
    *web_probe*) echo '{"result":[{"metric":{},"value":[1,"10"]}]}' ;;
    *quantile*) echo '{"result":[{"metric":{},"value":[1,"0.0421"]}]}' ;;
    *node_filesystem*) echo '{"result":[{"metric":{},"value":[1,"77.4"]}]}' ;;
    *) echo '{"result":[]}' ;;
  esac
}
"""

    def test_english(self):
        out, _, _ = self.sh(self.QUERY + "digest")
        self.assertEqual(out.splitlines()[0], "trafficmap, web-1, last 24 hours")
        self.assertIn("🔴 Exposed files: /.env (2).", out)
        self.assertIn("Web attacks: 10 (most from CN (7), DE (3))", out)
        self.assertIn("p95 response 42 ms", out)
        self.assertIn("Server: disk 77%, memory 0%", out)
        self.assertTrue(out.rstrip().endswith("Grafana: http://localhost:3000/d/trafficmap-traffic"))

    def test_russian(self):
        self.add_env("TRAFFICMAP_LANG=ru\n")
        out, _, _ = self.sh(self.QUERY + "digest")
        self.assertIn("за последние 24 часа", out)
        self.assertIn("Веб-атаки: 10 (больше всего: CN (7), DE (3))", out)
        self.assertIn("p95 ответа 42 мс", out)

    def test_telegram_gets_it_from_the_bot_when_the_bot_runs(self):
        self.add_env("TELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_CHAT_ID=42\n")
        self.sh("send_digest hello")
        self.assertEqual(self.calls("curl"), [])
        self.add_env("TELEGRAM_BOT=off\n")
        out, _, _ = self.sh("send_digest hello")
        self.assertIn("sent to Telegram", out)
        (call,) = self.calls("curl")
        self.assertIn("text=hello", call["args"])
        self.assertIn("bot123:abc", call["stdin"], "the token goes on stdin")
        self.assertFalse(any("123:abc" in a for a in call["args"]))

    def test_webhooks_get_json(self):
        self.add_env("DISCORD_WEBHOOK_URL=https://discord.example.test/x\n")
        out, _, _ = self.sh("send_digest $'line 1\\nline \"2\"'")
        self.assertIn("sent to Discord", out)
        (call,) = self.calls("curl")
        body = call["args"][call["args"].index("--data-binary") + 1]
        self.assertEqual(body, '{"content":"line 1\\nline \\"2\\"","text":"line 1\\nline \\"2\\""}')


class Email(Script):
    def setUp(self):
        super().setUp()
        self.add_env("SMTP_HOST=smtp.example.test:587\nSMTP_USER=me\nSMTP_PASSWORD='p\"a$s'\n"
                     "SMTP_FROM=alerts@example.test\nEMAIL_TO=a@example.test,b@example.test\n")

    def test_starttls_on_587_and_the_message(self):
        out, _, _ = self.sh("send_email $'trafficmap, сервер\\nbody'")
        self.assertIn("sent by email", out)
        (c,) = self.calls("curl")
        a = c["args"]
        self.assertIn("smtp://smtp.example.test:587", a)
        self.assertIn("--ssl-reqd", a)
        self.assertIn("--crlf", a)
        self.assertEqual([a[i + 1] for i, x in enumerate(a) if x == "--mail-rcpt"], ["a@example.test", "b@example.test"])
        self.assertFalse(any("p\"a" in x for x in a), "the password is not on the command line")
        self.assertEqual(c["config"], 'user = "me:p\\"a$s"\n')
        self.assertIn("Subject: =?UTF-8?B?", c["stdin"])
        self.assertIn("Message-ID: <", c["stdin"])
        self.assertIn("\n\ntrafficmap, сервер\nbody\n", c["stdin"])

    def test_tls_on_465(self):
        self.add_env("SMTP_HOST=smtp.example.test:465\n")
        self.sh("send_email x")
        self.assertIn("smtps://smtp.example.test:465", self.calls("curl")[0]["args"])

    def test_a_host_without_a_port_is_refused(self):
        self.add_env("SMTP_HOST=smtp.example.test\n")
        _, err, _ = self.sh("send_email x")
        self.assertIn("needs a port", err)
        self.assertEqual(self.calls("curl"), [])

    def test_a_failure_is_reported(self):
        _, err, _ = self.sh("send_email x", FAKE_CURL_EXIT="67")
        self.assertIn("could not send by email", err)


class Cron(Script):
    def crontab(self):
        return (self.fake / "crontab").read_text()

    def test_lines_go_next_to_the_users_own_once(self):
        (self.fake / "crontab").write_text("MAILTO=me\n0 1 * * * /usr/bin/backup\n")
        self.add_env("SLACK_WEBHOOK_URL=https://hooks.example.test/x\n")
        self.sh("cron_install; cron_install")
        lines = self.crontab().splitlines()
        self.assertEqual(lines[:2], ["MAILTO=me", "0 1 * * * /usr/bin/backup"])
        self.assertEqual(len(lines), 4)
        self.assertIn(f"'{self.repo}/trafficmap.sh' geoip", lines[2])
        self.assertIn("digest --send", lines[3])
        self.assertTrue(self.sh("cron_installed")[2] == 0)

    def test_no_digest_line_when_the_bot_is_the_only_channel(self):
        self.add_env("TELEGRAM_BOT_TOKEN=123:abc\n")
        out, _, _ = self.sh("cron_install")
        self.assertNotIn("digest", self.crontab())
        self.assertIn("no daily digest", out)

    def test_remove_keeps_the_users_lines(self):
        (self.fake / "crontab").write_text("0 1 * * * /usr/bin/backup\n")
        self.sh("cron_install; cron_install --remove")
        self.assertEqual(self.crontab(), "0 1 * * * /usr/bin/backup\n")

    def test_an_empty_crontab(self):
        self.sh("cron_install")
        self.assertEqual(len(self.crontab().splitlines()), 1)
        self.sh("cron_install --remove")
        self.assertEqual(self.crontab().strip(), "")


class Logs(Script):
    def test_files_and_what_alloy_cannot_read(self):
        (self.logs / "access.log").write_text("x" * 100)
        out, _, _ = self.sh("log_files; log_bytes")
        self.assertIn(f"{self.logs}/access.log\t/logs/web/access.log", out)
        self.assertGreaterEqual(int(out.splitlines()[-1]), 100)
        out, _, _ = self.sh("unreadable_logs alloy-id", FAKE_UNREADABLE="/logs/web/access.log")
        self.assertEqual(out, f"{self.logs}/access.log\t/logs/web/access.log\n")
        self.assertEqual(self.sh("unreadable_logs alloy-id")[0], "")

    def test_empty_logs_are_not_checked(self):
        (self.logs / "access.log").write_text("")
        out, _, _ = self.sh("unreadable_logs alloy-id", FAKE_UNREADABLE="/logs/web/access.log")
        self.assertEqual(out, "")

    def test_a_brace_glob(self):
        self.add_env("WEB_LOG_FILES={a,b}.log\n")
        for n in ("a.log", "b.log", "c.log"):
            (self.logs / n).write_text("1")
        out, _, _ = self.sh("log_files | cut -f2")
        self.assertIn("/logs/web/a.log\n/logs/web/b.log\n", out)
        self.assertNotIn("c.log", out)


class Test(Script):
    GRAFANA = r"""
grafana_api() {
  case $1 in
    GET) cat <<'EOF'
{"alertmanager_config":{"receivers":[{"name":"other"},{"name":"trafficmap","grafana_managed_receiver_configs":[
 {"uid":"tm-slack","name":"trafficmap","type":"slack","provenance":"file","settings":{"title":"{{ template \"tm.title\" . }}","text":"{{ template \"tm.text\" . }}"},"secureFields":{"url":true}},
 {"uid":"tm-email","name":"trafficmap","type":"email","settings":{"addresses":"a@example.test","subject":"{{ template \"tm.title\" . }}"},"secureFields":{}}]}]}}
EOF
    ;;
    POST) printf '%s' "$3" >"$FAKE_DIR/test-body.json"
      echo '{"receivers":[{"grafana_managed_receiver_configs":[{"uid":"tm-slack","status":"ok"},{"uid":"tm-email","status":"failed","error":"535 auth"}]}]}' ;;
  esac
}
"""

    def test_each_channel_is_reported(self):
        self.add_env("SLACK_WEBHOOK_URL=https://hooks.example.test/x\n")
        out, _, code = self.sh(self.GRAFANA + "test_notify", ok=False)
        self.assertEqual(code, 1, "a failed channel fails the command")
        self.assertIn("  Slack: sent", out)
        self.assertIn("  email: FAILED: 535 auth", out)
        self.assertIn("  sent to Slack", out)

    def test_the_test_text_replaces_the_templates(self):
        import json
        self.sh(self.GRAFANA + "test_notify", ok=False)
        body = json.loads((self.fake / "test-body.json").read_text())
        (slack, email) = body["receivers"][0]["grafana_managed_receiver_configs"]
        self.assertEqual(slack["settings"]["title"], "trafficmap: test")
        self.assertIn("notifications work", slack["settings"]["text"])
        self.assertEqual(slack["secureFields"], {"url": True}, "Grafana fills in the secret it holds")
        self.assertNotIn("provenance", slack)
        self.assertEqual(email["settings"]["addresses"], "a@example.test")
        self.assertEqual(email["settings"]["subject"], "trafficmap: test")

    def test_without_channels(self):
        out, _, code = self.sh("grafana_api() { echo '{}'; }; test_notify")
        self.assertEqual(code, 0)
        self.assertIn("no channel", out)



class Demo(Script):
    def test_demo_uses_its_own_project_and_sends_no_alerts(self):
        self.add_env("SLACK_WEBHOOK_URL=https://hooks.example.test/x\nTRAFFICMAP_LANG=ru\n")
        (self.repo / "geoip").mkdir()
        for n in ("city", "asn"):
            (self.repo / "geoip" / f"dbip-{n}-lite.mmdb").write_text("x")
        out, _, _ = self.sh("demo")
        self.assertIn("http://localhost:3001", out)
        demo = self.repo / "demo"
        self.assertNotIn("contactPoints", (demo / "alerting/notify.yaml").read_text())
        self.assertIn("Файл с секретами", (demo / "alerting/rules.yaml").read_text(), "the language of .env")
        self.assertIn("GRAFANA_ADMIN_PASSWORD=demo", (demo / ".env").read_text())
        self.assertGreater(len((demo / "logs/access.log").read_text().splitlines()), 1000)
        self.assertIn('"uri":"/.env","headers"', (demo / "logs/access.log").read_text())
        self.assertIn("Accepted publickey", (demo / "logs/auth.log").read_text())
        log = (self.fake / "docker.log").read_text()
        self.assertIn("compose -p trafficmap-demo --env-file demo/.env", log)
        self.assertNotIn("state", [p.name for p in self.repo.iterdir()], "the real install is not touched")
        self.sh("demo stop")
        self.assertFalse(demo.exists())


if __name__ == "__main__":
    unittest.main()
