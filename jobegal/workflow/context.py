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
