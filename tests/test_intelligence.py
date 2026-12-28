"""Synthetic organizations only, with isolated databases and network transports."""

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.config import FreeGrant, Settings
from jobegal.db import make_engine
from jobegal.discovery.providers import parse
from jobegal.intelligence.__main__ import main
from jobegal.intelligence.classify import TITLES, Document, careers, extract
from jobegal.intelligence.policy import Policy
from jobegal.intelligence.report import report
from jobegal.intelligence.runner import run
from jobegal.intelligence.scoring import freshness, reliability
from jobegal.models import (
    ApiUsage,
    CareerPage,
    Company,
    CompanyIntelligence,
    CompanySource,
    HiringSignal,
    IntelligenceScan,
    Job,
    ScanHistory,
    SignalSource,
)

TODAY = datetime.now(UTC).date()
SITE = "https://example.com"
TEXT = "We are hiring in Ahmedabad. Our data engineering team uses Python and PostgreSQL. We opened a new office. We launched a new product. Our global capability centre supports manufacturing. Engineering careers."


def employer():
    return Company(
        id=1,
        name="Example Foods",
        domain="example.com",
        industry="FMCG",
        location="Ahmedabad",
        source_url=SITE,
        verification_status="verified",
    )


def document(text=TEXT, url=SITE, published=TODAY, links=None):
    return Document(
        company_id=1, text=text, url=url, published=published, links=links or []
    )


