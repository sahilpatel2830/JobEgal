"""Isolated SQLite and simulated providers only."""

import json
import socket
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import httpx
import pytest
from alembic import command
from alembic.config import Config
from filelock import Timeout
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.__main__ import main
from jobegal.config import FreeGrant, Settings
from jobegal.db import make_engine
from jobegal.matching.compensation import salary_check
from jobegal.matching.profiles import Preferences, correct, remove
from jobegal.matching.requirements import extract_requirements
from jobegal.models import (
    ApiUsage,
    Company,
    CompanyIntelligence,
    Membership,
    ScanHistory,
    Tracking,
)
from jobegal.workflow import engine as flow
from jobegal.workflow.maintenance import backup, doctor, restore
from jobegal.workflow.profile import STAGES, Bundle, Profile, load
from jobegal.workflow.reports import encode, readiness, registry, report, track


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in Settings.model_fields:
        monkeypatch.delenv(k.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "workflow.sqlite"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("network"))
    command.upgrade(Config("alembic.ini"), "head")
    c = Settings(_env_file=None, tinyfish_api_key="private-token")
    c._sandbox = True
    return c


@pytest.fixture
def db(cfg):
    with Session(make_engine(cfg)) as db:
        yield db


def bundle(
    db,
    group="enterprise",
    body="Python Developer 123 <form><input type=file><button>Apply</button></form>",
):
    d = json.loads(Path("examples/offline.json").read_text())
    for i, c in enumerate(d.pop("candidates")):
        correct(db, str(i), c["fields"], c.get("preferences", {}))
    db.commit()
    d["discovery"][0]["group"] = group
    if group != "enterprise":
        d["discovery"][0]["text"] = (
            "Banking GCC" if group == "GCC" else "Software"
        ) + " Python team in Ahmedabad"
    d["verification"] = [
        dict(
            job_id=1,
            url="https://example.com/apply/123",
            content=body,
            observed_at=datetime.now(UTC) - timedelta(minutes=2),
        )
    ]
    return Bundle.model_validate(d)


@pytest.mark.parametrize(
    "mode,group", [("quick", "IT"), ("deep", "enterprise"), ("maximum", "GCC")]
)
def test_chain(cfg, db, mode, group):
    r = flow.execute(cfg, mode, Profile(), bundle=bundle(db, group))
    assert r["status"] == "completed", r["stages"]
    assert tuple(s["stage"] for s in r["stages"]) == STAGES
    assert db.get(Company, 1).verification_status == "corroborated"
    assert (
        db.scalar(select(CompanyIntelligence.company_id)) == 1
        and r["stages"][5]["computed"] == 2
    )
    row = report(db, "recommendations", Profile())[0]
    assert row["category"] == "Actionable" and row["application_url"], row
    assert flow.execute(cfg, key=r["run_id"]) == r
    assert not db.scalar(select(ApiUsage))
    assert any(x["last_observation"] for x in registry(db, cfg))
    correct(db, "0", dict(skills=["Python"]), {})
    db.commit()
    assert not report(db, "recommendations", Profile())


def test_closed_tracking(cfg, db):
    flow.execute(
        cfg,
        "maximum",
        Profile(),
        bundle=bundle(db, body="Python Developer 123 position closed"),
    )
    row = report(db, "recommendations", Profile())[0]
    assert not row["application_url"] and row["category"] == "Excluded"
    track(db, 1, "Interview scheduled", "private marker")
    member = Membership(job_id=1, canonical_id=1, reason="fixture")
    db.add(member)
    db.commit()
    db.delete(member)
    db.commit()
    assert db.scalar(select(Tracking)).notes == "private marker"
    assert "private marker" not in encode(
        report(db, "recommendations", Profile()), "json"
    )


def test_preview(cfg, db):
    with flow.mutex(cfg), pytest.raises(Timeout):
        flow.execute(cfg, "quick")
    with pytest.raises(ValueError):
        flow.execute(cfg, "quick", Profile(versions=[999]))
    assert flow.execute(cfg, "maximum", dry=True)["stages"] == STAGES
    assert not db.scalar(select(ScanHistory))
    with pytest.raises(ValueError):
        flow.execute(Settings(_env_file=None), "quick", Profile(), bundle=Bundle())


