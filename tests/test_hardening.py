"""Offline contract and persistence regressions. All network responses are synthetic."""

import asyncio
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session

from jobegal.config import FreeGrant, Settings
from jobegal.db import make_engine
from jobegal.discovery.providers import Blocked, allowance, parse, request
from jobegal.discovery.runner import run
from jobegal.discovery.strategies import (
    PROFILE,
    QUERIES,
    brand_matches,
    domain,
    leads,
    plan,
)
from jobegal.models import (
    ApiUsage,
    Company,
    CompanySource,
    DirectoryProfile,
    ScanHistory,
)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for key in Settings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "hardening.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    return Settings(_env_file=None)


@pytest.fixture
def session(cfg):
    with Session(make_engine(cfg)) as db:
        yield db


@pytest.mark.parametrize("mode", ["quick", "deep", "maximum"])
def test_exact_template_coverage(mode):
    groups = (
        ["IT", "directory", "search"]
        if mode == "quick"
        else [g for g in QUERIES if mode == "maximum" or g != "employee"]
    )
    expected = Counter(
        (g, f'{term} "{loc}"', page)
        for g in groups
        for term in (QUERIES[g][:1] if mode == "quick" else QUERIES[g])
        for loc in PROFILE.locations
        for page in ([0, 1] if mode == "maximum" else [0])
    )
    actual = Counter((t["group"], t["query"], t["page"]) for t in plan(mode))
    assert expected == actual
    for g in groups:
        assert actual[g, f'{QUERIES[g][0]} "Ahmedabad"', 0] == 1


@pytest.mark.parametrize(
    "name",
    [
        "Silver River Foods Pvt. Ltd.",
        "SILVER–RIVER FOODS PRIVATE LIMITED",
        "Silver River Foods L.L.P.",
        "Silver River Foods, Inc.",
        "Silver River Foods Corporation",
    ],
)
def test_name(name):
    assert brand_matches(name, "https://www.silver-river-foods.co.in")
    assert not brand_matches(name, "https://silverriverfood.co.in")
    assert not brand_matches(name, "https://silverriverfoods.unrelated.com")


def test_alias_scope():
    aliases = {"srf.co.in": ["Silver River Foods Private Limited"]}
    assert brand_matches("Silver River Foods", "https://srf.co.in", aliases)
    assert not brand_matches("Silver River Foods", "https://srf.com", aliases)
    assert not brand_matches("Silver River Finance", "https://srf.co.in", aliases)
    assert not brand_matches("Silver River Foods", "https://srf.co.in")


def test_host_boundaries():
    assert domain("https://Careers.Example.COM./roles") == "example.com"
    assert domain("https://division.example.com") == "division.example.com"
    assert domain("https://team.github.io") == "team.github.io"
    assert not domain("https://linkedin.com/private")
    assert not domain("http://example.com:0/")
    assert not domain("https://example.com@other.net")


LISTING = "https://clutch.co/profile/silver-river"
DIRECTORY = {
    "group": "IT",
    "url": LISTING,
    "title": "Silver River Foods Pvt Ltd | Clutch",
    "text": "Manufacturing in Ahmedabad",
}


def test_profile_only_and_resolution(cfg, session):
    for _ in range(2):
        result = asyncio.run(run(cfg, "quick", offline=True, records=[DIRECTORY]))
        assert result["companies"] == 0 and result["calls"] == 0
    profile = session.scalars(select(DirectoryProfile)).one()
    assert profile.company_id is None and len(json.loads(profile.observations)) == 2
    assert not session.scalar(select(Company))
    session.commit()
    cfg.verified_aliases = {"srf.co.in": ["Silver River Foods"]}
    resolved = dict(
        DIRECTORY, company="Silver River Foods", website="https://srf.co.in"
    )
    asyncio.run(run(cfg, "quick", offline=True, records=[resolved]))
    company = session.scalars(select(Company)).one()
    assert company.verification_status == "unverified"
    assert profile.company_id == company.id and company.industry == "manufacturing"


def grant(**kwargs):
    utc = datetime.now(UTC)
    return FreeGrant(
        confirmed_at=utc,
        expires_at=utc + timedelta(hours=2),
        hard_free_cap=True,
        price_usd=0,
        available=5,
        max_credits={"fetch": 1, "search": 1},
        account="personal",
        **kwargs,
    )