@pytest.fixture
def config(tmp_path, monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "test.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    cfg = Settings(_env_file=None)
    with Session(make_engine(cfg)) as db:
        db.add_all(
            [
                employer(),
                Company(
                    id=2,
                    name="Example Cloud",
                    domain="example.net",
                    industry="software",
                    location="Gandhinagar",
                    source_url="https://example.net",
                ),
            ]
        )
        db.commit()
    return cfg


def scan(cfg, mode="quick", handler=None, **kwargs):
    def unexpected(req):
        pytest.fail("Unexpected provider call")

    return asyncio.run(
        run(cfg, mode, transport=httpx.MockTransport(handler or unexpected), **kwargs)
    )


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_all_strategies():
    rows = list(extract(document(), employer()))
    assert {r[0] for r in rows} == set(TITLES)
    assert next(r[3] for r in rows if r[0] == "technology") == ["PostgreSQL", "Python"]
    assert next(r[2] for r in rows if r[0] == "hiring") == "Ahmedabad"


@pytest.mark.parametrize(
    "text",
    [
        "Not hiring in Ahmedabad",
        "A Python tutorial using Django",
        "We teach FastAPI",
        "Courses using LangChain",
        "GCC compiler",
        "Acme is hiring developers",
        "We have no engineering team",
        "We are hiring contact@example.com",
    ],
)
def test_reject_noise(text):
    assert not list(
        extract(
            document(text, url=SITE if "Acme" not in text else "https://other.org"),
            employer(),
        )
    )


@pytest.mark.parametrize(
    "skill",
    [
        "Django",
        "FastAPI",
        "AWS",
        "artificial intelligence",
        "machine learning",
        "Generative AI",
        "LangChain",
        "LangGraph",
        "RAG",
        "LLM integrations",
        "backend engineering",
    ],
)
def test_technical_evidence(skill):
    doc = document(f"Our team uses {skill} in GIFT City.")
    assert any(
        skill in tech and geo == "GIFT City"
        for _, _, geo, tech in extract(doc, employer())
    )


def test_growth_not_hiring():
    rows = list(
        extract(
            document(
                "Example Foods opened a new office in Gandhinagar.",
                url="https://press.org",
            ),
            employer(),
        )
    )
    assert [r[0] for r in rows] == ["expansion"]


def test_careers():
    doc = document(
        "",
        links=[
            "/careers",
            "https://careers.example.com",
            "https://jobs.lever.co/example",
            "https://jobs.lever.co/example/job-id",
            "https://example.com.evil.org/jobs",
            "/jobs/42",
            "https://linkedin.com/in/person",
        ],
    )
    assert set(careers(doc, employer())) == {
        (SITE + "/careers", None),
        ("https://careers.example.com", None),
        ("https://jobs.lever.co/example", "jobs.lever.co"),
    }
    assert not list(
        careers(document("", url="https://press.org", links=["/careers"]), employer())
    )


def test_reliability():
    policy = Policy(
        trusted_hosts={"agency.gov": "government", "press.org": "publication"}
    )
    assert reliability(document(), employer(), "search", policy)[3] == "unverified"
    assert reliability(document(), employer(), "import", policy)[1] == 100
    assert (
        reliability(
            document(url="https://agency.gov/news"), employer(), "fetch", policy
        )[1]
        == 90
    )
    assert (
        reliability(document(url="https://press.org"), employer(), "fetch", policy)[1]
        == 55
    )
    assert (
        reliability(
            document(url="https://example.com.other.net"), employer(), "fetch", policy
        )[0]
        == "other"
    )
    with pytest.raises(ValidationError):
        Policy(weights={"hiring": 100})
    with pytest.raises(ValidationError):
        Policy(thresholds=(20, 60, 70))


def test_dates():
    for days, stage in [(0, "fresh"), (90, "aging"), (365, "outdated"), (-1, "future")]:
        assert freshness(TODAY - timedelta(days=days), TODAY, Policy())[0] == stage
    assert freshness(None, TODAY, Policy())[0] == "unknown"
    with pytest.raises(ValidationError):
        document(published="last week")
    result = parse(
        "fetch",
        {
            "results": [
                {"url": SITE, "text": TEXT, "published_date": "2025-03-08T10:12:00Z"}
            ]
        },
        SITE,
    )
    assert result[0]["published"] == "2025-03-08"


def test_scoring_and_history(config):
    docs = [document(links=["/careers"])] * 2
    for _ in range(2):
        assert scan(config, documents=docs)["status"] == "complete"
    with Session(make_engine(config)) as db:
        score = db.scalars(select(CompanyIntelligence)).one()
        assert (score.score, score.priority) == (100, "High priority")
        assert {
            k: v["points"] for k, v in json.loads(score.explanation).items()
        } == Policy().weights
        assert count(db, HiringSignal) == 9
        assert count(db, SignalSource) == 18
        assert count(db, CareerPage) == 1
        assert count(db, Job) == count(db, ApiUsage) == 0
        assert count(db, IntelligenceScan) == 2
        assert all(report(db, Policy()).values())
    page = AppTest.from_file("../jobegal/dashboard.py").run(timeout=15)
    assert not page.exception and not page.error and page.dataframe
    assert page.dataframe[0].value.iloc[0]["Research score"] == 100


def test_configurable_and_unknown(config):
    config.intelligence = Policy(thresholds=(70, 50, 20))
    scan(config, documents=[document("We are hiring in Remote India.", published=None)])
    with Session(make_engine(config)) as db:
        row = db.scalar(select(CompanyIntelligence))
        assert (row.score, row.priority) == (27, "Monitor")
        assert json.loads(row.explanation)["freshness"]["points"] == 0
        assert db.scalar(select(SignalSource.published)) is None


def test_syndication_cannot_refresh(config):
    text = "Example Foods is hiring in Ahmedabad."
    scan(
        config,
        documents=[
            document(text, published=TODAY - timedelta(days=500)),
            document(text, url="https://press.org"),
        ],
    )
    with Session(make_engine(config)) as db:
        assert count(db, HiringSignal) == 1 and count(db, SignalSource) == 2
        assert db.scalar(select(CompanyIntelligence)).score is None


def test_future_and_empty(config):
    result = scan(config, documents=[document(published=TODAY + timedelta(days=2))])
    assert result["errors"]
    with Session(make_engine(config)) as db:
        assert count(db, HiringSignal) == 0
        assert (
            db.scalar(select(CompanyIntelligence.priority)) == "Insufficient evidence"
        )


def test_discovery_reuse(config):
    with Session(make_engine(config)) as db:
        db.add(
            CompanySource(
                company_id=1,
                source_url=SITE,
                channel="technology",
                observations=json.dumps([{"evidence": "We use FastAPI."}]),
            )
        )
        db.commit()
    scan(config, offline=True, industry="FMCG")
    with Session(make_engine(config)) as db:
        assert db.scalar(select(SignalSource.verification_status)) == "unverified"
        assert db.scalar(select(CompanyIntelligence.score)) == 7


def test_modes(config):
    previews = [
        scan(config, m, dry_run=True, limit=1) for m in ("quick", "deep", "maximum")
    ]
    assert (
        len(previews[0]["plan"]) < len(previews[1]["plan"]) < len(previews[2]["plan"])
    )
    assert {t["id"] for p in previews for t in p["plan"]} == {1}
    assert scan(config, location="Gandhinagar", offline=True, dry_run=True)["plan"] == [
        {"op": "local", "id": 2}
    ]
    with Session(make_engine(config)) as db:
        assert not count(db, ScanHistory)


def enable(cfg, available=1):
    instant = datetime.now(UTC)
    cfg.tinysearch_enabled = True
    cfg.tinyfish_api_key = Settings(
        _env_file=None, tinyfish_api_key="mock-only"
    ).tinyfish_api_key
    cfg.free_grants = {
        "tinyfish": FreeGrant(
            confirmed_at=instant,
            expires_at=instant + timedelta(hours=1),
            hard_free_cap=True,
            available=available,
            max_credits={"search": 1},
            price_usd=0,
        )
    }


def test_budget(config):
    enable(config, 0)
    result = scan(config)
    assert (
        result["calls"] == 0 and result["errors"][0]["reason"] == "free quota exhausted"
    )
    enable(config)
    config.free_grants["tinyfish"].price_usd = 1
    assert not scan(config)["calls"]


def test_failure(config):
    enable(config)
    result = scan(config, handler=lambda req: httpx.Response(401))
    assert result["calls"] == 1 and result["status"] == "partial"
    assert result["errors"][0]["reason"] == "HTTP 401"


def test_cache_limits(config):
    enable(config)

    def reply(req):
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": SITE,
                        "title": "Example Foods",
                        "snippet": "We are hiring.",
                        "date": TODAY.isoformat(),
                    }
                ]
            },
        )

    first = scan(config, handler=reply, calls=1, companies=[1])
    assert first["status"] == "call limit"
    assert scan(config, companies=[1])["calls"] == 0
    with Session(make_engine(config)) as db:
        assert count(db, ApiUsage) == 1
        assert db.scalar(select(SignalSource.published)) == TODAY


