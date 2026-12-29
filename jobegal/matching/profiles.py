import hashlib
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, select

from jobegal.models import Assessment, JobMatch, Profile, Revision, ScanHistory

from .experience import constraints
from .skills import CATEGORY, TAX, dump, family, fingerprint, mentions

LIMIT = 5000000


class Preferences(BaseModel):
    model_config = {
        "extra": "forbid",
        "allow_inf_nan": False,
        "hide_input_in_errors": True,
    }
    titles: list[str] = []
    roles: list[str] = []
    locations: list[str] = []
    arrangements: list[str] = []
    employment: list[str] = []
    industries: list[str] = []
    excluded_industries: list[str] = []
    excluded_employers: list[str] = []
    mandatory: list[str] = []
    preferred: list[str] = []
    relocate: bool | None = None
    minimum_salary: float | None = Field(None, ge=0)
    annualize_salary: bool = False
    salary_period: str | None = None
    salary_basis: str | None = None
    unknown_credit: float = Field(0.35, ge=0, le=0.49)
    currency: str | None = None
    experience: tuple[float, float] | None = None
    minimum_score: int = Field(0, ge=0, le=100)
    weights: dict[str, int] = {
        "required": 35,
        "preferred": 10,
        "experience": 20,
        "role": 15,
        "projects": 10,
        "location": 10,
    }
    bands: tuple[int, int, int, int] = (90, 80, 70, 50)

    @model_validator(mode="after")
    def validate_settings(self):
        if (
            self.weights.keys() != type(self).model_fields["weights"].default.keys()
            or min(self.weights.values()) < 0
            or sum(self.weights.values()) != 100
            or not 100
            >= self.bands[0]
            > self.bands[1]
            > self.bands[2]
            > self.bands[3]
            >= 0
        ):
            raise ValueError
        if self.experience and not 0 <= self.experience[0] <= self.experience[1]:
            raise ValueError
        return self


class Candidate(BaseModel):
    model_config = {
        "extra": "forbid",
        "allow_inf_nan": False,
        "hide_input_in_errors": True,
    }
    summary: str = ""
    titles: list[str] = []
    years: float | None = Field(None, ge=0, le=100)
    relevant: dict[str, float] = {}
    technology_years: dict[str, float] = {}
    industry_years: dict[str, float] = {}

    @model_validator(mode="after")
    def validate_data(self):
        if (
            any(
                not 0 <= x <= 100
                for x in [
                    *self.relevant.values(),
                    *self.technology_years.values(),
                    *self.industry_years.values(),
                ]
            )
            or len(dump(self.model_dump())) > 200000
        ):
            raise ValueError
        return self

    skills: list[str] = []
    projects: list[str] = []
    employment: list[str] = []
    education: list[str] = []
    certifications: list[str] = []
    industries: list[str] = []
    leadership: list[str] = []
    location: str = ""
    arrangement: str = ""
    eligibility: list[str] = []


def read_local(path):
    try:
        return _read_local(path)
    except OSError:
        raise ValueError("Cannot read local document") from None


def _read_local(path):
    path = Path(path)
    if any(parent.is_symlink() for parent in path.parents):
        raise ValueError
    if (
        ".." in path.parts
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > LIMIT
    ):
        raise ValueError
    with path.open("rb") as f:
        return f.read(LIMIT + 1)


def text_of(name, data):
    if not data or len(data) > LIMIT or "/" in name or "\\" in name or ".." in name:
        raise ValueError("Invalid document")
    kind = Path(name).suffix.lower()[1:]
    if kind in {"docx", "pdf"}:
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(Path(__file__).with_name("reader.py")),
                    kind,
                ],
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=9,
                env={},
            )
        except subprocess.TimeoutExpired:
            raise ValueError("Parsing limit reached") from None
        if proc.returncode:
            raise ValueError("Unreadable document")
        data = proc.stdout
    elif kind not in {"txt", "json"} or data.startswith((b"%PDF", b"PK\x03\x04")):
        raise ValueError
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeError:
        raise ValueError("Invalid UTF-8 document") from None
    if not text:
        raise ValueError(
            "No extractable text. Scanned or image-only documents need a text copy."
        )
    if (
        len(text) > 150000
        or re.search(r"[\x00-\x08\x0e-\x1f]", text)
        or any(len(line) > 12000 for line in text.splitlines())
    ):
        raise ValueError
    return kind, text


