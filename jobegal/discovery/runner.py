import asyncio
import json
import time

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.models import (
    ApiUsage,
    Company,
    CompanySource,
    DirectoryProfile,
    ScanHistory,
)
from jobegal.workflow import context

from .providers import Blocked, Gateway, now, relevant
from .strategies import (
    QUERIES,
    brand_matches,
    canonical,
    host,
    leads,
    normal,
    plan,
    profile_name,
    similar,
)


def remember_profile(db, row, task, scan, aliases):
    name = profile_name(row, task["group"])
    if not name or not normal(name):
        return None
    identity = dict(
        source_url=canonical(row.get("requested_url") or row["url"]),
        normalized_name=normal(name),
    )
    profile = db.scalar(select(DirectoryProfile).filter_by(**identity))
    if profile is None:
        # A multi-company export may include namesakes under a single listing URL.
        if (
            row.get("website")
            and brand_matches(name, row["website"], aliases)
            and row.get("text")
        ):
            return None
        profile = DirectoryProfile(**identity, name=name, observations="[]")
        db.add(profile)
    history = json.loads(profile.observations)
    history.append(
        dict(
            run=scan.run_key,
            channel=task["group"],
            provider=task["op"],
            query=task.get("query"),
            checked=task.get("checked") or now().isoformat(),
            evidence=row.get("text", "")[:600],
            final_url=row["url"],
        )
    )
    profile.observations = json.dumps(history)
    return profile


def save_lead(db, lead, task, run_key, aliases):
    company = db.scalar(select(Company).filter_by(domain=lead["domain"]))
    if company is None:
        company = Company(
            **{
                field: lead[field]
                for field in ("domain", "name", "location", "industry", "source_url")
            }
        )
        db.add(company)
        db.flush()
    else:
        if normal(company.name) != normal(lead["name"]) and not all(
            brand_matches(n, lead["website"], aliases)
            for n in (company.name, lead["name"])
        ):
            raise ValueError("conflicting domain identity")
        company.location = company.location or lead["location"]
        company.industry = company.industry or lead["industry"]
    identity = dict(
        company_id=company.id, channel=task["group"], source_url=lead["source_url"]
    )
    source = db.scalar(select(CompanySource).filter_by(**identity))
    if not source:
        source = CompanySource(**identity)
        db.add(source)
    history = json.loads(source.observations or "[]")
    observation = dict(
        run=run_key,
        query=task.get("query"),
        provider=task["op"],
        checked=task.get("checked") or now().isoformat(),
        **lead,
    )
    history.append(observation)
    source.observations = json.dumps(history)
    # Independent first-party page plus external evidence naming the same domain.
    observations = db.scalars(select(CompanySource).filter_by(company_id=company.id))
    origins = set()
    for evidence in observations:
        for entry in json.loads(evidence.observations or "[]"):
            if normal(entry["name"]) == normal(company.name):
                origins.add(entry.get("basis"))
    if {
        "first-party",
        "directory",
    } <= origins and company.verification_status == "unverified":
        company.verification_status = "corroborated"
        company.verified_at = now()
    return [
        c.domain
        for c in db.scalars(select(Company).where(Company.id != company.id))
        if similar(company.name, c.name)
    ]


def initial(mode, records, sites, offline, companies, calls, queries=()):
    tasks = []
    for record in records:
        if record.get("group") not in QUERIES or not host(record.get("url")):
            raise ValueError("Invalid public source or strategy")
        keep = {"group", "url", "title", "text", "company", "website"}
        if not all(isinstance(record[k], str) for k in keep.intersection(record)):
            raise ValueError
        tasks.append(
            dict(
                op="import",
                group=record["group"],
                row={k: v for k, v in record.items() if k in keep},
            )
        )
    if not offline:
        tasks.extend(
            dict(op="search", group="search", query=q, page=0) for q in queries
        )
        for url in sites:
            if not host(url):
                raise ValueError("Invalid public site")
            for op in ["fetch", "map"]:
                tasks.append(dict(op=op, group="directory", url=url))
        tasks.extend(dict(op="search", **q) for q in plan(mode))
    return dict(
        mode=mode,
        tasks=tasks,
        index=0,
        domains=[],
        errors=[],
        candidates={},
        max_companies=companies,
        max_calls=calls,
    )


def checkpoint(db, scan, state, status):
    scan.status = status
    scan.checkpoint = json.dumps(state)
    if status in {"complete", "partial", "company limit", "call limit"}:
        scan.finished_at = now()
    db.commit()


def enqueue(state, task, url, op, name=None):
    if not any(t.get("url") == url and t["op"] == op for t in state["tasks"]):
        state["tasks"].insert(
            state["index"] + 1,
            dict(
                group=task["group"],
                query=task.get("query"),
                url=url,
                op=op,
                profile_name=name or task.get("profile_name"),
            ),
        )


