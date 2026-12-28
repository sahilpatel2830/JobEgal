"""One explicit run holds the existing writer lock, including across stage boundaries."""

import asyncio
import json
import time
from collections import Counter
from threading import Thread
from uuid import uuid4

from filelock import FileLock, Timeout
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.discovery.providers import now
from jobegal.discovery.runner import run as discover
from jobegal.intelligence.runner import run as research
from jobegal.matching.report import recommend
from jobegal.matching.runner import run as match
from jobegal.matching.runner import selection
from jobegal.models import (
    ApiUsage,
    Company,
    Extraction,
    Job,
    Membership,
    Pair,
    PublicRequest,
    ScanHistory,
    Stage,
    VacancyScan,
)
from jobegal.models import Profile as CandidateProfile
from jobegal.vacancies.runner import run as extract
from jobegal.verification.lifecycle import ACTIVE
from jobegal.verification.runner import run as verify

from .context import active
from .profile import STAGES, Bundle, Limits, Profile, configure

MODULE = "workflow"


def mutex(cfg):
    return FileLock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0)


def lookup(db, key):
    return db.scalars(select(ScanHistory).filter_by(module=MODULE, run_key=key)).one()


def steps(db, parent):
    return db.scalars(
        select(Stage).filter_by(parent_id=parent).order_by(Stage.id)
    ).all()


def child(db, stage):
    return db.scalar(select(ScanHistory).filter_by(run_key=stage.child_key))


def history(db, key):
    row = lookup(db, key)
    result = []
    for s in steps(db, row.id):
        c = child(db, s)
        detail = json.loads(c.checkpoint or "{}") if c else {}
        cursor = detail.get("cursor", detail.get("index"))
        if c and cursor is None:
            cursor = db.scalar(select(VacancyScan.visited).filter_by(scan_id=c.id))
        result.append(
            dict(
                stage=s.name,
                status=s.status,
                checkpoint=c.run_key if c else None,
                started=s.started,
                finished=s.finished,
                cursor=cursor,
                total=len(detail.get("tasks", detail.get("ids", []))) if c else None,
            )
            | json.loads(s.summary)
        )
    return dict(
        run_id=key,
        status=row.status,
        started=row.created_at,
        finished=row.finished_at,
        **json.loads(row.checkpoint),
        stages=result,
        usage=dict(zip(("api", "http"), usage(db, row.id), strict=True)),
    )


def recover(db, cfg):
    try:
        with mutex(cfg):
            db.execute(
                update(ScanHistory)
                .where(ScanHistory.module == MODULE, ScanHistory.status == "cancelling")
                .values(status="cancelled", finished_at=now())
            )
            db.execute(
                update(ScanHistory)
                .where(
                    ScanHistory.module == MODULE,
                    ScanHistory.status.in_(["running", "pausing"]),
                )
                .values(status="interrupted")
            )
            db.commit()
    except Timeout:
        pass


def control(db, key, action):
    if action not in ("pause", "cancel"):
        raise ValueError
    status = "pausing" if action == "pause" else "cancelling"
    changed = db.execute(
        update(ScanHistory)
        .where(
            ScanHistory.module == MODULE,
            ScanHistory.run_key == key,
            ScanHistory.status.in_(["running", "pausing"]),
        )
        .values(status=status)
    ).rowcount
    if not changed and action == "cancel":
        db.execute(
            update(ScanHistory)
            .where(
                ScanHistory.module == MODULE,
                ScanHistory.run_key == key,
                ScanHistory.status.in_(["paused", "interrupted", "pending"]),
            )
            .values(status="cancelled", finished_at=now())
        )
    db.commit()
    return history(db, key)


def prepare(db, cfg, p, mode, dry=False):
    if mode not in ("quick", "deep", "maximum"):
        raise ValueError
    configure(cfg, p)
    # A profile is public run metadata. Reject accidental credential copies.
    text = p.model_dump_json()
    for field in type(cfg).model_fields:
        secret = getattr(cfg, field)
        if (
            field.endswith("_api_key")
            and secret
            and len(secret.get_secret_value()) >= 6
            and secret.get_secret_value() in text
        ):
            raise ValueError("Private credential in profile")
    if p.versions or db.scalar(select(CandidateProfile.id).filter_by(archived=False)):
        p = p.model_copy(update={"versions": [v.id for v in selection(db, p.versions)]})
    data = dict(mode=mode, profile=p.model_dump())
    if dry:
        return dict(**data, stages=STAGES)
    run = ScanHistory(
        module=MODULE,
        run_key=uuid4().hex,
        status="pending",
        checkpoint=json.dumps(data),
    )
    db.add(run)
    db.flush()
    for name in STAGES:
        db.add(
            Stage(
                parent_id=run.id,
                name=name,
                child_key=uuid4().hex,
                status="pending",
                summary="{}",
            )
        )
    db.commit()
    return run.run_key


