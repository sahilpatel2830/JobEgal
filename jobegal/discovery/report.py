"""Read-only projections shared with Streamlit."""

import json
from decimal import Decimal

from sqlalchemy import func, select

from jobegal.models import (
    ApiUsage,
    Company,
    CompanySource,
    DirectoryProfile,
    ScanHistory,
)

from .providers import now


def report(db, budget):
    employers = []
    for c, s in db.execute(select(Company, CompanySource).join(CompanySource)):
        history = json.loads(s.observations or "[]")
        latest = history[-1] if history else {}
        employers.append(
            {
                "Company": c.name,
                "Industry": c.industry or "Unknown",
                "Website": "https://" + c.domain,
                "Source": s.channel,
                "Provider": latest.get("provider"),
                "Query": latest.get("query"),
                "Evidence URL": s.source_url,
                "Location": c.location or "Unknown",
                "Technology": ", ".join(
                    sorted({sig for h in history for sig in h["signals"]})
                ),
                "Last checked (UTC)": latest.get("checked"),
                "Confidence": "Verified"
                if c.verification_status == "verified"
                else "Corroborated"
                if c.verification_status == "corroborated"
                else "Candidate • unverified",
                "Evidence": latest.get("evidence"),
            }
        )
    industries = [
        dict(Industry=i or "Unknown", Companies=n)
        for i, n in db.execute(
            select(Company.industry, func.count()).group_by(Company.industry)
        )
    ]
    runs = []
    failures = []
    for scan in db.scalars(
        select(ScanHistory)
        .filter_by(module="discovery")
        .order_by(ScanHistory.id.desc())
    ):
        state = json.loads(scan.checkpoint)
        runs.append(
            {
                "Run": scan.run_key,
                "Mode": state["mode"],
                "Status": scan.status,
                "Progress": f"{state['index']}/{len(state['tasks'])}",
                "Employers": len(state["domains"]),
                "Possible duplicates": str(state["candidates"]),
                "Failures": len(state["errors"]),
            }
        )
        failures.extend({"Run": scan.run_key, **error} for error in state["errors"])
    usage = []
    spent = 0
    month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for item in db.scalars(
        select(ApiUsage)
        .where(ApiUsage.created_at >= month)
        .order_by(ApiUsage.id.desc())
    ):
        spent += item.cost_usd_micros
        usage.append(
            {
                "Provider": item.provider,
                "Operation": item.operation,
                "Result": item.outcome,
                "Reserved credits": item.credits_reserved,
                "Reported credits": item.credits_used,
                "USD": item.cost_usd_micros / 1e6,
                "UTC": item.created_at,
            }
        )
    pending = [
        {
            "Name": p.name,
            "Source": p.source_url,
            "Status": "Unverified directory lead",
            "Evidence": json.loads(p.observations)[-1]["evidence"],
        }
        for p in db.scalars(
            select(DirectoryProfile).where(DirectoryProfile.company_id.is_(None))
        )
    ]
    return {
        "Directory leads": pending,
        "Employers and evidence": employers,
        "Companies by industry": industries,
        "Scan progress": runs,
        "Failed sources": failures,
        "API requests this month": usage,
    }, max(Decimal(0), budget - Decimal(spent) / 1000000)
