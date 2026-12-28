"""Only reserved example domains, isolated SQLite and in-memory HTTP transports."""

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.config import FreeGrant, Settings
from jobegal.db import make_engine
from jobegal.discovery.__main__ import main
from jobegal.discovery.providers import parse, request
from jobegal.discovery.runner import run
from jobegal.discovery.strategies import QUERIES, domain, leads, plan
from jobegal.models import ApiUsage, Company, CompanySource, ScanHistory

SITE = "https://example.com"
RECORD = {
    "group": "enterprise",
    "company": "Example",
    "website": SITE,
    "url": "https://example.org/directory",
    "text": "Manufacturing enterprise, Python group in Ahmedabad",
}
HIT = {"title": "Example | Technology", "snippet": RECORD["text"], "url": SITE}


@pytest.fixture
def settings(monkeypatch, tmp_path):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "data.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    utc = datetime.now(UTC)
    grant = FreeGrant(
        confirmed_at=utc,
        expires_at=utc + timedelta(hours=1),
        hard_free_cap=True,
        available=50,
        max_credits=dict(search=1, fetch=1, map=1, scrape=1),
        price_usd=0,
    )
    return Settings(
        _env_file=None,
        tinysearch_enabled=True,
        tinyfish_api_key="fixture",
        free_grants={"tinyfish": grant, "firecrawl": grant.model_copy()},
        permitted_sites=["example.com"],
    )


def scan(settings, handler=None, mode="quick", **opts):
    def unexpected(req):
        pytest.fail("Unexpected request")

    return asyncio.run(
        run(
            settings, mode, transport=httpx.MockTransport(handler or unexpected), **opts
        )
    )


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "example.com",
        "http://localhost",
        "http://127.0.0.1",
        "https://linkedin.com/in/user",
        "https://clutch.co",
        "https://user@example.org",
        "https://example.com?token=x",
        "https://co.uk",
        "ftp://example.org",
    ],
)
def test_bad_domains(bad):
    assert not domain(bad)


def test_plans():
    quick, deep, maximum = [list(plan(m)) for m in ("quick", "deep", "maximum")]
    assert len(quick) < len(deep) < len(maximum)
    assert {q["group"] for q in maximum} == set(QUERIES)
    assert {q["page"] for q in maximum} == {0, 1}
    for group in QUERIES:
        assert list(leads(RECORD, group))[0]["industry"] == "manufacturing"


def test_directory():
    result = list(
        leads(
            dict(
                url="https://example.org/members",
                text="[Example](https://www.example.com/) healthcare",
            ),
            "directory",
        )
    )
    assert result[0]["industry"] == "healthcare"
    assert result[0]["location"] is None
    assert not list(
        leads(dict(url="https://example.org", title="Unrelated", text="Banking"), "GCC")
    )


def test_request_parsing():
    req = request("search", "Python Ahmedabad", 1, "fixture")
    assert (
        req.url.host == "api.search.tinyfish.ai"
        and req.url.params["page"] == "1"
        and req.headers["X-API-Key"] == "fixture"
    )
    assert request("fetch", SITE, 0, "fixture").method == "POST"
    assert (
        request("map", SITE, 0, "fixture").headers["Authorization"] == "Bearer fixture"
    )
    assert parse("map", {"success": True, "links": [{"url": SITE}, SITE]}, SITE)[0][
        "links"
    ] == [
        SITE,
        SITE,
    ]
    assert (
        parse("fetch", {"results": [dict(url=SITE, text="About")]}, SITE)[0]["text"]
        == "About"
    )
    with pytest.raises(ValueError):
        parse(
            "fetch",
            {
                "results": [
                    dict(url=SITE, final_url="https://example.net", text="About")
                ]
            },
            SITE,
        )
    assert not parse("search", {"results": [HIT]}, "team -site:linkedin.com")


