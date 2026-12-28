import json

import pandas as pd
import streamlit as st
from sqlalchemy import select

from jobegal.models import (
    CareerPage,
    Company,
    Extraction,
    Job,
    ScanHistory,
    VacancyObservation,
    VacancyScan,
)


def report(db):
    rows = []
    for j, c in db.execute(
        select(Job, Company).join(Company, Job.company_id == Company.id)
    ):
        d = json.loads(j.details or "{}")
        rows.append(
            {
                "ID": j.id,
                "Employer": c.name,
                "Industry": c.industry,
                "Title": j.title,
                "Location": j.normalized_location or j.location,
                "ATS": j.platform or "Custom",
                "Work": d.get("arrangement"),
                "Minimum": d.get("minimum"),
                "Maximum": d.get("maximum"),
                "Skills": ", ".join(
                    filter(None, [d.get("required"), d.get("preferred")])
                ),
                "Description": j.description,
                "Application": j.application_url,
                "Source": j.source_url,
                "Confidence": d.get("confidence"),
                "Status": j.status,
                "Verification": j.verification_status,
                "First seen": j.created_at,
                "Last seen": j.last_seen,
                "Role signal": d.get("target_role"),
                "Location signal": d.get("target_location"),
                "Experience signal": d.get("experience_fit"),
            }
        )
    rows.sort(
        key=lambda r: (
            bool(r["Role signal"]),
            bool(r["Location signal"]),
            bool(r["Experience signal"]),
        ),
        reverse=True,
    )
    pages = [
        {
            "Employer": c.name,
            "Portal": p.url,
            "Ownership": p.ownership,
            "Source": p.source_url,
            "Status": p.verification_status,
            "ATS": p.ats,
            "Tenant": p.tenant,
        }
        for c, p in db.execute(select(Company, CareerPage).join(CareerPage))
    ]
    coverage = [
        {
            "Run": r.run_key,
            "Scan ID": s.id,
            "Status": r.status,
            "Visited": s.visited,
            "Jobs": s.extracted,
            "Skipped": s.skipped,
            "Complete": s.complete,
            "Limitations": str(json.loads(r.checkpoint)["issues"]),
        }
        for r, s in db.execute(
            select(ScanHistory, VacancyScan)
            .where(ScanHistory.module == "vacancies")
            .join(VacancyScan)
            .order_by(VacancyScan.id.desc())
        )
    ]
    sources = [
        {
            "ID": e.id,
            "Scan": e.run_id,
            "Portal ID": e.portal_id,
            "URL": e.url,
            "Method": e.method,
            "Reported": e.reported,
            "Extracted": e.extracted,
            "Skipped": e.skipped,
            "Issues": e.issues,
            "Digest": e.digest,
        }
        for e in db.scalars(select(Extraction))
    ]
    observations = [
        {
            "Job": o.job_id,
            "Source ID": o.extraction_id,
            "Evidence": o.evidence,
            "Observed": o.created_at,
        }
        for o in db.scalars(select(VacancyObservation))
    ]
    return rows, {
        "Portals": pages,
        "Scan coverage": coverage,
        "Source history": sources,
        "Failed sources": [s for s in sources if s["Issues"] != "[]"],
        "Evidence": observations,
    }


def show(data):
    rows, tables = data
    st.subheader(f"Discovered vacancies · {len(rows)}")
    st.caption(
        "Check verification evidence before applying. An application link does not establish that applications are open."
    )
    if rows:
        title = st.text_input("Job title").casefold()
        skill = st.text_input("Skill or description contains").casefold()
        years = st.number_input("Years of experience", min_value=0, value=None)
        work = st.multiselect(
            "Work arrangement", sorted({r["Work"] or "Unknown" for r in rows})
        )
        filtered = [
            r
            for r in rows
            if title in r["Title"].casefold()
            and skill in (r["Skills"] + " " + (r["Description"] or "")).casefold()
            and (not work or (r["Work"] or "Unknown") in work)
            and (
                years is None
                or (r["Minimum"] is None or r["Minimum"] <= years)
                and (r["Maximum"] is None or r["Maximum"] >= years)
            )
        ]
        if filtered:
            frame = pd.DataFrame(filtered)
            st.dataframe(
                frame,
                hide_index=True,
                column_config={
                    "Application": st.column_config.LinkColumn(),
                    "Source": st.column_config.LinkColumn(),
                },
            )
            group = st.selectbox(
                "Group vacancies by", ["Employer", "Industry", "Location", "ATS"]
            )
            st.dataframe(
                frame.groupby(group, dropna=False).size().reset_index(name="Jobs"),
                hide_index=True,
            )
        else:
            st.caption("No matching observations")
    view = st.selectbox("Vacancy records", list(tables))
    if tables[view]:
        st.dataframe(tables[view], hide_index=True)
