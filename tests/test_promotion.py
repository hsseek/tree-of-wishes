"""Offline CLI tests. All identities, credentials, visits and counts are synthetic."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from scripts.promotion import __main__ as cli, state

ME = {"id": "123", "username": "fyi.tree_of_wishes"}
READY = {"status": "FINISHED"}
SENT = {"status": "PUBLISHED"}
START = "2027-01-04"
SECRET = "synthetic-credential"


class Pilot(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "pilot"
        self.now = datetime.fromisoformat(START + "T20:30:00+09:00")
        self.xdg = str(self.root.parent / "xdg")
        self.waits = []
        self.env = {"XDG_STATE_HOME": self.xdg,
                    "THREADS_LIVE": "1", "THREADS_ACCESS_TOKEN": SECRET,
                    "THREADS_EXPIRES_AT": "2027-03-01T00:00:00Z"}
        for mock in (patch.dict(os.environ, self.env, clear=True),
                     patch.object(cli, "clock", lambda: self.now),
                     patch.object(cli, "sleep", self.wait),
                     patch("scripts.promotion.provider.HTTPSConnection", self.connection)):
            mock.start()
            self.addCleanup(mock.stop)
        self.requests = []
        self.answers = []
        self.on_connect = None
        self.plan = self.call("init", "--start", START, "--account-id", "123")

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)

    def connection(self, host, timeout):
        self.assertEqual(host, "graph.threads.com")
        self.assertTrue(0 < timeout <= 10)
        test = self

        class Fake:
            def connect(self):
                if test.on_connect:
                    test.on_connect(len(test.requests))

            def request(self, method, path, body, headers):
                test.assertNotIn(SECRET, path + str(body))
                test.assertEqual(headers["Authorization"], "Bearer " + os.environ["THREADS_ACCESS_TOKEN"])
                test.requests.append((method, path, parse_qs(body or "")))

            def getresponse(self):
                data = test.answers.pop(0)
                if isinstance(data, BaseException):
                    raise data
                self.status, self.data = data if isinstance(data, tuple) else (200, data)
                return self

            def read(self, size):
                return json.dumps(self.data).encode()[:size]

            def close(self):
                pass

        return Fake()

    def call(self, *args, error=None, phase=None, root=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--state", str(root or self.root), *args])
        for text in (err.getvalue(), out.getvalue(), (self.root / "campaign.json").read_text()):
            self.assertNotIn(SECRET, text)
            self.assertNotIn("provider-private", text)
        if error:
            self.assertEqual(code, 1, (args, out.getvalue()))
            self.assertEqual(out.getvalue(), "")
            expected = {"event": "promotion_alert", "reason": error}
            if phase:
                expected.update(slot=1, state=phase)
            self.assertEqual(json.loads(err.getvalue()), expected)
        else:
            self.assertEqual(code, 0, (args, err.getvalue()))
            self.assertEqual(err.getvalue(), "")
            return json.loads(out.getvalue())

    def separate_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "scripts.promotion", "--state", str(self.root), *args],
            capture_output=True, text=True, timeout=10, env={"XDG_STATE_HOME": self.xdg},
            cwd=Path(__file__).resolve().parents[1])

    def approve(self, week=1, **kwargs):
        self.call("approve", "--week", str(week), "--digest",
                  self.plan["weeks"][week - 1]["digest"], **kwargs)

    def go_to(self, slot):
        self.now = datetime.fromisoformat(self.plan["posts"][slot - 1]["opens"])

    def publish(self, slot, *extra):
        self.answers.extend([ME, {"id": str(500 + slot)}, READY, {"id": str(900 + slot)}])
        self.assertEqual(self.call("run", "--live", *extra), {"event": "published", "slot": slot})
        self.assertFalse(self.answers)

    def test_preview_korean_only_stable_tags_and_finite_copy(self):
        posts = self.plan["posts"]
        preview = self.separate_cli("preview", "--start", START)
        self.assertEqual(preview.returncode, 0)
        self.assertEqual([p["payload"] for p in posts],
                         [p["payload"] for p in json.loads(preview.stdout)["posts"]])
        self.assertEqual([p["week"] for p in posts], [1, 1, 2, 2, 3, 3, 4, 4])
        self.assertEqual(len({p["tag"] for p in posts}), 8)
        self.assertEqual(len({p["payload"]["text"] for p in posts}), 8)
        for p in posts:
            payload = p["payload"]
            self.assertEqual(set(payload), {"media_type", "text", "link_attachment"})
            self.assertEqual(payload["media_type"], "TEXT")
            self.assertRegex(p["tag"], "^[a-z0-9]{1,20}$")
            self.assertEqual(payload["link_attachment"], "https://tree-of-wishes.fyi/tree?src=" + p["tag"])
            self.assertNotRegex(payload["text"], "[a-zA-Z@#]")
            self.assertIn("소원 나무", payload["text"])
            self.assertIn(p["kind"], ("invitation", "season", "fiction"))
            if p["kind"] == "fiction":
                self.assertTrue(payload["text"].startswith("[가상의 소원 예시]"))
            if p["kind"] == "season":
                self.assertIn("겨울", payload["text"])
        summer = self.call("preview", "--start", "2027-06-01")
        self.assertIn("여름", summer["posts"][2]["payload"]["text"])
        self.call("init", "--start", START, "--account-id", "123", error="state_path_exists")

    def test_dry_run_skipped_approval_and_live_gates(self):
        os.environ["THREADS_ALLOW_UNAPPROVED"] = "1"
        self.call("run", "--live", "--allow-unapproved", error="first_batch_unapproved")
        self.call("run", error="first_batch_unapproved")
        self.approve()
        before = (self.root / "campaign.json").read_bytes()
        self.assertEqual(self.call("run")["event"], "dry_run")
        os.environ.clear()
        os.environ["XDG_STATE_HOME"] = self.xdg
        self.assertEqual(self.call("run")["event"], "dry_run")
        self.call("run", "--live", error="live_disabled")
        self.call("run", "--liv", error="invalid_arguments")
        self.assertEqual(before, (self.root / "campaign.json").read_bytes())
        self.assertFalse(self.requests)

    def test_claim_blocks_second_directory_and_live_use_of_a_copy(self):
        self.approve()
        other = self.root.parent / "other"
        self.call("init", "--start", START, "--account-id", "123", root=other, error="account_claimed")
        self.assertFalse(other.exists())
        shutil.copytree(self.root, other)
        self.call("run", "--live", root=other, error="claim_mismatch")
        self.call("reconcile", "--slot", "1", "--live", root=other, error="claim_mismatch")
        with patch.dict(os.environ, XDG_STATE_HOME=str(self.root.parent / "empty")):
            self.call("run", "--live", error="claim_missing")
            self.call("reconcile", "--slot", "1", "--live", error="claim_missing")
        self.assertFalse(self.requests)
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root)
        self.answers.extend([ME, {"id": "501"}, READY, {"id": "901"}])
        self.assertEqual(self.call("run", "--live", root=alias)["event"], "published")
        self.assertEqual(self.call("run", "--live")["event"], "already_published")

    def test_interrupted_init_parks_account_even_if_campaign_file_survived(self):
        other = self.root.parent / "other"
        write = state.write_json

        def crash(path, data):
            if path.name == "owner.json":
                raise OSError()
            write(path, data)
        args = ("init", "--start", START, "--account-id", "456")
        with patch.object(state, "write_json", crash):
            self.call(*args, root=other, error="init_incomplete")
        self.assertTrue((other / "campaign.json").exists())
        self.call(*args, root=other, error="init_incomplete")
        self.call(*args, root=self.root.parent / "third", error="init_incomplete")
        self.call("run", "--live", root=other, error="init_incomplete")
        self.assertFalse(self.requests)

    def test_pause_requires_campaign_but_tolerates_corrupt_json(self):
        other = self.root.parent / "other"
        other.mkdir()
        self.call("pause", root=other, error="campaign_missing")
        self.assertFalse((other / "PAUSED").exists())
        (self.root / "campaign.json").write_text("{")
        with state.locked(self.root):
            self.assertEqual(self.call("pause")["event"], "paused")
        self.assertTrue(state.paused(self.root))

    def test_cannot_skip_first_week_or_reuse_stale_approval(self):
        self.call("approve", "--week", "1", "--digest", self.plan["weeks"][1]["digest"],
                  error="stale_approval")
        self.approve(2)
        self.go_to(3)
        self.call("run", "--live", error="first_batch_unapproved")
        self.approve(1, error="week_closed")
        self.assertFalse(self.requests)

    def test_approval_bound_to_account_and_template(self):
        self.approve()
        saved = state.load(self.root)
        saved["plan"]["account"] = "456"
        state.save(self.root, saved)
        self.call("run", "--live", error="stale_approval")
        saved["plan"]["account"] = "123"
        saved["plan"]["posts"][0]["payload"]["text"] += "!"
        state.save(self.root, saved)
        self.call("run", "--live", error="plan_mismatch")
        self.assertFalse(self.requests)

    def test_corrupt_state_cannot_reopen_slot(self):
        self.approve()
        self.publish(1)
        path = self.root / "campaign.json"
        data = json.loads(path.read_text())
        data["state"]["attempts"][0] = {"state": "draft"}
        path.write_text(json.dumps(data))
        self.call("run", "--live", error="invalid_state")
        self.assertEqual(len(self.requests), 4)

    def test_credentials_and_subject_checked_before_any_write(self):
        self.approve()
        for expiry, error in (("", "access_missing"), ("2027-01-04", "access_invalid"),
                              ("2027-01-04T11:30:00Z", "access_expired")):
            with patch.dict(os.environ, THREADS_EXPIRES_AT=expiry):
                self.call("run", "--live", error=error)
        del os.environ["THREADS_ACCESS_TOKEN"]
        self.call("run", "--live", error="access_missing")
        self.assertFalse(self.requests)
        os.environ.update(self.env)
        self.answers.extend([dict(ME, id="456"), dict(ME, username="wrong"),
                             (400, {"error": {"code": 190, "message": SECRET}}),
                             (429, {"error": "provider-private"})])
        for error in ["account_mismatch", "account_mismatch", "access_rejected", "provider_limit"]:
            self.call("run", "--live", error=error)
        self.assertEqual([r[0] for r in self.requests], ["GET"] * 4)

    def test_concurrent_invocation_then_duplicate_and_wire_payload(self):
        self.approve()

        def concurrent(index):
            if index == 1:
                other = self.separate_cli("run")
                self.assertEqual(other.returncode, 1)
                self.assertEqual(json.loads(other.stderr)["reason"], "busy")
        self.on_connect = concurrent
        self.publish(1)
        self.assertEqual(self.call("show")["posts"][0]["post_id"], "901")
        self.assertEqual(self.call("run", "--live")["event"], "already_published")
        payload = self.plan["posts"][0]["payload"]
        self.assertEqual(self.requests, [
            ("GET", "/v1.0/me?fields=id,username", {}),
            ("POST", "/v1.0/123/threads", {k: [v] for k, v in payload.items()}),
            ("GET", "/v1.0/501?fields=status,error_message", {}),
            ("POST", "/v1.0/123/threads_publish", {"creation_id": ["501"]}),
        ])

    def test_later_unattended_requires_both_gates_and_published_first_week(self):
        self.approve()
        self.publish(1)
        self.go_to(2)
        self.publish(2)
        self.go_to(3)
        self.call("run", "--live", "--allow-unapproved", error="unapproved")
        os.environ["THREADS_ALLOW_UNAPPROVED"] = "1"
        self.call("run", "--live", error="unapproved")
        for slot in range(3, 9):
            self.go_to(slot)
            self.publish(slot, "--allow-unapproved")
            self.assertEqual(self.call("run", "--live")["event"], "already_published")
        self.now += timedelta(days=7)
        self.assertEqual(self.call("run", "--live")["event"], "no_open_slot")
        self.assertEqual(len(self.requests), 8 * 4)

    def test_check_only_reads_the_profile(self):
        self.assertEqual(self.call("check"), {"event": "dry_run_check"})
        self.assertFalse(self.requests)
        self.answers.append(ME)
        self.assertEqual(self.call("check", "--live"), {"event": "access_ok"})
        self.assertEqual([r[0] for r in self.requests], ["GET"])
        blocked = {"error": {"message": "API access blocked.", "code": 200, "error_subcode": 5258005}}
        self.answers.append((400, blocked))
        self.call("check", "--live", error="access_blocked")
        self.approve()
        self.answers.append((400, blocked))
        self.call("run", "--live", error="access_blocked")
        self.assertEqual({r[0] for r in self.requests}, {"GET"})
        self.assertEqual(self.call("show")["posts"][0]["state"], "draft")
        os.environ["THREADS_LIVE"] = "0"
        self.call("check", "--live", error="live_disabled")

    def test_block_during_publish_stays_parked(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, READY, (400, {"error": {"code": 200}})])
        self.call("run", "--live", error="access_blocked", phase="publish_unknown")
        self.call("run", "--live", error="reconciliation_required", phase="publish_unknown")

    def test_no_catch_up_or_bypass_with_missed_first_post(self):
        self.approve()
        self.now += timedelta(minutes=30)
        self.assertEqual(self.call("run", "--live")["event"], "no_open_slot")
        self.go_to(2)
        self.publish(2)
        self.go_to(3)
        os.environ["THREADS_ALLOW_UNAPPROVED"] = "1"
        self.call("run", "--live", "--allow-unapproved", error="first_batch_incomplete")
        self.approve(2)
        self.publish(3)
        self.assertEqual(len(self.requests), 8)

    def test_pause_during_tls_prevents_publish_and_preserves_container(self):
        self.approve()

        def interrupt(index):
            if index == 3:
                self.assertEqual(self.separate_cli("pause").returncode, 0)
        self.on_connect = interrupt
        self.answers.extend([ME, {"id": "501"}, READY])
        self.call("run", "--live", error="paused")
        self.assertEqual(self.call("show")["posts"][0]["state"], "created")
        self.call("run", "--live", error="paused")
        self.assertEqual(len(self.requests), 3)
        self.call("resume")
        self.on_connect = None
        self.answers.extend([ME, READY, {"id": "901"}])
        self.assertEqual(self.call("run", "--live")["event"], "published")
        self.assertEqual([r[1] for r in self.requests if r[0] == "POST"],
                         ["/v1.0/123/threads", "/v1.0/123/threads_publish"])

    def test_slot_closes_before_write(self):
        self.approve()

        def delay(index):
            if index == 3:
                self.now += timedelta(hours=1)
        self.on_connect = delay
        self.answers.extend([ME, {"id": "501"}, READY])
        self.call("run", "--live", error="slot_closed")
        self.assertEqual(len(self.requests), 3)

    def test_pause_after_durable_intent_still_stops_request(self):
        self.approve()

        def save_then_pause(root, campaign):
            state.save(root, campaign)
            if campaign["attempts"][0]["state"] == "publishing":
                state.pause(root)
        self.answers.extend([ME, {"id": "501"}, READY])
        with patch("scripts.promotion.workflow.save", save_then_pause):
            self.call("run", "--live", error="paused")
        show = self.call("show")
        self.assertTrue(show["paused"])
        self.assertEqual(show["posts"][0]["state"], "created")
        self.assertEqual(len(self.requests), 3)

    def test_incomplete_create_never_repeated(self):
        self.approve()
        self.answers.extend([ME, TimeoutError(SECRET)])
        self.call("run", "--live", error="request_failed", phase="creation_unknown")
        self.call("run", "--live", error="creation_incomplete", phase="creation_unknown")
        self.assertEqual(self.call("show")["posts"][0]["state"], "creation_unknown")
        self.assertEqual(len(self.requests), 2)
        self.go_to(2)
        self.publish(2)

    def test_processing_then_terminal_failure_no_publish(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, {"status": "IN_PROGRESS"},
                             {"status": "ERROR", "error_message": SECRET}])
        self.call("run", "--live", error="container_failed")
        self.call("run", "--live", error="container_failed")
        self.assertEqual(self.waits, [30, 60])
        self.assertEqual(len(self.requests), 4)

    def test_bounded_readiness_polls_and_resumes_same_container(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}] + [{"status": "IN_PROGRESS"}] * 5)
        self.call("run", "--live", error="container_pending")
        self.assertEqual(self.waits, [30, 60, 60, 60, 60])
        self.assertEqual(self.call("show")["posts"][0]["state"], "created")
        self.answers.extend([ME, READY, {"id": "901"}])
        self.assertEqual(self.call("run", "--live")["event"], "published")
        self.assertEqual(self.waits[-1], 60)
        self.assertEqual(len([r for r in self.requests if r[1].endswith("/threads")]), 1)
        self.assertEqual(self.requests[-1][2], {"creation_id": ["501"]})

    def test_pause_while_waiting_blocks_even_status_request(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}])

        def pause(seconds):
            self.wait(seconds)
            self.assertEqual(self.separate_cli("pause").returncode, 0)
        with patch.object(cli, "sleep", pause):
            self.call("run", "--live", error="paused")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.call("show")["posts"][0]["state"], "created")
        self.call("resume")
        self.answers.extend([ME, READY, {"id": "901"}])
        self.assertEqual(self.call("run", "--live")["event"], "published")
        self.assertEqual(self.waits, [30])

    def test_wait_ends_at_window_boundary_without_publish(self):
        self.approve()
        self.now = self.now.replace(minute=59, second=20)
        self.answers.extend([ME, {"id": "501"}, {"status": "IN_PROGRESS"}])
        self.call("run", "--live", error="slot_closed")
        self.assertEqual(self.waits, [30, 10])
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.call("run", "--live")["event"], "no_open_slot")

    def test_expiry_and_authorization_checked_after_wait(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}])
        with patch.dict(os.environ, THREADS_EXPIRES_AT="2027-01-04T11:30:15Z"):
            self.call("run", "--live", error="access_expired")
        self.assertEqual(len(self.requests), 2)
        self.answers.extend([ME, {"status": "IN_PROGRESS"}])

        def disable(seconds):
            self.wait(seconds)
            os.environ["THREADS_LIVE"] = "0"
        with patch.object(cli, "sleep", disable):
            self.call("run", "--live", error="live_disabled")
        self.assertEqual(len(self.requests), 4)

    def test_publish_limit_abandon_exact_slot_and_continue_manually(self):
        self.approve()
        tag = self.plan["posts"][0]["tag"]
        args = ("abandon", "--slot", "1", "--confirm")
        self.call(*args, tag, error="not_parked")
        self.answers.extend([ME, {"id": "501"}, READY, (429, {"error": SECRET})])
        self.call("run", "--live", error="provider_limit", phase="publish_unknown")
        self.call(*args, self.plan["posts"][1]["tag"], error="confirmation_mismatch")
        self.call("run", "--live", error="reconciliation_required", phase="publish_unknown")
        self.assertEqual(self.call(*args, tag)["publication"], "unconfirmed")
        self.assertEqual(self.call("run", "--live")["event"], "abandoned")
        self.call("reconcile", "--slot", "1", "--live", error="no_ambiguous_publish")
        self.call(*args, tag, error="not_parked")
        self.assertEqual(len(self.requests), 4)
        self.go_to(2)
        self.publish(2)
        self.go_to(3)
        os.environ["THREADS_ALLOW_UNAPPROVED"] = "1"
        self.call("run", "--live", "--allow-unapproved", error="first_batch_incomplete")
        self.approve(2)
        self.publish(3)
        self.go_to(1)
        self.assertEqual(self.call("run", "--live")["event"], "abandoned")
        self.assertEqual(len(self.requests), 12)

    def test_abandon_saved_container_is_terminal(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, {"status": "UNKNOWN"}])
        self.call("run", "--live", error="status_unknown")
        result = self.call("abandon", "--slot", "1", "--confirm", self.plan["posts"][0]["tag"])
        self.assertEqual(result["publication"], "not_attempted")
        self.assertEqual(self.call("run", "--live")["event"], "abandoned")
        self.assertEqual(len(self.requests), 3)

    def test_timeout_ambiguous_publish_requires_status_only_reconciliation(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, READY, TimeoutError("provider-private")])
        self.call("run", "--live", error="request_failed", phase="publish_unknown")
        self.assertEqual(self.call("show")["posts"][0]["state"], "publish_unknown")
        self.call("run", "--live", error="reconciliation_required", phase="publish_unknown")
        args = ("reconcile", "--slot", "1")
        self.assertEqual(self.call(*args)["event"], "dry_run_reconcile")
        with patch.dict(os.environ, THREADS_LIVE="0"):
            self.call(*args, "--live", error="live_disabled")
        self.assertEqual(len(self.requests), 4)
        for status in (READY, {"status": "OTHER"}, {"status": "EXPIRED"}):
            self.answers.extend([ME, status])
            self.call(*args, "--live", error="publish_unresolved")
        self.answers.extend([ME, SENT])
        self.assertEqual(self.call(*args, "--live")["event"], "reconciled")
        self.assertIsNone(self.call("show")["posts"][0]["post_id"])
        self.assertEqual(self.call("run", "--live")["event"], "already_published")
        self.assertTrue(all(r[0] == "GET" for r in self.requests[4:]))
        self.assertEqual(self.requests[-1][1], "/v1.0/501?fields=status,error_message")

    def test_crash_after_send_durable_intent(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, READY, SystemExit()])
        with self.assertRaises(SystemExit):
            self.call("run", "--live")
        self.assertEqual(self.call("show")["posts"][0]["state"], "publishing")
        self.go_to(2)
        self.call("run", "--live", error="reconciliation_required", phase="publishing")
        self.answers.extend([ME, SENT])
        self.assertEqual(self.call("reconcile", "--slot", "1", "--live")["event"], "reconciled")

    def test_rejected_publish_stays_parked_after_rotation(self):
        self.approve()
        self.answers.extend([ME, {"id": "501"}, READY, (401, {"message": SECRET})])
        self.call("run", "--live", error="access_rejected", phase="publish_unknown")
        os.environ.update(THREADS_ACCESS_TOKEN=SECRET + "-rotated",
                          THREADS_EXPIRES_AT="2027-03-04T00:00:00Z")
        self.call("run", "--live", error="reconciliation_required", phase="publish_unknown")
        self.answers.extend([ME, READY])
        self.call("reconcile", "--slot", "1", "--live", error="publish_unresolved")
        self.assertEqual([r[0] for r in self.requests], ["GET", "POST", "GET", "POST", "GET", "GET"])

    def test_unpublished_and_abandoned_tags_never_meet_target(self):
        self.approve()
        first, second = (p["tag"] for p in self.plan["posts"][:2])
        self.answers.extend([ME, {"id": "501"}, READY, TimeoutError()])
        self.call("run", "--live", error="request_failed", phase="publish_unknown")
        self.call("abandon", "--slot", "1", "--confirm", first)
        db_path = self.root.parent / "uncertain.sqlite"
        db = sqlite3.connect(db_path)
        self.addCleanup(db.close)
        with db:
            db.execute("CREATE TABLE daily_visits(day DATE, source TEXT)")
            db.execute("CREATE TABLE wishes(created_at DATETIME)")
            db.executemany("INSERT INTO daily_visits VALUES ('2027-01-08', ?)",
                           [(first,), (second,)] * 20)
        self.now += timedelta(days=28)
        result = self.call("report", "--analytics", str(db_path))
        self.assertTrue(result["planning_baseline"]["fixed"])
        self.assertEqual(result["confirmed_published_posts"], 0)
        self.assertEqual(result["slots"][0]["publication"], "unconfirmed")
        self.assertEqual(result["slots"][0]["state"], "abandoned")
        self.assertEqual(result["slots"][1]["state"], "draft")
        self.assertEqual(result["totals"]["tagged_visitor_days"], 0)
        self.assertEqual(result["totals"]["uncredited_visitor_days"], 40)
        self.assertFalse(result["directional_target"]["reached"])
        self.go_to(2)
        self.publish(2)
        self.now += timedelta(days=28)
        result = self.call("report", "--analytics", str(db_path))
        self.assertEqual(result["totals"]["tagged_visitor_days"], 20)
        self.assertEqual(result["totals"]["uncredited_visitor_days"], 20)
        self.assertTrue(result["directional_target"]["reached"])

    def test_utc_aggregate_report(self):
        self.approve()
        self.publish(1)
        db_path = self.root.parent / "synthetic #1.sqlite"
        first, second = (p["tag"] for p in self.plan["posts"][:2])
        self.call("report", "--analytics", str(db_path), error="local_io_error")
        self.assertFalse(db_path.exists())
        db = sqlite3.connect(db_path)
        self.addCleanup(db.close)
        with db:
            db.execute("CREATE TABLE daily_visits(day DATE, source TEXT, visitor_key TEXT)")
            db.execute("CREATE TABLE wishes(created_at DATETIME, text TEXT)")
            db.executemany("INSERT INTO daily_visits VALUES (?, ?, 'provider-private')", [
                ("2027-01-03", first), ("2027-01-04", first), ("2027-01-05", first),
                ("2027-01-06", None), ("2027-01-10", second), ("2027-01-11", first),
                ("2027-01-12", "provider-private"), ("2027-02-01", second)])
            db.executemany("INSERT INTO wishes VALUES (?, 'provider-private')", [
                ("2027-01-03 23:59:59",), ("2027-01-04 00:00:00",),
                ("2027-01-10 23:59:59.999999",), ("2027-01-11 00:00:00",),
                ("2027-02-01 00:00:00",)])
        before = db_path.read_bytes()
        args = ("report", "--analytics", str(db_path))
        self.assertIsNone(self.call(*args)["change_from_28_day_baseline"])
        self.now += timedelta(days=28)
        report = self.call(*args)
        self.assertEqual(before, db_path.read_bytes())
        self.assertEqual(report["timezone"], "UTC")
        self.assertEqual(len(report["weeks"]), 4)
        w1, w2 = report["weeks"][:2]
        self.assertEqual(w1["visitor_days_by_tag"][first], 2)
        self.assertEqual(w1["uncredited_visitor_days_by_tag"][second], 1)
        self.assertEqual(w2["visitor_days_by_tag"][first], 1)
        self.assertEqual(w1["overall_stored_wishes_created"], 2)
        self.assertEqual(w2["overall_stored_wishes_created"], 1)
        self.assertEqual(report["confirmed_published_posts"], 1)
        self.assertEqual(report["totals"], {"all_visitor_days": 6, "tagged_visitor_days": 3,
                                             "uncredited_visitor_days": 1,
                                             "overall_stored_wishes_created": 3})
        self.assertEqual(report["change_from_28_day_baseline"]["all_visitor_days"], -41)
        self.assertFalse(report["directional_target"]["reached"])
        self.assertEqual(len(self.requests), 4)