@pytest.mark.parametrize(
    "failure,reason",
    [
        ("key", "missing credentials"),
        ("quota", "free quota exhausted"),
        ("price", "paid budget rejected"),
        ("unknown", "unknown or paid pricing"),
        ("expired", "unverified or stale free quota"),
        ("limit", "call limit"),
    ],
)
def test_gate(settings, failure, reason):
    g = settings.free_grants["tinyfish"]
    if failure == "key":
        settings.tinyfish_api_key = None
    if failure == "quota":
        g.available = 0
    if failure == "price":
        g.price_usd = 1
    if failure == "unknown":
        g.max_credits = {}
    if failure == "expired":
        g.expires_at = datetime.now(UTC) - timedelta(hours=1)
    result = scan(settings, calls=0 if failure == "limit" else 2)
    assert result["calls"] == 0 and result["errors"][0]["reason"] == reason


@pytest.mark.parametrize("code", [401, 403, 429])
def test_error(settings, code):
    result = scan(
        settings, lambda req: httpx.Response(code, headers={"Retry-After": "120"})
    )
    assert result["calls"] == 1 and result["errors"][0]["reason"] == f"HTTP {code}"
    with Session(make_engine(settings)) as db:
        item = db.scalar(select(ApiUsage))
        assert item.credits_reserved == 1 and item.cost_usd_micros == 0
        if code == 429:
            assert item.retry_after


def test_retry_limit(settings, monkeypatch):
    async def no_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    def timeout(req):
        raise httpx.ReadTimeout("mock")

    result = scan(settings, timeout, calls=3)
    assert result["calls"] == 3 and result["errors"][0]["reason"] == "ReadTimeout"


def test_cache_and_quota(settings):
    settings.free_grants["tinyfish"].available = 1
    first = scan(settings, lambda req: httpx.Response(200, json={"results": [HIT]}))
    second = scan(settings)
    assert first["calls"] == 1 and second["calls"] == 0
    assert first["companies"] == second["companies"] == 1
    assert {e["reason"] for e in second["errors"]} == {
        "free quota exhausted",
        "disabled",
    }


def test_fallback_and_map(settings, monkeypatch):
    async def no_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    settings.firecrawl_enabled = True
    settings.firecrawl_api_key = settings.tinyfish_api_key
    settings.tinysearch_enabled = False

    def reply(req):
        if req.url.path == "/v2/map":
            return httpx.Response(
                200, json={"success": True, "links": [SITE + "/about", SITE + "/legal"]}
            )
        assert req.url.path == "/v2/scrape"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "Food and FMCG",
                    "metadata": {"title": "Example", "creditsUsed": 1},
                },
            },
        )

    result = scan(settings, reply, sites=[SITE])
    assert result["companies"] == 1 and result["calls"] == 3
    with Session(make_engine(settings)) as db:
        assert (
            db.scalar(
                select(ApiUsage.credits_used).where(ApiUsage.operation == "scrape")
            )
            == 1
        )


def test_recovery_and_duplicates(settings):
    records = [
        RECORD,
        dict(RECORD, website="https://www.Example.com/"),
        dict(RECORD, website="https://example.net", company="Example"),
    ]
    paused = scan(settings, records=records, offline=True, duration=0)
    assert paused["status"] == "paused"
    done = scan(settings, mode="resume", run_id=paused["run_id"])
    assert done["status"] == "complete" and done["companies"] == 2
    assert done["candidates"] == {"example.net": ["example.com"]}
    assert scan(settings, mode="resume", run_id=done["run_id"]) == done
    assert scan(settings, records=records, offline=True, companies=1)["companies"] == 1
    with Session(make_engine(settings)) as db:
        assert len(db.scalars(select(Company)).all()) == 2
        assert len(db.scalars(select(CompanySource)).all()) == 2
        assert db.scalar(select(Company.location)) == "Ahmedabad"
        assert db.scalar(select(Company.verification_status)) == "unverified"
    page = AppTest.from_file("../jobegal/dashboard.py").run(timeout=15)
    assert not page.exception and page.metric[0].value == "2" and page.dataframe


