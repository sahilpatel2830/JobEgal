"""Synthetic public documents only. No external HTTP or provider credentials."""

import asyncio
import json
import sys

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.models import (
    ApiUsage,
    CareerPage,
    Company,
    Job,
    PublicRequest,
    VacancyObservation,
)
from jobegal.vacancies.__main__ import main
from jobegal.vacancies.ats import ADAPTERS, detect, tenant
from jobegal.vacancies.extract import generic, portal
from jobegal.vacancies.normalize import experience, geography, normalize
from jobegal.vacancies.plan import Record
from jobegal.vacancies.public import (
    Denied,
    allowed,
    public_ip,
    robots_policy,
    safe_url,
)
from jobegal.vacancies.runner import run

ROOT = "https://example.com/"
SITE = ROOT + "careers"
BOARD = "https://jobs.lever.co/example"
CARD = '<div class="job-card" data-job-id="123"><h2>Python Developer</h2><span class="location">Ahmedabad</span><div class="description">Backend</div><a class="apply" href="/apply/123">Apply</a></div>'


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "test.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    config = Settings(_env_file=None, vacancy_paths={"example.com": ["/"]})
    with Session(make_engine(config)) as db:
        db.add(
            Company(
                id=1,
                name="Example Foods",
                industry="FMCG",
                domain="example.com",
                source_url=ROOT,
                verification_status="corroborated",
                location="Ahmedabad",
            )
        )
        db.commit()
    return config


@pytest.fixture
def db(cfg):
    with Session(make_engine(cfg)) as session:
        yield session


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def doc(content, url=SITE, **kw):
    return Record(company_id=1, url=url, content=content, **kw)


async def dns(h):
    return ["93.184.216.34"]


def scan(cfg, *records, handler=None, mode="quick", **opts):
    def fail(req):
        pytest.fail("unmocked HTTP")

    return asyncio.run(
        run(
            cfg,
            mode,
            records=records,
            resolver=dns,
            transport=httpx.MockTransport(handler or fail),
            **opts,
        )
    )


@pytest.mark.parametrize(
    "path",
    [
        "careers",
        "career",
        "jobs",
        "join-us",
        "work-with-us",
        "opportunities",
        "open-positions",
        "vacancies",
        "recruitment",
        "life-at",
        "current-openings",
    ],
)
def test_candidate(path):
    assert portal(ROOT + path)
    assert not portal(ROOT + "jobsworth")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://[::1]/",
        "https://example.com:22",
        "https://example.com@evil.com",
        "https://example.com/%2e%2e/admin",
        "https://example.com/%252fsecret",
        "https://example.com/a?token=abc",
        "https://example.com/secret%2fthing",
        "https://linkedin.com/in/name",
    ],
)
def test_unsafe(url):
    with pytest.raises(ValueError):
        safe_url(url)


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "169.254.169.254",
        "192.168.1.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "192.0.2.33",
        "fc00::1",
    ],
)
def test_dns(ip):
    with pytest.raises(Denied):
        public_ip(["8.8.8.8", ip])


def test_path_permission():
    allowed(SITE + "/engineering", {"example.com": ["/careers"]})
    with pytest.raises(Denied):
        allowed(SITE + "-private", {"example.com": ["/careers"]})
    assert (
        safe_url("../jobs?utm_source=x&page=2", SITE + "/engineering")
        == ROOT + "jobs?page=2"
    )


def test_robots():
    assert robots_policy("User-agent: *\nCrawl-delay: 5", SITE) == 5
    with pytest.raises(Denied):
        robots_policy("User-agent: *\nDisallow: /*private", SITE + "/private")
    with pytest.raises(Denied):
        robots_policy("User-agent: *\nDisallow: /careers", SITE)


@pytest.mark.parametrize(
    "site,name",
    [
        ("boards.greenhouse.io", "greenhouse"),
        ("jobs.lever.co", "lever"),
        ("jobs.ashbyhq.com", "ashby"),
        ("careers.smartrecruiters.com", "smartrecruiters"),
        ("dept.wd5.myworkdayjobs.com", "workday"),
        ("jobs.successfactors.eu", "successfactors"),
        ("fa.oraclecloud.com", "oracle"),
        ("team.icims.com", "icims"),
        ("jobs.jobvite.com", "jobvite"),
        ("team.recruitee.com", "recruitee"),
        ("apply.workable.com", "workable"),
        ("team.bamboohr.com", "bamboohr"),
        ("team.zohorecruit.in", "zoho"),
        ("team.darwinbox.in", "darwinbox"),
        ("team.freshteam.com", "freshteam"),
        ("team.keka.com", "keka"),
        ("ats.rippling.com", "rippling"),
        ("team.teamtailor.com", "teamtailor"),
    ],
)
def test_detect(site, name):
    assert detect("https://" + site + "/example") == name
    assert not detect("https://" + site + ".other.org/example")