def test_crash_resume(cfg, db, monkeypatch):
    original = flow.Worker.dispatch

    def fail(self, s):
        if s.name == "intelligence":
            raise SystemExit
        return original(self, s)

    monkeypatch.setattr(flow.Worker, "dispatch", fail)
    with pytest.raises(SystemExit):
        flow.execute(cfg, "quick")
    flow.recover(db, cfg)
    run = db.scalar(select(ScanHistory).filter_by(module="workflow"))
    assert run.status == "interrupted"
    first = flow.history(db, run.run_key)["stages"][0]["checkpoint"]
    monkeypatch.setattr(flow.Worker, "dispatch", original)
    resumed = flow.execute(cfg, key=run.run_key)
    assert (
        resumed["status"] == "partial" and resumed["stages"][0]["checkpoint"] == first
    )


@pytest.mark.parametrize("action", ["pause", "cancel"])
def test_worker(cfg, db, monkeypatch, action):
    start, release = Event(), Event()
    original = flow.Worker.dispatch

    def wait(self, s):
        start.set()
        release.wait(5)
        self.poll()
        return original(self, s)

    monkeypatch.setattr(flow.Worker, "dispatch", wait)
    key = flow.launch(cfg, "quick", Profile())
    assert start.wait(3)
    try:
        with pytest.raises(ValueError):
            flow.launch(cfg, "quick", Profile())
        flow.control(db, key, action)
    finally:
        release.set()
    for _ in range(100):
        db.expire_all()
        status = flow.history(db, key)["status"]
        if status in ("paused", "cancelled"):
            break
        time.sleep(0.04)
    assert status == ("paused" if action == "pause" else "cancelled")
    if action == "pause":
        assert flow.control(db, key, "cancel")["status"] == "cancelled"
    assert flow.execute(cfg, key=key)["status"] == "cancelled"


def test_failed_dependency(cfg, db, monkeypatch):
    original = flow.research

    def bad(*a, **kw):
        raise RuntimeError("sensitive")

    monkeypatch.setattr(flow, "research", bad)
    r = flow.execute(cfg, "maximum", Profile(), bundle=bundle(db))
    assert r["status"] == "failed" and r["stages"][2]["status"] == "pending"
    assert "sensitive" not in str(r)
    monkeypatch.setattr(flow, "research", original)
    assert flow.execute(cfg, key=r["run_id"])["status"] == "partial"


