import json
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select

from jobegal.discovery.providers import now
from jobegal.models import PublicRequest, Verification

from .evidence import extracted
from .identity import OFFICIAL, authority, authorized, clean, scope

CLOSED = {"expired", "explicitly closed", "inferred closed"}
ACTIVE = {"verified listed", "verified application available"}


def latest(db, j):
    return db.scalar(
        select(Verification).filter_by(job_id=j.id).order_by(Verification.id.desc())
    )


def due(db, j):
    last = latest(db, j)
    if not last or (last.due and last.due <= now()):
        return True
    seen = {e.get("extraction") for e in json.loads(last.evidence)["timeline"]}
    return any(
        e["kind"] in {"listed", "closed", "absent"} and e.get("extraction") not in seen
        for e in extracted(db, j)
    )


def invalidations(events):
    """Latest negative observation per target, independent of arrival order."""
    invalid = {}
    for e in events:
        if e["kind"] in {"inaccessible", "soft 404", "generic", "rejected link"}:
            at = datetime.fromisoformat(e["at"])
            invalid[e["url"]] = max(at, invalid.get(e["url"], datetime.min))
    return invalid


def evaluate(db, j, facts, policy, scan_id):
    clock = now()
    prev = latest(db, j)
    prior = prev.state if prev else j.verification_status
    src = authority(db, j, policy)
    official = src in OFFICIAL
    c, p, board = scope(db, j)
    owner = c.verification_status in {"verified", "corroborated"}
    history = json.loads(prev.evidence)["timeline"] if prev else []
    # Positive proof must still refer to this job after a source or link change.
    targets = {clean(j.posting_url or j.url), clean(j.application_url)}
    history = [
        e
        for e in history
        if e["kind"] not in {"listed", "application"}
        or (
            authorized(db, j, e["url"])
            and (e["origin"] == "extraction" or e["url"] in targets)
        )
    ]
    events = {
        json.dumps(e, sort_keys=True): e
        for e in history + facts
        if e["origin"] not in {"cache", "legacy", "provider"}
        and e["kind"] != "historical"
    }
    timeline = sorted(events.values(), key=lambda e: e["at"])

    def times(*kinds):
        return [datetime.fromisoformat(e["at"]) for e in timeline if e["kind"] in kinds]

    def last(*kinds):
        return max(times(*kinds), default=datetime.min)

    # A form is only indirect listing evidence. A later failed check of
    # that URL invalidates it without erasing independent board evidence.
    invalid = invalidations(timeline)

    def supported(kind):
        return max(
            (
                datetime.fromisoformat(e["at"])
                for e in timeline
                if e["kind"] == kind
                and datetime.fromisoformat(e["at"])
                > invalid.get(e["url"], datetime.min)
            ),
            default=datetime.min,
        )

    available = supported("application")
    listing = max(supported("listed"), available)
    observed = last("listed", "application")
    closed = last("closed")
    problem = last("inaccessible", "soft 404", "generic", "rejected link")
    absent = {t.date() for t in times("absent") if t > observed}
    fresh = listing >= clock - timedelta(days=policy.fresh_days)
    d = json.loads(j.details or "{}")
    closing = date.fromisoformat(d["closing"]) if d.get("closing") else None
    expired = closing and closing < clock.date()
    positive = listing > datetime.min
    previous_listing = prev.listed_at if prev and prev.listed_at else datetime.min
    if not official:
        state = (
            "rejected"
            if c.verification_status == "rejected"
            or (p and p.verification_status == "rejected")
            else "unverified"
        )
    elif closed > datetime.min and closed == observed:
        state = "conflicting evidence"
    elif closed > observed:
        state = "explicitly closed"
    elif expired:
        state = "conflicting evidence" if observed.date() > closing else "expired"
    elif (
        positive
        and (prior in CLOSED or (closed > previous_listing))
        and listing > max(closed, last("absent"))
    ):
        state = "reopened candidate"
    elif (
        prior == "reopened candidate"
        and prev
        and listing <= (prev.listed_at or datetime.min)
    ):
        state = prior
    elif absent:
        state = (
            "inferred closed" if len(absent) >= policy.absences else "potentially stale"
        )
    elif not fresh and problem > listing and problem == last("inaccessible"):
        state = "temporarily inaccessible"
    elif not fresh and problem > listing and problem == last("soft 404"):
        state = "potentially stale"
    elif fresh:
        state = (
            "verified application available"
            if available >= clock - timedelta(days=policy.fresh_days)
            and available > closed
            and (
                prior != "reopened candidate"
                or available
                > (prev.listed_at if prev and prev.listed_at else datetime.min)
            )
            else "verified listed"
        )
    elif positive or (
        j.last_seen and j.last_seen < clock - timedelta(days=policy.fresh_days)
    ):
        state = "potentially stale"
    else:
        state = "unverified"
    flags = dict(
        ownership=owner,
        authority=official,
        listing=official and fresh and listing > closed and not absent,
        application=state == "verified application available",
        fresh=official and fresh,
    )
    points = {k: w if flags[k] else 0 for k, w in policy.weights.items()}
    interval = timedelta(
        days=policy.active_days if state in ACTIVE else policy.unknown_days
    )
    if state == "temporarily inaccessible":
        interval = timedelta(
            hours=policy.retry_hours.get(
                j.platform or "web", policy.retry_hours.get("default", 24)
            )
        )
    next_due = None if state in CLOSED else clock + interval
    if state == "temporarily inaccessible":
        hosts = {
            urlsplit(e["url"]).hostname for e in timeline if e["kind"] == "inaccessible"
        }
        retry = db.scalar(
            select(func.max(PublicRequest.retry_after)).where(
                PublicRequest.host.in_(hosts)
            )
        )
        if retry:
            next_due = max(next_due, retry)
    if state in ACTIVE:
        if state == "verified application available":
            next_due = min(next_due, available + timedelta(days=policy.fresh_days))
        next_due = min(next_due, listing + timedelta(days=policy.fresh_days))
        if closing:
            next_due = min(
                next_due,
                datetime.combine(closing + timedelta(days=1), datetime.min.time()),
            )
    if prev and prev.due and next_due and state == prior and timeline == history:
        next_due = min(prev.due, next_due)
    checked = max(
        (
            datetime.fromisoformat(e["at"])
            for e in facts
            if e["origin"] in {"direct", "extraction"}
            and e["kind"]
            in {"listed", "application", "closed", "absent", "generic", "soft 404"}
        ),
        default=None,
    )
    if checked and official and (not j.verified_at or checked > j.verified_at):
        j.verified_at = checked
    j.verification_status = state
    evidence = dict(
        reason={
            "verified listed": "Recent attributable listing or detail",
            "verified application available": "Recent job-specific public form",
            "temporarily inaccessible": "An access failure is newer than listing evidence",
            "explicitly closed": "Latest attributable notice explicitly closes this role",
            "expired": "Closing date passed without a newer listing",
            "conflicting evidence": "Listing contradicts a dated closure or expiry",
            "reopened candidate": "Relisted after closure, awaiting independent recheck",
            "inferred closed": "Corroborated absence on separate complete-board dates",
            "potentially stale": "Age, soft 404 or missing board membership requires review",
            "rejected": "Employer or portal rejected",
            "unverified": "Missing ownership or current job-specific evidence",
        }[state],
        source=src,
        domain=c.domain,
        ownership=c.verification_status,
        portal=board,
        association=p.source_url if p else None,
        closing=d.get("closing"),
        published=d.get("published"),
        points=points,
        weights=policy.weights,
        events=facts,
        invalidated={u: t.isoformat() for u, t in invalid.items()},
        fresh_days=policy.fresh_days,
        timeline=timeline,
        absence_days=len(absent),
        decision=state,
    )
    db.add(
        Verification(
            scan_id=scan_id,
            job_id=j.id,
            previous=prior,
            state=state,
            score=sum(points.values()),
            evidence=json.dumps(evidence),
            listed_at=observed if observed > datetime.min and official else None,
            due=next_due,
        )
    )
