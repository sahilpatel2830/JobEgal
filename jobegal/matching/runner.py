"""Offline batch matching. Only identifiers and scan counters enter checkpoints."""

import json
import time
from itertools import batched

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.discovery.providers import now
from jobegal.models import (
    Assessment,
    Job,
    JobMatch,
    Membership,
    Profile,
    Requirements,
    Revision,
    ScanHistory,
)
from jobegal.verification.report import canonical_vacancies
from jobegal.workflow import context
from jobegal.workflow.scope import relevant

from .profiles import Candidate, Preferences, normalize
from .requirements import extract_requirements
from .score import match
from .skills import RELATED, TAX, VECTORS, dump, fingerprint

VERSION = fingerprint(
    ["matching-v3", TAX, [sorted(g) for g in RELATED], sorted(VECTORS)]
)


def selection(db, versions):
    q = select(Revision).join(Profile).where(~Profile.archived)
    if versions:
        q = q.where(Revision.id.in_(versions))
    else:
        q = q.where(
            Revision.id.in_(select(func.max(Revision.id)).group_by(Revision.profile_id))
        )
    rows = list(db.scalars(q.order_by(Revision.id)))
    if not rows or versions and len(set(versions)) != len(rows):
        raise ValueError("Select active versions")
    return rows


def job_ids(db, company=None, job=None, role=None, location=None, status=None):
    stmt = (
        select(Job.id)
        .outerjoin(Membership, Membership.job_id == Job.id)
        .where(Membership.canonical_id.is_(None) | (Membership.canonical_id == Job.id))
    )
    if job:
        stmt = stmt.where(
            Job.id
            == (db.scalar(select(Membership.canonical_id).filter_by(job_id=job)) or job)
        )
    if company:
        stmt = stmt.where(Job.company_id == company)
    stmt = context.employer_scope(stmt, Job.company_id)
    return list(db.scalars(stmt.order_by(Job.updated_at.desc(), Job.id)))


def signature(row):
    return fingerprint(
        [
            VERSION,
            {
                k: v
                for k, v in row.items()
                if k
                not in {"sources", "observations", "duplicates", "verification", "due"}
            },
        ]
    )


def batch(db, ids, versions):
    rows = list(canonical_vacancies(db, ids))
    keys = {r["id"]: signature(r) for r in rows}
    cache = {
        q.fingerprint: q
        for q in db.scalars(
            select(Requirements).where(Requirements.fingerprint.in_(keys.values()))
        )
    }
    results = {
        (a.requirement_id, a.revision_id): m
        for a, m in db.execute(
            select(Assessment, JobMatch)
            .join(JobMatch)
            .where(
                Assessment.requirement_id.in_([q.id for q in cache.values()]),
                Assessment.revision_id.in_(versions),
                Assessment.config == VERSION,
            )
        )
    }
    for r in rows:
        key = keys[r["id"]]
        q = cache.get(key)
        yield r, key, q, {v: results.get((q.id, v)) if q else None for v in versions}


def eligible(r, filters):
    return all(
        not filters.get(k) or filters[k].casefold() in (r.get(field) or "").casefold()
        for k, field in [("role", "title"), ("location", "location")]
    ) and (not filters.get("status") or filters["status"] == r["status"])