def test_greenhouse():
    a = ADAPTERS["greenhouse"]
    board = "https://boards.greenhouse.io/example"
    url, _ = a.listing(board, "example")
    raw = {
        "id": 1,
        "title": "AI Engineer",
        "departments": [{"name": "Data"}],
        "offices": [{"name": "India"}],
        "location": {"name": "Remote India"},
        "absolute_url": board + "/jobs/1",
    }
    batch = a.parse(url, {"jobs": [raw]}, board)
    assert batch.follow[0]["url"].endswith("/jobs/1")
    row = a.parse(
        batch.follow[0]["url"],
        dict(raw, content="&lt;p&gt;Python&lt;/p&gt;"),
        board,
        True,
    ).jobs[0]
    assert (
        row["department"][0]["name"] == "Data" and row["apply"] == raw["absolute_url"]
    )
    assert normalize(row, url, "greenhouse", "greenhouse")["description"] == "Python"


def test_smart():
    a = ADAPTERS["smartrecruiters"]
    board = "https://careers.smartrecruiters.com/example"
    url, _ = a.listing(board, "example")
    raw = dict(id="123", name="Platform engineer")
    batch = a.parse(url, dict(content=[raw], totalFound=2), board)
    assert batch.follow[0]["offset"] == 1
    detail = a.parse(
        batch.follow[1]["url"],
        dict(
            raw,
            applyUrl=board + "/apply",
            jobAd={"sections": {"jobDescription": {"text": "Data"}}},
        ),
        board,
        True,
    )
    assert detail.jobs[0]["description"] == "Data"


def test_workday():
    a = ADAPTERS["workday"]
    board = "https://example.wd5.myworkdayjobs.com/en-US/India"
    assert tenant(board) == "example/India"
    url, body = a.listing(board, tenant(board))
    assert body["offset"] == 0 and tenant(url) == tenant(board)
    b = a.parse(
        url,
        dict(
            total=2,
            jobPostings=[
                dict(
                    title="Engineer",
                    externalPath="/job/India/AI_1",
                    locationsText="India",
                )
            ],
        ),
        board,
    )
    assert b.follow[0]["body"]["offset"] == 1
    d = a.parse(
        b.follow[1]["url"],
        dict(jobPostingInfo=dict(title="Engineer", jobReqId="R1", jobDescription="ML")),
        board,
        True,
    )
    assert d.jobs[0]["requisition"] == "R1"


def test_ashby():
    a = ADAPTERS["ashby"]
    board = "https://jobs.ashbyhq.com/example"
    url, _ = a.listing(board, "example")
    assert tenant(url) == "example"
    b = a.parse(
        url,
        dict(
            jobs=[
                dict(
                    title="ML",
                    jobUrl=board + "/1",
                    applyUrl=board + "/1/apply",
                    descriptionPlain="RAG",
                ),
                {"isListed": False},
            ]
        ),
        board,
    )
    assert len(b.jobs) == 1 and b.jobs[0]["description"] == "RAG"


def test_lever(cfg, db):
    root = doc(f'<footer><a href="{BOARD}">Join us</a></footer>', ROOT)
    jobs = doc(
        [
            dict(
                id=str(i),
                text="Backend Engineer",
                categories=dict(location="GIFT City", team="AI"),
                hostedUrl=BOARD + f"/{i}",
                applyUrl=BOARD + f"/{i}/apply",
                descriptionPlain="Python",
            )
            for i in (1, 2)
        ],
        BOARD,
    )
    for _ in range(2):
        result = scan(cfg, root, jobs)
        assert result["status"] == "complete", result
    assert count(db, Job) == 2 and count(db, VacancyObservation) == 4
    assert db.scalar(select(CareerPage.verification_status)) == "verified"
    assert db.scalar(select(Job.application_url)).endswith("/apply")
    assert not count(db, ApiUsage) and not count(db, PublicRequest)


