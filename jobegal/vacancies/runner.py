"""One checkpoint per attempted source. Network accounting commits before I/O."""

import asyncio
import hashlib
import json
import time

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.discovery.providers import Blocked, Gateway, now
from jobegal.models import (
    ApiUsage,
    CareerPage,
    Company,
    Extraction,
    PublicRequest,
    ScanHistory,
    VacancyScan,
)
from jobegal.workflow import context

from . import browser
from .ats import ADAPTERS, Batch, detect, tenant
from .extract import generic, markdown, portal
from .normalize import normalize
from .ownership import affiliated, candidate, owned, portal_status, start
from .plan import add, plan
from .public import Denied, PublicGateway, pinned_client, resolve, safe_url
from .store import persist


def checkpoint(db, scan, run, state, status):
    scan.status = status
    scan.checkpoint = json.dumps(state)
    if status in {"complete", "partial", "job limit", "HTTP limit", "call limit"}:
        scan.finished_at = now()
    run.visited = state["cursor"]
    run.extracted = len(state["jobs"])
    run.skipped = state["skipped"]
    run.complete = status == "complete"
    db.commit()


def imported(state, task):
    for url in (
        task["url"],
        task.get("board") if task["kind"] in {"board", "page"} else None,
    ):
        record = state["imports"].get(
            json.dumps([task["id"], url, task.get("offset", 0)])
        )
        if record:
            data = record["content"]
            if isinstance(data, (list, dict)):
                return "application/json", json.dumps(data).encode()
            return record["media"], data.encode()
    raise Denied("no offline response")


def sources_only(rows):
    return [
        dict(url=r["url"], failure=r.get("failure"), links=r.get("links", [])[:100])
        for r in rows
    ]


async def read(task, company, state, public, gateway):
    url = task["url"]
    kind = task["kind"]
    if kind in {"search", "map"}:
        if kind == "map":
            await public.permitted(url)
        target = (
            f'site:{company.domain} careers jobs "{company.name}"'
            if kind == "search"
            else url
        )
        rows = await gateway.get(
            kind, target, cache_scope="vacancies", minimize=sources_only
        )
        batch = Batch(method=kind)
        for row in rows:
            if row.get("failure"):
                batch.issues.append(row["failure"])
            else:
                batch.portals.extend(
                    link
                    for link in ([row["url"]] if kind == "search" else row["links"])
                    if portal(link)
                )
        return batch, None, url
    if state["offline"]:
        media, data = imported(state, task)
    else:
        body = task.get("body")
        if task.get("adapter") == "workday" and body:
            locations = gateway.settings.vacancy_workday_locations.get(tenant(url))
            if locations:
                body = dict(body, appliedFacets={"locations": locations})
        url, media, data = await public.get(url, body)
    if detect(url) and tenant(url) != tenant(task["url"]):
        raise Denied("different tenant after redirect")
    if not data.strip():
        raise Denied("empty response")
    digest = hashlib.sha256(data).hexdigest()
    if task.get("adapter"):
        if media != "application/json":
            raise ValueError
        payload = json.loads(data)
        batch = ADAPTERS[task["adapter"]].parse(
            url,
            payload,
            task["board"],
            kind == "detail",
            task.get("offset", 0),
        )
        batch.method = task["adapter"]
        if isinstance(payload, dict):
            meta = payload.get("meta") or {}
            if (
                payload.get("error")
                or payload.get("errors")
                or payload.get("partial")
                or payload.get("success") is False
            ):
                batch.issues.append("partial ATS response")
            if any(
                source.get(k)
                for source in (payload, meta)
                for k in (
                    "next",
                    "nextPage",
                    "nextCursor",
                    "hasMore",
                    "nextPageUrl",
                    "next_page",
                    "has_more",
                )
            ) and not any(t["kind"] == "page" for t in batch.follow):
                batch.issues.append("unhandled ATS continuation")
            if batch.total is None and kind != "detail":
                batch.total = meta.get(
                    "total", payload.get("total", payload.get("totalCount"))
                )

    else:
        batch = await asyncio.to_thread(generic, url, data, media)
        if (
            not state["offline"]
            and media == "text/html"
            and not (batch.jobs or batch.portals or batch.follow)
            and kind != "sitemap"
        ):
            for op in ("fetch", "scrape"):
                if not getattr(
                    gateway.settings,
                    "tinyfetch_enabled" if op == "fetch" else "firecrawl_enabled",
                ):
                    continue
                try:
                    rows = await gateway.get(op, url)
                except Blocked as exc:
                    if str(exc) in {
                        "disabled",
                        "missing credentials",
                        "free quota exhausted",
                        "unverified or stale free quota",
                    }:
                        batch.issues.append(str(exc))
                        continue
                    raise
                for row in rows:
                    if "failure" in row:
                        raise Denied("provider URL error")
                    parsed = markdown(url, row["text"], row.get("links", []))
                    if parsed.jobs or parsed.portals:
                        parsed.method = op
                        return (
                            parsed,
                            hashlib.sha256(row["text"].encode()).hexdigest(),
                            url,
                        )
                break
            if gateway.settings.vacancy_browser:
                html = await browser.render(data.decode("utf-8", "replace"))
                batch = generic(url, html)
                batch.method = "browser"
                batch.issues.append("bounded inline rendering")
    if detect(url) and not task.get("adapter"):
        batch.issues.append("generic ATS coverage only")
    return batch, digest, url


