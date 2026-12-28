import streamlit as st
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.logging_config import application_logger
from jobegal.models import Company, Job, ScanHistory

st.set_page_config(page_title="JobEgal", page_icon="🔎")
st.title("JobEgal")
st.caption("Personal job discovery  ·  Phase 1")
settings = Settings()
engine = make_engine(settings)
try:
    with engine.connect() as conn:
        counts = [
            conn.scalar(select(func.count()).select_from(model))
            for model in (Company, Job, ScanHistory)
        ]
except SQLAlchemyError:
    application_logger().warning("dashboard.database_unavailable")
    st.error("Cannot load the database. Check JOBEGAL_DB and run alembic upgrade head.")
else:
    for col, label, value in zip(
        st.columns(3), ("Employers", "Jobs", "Scans"), counts, strict=True
    ):
        col.metric(label, value, border=True)
    if not any(counts):
        st.info("No records yet. Discovery is planned for a later phase.")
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
st.caption("On demand only · External integrations inactive")