def test_ownership(cfg, db):
    result = scan(cfg, doc([dict(text="Title")], BOARD))
    assert result["jobs"] == 0
    result = scan(
        cfg, doc('<footer><a href="https://other.org/jobs">Careers</a></footer>', ROOT)
    )
    assert (
        result["status"] == "partial"
        and db.scalar(select(CareerPage.verification_status)) == "rejected"
    )


def test_navigation(cfg, db):
    root = doc('<a href="/careers">Join us</a><a href="/india/jobs">Jobs</a>', ROOT)
    result = scan(
        cfg, root, doc(CARD), doc(CARD.replace("123", "456"), ROOT + "india/jobs")
    )
    assert result["jobs"] == 2 and count(db, CareerPage) == 2
    assert count(db, VacancyObservation) == 2


def test_sitemap():
    assert generic(
        ROOT + "sitemap.xml",
        f"<urlset><url><loc>{SITE}</loc></url></urlset>",
        "application/xml",
    ).portals == [SITE]


def test_jsonld():
    data = {
        "@graph": [
            {
                "@type": "JobPosting",
                "title": "Dev",
                "identifier": {"value": "abc"},
                "jobLocation": {
                    "address": {"addressCountry": "IN", "addressLocality": "Ahmedabad"}
                },
                "description": "Python",
                "validThrough": "2026-08-01",
            }
        ]
    }
    batch = generic(
        SITE,
        '<script type="application/ld+json">' + json.dumps(data) + "</script>" + CARD,
    )
    assert len(batch.jobs) == 1
    job = normalize(batch.jobs[0], SITE, None, batch.method)
    assert job["external_id"] == "abc" and json.loads(job["details"])["country"] == "IN"


def test_embedded():
    b = generic(
        SITE,
        '<script type="application/json">{"jobs":[{"title":"ML","description":"Data"}],"next":"/career?cursor=x"}</script>',
    )
    assert b.jobs and "cursor=x" in b.follow[0]["url"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2–4 years", (2, 4)),
        ("3+ years", (3, None)),
        ("up to 5 yrs", (None, 5)),
        ("no experience stated", (None, None)),
    ],
)
def test_experience(text, expected):
    assert experience(text) == expected


@pytest.mark.parametrize(
    "loc,result",
    [
        ("Ahmedabad", "Ahmedabad"),
        ("Amdavad", "Ahmedabad"),
        ("Gandhi Nagar", "Gandhinagar"),
        ("GIFT-City", "GIFT City"),
        ("Remote US", "Remote US"),
        ("Remote India", "Remote India"),
        (None, None),
    ],
)
def test_geo(loc, result):
    assert geography(loc, None, None) == result


def test_nulls():
    job = normalize({"title": "Associate", "id": "abc"}, SITE, None, "generic")
    details = json.loads(job["details"])
    assert all(
        details[k] is None
        for k in (
            "published",
            "minimum",
            "required",
            "salary",
            "arrangement",
            "country",
        )
    )
    assert job["normalized_location"] is None


def test_partial(cfg, db):
    first = doc(CARD + '<a rel="next" href="?page=2">Next</a>')
    result = scan(
        cfg,
        first,
        doc(CARD + '<a rel="next" href="?page=2">Next</a>', SITE + "?page=2"),
    )
    assert result["status"] == "partial" and "repeated page" in result["issues"]
    assert count(db, Job) == 1


def test_closed(cfg, db):
    scan(cfg, doc(CARD))
    scan(cfg, doc(""), mode="deep")
    assert db.scalar(select(Job.status)) == "listed at source"
    scan(cfg, doc(CARD.replace("data-job-id", 'data-status="closed" data-job-id')))
    assert db.scalar(select(Job.status)) == "explicitly closed"


def test_limits(cfg, db):
    assert (
        scan(cfg, doc(CARD + CARD.replace("123", "456")), max_jobs=1)["status"]
        == "job limit"
    )
    assert count(db, Job) == 1
    assert (
        scan(cfg, doc(CARD), doc(CARD, ROOT + "jobs"), max_pages=1)["status"]
        == "partial"
    )
    assert scan(cfg, doc(""), dry_run=True)["limits"]["jobs"] == 200


def test_dashboard(cfg, db):
    scan(cfg, doc(CARD))
    app = AppTest.from_file("../jobegal/dashboard.py").run(timeout=20)
    assert not app.error and not app.exception and app.metric[1].value == "1"


