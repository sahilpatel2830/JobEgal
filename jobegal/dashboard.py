import streamlit as st
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.discovery.report import report
from jobegal.intelligence.report import report as intelligence_report
from jobegal.logging_config import application_logger
from jobegal.matching.dashboard import show as show_matching
from jobegal.models import Company, Job, ScanHistory
from jobegal.vacancies.report import report as vacancies_report
from jobegal.vacancies.report import show as show_vacancies
from jobegal.verification.report import show as show_verification

st.set_page_config(page_title="JobEgal", page_icon="🔎")
st.title("JobEgal")
st.caption("Personal job discovery  ·  Phase 6")
settings = Settings()
engine = make_engine(settings)
try:
    with engine.connect() as conn:
        counts = [
            conn.scalar(select(func.count()).select_from(model))
            for model in (Company, Job, ScanHistory)
        ]
        with Session(conn) as db:
            tables, remaining = report(db, settings.budget_usd)
            research = intelligence_report(db, settings.intelligence)
            vacancies = vacancies_report(db)
except SQLAlchemyError:
    application_logger().warning("dashboard.database_unavailable")
    st.error("Cannot load the database. Check JOBEGAL_DB and run alembic upgrade head.")
else:
    for col, label, value in zip(
        st.columns(3), ("Employers", "Jobs", "Scans"), counts, strict=True
    ):
        col.metric(label, value, border=True)
    if not any(counts):
        st.info("No records yet. Start an on-demand discovery run from the CLI.")
    st.write(f"Remaining monthly budget · USD {remaining:,.2f}")
    st.subheader("Employer intelligence")
    st.caption(
        "Research priorities reflect public signals. They do not confirm open vacancies or measure CV fit."
    )
    view = st.selectbox("Intelligence view", list(research))
    if research[view]:
        st.dataframe(research[view], hide_index=True)
    else:
        st.caption("No observations for this view.")
    show_vacancies(vacancies)
    show_verification(engine, settings)
    show_matching(engine, settings)
    st.subheader("Discovery and usage")
    for tab, (label, rows) in zip(st.tabs(list(tables)), tables.items(), strict=True):
        with tab:
            if rows:
                st.dataframe(rows, hide_index=True)
            else:
                st.caption("No records")
finally:
    engine.dispose()
st.subheader("Search profile")
st.write("Ahmedabad · Gandhinagar · GIFT City · Remote India")
st.write("Software engineering and AI · Around 3 years of experience")
st.caption(
    "Python · Django · FastAPI · PostgreSQL · AI/ML · Generative AI · LangChain · LangGraph · RAG · LLM integrations"
)
st.divider()
st.write(f"Configured budget · USD {settings.budget_usd:,.2f}")
st.caption("On demand only · Paid requests blocked")
