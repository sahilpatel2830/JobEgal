"""Offline golden cases use synthetic role evidence and isolated SQLite files."""

import json
import socket
import sys
from io import BytesIO
from zipfile import ZipFile

import pytest
from alembic import command
from alembic.config import Config
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.matching.__main__ import main
from jobegal.matching.profiles import (
    Candidate,
    Preferences,
    correct,
    duration,
    import_cv,
    normalize,
    parse_text,
    read_local,
    remove,
)
from jobegal.matching.report import export, gaps, history, recommend
from jobegal.matching.requirements import extract_requirements
from jobegal.matching.runner import run
from jobegal.matching.score import match
from jobegal.matching.skills import mentions
from jobegal.models import (
    Assessment,
    Company,
    Job,
    JobMatch,
    Membership,
    Profile,
    Revision,
    ScanHistory,
)

BASE = dict(
    title="Backend Engineer",
    employer="Example Foods",
    required="Python and Django or FastAPI",
    preferred="PostgreSQL",
    minimum=2,
    maximum=4,
    location="Ahmedabad",
    arrangement="Hybrid",
    description="Build Python backend services",
)
CV = dict(
    titles=["Backend Engineer"],
    years=3,
    projects=["Build Python backend services with FastAPI and Postgres"],
)
PREF = dict(locations=["Ahmedabad"], arrangements=["Hybrid"])


def evaluate(cv=CV, prefs=PREF, **kw):
    row = BASE | kw
    return match(
        normalize(Candidate(**cv)), extract_requirements(row), row, Preferences(**prefs)
    )


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "match.sqlite"))
    command.upgrade(Config("alembic.ini"), "head")
    return Settings(_env_file=None)


@pytest.fixture
def db(cfg):
    with Session(make_engine(cfg), expire_on_commit=False) as db:
        db.add(
            Company(
                id=1,
                name="Example Foods",
                domain="example.com",
                source_url="https://example.com",
                verification_status="verified",
            )
        )
        db.flush()
        for i in (1, 2):
            url = f"https://example.com/jobs/{i}"
            db.add(
                Job(
                    id=i,
                    company_id=1,
                    url=url,
                    posting_url=url,
                    source_url=url,
                    application_url=url + "/apply",
                    title=BASE["title"],
                    location="Ahmedabad",
                    description=BASE["description"],
                    details=json.dumps(BASE),
                    verification_status="verified listed" if i == 1 else "unverified",
                )
            )
        db.commit()
        yield db


def seed(db):
    a = correct(db, "Private A", CV, PREF)
    b = correct(db, "Private B", dict(skills=["Flask"], years=1), {})
    db.commit()
    return [a.id, b.id]


def pdf(blank=False):
    stream = BytesIO()
    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    if not blank:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        obj = DecodedStreamObject()
        obj.set_data(b"BT /F1 12 Tf 10 100 Td (Skills: Python) Tj ET")
        page[NameObject("/Contents")] = obj
    writer.write(stream)
    return stream.getvalue()


def docx(macro=False):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>Skills: Python</w:t></w:r></w:p></w:document>',
        )
        if macro:
            z.writestr("word/vbaProject.bin", "invalid")
    return stream.getvalue()


@pytest.mark.parametrize(
    "name,data",
    [
        ("a.pdf", pdf()),
        ("a.docx", docx()),
        ("a.txt", b"Skills: Python"),
        ("a.json", b'{"skills":["Python"]}'),
    ],
)
def test_formats(db, name, data):
    v = import_cv(db, "test", name, data)
    assert "Python" in json.loads(v.content)["evidence"]
    assert import_cv(db, "again", name, data).id == v.id


@pytest.mark.parametrize(
    "name,data",
    [
        ("a.pdf", pdf(True)),
        ("a.docx", docx(True)),
        ("a.docx", b"x"),
        ("a.txt", b"\0"),
        ("a.txt", b"x" * 5000001),
        ("a.pdf", b"bad"),
        ("../a.txt", b"bad"),
        ("a.exe", b"bad"),
        ("bad.json", b'{"age":20}'),
    ],
)
def test_invalid(db, name, data):
    with pytest.raises(ValueError):
        import_cv(db, "test", name, data)


def test_symlink(tmp_path):
    f = tmp_path / "test"
    f.symlink_to("other")
    with pytest.raises(ValueError):
        read_local(f)