def test_cli(cfg, tmp_path, monkeypatch, capsys):
    path = tmp_path / "records.jsonl"
    path.write_text(doc(CARD).model_dump_json())
    monkeypatch.setattr(sys, "argv", ["vacancies", "quick", "--records", str(path)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["jobs"] == 1 and result["http"] == 0


@pytest.fixture
def delays(monkeypatch):
    observed = []

    async def sleep(value):
        observed.append(value)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return observed


def response(text, media="text/html", status=200, **headers):
    return httpx.Response(status, text=text, headers={"content-type": media, **headers})


def rules():
    return response("User-agent: *\nAllow: /", "text/plain")


def test_cache_and_pinning(cfg, db, delays):
    def handler(req):
        assert req.url.host == "93.184.216.34"
        assert (
            req.headers["Host"] == "example.com"
            and req.extensions["sni_hostname"] == "example.com"
        )
        if req.url.path == "/robots.txt":
            return rules()
        if req.url.path == "/":
            return response('<nav><a href="/careers">Careers</a></nav>')
        return response(CARD)

    first = scan(cfg, handler=handler)
    assert first["jobs"] == 1 and first["http"] == 3, first
    assert scan(cfg)["http"] == 0 and count(db, Job) == 1
    assert max(delays) >= 1


@pytest.mark.parametrize(
    "location",
    [
        "https://127.0.0.1/a",
        "https://example.com.other.org",
        "http://example.com",
        "https://example.com/private",
    ],
)
def test_redirect(cfg, delays, location):
    cfg.vacancy_paths = {"example.com": ["/careers"]}

    def handler(req):
        if req.url.path == "/robots.txt":
            return rules()
        assert req.url.path == "/careers"
        return httpx.Response(302, headers={"location": location})

    with Session(make_engine(cfg)) as db:
        db.add(CareerPage(url=SITE, source_url=ROOT, company_id=1))
        db.commit()
    result = scan(cfg, handler=handler)
    assert result["status"] == "partial" and result["http"] == 2, result


def test_no_robots_bypass(cfg):
    def handler(req):
        assert req.url.path == "/robots.txt"
        return response("User-agent: *\nDisallow: /", "text/plain")

    result = scan(cfg, handler=handler)
    assert result["http"] == 1 and "robots denied" in result["issues"]


@pytest.mark.parametrize(
    "reason", ["size", "media", "captcha", "error", "malformed", "empty", "throttle"]
)
def test_gateway_rejections(cfg, delays, reason):
    def handler(req):
        if req.url.path == "/robots.txt":
            return rules()
        if reason == "size":
            return response(CARD, **{"content-length": "3000000"})
        if reason == "media":
            return response(CARD, "image/png")
        if reason == "captcha":
            return response('<div id="captcha"></div>' + CARD)
        if reason == "error":
            return response("down", status=503)
        if reason == "throttle":
            return response("slow", status=429, **{"retry-after": "60"})
        if reason == "malformed":
            return response("{", "application/json")
        return response("")

    result = scan(cfg, handler=handler)
    assert result["status"] == "partial" and result["jobs"] == 0, result
    assert result["http"] == (3 if reason == "error" else 2)
    if reason == "throttle":
        assert scan(cfg)["http"] == 0


def test_limits_and_resume(cfg, delays):
    def handler(req):
        if req.url.path == "/robots.txt":
            return rules()
        raise asyncio.CancelledError

    result = scan(cfg, handler=handler, max_http=2)
    assert result["status"] == "cancelled" and result["http"] == 2
    next_run = scan(cfg, mode="resume", run_id=result["run_id"])
    assert next_run["status"] == "HTTP limit" and next_run["http"] == 2
    assert scan(cfg, mode="resume", run_id=result["run_id"]) == next_run


def test_timeout_recovery(cfg):
    async def slow(req):
        await asyncio.sleep(10)

    first = scan(cfg, handler=slow, duration=0.25)
    assert first["status"] == "paused"
    assert first["http"] == 1


def test_budget(cfg, db, delays):
    from pydantic import SecretStr

    cfg.tinyfetch_enabled = cfg.firecrawl_enabled = cfg.tinysearch_enabled = True
    cfg.permitted_sites = ["example.com"]
    cfg.tinyfish_api_key = cfg.firecrawl_api_key = SecretStr("test-only")

    def handler(req):
        assert req.url.host == "93.184.216.34"
        return rules() if req.url.path == "/robots.txt" else response("<html></html>")

    result = scan(cfg, handler=handler, mode="maximum")
    assert "unverified or stale free quota" in result["issues"] and result["api"] == 0


def test_provider_failure(cfg, delays):
    from datetime import UTC, datetime, timedelta

    from pydantic import SecretStr

    from jobegal.config import FreeGrant

    instant = datetime.now(UTC)
    cfg.tinyfetch_enabled = True
    cfg.permitted_sites = ["example.com"]
    cfg.tinyfish_api_key = SecretStr("mock-key")
    cfg.free_grants = {
        "tinyfish": FreeGrant(
            confirmed_at=instant,
            expires_at=instant + timedelta(hours=1),
            available=1,
            max_credits={"fetch": 1},
            price_usd=0,
            hard_free_cap=True,
        )
    }

    def handler(req):
        if req.url.host == "api.fetch.tinyfish.ai":
            return httpx.Response(401)
        return (
            rules()
            if req.url.path == "/robots.txt"
            else response("<div id='app'></div>")
        )

    result = scan(cfg, handler=handler)
    assert result["api"] == 1 and "HTTP 401" in result["issues"], result


def test_mixed_jsonld():
    b = generic(SITE, '<script type="application/ld+json">{</script>' + CARD)
    assert b.jobs and b.issues


def test_workday_listing_detail_identity(cfg, db):
    base = "https://example.wd5.myworkdayjobs.com"
    board = base + "/en-US/India"
    listing = doc(
        {
            "total": 1,
            "jobPostings": [
                {
                    "title": "AI Engineer",
                    "externalPath": "/job/India/AI_1",
                    "locationsText": "India",
                }
            ],
        },
        board,
    )
    detail = doc(
        {
            "jobPostingInfo": {
                "title": "AI Engineer",
                "jobReqId": "R1",
                "jobDescription": "Python",
            }
        },
        base + "/wday/cxs/example/India/job/India/AI_1",
    )
    result = scan(cfg, doc(f'<a href="{board}">Careers</a>', ROOT), listing, detail)
    assert result["jobs"] == 1 and result["status"] == "complete", result
    assert db.scalar(select(Job)).requisition == "R1"
    assert count(db, VacancyObservation) == 2


def test_filtered_workday_pages(cfg, delays):
    host = "example.wd5.myworkdayjobs.com"
    cfg.vacancy_paths[host] = ["/"]
    cfg.vacancy_workday = True
    cfg.vacancy_workday_locations = {"example/India": ["facet-id"]}
    bodies = []

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if req.method == "POST":
            bodies.append(json.loads(req.content))
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "jobPostings": []
                    if len(bodies) > 1
                    else [{"title": "AI", "externalPath": "/job/AI"}],
                },
            )
        if req.url.host == host:
            return httpx.Response(
                200, json={"jobPostingInfo": {"title": "AI", "jobReqId": "R1"}}
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=f'<a href="https://{host}/en-US/India">Jobs</a>',
        )

    result = scan(cfg, handler=handler)
    assert [b["offset"] for b in bodies] == [0, 1], result
    assert all(b["appliedFacets"] == {"locations": ["facet-id"]} for b in bodies)
    assert (
        "reported count not reached" in result["issues"]
        and result["status"] == "partial"
    )


