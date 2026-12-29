"""Evidence collection without submitting forms or following untrusted links."""

import json
import re
from datetime import UTC
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import Extraction, ScanHistory, VacancyObservation, VacancyScan
from jobegal.vacancies.ats import tenant
from jobegal.vacancies.public import Denied, safe_url
from jobegal.workflow.context import StopSession

from .identity import authorized, clean


class Document(BaseModel):
    model_config = {"extra": "forbid"}
    job_id: int = Field(gt=0)
    url: str
    observed_at: AwareDatetime
    content: str = Field(default="", max_length=2000000)
    status: int = Field(default=200, ge=100, le=599)
    final_url: str | None = None

    def check_target(self, job):
        if self.observed_at.astimezone(UTC).replace(
            tzinfo=None
        ) > now() or self.url not in {
            clean(job.posting_url or job.url),
            clean(job.application_url),
        }:
            raise ValueError("invalid evidence target or date")

    @field_validator("url", "final_url")
    @classmethod
    def validate_url(cls, v):
        return safe_url(v) if v else v


def event(kind, url, at, origin, **extra):
    return dict(kind=kind, url=url, at=at.isoformat(), origin=origin, **extra)


def parse_page(db, job, url, body):
    soup = BeautifulSoup(body, "html.parser")
    text = soup.get_text(" ", strip=True).casefold()
    if soup.select_one("input[type=password],#captcha,.g-recaptcha") or re.search(
        r"login required|sign in to continue|access denied|verify you are human", text
    ):
        return "inaccessible"
    if re.search(
        r"page not found|job not found|404 not found|position does not exist", text
    ):
        return "soft 404"
    identifiers = [str(x).casefold() for x in (job.external_id, job.requisition) if x]
    specific = any(
        re.search(
            r"(?<![\w])" + re.escape(x) + r"(?![\w])", url.casefold() + " " + text
        )
        for x in identifiers
    )
    title = job.title.casefold() in text
    if not specific and identifiers:
        return "generic"
    if not specific and not (
        title
        and url == clean(job.posting_url)
        and soup.select_one(".job-detail,[itemtype$=JobPosting]")
    ):
        return "generic"
    if re.search(
        r"no longer (?:accepting applications|available)|(?:position|job|vacancy|applications?) (?:is |has been |are )?(?:closed|filled|expired)",
        text,
    ):
        return "closed"
    if not title:
        return "generic"
    for form in soup.select("form"):
        if not (
            specific
            and form.select_one(
                "input[type=file]:not([disabled]),input[name*=resume]:not([disabled])"
            )
            and form.select_one(
                "button:not([disabled]):not([type=button]):not([type=reset]),input[type=submit]:not([disabled])"
            )
        ):
            continue
        try:
            action = safe_url(form.get("action") or url, url)
        except ValueError:
            return "rejected link"
        if (
            not authorized(db, job, action)
            or form.select_one("[formaction]")
            or soup.select_one("base[href]")
        ):
            return "rejected link"
        return "application"
    if soup.select_one(
        ".job-detail,.job-description,[itemtype$=JobPosting],.job-title"
    ):
        return "listed"
    return "generic"


def page_event(db, j, url, final, at, origin, status, body):
    if (
        not authorized(db, j, url)
        or not authorized(db, j, final)
        or urlsplit(url).hostname != urlsplit(final).hostname
        or tenant(url) != tenant(final)
    ):
        return event("rejected link", url, at, origin)
    if status != 200:
        return event("inaccessible", url, at, origin, error=f"HTTP {status}")
    kind = parse_page(db, j, final, body)
    if urlsplit(final).path.rstrip("/").lower() in {
        "",
        "/jobs",
        "/careers",
        "/career",
    }:
        kind = "generic"
    import hashlib

    return event(
        kind,
        url,
        at,
        origin,
        final=final,
        digest=hashlib.sha256(body.encode()).hexdigest(),
    )


def extracted(db, j):
    if not j.career_page_id:
        return []
    facts = []
    query = (
        select(Extraction, VacancyScan, VacancyObservation)
        .join(VacancyScan, VacancyScan.id == Extraction.run_id)
        .outerjoin(
            VacancyObservation,
            (VacancyObservation.extraction_id == Extraction.id)
            & (VacancyObservation.job_id == j.id),
        )
        .where(
            (Extraction.portal_id == j.career_page_id)
            | VacancyObservation.id.is_not(None),
            Extraction.company_id == j.company_id,
        )
        .order_by(Extraction.id)
    )
    for e, run, obs in db.execute(query):
        if not authorized(db, j, e.url):
            continue
        if (
            e.origin != "direct"
            or not e.observed_at
            or e.method in {"browser", "markdown", "pdf", "fetch", "scrape"}
        ):
            if obs:
                facts.append(
                    event(
                        "historical",
                        e.url,
                        e.observed_at or e.created_at,
                        e.origin or "legacy",
                        extraction=e.id,
                    )
                )
            continue
        if obs:
            raw = json.loads(obs.evidence)
            closed = (
                str(raw.get("status", "")).lower()
                in {"closed", "expired", "filled", "explicitly closed"}
                or raw.get("isClosed") is True
            )
            facts.append(
                event(
                    "closed" if closed else "listed",
                    e.url,
                    e.observed_at,
                    "extraction",
                    extraction=e.id,
                )
            )
        elif (
            run.complete
            and e.complete
            and e.reported
            and e.reported == e.extracted
            and e.method in {"greenhouse", "smartrecruiters", "ashby"}
        ):
            state = json.loads(db.get(ScanHistory, run.scan_id).checkpoint)
            if (
                e.portal_id == j.career_page_id
                and not state.get("offline")
                and not state.get("issues")
                and e.observed_at > j.created_at
            ):
                facts.append(
                    event("absent", e.url, e.observed_at, "extraction", extraction=e.id)
                )
    return facts


async def collect(db, j, docs, public, mode):
    facts = extracted(db, j)
    targets = {
        u for u in (clean(j.posting_url or j.url), clean(j.application_url)) if u
    }
    if j.application_url and not clean(j.application_url):
        facts.append(event("rejected link", "invalid", now(), "policy"))
    for doc in docs:
        at = doc.observed_at.astimezone(UTC).replace(tzinfo=None)
        doc.check_target(j)
        facts.append(
            page_event(
                db,
                j,
                doc.url,
                doc.final_url or doc.url,
                at,
                "import",
                doc.status,
                doc.content,
            )
        )
    if public and mode != "quick":
        for url in sorted(targets):
            if not authorized(db, j, url):
                facts.append(event("rejected link", url, now(), "policy"))
                continue
            try:
                final, media, data = await public.get(url)
                if media not in ("text/html", "application/xhtml+xml"):
                    raise Denied("unsupported verification media")
                facts.append(
                    page_event(
                        db,
                        j,
                        url,
                        final,
                        public.cached_at or now(),
                        "cache" if public.cached_at else "direct",
                        200,
                        data.decode("utf8", "replace"),
                    )
                )
            except StopSession:
                raise
            except (httpx.HTTPError, Denied, ValueError, TimeoutError, OSError) as exc:
                facts.append(
                    event(
                        "inaccessible",
                        url,
                        now(),
                        "attempt",
                        error=str(exc)
                        if isinstance(exc, Denied)
                        else type(exc).__name__,
                    )
                )
    return facts
