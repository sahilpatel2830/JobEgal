"""Query planning and conservative extraction from permitted public evidence."""

import re
import unicodedata
from itertools import zip_longest
from urllib.parse import urlsplit

import tldextract
from rapidfuzz import fuzz

from jobegal.contracts import SearchProfile
from jobegal.workflow.context import active

PROFILE = SearchProfile(
    ("Ahmedabad", "Gandhinagar", "GIFT City", "Remote India"),
    (
        "Python",
        "Django",
        "FastAPI",
        "PostgreSQL",
        "LangChain",
        "LangGraph",
        "RAG",
        "LLM integrations",
        "Generative AI",
        "Backend engineering",
        "GenAI",
        "AI/ML",
    ),
    3,
)
SECTORS = (
    "food",
    "FMCG",
    "manufacturing",
    "pharmaceuticals",
    "banking",
    "insurance",
    "healthcare",
    "retail",
    "automotive",
    "logistics",
    "energy",
    "telecom",
    "engineering consulting",
    "engineering services",
    "consulting",
)
QUERIES = {
    "IT": [
        f"site:{d} software companies Python"
        for d in ("clutch.co", "goodfirms.co", "themanifest.com", "gesia.org")
    ]
    + ["software company directory"],
    "enterprise": [f'"{sector}" enterprise technology team' for sector in SECTORS],
    "GCC": [
        "global capability centre",
        "GCC internal technology team",
        "global capability center",
    ],
    "directory": [
        "GIDC industrial directory",
        "GCCI business association membership directory",
        "business park companies directory",
        "site:ifsca.gov.in registered entities",
        "site:startupindia.gov.in startups",
        "business association members",
        "public employer directory",
        "startups and multinational business directory",
    ],
    "technology": [
        "site:github.com organization engineering",
        "engineering blog",
        "technical case study",
        "cloud customer story",
        "developer conference sponsors",
    ],
    "employee": [
        "public engineering team employer -site:linkedin.com",
        "developer conference employer affiliations -site:linkedin.com",
    ],
    "expansion": [
        "new GCC announcement",
        "new office opening",
        "technology centre expansion",
        "engineering investment",
        "public engineering hiring announcement",
    ],
    "search": [f"{s} engineering team company" for s in PROFILE.skills]
    + ["IT teams employers", "backend engineer 3 years company"],
}


def plan(mode):
    ctx = active.get()
    queries = QUERIES.copy()
    if ctx:
        profile = ctx.profile
        if profile.roles:
            queries["search"] = [
                f"{role} careers vacancies"
                + (f" {profile.years} years" if profile.years is not None else "")
                for role in profile.roles
            ]
        if profile.industries:
            queries["enterprise"] = [
                f"{i} engineering team" for i in profile.industries
            ]
    groups = list(queries)
    if mode == "quick":
        groups = ["IT", "directory", "search"]
    elif mode == "deep":
        groups.remove("employee")
    if ctx:
        groups = [g for g in groups if g in profile.strategies]
    templates = [queries[g][:1] if mode == "quick" else queries[g] for g in groups]
    for page in range(2 if mode == "maximum" else 1):
        for batch in zip_longest(*templates):
            for place in profile.places if ctx else PROFILE.locations:
                for group, template in zip(groups, batch, strict=True):
                    if template is not None:
                        yield dict(
                            group=group, query=f'{template} "{place}"', page=page
                        )


suffix = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)
EXCLUDED = set(
    "linkedin.com facebook.com instagram.com twitter.com x.com indeed.com naukri.com glassdoor.com".split()
)
DIRECTORIES = set(
    "clutch.co goodfirms.co themanifest.com gesia.org ifsca.gov.in startupindia.gov.in github.com wikipedia.org youtube.com".split()
)


def host(url):
    if not isinstance(url, str) or re.search(r"[\s\\@\x00-\x1f\x7f]", url):
        return None
    try:
        p = urlsplit(url)
        h = (p.hostname or "").rstrip(".").encode("idna").decode()
        if (
            p.scheme not in {"https", "http"}
            or p.port is not None
            or p.query
            or p.fragment
            or not re.fullmatch(
                r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",
                h,
            )
        ):
            return None
        parts = suffix(h)
        if (
            not parts.domain
            or not parts.suffix
            or any(h == d or h.endswith("." + d) for d in EXCLUDED)
        ):
            return None
        return h
    except ValueError:
        return None