def test_ignore_article_and_ambiguous_cards(cfg):
    assert not generic(
        SITE,
        '<script type="application/ld+json">{"@type":"Article","title":"Blog","description":"News"}</script>',
    ).jobs
    result = scan(
        cfg,
        doc(
            {
                "jobs": [
                    {"title": "AI", "description": "Python"},
                    {"title": "Dev", "description": "Go"},
                ]
            }
        ),
    )
    assert result["jobs"] == 0 and result["skipped"] == 2


@pytest.mark.parametrize("reverse", [True, False])
def test_card_detail_with_new_identifier(cfg, db, reverse):
    listing = doc(
        '<div class="job-card"><h2><a href="/jobs/backend">Backend Developer</a></h2></div>'
    )
    detail = doc(
        '<script type="application/ld+json">{"@type":"JobPosting","title":"Backend Developer","identifier":"dev1","description":"FastAPI"}</script>',
        ROOT + "jobs/backend",
    )
    result = scan(cfg, *([detail, listing] if reverse else [listing, detail]))
    assert result["jobs"] == 1, result
    assert db.scalar(select(Job)).external_id == "dev1"
    assert count(db, VacancyObservation) == 2
    assert (
        scan(cfg, *([listing, detail] if reverse else [detail, listing]))["jobs"] == 1
    )
    assert count(db, Job) == 1


