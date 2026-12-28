"""Only isolated databases, offline documents and simulated transports."""

import asyncio
import json
from datetime import UTC, timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.discovery.providers import now
from jobegal.models import (
    CareerPage,
    Company,
    Extraction,
    Job,
    Membership,
    Pair,
    ScanHistory,
)
from jobegal.vacancies.plan import Record
from jobegal.vacancies.runner import run as discover
from jobegal.verification.duplicates import compare, review
from jobegal.verification.evidence import Document, event
from jobegal.verification.identity import authority, authorized
from jobegal.verification.lifecycle import evaluate, latest
from jobegal.verification.policy import VerificationPolicy
from jobegal.verification.report import canonical_vacancies
from jobegal.verification.runner import run

ROOT = "https://example.com/"
URL = ROOT + "jobs/X123"
TITLE = "Python Engineer"
DESC = "Develop Python APIs for pharmaceutical manufacturing with PostgreSQL and Django"
LIST = '<div class="job-detail">Python Engineer X123</div>'
FORM = LIST + '<form><input type="file"><button>Apply</button></form>'


def add(db, n, **kwargs):
    url = URL if n == 1 else ROOT + f"jobs/{n}"
    values = dict(
        id=n,
        company_id=1,
        source_url=url,
        url=url,
        posting_url=url,
        external_id="X123",
        title=TITLE,
        normalized_title=TITLE.lower(),
        description=DESC,
        location="Ahmedabad",
        last_seen=now(),
    )
    j = Job(**(values | kwargs))
    db.add(j)
    db.commit()
    return j


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "verification.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    return Settings(_env_file=None, vacancy_paths={"example.com": ["/"]})


@pytest.fixture
def db(cfg):
    with Session(make_engine(cfg), expire_on_commit=False) as session:
        for n, domain in enumerate(["example.com", "labs.example.com"], 1):
            session.add(
                Company(
                    id=n,
                    domain=domain,
                    name="Example Pharma",
                    industry="Pharma",
                    source_url="https://" + domain,
                    verification_status="corroborated",
                )
            )
        session.commit()
        add(session, 1)
        yield session


def doc(body=LIST, age=1, **kw):
    return Document(
        job_id=1,
        url=URL,
        observed_at=(now() - timedelta(hours=age)).replace(tzinfo=UTC),
        content=body,
        **kw,
    )


def check(cfg, db, *docs, mode="deep", **kwargs):
    result = asyncio.run(run(cfg, mode, records=docs, **kwargs))
    db.expire_all()
    return result


def last(db):
    return latest(db, db.get(Job, 1))


@pytest.mark.parametrize(
    "content,status,state,score",
    [
        (LIST, 200, "verified listed", 75),
        (FORM, 200, "verified application available", 100),
        ("200 OK", 200, "unverified", 45),
        ("Job not found", 200, "potentially stale", 45),
        ("Login required", 200, "temporarily inaccessible", 45),
        ("X123 position closed", 200, "explicitly closed", 45),
        (FORM, 429, "temporarily inaccessible", 45),
        (LIST, 503, "temporarily inaccessible", 45),
    ],
)
def test_decisions(cfg, db, content, status, state, score):
    result = check(cfg, db, doc(content, status=status))
    v = last(db)
    assert (v.state, v.score) == (state, score)
    assert sum(json.loads(v.evidence)["points"].values()) == score
    assert not db.get(Job, 1).verified_at and result["api"] == result["http"] == 0


@pytest.mark.parametrize("final", [ROOT + "careers", "https://wrong.org/jobs/X123"])
def test_redirect(cfg, db, final):
    check(cfg, db, doc(FORM, final_url=final))
    assert last(db).state == "unverified"


def test_ownership(cfg, db):
    j = db.get(Job, 1)
    assert not authorized(db, j, "https://labs.example.com/jobs/X123")
    j.source_url = "https://secondary.org/jobs/X123"
    cfg.verification.secondary_hosts = ["secondary.org"]
    assert authority(db, j, cfg.verification) == "secondary"
    db.commit()
    check(cfg, db, doc(FORM))
    assert last(db).state == "unverified"


def test_tenant(db):
    board = "https://jobs.lever.co/test"
    page = CareerPage(
        company_id=1,
        url=board,
        ats="lever",
        tenant="test",
        ownership="Employer navigation",
        source_url=ROOT,
    )
    db.add(page)
    db.flush()
    j = db.get(Job, 1)
    j.career_page_id = page.id
    j.platform = "lever"
    assert authorized(db, j, board + "/1/apply")
    assert not authorized(db, j, board + "2/1/apply")


