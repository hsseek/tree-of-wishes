"""At most one open slot. Only pre-publication containers can resume."""

from datetime import datetime, timedelta
import os

from .plan import window
from .provider import Threads
from .state import Blocked, UNCERTAIN, paused, save, verify_claim


def authorized(state, week, allow_unapproved):
    if not state["approvals"][0]:
        raise Blocked("first_batch_unapproved")
    if state["approvals"][week - 1]:
        return
    if not allow_unapproved or os.environ.get("THREADS_ALLOW_UNAPPROVED") != "1":
        raise Blocked("unapproved")
    if any(a["state"] != "published" for a in state["attempts"][:2]):
        raise Blocked("first_batch_incomplete")


def require_live(root, plan):
    if os.environ.get("THREADS_LIVE") != "1":
        raise Blocked("live_disabled")
    verify_claim(root, plan)


def readiness(api, post, attempt, sleep, guard, transition):
    """Keep the next poll time across scheduler runs and limit each run to five polls."""
    clock = api.clock
    deadline = min(datetime.fromisoformat(post["closes"]), clock() + timedelta(minutes=5))

    def poll_guard():
        guard()
        if clock() >= deadline:
            raise Blocked("container_pending")

    for _ in range(5):
        poll_guard()
        due = datetime.fromisoformat(attempt["next_check"]) if "next_check" in attempt else clock()
        delay = (min(due, deadline) - clock()).total_seconds()
        if delay > 0:
            sleep(delay)
            poll_guard()
        status = api.status(attempt["container"], poll_guard)
        if status != "IN_PROGRESS":
            break
        attempt["next_check"] = (clock() + timedelta(minutes=1)).isoformat()
        transition("created")
    else:
        raise Blocked("container_pending")

    attempt.pop("next_check", None)
    return status


def run(root, state, clock, live, allow_unapproved, sleep):
    plan = state["plan"]
    if live:
        require_live(root, plan)
    if paused(root):
        raise Blocked("paused")
    now = clock()
    for post, attempt in zip(plan["posts"], state["attempts"]):
        if attempt["state"] in UNCERTAIN:
            raise Blocked("reconciliation_required", slot=post["slot"], phase=attempt["state"])
    for post, attempt in zip(plan["posts"], state["attempts"]):
        if window(post, now) == "open":
            break
    else:
        return {"event": "no_open_slot"}
    slot = post["slot"]
    # Creation alone cannot publish. Park this slot, preserving future slots.
    if attempt["state"] in ("creating", "creation_unknown"):
        raise Blocked("creation_incomplete", slot=slot, phase=attempt["state"])
    if attempt["state"] == "published":
        return {"event": "already_published", "slot": slot}
    if attempt["state"] == "abandoned":
        return {"event": "abandoned", "slot": slot, "publication": attempt["publication"]}
    if attempt["state"] == "failed":
        raise Blocked("container_failed")
    authorized(state, post["week"], allow_unapproved)
    if not live:
        return {"event": "dry_run", "post": post}

    api = Threads(plan["account"], clock)

    def guard():
        require_live(root, plan)
        authorized(state, post["week"], allow_unapproved)
        api.check_access()
        if window(post, clock()) != "open":
            raise Blocked("slot_closed")
        if paused(root):
            raise Blocked("paused")

    def transition(phase):
        attempt["state"] = phase
        save(root, state)

    def before_send(phase):
        # Called with TLS established, immediately before the HTTP write.
        guard()
        previous = attempt["state"]
        transition(phase)
        try:
            guard()
        except Blocked:
            transition(previous)  # No bytes sent yet.
            raise

    api.verify(guard)
    if attempt["state"] == "draft":
        try:
            container = api.create(post["payload"], lambda: before_send("creating"))
        except Blocked as exc:
            if attempt["state"] == "creating":
                transition("creation_unknown")
                raise Blocked(str(exc), slot=slot, phase=attempt["state"]) from None
            raise
        attempt["container"] = container
        attempt["next_check"] = (clock() + timedelta(seconds=30)).isoformat()
        transition("created")

    container = attempt["container"]
    status = readiness(api, post, attempt, sleep, guard, transition)
    if status == "PUBLISHED":
        transition("published")
        return {"event": "reconciled", "slot": slot}
    if status in ("ERROR", "EXPIRED"):
        transition("failed")
        raise Blocked("container_failed")
    if status != "FINISHED":
        raise Blocked("status_unknown")

    guard()
    try:
        attempt["post_id"] = api.publish(container, lambda: before_send("publishing"))
    except Blocked as exc:
        if attempt["state"] == "publishing":
            transition("publish_unknown")
            raise Blocked(str(exc), slot=slot, phase=attempt["state"]) from None
        raise
    transition("published")
    return {"event": "published", "slot": slot}


def reconcile(root, state, clock, live, slot):
    """Read-only at the provider. FINISHED alone cannot disprove a prior publish."""
    def guard():
        require_live(root, state["plan"])

    if live:
        guard()
    attempt = state["attempts"][slot - 1]
    if attempt["state"] == "published":
        return {"event": "already_published", "slot": slot}
    if attempt["state"] not in UNCERTAIN:
        raise Blocked("no_ambiguous_publish")
    if not live:
        return {"event": "dry_run_reconcile", "slot": slot}
    api = Threads(state["plan"]["account"], clock)
    api.verify(guard)
    if api.status(attempt["container"], guard) != "PUBLISHED":
        raise Blocked("publish_unresolved")
    attempt["state"] = "published"
    save(root, state)
    return {"event": "reconciled", "slot": slot}


def check(root, state, clock, live):
    """Read the profile only, to notice lost access before a post is due."""
    def guard():
        require_live(root, state["plan"])

    if not live:
        return {"event": "dry_run_check"}
    guard()
    Threads(state["plan"]["account"], clock).verify(guard)
    return {"event": "access_ok"}
