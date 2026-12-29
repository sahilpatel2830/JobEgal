"""Per-worker hooks. Standalone runners keep their own locks and identifiers."""

from contextvars import ContextVar
from uuid import uuid4

from filelock import FileLock
from sqlalchemy import func, select

from jobegal.models import ApiUsage, ScanHistory, Stage

active = ContextVar("workflow", default=None)


def scan_key():
    ctx = active.get()
    return ctx.key if ctx else uuid4().hex


def lock(path, timeout=0):
    ctx = active.get()
    return ctx.lock if ctx else FileLock(path, timeout=timeout)


def checkpoint():
    ctx = active.get()
    if ctx:
        ctx.poll()


def cache_enabled():
    ctx = active.get()
    return not ctx or ctx.profile.cache


def provider_allowed(db, provider):
    ctx = active.get()
    if not ctx:
        return True
    checkpoint()
    stmt = (
        select(ApiUsage)
        .join(ScanHistory)
        .join(Stage, Stage.child_key == ScanHistory.run_key)
        .where(Stage.parent_id == ctx.parent, ApiUsage.provider == provider)
    )
    used = db.scalar(select(func.count()).select_from(stmt.subquery()))
    return used < ctx.profile.provider_limits.get(
        provider, ctx.profile.api
    ) and not db.scalar(
        stmt.where(
            ApiUsage.outcome.in_(["uncertain", "HTTP 401", "HTTP 402", "HTTP 403"])
        ).limit(1)
    )


def employer_scope(stmt, column):
    ctx = active.get()
    if ctx and ctx.ids is not None:
        return stmt.where(column.in_(ctx.ids))
    return stmt


def guard_resume(db, key):
    """A child may only continue under its parent's policy and shared budget."""
    ctx = active.get()
    if (not ctx or ctx.key != key) and db.scalar(
        select(Stage.id).filter_by(child_key=key)
    ):
        raise ValueError("Resume the parent workflow")


class StopSession(TimeoutError):
    """A parent control or deadline, never evidence of an unavailable site."""


class RequestLimit(Exception):
    """Unstarted request. Preserve the cursor so the user can extend its budget."""


def allowance(db, parent, key, kind, profile, cap):
    from jobegal.models import PublicRequest, VacancyScan

    stmt = (
        select(Stage.child_key)
        .join(ScanHistory, ScanHistory.run_key == Stage.child_key)
        .where(Stage.parent_id == parent)
    )
    if kind == "api":
        stmt = stmt.join(ApiUsage, ApiUsage.scan_id == ScanHistory.id)
    else:
        stmt = stmt.join(VacancyScan, VacancyScan.scan_id == ScanHistory.id).join(
            PublicRequest, PublicRequest.run_id == VacancyScan.id
        )
    ledger = stmt.subquery()
    total, used = db.execute(
        select(
            func.count(), func.count().filter(ledger.c.child_key == key)
        ).select_from(ledger)
    ).one()
    limit = getattr(cap, kind)
    left = getattr(profile, kind) - total
    return max(0, min(left, limit - used if limit is not None else left))


def before_request(db, kind):
    ctx = active.get()
    if ctx:
        ctx.poll(force=True)
        if allowance(db, ctx.parent, ctx.key, kind, ctx.profile, ctx.cap) <= 0:
            raise RequestLimit(kind)