def test_closure_reopen(cfg, db):
    check(cfg, db, doc("X123 job closed", age=5))
    assert last(db).due is None
    check(cfg, db, doc(age=3))
    assert last(db).state == "reopened candidate"
    check(cfg, db, doc(FORM, age=1))
    assert last(db).state == "verified application available"
    assert len(json.loads(last(db).evidence)["timeline"]) == 3


def test_expiration_conflict(cfg, db):
    j = db.get(Job, 1)
    j.details = json.dumps(dict(closing=str(now().date() - timedelta(days=2))))
    db.commit()
    check(cfg, db)
    assert last(db).state == "expired"
    check(cfg, db, doc())
    assert last(db).state == "conflicting evidence"


def test_same_time_conflict(cfg, db):
    d = doc()
    check(cfg, db, d, d.model_copy(update={"content": "X123 position closed"}))
    assert last(db).state == "conflicting evidence"


def test_old_not_expired(cfg, db):
    check(cfg, db, doc(age=400))
    assert last(db).state == "potentially stale"
    assert json.loads(last(db).evidence)["published"] is None


def test_absence_and_partial(cfg, db):
    j = db.get(Job, 1)
    for i, kind in enumerate(["listed", "partial", "absent", "absent"]):
        scan = ScanHistory(module="verification", run_key=str(i))
        db.add(scan)
        db.flush()
        evaluate(
            db,
            j,
            [event(kind, URL, now() - timedelta(days=4 - i), "extraction")],
            cfg.verification,
            scan.id,
        )
        db.commit()
        assert (
            last(db).state
            == [
                "verified listed",
                "verified listed",
                "potentially stale",
                "inferred closed",
            ][i]
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("company_id", 2),
        ("location", "Gandhinagar"),
        ("title", "Senior Python Engineer"),
        ("requisition", "R2"),
        ("external_id", "X124"),
        ("details", '{"employment":"contract"}'),
    ],
)
def test_distinct(cfg, db, field, value):
    a = db.get(Job, 1)
    a.requisition = "R1"
    a.details = '{"employment":"permanent"}'
    b = add(db, 2, **{field: value})
    assert compare(db, a, b, cfg.verification)[0] == "distinct"


def test_fuzzy_and_title(cfg, db):
    j = db.get(Job, 1)
    b = add(db, 2, external_id=None, description=DESC + ". Equal opportunity employer.")
    assert compare(db, j, b, cfg.verification)[0] == "probable"
    b.description = None
    assert compare(db, j, b, cfg.verification)[0] == "insufficient"


def test_multilocation(cfg, db):
    a = db.get(Job, 1)
    a.location = "Ahmedabad; Gandhinagar"
    b = add(db, 2, location="Gandhinagar; Ahmedabad")
    assert compare(db, a, b, cfg.verification)[0] == "confirmed"


def test_reversible_and_contract(cfg, db):
    add(db, 2, description="Short", last_seen=now() - timedelta(days=1))
    for _ in range(2):
        check(cfg, db, mode="deduplicate")
    (a,) = canonical_vacancies(db)
    assert a["id"] == 1 and a["member_ids"] == [1, 2] and "required" in a["missing"]
    assert db.scalar(select(func.count()).select_from(Pair)) == 1
    for action, count in [("reject", 2), ("confirm", 1), ("reset", 1)]:
        review(db, 1, action, cfg.verification)
        db.commit()
        assert len(list(canonical_vacancies(db))) == count
    assert db.scalar(select(func.count()).select_from(Job)) == 2


def test_bridge(cfg, db):
    a = db.get(Job, 1)
    a.requisition = "A"
    add(db, 2)
    add(db, 3, requisition="C")
    check(cfg, db, mode="deduplicate")
    assert len(list(canonical_vacancies(db))) == 2
    assert db.scalar(select(func.count()).select_from(Membership)) == 2


def test_dashboard(cfg, db):
    add(db, 2)
    check(cfg, db, doc())
    check(cfg, db, mode="deduplicate")
    app = AppTest.from_file("../jobegal/dashboard.py").run(timeout=20)
    assert not app.exception and not app.error
    assert any(x.label == "Review duplicate pair" for x in app.selectbox)


def test_policy():
    for arg in [dict(weights={"fresh": 100}), dict(absences=1), dict(probable=0.1)]:
        with pytest.raises(ValueError):
            VerificationPolicy(**arg)


async def dns(host):
    return ["93.184.216.34"]


def mock(req):
    if req.url.path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nAllow: /")
    return httpx.Response(200, text=FORM, headers={"content-type": "text/html"})


