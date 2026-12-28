import json

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import Job, VacancyObservation


def persist(db, company, page, extraction, values, raw):
    identity = values["identity"]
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
        if len(matches) == 1:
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
    previous = json.loads(job.details or "{}")
    for key, value in values.items():
        if key == "details":
            current = json.loads(value)
            for field, item in current.items():
                if item is not None:
                    previous[field] = item
            job.details = json.dumps(previous)
        elif key == "status" and job.status == "explicitly closed":
            continue
        elif key == "location" and value == "Unknown" and job.location:
            continue
        elif value is not None:
            setattr(job, key, value)
    job.last_seen = now()
    if page:
        job.career_page_id = page.id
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
