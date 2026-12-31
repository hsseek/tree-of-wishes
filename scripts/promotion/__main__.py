"""Operator CLI. stdout is JSON. Route stderr JSON alerts and nonzero exits."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import sys
from time import sleep

from . import state, workflow
from .plan import HANDLE, SEOUL, drafts
from .report import report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Never echo arbitrary arguments (including misplaced secrets).
        raise state.Blocked("invalid_arguments")


def arguments(argv):
    parser = Parser(
        prog="python3 -m scripts.promotion", allow_abbrev=False,
        description="Four weeks, 20:00–21:00 Asia/Seoul on the start date and three days "
                    "later each week. Missed slots are skipped. Keep one state directory "
                    "for the entire pilot. Review show before approving each week's digest.",
        epilog="API requests require --live and THREADS_LIVE=1. Supply THREADS_ACCESS_TOKEN "
               "and THREADS_EXPIRES_AT (ISO 8601 with UTC offset) in the environment. "
               "Rotate both together for the same account before expiry or after revocation. "
               "No automatic refresh. Route JSON alerts on stderr to the operator.",
    )
    parser.add_argument("--state", type=Path, help="private directory, required except for preview")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preview", "init"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--start", required=True, type=date.fromisoformat, help="first posting date in Seoul")
        if name == "init":
            cmd.add_argument("--account-id", required=True, help=f"numeric Threads ID of {HANDLE}")
    for name in ("show", "pause", "resume"):
        commands.add_parser(name)
    approve = commands.add_parser("approve", allow_abbrev=False)
    approve.add_argument("--week", required=True, type=int, choices=range(1, 5))
    approve.add_argument("--digest", required=True, help="exact week digest from show")
    abandon = commands.add_parser("abandon", allow_abbrev=False,
                                  help="permanently retire one parked slot without any request")
    abandon.add_argument("--slot", type=int, choices=range(1, 9), required=True)
    abandon.add_argument("--confirm", required=True, help="exact slot tag from show")
    for name in ("run", "reconcile", "check"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--live", action="store_true", help="requires THREADS_LIVE=1")
        if name == "run":
            cmd.add_argument("--allow-unapproved", action="store_true",
                             help="requires THREADS_ALLOW_UNAPPROVED=1 and published week 1")
        elif name == "reconcile":
            cmd.add_argument("--slot", type=int, choices=range(1, 9), required=True)
    commands.add_parser("report", allow_abbrev=False).add_argument("--analytics", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command != "preview" and args.state is None:
        raise state.Blocked("state_required")
    return args


def clock():
    return datetime.now(SEOUL)


def dispatch(args):
    root = args.state
    command = args.command
    if command == "preview":
        return {"handle": HANDLE, "posts": drafts(args.start)}
    if command == "init":
        campaign = state.initialize(root, args.start, args.account_id)
        return state.inspect(root, campaign, clock())
    if command == "pause":
        state.pause(root)
        return {"event": "paused"}
    if command == "show":
        return state.inspect(root, state.load(root), clock())
    if command == "report":
        return report(state.load(root), args.analytics, clock())
    with state.locked(root):
        campaign = state.load(root)
        if command == "resume":
            state.resume(root)
            return {"event": "resumed"}
        if command == "approve":
            state.approve(root, campaign, args.week, args.digest, clock())
            return {"event": "approved", "week": args.week}
        if command == "abandon":
            return state.abandon(root, campaign, args.slot, args.confirm)
        if command == "run":
            return workflow.run(root, campaign, clock, args.live, args.allow_unapproved, sleep)
        if command == "check":
            return workflow.check(root, campaign, clock, args.live)
        if command == "reconcile":
            return workflow.reconcile(root, campaign, clock, args.live, args.slot)
        raise state.Blocked("invalid_command")


def main(argv=None):
    try:
        result = dispatch(arguments(argv))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except state.Blocked as exc:
        alert = exc.alert
    except sqlite3.Error:
        alert = state.Blocked("analytics_error").alert
    except OSError:
        alert = state.Blocked("local_io_error").alert
    except Exception:
        alert = state.Blocked("internal_error").alert
    print(json.dumps(alert), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
