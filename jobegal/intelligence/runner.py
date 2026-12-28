"""Serial, manually triggered enrichment sharing discovery's lock and quota ledger."""

import asyncio
import json
import time

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.discovery.providers import Blocked, Gateway, now
from jobegal.discovery.strategies import canonical, host
from jobegal.models import (
    ApiUsage,
    Company,
    CompanyIntelligence,
    CompanySource,
    IntelligenceScan,
    ScanHistory,
)
from jobegal.workflow import context

from .classify import Document, belongs, careers, extract, individual_role, mentions
from .store import assess, observe

QUERIES = {
    "quick": [
        "hiring recruitment engineering team",
        "careers technology Ahmedabad Gandhinagar GIFT City Remote India",
    ],
    "deep": [
        "global capability centre shared services India",
        "engineering blog technology stack AWS Python",
        "office expansion investment funding",
    ],
    "maximum": [
        "GitHub organization technical documentation",
        "cloud customer case study developer conference technology partnership",
        "internal product development AI data engineering digital transformation",
        "new products acquisitions new client projects",
    ],
}


def checkpoint_document(doc, company):
    # Limit checkpoint content to the same public evidence used by classification.
    sentences = dict.fromkeys(text for _, text, _, _ in extract(doc, company))
    links = [url for url, _ in careers(doc, company)]
    return doc.model_dump(mode="json") | {
        "text": "\n".join(sentences),
        "links": links[:200],
    }


def minimized_rows(rows, company, op):
    """Store relevant organizational excerpts rather than full pages in API history."""
    kept = []
    for row in rows:
        if "failure" in row:
            kept.append(row)
            continue
        try:
            if individual_role(row["url"]):
                continue
            doc = Document(
                company_id=company.id,
                url=row["url"],
                published=row.get("published"),
                text=row["text"][:150000],
                links=[
                    url for url in row.get("links", [])[:200] if isinstance(url, str)
                ],
            )
            if not belongs(doc.url, company) and not mentions(doc.text, company):
                continue
            data = checkpoint_document(doc, company)
            if op == "map":
                data["links"] = [
                    url
                    for url in doc.links
                    if host(url) == host(doc.url) and not individual_role(url)
                ]
            kept.append(data)
        except (ValueError, TypeError, KeyError):
            kept.append({"url": row.get("url"), "failure": "Invalid evidence"})
    return kept


def build(
    db, mode, companies, industry, location, limit, documents, offline, permitted_sites
):
    query = select(Company)
    if companies:
        query = query.where(Company.id.in_(companies))
    if industry:
        query = query.where(Company.industry.icontains(industry, autoescape=True))
    if location:
        query = query.where(Company.location.icontains(location, autoescape=True))
    # Exact IDs on imports prevent accidental enrichment of unrelated employers.
    if documents:
        query = query.where(Company.id.in_({d.company_id for d in documents}))
    if context.active.get():
        query = query.outerjoin(CompanyIntelligence).order_by(
            CompanyIntelligence.updated_at.asc().nulls_first()
        )
    selected = db.scalars(query.order_by(Company.id).limit(limit)).all()
    if not selected and (companies or documents):
        raise ValueError("No matching employers")
    tasks = []
    for company in selected:
        tasks.append(dict(id=company.id, op="local"))
        for doc in documents:
            if doc.company_id == company.id:
                tasks.append(
                    dict(
                        id=company.id,
                        op="import",
                        doc=checkpoint_document(doc, company),
                    )
                )
    if not offline:
        for level, terms in QUERIES.items():
            for term in terms:
                for company in selected:
                    tasks.append(
                        dict(
                            id=company.id,
                            op="search",
                            target=f'"{company.name}" {term}',
                        )
                    )
            if level == mode:
                break
        if mode in {"deep", "maximum"}:
            for company in selected:
                if company.domain in permitted_sites:
                    tasks.append(
                        dict(
                            id=company.id,
                            op="fetch",
                            target=f"https://{company.domain}",
                        )
                    )
        if mode == "maximum":
            for company in selected:
                tasks.append(
                    dict(id=company.id, op="map", target=f"https://{company.domain}")
                )
    return tasks


def local_docs(db, company):
    for source in db.scalars(select(CompanySource).filter_by(company_id=company.id)):
        if source.channel == "employee":
            continue
        for entry in json.loads(source.observations or "[]"):
            if entry.get("evidence") and host(source.source_url):
                yield Document(
                    company_id=company.id, url=source.source_url, text=entry["evidence"]
                )


def queue(state, company, url, op):
    target = canonical(url)
    if not any(
        t["id"] == company.id and t["op"] == op and t.get("target") == target
        for t in state["tasks"]
    ):
        state["tasks"].insert(
            state["cursor"] + 1, dict(id=company.id, op=op, target=target)
        )


def checkpoint(db, scan, detail, state, status):
    detail.total = len(state["tasks"])
    detail.progress = state["cursor"]
    detail.errors = json.dumps(state["errors"])
    scan.status = status
    scan.checkpoint = json.dumps(state)
    if status in {"complete", "partial", "call limit"}:
        scan.finished_at = now()
    db.commit()