def usage(db, parent):
    ids = (
        select(ScanHistory.id)
        .join(Stage, Stage.child_key == ScanHistory.run_key)
        .where(Stage.parent_id == parent)
    )
    return (
        db.scalar(
            select(func.count()).select_from(ApiUsage).where(ApiUsage.scan_id.in_(ids))
        ),
        db.scalar(
            select(func.count())
            .select_from(PublicRequest)
            .join(VacancyScan)
            .where(VacancyScan.scan_id.in_(ids))
        ),
    )


class Worker:
    def __init__(self, db, cfg, key, lock, bundle):
        self.db, self.lock, self.bundle = db, lock, bundle or Bundle()
        self.run = lookup(db, key)
        self.parent = self.run.id
        snapshot = json.loads(self.run.checkpoint)
        self.mode = snapshot["mode"]
        self.profile = p = Profile.model_validate(snapshot["profile"])
        self.cfg = configure(cfg, p)
        self.ids = None
        self.next_poll = 0
        self.deadline = time.monotonic() + p.seconds
        self.stage_deadline = self.deadline

    def poll(self):
        if time.monotonic() >= self.stage_deadline:
            raise TimeoutError
        if time.monotonic() >= self.next_poll:
            self.next_poll = time.monotonic() + 0.2
            with Session(self.db.get_bind()) as reader:
                if (
                    reader.scalar(
                        select(ScanHistory.status).where(ScanHistory.id == self.parent)
                    )
                    != "running"
                ):
                    raise TimeoutError

    def dispatch(self, s):
        db, p, cfg, b = self.db, self.profile, self.cfg, self.bundle
        self.key = s.child_key
        name = s.name
        cap = p.limits.get(name, Limits())
        api, http = usage(db, self.parent)
        calls = min(p.api - api, cap.api if cap.api is not None else p.api)
        direct = min(p.http - http, cap.http if cap.http is not None else p.http)
        duration = min(cap.seconds or p.seconds, self.deadline - time.monotonic())
        if duration <= 0:
            raise TimeoutError
        self.stage_deadline = time.monotonic() + duration
        c = child(db, s)
        runner = {
            "discovery": discover,
            "intelligence": research,
            "vacancies": extract,
            "verification": verify,
            "deduplicate": verify,
            "matching": match,
        }.get(name)
        mode = "deduplicate" if name == "deduplicate" else self.mode
        if c:
            mode = "resume"
            args = dict(run_id=s.child_key)
        elif name == "discovery":
            args = dict(
                offline=p.offline,
                records=b.discovery,
                companies=p.employers,
                calls=calls,
            )
        elif name in ("intelligence", "vacancies"):
            if not self.ids:
                return dict(status="partial", reason="No eligible employers")
            if name == "intelligence":
                args = dict(
                    companies=self.ids,
                    offline=p.offline,
                    documents=b.intelligence,
                    limit=p.employers,
                    calls=calls,
                )
            else:
                args = dict(
                    companies=self.ids,
                    offline=p.offline,
                    records=b.vacancies,
                    max_companies=p.employers,
                    max_pages=p.pages,
                    max_jobs=p.jobs,
                    max_api_calls=calls,
                    max_http=direct,
                )
        elif name in ("verification", "deduplicate"):
            args = dict(offline=p.offline, max_jobs=p.jobs)
            if name == "verification":
                args.update(
                    records=b.verification, max_api_calls=calls, max_http=direct
                )
        elif name == "matching":
            if not p.versions:
                return dict(status="partial", reason="No selected CV")
            args = dict(versions=p.versions, limit=p.jobs, minimum_score=p.minimum)
        else:
            if name == "ranking":
                ranked = recommend(db, p.versions, p.minimum) if p.versions else []
                return dict(
                    status="complete" if p.versions else "partial",
                    matched=len(ranked),
                    **Counter(x["category"] for x in ranked),
                )
            return dict(status="complete", **counts(db))
        result = runner(cfg, mode, duration=duration, **args)
        if runner != match:
            result = asyncio.run(result)
        result.pop("candidates", None)
        checkpoint = child(db, s)
        if checkpoint and name in ("verification", "deduplicate", "matching"):
            data = json.loads(checkpoint.checkpoint)
            if (
                name == "matching"
                and data["cursor"] < len(data["ids"])
                and result["status"] == "complete"
            ):
                result["coverage"] = "vacancy limit"
            if (
                name != "matching"
                and len(data["ids"]) >= p.jobs
                and result["status"] == "complete"
            ):
                result["coverage"] = "selection at cap"

        for key in ("issues", "errors"):
            if key in result:
                problems = result[key]
                if problems:
                    result["failure_sources"] = sorted(
                        {
                            str(
                                x.get("provider") or x.get("job") or x.get("id") or name
                            )
                            if isinstance(x, dict)
                            else name
                            for x in problems
                        }
                    )[:30]
                result[key] = len(problems)
        if (
            name in ("intelligence", "vacancies")
            and len(self.ids) > p.employers
            and result["status"] == "complete"
        ):
            result["coverage"] = "employer limit"
        if name == "vacancies":
            checked = db.scalar(
                select(func.count())
                .select_from(Extraction)
                .join(VacancyScan)
                .join(ScanHistory)
                .where(ScanHistory.run_key == self.key, Extraction.complete)
            )
            result["complete_pages"] = checked
            if result["status"] != "paused" and (
                checked < result["visited"] or not checked
            ):
                result["coverage"] = "limited"
        if (
            name == "discovery"
            and result["status"] != "paused"
            and not result["processed"]
        ):
            result["coverage"] = "existing records only"
        return result

    def execute(self):
        db, row, p = self.db, self.run, self.profile
        if row.status in ("completed", "partial", "cancelled", "redacted"):
            return history(db, row.run_key)
        if row.status == "cancelling":
            row.status = "cancelled"
            row.finished_at = now()
            db.commit()
            return history(db, row.run_key)
        row.status = "running"
        row.finished_at = None
        db.commit()
        stages = steps(db, row.id)
        # Recoverable source failures have a partial child result. A hard
        # failure leaves dependent stages pending until this child resumes.
        for s in stages:
            if s.status in ("complete", "partial"):
                continue
            db.refresh(row)
            if row.status != "running" or time.monotonic() >= self.deadline:
                break
            if s.name != "discovery" and self.ids is None:
                self.ids = eligible(db, p)
            s.started = s.started or now()
            s.status = "running"
            db.commit()
            start = time.monotonic()
            try:
                result = self.dispatch(s)
            except (TimeoutError, KeyboardInterrupt):
                db.rollback()
                result = dict(status="paused")
            except Exception as exc:
                db.rollback()
                result = dict(status="failed", reason=type(exc).__name__)
            db.expire_all()
            status = result.pop("status")
            s.status = (
                status if status in ("complete", "paused", "failed") else "partial"
            )
            if s.status == "partial" or result.get("coverage"):
                result["outcome"] = status
                s.status = "partial"
            c = child(db, s)
            s.scan_id = c.id if c else None
            s.summary = json.dumps(
                dict(result, elapsed=round(time.monotonic() - start, 4))
            )
            s.finished = now() if s.status != "paused" else None
            db.commit()
            if s.status in ("paused", "failed"):
                break
        db.refresh(row)
        if row.status == "cancelling":
            row.status = "cancelled"
        elif any(s.status == "failed" for s in stages):
            row.status = "failed"
        elif row.status == "pausing" or any(
            s.status in ("paused", "pending") for s in stages
        ):
            row.status = "paused"
        else:
            row.status = (
                "partial" if any(s.status == "partial" for s in stages) else "completed"
            )
        if row.status != "paused":
            row.finished_at = now()
        db.commit()
        return history(db, row.run_key)


