"""Trusted local interface. Starting a scan is always an explicit action."""

import os
from collections import Counter
from pathlib import Path

import streamlit as st
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.discovery.strategies import QUERIES
from jobegal.intelligence.report import report as research
from jobegal.matching.dashboard import results
from jobegal.matching.dashboard import show as profiles
from jobegal.matching.report import gaps
from jobegal.models import (
    ApiUsage,
    CareerPage,
    Company,
    Extraction,
    HiringSignal,
    Job,
    Revision,
    ScanHistory,
    Tracking,
)
from jobegal.models import Profile as Candidate
from jobegal.verification.lifecycle import CLOSED
from jobegal.verification.report import canonical_vacancies
from jobegal.verification.report import show as verification
from jobegal.workflow.engine import (
    MODULE,
    control,
    execute,
    history,
    launch,
    mutex,
    recover,
)
from jobegal.workflow.profile import PROVIDERS, Profile, configure, load
from jobegal.workflow.reports import (
    KINDS,
    STATES,
    employers,
    encode,
    rankings,
    readiness,
    registry,
    report,
    track,
)

st.set_page_config(page_title="JobEgal", page_icon="🔎", layout="wide")
st.title("JobEgal")
if os.getenv("JOBEGAL_SYNTHETIC") == "1":
    st.info("Synthetic demonstration · isolated database · no live vacancies")
st.caption(
    "Personal discovery   /   0.7.0   ·   On demand only   ·   Paid requests blocked   ·   Live validation pending"
)


def start(cfg, p, versions, busy):
    st.subheader("Discovery control center")
    mode = st.radio("Discovery depth", ["quick", "deep", "maximum"], horizontal=True)
    data = p.model_dump()
    with st.expander("Search scope and limits", expanded=True):
        left, right = st.columns(2)
        for field in ("countries", "cities", "roles", "industries", "exclude"):
            data[field] = [
                x.strip()
                for x in left.text_input(
                    field.title() + " · comma separated", ", ".join(data[field])
                ).split(",")
                if x.strip()
            ]
        data["remote"] = left.checkbox("Remote", p.remote)
        data["strategies"] = left.multiselect("Strategies", list(QUERIES), p.strategies)
        data["providers"] = left.multiselect("Providers", PROVIDERS, p.providers)
        data["versions"] = left.multiselect(
            "Scan CV versions",
            versions,
            [i for i in p.versions if i in versions],
            help="Leave empty for latest active versions.",
        )
        for k in (
            "minimum",
            "employers",
            "jobs",
            "pages",
            "api",
            "http",
            "seconds",
            "fresh_days",
        ):
            data[k] = right.number_input(
                k.replace("_", " ").title(), value=data[k], step=1, min_value=0
            )
        data["offline"] = right.checkbox("Offline only", p.offline)
        data["cache"] = right.checkbox("Reuse valid cached evidence", p.cache)
    try:
        scope = Profile.model_validate(data)
        plan = execute(cfg, mode, scope, dry=True) if not busy else None
    except (ValueError, TimeoutError):
        st.warning("Check limits, permissions, CVs and strategy selection.")
        return
    if plan:
        st.caption(" → ".join(plan["stages"]))
        st.json(plan, expanded=False)
    st.caption(
        "A preview writes nothing. Completion never implies exhaustive coverage."
    )
    if st.button("Start scan", type="primary", disabled=busy):
        st.session_state["last"] = launch(cfg, mode, scope)
        st.rerun()


def runs(db, cfg, rows, busy):
    st.button("Refresh progress")
    if not rows:
        return
    st.dataframe(
        [
            dict(
                run=r.run_key,
                state=r.status,
                started=r.created_at,
                finished=r.finished_at,
            )
            for r in rows
        ],
        hide_index=True,
    )
    key = st.selectbox("Inspect run", [r.run_key for r in rows])
    data = history(db, key)
    st.caption(
        f"API attempts · {data['usage']['api']}    /    Public requests · {data['usage']['http']}"
    )
    st.progress(
        sum(x["status"] in ("complete", "partial") for x in data["stages"])
        / len(data["stages"])
    )
    st.dataframe(data["stages"], hide_index=True)
    st.json(data["profile"], expanded=False)
    if data["status"] == "partial" and data["resumable"]:
        stage = st.selectbox("Unfinished stage", list(data["blocked"]))
        resource = data["blocked"][stage]
        extra = st.number_input(f"Additional {resource} requests", min_value=0, value=0)
        st.caption(
            "Raises the cumulative run cap and the selected stage cap. Account limits remain unchanged."
        )
        if st.button(
            "Authorize additional requests and continue", disabled=not extra or busy
        ):
            launch(cfg, key=key, extension=(stage, resource, extra))
            st.rerun()
    elif data["status"] == "partial":
        st.caption("Partial coverage. No unfinished request cursor.")
    for col, action in zip(st.columns(3), ("pause", "cancel", "resume"), strict=True):
        enabled = {
            "pause": ["running"],
            "cancel": [
                "running",
                "pausing",
                "paused",
                "interrupted",
                "pending",
                "failed",
            ]
            + (["partial"] if data["resumable"] else []),
            "resume": ["failed", "interrupted", "paused", "pending"],
        }[action]
        if col.button(
            action.title(),
            disabled=data["status"] not in enabled or (busy and action == "resume"),
        ):
            if action == "resume":
                launch(cfg, key=key)
            else:
                control(db, key, action)
            st.rerun()