def test_quotas(cfg, session, monkeypatch):
    import jobegal.discovery.providers as provider

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 4, 10, 14, tzinfo=tz)

    monkeypatch.setattr(provider, "datetime", Clock)
    g = grant(period="daily", monthly_limit=10, account_limit=20)
    g.confirmed_at = Clock.now(UTC)
    g.expires_at = g.confirmed_at + timedelta(hours=2)
    cfg.free_grants = {"tinyfish": g}
    scan = ScanHistory(run_key="quota", module="discovery")
    session.add(scan)
    session.flush()
    for age, count, account in [
        (0, 4, "personal"),
        (1, 5, "personal"),
        (15, 10, "personal"),
        (0, 50, "other"),
    ]:
        session.add(
            ApiUsage(
                scan_id=scan.id,
                account=account,
                provider="tinyfish",
                operation="search",
                request_key=f"{account}{age}",
                credits_reserved=count,
                created_at=Clock.now() - timedelta(days=age),
            )
        )
    assert allowance(cfg, session, "tinyfish", "fetch") == 1
    for field, limit in [("available", 4), ("monthly_limit", 9), ("account_limit", 19)]:
        old = getattr(g, field)
        setattr(g, field, limit)
        with pytest.raises(Blocked, match="exhausted"):
            allowance(cfg, session, "tinyfish", "fetch")
        setattr(g, field, old)
    g.confirmed_at -= timedelta(hours=16)
    with pytest.raises(Blocked, match="period"):
        allowance(cfg, session, "tinyfish", "fetch")


def test_partial_success():
    site = "https://example.org"
    hit = {"url": site, "title": "Example", "snippet": "Food"}
    results = parse("search", {"results": [{}, hit]}, "query")
    assert results[0]["url"] == site and results[1]["failure"]
    results = parse(
        "map", {"success": True, "links": [{}, site, {"url": site + "/team"}]}, site
    )
    assert results[0]["links"] == [site, site + "/team"] and results[1]["failure"]
    results = parse(
        "scrape",
        {
            "success": True,
            "data": {
                "warning": "partial",
                "markdown": "Content",
                "metadata": {"url": site + "/about", "statusCode": 200},
            },
        },
        site,
    )
    assert results[0]["requested_url"] == site and results[1]["failure"]
    with pytest.raises(ValueError):
        parse(
            "scrape",
            {
                "success": True,
                "data": {"metadata": {"statusCode": 403}, "markdown": "blocked"},
            },
            site,
        )
    with pytest.raises(ValueError):
        parse("map", {"success": False, "links": []}, site)


@pytest.mark.parametrize(
    "final",
    [
        "http://example.org",
        "https://example.org.evil.com",
        "https://careers.example.org",
    ],
)
def test_redirect_policy(final):
    site = "https://example.org"
    with pytest.raises(ValueError):
        parse(
            "fetch",
            {"results": [{"url": site, "final_url": final, "text": "irrelevant"}]},
            site,
        )


def test_permitted_enrichment_and_partial_errors(cfg, session):
    cfg.tinysearch_enabled = cfg.tinyfetch_enabled = True
    cfg.tinyfish_api_key = Settings(
        _env_file=None, tinyfish_api_key="mock-only"
    ).tinyfish_api_key
    cfg.free_grants = {"tinyfish": grant()}
    cfg.permitted_sites = ["clutch.co"]

    def respond(req):
        if req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": LISTING,
                            "title": DIRECTORY["title"],
                            "snippet": DIRECTORY["text"],
                        }
                    ]
                },
            )
        assert json.loads(req.content) == dict(
            urls=[LISTING], links=True, format="markdown"
        )
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": LISTING, "text": "Food https://silverriverfoods.com/"}
                ],
                "errors": [{"url": "https://example.net", "error": "private message"}],
            },
        )

    result = asyncio.run(
        run(cfg, "quick", transport=httpx.MockTransport(respond), calls=2)
    )
    assert result["companies"] == 1
    assert any(e["source"] == "https://example.net" for e in result["errors"])
    assert "private message" not in str(result)
    assert session.scalar(select(DirectoryProfile.company_id)) == session.scalar(
        select(Company.id)
    )
    assert session.scalar(select(CompanySource.source_url)) == LISTING
    assert (
        session.scalar(select(ApiUsage.outcome).filter_by(operation="fetch"))
        == "partial"
    )