async def execute(gateway, state, deadline):
    db = gateway.db
    scan = gateway.scan
    while state["index"] < len(state["tasks"]):
        context.checkpoint()
        if time.monotonic() >= deadline:
            return "paused"
        await asyncio.sleep(0)
        task = state["tasks"][state["index"]]
        op = task["op"]
        target = task.get("url") or task.get("query")
        try:
            if op == "import":
                rows = [task["row"]]
            else:
                rows = await gateway.get(op, target, task.get("page", 0))
                task["checked"] = gateway.checked
            for row in sorted(rows, key=lambda r: "failure" not in r):
                if (
                    op in ("fetch", "scrape")
                    and task.get("profile_name")
                    and not row.get("failure")
                ):
                    row = {**row, "company": task["profile_name"]}
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if "failure" in row:
                    state["errors"].append(
                        dict(
                            source=row["url"] or target,
                            provider=op,
                            reason=row["failure"],
                        )
                    )
                    continue
                profile = remember_profile(
                    db, row, task, scan, gateway.settings.verified_aliases
                )
                if (
                    op == "search"
                    and task["group"] != "employee"
                    and host(row["url"]) in gateway.settings.permitted_sites
                ):
                    enqueue(
                        state,
                        task,
                        row["url"],
                        "fetch",
                        profile.name if profile else None,
                    )
                for link in row.get("links", [])[:20]:
                    if (
                        relevant(link)
                        and host(link) == host(row["url"])
                        and op == "map"
                    ):
                        enqueue(state, task, link, "scrape")
                for lead in leads(
                    row, task["group"], gateway.settings.verified_aliases
                ):
                    lead["requested_url"] = row.get("requested_url", row["url"])
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    candidates = save_lead(
                        db, lead, task, scan.run_key, gateway.settings.verified_aliases
                    )
                    d = lead["domain"]
                    if profile and normal(lead["name"]) == profile.normalized_name:
                        company_id = db.scalar(select(Company.id).filter_by(domain=d))
                        if profile.company_id is None:
                            profile.company_id = company_id
                        elif profile.company_id != company_id:
                            state["errors"].append(
                                dict(
                                    source=profile.source_url,
                                    provider=op,
                                    reason="conflicting profile domains",
                                )
                            )
                    if candidates:
                        state["candidates"][d] = candidates
                    if d not in state["domains"]:
                        state["domains"].append(d)
                    if len(state["domains"]) >= state["max_companies"]:
                        state["index"] += 1
                        return "company limit"
        except (Blocked, ValueError, KeyError, AttributeError, TypeError) as exc:
            reason = str(exc) if isinstance(exc, Blocked) else "invalid evidence"
            state["errors"].append(
                dict(
                    source=target or task.get("row", {}).get("url"),
                    provider=op,
                    reason=reason,
                )
            )
            if reason == "call limit":
                return "call limit"
            if op == "fetch" and reason in {
                "disabled",
                "missing credentials",
                "unverified or stale free quota",
                "free quota exhausted",
                "ReadTimeout",
                "ConnectTimeout",
            }:
                enqueue(state, task, target, "scrape")
        state["index"] += 1
        checkpoint(db, scan, state, "running")
    return "partial" if state["errors"] else "complete"


async def run(
    settings,
    mode,
    *,
    records=(),
    queries=(),
    sites=(),
    offline=False,
    companies=50,
    calls=20,
    duration=120,
    run_id=None,
    transport=None,
):
    deadline = time.monotonic() + duration
    engine = make_engine(settings)
    try:
        with (
            context.lock(str(settings.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
        ):
            if mode == "quick" and not offline:
                recent = db.scalars(
                    select(CompanySource)
                    .order_by(CompanySource.updated_at.desc())
                    .limit(10)
                )
                sites = list(
                    dict.fromkeys(
                        [
                            *sites,
                            *(
                                s.source_url
                                for s in recent
                                if host(s.source_url) in settings.permitted_sites
                                and s.channel != "employee"
                            ),
                        ]
                    )
                )
            if mode == "resume":
                context.guard_resume(db, run_id)
                scan = db.scalar(
                    select(ScanHistory).filter_by(run_key=run_id, module="discovery")
                )
                if not scan:
                    raise ValueError("Unknown discovery run")
                state = json.loads(scan.checkpoint)
            else:
                state = initial(
                    mode, records, sites, offline, companies, calls, queries
                )
                if mode == "quick" and not offline:
                    pending = db.scalars(
                        select(DirectoryProfile)
                        .where(DirectoryProfile.company_id.is_(None))
                        .order_by(DirectoryProfile.updated_at.desc())
                        .limit(10)
                    )
                    for profile in pending:
                        if host(profile.source_url) not in settings.permitted_sites:
                            continue
                        origin = json.loads(profile.observations)[-1]
                        if not any(
                            t.get("url") == profile.source_url and t["op"] == "fetch"
                            for t in state["tasks"]
                        ):
                            state["tasks"].insert(
                                0,
                                dict(
                                    group=origin["channel"],
                                    query=origin.get("query"),
                                    url=profile.source_url,
                                    op="fetch",
                                    profile_name=profile.name,
                                ),
                            )
                ctx = context.active.get()
                if ctx:
                    state["tasks"] = [
                        t
                        for t in state["tasks"]
                        if t["group"] in ctx.profile.strategies
                    ]
                scan = ScanHistory(run_key=context.scan_key(), module="discovery")
                db.add(scan)
                checkpoint(db, scan, state, "running")
            if not scan.finished_at:
                checkpoint(db, scan, state, "running")
                try:
                    async with httpx.AsyncClient(
                        timeout=12, transport=transport
                    ) as client:
                        gateway = Gateway(
                            db, settings, scan, client, state["max_calls"]
                        )
                        async with asyncio.timeout(max(0, deadline - time.monotonic())):
                            status = await execute(gateway, state, deadline)
                except (TimeoutError, asyncio.CancelledError) as exc:
                    db.rollback()
                    state = json.loads(scan.checkpoint)
                    status = "paused" if isinstance(exc, TimeoutError) else "cancelled"
                checkpoint(db, scan, state, status)
            count = db.scalar(
                select(func.count()).select_from(ApiUsage).filter_by(scan_id=scan.id)
            )
            return dict(
                run_id=scan.run_key,
                status=scan.status,
                processed=state["index"],
                total=len(state["tasks"]),
                companies=len(state["domains"]),
                calls=count,
                errors=state["errors"],
                candidates=state["candidates"],
            )
    finally:
        engine.dispose()
