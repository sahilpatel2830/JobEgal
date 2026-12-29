"""Read-only projections with explicit export column allowlists."""

import csv
import io
import json
import re
from collections import defaultdict

from sqlalchemy import select

from jobegal.discovery.providers import Blocked, allowance, now, service
from jobegal.discovery.strategies import host
from jobegal.matching.report import gaps, recommend
from jobegal.models import (
    ApiUsage,
    CareerPage,
    Company,
    CompanyIntelligence,
    CompanySource,
    Job,
    PublicRequest,
    ScanHistory,
    Tracking,
)
from jobegal.verification.lifecycle import ACTIVE
from jobegal.verification.report import canonical_vacancies

from .engine import MODULE, history
from .scope import eligible, relevant, run_scope

KINDS = ("employers", "verified", "recommendations", "gaps", "coverage", "usage")
STATES = (
    "New",
    "Saved",
    "Interested",
    "Not interested",
    "Applied manually",
    "Interview scheduled",
    "Rejected",
    "Archived",
)
# Registry entries describe evidence channels. Search results do not imply scrape consent.
REGISTRY = [
    ("Clutch", "IT", "clutch.co"),
    ("GoodFirms", "IT", "goodfirms.co"),
    ("The Manifest", "IT", "themanifest.com"),
    ("GESIA", "IT", "gesia.org"),
    ("IFSCA / GIFT City", "directory", "ifsca.gov.in"),
    ("Startup India", "directory", "startupindia.gov.in"),
    ("GIDC", "directory", "gidc.gujarat.gov.in"),
    ("GCCI", "directory", "gujaratchamber.org"),
    ("Business parks / associations", "directory", None),
    ("Industry directories", "enterprise", None),
    ("GCC announcements", "GCC", None),
    ("Public organizational profiles", "employee", None),
    ("Engineering blogs / technology partners", "technology", None),
    ("Expansion announcements", "expansion", None),
    ("Official careers / authorized ATS", "search", None),
]


def registry(db, cfg):
    evidence = list(db.scalars(select(CompanySource)))
    for name, channel, domain in REGISTRY:
        observed = max(
            (
                s.updated_at
                for s in evidence
                if (host(s.source_url) == domain if domain else s.channel == channel)
            ),
            default=None,
        )
        yield dict(
            source=name,
            strategy=channel,
            geography="India"
            if domain and domain.endswith(".in")
            else "Profile regions",
            method="Import or TinySearch, follow-up by permission",
            permission="Explicit domain and path, robots for HTTP",
            allowed=bool(domain and domain in cfg.permitted_sites),
            last_observation=observed,
            coverage="Channel evidence only" if observed else "Unknown",
            limits="No completeness or ownership guarantee",
        )


def readiness(db, cfg):
    for op, feature in [
        ("search", "tinysearch"),
        ("fetch", "tinyfetch"),
        ("map", "firecrawl"),
        ("scrape", "firecrawl"),
    ]:
        provider = service(op)
        present = bool(getattr(cfg, provider + "_api_key"))
        last = db.scalar(
            select(ApiUsage)
            .filter_by(provider=provider, operation=op)
            .order_by(ApiUsage.id.desc())
        )
        state = "Disabled"
        remaining = None
        if getattr(cfg, feature + "_enabled"):
            if not present:
                state = "Not configured"
            elif last and last.outcome in ("HTTP 401", "HTTP 403"):
                state = "Authentication failed"
            elif last and (
                last.outcome == "uncertain"
                or last.retry_after
                and last.retry_after > now()
            ):
                state = "Temporarily unavailable"
            elif op != "search" and not cfg.permitted_sites:
                state = "Permission required"
            else:
                try:
                    _, remaining = allowance(cfg, db, provider, op, remaining=True)
                    state = "Verified free allowance available"
                except Blocked as exc:
                    state = (
                        "Quota exhausted"
                        if "exhausted" in str(exc)
                        else "Configured but unverified"
                    )
        yield dict(
            provider=feature,
            operation=op,
            credential_present=present,
            state=state,
            remaining_credits=remaining,
        )
    for name in ("brave_search", "gemini"):
        yield dict(
            provider=name,
            credential_present=bool(getattr(cfg, name + "_api_key")),
            state="Disabled · no adapter",
        )
    yield dict(
        provider="Public HTTPS / ATS",
        state="Configured but unverified"
        if cfg.vacancy_paths
        else "Permission required",
    )
    yield dict(
        provider="Restricted browser",
        state="Configured but unverified" if cfg.vacancy_browser else "Disabled",
    )


