import json

import streamlit as st
from filelock import FileLock, Timeout
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from jobegal.models import Profile, Revision

from .profiles import LIMIT, Candidate, Preferences, correct, import_cv, remove
from .report import export, gaps, recommend
from .runner import run


def manage(db):
    # Rotate input widgets after deletion so a rerun cannot reuse private content.
    generation = st.session_state.get("candidate_generation", 0)
    with st.expander("Candidate profiles and CV versions"):
        name = st.text_input(
            "Profile name", max_chars=80, key=f"candidate_name_{generation}"
        )
        label = st.text_input(
            "Label", max_chars=100, key=f"candidate_label_{generation}"
        )
        upload = st.file_uploader(
            "Private CV",
            key=f"candidate_upload_{generation}",
            type=["pdf", "docx", "json", "txt"],
        )
        if st.button("Import CV", disabled=not (upload and name)):
            if upload.size > LIMIT:
                raise ValueError
            v = import_cv(db, name, upload.name, upload.getvalue(), label=label)
            st.success(f"Saved or reused version {v.id}")
        versions = db.execute(
            select(Profile, Revision).join(Revision).order_by(Revision.id.desc())
        ).all()
        lookup = {v.id: (p, v) for p, v in versions}
        names = {
            v.id: f"{v.id} · {p.name} · {p.label} · v{v.number}"
            + (" (archived)" if p.archived else "")
            for p, v in versions
        }
        key = st.selectbox(
            "View or correct version",
            [None, *lookup],
            format_func=lambda k: names.get(k, "Manual profile"),
        )
        fields = Candidate().model_dump()
        prefs = Preferences().model_dump()
        if key:
            p, v = lookup[key]
            fields = json.loads(v.content)["fields"]
            prefs = json.loads(v.preferences)
            st.json(json.loads(v.content), expanded=False)
            if st.button("Activate profile" if p.archived else "Archive profile"):
                p.archived = not p.archived
                db.commit()
                st.rerun()
            if st.checkbox(
                "Delete this profile, all its versions and match history",
                key=f"remove{key}",
            ) and st.button("Confirm deletion"):
                remove(db, p.id)
                db.commit()
                st.session_state["candidate_generation"] = generation + 1
                st.rerun()
        edited = st.text_area(
            "Profile fields (JSON)",
            json.dumps(fields, indent=2),
            key=f"fields{generation}_{key}",
        )
        preferences = st.text_area(
            "Preferences (JSON)",
            json.dumps(prefs, indent=2),
            key=f"prefs{generation}_{key}",
        )
        if st.button("Save new version"):
            correct(
                db,
                p.name if key else name,
                json.loads(edited),
                json.loads(preferences),
                label,
            )
            db.commit()
            st.rerun()
    return {k: names[k] for k, (p, v) in lookup.items() if not p.archived}


def results(rows, prefix=""):
    with st.expander("Filter matches"):
        minimum = st.slider("Minimum match score", 0, 100, 0, key=prefix + "score")
        rows = [r for r in rows if r["score"] >= minimum]
        for key in ["category", "title", "location", "employer", "status"]:
            choice = st.multiselect(
                "Match filter · " + key,
                sorted({r[key] for r in rows if r[key]}),
                key=prefix + key,
            )
            if choice:
                rows = [r for r in rows if r[key] in choice]
        best = st.multiselect(
            "Recommended CV IDs",
            sorted({v for r in rows for v in r["versions"]}),
            key=prefix + "best",
        )
        if best:
            rows = [r for r in rows if set(best) & set(r["versions"])]
        missing = st.text_input("Required skill gap", key=prefix + "missing").casefold()
        if missing:
            rows = [
                r
                for r in rows
                if any(
                    g["kind"] == "required" and missing in g["skill"].casefold()
                    for g in r["comparisons"][r["versions"][0]]["gaps"]
                )
            ]
    if not rows:
        st.caption("No current results for this selection. Run matching after changes.")
        return
    st.dataframe(
        [
            {
                k: v
                for k, v in r.items()
                if k not in {"requirements", "comparisons", "differences"}
            }
            for r in rows
        ],
        hide_index=True,
        column_order=[
            "rank",
            "title",
            "employer",
            "location",
            "score",
            "coverage",
            "versions",
            "application_url",
            "status",
            "matched_required",
            "missing_skills",
            "experience",
            "location_fit",
            "warnings",
            "last_verified",
        ],
        column_config={
            "application_url": st.column_config.LinkColumn(
                "Application", display_text="Open"
            ),
            "versions": "CVs",
            "score": "Fit",
            "coverage": "Coverage",
            "rank": "Rank",
        },
    )
    key = st.selectbox(
        "Compare scores and evidence" if not prefix else "Recommendation evidence",
        range(len(rows)),
        format_func=lambda i: f"{rows[i]['job']} · {rows[i]['title']}",
    )
    st.text(rows[key]["explanation"])
    st.caption("Component point differences relative to the recommended version")
    st.json(rows[key]["differences"])
    st.json(rows[key]["comparisons"])
    st.json(rows[key]["requirements"], expanded=False)
    st.write("Recurring skill gaps · top CV per non-excluded vacancy")
    st.dataframe(gaps(rows), hide_index=True)
    for fmt in ("csv", "json"):
        st.download_button(
            "Export " + fmt.upper(),
            export(rows, fmt),
            "matches." + fmt,
            key=prefix + fmt,
        )


def show(engine, cfg):
    st.subheader("Private CV matching")
    st.caption(
        "Offline heuristic compatibility. Coverage measures available evidence. Only upload to a private instance you control."
    )
    try:
        with (
            FileLock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
            Session(engine, expire_on_commit=False) as db,
            db.begin(),
        ):
            names = manage(db)
        if not names:
            return
        selected = st.multiselect(
            "Choose CV versions", list(names), format_func=names.get
        )
        if not selected:
            return
        if st.button("Match selected CVs offline"):
            result = run(cfg, "maximum", versions=selected)
            st.text(str(result))
        with Session(engine) as db:
            results(recommend(db, selected))
    except (Timeout, ValueError, SQLAlchemyError, OSError, RecursionError):
        st.error(
            "Cannot process selection. Check size, profile fields and preferences. Scanned or encrypted PDFs need a text copy."
        )
