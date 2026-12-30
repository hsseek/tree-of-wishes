"""Single, trusted, operator-owned local directory per pilot. Linux/POSIX only."""

from contextlib import contextmanager
from datetime import date, datetime
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from .plan import HANDLE, approval, digest, drafts, window

UNCERTAIN = ("publishing", "publish_unknown")
PARKED = (*UNCERTAIN, "creating", "creation_unknown", "created", "failed")


class Blocked(Exception):
    """Only identifiers defined in the program may reach the alert output."""

    def __init__(self, reason, *, slot=None, phase=None):
        super().__init__(reason)
        self.alert = {"event": "promotion_alert", "reason": reason}
        if slot is not None:
            self.alert.update(slot=slot, state=phase)


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,29}", value)


def sync_dir(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def locked(root):
    # Hold across all network transitions. Pause intentionally bypasses this.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("busy") from None
        yield
    finally:
        os.close(fd)


def pause(root):
    if not (root / "campaign.json").is_file():
        raise Blocked("campaign_missing")
    (root / "PAUSED").touch(mode=0o600)
    sync_dir(root)


def resume(root):
    (root / "PAUSED").unlink(missing_ok=True)
    sync_dir(root)


def paused(root):
    try:
        (root / "PAUSED").lstat()
    except FileNotFoundError:
        return False
    return True


def write_json(path, data):
    # A crash leaves the last durable transition or its successor, never half a file.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    sync_dir(path.parent)


def save(root, state):
    write_json(root / "campaign.json", {"state": state, "checksum": digest(state)})


def claim_dir(account):
    home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not home.is_absolute():
        raise Blocked("invalid_state_home")
    return home / "tree-of-wishes-threads" / account


def owner(root, plan):
    return {"directory": str(root.resolve(strict=True)), "plan": digest(plan)}


def verify_claim(root, plan):
    claim = claim_dir(plan["account"])
    try:
        record = json.loads((claim / "owner.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Blocked("init_incomplete" if claim.exists() else "claim_missing") from None
    except ValueError:
        raise Blocked("claim_invalid") from None
    if record != owner(root, plan):
        raise Blocked("claim_mismatch")


def initialize(root, start, account):
    if not identifier(account):
        raise Blocked("invalid_account_id")
    plan = {"start": start.isoformat(), "account": account, "handle": HANDLE,
            "posts": drafts(start)}
    state = {"plan": plan, "approvals": [None] * 4,
             "attempts": [{"state": "draft"} for _ in plan["posts"]]}
    claim = claim_dir(account)
    if claim.exists() and not (claim / "owner.json").is_file():
        raise Blocked("init_incomplete")
    if root.exists():
        raise Blocked("state_path_exists")
    if not root.parent.is_dir() or claim.resolve().is_relative_to(root.resolve()):
        raise Blocked("invalid_state_path")
    claim.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    sync_dir(claim.parent.parent)
    try:
        claim.mkdir(mode=0o700)  # Exclusive across state directories and processes.
    except FileExistsError:
        raise Blocked("account_claimed") from None
    # Only publish ownership after the new campaign is durable. Never auto-release
    # an interrupted claim, even if no campaign file survived.
    try:
        sync_dir(claim.parent)
        root.mkdir(mode=0o700)
        sync_dir(root.parent)
        save(root, state)
        write_json(claim / "owner.json", owner(root, plan))
    except OSError:
        raise Blocked("init_incomplete") from None
    return state


def load(root):
    try:
        data = json.loads((root / "campaign.json").read_text(encoding="utf-8"))
        state = data["state"]
        plan = state["plan"]
        if data["checksum"] != digest(state):
            raise Blocked("invalid_state")
        if (not identifier(plan["account"]) or plan["handle"] != HANDLE
                or plan["posts"] != drafts(date.fromisoformat(plan["start"]))
                or len(state["attempts"]) != 8 or len(state["approvals"]) != 4):
            raise Blocked("plan_mismatch")
        for week, value in enumerate(state["approvals"], 1):
            if value is not None and value != approval(plan, week):
                raise Blocked("stale_approval")
        for attempt in state["attempts"]:
            phase = attempt["state"]
            if "post_id" in attempt and (phase != "published" or not identifier(attempt["post_id"])):
                raise Blocked("invalid_state")
            if "next_check" in attempt and datetime.fromisoformat(attempt["next_check"]).tzinfo is None:
                raise Blocked("invalid_state")
            if phase == "abandoned":
                phase = attempt["abandoned_from"]
                if phase not in PARKED or attempt["publication"] != publication(phase):
                    raise Blocked("invalid_state")
            elif "publication" in attempt or "abandoned_from" in attempt:
                raise Blocked("invalid_state")
            if phase in ("draft", "creating", "creation_unknown"):
                if "container" in attempt:
                    raise Blocked("invalid_state")
            elif phase in ("created", "publishing", "publish_unknown", "published", "failed"):
                if not identifier(attempt["container"]):
                    raise Blocked("invalid_state")
            else:
                raise Blocked("invalid_state")
        return state
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Blocked("invalid_state") from None


def approve(root, state, week, expected, now):
    plan = state["plan"]
    if expected != approval(plan, week):
        raise Blocked("stale_approval")
    if window(plan["posts"][week * 2 - 1], now) == "closed":
        raise Blocked("week_closed")
    state["approvals"][week - 1] = expected
    save(root, state)


def publication(phase):
    if phase == "published":
        return "confirmed"
    return "unconfirmed" if phase in UNCERTAIN else "not_attempted"


def abandon(root, state, slot, confirm):
    if confirm != state["plan"]["posts"][slot - 1]["tag"]:
        raise Blocked("confirmation_mismatch")
    attempt = state["attempts"][slot - 1]
    phase = attempt["state"]
    if phase not in PARKED:
        raise Blocked("not_parked")
    attempt.pop("next_check", None)
    attempt.update(state="abandoned", abandoned_from=phase, publication=publication(phase))
    save(root, state)
    return {"event": "abandoned", "slot": slot, "publication": attempt["publication"]}


def outcome(attempt):
    phase = attempt["state"]
    return {"state": phase, "publication": attempt.get("publication", publication(phase))}


def inspect(root, state, now):
    plan = state["plan"]
    return {**plan, "paused": paused(root),
            "weeks": [{"week": i, "digest": approval(plan, i), "approved": bool(value)}
                      for i, value in enumerate(state["approvals"], 1)],
            "posts": [{**post, **outcome(attempt), "post_id": attempt.get("post_id"),
                       "window": window(post, now)}
                      for post, attempt in zip(plan["posts"], state["attempts"])]}
