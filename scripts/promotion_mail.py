"""Email the operator (REPORT_EMAIL) about the Threads pilot. Run by systemd.

    python -m scripts.promotion_mail alert --unit NAME --state DIR
    python -m scripts.promotion_mail daily --state DIR --analytics DB [--force]

`alert` sends each distinct failure once per day, so one never hides another.
`daily` reports each slot that closed without a confirmed post, and each
finished week, once.
What was sent is remembered in mail.json next to the campaign directory.
"""
import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys

from scripts.promotion.plan import SEOUL
from scripts.promotion.state import write_json

# The operator's own switches. Slots missed because of them are still reported.
QUIET = {"paused", "live_disabled"}


HINTS = {"access_blocked": "Meta blocked API access. Open https://developers.facebook.com/apps/ "
                           "and complete any account confirmation shown there."}


def send(subject, body):
    # Imported here because app.config loads .env and prepares uploads/.
    from app.config import REPORT_EMAIL, SMTP_HOST
    from app.services.email import send_email
    if not SMTP_HOST or not REPORT_EMAIL:
        # send_email() would silently do nothing.
        raise SystemExit("SMTP_HOST and REPORT_EMAIL must be set")
    send_email(REPORT_EMAIL, subject, body)


def remembered(state):
    """Anything unusable is ignored: repeating an email beats losing one."""
    try:
        data = json.loads((state.parent / "mail.json").read_text(encoding="utf-8"))
        reasons, missed = data["alerts"]["reasons"], data["missed"]
        if (isinstance(reasons, list) and isinstance(missed, list)
                and isinstance(data["week"], int) and {"day", "start"} <= {*data["alerts"], *data}):
            return data
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        pass
    return {"alerts": {"day": "", "reasons": []}, "start": "", "missed": [], "week": 0}


def alerts(journal):
    """Keep only the CLI's own fixed-vocabulary alert lines, minus QUIET ones."""
    found, quiet = [], False
    for line in journal.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("event") != "promotion_alert":
            continue
        if data.get("reason") in QUIET:
            quiet = True
            continue
        text = ", ".join(f"{k}={data[k]}" for k in ("reason", "slot", "state") if k in data)
        if text not in found:
            found.append(text)
    if not found and not quiet:
        found = ["no reason was logged; read the journal"]
    return found


def alert(unit, state, now):
    journal = subprocess.run(
        ["journalctl", "--user", "-u", unit, "--since", "-15min", "-o", "cat", "--no-pager"],
        capture_output=True, text=True, timeout=30).stdout
    memory, today = remembered(state), now.date().isoformat()
    sent = memory["alerts"]["reasons"] if memory["alerts"]["day"] == today else []
    fresh = [r for r in alerts(journal) if f"{unit}: {r}" not in sent]
    if not fresh:
        print("nothing new to send")
        return
    send("[Tree of Wishes] Threads promotion needs attention",
         f"{unit} failed.\n\n" + "\n".join(f"- {r}" for r in fresh)
         + "".join(f"\n\n{hint}" for key, hint in HINTS.items()
                   if any(f"reason={key}" in r.split(", ") for r in fresh))
         + f"\n\nDetails: journalctl --user -u {unit}\n"
         "Next steps: 'Recovering from a failure' in README.md.\n"
         "The same reason is not emailed again today.\n")
    memory["alerts"] = {"day": today, "reasons": sent + [f"{unit}: {r}" for r in fresh]}
    write_json(state.parent / "mail.json", memory)


def cli(state, *args):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.promotion", "--state", str(state), *args],
        capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise SystemExit(result.stderr.strip())
    return json.loads(result.stdout)


def status(post):
    if post["window"] == "closed" and post["state"] in ("draft", "created"):
        return "missed"
    if post["publication"] == "unconfirmed":
        return f"{post['state']}, publication unconfirmed"
    return post["state"]