def schedule(db, state, company, task, batch, url):
    board = task.get("board", url)
    for raw in dict.fromkeys(batch.portals):
        try:
            link = safe_url(raw, url)
        except ValueError:
            batch.issues.append("invalid navigation")
            continue
        if link == url or task["kind"] == "detail":
            continue
        if state["ats"] and detect(link) != state["ats"]:
            continue
        page = candidate(db, company, link, url, linked=task["kind"] != "search")
        if not page.ownership or page.verification_status == "rejected":
            batch.issues.append("unconfirmed portal ownership")
            continue
        if detect(url) and not affiliated(company, link, board):
            continue
        if any(
            t["id"] == company.id and t["url"] == link and t["kind"] == "seed"
            for t in state["tasks"]
        ):
            continue
        add(
            state,
            dict(id=company.id, **start(page, db.info["settings"], state["offline"])),
        )
    for nxt in batch.follow:
        link = safe_url(nxt["url"], url)
        if not affiliated(company, link, board):
            batch.issues.append("unrelated continuation")
            continue
        child = dict(nxt, id=company.id, board=board, adapter=task.get("adapter"))
        child["url"] = link
        # A supplied document may already be queued as an independent seed.
        if child["kind"] == "detail":
            for pending in state["tasks"][state["cursor"] + 1 :]:
                if (
                    pending["kind"] == "seed"
                    and pending["id"] == company.id
                    and pending["url"] == link
                ):
                    pending.update(child)
                    break
        if not add(state, child) and child["kind"] == "page":
            batch.issues.append("pagination loop or cap")