@pytest.mark.parametrize("failure", ["timeout", "quota", "auth", "cap", "ok"])
def test_dispatch(cfg, db, monkeypatch, failure):
    t = datetime.now(UTC)
    cfg.tinysearch_enabled = True
    cfg.free_grants = {
        "tinyfish": FreeGrant(
            account="fixture",
            confirmed_at=t,
            expires_at=t + timedelta(hours=1),
            hard_free_cap=True,
            available=0 if failure == "quota" else 10,
            max_credits={"search": 1},
            price_usd=0,
        )
    }
    calls = []

    async def send(self, request, **kw):
        calls.append(request.url.host)
        if failure == "timeout":
            raise httpx.ReadTimeout("uncertain")
        return httpx.Response(
            401 if failure == "auth" else 200, request=request, json={"results": []}
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    db.add(
        Company(name="Example", domain="example.com", source_url="https://example.com")
    )
    db.commit()
    p = Profile(
        offline=False,
        api=1 if failure == "ok" else 5,
        providers=["tinysearch"],
        provider_limits={"tinyfish": 1 if failure == "cap" else 5},
    )
    r = flow.execute(cfg, "quick", p)
    assert len(calls) == (0 if failure == "quota" else 1), r["stages"]
    assert r["status"] == "partial" and r["stages"][1]["processed"] >= 1
    assert db.scalar(select(func.count()).select_from(ApiUsage)) == len(calls)
    assert not db.scalar(select(func.sum(ApiUsage.cost_usd_micros)))
    assert "private-token" not in str(r) + str(list(readiness(db, cfg)))
    if failure == "timeout":
        assert db.scalar(select(ApiUsage.outcome)) == "uncertain"


def test_restore(cfg):
    flow.execute(cfg, "quick")
    assert doctor(cfg, Profile())["dashboard"]
    path = backup(cfg, 1)
    with pytest.raises(ValueError):
        restore(cfg, path, True)
    new = cfg.model_copy(
        update={"jobegal_db": cfg.jobegal_db.with_name("restored.sqlite")}
    )
    with pytest.raises(ValueError):
        restore(new, path, False)
    restore(new, path, True)
    with Session(make_engine(new)) as other:
        assert other.scalar(select(ScanHistory.id))
    backup(cfg, 1)
    assert not Path(path).exists()


@pytest.mark.parametrize(
    "invalid",
    [
        dict(concurrency=2),
        dict(jobs=0),
        dict(api=-1),
        dict(strategies=["other"]),
        dict(providers=["gemini"]),
        dict(tinyfish_api_key="x"),
        dict(minimum=102),
    ],
)
def test_validation(invalid):
    with pytest.raises(ValueError):
        Profile(**invalid)


def test_cli(cfg, db, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["jobegal", "scan", "deep", "--fixture", "examples/offline.json"]
    )
    main()
    r = json.loads(capsys.readouterr().out)
    assert r["synthetic"] and r["recommendations"][0]["category"] == "Review"
    assert not db.scalar(select(Company))
    assert load("examples/search.json").minimum == 70


def test_redaction_dashboard(cfg, db):
    r = flow.execute(cfg, "maximum", Profile(), bundle=bundle(db))
    app = AppTest.from_file("../jobegal/dashboard.py").run(timeout=30)
    assert not app.error and not app.exception and len(app.tabs) >= 9
    remove(db, 1)
    db.commit()
    assert flow.history(db, r["run_id"])["status"] == "redacted"


def test_export_rules():
    assert "'\ufeff =SUM" in encode([dict(name="\ufeff =SUM(B2)")], "csv")
    p = Preferences(
        annualize_salary=True,
        minimum_salary=1200000,
        salary_period="annual",
        salary_basis="gross",
        currency="INR",
    )
    pay = dict(period="monthly", basis="gross", currency="INR", max=99000)
    assert salary_check(pay, p) == "below"
    assert salary_check(pay | dict(max=100000), p) == "compatible"
    for change in [dict(period="hourly"), dict(basis="ctc"), dict(currency="USD")]:
        assert salary_check(pay | change, p) == "incomparable"
    assert extract_requirements(
        dict(title="Engineer", required="Python or Django and AWS")
    )["unresolved"]


def test_cluster_conflict(cfg, db):
    from jobegal.models import Job
    from jobegal.verification.report import canonical_vacancies

    evidence = bundle(db)
    flow.execute(cfg, "maximum", Profile(), bundle=evidence)
    a = db.get(Job, 1)
    a.requisition = "R123"
    other = "https://example.com/jobs/123"
    db.add(
        Job(
            company_id=1,
            title=a.title,
            location=a.location,
            description=a.description,
            url=other,
            source_url=other,
            posting_url=other,
            requisition=a.requisition,
            external_id=a.external_id,
            details=a.details,
        )
    )
    db.commit()
    doc = evidence.verification[0].model_copy(
        update=dict(job_id=2, url=other, content="Python Developer 123 position closed")
    )
    r = flow.execute(cfg, "maximum", Profile(), bundle=Bundle(verification=[doc]))
    assert r["stages"][-1]["canonical"] == 1
    (row,) = canonical_vacancies(db)
    assert set(row["member_ids"]) == {1, 2}
    assert row["status"] == "conflicting evidence" and not row["application_url"]
    assert len(row["sources"]) == 2
    assert not report(db, "recommendations", Profile())[0]["application_url"]


def test_child_isolation(cfg, db):
    import asyncio

    from jobegal.discovery.runner import run

    r = flow.execute(cfg, "quick")
    with pytest.raises(ValueError):
        asyncio.run(run(cfg, "resume", run_id=r["stages"][0]["checkpoint"]))
    with pytest.raises(ValueError):
        flow.execute(cfg, "deep", Profile(roles=["private-token"]))
    cfg.paid_api_enabled = True
    with pytest.raises(ValueError):
        flow.execute(cfg, "quick")


def test_explicit_ceiling():
    from jobegal.matching.profiles import Candidate, normalize
    from jobegal.matching.score import match

    row = dict(
        employer="Example",
        title="Backend Engineer",
        description="At most 2 years of Python experience",
    )
    x = match(
        normalize(Candidate(technology_years={"Python": 4})),
        extract_requirements(row),
        row,
        Preferences(),
    )
    assert any("upper bound" in w for w in x["mandatory_warnings"])


def test_exports(cfg, db):
    from jobegal.workflow.reports import KINDS

    flow.execute(cfg, "maximum", Profile(), bundle=bundle(db))
    for kind in KINDS:
        for fmt in ("csv", "json"):
            text = encode(report(db, kind, Profile()), fmt)
            assert "private-token" not in text and "projects" not in text