def duration(rows):
    months = set()
    today = date.today()
    for row in rows:
        for m in re.finditer(
            r"\b((?:19|20)\d\d[-/]\d\d|[A-Za-z]{3,9} (?:19|20)\d\d)\s*(?:–|—|-|to)\s*(present|current|(?:19|20)\d\d[-/]\d\d|[A-Za-z]{3,9} (?:19|20)\d\d)\b",
            row,
            re.I,
        ):

            def month(s):
                if s.lower() in {"present", "current"}:
                    return today.year * 12 + today.month
                d = (
                    datetime.strptime(s.replace("/", "-"), "%Y-%m")
                    if s[0].isdigit()
                    else datetime.strptime(s[:3] + s[-4:], "%b%Y")
                )
                return d.year * 12 + d.month

            try:
                start, end = map(month, m.groups())
                if start <= end <= today.year * 12 + today.month:
                    months.update(range(start, end + 1))
            except ValueError:
                continue
    return round(len(months) / 12, 2) if months else None


HEADINGS = {
    "professional summary": "summary",
    "summary": "summary",
    "experience": "employment",
    "employment": "employment",
    "work experience": "employment",
    "professional experience": "employment",
    "projects": "projects",
    "project": "projects",
    "skills": "skills",
    "technical skills": "skills",
    "education": "education",
    "certifications": "certifications",
    "industry": "industries",
    "leadership": "leadership",
    "location": "location",
    "work preference": "arrangement",
    "title": "titles",
    "eligibility": "eligibility",
}


def parse_text(text):
    result = Candidate()
    section = None
    for raw in text.splitlines():
        line = raw.strip(" •-\t")
        key, _, value = line.partition(":")
        if key.casefold() in HEADINGS:
            section = HEADINGS[key.casefold()]
            line = value.strip()
        if not line:
            continue
        if section in {"summary", "location", "arrangement"}:
            setattr(result, section, (getattr(result, section) + " " + line).strip())
        elif section:
            getattr(result, section).append(line)
        if section in {None, "employment", "summary"} and re.search(
            r"\b(engineer|developer|analyst|scientist|architect|manager)\b", line, re.I
        ):
            result.titles.append(re.split(r"\s+[|@]|\s+at |\s+\d{4}", line)[0][:100])
        if section in {"projects", "employment"} and re.search(
            r"\b(led|mentored|managed a team)\b", line, re.I
        ):
            result.leadership.append(line)
        if not section and list(mentions(line)):
            result.skills.append(line)
        if section in {None, "summary", "employment"}:
            if re.search(r"\b(?:no|without|never|not)\b", line, re.I):
                continue
            for rule in constraints(line, "summary", "context", None):
                value = rule["minimum"]
                if value is None or rule["maximum"] is not None:
                    continue
                scope = rule["scope"]
                if scope == "total" and re.search(r"\bexperience\b", line, re.I):
                    if result.years is None:
                        result.years = value
                    if line not in result.summary:
                        result.summary += " " + line
                elif scope in {"technology", "industry", "role"}:
                    target = (
                        result.relevant
                        if scope == "role"
                        else getattr(result, scope + "_years")
                    )
                    target.setdefault(rule["name"], value)
    return Candidate.model_validate(result.model_dump())


def normalize(candidate):
    data = candidate.model_dump()
    evidence = {}
    for field in (
        "skills",
        "summary",
        "titles",
        "projects",
        "employment",
        "education",
        "certifications",
    ):
        rows = data[field] if isinstance(data[field], list) else [data[field]]
        for index, line in enumerate(rows):
            for name, term in mentions(line, field == "skills"):
                if len(evidence.get(name, [])) >= 20:
                    continue
                if re.search(
                    r"\b(?:no experience (?:with|in)|without|never used|not familiar with)\s+"
                    + re.escape(term)
                    + r"\b",
                    line,
                    re.I,
                ):
                    continue
                evidence.setdefault(name, []).append(
                    dict(
                        field=field,
                        index=index,
                        term=term,
                        category=CATEGORY[name],
                        confidence="demonstrated"
                        if field in {"projects", "employment"}
                        else "listed",
                    )
                )
    relevant = dict(candidate.relevant)
    for role in {family(row) for row in candidate.employment} - {None}:
        value = duration([row for row in candidate.employment if family(row) == role])
        if value:
            relevant.setdefault(role, value)
    return dict(
        relevant_sources={
            role: "explicit" if role in candidate.relevant else "employment months"
            for role in relevant
        },
        taxonomy=fingerprint(TAX),
        fields=data,
        evidence=evidence,
        years=candidate.years
        if candidate.years is not None
        else duration(candidate.employment),
        years_source="explicit"
        if candidate.years is not None
        else "employment months"
        if duration(candidate.employment)
        else "unknown",
        relevant=relevant,
        confidence={
            k: "source text" if v or v == 0 else "unknown" for k, v in data.items()
        },
    )


