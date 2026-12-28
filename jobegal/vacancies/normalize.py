import json
import re
from html import unescape

from bs4 import BeautifulSoup

from jobegal.discovery.providers import publication
from jobegal.discovery.strategies import PROFILE

from .public import safe_url


def plain(value):
    if value is None:
        return None
    if isinstance(value, dict):
        return plain(
            value.get("name")
            or value.get("value")
            or value.get("label")
            or value.get("fullLocation")
            or value.get("address")
            or [
                value.get(k)
                for k in (
                    "city",
                    "region",
                    "country",
                    "addressLocality",
                    "addressRegion",
                    "addressCountry",
                )
            ]
        )
    if isinstance(value, list):
        return ", ".join(filter(None, map(plain, value))) or None
    text = unescape(str(value))
    if "<" in text:
        text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
    return " ".join(text.split()) or None


def experience(text):
    match = re.search(
        r"\b(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?\+?\s*(?:years?|yrs?)\b",
        text or "",
        re.I,
    )
    if not match:
        return None, None
    first = int(match[1])
    if re.search(r"(?:up to|at most|maximum)\s*$", text[: match.start()], re.I):
        return None, first
    if match[2] and int(match[2]) < first:
        return None, None
    return first, int(match[2]) if match[2] else None


def geography(location, country, arrangement):
    text = " ".join(filter(None, (location, country, arrangement))).lower()
    if re.search(r"\b(remote|telecommute)\b", text):
        if re.search(
            r"\b(us|usa|united states|uk|canada|germany|australia|europe)\b", text
        ):
            return location or country or arrangement
        if re.search(r"\bindia\b", text) or (country or "").upper() == "IN":
            return "Remote India"
        return location or arrangement
    if re.search(r"gift[ -]?city|gujarat international finance tec", text):
        return "GIFT City"
    if re.search(r"gandhi[ -]?nagar|infocity|kudasan", text):
        return "Gandhinagar"
    if re.search(
        r"ahm[ae]dabad|amdavad|ahmedbad|s[. ]*g[. ]+highway|prahlad nagar|satellite, gujarat",
        text,
    ):
        return "Ahmedabad"
    return location


def link(value, base):
    if not value:
        return None
    return safe_url(value, base)


def normalize(raw, source, platform, method, listing=None):
    title = plain(raw.get("title"))
    if not title or title.casefold() in {
        "apply",
        "apply now",
        "view details",
        "jobs",
        "careers",
        "learn more",
    }:
        raise ValueError("no title")
    description = plain(raw.get("description"))
    location = raw.get("location") or raw.get("jobLocation") or raw.get("locations")
    first = location[0] if isinstance(location, list) and location else location
    address = first.get("address", first) if isinstance(first, dict) else {}
    country = plain(
        raw.get("country")
        or (address or {}).get("addressCountry")
        or (address or {}).get("country")
        or raw.get("applicantLocationRequirements")
    )
    arrangement = plain(
        raw.get("arrangement") or raw.get("jobLocationType") or raw.get("workplaceType")
    )
    if not arrangement and raw.get("isRemote") is True:
        arrangement = "Remote"
    location = plain(location)
    if not arrangement and (
        match := re.search(r"\b(remote|hybrid|on[- ]site)\b", location or "", re.I)
    ):
        arrangement = match[0]
    normalized_location = geography(location, country, arrangement)
    posting = listing or link(raw.get("url") or raw.get("jobUrl"), source) or source
    apply = link(
        raw.get("apply") or raw.get("applyUrl") or raw.get("applicationUrl"), source
    )
    external = plain(
        raw.get("id")
        if raw.get("id") is not None
        else raw.get("identifier") or raw.get("jobId")
    )
    req = plain(
        raw.get("requisition")
        or raw.get("requisitionId")
        or raw.get("requisitionIdentifier")
    )
    if not external and not req and not apply and posting == source and not description:
        raise ValueError("no stable source")
    identifier = external or req
    identity = json.dumps(
        [
            platform or "web",
            "id" if identifier else "url",
            identifier or (apply if posting == source and apply else posting),
        ]
    )
    exp = plain(raw.get("experienceRequirements") or raw.get("experience"))
    if not exp and description:
        m = re.search(
            r"(?:up to |minimum )?\d{1,2}(?:\s*(?:-|–|to)\s*\d{1,2})?\+?\s*(?:years?|yrs?)\b.{0,20}experience",
            description,
            re.I,
        )
        exp = m[0] if m else None
    minimum, maximum = experience(exp)
    salary = raw.get("salary") or raw.get("baseSalary")
    currency = (
        raw.get("salaryCurrency")
        or raw.get("currency")
        or (salary.get("currency") if isinstance(salary, dict) else None)
    )
    required = plain(raw.get("requiredSkills") or raw.get("skills"))
    preferred = plain(raw.get("preferredSkills"))
    status = str(raw.get("status", "")).casefold()
    closed = (
        status in {"closed", "expired", "filled", "explicitly closed"}
        or raw.get("isClosed") is True
    )
    relevant = bool(
        re.search(
            r"python|backend|back.end|fastapi|django|\bai\b|genai|llm|\brag\b|machine learning|software (engineer|developer)",
            title,
            re.I,
        )
    )
    details = dict(
        country=country,
        arrangement=arrangement,
        employment=plain(raw.get("employment") or raw.get("employmentType")),
        department=plain(raw.get("department")),
        offices=plain(raw.get("office")),
        seniority=plain(raw.get("seniority")),
        minimum=minimum,
        maximum=maximum,
        required=required,
        preferred=preferred,
        responsibilities=plain(raw.get("responsibilities")),
        qualifications=plain(raw.get("qualifications")),
        salary=salary,
        currency=currency,
        published=publication(raw.get("published") or raw.get("datePosted")),
        closing=publication(raw.get("validThrough") or raw.get("closingDate")),
        method=method,
        confidence="high"
        if identifier and description
        else "medium"
        if description
        else "low",
        target_role=relevant,
        target_location=normalized_location in PROFILE.locations,
        experience_fit=None
        if minimum is None and maximum is None
        else (minimum is None or minimum <= PROFILE.experience_years)
        and (maximum is None or maximum >= PROFILE.experience_years),
    )
    return dict(
        identity=identity,
        platform=platform,
        external_id=external,
        requisition=req,
        title=title,
        normalized_title=re.sub(r"[^\w+#]+", " ", title.casefold()).strip(),
        description=description,
        location=location or "Unknown",
        normalized_location=normalized_location,
        posting_url=posting,
        application_url=apply,
        details=json.dumps(details),
        status="explicitly closed"
        if closed
        else "listed at source"
        if method not in {"markdown", "pdf"}
        else "discovered",
        source_url=source,
    )
