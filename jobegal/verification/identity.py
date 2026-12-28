"""Ownership must follow the employer link, never a name similarity."""

from urllib.parse import urlsplit

from sqlalchemy import select

from jobegal.models import CareerPage, Company
from jobegal.vacancies.ats import detect, tenant
from jobegal.vacancies.ownership import affiliated, owned
from jobegal.vacancies.public import safe_url


def clean(url):
    try:
        return safe_url(url)
    except ValueError:
        return None


def scope(db, j):
    c = db.get(Company, j.company_id)
    page = db.get(CareerPage, j.career_page_id) if j.career_page_id else None
    board = clean(page.url if page else j.posting_url or j.url)
    return c, page, board


def authorized(db, j, url):
    c, p, board = scope(db, j)
    url = clean(url)
    if (
        not url
        or not board
        or c.verification_status not in {"verified", "corroborated"}
    ):
        return False
    if p and (p.company_id != c.id or p.verification_status == "rejected"):
        return False
    if detect(url):
        if not (
            p
            and p.ownership
            and owned(c, p.source_url)
            and affiliated(c, url, board)
            and p.tenant == tenant(board)
            and j.platform == detect(url)
        ):
            return False
        return not db.scalar(
            select(CareerPage.id).where(
                CareerPage.company_id != c.id,
                CareerPage.ats == p.ats,
                CareerPage.tenant == p.tenant,
                CareerPage.ownership.is_not(None),
            )
        )
    if not owned(c, url):
        return False
    host = urlsplit(url).hostname
    return not any(
        host == other or host.endswith("." + other)
        for other in db.scalars(select(Company.domain).where(Company.id != c.id))
        if other.endswith("." + c.domain)
    )


def authority(db, j, policy):
    source = clean(j.source_url)
    posting = clean(j.posting_url or j.url)
    if (
        authorized(db, j, source)
        and authorized(db, j, posting)
        and detect(posting) == j.platform
    ):
        return "authorized ATS" if detect(source) else "official employer"
    return (
        "secondary"
        if source and urlsplit(source).hostname in policy.secondary_hosts
        else "unverified"
    )


OFFICIAL = {"official employer", "authorized ATS"}
