"""Deterministic organizational evidence. No inference of openings or people."""

import re
from datetime import date
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, Field, field_validator

from jobegal.discovery.strategies import PROFILE, SECTORS, canonical, host, normal

TITLES = {
    "expansion": "Business expansion",
    "gcc": "Capability or shared services centre",
    "technology": "Technology in use",
    "team": "Engineering organization",
    "hiring": "Recruitment announcement",
    "non_it": "Enterprise technology capability",
    "career": "Recruitment infrastructure",
    "growth": "Business growth",
}
PATTERNS = {
    "expansion": r"new (?:business )?(?:offices?|divisions?|development cent(?:er|re)s?)|open(?:s|ed|ing)? (?:a |an |its )?(?:new )?(?:office|development cent(?:er|re))|geographic expansion|expand(?:s|ed|ing)? (?:into|operations|its presence)|engineering investments?|digital transformation|(?:raised|secured|announced).{0,45}funding|funding round",
    "gcc": r"GCCs?|GBS|global capability cent(?:er|re)s?|global business services|shared services|shared services? cent(?:er|re)s?|internal technology departments?|digital innovation cent(?:er|re)s?|(?:R&D|research and development) cent(?:er|re)s?",
    "team": r"(?:software engineering|data engineering|AI/ML|machine learning|AI|platform engineering|backend(?: engineering)?|software development|engineering|internal technology|product development) (?:teams?|departments?|divisions?|units?)|internal product development|in-house software developers",
    "hiring": r"(?:we(?:'re| are)|is|are|now|actively) (?:actively )?(?:hiring|recruiting)|hiring (?:drive|campaign)|recruitment (?:drive|programme?|campaign|announcement)|graduate (?:hiring|recruitment)|(?:expanding|growing) (?:our|its|the) engineering team|join our (?:engineering|technology) team",
    "growth": r"new (?:products?|client projects?)|(?:launched|launches|launching) (?:a |its )?(?:new )?(?:product|platform|service)|technology investments?|invest(?:s|ing|ed)? in (?:technology|engineering)|acquisition|acquired|digital transformation|engineering initiatives?",
    "career": r"careers? (?:portal|website|site|page)|engineering careers|(?:job )?application portal|applicant tracking system|(?:apply|recruiting) (?:via|through) (?:Workday|Lever|Greenhouse|SmartRecruiters)",
}
# Keep extraction and scoring on the same vocabulary, including historical labels.
TECH_GROUPS = {
    "primary": (
        "Python",
        "Django",
        "FastAPI",
        "LangChain",
        "LangGraph",
        "RAG",
        "retrieval augmented generation",
        "retrieval-augmented generation",
        "GenAI",
        "Gen AI",
        "Generative AI",
        "LLM integration",
        "LLM integrations",
        "large language model integrations",
    ),
    "supporting": (
        "PostgreSQL",
        "Postgres",
        "AWS",
        "Amazon Web Services",
        "Azure",
        "GCP",
        "Google Cloud",
        "Docker",
        "Kubernetes",
        "Terraform",
        "Redis",
        "Kafka",
    ),
    "general": (
        "artificial intelligence",
        "machine learning",
        "AI",
        "LLM",
        "LLMs",
        "AI/ML",
        "backend development",
        "backend engineering",
        "Java",
        "JavaScript",
        "TypeScript",
        "Spring Boot",
        "React",
        "Node.js",
        "C#",
        ".NET",
        "C++",
        "Ruby",
        "PHP",
        "Rust",
    ),
}
TECH = tuple(label for group in TECH_GROUPS.values() for label in group)
TECH_TIERS = {
    label.casefold(): tier for tier, group in TECH_GROUPS.items() for label in group
}
USE = r"uses?|using|used|powered by|built (?:on|with|in)|build(?:s|ing)? (?:on|with|in)|runs? on|deployed|adopted|implemented|integrates?|tech(?:nology)? stack|develop(?:s|ed|ing)? (?:with|in)|migrated to"
NEGATIVE = r"not|never|no|without|isn't|aren't|rumou?red|hiring freeze|cancelled|closed|paused|former|ended|expired|hypothetical|might|may consider|tutorial|webinar|course|job alerts?|learn how|interview questions|job description|we help|(?:our |their )?(?:customers?|clients?|partners?) (?:is |are )?(?:uses?|using|hiring|built|deployed|adopted)|how to|training|courses|example code|requirements?|nice to have|familiarity with|used to|plans to hire|we used to|hypothetically|hiring tips|training course|applicants|candidates should|experience with|previously|no longer|vacancy filled|applications closed|would use|can use|could use"
ATS = (
    "jobs.lever.co",
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "jobs.smartrecruiters.com",
    "myworkdayjobs.com",
    "jobs.ashbyhq.com",
)