def test_interrupted_reservation(settings):
    async def interrupt(req):
        raise asyncio.CancelledError

    first = scan(settings, interrupt, calls=1)
    assert first["status"] == "cancelled"
    resumed = scan(settings, mode="resume", run_id=first["run_id"])
    assert resumed["status"] == "call limit" and resumed["calls"] == 1


@pytest.mark.parametrize("mode", ["quick", "deep", "maximum"])
def test_cli_preview(settings, mode, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["discovery", mode, "--dry-run"])
    main()
    assert json.loads(capsys.readouterr().out)
    with Session(make_engine(settings)) as db:
        assert db.scalar(select(ScanHistory)) is None


def test_corroboration(settings):
    directory = dict(
        group="IT",
        url="https://clutch.co/profile/example",
        title="Example | Clutch",
        text="Website https://example.com/",
    )
    own = dict(
        group="technology", url=SITE, title="Engineering | Example", text="Django"
    )
    result = scan(settings, records=[directory, own], offline=True)
    assert result["companies"] == 1
    with Session(make_engine(settings)) as db:
        assert db.scalar(select(Company.verification_status)) == "corroborated"
        assert len(db.scalars(select(CompanySource)).all()) == 2


def test_cancel_after_checkpoint(settings):
    async def cancel(req):
        raise asyncio.CancelledError

    first = scan(settings, cancel, records=[RECORD])
    assert first["processed"] == 1 and first["companies"] == 1
    settings.tinysearch_enabled = False
    second = scan(settings, mode="resume", run_id=first["run_id"])
    assert second["processed"] == second["total"] and second["calls"] == 1
    with Session(make_engine(settings)) as db:
        assert len(json.loads(db.scalar(select(CompanySource.observations)))) == 1


def test_actual_deadline(settings):
    async def slow(req):
        await asyncio.sleep(10)
        pytest.fail("timeout not enforced")

    assert scan(settings, slow, duration=0.1)["status"] == "paused"


def test_custom_query_and_fetch(settings):
    settings.tinyfetch_enabled = True
    settings.tinysearch_enabled = False

    def reply(req):
        assert str(req.url) == "https://api.fetch.tinyfish.ai/"
        return httpx.Response(
            200,
            json={"results": [{"title": "Example", "url": SITE, "text": "banking"}]},
        )

    assert scan(settings, reply, sites=[SITE])["companies"] == 1


def test_no_permission(settings):
    settings.tinysearch_enabled = False
    settings.tinyfetch_enabled = True
    result = scan(settings, sites=["https://example.org"])
    assert (
        result["calls"] == 0
        and result["errors"][0]["reason"] == "site permission missing"
    )


def test_success_after_backoff(settings, monkeypatch):
    delays = []

    async def wait(seconds):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", wait)
    statuses = iter([503, 503, 200])

    def handler(req):
        assert req.url.params["query"] == "Python Ahmedabad"
        return httpx.Response(next(statuses), json={"results": [HIT]})

    result = scan(settings, handler, queries=["Python Ahmedabad"], companies=1)
    assert result["calls"] == 3 and result["companies"] == 1
    assert 1 in delays and 2 in delays


def test_denied_source_no_fallback(settings):
    settings.tinysearch_enabled = False
    settings.tinyfetch_enabled = settings.firecrawl_enabled = True
    settings.firecrawl_api_key = settings.tinyfish_api_key

    def handler(req):
        assert req.url.host == "api.fetch.tinyfish.ai"
        return httpx.Response(403)

    assert scan(settings, handler, sites=[SITE])["calls"] == 1


def test_no_automatic_paid_request(settings):
    settings.paid_api_enabled = True
    settings.budget_usd = 100
    settings.free_grants["tinyfish"].price_usd = 1
    assert scan(settings)["calls"] == 0


def test_employee_page_privacy():
    hit = dict(HIT, url=SITE + "/team", snippet="private test marker")
    row = parse("search", {"results": [hit]}, "team -site:linkedin.com")[0]
    assert "private test marker" not in str(row)
    assert next(leads(row, "employee"))["domain"] == "example.com"
