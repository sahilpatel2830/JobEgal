import json

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from jobegal.models import CareerPage, Company, CompanyIntelligence, Extraction

from .ats import detect
from .public import LIMIT, safe_url


class Record(BaseModel):
    model_config = {"extra": "forbid"}
    company_id: int = Field(gt=0)
    url: str
    content: str | dict | list
    media: str = "text/html"
    offset: int = Field(default=0, ge=0)

    @field_validator("url")
    @classmethod
    def validate_url(cls, url):
        return safe_url(url)


def key(task):
    return json.dumps(
        [task["id"], task["url"], task.get("body"), task.get("offset", 0)],
        sort_keys=True,
    )


def add(state, task):
    if key(task) in state["keys"]:
        return False
    if len(state["tasks"]) >= state["limits"]["pages"]:
        state["issues"].append("page limit")
        return False
    state["keys"].append(key(task))
    state["tasks"].append(task)
    return True


def plan(
    db, mode, limits, records, offline, companies, industry, location, ats, priority
):
    last = (
        select(func.max(Extraction.id))
        .filter(Extraction.company_id == Company.id)
        .correlate(Company)
        .scalar_subquery()
    )
    stmt = select(Company).outerjoin(CompanyIntelligence)
    if companies:
        stmt = stmt.where(Company.id.in_(companies))
    if industry:
        stmt = stmt.where(Company.industry.icontains(industry, autoescape=True))
    if location:
        stmt = stmt.where(Company.location.icontains(location, autoescape=True))
    if priority:
        stmt = stmt.where(CompanyIntelligence.priority == priority)
    if records:
        stmt = stmt.where(Company.id.in_({r.company_id for r in records}))
    if ats and not records:
        stmt = stmt.where(
            Company.id.in_(
                select(CareerPage.company_id).where(
                    func.lower(CareerPage.ats).contains(ats.lower())
                )
            )
        )
    selected = db.scalars(
        stmt.order_by(
            last.asc().nulls_first(), CompanyIntelligence.score.desc(), Company.id
        ).limit(limits["companies"])
    ).all()
    if (records or companies) and not selected:
        raise ValueError("unknown employer")
    state = dict(
        mode=mode,
        limits=limits,
        offline=offline or bool(records),
        tasks=[],
        keys=[],
        cursor=0,
        issues=[],
        jobs=[],
        digests=[],
        totals={},
        listed={},
        imports={},
        ats=ats,
        skipped=0,
    )
    for c in selected:
        seeds = []
        for page in db.scalars(select(CareerPage).filter_by(company_id=c.id)):
            if page.verification_status == "rejected":
                continue
            try:
                seeds.append(safe_url(page.url))
            except ValueError:
                state["issues"].append("invalid Phase 3 candidate")
        for item in records:
            if item.company_id != c.id:
                continue
            if len(item.model_dump_json().encode()) > LIMIT:
                raise ValueError
            state["imports"][json.dumps([c.id, item.url, item.offset])] = (
                item.model_dump()
            )
            if not item.offset and not detect(item.url) and "?" not in item.url:
                add(state, dict(id=c.id, url=item.url, kind="seed"))
        for url in seeds:
            if not ats or detect(url) == ats:
                add(state, dict(id=c.id, url=url, kind="seed"))
        if not offline and not records:
            root = safe_url("https://" + c.domain)
            if mode != "quick" or not seeds:
                add(state, dict(id=c.id, url=root, kind="seed"))
            if mode != "quick":
                add(state, dict(id=c.id, url=root + "sitemap.xml", kind="sitemap"))
            if mode == "maximum":
                for kind in ("map", "search"):
                    add(state, dict(id=c.id, url=root, kind=kind, body=kind))
    return state
