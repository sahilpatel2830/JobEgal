import json

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import CareerPage, Job, VacancyObservation

from .ats import tenant


def persist(db, company, page, extraction, values, raw, *, detail=False):
    identity = values["identity"]
    job = db.scalar(select(Job).filter_by(company_id=company.id, identity=identity))
    # Retain legacy identities only for their original tenant and requisition.
    scope = tenant(page.url) if page else tenant(values["posting_url"])

    def compatible(existing):
        portal = (
            db.get(CareerPage, existing.career_page_id)
            if existing.career_page_id
            else None
        )
        return tenant(
            portal.url if portal else existing.posting_url or existing.url
        ) == scope and not (
            existing.requisition
            and values["requisition"]
            and existing.requisition != values["requisition"]
        )

    if job and not compatible(job):
        identity = values["identity"] = json.dumps(
            [*json.loads(identity)[:3], scope, values["requisition"]]
        )
        job = db.scalar(select(Job).filter_by(company_id=company.id, identity=identity))
    if not job and values["external_id"]:
        job = db.scalar(
            select(Job).filter_by(
                company_id=company.id,
                platform=values["platform"],
                external_id=values["external_id"],
                posting_url=values["posting_url"],
            )
        )
        if job and not compatible(job):
            job = None
        if job:
            values["identity"] = job.identity
    if (
        not job
        and not values["external_id"]
        and not values["requisition"]
        and values["posting_url"] != values["source_url"]
    ):
        # A detail document may arrive before its card during an offline import.
        matches = db.scalars(
            select(Job)
            .filter_by(
                company_id=company.id,
                platform=values["platform"],
                posting_url=values["posting_url"],
            )
            .limit(2)
        ).all()
        if len(matches) == 1 and compatible(matches[0]):
            job = matches[0]
            values["identity"] = job.identity
    if not job:
        # Keep the original locator constraint while allowing separate IDs on the same page.
        locator = values["posting_url"]
        if db.scalar(select(Job.id).filter_by(company_id=company.id, url=locator)):
            import hashlib

            locator += "#job-" + hashlib.sha256(identity.encode()).hexdigest()
        job = Job(company_id=company.id, url=locator)
        db.add(job)
    if not job.id or extraction.origin != "cache":
        merge_fields(job, values, extraction, page, detail)
        job.last_seen = extraction.observed_at or now()
    db.flush()
    if not db.scalar(
        select(VacancyObservation.id).filter_by(
            job_id=job.id, extraction_id=extraction.id
        )
    ):
        db.add(
            VacancyObservation(
                job_id=job.id, extraction_id=extraction.id, evidence=json.dumps(raw)
            )
        )
    return job.id


CONFIDENCE = {"low": 1, "medium": 2, "high": 3}
LONG_TEXT = {
    "description",
    "responsibilities",
    "qualifications",
    "required",
    "preferred",
}


def merge_fields(job, values, extraction, page, detail):
    """Project the strongest evidence per field while retaining every observation."""
    previous = json.loads(job.details or "{}")
    sources = previous.setdefault("field_sources", {})
    current = json.loads(values["details"])
    origin = dict(
        url=values["source_url"],
        extraction=extraction.id,
        method=current["method"],
        confidence=current["confidence"],
        detail=detail,
    )
    legacy_confidence = CONFIDENCE.get(previous.get("confidence"), 0)

    def accept(field, value, old):
        if value is None or value in ("", [], {}):
            return False
        if field in {"location", "normalized_location"} and value == "Unknown" and old:
            return False

        def rank(v, confidence, is_detail):
            return [
                confidence,
                int(is_detail),
                len(v) if field in LONG_TEXT and v else 0,
            ]

        score = rank(value, CONFIDENCE[current["confidence"]], detail)
        prior = sources.get(field, {}).get("rank", rank(old, legacy_confidence, False))
        if old is not None and old != "Unknown" and score < prior:
            return False
        sources[field] = dict(origin, rank=score)
        return True

    for field, value in values.items():
        if field in {"details", "status"}:
            continue
        if accept(field, value, getattr(job, field)):
            setattr(job, field, value)
            if field == "source_url" and page:
                job.career_page_id = page.id
    for field, value in current.items():
        if (
            field == "target_location"
            and values["location"] == "Unknown"
            and not current["country"]
        ):
            continue
        if accept(field, value, previous.get(field)):
            previous[field] = value
    # Status describes the most recent observation, independent of content quality.
    if job.status == "explicitly closed" and values["status"] != "explicitly closed":
        job.verification_status = (
            "reopened candidate"
            if job.verification_status
            in {"explicitly closed", "expired", "inferred closed"}
            else "unverified"
        )
    if values["status"] == "explicitly closed" and job.verification_status in {
        "verified listed",
        "verified application available",
    }:
        job.verification_status = "pending verification"
    job.status = values["status"]
    sources["status"] = origin
    job.details = json.dumps(previous)