class Document(BaseModel):
    model_config = {"extra": "forbid"}
    company_id: int = Field(gt=0)
    url: str
    text: str = Field(max_length=150000)
    published: date | None = None
    links: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("text")
    @classmethod
    def organization_only(cls, text):
        return "\n".join(
            line
            for line in text.splitlines()
            if not re.search(
                r"@|\+?\d[\d -]{8,}\d|linkedin\.com/|\b(?:contact|recruiter|tel|phone):",
                line,
                re.I,
            )
        )

    @field_validator("links")
    @classmethod
    def public_links(cls, links):
        return [
            link
            for link in links
            if "@" not in link
            and "linkedin.com" not in link.lower()
            and "?" not in link
        ]

    @field_validator("url")
    @classmethod
    def public(cls, v):
        return canonical(v)

    @field_validator("published", mode="before")
    @classmethod
    def iso(cls, v):
        if (
            v is not None
            and not isinstance(v, date)
            and not (isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v))
        ):
            raise ValueError("Expected ISO date")
        return v


def belongs(url, company):
    h = host(url)
    return bool(h and (h == company.domain or h.endswith("." + company.domain)))


def mentions(text, company):
    name = normal(company.name)
    return bool(name and f" {name} " in f" {normal(text)} ")


def matches(pattern, text):
    return re.search(rf"(?<!\w)(?:{pattern})(?!\w)", text, re.I)


def individual_role(url):
    path = urlsplit(url).path
    return bool(
        re.search(
            r"/(?:jobs?|positions?|openings?|vacancies|requisitions?)/[^/]+|/careers/(?:[0-9]|[^/]*(?:developer|engineer|analyst|manager))",
            path,
            re.I,
        )
    )


def careers(doc, company):
    if not belongs(doc.url, company) or individual_role(doc.url):
        return
    urls = [doc.url, *doc.links, *re.findall(r'https?://[^\s)<>"]+', doc.text)]
    seen = set()
    for raw in urls:
        try:
            url = canonical(urljoin(doc.url, raw))
        except ValueError:
            continue
        h = host(url)
        path = urlsplit(url).path
        if url in seen or individual_role(url):
            continue
        ats = next((d for d in ATS if h == d or h.endswith("." + d)), None)
        if ats:
            if not path.strip("/") or len(path.strip("/").split("/")) > 1:
                continue
        elif not belongs(url, company) or not (
            re.match(r"^(jobs|careers|recruitment)\.", h)
            or re.search(
                r"/(careers?|jobs|join-us|work-with-us|recruitment|apply)(/|$)",
                path,
                re.I,
            )
        ):
            continue
        seen.add(url)
        yield url, ats


def extract(doc, company):
    own = belongs(doc.url, company)
    if individual_role(doc.url):
        return
    enterprise = any(
        matches(re.escape(x), company.industry or "")
        for x in (
            *SECTORS,
            "pharma",
            "bank",
            "consulting",
            "FMCG",
            "financial services",
        )
    )
    for sentence in re.split(r"(?<=[.!?])\s+|[\n;]+", doc.text):
        sentence = " ".join(sentence.split())
        if not sentence or len(sentence) > 700 or matches(NEGATIVE, sentence):
            continue
        if not own and not mentions(sentence, company):
            continue
        if not own:
            named = normal(sentence).find(normal(company.name))
            if matches(
                r"is hiring|is recruiting|uses|opened|acquired",
                normal(sentence)[:named],
            ):
                continue
        # Do not attribute a customer story about a different organization to its publisher.
        if re.search(
            r"\b(?:client|partner|customer) (?:story|case study)\b", sentence, re.I
        ) and not mentions(sentence, company):
            continue
        if re.search(r"@|https?://|\+?\d[\d -]{8,}\d", sentence):
            continue
        categories = {
            cat for cat, pattern in PATTERNS.items() if matches(pattern, sentence)
        }
        if "gcc" in categories and matches(
            r"Gulf Cooperation Council|GNU compiler|GCC compiler|GCC countries",
            sentence,
        ):
            categories.remove("gcc")
        technologies = []
        for tech in TECH:
            match = matches(re.escape(tech), sentence)
            if match and (
                matches(USE, sentence[max(0, match.start() - 80) : match.start()])
                or matches(
                    r"is used|powers|is deployed|is integrated",
                    sentence[match.end() : match.end() + 20],
                )
            ):
                technologies.append(match.group())
        if technologies:
            categories.add("technology")
        if enterprise and categories.intersection({"technology", "team"}):
            categories.add("non_it")
        place = next((p for p in PROFILE.locations if matches(p, sentence)), None)
        if not place and matches(
            r"remote(?: in| across| -|,) India|India[- ]remote", sentence
        ):
            place = "Remote India"
        for category in sorted(categories):
            yield category, sentence, place, sorted(set(technologies))