def test_cache(cfg, db):
    opts = dict(max_http=2, transport=httpx.MockTransport(mock), resolver=dns)
    assert check(cfg, db, **opts)["http"] == 2
    stamp = db.get(Job, 1).verified_at
    assert stamp and check(cfg, db, **opts)["http"] == 0
    assert db.get(Job, 1).verified_at == stamp
    assert json.loads(last(db).evidence)["events"][0]["origin"] == "cache"


def test_resume(cfg, db):
    async def slow(req):
        await asyncio.sleep(1)

    result = check(
        cfg,
        db,
        max_http=1,
        transport=httpx.MockTransport(slow),
        resolver=dns,
        duration=0.1,
    )
    assert result["status"] == "paused"
    resumed = check(
        cfg,
        db,
        mode="resume",
        run_id=result["run_id"],
        transport=httpx.MockTransport(mock),
        resolver=dns,
    )
    assert resumed["visited"] == 1 and resumed["http"] == 1 and resumed["api"] == 0
    assert last(db).state == "temporarily inaccessible"


def test_filters(cfg, db):
    check(cfg, db, doc())
    assert check(cfg, db, dry_run=True, due_only=True)["ids"] == []
    assert check(
        cfg, db, dry_run=True, company=1, location="Ahmed", status="verified listed"
    )["ids"] == [1]


def test_migration(cfg):
    command.downgrade(Config("alembic.ini"), "0005")
    command.upgrade(Config("alembic.ini"), "head")
    command.check(Config("alembic.ini"))


def test_extraction_tenant_scope(cfg, db):
    boards = ["https://jobs.lever.co/" + v for v in ("one", "two")]
    records = [
        Record(
            company_id=1,
            url=ROOT,
            content="".join(f'<a href="{b}">Jobs</a>' for b in boards),
        )
    ]
    records.extend(
        Record(
            company_id=1,
            url=b,
            content=[dict(id="42", text=TITLE, hostedUrl=b + "/42")],
        )
        for b in boards
    )
    result = asyncio.run(discover(cfg, "quick", records=records))
    assert result["jobs"] == 2
    assert all(x.origin == "import" for x in db.scalars(select(Extraction)))
    check(cfg, db, mode="deduplicate")
    assert len(list(canonical_vacancies(db))) == 3