def process(db, company, page, task, batch, url, record, state, deadline):
    board = task.get("board", url)
    platform = detect(board)
    key = json.dumps([company.id, board])
    record.method = batch.method
    record.reported = batch.total
    if batch.total is not None:
        if type(batch.total) is not int or batch.total < 0:
            raise ValueError
        state["totals"][key] = max(batch.total, state["totals"].get(key, 0))
    fingerprint = [key, record.digest]
    if task["kind"] == "page" and fingerprint in state["digests"]:
        batch.issues.append("repeated page")
        batch.jobs = []
        batch.follow = []
    if record.digest:
        state["digests"].append(fingerprint)
    if not batch.jobs and not batch.follow and not batch.portals:
        batch.issues.append("no usable listings or navigation")
    record.skipped = batch.skipped
    schedule(db, state, company, task, batch, url)
    for raw in batch.jobs:
        if time.monotonic() >= deadline:
            raise TimeoutError
        try:
            if task.get("listing_url"):
                raw = dict(raw, url=task["listing_url"])
            values = normalize(
                raw, url, platform, batch.method, task.get("listing_url")
            )
            if (
                len(batch.jobs) > 1
                and not (
                    values["external_id"]
                    or values["requisition"]
                    or values["application_url"]
                )
                and values["posting_url"] == url
            ):
                raise ValueError("ambiguous posting")
            if not affiliated(company, values["posting_url"], board):
                raise ValueError
            if values["application_url"] and not affiliated(
                company, values["application_url"], board
            ):
                values["application_url"] = None
                batch.issues.append("unconfirmed application host")
            if (
                task["kind"] == "detail"
                and task.get("parent_id")
                and len(batch.jobs) == 1
                and (
                    not values["external_id"]
                    or json.loads(task["parent_id"])[1] == "url"
                )
            ):
                values["identity"] = task["parent_id"]
            job_id = persist(
                db, company, page, record, values, raw, detail=task["kind"] == "detail"
            )
            record.extracted += 1
            seen = state["listed"].setdefault(key, [])
            if job_id not in seen:
                seen.append(job_id)
            if job_id not in state["jobs"]:
                state["jobs"].append(job_id)
            for pending in state["tasks"][state["cursor"] + 1 :]:
                if (
                    pending["kind"] == "detail"
                    and pending["id"] == company.id
                    and pending.get("listing_url", pending["url"])
                    == values["posting_url"]
                ):
                    pending["parent_id"] = values["identity"]
            if len(state["jobs"]) >= state["limits"]["jobs"]:
                batch.issues.append("job limit")
                break
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            record.skipped += 1
            batch.issues.append("invalid or unrelated job")
    if page and record.extracted:
        portal_status(page, "verified")
    elif page and not record.extracted and not batch.follow and not batch.portals:
        if page.verification_status != "verified":
            portal_status(page, "candidate")
    return batch.issues


async def execute(db, state, scan, run, public, gateway, deadline):
    while state["cursor"] < len(state["tasks"]):
        context.checkpoint()
        await asyncio.sleep(0)
        if time.monotonic() >= deadline:
            raise TimeoutError
        task = state["tasks"][state["cursor"]].copy()
        company = db.get(Company, task["id"])
        page = None
        issues = []
        rec = Extraction(
            run_id=run.id,
            company_id=task["id"],
            step=state["cursor"],
            url=task["url"],
            method=task["kind"],
            skipped=0,
            extracted=0,
            issues="[]",
            complete=False,
        )
        try:
            board = task.get("board", task["url"])
            if task["kind"] == "seed" and portal(board):
                page = candidate(db, company, board, board)
                if not page.ownership or page.verification_status == "rejected":
                    raise Denied("unconfirmed ownership")
                task.update(start(page, gateway.settings, state["offline"]))
            elif task.get("board"):
                page = db.scalar(
                    select(CareerPage).filter_by(company_id=company.id, url=board)
                )
            if not owned(company, board) and not (
                page and page.ownership and affiliated(company, board, board)
            ):
                raise Denied("unconfirmed ownership")
            rec.url = task["url"]
            batch, rec.digest, url = await read(task, company, state, public, gateway)
            if state["offline"]:
                rec.origin = "import"
            elif batch.method in {"fetch", "scrape", "map", "search"}:
                rec.origin = "provider"
            else:
                rec.origin = "cache" if public.cached_at else "direct"
                rec.observed_at = public.cached_at or now()
            if not page and batch.jobs and owned(company, url):
                page = candidate(db, company, url, url)
            db.add(rec)
            db.flush()
            issues = process(db, company, page, task, batch, url, rec, state, deadline)
            if time.monotonic() >= deadline:
                raise TimeoutError
        except (Denied, Blocked) as exc:
            issues = [str(exc)]
            if (
                page
                and page.verification_status not in {"verified", "rejected"}
                and str(exc) != "unconfirmed ownership"
            ):
                portal_status(page, "inaccessible")
        except (asyncio.CancelledError, TimeoutError, context.RequestLimit):
            raise
        except Exception as exc:
            from sqlalchemy.exc import SQLAlchemyError

            if isinstance(exc, SQLAlchemyError):
                raise
            issues = ["extraction failed: " + type(exc).__name__]
        rec.portal_id = page.id if page else None
        rec.complete = (
            not issues
            and not batch.follow
            and (rec.reported is None or rec.extracted >= rec.reported)
        )
        rec.issues = json.dumps(issues)
        db.add(rec)
        state["issues"].extend(issues)
        state["skipped"] += rec.skipped
        state["cursor"] += 1
        checkpoint(db, scan, run, state, "running")
        for stop in ("job limit", "HTTP limit", "call limit"):
            if stop in issues:
                return stop
    for key, total in state["totals"].items():
        if len(state["listed"].get(key, [])) < total:
            state["issues"].append("reported count not reached")
    if not state["jobs"]:
        state["issues"].append("no confirmed coverage")
    return "partial" if state["issues"] else "complete"