@pytest.mark.parametrize("interrupt", ["timeout", "cancel"])
def test_recovery(config, interrupt):
    enable(config)

    async def stop(req):
        if interrupt == "cancel":
            raise asyncio.CancelledError
        await asyncio.sleep(10)
        pytest.fail("duration not enforced")

    first = scan(config, handler=stop, companies=[1], duration=0.3, calls=1)
    assert first["status"] == ("paused" if interrupt == "timeout" else "cancelled")
    assert first["processed"] == 1
    second = scan(config, "resume", run_id=first["run_id"])
    assert second["calls"] == 1 and second["status"] == "call limit"
    assert scan(config, "resume", run_id=first["run_id"]) == second


def test_cli(config, monkeypatch, tmp_path, capsys):
    path = tmp_path / "evidence.jsonl"
    path.write_text(document().model_dump_json())
    monkeypatch.setattr(sys, "argv", ["intelligence", "quick", "--records", str(path)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["calls"] == 0 and result["status"] == "complete"


@pytest.mark.parametrize(
    "text",
    [
        "Our clients use Python.",
        "Our partner is hiring in Ahmedabad.",
        "Candidates should have experience with Python.",
        "We are not recruiting.",
        "A tutorial on building with AWS.",
        "A customer story about a platform engineering team.",
    ],
)
def test_indirect_language(text):
    assert not list(extract(document(text), employer()))


def test_unrelated_subject():
    assert not list(
        extract(
            document(
                "Another company is hiring alongside Example Foods.",
                url="https://press.org/news",
            ),
            employer(),
        )
    )


def test_offline_example_score(config):
    # One official, recent announcement with no direct hiring statement.
    doc = document(
        "Our platform engineering team uses Python in Ahmedabad. We opened a new office."
    )
    scan(config, documents=[doc])
    with Session(make_engine(config)) as db:
        row = db.scalar(select(CompanyIntelligence))
        assert row.score == 75 and row.priority == "Promising"
        assert json.loads(row.explanation)["hiring"]["points"] == 0


def test_stale_undated(config):
    scan(config, documents=[document("We are hiring", published=None)])
    with Session(make_engine(config)) as db:
        source = db.scalar(select(SignalSource))
        source.review_on = TODAY - timedelta(days=1)
        db.commit()
    scan(config, documents=[document("We are hiring", published=None)])
    with Session(make_engine(config)) as db:
        assert report(db, Policy())["Priorities"][0]["Research score"] is None
        assert report(db, Policy())["Evidence"][0]["Status"] == "outdated"


def test_direct_role_is_ignored(config):
    scan(
        config,
        documents=[
            document(url=SITE + "/careers/backend-engineer", links=["/careers"])
        ],
    )
    with Session(make_engine(config)) as db:
        assert count(db, HiringSignal) == count(db, CareerPage) == 0


def test_checkpoint_minimizes_input(config):
    scan(
        config,
        documents=[
            document(
                "Contact: hidden@example.com\nIrrelevant personal biography.\nWe are hiring."
            )
        ],
    )
    with Session(make_engine(config)) as db:
        state = db.scalar(select(ScanHistory.checkpoint))
        assert "hidden@" not in state and "biography" not in state
        assert count(db, HiringSignal) == 1


def test_permitted_provider_chain(config, monkeypatch):
    async def skip(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", skip)
    enable(config, 2)
    config.permitted_sites = ["example.com"]
    config.tinyfetch_enabled = True
    config.free_grants["tinyfish"].max_credits["fetch"] = 1

    def reply(req):
        if req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": SITE + "/blog",
                            "title": "Example Foods",
                            "snippet": "Engineering news",
                        }
                    ]
                },
            )
        assert req.url.host == "api.fetch.tinyfish.ai"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": SITE + "/blog",
                        "text": "Our engineering team uses Python.",
                        "published_date": TODAY.isoformat(),
                    }
                ],
                "errors": [],
            },
        )

    result = scan(config, handler=reply, companies=[1])
    assert result["calls"] == 2
    with Session(make_engine(config)) as db:
        assert db.scalar(select(SignalSource.channel)) == "fetch"
        assert db.scalar(select(CompanyIntelligence.score)) == 45


