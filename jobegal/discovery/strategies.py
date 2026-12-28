"""Query planning and conservative extraction from permitted public evidence."""

import re
import unicodedata
from urllib.parse import urlsplit

import tldextract
from rapidfuzz import fuzz

from jobegal.contracts import SearchProfile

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
    groups = list(QUERIES)
    if mode == "quick":
        groups = ["IT", "directory", "search"]
    elif mode == "deep":
        groups.remove("employee")
    for page in range(2 if mode == "maximum" else 1):
        for i in range(1 if mode == "quick" else max(map(len, QUERIES.values()))):
            for place in PROFILE.locations:
                for group in groups:
                    if i >= len(QUERIES[group]):
                        continue
                    yield dict(
                        group=group, query=f'{QUERIES[group][i]} "{place}"', page=page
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
    if not isinstance(url, str) or re.search(r"[\s\\@]", url):
        return None
    try:
        p = urlsplit(url)
        h = (p.hostname or "").rstrip(".").encode("idna").decode()
        if (
            p.scheme not in {"https", "http"}
            or p.port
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
        return h.removeprefix("www.")


def normal(name):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", name).casefold()))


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


def brand_matches(name, url):
    if not domain(url):
        return False
    brand = re.sub(
        r"\s+(?:(?:pvt|private) )?(?:limited|ltd|llc|inc|corp)$", "", normal(name)
    )
    return brand.replace(" ", "") == suffix(host(url)).domain.replace("-", "")


def leads(row, group):
    """Require explicit public records, labelled links or brand/domain agreement."""
    source = row["url"]
    if not host(source):
        return
    text = row.get("text", "")
    pairs = []
    if row.get("company") and row.get("website"):
        pairs.append((row["company"], row["website"], text))
    else:
        titles = re.split(r"\s+[|–—-]\s+", row.get("title", ""))
        for title in titles:
            if brand_matches(title, source):
                pairs.append((title, source, text))
                break
        # A directory title alone is insufficient. Require an explicit website link.
        if group != "employee" and not domain(source):
            for site in re.findall(r"https?://[a-zA-Z0-9.-]+(?:/[^\s)]*)?", text):
                for title in titles:
                    if brand_matches(title, site):
                        pairs.append((title, site, text))
        for line in text.splitlines() if group != "employee" else []:
            for name, site in re.findall(
                r"\[([^\]]{2,100})\]\((https?://[^)]+)\)", line
            ):
                if brand_matches(name, site):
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
            (p for p in PROFILE.locations if p.lower() in evidence.lower()), None
        )
        yield dict(
            name=" ".join(name.split()),
            domain=d,
            basis="directory"
            if suffix(host(source)).top_domain_under_public_suffix
            != suffix(d).top_domain_under_public_suffix
            else "first-party"
            if brand_matches(name, source)
            else "reported",
            source_url=source,
            evidence=evidence[:600],
            industry=classify(evidence),
            location=location,
            signals=signals,
        )
