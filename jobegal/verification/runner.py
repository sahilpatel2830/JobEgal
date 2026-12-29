"""Manual runs using the existing SQLite lock, reservation ledgers and page gateway."""

import asyncio
import json

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.discovery.providers import Blocked, Gateway, now
from jobegal.models import (
    ApiUsage,
    CompanyIntelligence,
    Job,
    PublicRequest,
    ScanHistory,
    VacancyScan,
)
from jobegal.vacancies.public import PublicGateway, pinned_client, resolve
from jobegal.workflow import context
from jobegal.workflow.scope import relevant

from .duplicates import CandidateIndex, rebuild, record_pairs
from .evidence import Document, collect, event
from .identity import OFFICIAL, authority, scope
from .lifecycle import due, evaluate


def plan(db, mode, records, limit, job, company, location, ats, status, due_only):
    q = select(Job).outerjoin(
        CompanyIntelligence, CompanyIntelligence.company_id == Job.company_id
    )
    if records:
        q = q.where(Job.id.in_({d.job_id for d in records}))
    for attr, value in (
        (Job.id, job),
        (Job.company_id, company),
        (Job.platform, ats),
        (Job.verification_status, status),
    ):
        if value is not None:
            q = q.where(attr == value)
    q = context.employer_scope(q, Job.company_id)
    if location:
        q = q.where(
            Job.location.icontains(location, autoescape=True)
            | Job.normalized_location.icontains(location, autoescape=True)
        )
    if mode == "quick":
        q = q.order_by(
            Job.verification_status.in_(
                [
                    "unverified",
                    "discovered",
                    "pending verification",
                    "reopened candidate",
                ]
            ).desc(),
            CompanyIntelligence.score.desc(),
            Job.created_at.desc(),
        )
    ids = []
    for j in db.scalars(q.order_by(Job.id)):
        ctx = context.active.get()
        if ctx and mode != "deduplicate":
            context.checkpoint()
            row = dict(
                title=j.title,
                location=j.location,
                arrangement=json.loads(j.details or "{}").get("arrangement"),
            )
            if not relevant(row, ctx.profile):
                continue
        if (due_only or (mode == "quick" and not job and not records)) and not due(
            db, j
        ):
            continue
        ids.append(j.id)
        if len(ids) >= limit:
            break
    if job and ids and mode == "deduplicate":
        ids.extend(
            db.scalars(
                select(Job.id)
                .where(Job.id != job, Job.company_id == db.get(Job, job).company_id)
                .order_by(Job.id)
                .limit(limit - 1)
            )
        )
    return ids


async def supplement(db, j, facts, gateway):
    """Provider hints are audit material only. Never bypass a denied direct read."""
    cfg = gateway.settings
    if authority(db, j, cfg.verification) not in OFFICIAL:
        return
    c, _, _ = scope(db, j)
    for f in list(facts):
        if (
            f["kind"] != "generic"
            or f["origin"] != "direct"
            or f["url"] != j.posting_url
            or "?" in f["url"]
        ):
            continue
        for op, enabled in [
            ("fetch", cfg.tinyfetch_enabled),
            ("scrape", cfg.firecrawl_enabled),
            ("search", cfg.tinysearch_enabled),
        ]:
            if not enabled:
                continue
            target = f["url"] if op != "search" else f'site:{c.domain} "{j.title}"'
            try:
                rows = await gateway.get(op, target, cache_scope="verification")
                facts.append(
                    dict(
                        kind="secondary hint",
                        url=f["url"],
                        origin="provider",
                        at=gateway.checked,
                        operation=op,
                        results=len(rows),
                    )
                )
                break
            except Blocked as exc:
                facts.append(
                    event(
                        "provider blocked", f["url"], now(), "provider", error=str(exc)
                    )
                )