def test_request_shapes():
    target = "https://example.com"
    assert json.loads(request("map", target, 0, "test").content) == {
        "url": target,
        "limit": 20,
        "includeSubdomains": False,
    }
    assert json.loads(request("scrape", target, 0, "test").content) == {
        "url": target,
        "formats": ["markdown", "links"],
    }
    assert request("search", "software", 0, "test").url.params["page"] == "0"
    with pytest.raises(ValueError):
        request("search", "x", 11, "test")


def test_mismatched_website():
    assert not list(
        leads(
            dict(DIRECTORY, company="Silver River Foods", website="https://other.com"),
            "IT",
        )
    )


def test_retry_directory_permission_and_failure(cfg, session):
    asyncio.run(run(cfg, "quick", offline=True, records=[DIRECTORY]))
    cfg.tinyfetch_enabled = True
    cfg.tinyfish_api_key = Settings(
        _env_file=None, tinyfish_api_key="mock-only"
    ).tinyfish_api_key
    cfg.free_grants = {"tinyfish": grant()}

    def denied(req):
        pytest.fail("site lacks permission")

    assert (
        asyncio.run(run(cfg, "quick", transport=httpx.MockTransport(denied)))["calls"]
        == 0
    )
    cfg.permitted_sites = ["clutch.co"]

    def unavailable(req):
        return httpx.Response(
            200,
            json={"results": [], "errors": [{"url": LISTING, "error": "not found"}]},
        )

    result = asyncio.run(run(cfg, "quick", transport=httpx.MockTransport(unavailable)))
    assert result["errors"][0]["source"] == LISTING
    assert session.scalar(select(ApiUsage.outcome)) == "failed"
    assert session.scalar(select(Company)) is None
    assert session.scalars(select(DirectoryProfile)).one().company_id is None


def test_redirect_provenance_and_dedup(cfg, session):
    cfg.tinyfetch_enabled = True
    cfg.tinyfish_api_key = Settings(
        _env_file=None, tinyfish_api_key="mock-only"
    ).tinyfish_api_key
    cfg.free_grants = {"tinyfish": grant()}
    cfg.permitted_sites = ["careers.example.com"]
    original = "https://careers.example.com"

    def response(req):
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": original,
                        "final_url": original + "/team",
                        "title": "Example",
                        "text": "Manufacturing",
                    }
                ],
                "errors": [],
            },
        )

    result = asyncio.run(
        run(
            cfg,
            "deep",
            sites=[original],
            records=[
                dict(
                    group="enterprise",
                    url="https://EXAMPLE.com/",
                    title="Example Ltd",
                    text="Manufacturing",
                )
            ],
            transport=httpx.MockTransport(response),
        )
    )
    assert result["companies"] == 1
    assert session.scalars(select(Company)).one().domain == "example.com"
    sources = session.scalars(select(CompanySource)).all()
    assert len(sources) == 2
    source = next(s for s in sources if s.source_url.endswith("/team"))
    assert json.loads(source.observations)[0]["requested_url"] == original


def test_missing_success_envelope():
    with pytest.raises(ValueError):
        parse("map", {"links": []}, "https://example.com")
    with pytest.raises(ValueError):
        parse("scrape", {"data": {"markdown": "x"}}, "https://example.com")


def test_same_name_unresolved_profiles(cfg, session):
    duplicate = dict(DIRECTORY, url="https://clutch.co/profile/silver-river-2")
    asyncio.run(run(cfg, "quick", offline=True, records=[DIRECTORY, duplicate]))
    assert len(session.scalars(select(DirectoryProfile)).all()) == 2
    assert session.scalar(select(Company)) is None


def test_url_authority_not_truncated():
    row = dict(DIRECTORY, text="Website https://silverriverfoods.com@other.com/")
    assert not list(leads(row, "IT"))


def test_legal_suffix_can_be_part_of_brand():
    assert brand_matches("Example Corp", "https://examplecorp.com")
    assert brand_matches("Salt & Pepper LLP", "https://salt-and-pepper.in")
    assert not brand_matches("Salt & Pepper LLP", "https://saltpepper.in")


def test_errors_without_results():
    site = "https://example.com"
    rows = parse("fetch", {"errors": [{"url": site, "error": "do not persist"}]}, site)
    assert rows == [dict(url=site, text="", failure="provider URL error")]