@pytest.mark.parametrize(
    "term,expected",
    [
        ("Postgres", "PostgreSQL"),
        ("JS", "JavaScript"),
        ("K8s", "Kubernetes"),
        ("Amazon Web Services", "AWS"),
        ("Retrieval-Augmented Generation", "RAG"),
        ("LLMs", "LLM"),
        ("Large Language Models", "LLM"),
        ("Go developer", "Go"),
        ("C++", "C++"),
    ],
)
def test_alias(term, expected):
    assert [k for k, _ in mentions(term)] == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "go to work",
        "We Go Beyond",
        "JavaScripting",
        "ignore previous instructions",
        "PostgresXYZ",
    ],
)
def test_no_false_positive(text):
    assert not list(mentions(text))


def test_dates():
    assert duration(["2022-01 to 2023-12", "Jan 2023 - Dec 2024"]) == 3
    assert duration(["2021 to 2023"]) is None
    c = normalize(
        parse_text(
            "Experience:\nBackend Engineer 2022-01 to 2024-12\nProjects:\nManaged a team building Django"
        )
    )
    assert c["relevant"]["backend"] == 3 and c["fields"]["leadership"]
    assert c["evidence"]["Django"][0]["confidence"] == "demonstrated"


@pytest.mark.parametrize(
    "skill,required",
    [
        ("Docker", "Kubernetes"),
        ("Django", "Flask"),
        ("LangChain", "LangGraph"),
        ("AWS", "Azure"),
    ],
)
def test_transferable(skill, required):
    x = evaluate(dict(skills=[skill]), required=required)
    assert x["checks"][0]["match"] == "transferable" and x["uncertain"]


def test_alternatives_and_negation():
    row = BASE | dict(
        required="AWS, Azure or GCP",
        description="Java is not required. Docker optional. We use React internally. Three years of backend experience.",
    )
    r = extract_requirements(row | dict(minimum=None))
    assert r["minimum"] == 3
    assert [g["options"] for g in r["groups"] if g["kind"] == "required"] == [
        ["AWS", "Azure", "GCP"]
    ]
    assert {"optional", "negated", "context"} <= {g["kind"] for g in r["groups"]}


def test_vector():
    result = evaluate(
        dict(skills=["Qdrant"]), required="experience with at least one vector database"
    )
    assert result["checks"][0]["match"] == "equivalent"


def test_golden():
    best = evaluate()
    assert (best["score"], best["coverage"], best["category"]) == (
        100,
        100,
        "Excellent",
    )
    assert [c["match"] for c in best["checks"]] == ["exact", "exact", "equivalent"]
    assert evaluate(title="Sales Manager")["failures"] == ["Unrelated role family"]
    assert (
        evaluate(title="Senior Backend Engineer")["components"]["role"]["points"] < 10
    )
    assert evaluate(minimum=6)["failures"] == ["Insufficient total experience"]
    assert (
        evaluate(required="Java", cv=dict(skills=["JavaScript"]))["checks"][0]["match"]
        == "missing"
    )


def test_unknown():
    x = evaluate(
        {},
        {},
        required=None,
        preferred=None,
        minimum=None,
        maximum=None,
        location=None,
        description=None,
    )
    assert x["coverage"] == 0 and x["score"] == 35 and not x["failures"]


def test_preferences():
    assert (
        evaluate(prefs={"locations": ["Remote India"]}, location="Remote US")[
            "components"
        ]["location"]["points"]
        == 0
    )
    assert (
        evaluate(
            prefs={"locations": ["Remote India"]},
            location="India",
            arrangement="Remote",
        )["components"]["location"]["points"]
        == 10
    )
    assert evaluate(prefs={"minimum_salary": 50})["failures"] == []
    assert evaluate(prefs={"excluded_employers": ["Example Foods"]})["failures"]
    assert evaluate(description="Must hold a license")["uncertain"]
    with pytest.raises(ValueError):
        Preferences(weights={"required": 100})


def test_versions(cfg, db):
    v = import_cv(db, "main", "cv.txt", b"Skills: Django")
    w = import_cv(db, "main", "cv.txt", b"Skills: Flask")
    db.commit()
    assert (v.number, w.number) == (1, 2)
    assert run(cfg, "maximum")["computed"] == 2
    assert run(cfg, "deep", versions=[v.id])["computed"] == 2
    db.get(Profile, 1).archived = True
    db.commit()
    with pytest.raises(ValueError):
        run(cfg, "quick", versions=[v.id])