@pytest.fixture
def instant(monkeypatch):
    async def skip(seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", skip)


@pytest.mark.parametrize(
    "reported,expected", [(1, "potentially stale"), (2, "unverified")]
)
def test_board_coverage(cfg, db, instant, reported, expected):
    board = "https://boards.greenhouse.io/example"
    page = CareerPage(
        company_id=1,
        url=board,
        ats="greenhouse",
        ownership="Employer navigation",
        source_url=ROOT,
        tenant="example",
    )
    db.add(page)
    db.flush()
    j = db.get(Job, 1)
    j.platform = "greenhouse"
    j.career_page_id = page.id
    j.posting_url = board + "/jobs/X123"
    j.source_url = board
    j.created_at = now() - timedelta(days=4)
    db.commit()
    cfg.vacancy_paths = {"boards-api.greenhouse.io": ["/"]}

    def handler(req):
        if req.url.path == "/robots.txt":
            return mock(req)
        return httpx.Response(
            200,
            json=dict(
                meta={"total": reported},
                jobs=[
                    dict(
                        id=44,
                        title=TITLE,
                        content=DESC,
                        absolute_url=board + "/jobs/44",
                    )
                ],
            ),
        )

    opts = dict(transport=httpx.MockTransport(handler), resolver=dns)
    result = asyncio.run(discover(cfg, "quick", companies=[1], **opts))
    assert result["jobs"] == 1, result
    check(cfg, db, mode="quick")
    assert last(db).state == expected
    other = db.get(Job, 2)
    assert other.verification_status == "verified listed"
    stamp = other.last_seen
    asyncio.run(discover(cfg, "quick", companies=[1], **opts))
    db.expire_all()
    assert db.get(Job, 2).last_seen == stamp


def test_free_allowance_required(cfg, db, instant):
    from pydantic import SecretStr

    cfg.tinyfetch_enabled = True
    cfg.permitted_sites = ["example.com"]
    cfg.tinyfish_api_key = SecretStr("isolated-fixture")

    def handler(req):
        assert req.headers["host"] == "example.com"
        return (
            mock(req)
            if req.url.path == "/robots.txt"
            else httpx.Response(
                200, headers={"content-type": "text/html"}, text="No detail"
            )
        )

    result = check(
        cfg,
        db,
        mode="maximum",
        max_http=2,
        max_api_calls=1,
        transport=httpx.MockTransport(handler),
        resolver=dns,
    )
    assert result["api"] == 0 and result["status"] == "partial", result
    assert any("quota" in issue["reason"] for issue in result["issues"])


def test_cross_source(cfg, db):
    board = "https://jobs.lever.co/example"
    page = CareerPage(
        company_id=1,
        url=board,
        ats="lever",
        tenant="example",
        ownership="Employer navigation",
        source_url=ROOT,
    )
    db.add(page)
    db.get(Job, 1).requisition = "REQ-1"
    db.flush()
    add(
        db,
        2,
        platform="lever",
        career_page_id=page.id,
        source_url=board,
        posting_url=board + "/abcdef",
        external_id="abcdef",
        requisition="REQ-1",
    )
    check(cfg, db, mode="deduplicate", job=1)
    (row,) = canonical_vacancies(db)
    assert row["id"] == 1 and len(row["sources"]) == 2
    db.get(Job, 2).requisition = "NEW"
    db.commit()
    check(cfg, db, mode="deduplicate")
    assert len(list(canonical_vacancies(db))) == 2


def test_form_action(cfg, db):
    check(
        cfg, db, doc(FORM.replace("<form>", '<form action="https://other.org/submit">'))
    )
    assert last(db).state == "unverified"


def test_invalid_import_rejected_before_run(cfg, db):
    with pytest.raises(ValueError):
        check(cfg, db, doc().model_copy(update={"url": ROOT + "jobs/wrong"}))
    assert db.scalar(select(ScanHistory)) is None


def test_cli_import(cfg, db, tmp_path, monkeypatch, capsys):
    import sys

    from jobegal.verification.__main__ import main

    path = tmp_path / "data.jsonl"
    path.write_text(doc().model_dump_json())
    monkeypatch.setattr(sys, "argv", ["verification", "deep", "--records", str(path)])
    main()
    assert json.loads(capsys.readouterr().out)["visited"] == 1
    assert last(db).state == "verified listed"


def test_policy_retry(cfg, db):
    cfg.verification.retry_hours = {"web": 12}
    check(cfg, db, doc(status=429))
    assert timedelta(hours=11) < last(db).due - now() <= timedelta(hours=12)


def test_custom_weights(cfg, db):
    cfg.verification = VerificationPolicy(
        weights=dict(ownership=25, authority=25, listing=30, application=10, fresh=10)
    )
    check(cfg, db, doc())
    assert last(db).score == 90


def test_weak_match_manual(cfg, db):
    add(
        db,
        2,
        external_id=None,
        description="Develop Python APIs for manufacturing with PostgreSQL data workflows",
    )
    check(cfg, db, mode="deduplicate")
    assert db.get(Pair, 1).level == "possible"
    assert len(list(canonical_vacancies(db))) == 2
    review(db, 1, "confirm", cfg.verification)
    db.commit()
    assert len(list(canonical_vacancies(db))) == 1


def test_cancel(cfg, db):
    async def cancel(req):
        raise asyncio.CancelledError

    result = check(
        cfg, db, max_http=2, transport=httpx.MockTransport(cancel), resolver=dns
    )
    assert result["status"] == "cancelled" and not result["visited"]
    assert not last(db)


def test_replay_keeps_due_and_reopened_review(cfg, db):
    closed = doc("X123 position closed", age=6)
    listing = doc(age=3)
    check(cfg, db, closed)
    check(cfg, db, listing)
    due_at = last(db).due
    check(cfg, db, listing)
    assert last(db).state == "reopened candidate" and last(db).due == due_at
    assert len(json.loads(last(db).evidence)["timeline"]) == 2


def test_changed_application_link_requires_new_evidence(cfg, db):
    j = db.get(Job, 1)
    j.application_url = URL + "/apply"
    db.commit()
    check(cfg, db, doc(FORM).model_copy(update={"url": URL + "/apply"}))
    assert last(db).state == "verified application available"
    j.application_url = "https://wrong.org/apply"
    db.commit()
    check(cfg, db)
    (row,) = canonical_vacancies(db)
    assert not row["application_url"] and row["status"] == "unverified"


def test_no_due_from_replayed_extraction(cfg, db, instant):
    def handler(req):
        if req.url.path == "/robots.txt":
            return mock(req)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text='<div class="job-card" data-job-id="A"><h2>Developer</h2><div class="description">Build apps</div></div>',
        )

    asyncio.run(
        discover(
            cfg,
            "quick",
            companies=[1],
            transport=httpx.MockTransport(handler),
            resolver=dns,
        )
    )
    check(cfg, db, mode="quick")
    assert check(cfg, db, mode="quick", dry_run=True)["ids"] == []
