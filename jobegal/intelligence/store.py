import hashlib
import json
import re

from sqlalchemy import select

from jobegal.models import CareerPage, CompanyIntelligence, HiringSignal, SignalSource

from .classify import TITLES, careers, extract
from .scoring import freshness, reliability, score


def evidence(db, company_id):
    return db.execute(
        select(HiringSignal, SignalSource)
        .join(SignalSource)
        .where(HiringSignal.company_id == company_id)
        .order_by(SignalSource.id)
    ).all()


def event_key(summary):
    return hashlib.sha256(
        " ".join(re.findall(r"\w+", summary.casefold())).encode()
    ).hexdigest()


def observe(db, company, doc, scan, channel, policy, today):
    if doc.company_id != company.id:
        raise ValueError("Company mismatch")
    if doc.published and doc.published > today:
        raise ValueError("Future publication")
    tier, confidence, reason, status = reliability(doc, company, channel, policy)
    age, _, review = freshness(doc.published, today, policy)
    if age == "outdated":
        status = "outdated"
    events = list(extract(doc, company))
    for url, ats in careers(doc, company):
        identity = dict(company_id=company.id, url=url)
        if not db.scalar(select(CareerPage).filter_by(**identity)):
            db.add(CareerPage(**identity, source_url=doc.url, ats=ats))
        events.append(("career", url, None, []))
    for category, text, place, tech in events:
        identity = dict(
            company_id=company.id, category=category, fingerprint=event_key(text)
        )
        signal = db.scalar(select(HiringSignal).filter_by(**identity))
        if signal is None:
            signal = HiringSignal(
                **identity,
                title=TITLES[category],
                summary=text,
                geography=place,
                technologies=json.dumps(tech),
            )
            db.add(signal)
            db.flush()
        key = dict(
            signal_id=signal.id, source_url=doc.url, intelligence_scan_id=scan.id
        )
        existing = db.scalar(select(SignalSource).filter_by(**key))
        if (
            existing
            and existing.confidence >= confidence
            and (existing.published or not doc.published)
        ):
            continue
        source = existing or SignalSource(**key)
        source.channel = channel
        source.source_type = tier
        source.confidence = confidence
        source.reason = reason
        source.verification_status = status
        source.published = doc.published or source.published
        source.review_on = (
            freshness(source.published, today, policy)[2]
            if source.published
            else review
        )
        db.add(source)


def assess(db, company, today, policy):
    pairs = evidence(db, company.id)
    value, priority, explanation = score(pairs, today, policy)
    row = db.scalar(
        select(CompanyIntelligence).filter_by(company_id=company.id)
    ) or CompanyIntelligence(company_id=company.id)
    row.score = value
    row.priority = priority
    row.explanation = json.dumps(explanation)
    row.assessed_on = today
    db.add(row)
