"""Aggregate only. Never load app config or read visitor-level fields."""

from contextlib import closing
from datetime import date, timedelta, timezone
import sqlite3

from .state import Blocked, outcome


def report(state, path, now):
    plan = state["plan"]
    start = date.fromisoformat(plan["start"])
    today = now.astimezone(timezone.utc).date()
    tags = [post["tag"] for post in plan["posts"]]
    slots = [{"slot": p["slot"], "tag": p["tag"], **outcome(a)}
             for p, a in zip(plan["posts"], state["attempts"])]
    confirmed = {s["tag"] for s in slots if s["state"] == "published"}
    uri = path.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        weeks = []
        for i in range(4):
            first = start + timedelta(days=i * 7)
            end = first + timedelta(days=7)
            bounds = (first.isoformat(), end.isoformat())
            visitors, = db.execute(
                "SELECT count(*) FROM daily_visits WHERE day >= ? AND day < ?", bounds
            ).fetchone()
            counts = dict.fromkeys(tags, 0)
            marks = ",".join("?" for _ in tags)
            rows = db.execute(
                f"""SELECT source, count(*) FROM daily_visits
                    WHERE day >= ? AND day < ? AND source IN ({marks})
                    GROUP BY source""", (*bounds, *tags))
            for tag, count in rows:
                if tag not in counts:
                    raise Blocked("unexpected_source")
                counts[tag] = count
            wishes, = db.execute(
                "SELECT count(*) FROM wishes WHERE created_at >= ? AND created_at < ?", bounds
            ).fetchone()
            credited = {tag: n for tag, n in counts.items() if tag in confirmed}
            other = {tag: n for tag, n in counts.items() if tag not in confirmed}
            weeks.append({"week": i + 1, "start": bounds[0], "end_exclusive": bounds[1],
                          "complete": end <= today, "all_visitor_days": visitors,
                          "visitor_days_by_tag": credited, "tagged_visitor_days": sum(credited.values()),
                          "uncredited_visitor_days_by_tag": other,
                          "uncredited_visitor_days": sum(other.values()),
                          "overall_stored_wishes_created": wishes})

    totals = {k: sum(w[k] for w in weeks) for k in (
        "all_visitor_days", "tagged_visitor_days", "uncredited_visitor_days",
        "overall_stored_wishes_created")}
    complete = weeks[-1]["complete"]
    return {
        "timezone": "UTC", "as_of": now.astimezone(timezone.utc).isoformat(),
        "slots": slots, "confirmed_published_posts": len(confirmed),
        "weeks": weeks, "totals": totals,
        "planning_baseline": {"fixed": True, "start": "2026-11-30", "end_exclusive": "2026-12-28",
                              "all_visitor_days": 47, "overall_stored_wishes_created": 0},
        "change_from_28_day_baseline": {
            "all_visitor_days": totals["all_visitor_days"] - 47,
            "overall_stored_wishes_created": totals["overall_stored_wishes_created"],
        } if complete else None,
        "directional_target": {"posts_planned": 8, "tagged_visitor_days": 20,
                               "reached": (bool(confirmed) and totals["tagged_visitor_days"] >= 20)
                               if complete else None},
        "notes": [
            "One visitor-day per visitor per UTC day. Only the first touch that day gets credit.",
            "Only confirmed published slots count toward the target. Other pilot tags are uncredited.",
            "Wish counts are site-wide, exclude deleted wishes and cannot be attributed to posts.",
            "Incomplete weeks include only available data. The benchmark is directional only.",
        ],
    }