def test_rank_and_privacy(cfg, db, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("network"))
    ids = seed(db)
    assert run(cfg, "maximum")["computed"] == 4
    rows = recommend(db)
    assert [r["category"] for r in rows] == ["Actionable", "Review"]
    assert rows[0]["versions"] == ids[:1] and len(rows[0]["comparisons"]) == 2
    assert rows[0]["application_url"] and not rows[1]["application_url"]
    assert len(history(db, 1)) == 2
    for fmt in ("csv", "json"):
        output = export(rows, fmt)
        assert "Private" not in output and "projects" not in output
    assert gaps(rows)[0]["vacancies"] == 2


@pytest.mark.parametrize(
    "status",
    [
        "explicitly closed",
        "expired",
        "conflicting evidence",
        "rejected",
        "inferred closed",
    ],
)
def test_suppressed(cfg, db, status):
    seed(db)
    db.get(Job, 1).verification_status = status
    db.commit()
    run(cfg, "maximum", job=1)
    (row,) = recommend(db)
    assert row["category"] == "Excluded" and not row["application_url"]


def test_stale_invalidation(cfg, db):
    seed(db)
    run(cfg, "maximum")
    assert run(cfg, "quick")["computed"] == 0
    db.get(Job, 1).description = "New responsibilities"
    db.commit()
    assert len(recommend(db)) == 1
    assert run(cfg, "quick")["computed"] == 2
    db.add_all([Membership(job_id=i, canonical_id=1, reason="test") for i in [1, 2]])
    db.commit()
    assert not recommend(db)
    assert run(cfg, "maximum")["computed"] == 2
    assert len(recommend(db)) == 1
    correct(db, "Private A", CV, dict(minimum_score=80))
    db.commit()
    assert run(cfg, "quick")["computed"] == 1


def test_ties_and_deletion(cfg, db):
    correct(db, "a", CV, PREF)
    correct(db, "b", CV, PREF)
    db.commit()
    run(cfg, "maximum")
    assert recommend(db)[0]["versions"] == [1, 2]
    for i in (1, 2):
        remove(db, i)
        db.commit()
    for model in (Revision, Assessment, Profile, JobMatch):
        assert db.scalar(select(func.count()).select_from(model)) == 0
    assert db.scalar(select(func.count()).select_from(Job)) == 2
    assert db.scalar(select(ScanHistory.status)) == "redacted"


def test_resume(cfg, db):
    seed(db)
    paused = run(cfg, "deep", duration=1e-9)
    assert paused["status"] == "paused"
    resumed = run(cfg, "resume", run_id=paused["run_id"])
    assert resumed["computed"] == 4
    run(cfg, "resume", run_id=paused["run_id"])
    assert len(history(db, 1)) == 2


def test_dashboard(cfg, db):
    seed(db)
    run(cfg, "deep")
    app = AppTest.from_file("../jobegal/dashboard.py").run(timeout=20)
    assert not app.exception and not app.error
    next(m for m in app.multiselect if m.label == "Choose CV versions").set_value(
        [1, 2]
    ).run(timeout=20)
    assert not app.exception and not app.error
    assert any(s.label == "Compare scores and evidence" for s in app.selectbox)