def tracking(db, cfg, items, busy):
    query = st.text_input("Filter vacancies by employer, title or location").casefold()
    options = {
        r["id"]: r
        for r in items
        if query in f"{r['title']} {r['employer']} {r['location']}".casefold()
    }
    if not options:
        return
    st.dataframe(
        [
            {
                k: r[k]
                for k in (
                    "id",
                    "employer",
                    "title",
                    "location",
                    "arrangement",
                    "minimum",
                    "maximum",
                    "required",
                    "published",
                    "first_seen",
                    "last_verified",
                    "status",
                    "confidence",
                    "member_ids",
                )
            }
            for r in options.values()
        ],
        hide_index=True,
    )
    chosen = st.selectbox(
        "Track vacancy",
        list(options),
        format_func=lambda i: f"{i} · {options[i]['title']}",
    )
    item = options[chosen]
    with st.expander("Evidence and provenance"):
        st.dataframe(
            [
                dict(
                    posting=x["job_id"],
                    official=x["official"],
                    status=x["effective_status"],
                    verification=x["verification_id"],
                    confidence=x["confidence"],
                )
                for x in item["sources"]
            ],
            hide_index=True,
        )
        st.json(
            {k: v["job_id"] for k, v in item["field_provenance"].items()},
            expanded=False,
        )
        st.text(item.get("description") or "Description unavailable")
    job = st.selectbox("Original posting ID", item["member_ids"])
    record = db.scalar(select(Tracking).filter_by(job_id=job))
    state = st.selectbox(
        "Personal status",
        STATES,
        index=STATES.index(record.state) if record else 0,
        key=f"state{job}",
    )
    notes = st.text_area(
        "Private notes",
        record.notes if record else "",
        max_chars=4000,
        key=f"notes{job}",
    )
    if st.button("Save tracking", disabled=busy):
        with mutex(cfg):
            track(db, job, state, notes)
            db.commit()
        st.success("Saved locally")


