"""Offline. No SMTP, app import or journal access."""
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import promotion_mail as mail
from scripts.promotion import state
from scripts.promotion.plan import SEOUL

NOW = datetime(2026, 1, 5, 20, 5, tzinfo=SEOUL)


def line(reason, **extra):
    return json.dumps({"event": "promotion_alert", "reason": reason, **extra})


class Mail(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "xdg")})
        env.start()
        self.addCleanup(env.stop)
        (self.root / "xdg").mkdir()
        self.db = self.root / "a.db"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE daily_visits (day, source)")
            db.execute("CREATE TABLE wishes (created_at)")
            db.executemany("INSERT INTO daily_visits VALUES (?, ?)",
                           [("2026-01-06", "th20260105p1")] * 3 + [("2026-01-07", "th20260105p2")] * 7)
            db.commit()

    def campaign(self, start=date(2026, 1, 5)):
        # The default is long past, so every window and week is closed.
        return state.initialize(self.root / "s", start, "123")

    def alert(self, *lines, now=NOW, unit="u"):
        done = subprocess.CompletedProcess([], 0, "\n".join(lines), "")
        with patch.object(mail, "send") as send, patch.object(mail.subprocess, "run", return_value=done), \
                patch("builtins.print"):
            mail.alert(unit, self.root / "s", now)
        return [c.args[1] for c in send.call_args_list]

    def daily(self, force=False):
        with patch.object(mail, "send") as send, patch("builtins.print"):
            mail.daily(self.root / "s", self.db, force, NOW)
        return {c.args[0].split("] ")[1]: c.args[1] for c in send.call_args_list}

    def test_minor_alert_never_hides_a_serious_one(self):
        self.assertEqual(len(self.alert(line("container_pending"))), 1)
        body, = self.alert(line("container_pending"),
                           line("provider_limit", slot=1, state="publish_unknown"))
        self.assertIn("reason=provider_limit, slot=1, state=publish_unknown", body)
        self.assertNotIn("container_pending", body)
        self.assertEqual(self.alert(line("container_pending")), [])
        self.assertEqual(len(self.alert(line("container_pending"), now=NOW + timedelta(days=1))), 1)

    def test_operator_switches_are_quiet_but_unexplained_failures_are_not(self):
        self.assertEqual(self.alert(line("paused")), [])
        self.assertEqual(self.alert(line("live_disabled")), [])
        self.assertIn("no reason was logged", self.alert("Traceback")[0])

    def test_failed_send_is_retried(self):
        done = subprocess.CompletedProcess([], 0, line("busy"), "")
        with patch.object(mail, "send", side_effect=OSError), \
                patch.object(mail.subprocess, "run", return_value=done), self.assertRaises(OSError):
            mail.alert("u", self.root / "s", NOW)
        self.assertEqual(len(self.alert(line("busy"))), 1)

    def test_alert_forwards_only_known_fields(self):
        body, = self.alert("THREADS_ACCESS_TOKEN=secret", line("busy", extra="secret"))
        self.assertIn("- reason=busy\n", body)
        self.assertNotIn("secret", body)

    def test_blocked_access_says_what_to_do(self):
        body, = self.alert(line("access_blocked"))
        self.assertIn("https://developers.facebook.com/apps/", body)
        self.assertNotIn("developers.facebook.com", self.alert(line("busy"))[0])

    def test_missed_posts_and_finished_week_sent_once(self):
        self.campaign()
        sent = self.daily()
        self.assertEqual(sorted(sent), [f"Threads pilot week {i}" for i in range(1, 5)]
                         + ["Threads post not confirmed"])
        self.assertEqual(sent["Threads post not confirmed"].count(": missed"), 8)
        self.assertIn("The pilot is over", sent["Threads pilot week 4"])
        self.assertEqual(self.daily(), {})

    def test_failed_slot_is_reported_even_if_its_alert_was_lost(self):
        campaign = self.campaign()
        for attempt in campaign["attempts"]:
            attempt.update(state="published", container="9")
        campaign["attempts"][2] = {"state": "creation_unknown"}
        campaign["attempts"][3] = {"state": "publish_unknown", "container": "7"}
        state.save(self.root / "s", campaign)
        body = self.daily()["Threads post not confirmed"]
        self.assertEqual(body.count("- slot"), 2)
        self.assertIn("creation_unknown", body)
        self.assertIn("publish_unknown, publication unconfirmed", body)

    def test_damaged_memory_never_blocks_an_alert(self):
        for bad in ("[]", "{", '{"alerts": []}', '{"alerts": {"day": "2026-01-05", "reasons": "x"}}'):
            (self.root / "mail.json").write_text(bad)
            self.assertEqual(len(self.alert(line("busy"))), 1, bad)

    def test_nothing_due_before_the_first_window(self):
        self.campaign(datetime.now(SEOUL).date() + timedelta(days=30))
        self.assertEqual(self.daily(), {})
        self.assertIn("still in progress", self.daily(force=True)["Threads pilot week 1"])

    def test_unconfirmed_visits_are_shown_but_not_counted(self):
        campaign = self.campaign()
        campaign["attempts"][0].update(state="published", container="9", post_id="10")
        campaign["attempts"][1].update(state="abandoned", container="8",
                                       abandoned_from="publish_unknown", publication="unconfirmed")
        state.save(self.root / "s", campaign)
        body = self.daily()["Threads pilot week 4"]
        for text in ("Visitor-days from confirmed posts: 3 (target 20)",
                     "other pilot links, not counted: 7", "Posts confirmed: 1 of 8",
                     "- 1 th20260105p1: published, 3 visitor-days",
                     "- 2 th20260105p2: abandoned, publication unconfirmed, 7 visitor-days",
                     "- 3 th20260105p3: missed, 0 visitor-days", "2026-11-30 to 2026-12-27 (UTC)"):
            self.assertIn(text, body)

    def test_report_failure_is_an_error(self):
        with patch.object(mail, "send") as send, self.assertRaises(SystemExit) as failed:
            mail.daily(self.root / "missing", self.db, True, NOW)
        self.assertIn("local_io_error", str(failed.exception.code))
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