def test_cursor_and_load_more(cfg):
    result = scan(
        cfg,
        doc(CARD + '<button data-load-more="?cursor=abc">Load more</button>'),
        doc(CARD.replace("123", "124"), SITE + "?cursor=abc"),
    )
    assert result["jobs"] == 2 and result["status"] == "complete", result


def test_pdf_text(monkeypatch):
    from types import SimpleNamespace

    page = SimpleNamespace(extract_text=lambda: "Position: Python Developer\nAhmedabad")
    monkeypatch.setattr(
        "jobegal.vacancies.extract.PdfReader",
        lambda stream: SimpleNamespace(is_encrypted=False, pages=[page] * 6),
    )
    b = generic(SITE, b"fixture", "application/pdf")
    assert b.jobs[0]["title"] == "Python Developer" and "PDF page cap" in b.issues


def test_tls_per_hostname_with_shared_ip_and_proxy_env(cfg, monkeypatch, delays):
    import ssl

    import httpcore
    from httpcore._backends.auto import AutoBackend

    monkeypatch.setenv("HTTPS_PROXY", "http://unused.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://unused.invalid:3128")
    monkeypatch.setenv("NO_PROXY", "")
    cfg.vacancy_paths["jobs.example.com"] = ["/"]
    names = []

    class Stream(httpcore.AsyncMockStream):
        async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            assert (
                ssl_context.check_hostname
                and ssl_context.verify_mode == ssl.CERT_REQUIRED
            )
            names.append(server_hostname)
            return self

    responses = iter(
        [
            ("text/plain", "User-agent: *\nAllow: /"),
            ("text/html", '<a href="https://jobs.example.com/">Careers</a>'),
            ("text/plain", "User-agent: *\nAllow: /"),
            ("text/html", CARD),
        ]
    )

    async def connect(self, host, port, **kwargs):
        assert (host, port) == ("93.184.216.34", 443)
        media, body = next(responses)
        return Stream(
            [
                f"HTTP/1.1 200 OK\r\nContent-Type: {media}\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode()
            ]
        )

    monkeypatch.setattr(AutoBackend, "connect_tcp", connect)
    result = asyncio.run(run(cfg, "quick", resolver=dns))
    assert result["jobs"] == 1, result
    assert names == ["example.com"] * 2 + ["jobs.example.com"] * 2


@pytest.mark.parametrize("policy", ["path", "robots"])
def test_cached_response_rechecks_permissions(cfg, db, delays, policy):
    assert (
        scan(
            cfg,
            handler=lambda req: (
                rules() if req.url.path == "/robots.txt" else response(CARD)
            ),
        )["jobs"]
        == 1
    )
    if policy == "path":
        cfg.vacancy_paths = {"example.com": ["/public"]}
    else:
        db.scalar(
            select(PublicRequest).filter_by(media="text/plain")
        ).content = b"User-agent: *\nDisallow: /"
        db.commit()
    result = scan(cfg)
    assert result["jobs"] == result["http"] == 0 and result["status"] == "partial"
    assert count(db, VacancyObservation) == 1


def test_closure_and_relisting(cfg, db):
    scan(cfg, doc(CARD.replace("data-job-id", 'data-status="closed" data-job-id')))
    scan(cfg, doc(CARD))
    job = db.scalar(select(Job))
    assert job.status == "listed at source" and job.verification_status == "unverified"
    assert not job.verified_at
    history = db.scalars(
        select(VacancyObservation).order_by(VacancyObservation.id)
    ).all()
    assert [json.loads(o.evidence)["status"] for o in history] == ["closed", None]


