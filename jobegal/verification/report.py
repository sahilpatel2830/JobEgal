"""Read projections and explicit, reversible review actions."""

import json
from collections import Counter

from filelock import FileLock, Timeout
from sqlalchemy import select
from sqlalchemy.orm import Session

from jobegal.models import (
    Company,
    Extraction,
    Job,
    Membership,
    Pair,
    ScanHistory,
    VacancyObservation,
    VacancyScan,
    Verification,
)

from .duplicates import review
from .identity import authorized, clean
from .lifecycle import latest


def canonical_vacancies(db):
    """Version 1. Include uncertain records and all member source references."""
    members = {m.job_id: m.canonical_id for m in db.scalars(select(Membership))}
    groups = {}
    for j in db.scalars(select(Job).order_by(Job.id)):
        groups.setdefault(members.get(j.id, j.id), []).append(j)
    for key, group in groups.items():
        j = db.get(Job, key)
        d = json.loads(j.details or "{}")
        last = latest(db, j)
        ids = [x.id for x in group]
        links = [
            dict(
                left=p.left_id,
                right=p.right_id,
                level=p.level,
                review=p.review,
                reasons=json.loads(p.reasons),
            )
            for p in db.scalars(
                select(Pair).where(Pair.left_id.in_(ids) | Pair.right_id.in_(ids))
            )
        ]
        evidence = [
            dict(
                job_id=x.id,
                source=x.source_url,
                posting=x.posting_url,
                application=x.application_url,
                provenance=json.loads(x.details or "{}").get("field_sources", {}),
            )
            for x in group
        ]
        observations = [
            dict(job_id=o.job_id, observation=o.id, extraction=e.id, url=e.url)
            for o, e in db.execute(
                select(VacancyObservation, Extraction)
                .join(Extraction)
                .where(VacancyObservation.job_id.in_(ids))
            )
        ]
        values = dict(
            description=j.description,
            location=j.normalized_location or j.location,
            application_url=clean(j.application_url)
            if authorized(db, j, j.application_url)
            else None,
            **{
                k: d.get(k)
                for k in (
                    "required",
                    "preferred",
                    "minimum",
                    "maximum",
                    "arrangement",
                    "published",
                    "closing",
                )
            },
        )
        yield dict(
            version=1,
            id=key,
            member_ids=ids,
            company_id=j.company_id,
            employer=db.get(Company, j.company_id).name,
            title=j.title,
            normalized_title=j.normalized_title,
            **values,
            status=j.verification_status,
            confidence=last.score if last else None,
            first_seen=j.created_at,
            last_seen=j.last_seen,
            last_verified=j.verified_at,
            last_listed=last.listed_at if last else None,
            due=last.due if last else None,
            verification=json.loads(last.evidence) if last else None,
            sources=evidence,
            observations=observations,
            duplicates=links,
            missing=[k for k, v in values.items() if v in (None, "", "Unknown")],
        )


def show(engine, cfg):
    import streamlit as st

    with Session(engine) as db:
        rows = list(canonical_vacancies(db))
        pairs = [
            dict(
                id=p.id,
                left=p.left_id,
                right=p.right_id,
                level=p.level,
                review=p.review,
                reasons=p.reasons,
            )
            for p in db.scalars(select(Pair))
        ]
        checks = [
            dict(
                job=v.job_id,
                scan=v.scan_id,
                previous=v.previous,
                state=v.state,
                score=v.score,
                due=v.due,
                evidence=v.evidence,
            )
            for v in db.scalars(select(Verification).order_by(Verification.id.desc()))
        ]
        scans = [
            dict(
                scan=r.id,
                run_id=r.run_key,
                mode=ledger.mode,
                status=r.status,
                visited=ledger.visited,
                total=len(json.loads(r.checkpoint)["ids"]),
                failures=json.dumps(json.loads(r.checkpoint)["issues"]),
            )
            for r, ledger in db.execute(
                select(ScanHistory, VacancyScan)
                .join(VacancyScan)
                .where(ScanHistory.module == "verification")
            )
        ]
    st.subheader("Vacancy verification")
    st.caption(
        "Application availability reflects public page evidence only. No application was submitted."
    )
    counts = Counter(r["status"] for r in rows)
    st.write(
        f"{len(rows)} canonical vacancies · {sum(len(r['member_ids']) > 1 for r in rows)} confirmed clusters"
    )
    if counts:
        st.dataframe(
            [dict(state=k, count=v) for k, v in counts.items()], hide_index=True
        )
    tables = {
        "Canonical vacancies": [
            {
                k: json.dumps(v) if isinstance(v, (list, dict)) else v
                for k, v in r.items()
            }
            for r in rows
        ],
        "Verification evidence": checks,
        "Duplicate pairs": pairs,
        "Verification scans": scans,
        "Failed checks": [s for s in scans if s["failures"] != "[]"],
    }
    view = st.selectbox("Verification view", list(tables))
    if tables[view]:
        st.dataframe(
            tables[view],
            hide_index=True,
            column_config={"application_url": st.column_config.LinkColumn()},
        )
    if pairs:
        pair = st.selectbox(
            "Review duplicate pair",
            pairs,
            format_func=lambda p: (
                f"{p['left']} / {p['right']} · {p['level']} · {p['review'] or 'automatic'}"
            ),
        )
        st.write(pair["reasons"])
        with Session(engine) as db:
            for i in (pair["left"], pair["right"]):
                j = db.get(Job, i)
                st.text(
                    f"{i} · {j.title} · {j.location} · {j.requisition or 'Unknown'}\n{j.source_url}\n{j.description or ''}"
                )
        action = st.selectbox("Decision", ["reject", "confirm", "reset"])
        if st.button("Save duplicate decision"):
            try:
                with (
                    FileLock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
                    Session(engine) as db,
                    db.begin(),
                ):
                    review(db, pair["id"], action, cfg.verification)
            except (ValueError, Timeout):
                st.error(
                    "Conflicting identities or a scan in progress. Review the records before retrying."
                )
            else:
                st.rerun()