async def run(
    settings,
    mode,
    *,
    companies=(),
    industry=None,
    location=None,
    ats=None,
    priority=None,
    records=(),
    offline=False,
    dry_run=False,
    run_id=None,
    max_companies=20,
    max_pages=100,
    max_jobs=200,
    max_api_calls=10,
    max_http=100,
    duration=120,
    transport=None,
    resolver=resolve,
):
    if (
        mode not in ("quick", "deep", "maximum", "resume")
        or min(max_companies, max_pages, max_jobs, duration) <= 0
        or min(max_api_calls, max_http) < 0
    ):
        raise ValueError
    deadline = time.monotonic() + duration
    engine = make_engine(settings)
    try:
        with (
            context.lock(str(settings.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
        ):
            db.info["settings"] = settings
            if mode == "resume":
                context.guard_resume(db, run_id)
                scan = db.scalar(
                    select(ScanHistory).filter_by(run_key=run_id, module="vacancies")
                )
                if not scan:
                    raise ValueError
                history = db.scalar(select(VacancyScan).filter_by(scan_id=scan.id))
                state = json.loads(scan.checkpoint)
            else:
                limits = dict(
                    companies=max_companies,
                    pages=max_pages,
                    jobs=max_jobs,
                    api=max_api_calls,
                    http=max_http,
                )
                state = plan(
                    db,
                    mode,
                    limits,
                    records,
                    offline,
                    companies,
                    industry,
                    location,
                    ats,
                    priority,
                )
                if dry_run:
                    return dict(plan=state["tasks"], limits=limits)
                scan = ScanHistory(module="vacancies", run_key=context.scan_key())
                db.add(scan)
                db.flush()
                history = VacancyScan(scan_id=scan.id, mode=mode)
                db.add(history)
                checkpoint(db, scan, history, state, "running")
            if not scan.finished_at:
                try:
                    async with (
                        httpx.AsyncClient(transport=transport, timeout=10) as client,
                        pinned_client(transport) as direct,
                    ):
                        gateway = Gateway(
                            db, settings, scan, client, state["limits"]["api"]
                        )
                        public = PublicGateway(
                            db,
                            history,
                            direct,
                            settings.vacancy_paths,
                            state["limits"]["http"],
                            resolver,
                        )
                        async with asyncio.timeout(max(0, deadline - time.monotonic())):
                            status = await execute(
                                db, state, scan, history, public, gateway, deadline
                            )
                except (TimeoutError, asyncio.CancelledError) as exc:
                    db.rollback()
                    state = json.loads(scan.checkpoint)
                    status = "paused" if isinstance(exc, TimeoutError) else "cancelled"
                checkpoint(db, scan, history, state, status)
            return dict(
                run_id=scan.run_key,
                status=scan.status,
                visited=history.visited,
                jobs=history.extracted,
                skipped=history.skipped,
                issues=state["issues"],
                http=db.scalar(
                    select(func.count())
                    .select_from(PublicRequest)
                    .filter_by(run_id=history.id)
                ),
                api=db.scalar(
                    select(func.count())
                    .select_from(ApiUsage)
                    .filter_by(scan_id=scan.id)
                ),
            )
    finally:
        engine.dispose()