def test_map_and_scrape(config, monkeypatch):
    async def skip(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", skip)
    enable(config, 2)
    config.tinysearch_enabled = False
    config.permitted_sites = ["example.com"]
    config.firecrawl_enabled = True
    config.firecrawl_api_key = config.tinyfish_api_key
    config.free_grants["firecrawl"] = config.free_grants["tinyfish"]
    config.free_grants["firecrawl"].max_credits = dict(map=1, scrape=1)

    def reply(req):
        if req.url.path == "/v2/map":
            return httpx.Response(
                200,
                json={"success": True, "links": [SITE + "/careers", SITE + "/jobs/42"]},
            )
        assert (
            req.url.path == "/v2/scrape"
            and json.loads(req.content)["url"] == SITE + "/careers"
        )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "Graduate recruitment programme",
                    "metadata": {
                        "url": SITE + "/careers",
                        "article:published_time": TODAY.isoformat(),
                    },
                },
            },
        )

    result = scan(config, mode="maximum", handler=reply, companies=[1])
    assert result["calls"] == 2
    with Session(make_engine(config)) as db:
        assert count(db, CareerPage) == 1
        assert db.scalar(select(CompanyIntelligence.score)) == 35


def test_minimize_provider_cache(config):
    enable(config)

    def reply(req):
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": SITE,
                        "title": "Contact name",
                        "snippet": "Contact: removed@example.com\nWe use Python.",
                    }
                ]
            },
        )

    scan(config, companies=[1], handler=reply)
    with Session(make_engine(config)) as db:
        cached = db.scalar(select(ApiUsage.payload))
        assert (
            "Python" in cached and "Contact" not in cached and "removed@" not in cached
        )