def draw(engine, cfg, db):
    recover(db, cfg)
    runs_list = db.scalars(
        select(ScanHistory).filter_by(module=MODULE).order_by(ScanHistory.id.desc())
    ).all()
    busy = any(r.status in ("running", "pausing", "cancelling") for r in runs_list)

    def count(model, *filters):
        return db.scalar(select(func.count()).select_from(model).where(*filters))

    counts = [count(Company), count(Job), len(runs_list)]
    for col, label, value in zip(
        st.columns(3),
        ("Employers", "Raw vacancies", "Unified scans"),
        counts,
        strict=True,
    ):
        col.metric(label, value, border=True)
    if not any(counts):
        st.info("No records yet. Preview your first scan in Discover.")
    if runs_list:
        st.caption(f"Latest run · {runs_list[0].status} · {runs_list[0].run_key}")
    versions = list(
        db.scalars(select(Revision.id).join(Candidate).where(~Candidate.archived))
    )
    p = (
        load()
        if os.getenv("JOBEGAL_PROFILE")
        else load(Path(__file__).resolve().parents[1] / "examples/search.json")
    )
    if busy:
        st.info("Scan in progress. Refresh to see committed checkpoints.")
        runs(db, cfg, runs_list, busy)
        return
    titles = [
        "Overview",
        "Discover",
        "Employers",
        "Vacancies",
        "Recommendations",
        "CVs",
        "Skill gaps",
        "History",
        "Settings",
    ]
    tabs = st.tabs(titles, on_change="rerun" if counts[1] > 100 else "ignore")

    def visible(i):
        return tabs[i].open is not False

    items = list(canonical_vacancies(db)) if visible(0) or visible(3) else []
    ranked = []
    keys = [r.run_key for r in runs_list if r.status != "redacted"]
    selected = st.sidebar.selectbox(
        "Recommendations and gap reports",
        [None, *keys],
        index=1 if keys else 0,
        format_func=lambda k: k or "Database · current profile",
    )
    view = p
    if versions and not selected:
        chosen = st.sidebar.multiselect(
            "Rank using versions",
            versions,
            default=[v for v in p.versions if v in versions],
        )
        threshold = st.sidebar.slider("Recommendation threshold", 0, 100, p.minimum)
        view = p.model_copy(update={"versions": chosen, "minimum": threshold})
    if versions and any(visible(i) for i in (0, 4, 6)):
        ranked = rankings(db, view, selected)
    with tabs[0]:
        if visible(0):
            states = Counter(r["status"] for r in items)
            metrics = {
                "Verified employers": count(
                    Company,
                    Company.verification_status.in_(["verified", "corroborated"]),
                ),
                "Employers with signals": db.scalar(
                    select(func.count(func.distinct(HiringSignal.company_id)))
                ),
                "Official career pages": count(
                    CareerPage, CareerPage.verification_status == "verified"
                ),
                "Canonical vacancies": len(items),
                "Application available": states["verified application available"],
                "Listed": states["verified listed"],
                "Actionable": sum(r["category"] == "Actionable" for r in ranked),
                "Needs review": sum(r["category"] == "Review" for r in ranked),
                "Closed or expired": sum(states[k] for k in CLOSED),
                "API attempts": count(ApiUsage),
            }
            for start_at in (0, 5):
                for col, (label, value) in zip(
                    st.columns(5),
                    list(metrics.items())[start_at : start_at + 5],
                    strict=True,
                ):
                    with col.container(border=True):
                        st.caption(label)
                        st.subheader(str(value))
            st.caption(
                "Counts reflect stored evidence. Inaccessible pages and partial scans leave coverage unknown."
            )
    with tabs[1]:
        if visible(1):
            start(cfg, p, versions, busy)
    with tabs[2]:
        if visible(2):
            tables = research(db, cfg.intelligence)
            label = st.selectbox("Intelligence view", list(tables))
            if tables[label]:
                st.dataframe(tables[label], hide_index=True)
            companies = list(employers(db))
            if companies:
                st.dataframe(companies, hide_index=True)
                key = st.selectbox("Employer evidence", [c["id"] for c in companies])
                st.write(
                    "Verified postings",
                    count(
                        Job,
                        Job.company_id == key,
                        Job.verification_status.in_(
                            ["verified listed", "verified application available"]
                        ),
                    ),
                )
                st.dataframe(
                    [
                        dict(
                            at=e.created_at,
                            method=e.method,
                            complete=e.complete,
                            extracted=e.extracted,
                            issues=e.issues,
                        )
                        for e in db.scalars(
                            select(Extraction).filter_by(company_id=key)
                        )
                    ]
                )
    with tabs[3]:
        if visible(3):
            tracking(db, cfg, items, busy)
            verification(engine, cfg, private=True)
    with tabs[4]:
        if visible(4):
            bucket = st.radio(
                "Eligibility", ["Actionable", "Review", "Excluded"], horizontal=True
            )
            results([r for r in ranked if r["category"] == bucket], prefix="rank")
    with tabs[5]:
        if visible(5):
            profiles(engine, cfg)
    with tabs[6]:
        if visible(6):
            st.caption(
                "Missing CV evidence may understate your experience. Counts use one top CV per eligible or reviewable vacancy."
            )
            st.dataframe(gaps(ranked), hide_index=True)
    with tabs[7]:
        if visible(7):
            runs(db, cfg, runs_list, busy)
    with tabs[8]:
        if visible(8):
            st.caption(
                f"SQLite · {cfg.jobegal_db.name} · Local use only · No connectivity checks"
            )
            st.dataframe(list(readiness(db, configure(cfg, p))), hide_index=True)
            st.dataframe(list(registry(db, cfg)), hide_index=True)
            st.json(
                dict(
                    profile=p.model_dump(),
                    paths=cfg.vacancy_paths,
                    grants={
                        k: dict(
                            period=v.period,
                            available=v.available,
                            expires=str(v.expires_at),
                        )
                        for k, v in cfg.free_grants.items()
                    },
                ),
                expanded=False,
            )
            st.dataframe(report(db, "usage", p), hide_index=True)
            kind = st.selectbox("Local report", KINDS)
            if versions or kind not in ("recommendations", "gaps"):
                key = (
                    selected
                    if kind in ("recommendations", "gaps", "coverage")
                    else None
                )
                st.caption(f"Run {key}" if key else "Database report")
                data = report(db, kind, view, key)
                for fmt in ("csv", "json"):
                    st.download_button(
                        f"Download {fmt.upper()}", encode(data, fmt), f"{kind}.{fmt}"
                    )


try:
    settings = Settings()
    engine = make_engine(settings)
    try:
        with Session(engine, expire_on_commit=False) as db:
            draw(engine, settings, db)
    finally:
        engine.dispose()
except Exception:
    st.error(
        "Cannot load selection. Check the database, migration, active worker and profile."
    )
