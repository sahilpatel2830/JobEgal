from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Record(Base):
    __abstract__ = True
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp(), onupdate=func.current_timestamp()
    )


class Evidence(Record):
    __abstract__ = True
    source_url: Mapped[str]
    verification_status: Mapped[str] = mapped_column(
        server_default="unverified", index=True
    )
    verified_at: Mapped[datetime | None]


class Company(Evidence):
    __tablename__ = "companies"
    name: Mapped[str] = mapped_column(index=True)
    domain: Mapped[str] = mapped_column(unique=True)
    industry: Mapped[str | None]
    location: Mapped[str | None] = mapped_column(index=True)


class CompanySource(Evidence):
    observations: Mapped[str | None]
    __tablename__ = "company_sources"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    channel: Mapped[str] = mapped_column(index=True)
    __table_args__ = (UniqueConstraint("company_id", "channel", "source_url"),)


class CareerPage(Evidence):
    __tablename__ = "career_pages"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    url: Mapped[str]
    ats: Mapped[str | None]
    __table_args__ = (
        UniqueConstraint("company_id", "url"),
        UniqueConstraint("company_id", "id"),
    )


class Job(Evidence):
    __tablename__ = "jobs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    career_page_id: Mapped[int | None]
    title: Mapped[str]
    location: Mapped[str] = mapped_column(index=True)
    description: Mapped[str | None]
    url: Mapped[str]
    __table_args__ = (
        UniqueConstraint("company_id", "url"),
        ForeignKeyConstraint(
            ["company_id", "career_page_id"],
            ["career_pages.company_id", "career_pages.id"],
        ),
        Index("ix_jobs_page", "career_page_id"),
    )


class JobMatch(Record):
    __tablename__ = "job_matches"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    cv_hash: Mapped[str]
    score: Mapped[int] = mapped_column(index=True)
    rationale: Mapped[str | None]
    __table_args__ = (
        UniqueConstraint("job_id", "cv_hash"),
        CheckConstraint("score BETWEEN 0 AND 100"),
    )


class ScanHistory(Record):
    __tablename__ = "scan_history"
    run_key: Mapped[str] = mapped_column(unique=True)
    module: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending")
    checkpoint: Mapped[str | None]
    finished_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_scan_module_status", "module", "status"),)


class ApiUsage(Record):
    account: Mapped[str | None]
    credits_reserved: Mapped[int] = mapped_column(server_default="0")
    credits_used: Mapped[int | None]
    outcome: Mapped[str | None]
    cache_key: Mapped[str | None] = mapped_column(index=True)
    payload: Mapped[str | None]
    retry_after: Mapped[datetime | None]
    __tablename__ = "api_usage"
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"), index=True)
    request_key: Mapped[str] = mapped_column(unique=True)
    provider: Mapped[str]
    operation: Mapped[str]
    cost_usd_micros: Mapped[int] = mapped_column(server_default="0")
    __table_args__ = (
        CheckConstraint("cost_usd_micros >= 0"),
        Index("ix_usage_provider_date", "provider", "created_at"),
    )


class DirectoryProfile(Record):
    """A public listing, never counted as an employer on its own."""

    __tablename__ = "directory_profiles"
    source_url: Mapped[str]
    name: Mapped[str]
    normalized_name: Mapped[str]
    observations: Mapped[str]
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"))
    __table_args__ = (UniqueConstraint("source_url", "normalized_name"),)