def test_independent_known_host_fetch(config):
    enable(config)
    config.tinysearch_enabled = False
    config.tinyfetch_enabled = True
    config.free_grants["tinyfish"].max_credits = {"fetch": 1}
    config.permitted_sites = ["example.com"]

    def reply(req):
        assert req.url.host == "api.fetch.tinyfish.ai"
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": SITE, "text": "We opened a new office in Ahmedabad."}
                ],
                "errors": [],
            },
        )

    assert scan(config, mode="deep", handler=reply)["calls"] == 1


@pytest.mark.parametrize(
    "skill,tier,expected",
    [
        *(
            (s, "primary", 20)
            for s in (
                "Python",
                "Django",
                "FastAPI",
                "LangChain",
                "LangGraph",
                "RAG",
                "GenAI",
                "generative AI",
                "retrieval-augmented generation",
                "LLM integrations",
            )
        ),
        *(
            (s, "supporting", 12)
            for s in (
                "PostgreSQL",
                "AWS",
                "Amazon Web Services",
                "Docker",
                "Kubernetes",
            )
        ),
        *(
            (s, "general", 5)
            for s in (
                "Java",
                "Node.js",
                "C++",
                "machine learning",
                "backend engineering",
            )
        ),
    ],
)
def test_technology_relevance(config, skill, tier, expected):
    scan(config, documents=[document(f"We use {skill}.")])
    with Session(make_engine(config)) as db:
        row = db.scalar(select(CompanyIntelligence))
        explanation = json.loads(row.explanation)
        tech = explanation["technology"]
        assert tech["points"] == expected
        assert skill in tech["reason"] and tier in tech["reason"]
        assert row.score == expected + 10


def test_configurable_strongest_technology_only(config):
    config.intelligence = Policy(technology_weights={"supporting": 50, "general": 10})
    scan(
        config,
        documents=[
            document(
                "We use Java, AWS and PostgreSQL. We use Docker.",
                published=TODAY - timedelta(days=120),
            )
        ],
    )
    with Session(make_engine(config)) as db:
        tech = json.loads(db.scalar(select(CompanyIntelligence.explanation)))[
            "technology"
        ]
        assert tech["points"] == 5
        assert "50% of 20" in tech["reason"] and "aging" in tech["reason"]


@pytest.mark.parametrize(
    "weights", [{"primary": 101}, {"supporting": 100}, {"general": 60}, {"general": -1}]
)
def test_invalid_technology_percentages(weights):
    with pytest.raises(ValidationError):
        Policy(technology_weights=weights)


def test_phase2_domain_confidence(config):
    from jobegal.discovery.runner import run as discover

    records = [
        dict(
            group="IT",
            url="https://clutch.co/profile/sample",
            title="Sample | Clutch",
            text="Website https://sample.org/",
        ),
        dict(
            group="technology",
            url="https://sample.org",
            title="Sample",
            text="Engineering blog",
        ),
    ]
    asyncio.run(discover(config, "quick", records=records, offline=True))
    with Session(make_engine(config)) as db:
        company = db.scalar(select(Company).filter_by(domain="sample.org"))
        assert company.verification_status == "corroborated"
        doc = Document(
            company_id=company.id,
            url="https://engineering.sample.org/blog",
            text="We use AWS.",
            published=TODAY,
        )
        for channel in ("search", "discovery"):
            assert reliability(doc, company, channel, Policy())[1] == 55
        assert reliability(doc, company, "fetch", Policy(corroborated_cap=65))[1] == 65
        assert (
            reliability(
                document(url="https://sample.org.other.com"), company, "fetch", Policy()
            )[1]
            == 30
        )
    scan(config, documents=[doc])
    with Session(make_engine(config)) as db:
        source = db.scalars(select(SignalSource)).one()
        assert (source.source_type, source.confidence, source.verification_status) == (
            "corroborated",
            75,
            "unverified",
        )
        tech = json.loads(db.scalar(select(CompanyIntelligence.explanation)))[
            "technology"
        ]
        assert tech["points"] == 9 and "corroborated" in tech["reason"]


@pytest.mark.parametrize(
    "status,expected", [("unverified", 30), ("unknown", 30), ("verified", 100)]
)
def test_employer_status_boundary(status, expected):
    company = employer()
    company.verification_status = status
    _, confidence, _, state = reliability(document(), company, "fetch", Policy())
    assert confidence == expected
    assert (state == "confirmed") == (status == "verified")