def summary(data, posts, week):
    w, totals = data["weeks"][week - 1], data["totals"]
    last = date.fromisoformat(w["end_exclusive"]) - timedelta(days=1)
    lines = [f"Week {week} of 4: {w['start']} to {last} (UTC)"
             + ("" if w["complete"] else ", still in progress"),
             f"- Visitor-days from confirmed posts: {w['tagged_visitor_days']}",
             f"- All visitor-days: {w['all_visitor_days']}",
             f"- New wishes, whole site: {w['overall_stored_wishes_created']}", "",
             "Pilot to date",
             f"- Visitor-days from confirmed posts: {totals['tagged_visitor_days']} "
             f"(target {data['directional_target']['tagged_visitor_days']})",
             f"- Visitor-days on other pilot links, not counted: {totals['uncredited_visitor_days']}",
             f"- All visitor-days: {totals['all_visitor_days']}",
             f"- New wishes, whole site: {totals['overall_stored_wishes_created']}",
             f"- Posts confirmed: {data['confirmed_published_posts']} of 8"]
    if data["weeks"][3]["complete"]:
        base = data["planning_baseline"]
        end = date.fromisoformat(base["end_exclusive"]) - timedelta(days=1)
        lines += [f"- Fixed 28-day baseline, {base['start']} to {end} (UTC): "
                  f"{base['all_visitor_days']} visitor-days from all sources, "
                  f"{base['overall_stored_wishes_created']} wishes"]
    lines += ["", "Posts"]
    for post in posts:
        tag = post["tag"]
        visits = sum(x["visitor_days_by_tag"].get(tag, 0)
                     + x["uncredited_visitor_days_by_tag"].get(tag, 0) for x in data["weeks"])
        lines.append(f"- {post['slot']} {tag}: {status(post)}, {visits} visitor-days")
    if data["weeks"][3]["complete"]:
        lines += ["", "The pilot is over. Disable the timers (see README.md)."]
    return "\n".join([*lines, "", *data["notes"], ""])


def daily(state, analytics, force, now):
    posts = cli(state, "show")["posts"]
    memory = remembered(state)
    start = posts[0]["opens"][:10]
    if memory["start"] != start:
        memory.update(start=start, missed=[], week=0)

    # Also a second chance to hear about a failure whose alert could not be sent.
    missed = [p for p in posts if p["window"] == "closed" and p["slot"] not in memory["missed"]
              and p["state"] not in ("published", "abandoned")]
    if missed:
        send("[Tree of Wishes] Threads post not confirmed",
             "No confirmed post before the window closed:\n\n"
             + "\n".join(f"- slot {p['slot']}, {p['opens'][:16]} KST: {status(p)}" for p in missed)
             + "\n\nMissed posts are skipped, not caught up. If one is unconfirmed, check the "
             "profile and see README.md. If you did not expect a missed post, check "
             "that the pilot is approved, live and not paused, and that the server was on.\n")
        memory["missed"] += [p["slot"] for p in missed]
        write_json(state.parent / "mail.json", memory)

    data = cli(state, "report", "--analytics", str(analytics))
    done = max((w["week"] for w in data["weeks"] if w["complete"]), default=0)
    for week in range(memory["week"] + 1, done + 1):
        send(f"[Tree of Wishes] Threads pilot week {week}", summary(data, posts, week))
        memory["week"] = week
        write_json(state.parent / "mail.json", memory)
    if force and done < 4:
        send(f"[Tree of Wishes] Threads pilot week {done + 1}", summary(data, posts, done + 1))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("alert", "daily"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--state", type=Path, required=True)
        if name == "alert":
            cmd.add_argument("--unit", required=True)
        else:
            cmd.add_argument("--analytics", type=Path, required=True)
            cmd.add_argument("--force", action="store_true", help="also email the current week now")
    args = parser.parse_args(argv)
    now = datetime.now(SEOUL)
    if args.command == "alert":
        alert(args.unit, args.state, now)
    else:
        daily(args.state, args.analytics, args.force, now)


if __name__ == "__main__":
    main()
