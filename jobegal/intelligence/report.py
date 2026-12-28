import json

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import (
    CareerPage,
    Company,
    CompanyIntelligence,
    IntelligenceScan,
    ScanHistory,
)

from .scoring import effective_ages, score
from .store import evidence


def report(db, policy):
    today = now().date()
    overview = []
    sources = []
    factors = []
    for company in db.scalars(select(Company).join(CompanyIntelligence)):
        pairs = evidence(db, company.id)
        value, priority, details = score(pairs, today, policy)
        identity = {"ID": company.id, "Employer": company.name}
        overview.append(
            {
                **identity,
                "Research score": value,
                "Priority": priority,
                "Industry": company.industry,
                "Location": company.location,
            }
        )
        for key, item in details.items():
            factors.append({**identity, "Factor": key, **item})
        for signal, source, age, _, review in effective_ages(pairs, today, policy):
            sources.append(
                {
                    **identity,
                    "Category": signal.category,
                    "Signal": signal.title,
                    "Summary": signal.summary,
                    "Source": source.source_url,
                    "Type": source.source_type,
                    "Channel": source.channel,
                    "Published": source.published,
                    "Observed UTC": source.created_at,
                    "Review": review,
                    "Age": age,
                    "Confidence": source.confidence,
                    "Reason": source.reason,
                    "Status": "outdated"
                    if age == "outdated"
                    else source.verification_status,
                    "Technology": ", ".join(json.loads(signal.technologies)),
                    "Geography": signal.geography,
                }
            )
    overview.sort(key=lambda r: r["Research score"] or -1, reverse=True)
    runs = []
    for scan, detail in db.execute(
        select(ScanHistory, IntelligenceScan)
        .join(IntelligenceScan)
        .order_by(ScanHistory.id.desc())
    ):
        runs.append(
            {
                "Run": scan.run_key,
                "Mode": detail.mode,
                "Progress": f"{detail.progress}/{detail.total}",
                "Status": scan.status,
                "Errors": detail.errors,
            }
        )
    careers = [
        {
            "ID": company.id,
            "Employer": company.name,
            "Candidate": page.url,
            "Source": page.source_url,
            "ATS": page.ats,
            "Status": page.verification_status,
        }
        for company, page in db.execute(select(Company, CareerPage).join(CareerPage))
    ]
    return {
        "Priorities": overview,
        "Score details": factors,
        "Evidence": sources,
        "Technology": [s for s in sources if s["Category"] == "technology"],
        "GCC": [s for s in sources if s["Category"] == "gcc"],
        "Non-IT": [s for s in sources if s["Category"] == "non_it"],
        "Expansion": [s for s in sources if s["Category"] in ("expansion", "growth")],
        "Career URLs": careers,
        "Runs": runs,
    }
