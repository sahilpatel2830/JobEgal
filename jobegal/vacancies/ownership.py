from urllib.parse import urlsplit

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.intelligence.classify import belongs
from jobegal.models import CareerPage

from .ats import ADAPTERS, HOSTS, detect, tenant
from .public import safe_url


def owned(company, url):
    return company.verification_status in {"verified", "corroborated"} and belongs(
        url.split("?")[0], company
    )


def affiliated(company, url, board):
    if platform := detect(url):
        host = urlsplit(url).hostname
        if platform not in ADAPTERS or platform == "workday":
            if host != urlsplit(board).hostname:
                return False
        elif host not in HOSTS[platform]:
            return False
        return (
            detect(url) == detect(board)
            and bool(tenant(url))
            and tenant(url) == tenant(board)
        )
    return owned(company, url)


def candidate(db, company, url, source, linked=False):
    url = safe_url(url)
    platform = detect(url)
    saved = db.scalar(select(CareerPage).filter_by(company_id=company.id, url=url))
    if not saved:
        saved = CareerPage(
            company_id=company.id,
            url=url,
            source_url=source,
            verification_status="candidate",
        )
        db.add(saved)
    saved.ats = platform
    saved.tenant = tenant(url)
    if linked and owned(company, source):
        saved.source_url = source
        saved.ownership = "Employer navigation"
    if owned(company, url):
        saved.ownership = "Employer domain"
    elif not platform or not saved.tenant:
        saved.verification_status = "rejected"
        saved.ownership = None
    elif (
        not saved.ownership
        and owned(company, saved.source_url)
        and saved.source_url != url
        and saved.verification_status in {"verified", "unverified"}
    ):
        saved.ownership = "Phase 3 employer link"
    if saved.verification_status == "unverified":
        saved.verification_status = "candidate"
    db.flush()
    return saved


def start(page, settings, offline):
    url = page.url
    if (
        page.ats in ADAPTERS
        and page.tenant
        and (page.ats != "workday" or settings.vacancy_workday or offline)
    ):
        api, body = ADAPTERS[page.ats].listing(url, page.tenant)
        if api != url:
            return dict(
                url=safe_url(api), body=body, kind="board", board=url, adapter=page.ats
            )
    return dict(url=url, kind="board", board=url)


def portal_status(page, status):
    if page:
        page.last_checked = now()
        if status == "verified":
            page.verified_at = now()
        page.verification_status = status