async def execute(db, cfg, scan, ledger, state, transport, resolver):
    ids = state["ids"]
    mode = state["mode"]
    blocks = (
        CandidateIndex(db, ids, cfg.verification)
        if mode in {"deduplicate", "maximum"}
        and not (context.active.get() and mode == "maximum")
        else None
    )
    if blocks:
        for key in ids[: ledger.visited]:
            blocks.insert(blocks.jobs[key], lookup=False)
    async with (
        pinned_client(transport) as direct,
        httpx.AsyncClient(transport=transport, timeout=10) as client,
    ):
        public = (
            None
            if state["offline"]
            else PublicGateway(
                db, ledger, direct, cfg.vacancy_paths, state["http"], resolver
            )
        )
        gateway = Gateway(db, cfg, scan, client, state["api"])
        for index in range(ledger.visited, len(ids)):
            context.checkpoint()
            await asyncio.sleep(0)
            j = db.get(Job, ids[index])
            if mode != "deduplicate":
                docs = [
                    Document.model_validate(d)
                    for d in state["records"]
                    if d["job_id"] == j.id
                ]
                facts = await collect(db, j, docs, public, mode)
                if public and mode == "maximum" and state["api"]:
                    await supplement(db, j, facts, gateway)
                evaluate(db, j, facts, cfg.verification, scan.id)
                state["issues"].extend(
                    dict(job=j.id, reason=f.get("error", f["kind"]))
                    for f in facts
                    if f["kind"]
                    in {"inaccessible", "provider blocked", "rejected link", "soft 404"}
                )
            if blocks:
                others = blocks.insert(j)
                state["comparisons"] = state.get("comparisons", 0) + len(others)
                for start in range(0, len(others), 25):
                    await asyncio.sleep(0)
                    record_pairs(db, j, others[start : start + 25], cfg.verification)
            ledger.visited = index + 1
            if (
                mode != "deduplicate"
                or ledger.visited % 100 == 0
                or ledger.visited == len(ids)
            ):
                scan.checkpoint = json.dumps(state)
                db.commit()
    if ids:
        await asyncio.sleep(0)
        rebuild(db, cfg.verification, ids)
    scan.status = "partial" if state["issues"] else "complete"
    scan.finished_at = now()
    ledger.complete = not state["issues"]
    db.commit()


async def run(
    cfg,
    mode,
    *,
    records=(),
    offline=False,
    job=None,
    company=None,
    location=None,
    ats=None,
    status=None,
    due_only=False,
    max_jobs=100,
    max_http=0,
    max_api_calls=0,
    duration=120,
    run_id=None,
    dry_run=False,
    transport=None,
    resolver=resolve,
):
    if (
        mode not in {"quick", "deep", "maximum", "deduplicate", "resume"}
        or min(max_jobs, duration) <= 0
        or min(max_http, max_api_calls) < 0
        or (mode == "resume") != bool(run_id)
    ):
        raise ValueError
    if mode == "deduplicate" and records:
        raise ValueError
    engine = make_engine(cfg)
    try:
        with (
            context.lock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
        ):
            if run_id:
                context.guard_resume(db, run_id)
                scan = db.scalar(
                    select(ScanHistory).filter_by(module="verification", run_key=run_id)
                )
                if not scan or offline or records:
                    raise ValueError
                state = json.loads(scan.checkpoint)
                ledger = db.scalar(select(VacancyScan).filter_by(scan_id=scan.id))
            else:
                ids = plan(
                    db,
                    mode,
                    records,
                    max_jobs,
                    job,
                    company,
                    location,
                    ats,
                    status,
                    due_only,
                )
                if records and set(ids) != {d.job_id for d in records}:
                    raise ValueError
                for doc in records:
                    doc.check_target(db.get(Job, doc.job_id))
                state = dict(
                    ids=ids,
                    mode=mode,
                    records=[d.model_dump(mode="json") for d in records],
                    http=max_http,
                    api=max_api_calls,
                    issues=[],
                    offline=bool(
                        records or offline or not max_http or mode == "deduplicate"
                    ),
                )
                if dry_run:
                    return dict(ids=ids, offline=state["offline"])
                scan = ScanHistory(
                    module="verification",
                    run_key=context.scan_key(),
                    checkpoint=json.dumps(state),
                    status="running",
                )
                db.add(scan)
                db.flush()
                ledger = VacancyScan(
                    scan_id=scan.id,
                    mode=mode,
                    visited=0,
                    extracted=0,
                    skipped=0,
                    complete=False,
                )
                db.add(ledger)
                db.commit()
            if not scan.finished_at and not dry_run:
                try:
                    async with asyncio.timeout(duration):
                        await execute(db, cfg, scan, ledger, state, transport, resolver)
                except (TimeoutError, asyncio.CancelledError) as exc:
                    db.rollback()
                    scan.status = (
                        "paused" if isinstance(exc, TimeoutError) else "cancelled"
                    )
                    db.commit()
            return dict(
                run_id=scan.run_key,
                status=scan.status,
                visited=ledger.visited,
                comparisons=json.loads(scan.checkpoint).get("comparisons", 0),
                total=len(state["ids"]),
                issues=json.loads(scan.checkpoint)["issues"],
                http=db.scalar(
                    select(func.count())
                    .select_from(PublicRequest)
                    .filter_by(run_id=ledger.id)
                ),
                api=db.scalar(
                    select(func.count())
                    .select_from(ApiUsage)
                    .filter_by(scan_id=scan.id)
                ),
            )
    finally:
        engine.dispose()