def eligible(db, p):
    deny = {x.casefold() for x in p.exclude}
    return [
        c.id
        for c in db.scalars(select(Company))
        if not deny.intersection({c.name.casefold(), c.domain.casefold()})
        and (
            not p.cities
            or not c.location
            or any(x.casefold() in c.location.casefold() for x in p.places)
        )
        and (
            not p.industries
            or not c.industry
            or any(i.casefold() in c.industry.casefold() for i in p.industries)
        )
    ]


def counts(db):
    def count(model, *conditions):
        return db.scalar(select(func.count()).select_from(model).where(*conditions))

    return dict(
        employers=count(Company),
        verified_employers=count(
            Company, Company.verification_status.in_(["verified", "corroborated"])
        ),
        jobs=count(Job),
        verified_jobs=count(Job, Job.verification_status.in_(ACTIVE)),
        pairs=count(Pair),
        canonical=count(Job)
        - count(Membership, Membership.job_id != Membership.canonical_id),
    )


def execute(cfg, mode=None, p=None, key=None, dry=False, bundle=None):
    if bundle and not (p and p.offline and getattr(cfg, "_sandbox", False)):
        raise ValueError("Fixtures require an isolated temporary database")
    lock = mutex(cfg)
    lock.acquire()
    engine = make_engine(cfg)
    try:
        with Session(engine, expire_on_commit=False) as db:
            if not key:
                key = prepare(db, cfg, p or Profile(), mode, dry)
                if dry:
                    return key
            worker = Worker(db, cfg, key, lock, bundle)
            token = active.set(worker)
            try:
                return worker.execute()
            finally:
                active.reset(token)
    finally:
        engine.dispose()
        lock.release()


def launch(cfg, mode=None, p=None, key=None):
    # Hand off only plain data. No Streamlit objects, requests or shell commands.
    from concurrent.futures import Future

    ready = Future()

    def target():
        engine = make_engine(cfg)
        try:
            with mutex(cfg) as lock, Session(engine, expire_on_commit=False) as db:
                run_id = key or prepare(db, cfg, p, mode)
                worker = Worker(db, cfg, run_id, lock, None)
                ready.set_result(run_id)
                token = active.set(worker)
                try:
                    worker.execute()
                finally:
                    active.reset(token)
        except Exception:
            if not ready.done():
                ready.set_exception(ValueError("Busy or invalid selection"))
        finally:
            engine.dispose()

    Thread(target=target, name="jobegal-worker", daemon=False).start()
    return ready.result()