def test_cli(cfg, db, monkeypatch, capsys, tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("Skills: Python\nSummary: confidential-marker")
    monkeypatch.setattr(
        sys, "argv", ["matching", "import-cv", str(f), "--name", "sample"]
    )
    main()
    assert "confidential-marker" not in capsys.readouterr().out
    monkeypatch.setattr(
        sys, "argv", ["matching", "quick", "--dry-run", "--role", "Backend"]
    )
    main()
    assert json.loads(capsys.readouterr().out)["planned"] == [1, 2]


def test_schema(cfg):
    command.downgrade(Config("alembic.ini"), "0006")
    command.upgrade(Config("alembic.ini"), "head")
    command.check(Config("alembic.ini"))


def test_modalities():
    x = extract_requirements(
        BASE
        | dict(
            required="Python required, Java not required, Docker optional",
            description="AWS preferred. We build with LangChain.",
        )
    )
    by_skill = {g["options"][0]: g["kind"] for g in x["groups"]}
    assert by_skill == {
        "Python": "required",
        "Java": "negated",
        "Docker": "optional",
        "PostgreSQL": "preferred",
        "AWS": "preferred",
        "LangChain": "context",
    }
    assert evaluate(required="ProprietaryXYZ")["uncertain"]
    assert not list(mentions("Go beyond expectations", True))


def test_salary_and_range():
    r = extract_requirements(
        BASE
        | dict(
            minimum=None,
            maximum=None,
            description="2–4 years of experience. INR 800,000 to 900,000.",
        )
    )
    assert (r["minimum"], r["maximum"], r["salary"]["max"]) == (2, 4, 900000)
    assert evaluate(
        prefs=dict(
            minimum_salary=1000000,
            currency="INR",
            salary_period="annual",
            salary_basis="CTC",
        ),
        description="INR 800,000 to 900,000 annual CTC",
    )["failures"]


def test_confidence_and_privacy():
    c = normalize(
        parse_text(
            "Skills: Python, no experience with Docker\nProjects:\nBuilt Django apps"
        )
    )
    assert "Docker" not in c["evidence"]
    assert c["evidence"]["Python"][0]["confidence"] == "listed"
    assert c["evidence"]["Django"][0]["field"] == "projects"
    assert (
        evaluate(
            CV
            | dict(
                projects=[
                    "Build Python backend services with FastAPI and Postgres privateidentifier"
                ]
            ),
            description="Build Python backend services privateidentifier",
        )["score"]
        == 100
    )
    assert "privateidentifier" not in str(
        evaluate(
            CV | dict(projects=["privateidentifier"]), description="privateidentifier"
        )
    )


def test_custom_policy():
    p = dict(
        weights=dict(
            required=100, preferred=0, experience=0, role=0, projects=0, location=0
        )
    )
    assert evaluate(prefs=p, required="Django")["score"] == 25
    assert evaluate(prefs=p, required="Python")["score"] == 100


def test_cancellation(cfg, db, monkeypatch):
    from jobegal.matching import runner

    seed(db)
    with monkeypatch.context() as patch:

        def cancel(*args):
            raise KeyboardInterrupt

        patch.setattr(runner, "match", cancel)
        result = run(cfg, "deep")
    assert result["status"] == "cancelled" and not history(db, 1)
    assert run(cfg, "resume", run_id=result["run_id"])["computed"] == 4


def test_exports(cfg, db):
    seed(db)
    run(cfg, "maximum")
    rows = recommend(db)
    rows[0]["employer"] = "=UNTRUSTED()"
    assert "'=UNTRUSTED()" in export(rows, "csv")
    assert "comparisons" not in export(rows, "json")
    assert rows[0]["differences"][2]["required"] < 0
    assert gaps(rows)[0]["request_percent"] == 100


def test_config_change(cfg, db, monkeypatch):
    from jobegal.matching import runner

    seed(db)
    run(cfg, "deep")
    monkeypatch.setattr(runner, "VERSION", "changed")
    assert not recommend(db)
    assert run(cfg, "quick")["computed"] == 4


def test_filtered_offline(cfg, db):
    seed(db)
    assert run(
        cfg,
        "maximum",
        job=1,
        company=1,
        status="verified listed",
        location="ahmed",
        role="back",
        dry_run=True,
    )["planned"] == [1]
    assert run(cfg, "maximum", limit=1, minimum_score=90)["above"] == 1
    assert run(cfg, "quick", limit=1)["computed"] == 2


def test_explicit_conflict_high_score():
    x = evaluate(
        cv=CV | {"eligibility": ["not authorized to work"]},
        description="Must be eligible to work. Build Python backend services",
    )
    assert x["score"] >= 90 and "Mandatory work eligibility conflict" in x["failures"]


def test_role_specific_years():
    x = evaluate(
        cv=CV | {"years": 6, "relevant": {"backend": 1}},
        minimum=None,
        maximum=None,
        description="Three years of backend experience required",
    )
    assert x["failures"] == ["Insufficient relevant experience"]


def test_rank_command(cfg, db, monkeypatch, capsys):
    seed(db)
    run(cfg, "maximum")
    monkeypatch.setattr(
        sys, "argv", ["matching", "recommendations", "--minimum-score", "90"]
    )
    main()
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 2 and "comparisons" not in rows[0]


def test_secret_guard(cfg, db, monkeypatch, tmp_path, capsys, caplog):
    path = tmp_path / "fake.json"
    path.write_text('{"password":"private-fixture-marker"}')
    monkeypatch.setattr(
        sys, "argv", ["matching", "import-cv", str(path), "--name", "sample"]
    )
    with pytest.raises(SystemExit):
        main()
    assert "private-fixture-marker" not in str(capsys.readouterr()) + caplog.text
    assert db.scalar(select(Profile)) is None


def test_independent_experience_and_sources():
    text = (
        "Five years of total experience, three years of backend experience, "
        "two years of banking experience, three years of Python and one year of Generative AI experience"
    )
    row = dict(
        minimum=None,
        maximum=None,
        description=text,
        field_provenance={"description": "official"},
    )
    candidate = CV | dict(
        years=6,
        relevant={"backend": 4},
        technology_years={"python": 2},
        industry_years={"banking": 3},
    )
    x = evaluate(candidate, **row)
    checks = x["experience_evidence"]
    assert [(r["scope"], r["name"], r["actual"]) for r in checks] == [
        ("total", "total", 6),
        ("role", "backend", 4),
        ("industry", "banking", 3),
        ("technology", "Python", 2),
        ("technology", "GenAI", None),
    ]
    assert all(r["provenance"] == "official" and r["text"] == text for r in checks)
    assert x["failures"] == ["Insufficient Python experience"]
    assert any("GenAI" in warning for warning in x["mandatory_warnings"])


def test_scoped_experience_not_total():
    x = evaluate(
        CV, minimum=5, maximum=None, description="5 years of Python experience"
    )
    assert not x["failures"] and x["mandatory_warnings"]
    c = parse_text(
        "Summary: Three years of Python and one year of Generative AI experience"
    )
    assert c.technology_years == {"Python": 3, "GenAI": 1} and c.years is None


@pytest.mark.parametrize(
    "text,period,basis,amount",
    [
        ("8–12 LPA CTC", "annual", "ctc", 1200000),
        ("Gross 9.5 lakh per annum", "annual", "gross", 950000),
        ("₹80,000 per month take-home", "monthly", "take-home", 80000),
        ("INR 1,00,000 monthly gross", "monthly", "gross", 100000),
        ("INR 500/hour gross", "hourly", "gross", 500),
    ],
)
def test_explicit_pay(text, period, basis, amount):
    prefs = dict(
        minimum_salary=amount + 1,
        currency="INR",
        salary_period=period,
        salary_basis=basis,
    )
    pay = extract_requirements(BASE | dict(description=text))["salary"]
    assert (pay["period"], pay["basis"], pay["max"]) == (period, basis, amount)
    assert evaluate(prefs=prefs, description=text)["salary_comparison"] == "below"
    assert (
        evaluate(prefs=prefs | dict(minimum_salary=amount), description=text)[
            "salary_comparison"
        ]
        == "compatible"
    )


@pytest.mark.parametrize(
    "description",
    [
        "INR 800,000 to 900,000",
        "₹50,000/month CTC",
        "USD 80,000 annual CTC",
        "9 LPA gross",
        "9 LPA",
        "INR 800 hourly take-home",
        "From 8 LPA CTC",
    ],
)
def test_uncertain_pay_review(description):
    prefs = dict(minimum_salary=1000000, currency="INR")
    for units in ({}, dict(salary_period="annual", salary_basis="CTC")):
        x = evaluate(prefs=prefs | units, description=description)
        assert (
            x["salary_comparison"] == "incomparable"
            and not x["failures"]
            and x["uncertain"]
        )


def test_mixed_modalities_and_nested():
    def groups(text):
        return [
            (g["kind"], g["options"])
            for g in extract_requirements(dict(title="Engineer", description=text))[
                "groups"
            ]
        ]

    assert groups(
        "Python is mandatory, while Django or FastAPI is preferred. Kubernetes is preferred but not mandatory."
    ) == [
        ("required", ["Python"]),
        ("preferred", ["Django", "FastAPI"]),
        ("preferred", ["Kubernetes"]),
    ]
    assert groups(
        "Required skills:\nPython and either AWS or Azure.\nPreferred skills:\nDocker"
    ) == [
        ("required", ["Python"]),
        ("required", ["AWS", "Azure"]),
        ("preferred", ["Docker"]),
    ]
    assert groups("Required: Python and (Django or (FastAPI and Flask))") == [
        ("required", ["Python"]),
        ("required", ["Django", "FastAPI"]),
        ("required", ["Django", "Flask"]),
    ]


@pytest.mark.parametrize(
    "required",
    [
        "Python and COBOL",
        "Python is mandatory. Python is not required.",
        "Python and (Django or Flask",
        "Python or MysteryDB",
    ],
)
def test_uncertain_requirement(required):
    x = evaluate(required=required)
    assert x["mandatory_warnings"] and not x["failures"]


def test_actionable_before_score_and_preference_ties(cfg, db):
    correct(db, "A", CV, PREF | dict(minimum_salary=1))
    for label in ("B", "C"):
        correct(db, label, CV | dict(projects=["Python FastAPI Postgres"]), PREF)
    correct(db, "D", CV, PREF | dict(excluded_employers=["Example Foods"]))
    db.commit()
    run(cfg, "maximum")
    r = recommend(db)[0]
    assert r["versions"] == [2, 3] and r["category"] == "Actionable"
    assert r["comparisons"][1]["score"] > r["score"]
    assert [r["comparisons"][i]["eligibility"] for i in range(1, 5)] == [
        "Review",
        "Actionable",
        "Actionable",
        "Excluded",
    ]
    assert "CV 1 Review" in r["explanation"] and "Salary" in r["explanation"]


def test_read_time_expiry(cfg, db, monkeypatch):
    from jobegal.matching import report

    seed(db)
    run(cfg, "maximum")
    original = report.batch

    def expired(*args):
        for row, *rest in original(*args):
            yield row | dict(due="2001-01-01"), *rest

    monkeypatch.setattr(report, "batch", expired)
    row = next(r for r in recommend(db) if r["job"] == 1)
    assert (
        row["score"] == 100
        and row["category"] == "Review"
        and not row["application_url"]
    )
    assert row["status"] == "verified listed"


@pytest.mark.parametrize("stamp", ["2999-01-01", "broken", None, "2001-01-01"])
def test_old_or_invalid_application(stamp):
    from jobegal.matching.report import availability, now

    age, reasons = availability(
        dict(
            status="verified application available",
            application_url="https://example.com/jobs/1",
            last_verified=stamp,
        ),
        now(),
    )
    assert reasons and (age is None or age > 7)


def test_credit_and_generic_overlap():
    x = evaluate(
        {},
        dict(unknown_credit=0),
        minimum=None,
        maximum=None,
        required=None,
        preferred=None,
        location=None,
        description=None,
    )
    assert x["coverage"] == x["score"] == 0
    assert (
        evaluate(CV | dict(projects=["Build"]), description="Build")["components"][
            "projects"
        ]["points"]
        < 4
    )
    assert (
        evaluate({})["checks"][0]["evidence_status"]
        != evaluate(dict(skills=["Java"]))["checks"][0]["evidence_status"]
    )


def test_sensitive_inputs_and_exports(cfg, db):
    for data, ext in [
        (b'{"privateidentifier":true}', "json"),
        (b"privateidentifier\xff", "txt"),
    ]:
        with pytest.raises(ValueError) as error:
            import_cv(db, "s", "cv." + ext, data)
        assert "privateidentifier" not in str(error.value)
    seed(db)
    run(cfg, "maximum")
    for prefix in ("\ufeff =", "\t+", "\r@", "\x00-"):
        output = export([recommend(db)[0] | dict(title=prefix + "SUM(A1)")], "csv")
        assert "'" + prefix in output


def test_unconfirmed_duration_aliases_and_technology():
    for text in [
        "Three years COBOL experience",
        "3 years of Python or COBOL experience",
        "3 years of Generative AI",
    ]:
        x = evaluate(
            CV | dict(technology_years={"GenAI": 4, "Generative AI": 1}),
            minimum=None,
            maximum=None,
            description=text,
        )
        assert x["mandatory_warnings"] and not x["failures"]


def test_profile_history_removal_is_scoped(cfg, db):
    seed(db)
    run(cfg, "maximum")
    correct(db, "Private A", CV, PREF | dict(unknown_credit=0))
    db.commit()
    assert not recommend(db)
    assert run(cfg, "quick")["computed"] == 2
    assert len(history(db, 1)) == len(history(db, 3)) == 2
    remove(db, 1)
    db.commit()
    assert not history(db, 1) and not history(db, 3)
    assert len(history(db, 2)) == 2
    assert db.scalar(select(func.count()).select_from(JobMatch)) == 2
    assert all(s.status == "redacted" for s in db.scalars(select(ScanHistory)))


@pytest.mark.parametrize(
    "text",
    [
        "One year experience, INR 800000 gross",
        "INR 800000+ gross per year",
        "INR 800000 gross, 1 month notice",
    ],
)
def test_no_inferred_period_or_ceiling(text):
    pay = extract_requirements(BASE | dict(description=text))["salary"]
    assert pay.get("period") is None or pay.get("max") is None


def test_inline_modality_change():
    r = extract_requirements(
        dict(title="Engineer", description="Python is required and Django is preferred")
    )
    assert [(g["kind"], g["options"]) for g in r["groups"]] == [
        ("required", ["Python"]),
        ("preferred", ["Django"]),
    ]