def run(
    cfg,
    mode,
    *,
    versions=(),
    job=None,
    company=None,
    role=None,
    status=None,
    location=None,
    limit=None,
    duration=120,
    minimum_score=0,
    dry_run=False,
    run_id=None,
):
    if (
        duration <= 0
        or (limit is not None and limit <= 0)
        or mode not in {"quick", "deep", "maximum", "resume"}
        or bool(run_id) != (mode == "resume")
        or not 0 <= minimum_score <= 100
    ):
        raise ValueError
    engine = make_engine(cfg)
    deadline = time.monotonic() + duration
    try:
        with (
            context.lock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
        ):
            if run_id:
                context.guard_resume(db, run_id)
                scan = db.scalar(
                    select(ScanHistory).filter_by(module="matching", run_key=run_id)
                )
                if not scan or scan.status == "redacted":
                    raise ValueError
                state = json.loads(scan.checkpoint)
                if state["config"] != VERSION:
                    raise ValueError
                selected = selection(db, state["versions"])
            else:
                selected = selection(db, versions)
                ids = job_ids(db, company, job)
                state = dict(
                    config=VERSION,
                    included=[],
                    mode=mode,
                    ids=ids,
                    versions=[v.id for v in selected],
                    filters=dict(role=role, location=location, status=status),
                    limit=limit if limit else (100 if mode == "quick" else len(ids)),
                    minimum=minimum_score,
                    cursor=0,
                    processed=0,
                    computed=0,
                    reused=0,
                    above=0,
                )
                scan = ScanHistory(
                    module="matching",
                    run_key=context.scan_key(),
                    status="running",
                    checkpoint=dump(state),
                )
                if not dry_run:
                    db.add(scan)
                    db.commit()
            if dry_run:
                return dict(
                    planned=[
                        r["id"]
                        for group in batched(state["ids"][state["cursor"] :], 100)
                        for r, _, _, old in batch(db, group, state["versions"])
                        if eligible(r, state["filters"])
                        and (state["mode"] != "quick" or not all(old.values()))
                    ][: state["limit"]],
                    versions=state["versions"],
                )
            profiles = {
                v.id: (
                    json.loads(v.content),
                    Preferences.model_validate_json(v.preferences),
                )
                for v in selected
            }
            for content, _ in profiles.values():
                if content.get("taxonomy") != fingerprint(TAX):
                    content["evidence"] = normalize(
                        Candidate.model_validate(content["fields"])
                    )["evidence"]
            if not scan.finished_at:
                try:
                    while (
                        state["cursor"] < len(state["ids"])
                        and state["processed"] < state["limit"]
                    ):
                        context.checkpoint()
                        if time.monotonic() >= deadline:
                            raise TimeoutError
                        group = state["ids"][state["cursor"] : state["cursor"] + 100]
                        for row, key, q, old in batch(db, group, profiles):
                            state["cursor"] += 1
                            ctx = context.active.get()
                            if ctx and not relevant(row, ctx.profile):
                                continue
                            if time.monotonic() >= deadline:
                                raise TimeoutError
                            if not eligible(row, state["filters"]):
                                continue
                            if ctx:
                                state.setdefault("included", []).append(row["id"])
                            if all(old.values()) and state["mode"] == "quick":
                                state["reused"] += len(old)
                                continue
                            if not q:
                                q = Requirements(
                                    job_id=row["id"],
                                    fingerprint=key,
                                    content=dump(extract_requirements(row)),
                                )
                                db.add(q)
                                db.flush()
                            req = json.loads(q.content)
                            for vid, (candidate, prefs) in profiles.items():
                                result = old[vid]
                                if result:
                                    state["reused"] += 1
                                else:
                                    info = match(candidate, req, row, prefs)
                                    result = JobMatch(
                                        job_id=row["id"],
                                        cv_hash=fingerprint([vid, key]),
                                        score=info["score"],
                                        rationale=dump(info),
                                    )
                                    db.add(result)
                                    db.flush()
                                    db.add(
                                        Assessment(
                                            match_id=result.id,
                                            revision_id=vid,
                                            requirement_id=q.id,
                                            coverage=info["coverage"],
                                            scan_id=scan.id,
                                            config=VERSION,
                                        )
                                    )
                                    state["computed"] += 1
                                state["above"] += int(result.score >= state["minimum"])
                            state["processed"] += 1
                            if state["processed"] >= state["limit"]:
                                break
                        scan.checkpoint = dump(state)
                        db.commit()
                    scan.status = "complete"
                    scan.finished_at = now()
                except (TimeoutError, KeyboardInterrupt) as exc:
                    db.rollback()
                    state = json.loads(scan.checkpoint)
                    scan.status = (
                        "paused" if isinstance(exc, TimeoutError) else "cancelled"
                    )
                db.commit()
            return dict(
                run_id=scan.run_key,
                status=scan.status,
                **{k: state[k] for k in ("processed", "computed", "reused", "above")},
            )
    finally:
        engine.dispose()
