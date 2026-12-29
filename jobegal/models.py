from datetime import date, datetime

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
    tenant: Mapped[str | None]
    ownership: Mapped[str | None]
    last_checked: Mapped[datetime | None]
    __tablename__ = "career_pages"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    url: Mapped[str]
    ats: Mapped[str | None]
    __table_args__ = (
        UniqueConstraint("company_id", "url"),
        UniqueConstraint("company_id", "id"),
    )


class Job(Evidence):
    identity: Mapped[str | None]
    platform: Mapped[str | None] = mapped_column(index=True)
    external_id: Mapped[str | None] = mapped_column(index=True)
    requisition: Mapped[str | None]
    normalized_title: Mapped[str | None] = mapped_column(index=True)
    normalized_location: Mapped[str | None] = mapped_column(index=True)
    application_url: Mapped[str | None]
    posting_url: Mapped[str | None]
    last_seen: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default="unknown")
    details: Mapped[str | None]
    __tablename__ = "jobs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    career_page_id: Mapped[int | None]
    title: Mapped[str]
    location: Mapped[str] = mapped_column(index=True)
    description: Mapped[str | None]
    url: Mapped[str]
    __table_args__ = (
        Index("ux_job_identity", "company_id", "identity", unique=True),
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


class HiringSignal(Record):
    __tablename__ = "hiring_signals"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    category: Mapped[str] = mapped_column(index=True)
    title: Mapped[str]
    fingerprint: Mapped[str]
    summary: Mapped[str]
    geography: Mapped[str | None]
    technologies: Mapped[str]
    __table_args__ = (UniqueConstraint("company_id", "category", "fingerprint"),)


class IntelligenceScan(Record):
    __tablename__ = "intelligence_scan_history"
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"), unique=True)
    mode: Mapped[str]
    progress: Mapped[int]
    total: Mapped[int]
    errors: Mapped[str]


class SignalSource(Evidence):
    __tablename__ = "signal_sources"
    signal_id: Mapped[int] = mapped_column(ForeignKey("hiring_signals.id"), index=True)
    intelligence_scan_id: Mapped[int] = mapped_column(
        ForeignKey("intelligence_scan_history.id"), index=True
    )
    source_type: Mapped[str]
    published: Mapped[date | None]
    review_on: Mapped[date] = mapped_column(index=True)
    confidence: Mapped[int]
    reason: Mapped[str]
    channel: Mapped[str]
    __table_args__ = (
        UniqueConstraint("signal_id", "source_url", "intelligence_scan_id"),
        CheckConstraint("confidence between 0 and 100"),
    )


class CompanyIntelligence(Record):
    __tablename__ = "company_intelligence"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), unique=True)
    score: Mapped[int | None] = mapped_column(index=True)
    priority: Mapped[str]
    explanation: Mapped[str]
    assessed_on: Mapped[date]
    __table_args__ = (CheckConstraint("score between 0 and 100"),)


class VacancyScan(Record):
    __tablename__ = "vacancy_scans"
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"), unique=True)
    mode: Mapped[str]
    visited: Mapped[int]
    extracted: Mapped[int]
    skipped: Mapped[int]
    complete: Mapped[bool]


class Extraction(Record):
    origin: Mapped[str | None]
    observed_at: Mapped[datetime | None]
    __tablename__ = "vacancy_extractions"
    run_id: Mapped[int] = mapped_column(ForeignKey("vacancy_scans.id"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    portal_id: Mapped[int | None] = mapped_column(ForeignKey("career_pages.id"))
    step: Mapped[int]
    url: Mapped[str]
    method: Mapped[str]
    reported: Mapped[int | None]
    extracted: Mapped[int]
    skipped: Mapped[int]
    issues: Mapped[str]
    complete: Mapped[bool]
    digest: Mapped[str | None]
    __table_args__ = (UniqueConstraint("run_id", "step"),)


class VacancyObservation(Record):
    __tablename__ = "vacancy_observations"
    extraction_id: Mapped[int] = mapped_column(ForeignKey("vacancy_extractions.id"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    evidence: Mapped[str]
    __table_args__ = (UniqueConstraint("extraction_id", "job_id"),)


class PublicRequest(Record):
    __tablename__ = "public_requests"
    run_id: Mapped[int] = mapped_column(ForeignKey("vacancy_scans.id"), index=True)
    host: Mapped[str] = mapped_column(index=True)
    cache_key: Mapped[str] = mapped_column(index=True)
    outcome: Mapped[str]
    media: Mapped[str | None]
    content: Mapped[bytes | None]
    retry_after: Mapped[datetime | None]


class Verification(Record):
    __tablename__ = "job_verifications"
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    previous: Mapped[str]
    state: Mapped[str] = mapped_column(index=True)
    score: Mapped[int]
    evidence: Mapped[str]
    listed_at: Mapped[datetime | None]
    due: Mapped[datetime | None] = mapped_column(index=True)
    __table_args__ = (
        UniqueConstraint("scan_id", "job_id"),
        CheckConstraint("score BETWEEN 0 AND 100"),
    )


class Pair(Record):
    __tablename__ = "duplicate_pairs"
    left_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    right_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    level: Mapped[str] = mapped_column(index=True)
    reasons: Mapped[str]
    review: Mapped[str | None]
    __table_args__ = (
        UniqueConstraint("left_id", "right_id"),
        CheckConstraint("left_id < right_id"),
    )


class Membership(Record):
    __tablename__ = "canonical_members"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    canonical_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    reason: Mapped[str]


class Profile(Record):
    __tablename__ = "candidate_profiles"
    name: Mapped[str] = mapped_column(unique=True)
    label: Mapped[str]
    archived: Mapped[bool] = mapped_column(default=False, index=True)


class Revision(Record):
    __tablename__ = "cv_versions"
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    digest: Mapped[str] = mapped_column(index=True)
    content: Mapped[str]
    preferences: Mapped[str]
    kind: Mapped[str]
    __table_args__ = (UniqueConstraint("profile_id", "number"),)


class Requirements(Record):
    __tablename__ = "job_requirements"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    fingerprint: Mapped[str] = mapped_column(unique=True)
    content: Mapped[str]


class Assessment(Record):
    __tablename__ = "match_history"
    revision_id: Mapped[int] = mapped_column(
        ForeignKey("cv_versions.id", ondelete="CASCADE"), index=True
    )
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey("job_requirements.id"), index=True
    )
    match_id: Mapped[int] = mapped_column(
        ForeignKey("job_matches.id", ondelete="CASCADE"), unique=True
    )
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"), index=True)
    config: Mapped[str]
    coverage: Mapped[int]
    __table_args__ = (UniqueConstraint("revision_id", "requirement_id", "config"),)


class Stage(Record):
    __tablename__ = "workflow_stages"
    parent_id: Mapped[int] = mapped_column(ForeignKey("scan_history.id"))
    name: Mapped[str]
    child_key: Mapped[str] = mapped_column(unique=True)
    scan_id: Mapped[int | None] = mapped_column(
        ForeignKey("scan_history.id"), unique=True
    )
    status: Mapped[str] = mapped_column(index=True)
    started: Mapped[datetime | None]
    finished: Mapped[datetime | None]
    summary: Mapped[str]
    __table_args__ = (UniqueConstraint("parent_id", "name"),)


class Tracking(Record):
    __tablename__ = "personal_tracking"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    state: Mapped[str] = mapped_column(index=True)
    notes: Mapped[str]
