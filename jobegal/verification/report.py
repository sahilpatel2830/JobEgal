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
from .reconcile import reconcile


def canonical_vacancies(db, ids=None):
    """Version 1. Include uncertain records and all member source references."""
    membership = select(Membership)
    if ids is not None:
        membership = membership.where(Membership.canonical_id.in_(ids))
    members = {m.job_id: m.canonical_id for m in db.scalars(membership)}
    query = select(Job)
    if ids is not None:
        query = query.where(Job.id.in_(set(ids) | members.keys()))
    groups = {}
    for j in db.scalars(query.order_by(Job.id)):
        groups.setdefault(members.get(j.id, j.id), []).append(j)
    for key, group in groups.items():
        j = db.get(Job, key)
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
        observations = [
            dict(job_id=o.job_id, observation=o.id, extraction=e.id, url=e.url)
            for o, e in db.execute(
                select(VacancyObservation, Extraction)
                .join(Extraction)
                .where(VacancyObservation.job_id.in_(ids))
            )
        ]
        yield dict(
            version=1,
            id=key,
            member_ids=ids,
            company_id=j.company_id,
            employer=db.get(Company, j.company_id).name,
            industry=db.get(Company, j.company_id).industry,
            title=j.title,
            normalized_title=j.normalized_title,
            **reconcile(db, j, group),
            observations=observations,
            duplicates=links,
        )


def show(engine, cfg, private=False):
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
                if not private
                or k
                not in {
                    "application_url",
                    "sources",
                    "observations",
                    "verification",
                    "field_provenance",
                }
            }
            for r in rows
        ],
        "Verification evidence": [
            {k: v for k, v in r.items() if k != "evidence"} for r in checks
        ]
        if private
        else checks,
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
                    f"{i} · {j.title} · {j.location} · {j.requisition or 'Unknown'}\n{j.description or ''}"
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