def domain(url):
    h = host(url)
    if h and not any(h == d or h.endswith("." + d) for d in DIRECTORIES):
        parts = suffix(h)
        if parts.subdomain in {
            "www",
            "careers",
            "jobs",
            "engineering",
            "blog",
            "about",
        }:
            return parts.top_domain_under_public_suffix
        return h


def canonical(url):
    h = host(url)
    if not h:
        raise ValueError("invalid public URL")
    p = urlsplit(url)
    return f"{p.scheme}://{h}{p.path if p.path != '/' else ''}"


LEGAL = re.compile(
    r"\s+(?:(?:pvt|private)\s+(?:limited|ltd)|limited|ltd|llp|l l p|llc|l l c|incorporated|inc|corporation|corp|plc|gmbh|pvt ltd)$"
)


def words(name):
    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    text = re.sub(r"[.’']", "", text)
    return " ".join(re.findall(r"[^\W_]+", text))


def normal(name):
    return LEGAL.sub("", words(name))


def profile_name(row, group):
    if group == "employee":
        return None
    if row.get("company"):
        return row["company"].strip()
    source = row["url"]
    if not host(source) or not (
        host(source).removeprefix("www.") in DIRECTORIES or group == "directory"
    ):
        return None
    if not re.search(
        r"/(?:profiles?|companies|company|members?|employers?|listing|startup|organization|firms?)/[^/]+",
        urlsplit(source).path,
        re.I,
    ):
        return None
    title = re.split(r"\s+[|–—-]\s+|,?\s+Reviews\b", row.get("title", ""), flags=re.I)[
        0
    ].strip()
    return title or None


def similar(a, b):
    return fuzz.ratio(normal(a), normal(b)) >= 90


def classify(text):
    return next(
        (
            i
            for i in (*SECTORS, "software", "pharma", "bank", "consulting")
            if re.search(r"\b" + i + r"\b", text, re.I)
        ),
        None,
    )


def brand_matches(name, url, aliases=None):
    d = domain(url)
    if not d or not normal(name):
        return False
    if any(normal(name) == normal(a) for a in (aliases or {}).get(d, [])):
        return True
    parts = suffix(d)
    if parts.subdomain:
        return False
    return any(
        n.replace(" ", "") == parts.domain.replace("-", "")
        for n in (words(name), normal(name))
    )


def leads(row, group, aliases=None):
    """Require explicit public records, labelled links or brand/domain agreement."""
    if not host(row["url"]):
        return
    source = canonical(row["url"])
    text = row.get("text", "")
    pairs = []
    if (
        row.get("company")
        and row.get("website")
        and brand_matches(row["company"], row["website"], aliases)
    ):
        pairs.append((row["company"], row["website"], text))
    else:
        titles = re.split(r"\s+[|–—-]\s+", row.get("title", ""))
        profile = profile_name(row, group)
        if profile:
            titles = [profile]
        for title in titles:
            if not profile and brand_matches(title, source, aliases):
                pairs.append((title, source, text))
                break
        # A directory title alone is insufficient. Require an explicit website link.
        if group != "employee" and (profile or not domain(source)):
            for site in re.findall(r"https?://[^\s)<>]+", text):
                for title in titles:
                    if brand_matches(title, site, aliases):
                        pairs.append((title, site, text))
        for line in text.splitlines() if group != "employee" else []:
            for name, site in re.findall(
                r"\[([^\]]{2,100})\]\((https?://[^)]+)\)", line
            ):
                if brand_matches(name, site, aliases) and (
                    not profile or normal(profile) == normal(name)
                ):
                    pairs.append((name, site, line))
    seen = set()
    for name, site, evidence in pairs:
        d = domain(site)
        if not d or not normal(name) or not evidence.strip() or d in seen:
            continue
        seen.add(d)
        signals = [
            s
            for s in PROFILE.skills
            if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", evidence, re.I)
        ]
        location = next(
            (
                p
                for p in (
                    active.get().profile.places if active.get() else PROFILE.locations
                )
                if p and p.lower() in evidence.lower()
            ),
            None,
        )
        yield dict(
            name=" ".join(name.split()),
            domain=d,
            basis="directory"
            if suffix(host(source)).top_domain_under_public_suffix
            != suffix(d).top_domain_under_public_suffix
            else "first-party"
            if brand_matches(name, source, aliases)
            else "reported",
            source_url=source,
            website=canonical(site),
            evidence=evidence[:600],
            industry=classify(evidence),
            location=location,
            signals=signals,
        )