def test_listing_detail_listing_quality(cfg, db):
    board = "https://boards.greenhouse.io/example"
    nav = doc(f'<a href="{board}">Careers</a>', ROOT)
    url = ADAPTERS["greenhouse"].listing(board, "example")[0].split("?")[0] + "/1"
    row = dict(id=1, title="Developer", absolute_url=board + "/jobs/1")
    rich = dict(
        row,
        title="Python Developer",
        content="FastAPI and Django",
        location={"name": "Ahmedabad"},
        departments=[{"name": "AI"}],
    )
    assert scan(cfg, nav, doc({"jobs": [row]}, board), doc(rich, url))["jobs"] == 1
    for summary in [
        dict(
            row, content="Brief", location={"name": "Other"}, offices=[{"name": "GIFT"}]
        ),
        row,
    ]:
        scan(cfg, nav, doc({"jobs": [summary]}, board))
    job = db.scalar(select(Job))
    assert (job.title, job.description, job.location) == (
        "Python Developer",
        "FastAPI and Django",
        "Ahmedabad",
    )
    assert job.source_url == url
    d = json.loads(job.details)
    assert (
        d["confidence"] == "high" and d["department"] == "AI" and d["offices"] == "GIFT"
    )
    assert d["field_sources"]["description"]["url"] == url
    assert d["field_sources"]["offices"]["url"] != url
    assert count(db, VacancyObservation) == 4


@pytest.mark.parametrize(
    "extra", [{"meta": {"total": 2}}, {"nextCursor": "unknown"}, {"errors": ["failed"]}]
)
def test_ats_incomplete_with_job(cfg, extra):
    board = "https://boards.greenhouse.io/example"
    row = dict(id=1, title="Developer", content="AI", absolute_url=board + "/jobs/1")
    result = scan(
        cfg,
        doc(f'<a href="{board}">Careers</a>', ROOT),
        doc(dict(jobs=[row], **extra), board),
    )
    assert result["jobs"] == 1 and result["status"] == "partial"


@pytest.mark.parametrize(
    "suffix",
    [
        "<button>Load more</button>",
        '<a rel="next" href="?page=2">Next</a>',
        '<div class="pagination"><a href="?p=3">3</a></div>',
    ],
)
def test_unresolved_continuation(cfg, suffix):
    assert scan(cfg, doc(CARD + suffix))["status"] == "partial"


def test_generic_ats_is_partial(cfg):
    board = "https://example.bamboohr.com/careers"
    result = scan(cfg, doc(f'<a href="{board}">Careers</a>', ROOT), doc(CARD, board))
    assert (
        "generic ATS coverage only" in result["issues"]
        and result["status"] == "partial"
    )


@pytest.mark.parametrize(
    "apply",
    [
        "https://jobs.lever.co/other/apply",
        "https://evil.jobs.lever.co/example/apply",
        "https://api.lever.co/wrong/path/example/apply",
        "https://unrelated.org/apply",
    ],
)
def test_application_ownership(cfg, db, apply):
    row = dict(id="1", text="AI Engineer", hostedUrl=BOARD + "/1", applyUrl=apply)
    result = scan(cfg, doc(f'<a href="{BOARD}">Careers</a>', ROOT), doc([row], BOARD))
    assert result["status"] == "partial" and result["jobs"] == 1
    assert db.scalar(select(Job)).application_url is None


def test_tls_certificate_hostname_offline(tmp_path):
    """Exchange real TLS handshake bytes exclusively through in-memory BIOs."""
    import ssl
    import subprocess

    from jobegal.vacancies.public import pinned_client

    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=example.com",
            "-addext",
            "subjectAltName=DNS:example.com",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    seen = []
    server.set_servername_callback(lambda sock, name, ctx: seen.append(name))

    async def check():
        async with pinned_client() as direct:
            context = direct._transport._pool._ssl_context
            context.load_verify_locations(cafile=str(cert))

            def handshake(name):
                incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
                client = context.wrap_bio(incoming, outgoing, server_hostname=name)
                peer = server.wrap_bio(outgoing, incoming, server_side=True)
                for _ in range(8):
                    for endpoint in (client, peer):
                        try:
                            endpoint.do_handshake()
                        except ssl.SSLWantReadError:
                            continue
                        if endpoint is client:
                            return
                pytest.fail("TLS handshake stalled")

            handshake("example.com")
            with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch"):
                handshake("jobs.example.com")

    asyncio.run(check())
    assert seen == ["example.com", "jobs.example.com"]


def test_second_http_page_fails(cfg, delays):
    def handler(req):
        if req.url.path == "/robots.txt":
            return rules()
        if req.url.query:
            return response("unavailable", status=503)
        return response(CARD + '<a href="?page=2" rel="next">Next</a>')

    result = scan(cfg, handler=handler)
    assert result["jobs"] == 1 and result["status"] == "partial"
    assert "HTTP 503" in result["issues"]