async def execute(gateway, detail, state, deadline):
    db = gateway.db
    settings = gateway.settings
    while state["cursor"] < len(state["tasks"]):
        context.checkpoint()
        await asyncio.sleep(0)
        if time.monotonic() >= deadline:
            raise TimeoutError
        task = state["tasks"][state["cursor"]]
        company = db.get(Company, task["id"])
        op = task["op"]
        target = task.get("target")
        today = now().date()

        def error(reason, source=target):
            state["errors"].append(
                dict(company=task["id"], operation=op, source=source, reason=reason)
            )

        try:
            if not company:
                raise ValueError
            if op == "local":
                docs = local_docs(db, company)
            elif op == "import":
                docs = [Document.model_validate(task["doc"])]
            else:
                rows = await gateway.get(
                    op,
                    target,
                    cache_scope=f"intelligence-v1-{company.id}",
                    minimize=lambda rows: minimized_rows(rows, company, op),
                )
                docs = []
                for row in rows:
                    if "failure" in row:
                        error(row["failure"], row["url"] or target)
                        continue
                    doc = Document.model_validate(row)
                    docs.append(doc)
                    if op == "search" and host(doc.url) in settings.permitted_sites:
                        queue(state, company, doc.url, "fetch")
                    if op == "map":
                        for url in doc.links:
                            if (
                                not individual_role(url)
                                and host(url) == host(target)
                                and any(
                                    k in url.lower()
                                    for k in (
                                        "career",
                                        "engineering",
                                        "research",
                                        "news",
                                        "technology",
                                        "about",
                                    )
                                )
                            ):
                                queue(state, company, url, "scrape")
            for doc in docs:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                try:
                    observe(
                        db,
                        company,
                        doc,
                        detail,
                        "discovery" if op == "local" else op,
                        settings.intelligence,
                        today,
                    )
                except ValueError:
                    error("invalid evidence or date", doc.url)
            assess(db, company, today, settings.intelligence)
        except Blocked as exc:
            error(str(exc))
            if str(exc) == "call limit":
                return "call limit"
            if op == "fetch" and str(exc) in {
                "disabled",
                "missing credentials",
                "unverified or stale free quota",
                "free quota exhausted",
            }:
                queue(state, company, target, "scrape")
        except (ValueError, KeyError, TypeError):
            error("invalid company or provider document")
        state["cursor"] += 1
        checkpoint(db, gateway.scan, detail, state, "running")
    return "partial" if state["errors"] else "complete"


async def run(
    settings,
    mode,
    *,
    companies=(),
    industry=None,
    location=None,
    limit=25,
    calls=20,
    duration=120,
    documents=(),
    offline=False,
    dry_run=False,
    run_id=None,
    transport=None,
):
    if limit <= 0 or calls < 0 or duration <= 0:
        raise ValueError("Invalid limits")
    if mode not in {*QUERIES, "resume"}:
        raise ValueError("Unknown mode")
    deadline = time.monotonic() + duration
    engine = make_engine(settings)
    try:
        with (
            context.lock(str(settings.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
        ):
            if mode == "resume":
                context.guard_resume(db, run_id)
                scan = db.scalar(
                    select(ScanHistory).filter_by(module="intelligence", run_key=run_id)
                )
                if not scan:
                    raise ValueError("Unknown run")
                detail = db.scalar(select(IntelligenceScan).filter_by(scan_id=scan.id))
                state = json.loads(scan.checkpoint)
            else:
                tasks = build(
                    db,
                    mode,
                    companies,
                    industry,
                    location,
                    limit,
                    documents,
                    offline or bool(documents),
                    settings.permitted_sites if settings.tinyfetch_enabled else (),
                )
                if dry_run:
                    return {
                        "plan": [
                            {k: v for k, v in t.items() if k != "doc"} for t in tasks
                        ],
                        "max_api_calls": calls,
                    }
                state = dict(tasks=tasks, cursor=0, calls=calls, errors=[])
                scan = ScanHistory(module="intelligence", run_key=context.scan_key())
                db.add(scan)
                db.flush()
                detail = IntelligenceScan(scan_id=scan.id, mode=mode)
                db.add(detail)
                checkpoint(db, scan, detail, state, "running")
            if not scan.finished_at:
                try:
                    async with httpx.AsyncClient(
                        timeout=12, transport=transport
                    ) as client:
                        gateway = Gateway(db, settings, scan, client, state["calls"])
                        async with asyncio.timeout(max(0, deadline - time.monotonic())):
                            status = await execute(gateway, detail, state, deadline)
                except (asyncio.CancelledError, TimeoutError) as exc:
                    db.rollback()
                    state = json.loads(scan.checkpoint)
                    status = "paused" if isinstance(exc, TimeoutError) else "cancelled"
                checkpoint(db, scan, detail, state, status)
            count = db.scalar(
                select(func.count()).select_from(ApiUsage).filter_by(scan_id=scan.id)
            )
            return dict(
                run_id=scan.run_key,
                status=scan.status,
                processed=detail.progress,
                total=detail.total,
                calls=count,
                errors=state["errors"],
            )
    finally:
        engine.dispose()