def save(db, name, candidate, preferences, digest, kind, label=""):
    if not name.strip() or len(name) > 80 or len(label) > 100:
        raise ValueError
    p = db.scalar(select(Profile).filter_by(name=name))
    if not p:
        p = Profile(name=name, label=label)
        db.add(p)
        db.flush()
    if label:
        p.label = label
    last = db.scalar(
        select(Revision).filter_by(profile_id=p.id).order_by(Revision.number.desc())
    )
    content = dump(normalize(candidate))
    pref = dump(preferences.model_dump())
    if (
        last
        and last.content == content
        and last.preferences == pref
        and digest == last.digest
    ):
        return last
    v = Revision(
        profile_id=p.id,
        number=last.number + 1 if last else 1,
        digest=digest,
        content=content,
        preferences=pref,
        kind=kind,
    )
    db.add(v)
    db.flush()
    return v


def import_cv(db, name, filename, data, preferences=None, label=""):
    if (
        not data
        or len(data) > LIMIT
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or Path(filename).suffix.lower() not in {".pdf", ".txt", ".docx", ".json"}
    ):
        raise ValueError
    digest = hashlib.sha256(data).hexdigest()
    existing = db.scalar(
        select(Revision).filter_by(digest=digest).order_by(Revision.id)
    )
    if existing:
        if (
            "." + existing.kind != Path(filename).suffix.lower()
            and existing.kind != "manual"
        ):
            raise ValueError
        return existing
    kind, text = text_of(filename, data)
    try:
        candidate = (
            Candidate.model_validate_json(text) if kind == "json" else parse_text(text)
        )
    except ValueError:
        raise ValueError("Invalid candidate data") from None
    p = db.scalar(select(Profile).filter_by(name=name))
    last = (
        db.scalar(
            select(Revision).filter_by(profile_id=p.id).order_by(Revision.number.desc())
        )
        if p
        else None
    )
    prefs = preferences or (
        Preferences.model_validate_json(last.preferences) if last else Preferences()
    )
    return save(db, name, candidate, prefs, digest, kind, label)


def correct(db, name, fields, prefs, label=""):
    try:
        candidate = Candidate.model_validate(fields)
        settings = Preferences.model_validate(prefs)
    except ValueError:
        raise ValueError("Invalid candidate fields or preferences") from None
    return save(
        db,
        name,
        candidate,
        settings,
        hashlib.sha256(dump(fields).encode()).hexdigest(),
        "manual",
        label,
    )


def remove(db, profile_id):
    ids = list(db.scalars(select(Revision.id).filter_by(profile_id=profile_id)))
    db.execute(
        delete(JobMatch).where(
            JobMatch.id.in_(
                select(Assessment.match_id).where(Assessment.revision_id.in_(ids))
            )
        )
    )
    db.execute(delete(Profile).where(Profile.id == profile_id))
    for scan in db.scalars(select(ScanHistory).filter_by(module="matching")):
        if set(json.loads(scan.checkpoint)["versions"]) & set(ids):
            scan.checkpoint = dump(dict(versions=[], deleted=True))
            scan.status = "redacted"
    for scan in db.scalars(select(ScanHistory).filter_by(module="workflow")):
        snapshot = json.loads(scan.checkpoint)
        if set(snapshot["profile"]["versions"]) & set(ids):
            snapshot["profile"]["versions"] = []
            scan.checkpoint = dump(snapshot)
            scan.status = "redacted"
