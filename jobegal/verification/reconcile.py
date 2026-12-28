"""Conservative read-time reconciliation. Member records remain immutable."""

import json
from datetime import datetime, timedelta

from jobegal.discovery.providers import now

from .identity import OFFICIAL, authority, authorized, clean
from .lifecycle import ACTIVE, CLOSED, invalidations, latest
from .policy import VerificationPolicy

APPLICATION = "verified application available"
CONFLICT = "conflicting evidence"
REOPENED = "reopened candidate"
FIELDS = (
    "required",
    "preferred",
    "minimum",
    "maximum",
    "arrangement",
    "published",
    "closing",
    "responsibilities",
    "qualifications",
    "salary",
    "currency",
    "employment",
    "seniority",
    "department",
)


def missing(value):
    return (
        value is None
        or value == []
        or (isinstance(value, str) and value.strip().casefold() in {"", "unknown"})
    )


def valid_timeline(proof, clock):
    """Stored observations are naive UTC. Ambiguous ordering cannot authorize a link."""
    try:
        return all(
            datetime.fromisoformat(e["at"]) <= clock for e in proof.get("timeline", [])
        )
    except (TypeError, ValueError, KeyError):
        return False


def reconcile(db, primary, group):
    policy = VerificationPolicy()
    clock = now()
    sources = []
    rows = []
    snapshots = []
    invalid_clock = False
    for j in group:
        v = latest(db, j)
        proof = json.loads(v.evidence) if v else {}
        if not valid_timeline(proof, clock):
            invalid_clock = True
            proof = dict(proof, rejected_timeline=proof["timeline"], timeline=[])
        snapshots.append((j, v, proof, authority(db, j, policy) in OFFICIAL))
    invalid = invalidations(
        e
        for _, _, proof, official in snapshots
        if official
        for e in proof.get("timeline", [])
    )
    for j, v, proof, official in snapshots:
        d = json.loads(j.details or "{}")
        status = j.verification_status
        if official and j.status == "explicitly closed" and status not in CLOSED:
            status = (
                CONFLICT
                if status in ACTIVE or status == REOPENED
                else "explicitly closed"
            )
        cutoff = clock - timedelta(days=proof.get("fresh_days", policy.fresh_days))
        if (
            status in ACTIVE
            and v
            and (not v.listed_at or not cutoff < v.listed_at <= clock)
        ):
            status = "potentially stale"
        if (
            official
            and status not in CLOSED | {CONFLICT}
            and d.get("closing")
            and d["closing"] < clock.date().isoformat()
        ):
            status = (
                CONFLICT
                if v and v.listed_at and v.listed_at.date().isoformat() > d["closing"]
                else "expired"
            )
        url = clean(j.application_url)
        applications = [
            e
            for e in proof.get("timeline", [])
            if e["kind"] == "application"
            and datetime.fromisoformat(e["at"]) > invalid.get(e["url"], datetime.min)
            and datetime.fromisoformat(e["at"]) > cutoff
            and e["url"] in {url, clean(j.posting_url or j.url)}
            and authorized(db, j, e["url"])
        ]
        if (
            status == "verified listed"
            and v
            and not any(
                e["kind"] in {"listed", "application"}
                and datetime.fromisoformat(e["at"]) > cutoff
                and datetime.fromisoformat(e["at"])
                > invalid.get(e["url"], datetime.min)
                and authorized(db, j, e["url"])
                for e in proof.get("timeline", [])
            )
        ):
            status = "unverified"
        if status == APPLICATION:
            if applications:
                url = max(applications, key=lambda e: e["at"])["url"]
            else:
                status = (
                    "verified listed"
                    if any(
                        e["kind"] == "listed"
                        and authorized(db, j, e["url"])
                        and datetime.fromisoformat(e["at"]) > cutoff
                        and datetime.fromisoformat(e["at"])
                        > invalid.get(e["url"], datetime.min)
                        for e in proof.get("timeline", [])
                    )
                    else "unverified"
                )
        if (
            invalid_clock
            or (
                not applications
                and (
                    j.verification_status == APPLICATION
                    or any(
                        e["kind"] == "application" and e["url"] == url
                        for e in proof.get("timeline", [])
                    )
                )
            )
            or not official
            or not authorized(db, j, url)
            or url in invalid
            and not any(e["url"] == url for e in applications)
        ):
            url = None
        source = dict(
            job_id=j.id,
            source=j.source_url,
            posting=j.posting_url,
            application=j.application_url,
            provenance=d.get("field_sources", {}),
            official=official,
            status=j.verification_status,
            observation_status=j.status,
            effective_status=status,
            verification=proof,
            confidence=v.score if v else None,
            verification_id=v.id if v else None,
        )
        sources.append(source)
        data = dict(
            description=j.description,
            location=j.location
            if missing(j.normalized_location)
            else j.normalized_location,
            application_url=url,
            **{k: d.get(k) for k in FIELDS},
        )
        rows.append((j, source, data, v))
    trusted = [r for r in rows if r[1]["official"]]
    states = {s["effective_status"] for _, s, _, _ in trusted}
    conflict = (
        CONFLICT in states
        or (states & CLOSED and states & (ACTIVE | {REOPENED}))
        or (REOPENED in states and states & ACTIVE)
    )
    priority = [
        "explicitly closed",
        "expired",
        "inferred closed",
        REOPENED,
        APPLICATION,
        "verified listed",
        "potentially stale",
        "temporarily inaccessible",
    ]
    status = (
        CONFLICT
        if conflict
        else next(
            (k for k in priority if k in states),
            next(s["effective_status"] for j, s, _, _ in rows if j.id == primary.id),
        )
    )
    if not trusted and status in ACTIVE:
        status = "unverified"
    choice = next((r for r in trusted if r[1]["effective_status"] == status), None)
    base = next(r for r in rows if r[0].id == primary.id)
    values = {}
    provenance = {}
    for field in base[2]:

        def rank(row):
            j, s, _, v = row
            info = s["provenance"].get(field, {})
            return (
                field == "application_url" and s["effective_status"] == APPLICATION,
                j.id == primary.id,
                info.get("rank", []),
                v.listed_at if v and v.listed_at else datetime.min,
                -j.id,
            )

        options = [
            r
            for r in rows
            if (r[1]["official"] or r is base) and not missing(r[2][field])
        ]
        if field == "application_url":
            options = [
                r
                for r in options
                if r[1]["effective_status"]
                not in CLOSED | {CONFLICT, REOPENED, "rejected"}
                and status not in CLOSED | {CONFLICT, REOPENED}
            ]
        if not options:
            values[field] = None
            continue
        j, s, data, _ = max(options, key=rank)
        values[field] = data[field]
        provenance[field] = dict(
            job_id=j.id, source=s["source"], extraction=s["provenance"].get(field)
        )
    if (
        values["minimum"] is not None
        and values["maximum"] is not None
        and values["minimum"] > values["maximum"]
    ):
        for field in ("minimum", "maximum"):
            if provenance[field]["job_id"] != primary.id:
                values[field] = None
                del provenance[field]
    selected = choice or base
    proof = dict(selected[1]["verification"])
    if status != selected[1]["status"] or conflict:
        proof = dict(
            decision=status, reason="Member evidence conflicts or requires revalidation"
        )
    proof["member_states"] = {s["job_id"]: s["effective_status"] for s in sources}
    checks = [v for _, _, _, v in trusted if v]
    return dict(
        **values,
        field_provenance=provenance,
        sources=sources,
        status=status,
        verification=proof,
        confidence=selected[1]["confidence"]
        if not conflict and status == selected[1]["status"]
        else None,
        first_seen=min(j.created_at for j in group),
        last_seen=max((j.last_seen for j in group if j.last_seen), default=None),
        last_verified=max(
            (j.verified_at for j, _, _, _ in trusted if j.verified_at), default=None
        ),
        last_listed=max((v.listed_at for v in checks if v.listed_at), default=None),
        due=min((v.due for v in checks if v.due), default=None),
        missing=[k for k, v in values.items() if missing(v)],
    )
