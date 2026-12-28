"""Pairwise evidence with complete-link consolidation and no record deletion."""

import json
import re
from datetime import datetime
from itertools import combinations
from urllib.parse import urlsplit

from sqlalchemy import delete, select

from jobegal.models import Job, Membership, Pair
from jobegal.vacancies.ats import tenant

from .identity import OFFICIAL, authority, clean, scope


def norm(x):
    return " ".join(re.findall(r"[\w+#]+", str(x if x is not None else "").casefold()))


def tokens(j):
    text = (
        (j.description or "")
        + " "
        + (json.loads(j.details or "{}").get("responsibilities") or "")
    )
    text = re.sub(
        r"(?i)(?:equal opportunity|we do not discriminate|privacy policy|about our company)[^.\n]*",
        "",
        text,
    )
    return set(norm(text).split())


def fields(j):
    d = json.loads(j.details or "{}")
    loc = (
        j.location
        if re.search("[,;/|]", j.location)
        else j.normalized_location or j.location
    )
    return dict(
        location=sorted(norm(s) for s in re.split("[,;/|]", loc))
        if loc and loc != "Unknown"
        else [],
        **{
            k: norm(d.get(k))
            for k in (
                "department",
                "employment",
                "arrangement",
                "seniority",
                "minimum",
                "maximum",
            )
        },
    )


def compare(db, a, b, policy):
    if a.company_id != b.company_id:
        return "distinct", ["different employers"]
    x, y = fields(a), fields(b)
    conflicts = [k for k in x if x[k] and y[k] and x[k] != y[k]]
    titles = [norm(j.title) for j in (a, b)]
    levels = re.compile(
        r"\b(?:senior|junior|lead|intern|principal|sr|jr|manager|staff|ii|iii)\b"
    )
    if levels.findall(titles[0]) != levels.findall(titles[1]):
        conflicts.append("title level")
    ta, tb = (tenant(scope(db, j)[2] or "") for j in (a, b))
    same_scope = a.platform == b.platform and ta == tb and (not a.platform or ta)
    if a.requisition and b.requisition and a.requisition != b.requisition:
        conflicts.append("requisition")
    if (
        same_scope
        and a.external_id
        and b.external_id
        and a.external_id != b.external_id
    ):
        conflicts.append("external ID")
    if conflicts:
        return "distinct", conflicts
    exact = []
    if same_scope and a.external_id and a.external_id == b.external_id:
        exact.append("scoped external ID")
    if (
        a.requisition
        and a.requisition == b.requisition
        and (same_scope or not a.platform or not b.platform)
    ):
        exact.append("requisition")
    for key in ("posting_url", "application_url"):
        url = clean(getattr(a, key))
        if (
            url
            and url == clean(getattr(b, key))
            and re.search(
                r"/[^/?]+/[^/?]+|[?&](?:id|jobId)=",
                urlsplit(url).path + "?" + urlsplit(url).query,
                re.I,
            )
        ):
            exact.append(key)
    left, right = tokens(a), tokens(b)
    sim = (
        len(left & right) / len(left | right) if min(len(left), len(right)) >= 6 else 0
    )
    shared = [k for k in x if x[k] and x[k] == y[k]]
    reasons = exact + shared + [f"token Jaccard {sim:.3f}"]
    if titles[0] != titles[1]:
        return (
            "possible" if exact or sim >= policy.probable else "insufficient"
        ), reasons
    strong = any(k in exact for k in ("scoped external ID", "requisition")) or (
        len(exact) >= 2
        and a.application_url != a.posting_url
        and sim >= policy.probable
    )
    if (
        strong
        and all(authority(db, j, policy) in OFFICIAL for j in (a, b))
        and not (a.platform and b.platform and not same_scope)
    ):
        return "confirmed", reasons
    if exact or (sim >= policy.probable and shared):
        return "probable", reasons
    return (
        "possible" if sim >= policy.possible or len(shared) >= 3 else "insufficient"
    ), reasons


def record_pairs(db, j, others, policy):
    for other in others:
        a, b = sorted((j, other), key=lambda x: x.id)
        level, reasons = compare(db, a, b, policy)
        pair = db.scalar(select(Pair).filter_by(left_id=a.id, right_id=b.id))
        if not pair and level in {"distinct", "insufficient"}:
            continue
        if not pair:
            pair = Pair(left_id=a.id, right_id=b.id)
            db.add(pair)
        pair.level = level
        pair.reasons = json.dumps(reasons)


def rebuild(db, policy):
    # Existing pairs may have acquired new contradictory IDs since review.
    for pair in db.scalars(select(Pair)):
        pair.level, why = compare(
            db, db.get(Job, pair.left_id), db.get(Job, pair.right_id), policy
        )
        pair.reasons = json.dumps(why)
    edges = {
        (p.left_id, p.right_id): p
        for p in db.scalars(select(Pair).order_by(Pair.left_id, Pair.right_id))
        if p.level not in {"distinct", "insufficient"}
        and (p.review == "confirm" or (not p.review and p.level == "confirmed"))
    }
    groups = {}
    for a, b in edges:
        group = groups.get(a, {a}) | groups.get(b, {b})
        if all(k in edges for k in combinations(sorted(group), 2)):
            for i in group:
                groups[i] = group
    db.execute(delete(Membership))

    def preference(j):
        src = authority(db, j, policy)
        d = json.loads(j.details or "{}")
        return (
            src in OFFICIAL,
            {"official employer": 3, "authorized ATS": 2, "secondary": 1}.get(src, 0),
            bool(j.requisition),
            j.verification_status == "verified application available",
            j.verified_at or j.last_seen or datetime.min,
            len(j.description or ""),
            {"high": 3, "medium": 2}.get(d.get("confidence"), 1),
            -j.id,
        )

    for group in {tuple(sorted(g)) for g in groups.values()}:
        best = max((db.get(Job, i) for i in group), key=preference)
        for i in group:
            db.add(
                Membership(
                    job_id=i,
                    canonical_id=best.id,
                    reason=json.dumps(
                        {
                            "pair_ids": [edges[k].id for k in combinations(group, 2)],
                            "authority": authority(db, best, policy),
                            "selection": "authority, requisition, application, freshness, detail, confidence, ID",
                        }
                    ),
                )
            )


def review(db, pair_id, action, policy):
    pair = db.get(Pair, pair_id)
    if not pair or action not in ("confirm", "reject", "reset"):
        raise ValueError
    pair.level, reasons = compare(
        db, db.get(Job, pair.left_id), db.get(Job, pair.right_id), policy
    )
    if pair.level in {"distinct", "insufficient"} and action == "confirm":
        raise ValueError("incompatible vacancies")
    pair.review = None if action == "reset" else action
    pair.reasons = json.dumps(reasons)
    rebuild(db, policy)