def track(db, job, state, notes):
    if state not in STATES or len(notes) > 4000 or not db.get(Job, job):
        raise ValueError
    entry = db.scalar(select(Tracking).filter_by(job_id=job))
    if not entry:
        entry = Tracking(job_id=job)
        db.add(entry)
    entry.state = state
    entry.notes = notes
    db.flush()


def employers(db):
    channels = defaultdict(set)
    pages = defaultdict(list)
    for s in db.scalars(select(CompanySource)):
        channels[s.company_id].add(s.channel)
    for page in db.scalars(select(CareerPage)):
        pages[page.company_id].append(page.verification_status)
    checked = {}
    for page in db.scalars(select(CareerPage).order_by(CareerPage.last_checked)):
        if page.last_checked:
            checked[page.company_id] = page.last_checked
    for c, i in db.execute(
        select(Company, CompanyIntelligence).outerjoin(CompanyIntelligence)
    ):
        yield dict(
            id=c.id,
            employer=c.name,
            website="https://" + c.domain,
            industry=c.industry,
            location=c.location,
            strategy=", ".join(sorted(channels[c.id])),
            status=c.verification_status,
            score=i.score if i else None,
            career_pages=", ".join(pages[c.id]) or "Not observed",
            updated=c.updated_at,
            last_checked=checked.get(c.id),
        )


def rankings(db, p, key=None):
    allowed = None
    if key:
        p, allowed = run_scope(db, key)
        if not allowed:
            return []
    scoped = set(db.scalars(select(Job.id).where(Job.company_id.in_(eligible(db, p)))))
    if allowed is not None:
        scoped.intersection_update(allowed)
    return recommend(db, p.versions, p.minimum, allowed=scoped, scope=p)


def report(db, kind, p, key=None):
    if key and kind not in ("recommendations", "gaps", "coverage"):
        raise ValueError("Global report")

    if kind == "employers":
        ids = set(eligible(db, p))
        return [r for r in employers(db) if r["id"] in ids]
    if kind == "usage":
        return [
            dict(
                provider=x.provider,
                operation=x.operation,
                scan=x.scan_id,
                outcome=x.outcome,
                reserved=x.credits_reserved,
                reported=x.credits_used,
                at=x.created_at,
            )
            for x in db.scalars(select(ApiUsage))
        ] + [
            dict(
                provider="public", operation=x.host, outcome=x.outcome, at=x.created_at
            )
            for x in db.scalars(select(PublicRequest))
        ]
    if kind == "coverage":
        rows = []
        for r in db.scalars(
            select(ScanHistory).filter_by(module=MODULE).order_by(ScanHistory.id.desc())
        ):
            if key and key != r.run_key:
                continue
            for s in history(db, r.run_key)["stages"]:
                rows.append(dict(parent=r.run_key, run_status=r.status, **s))
        return rows
    if kind == "verified":
        ids = set(eligible(db, p))
        domains = {c.id: c.domain for c in db.scalars(select(Company))}
        return [
            dict(source="https://" + domains[r["company_id"]])
            | {
                k: r[k]
                for k in (
                    "id",
                    "employer",
                    "title",
                    "location",
                    "status",
                    "last_verified",
                    "due",
                    "first_seen",
                )
            }
            for r in canonical_vacancies(db)
            if r["status"] in ACTIVE and r["company_id"] in ids and relevant(r, p)
        ]
    if kind not in ("recommendations", "gaps"):
        raise ValueError
    rows = rankings(db, p, key)
    if kind == "gaps":
        return gaps(rows)
    return [
        {
            k: r[k]
            for k in (
                "job",
                "first_seen",
                "employer",
                "title",
                "location",
                "status",
                "last_verified",
                "category",
                "score",
                "coverage",
                "rank",
                "application_url",
            )
        }
        for r in rows
    ]


def encode(rows, fmt):
    if fmt == "json":
        return json.dumps(rows, default=str, ensure_ascii=False)
    stream = io.StringIO()
    writer = csv.DictWriter(
        stream,
        fieldnames=list(dict.fromkeys(k for r in rows for k in r)),
        quoting=csv.QUOTE_ALL,
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str)
                and re.match(r"^[\s\x00-\x1f\ufeff]*[=+@-]|^[\t\r\n]", v)
                else v
                for k, v in row.items()
            }
        )
    return stream.getvalue()
