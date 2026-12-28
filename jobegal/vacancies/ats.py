"""Public board contracts. Tenant identifiers must come from observed URLs."""

import re
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from .public import safe_url

HOSTS = {
    "greenhouse": (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards-api.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    ),
    "lever": ("jobs.lever.co", "api.lever.co", "jobs.eu.lever.co", "api.eu.lever.co"),
    "ashby": ("jobs.ashbyhq.com", "api.ashbyhq.com"),
    "smartrecruiters": (
        "jobs.smartrecruiters.com",
        "careers.smartrecruiters.com",
        "api.smartrecruiters.com",
    ),
    "workday": ("myworkdayjobs.com", "myworkdaysite.com"),
    "successfactors": ("successfactors.com", "successfactors.eu", "sapsf.com"),
    "oracle": ("oraclecloud.com", "taleo.net"),
    "icims": ("icims.com",),
    "jobvite": ("jobvite.com",),
    "recruitee": ("recruitee.com",),
    "workable": ("workable.com",),
    "bamboohr": ("bamboohr.com",),
    "zoho": ("zohorecruit.com", "zohorecruit.in", "zohorecruit.eu"),
    "darwinbox": ("darwinbox.in", "darwinbox.com"),
    "freshteam": ("freshteam.com",),
    "keka": ("keka.com",),
    "rippling": ("rippling.com",),
    "teamtailor": ("teamtailor.com",),
}


def detect(url):
    h = urlsplit(url).hostname or ""
    return next(
        (
            name
            for name, domains in HOSTS.items()
            if any(h == d or h.endswith("." + d) for d in domains)
        ),
        None,
    )


@dataclass
class Batch:
    jobs: list = field(default_factory=list)
    follow: list = field(default_factory=list)
    portals: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    skipped: int = 0
    total: int | None = None
    method: str = "generic"


def parts(url):
    return [p for p in urlsplit(url).path.split("/") if p]


def tenant(url):
    name = detect(url)
    path = parts(url)
    h = urlsplit(url).hostname or ""
    if not name:
        return None
    if name == "workday":
        if path[:2] == ["wday", "cxs"]:
            if len(path) < 4 or path[2] != h.split(".")[0]:
                return None
            path = path[3:]
        if path and re.fullmatch("[a-z]{2}-[A-Z]{2}", path[0]):
            path = path[1:]
        if not path or not re.fullmatch(r"[a-zA-Z0-9_-]+", path[0]):
            return None
        return h.split(".")[0] + "/" + path[0]
    if h == "boards-api.greenhouse.io":
        if path[:2] != ["v1", "boards"]:
            return None
        path = path[2:]
    if h in {
        "api.lever.co",
        "api.eu.lever.co",
        "api.ashbyhq.com",
        "api.smartrecruiters.com",
    }:
        expected = {
            "lever": ["v0", "postings"],
            "ashby": ["posting-api", "job-board"],
            "smartrecruiters": ["v1", "companies"],
        }
        if path[:2] != expected[name]:
            return None
        path = path[2:]
    if (
        name not in ADAPTERS
        and h.count(".") >= 2
        and h.split(".")[0] not in {"jobs", "careers", "apply", "www"}
    ):
        return h
    return path[0] if path and re.fullmatch(r"[\w.-]+", path[0]) else None


class Adapter:
    def listing(self, url, slug, offset=0):
        raise NotImplementedError

    def parse(self, url, payload, board, detail=False, offset=0):
        raise NotImplementedError

    def rows(self, items, convert, total=None):
        if not isinstance(items, list):
            raise ValueError
        batch = Batch(total=total)
        for item in items:
            try:
                if not isinstance(item, dict):
                    raise ValueError
                batch.jobs.append(convert(item))
            except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                batch.skipped += 1
                batch.issues.append("malformed ATS row")
        return batch


class Greenhouse(Adapter):
    def listing(self, url, slug, offset=0):
        if ".eu." in urlsplit(url).hostname:
            return url, None
        return (
            f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
            None,
        )

    def parse(self, url, payload, board, detail=False, offset=0):
        def convert(j):
            return dict(
                j,
                title=j["title"],
                url=j["absolute_url"],
                apply=j["absolute_url"],
                description=j.get("content"),
                department=j.get("departments"),
                office=j.get("offices"),
                requisition=j.get("requisition_id"),
                published=j.get("first_published"),
            )

        batch = self.rows([payload] if detail else payload["jobs"], convert)
        if not detail:
            for job in batch.jobs:
                if not job.get("description") and job.get("id") is not None:
                    batch.follow.append(
                        dict(
                            url=url.split("?")[0]
                            + "/"
                            + quote(str(job["id"]), safe=""),
                            kind="detail",
                        )
                    )
        return batch


class Lever(Adapter):
    def listing(self, url, slug, offset=0):
        region = "eu." if ".eu." in urlsplit(url).hostname else ""
        return (
            f"https://api.{region}lever.co/v0/postings/{slug}?mode=json&skip={offset}&limit=50",
            None,
        )

    def parse(self, url, payload, board, detail=False, offset=0):
        def convert(j):
            c = j.get("categories") or {}
            return dict(
                j,
                title=j["text"],
                url=j["hostedUrl"],
                apply=j.get("applyUrl"),
                location=c.get("allLocations") or c.get("location"),
                department=c.get("department") or c.get("team"),
                employment=c.get("commitment"),
                arrangement=j.get("workplaceType"),
                description=j.get("descriptionPlain") or j.get("description"),
                salary=j.get("salaryRange"),
            )

        items = [payload] if detail else payload
        batch = self.rows(items, convert)
        if not detail and len(items) == 50:
            n = offset + 50
            batch.follow.append(
                dict(
                    url=self.listing(board, tenant(board), n)[0], kind="page", offset=n
                )
            )
        return batch


class Ashby(Adapter):
    def listing(self, url, slug, offset=0):
        return f"https://api.ashbyhq.com/posting-api/job-board/{slug}", None

    def parse(self, url, payload, board, detail=False, offset=0):
        def convert(j):
            if j.get("isListed") is False:
                raise ValueError
            return dict(
                j,
                title=j["title"],
                url=j["jobUrl"],
                apply=j.get("applyUrl"),
                description=j.get("descriptionPlain") or j.get("descriptionHtml"),
                published=j.get("publishedAt"),
                arrangement=j.get("workplaceType"),
                salary=j.get("compensation"),
            )

        return self.rows(payload["jobs"], convert)


class Smart(Adapter):
    def listing(self, url, slug, offset=0):
        return (
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=50&offset={offset}",
            None,
        )

    def parse(self, url, payload, board, detail=False, offset=0):
        def convert(j):
            sections = (j.get("jobAd") or {}).get("sections") or {}
            identifier = j["id"]
            ref = f"https://api.smartrecruiters.com/v1/companies/{tenant(board)}/postings/{quote(str(identifier), safe='')}"
            return dict(
                j,
                title=j["name"],
                url=j.get("postingUrl") or ref,
                apply=j.get("applyUrl"),
                published=j.get("releasedDate"),
                employment=j.get("typeOfEmployment"),
                seniority=j.get("experienceLevel"),
                description=sections.get("jobDescription", {}).get("text"),
                qualifications=sections.get("qualifications", {}).get("text"),
                ref=ref,
            )

        items = [payload] if detail else payload["content"]
        total = None if detail else payload.get("totalFound")
        batch = self.rows(items, convert, total)
        if not detail:
            n = offset + len(items)
            if items and (n < total if total is not None else len(items) == 50):
                batch.follow.append(
                    dict(
                        url=self.listing(board, tenant(board), n)[0],
                        kind="page",
                        offset=n,
                    )
                )
            for job in batch.jobs:
                if not job["description"]:
                    batch.follow.append(dict(url=job["ref"], kind="detail"))
        return batch


class Workday(Adapter):
    """Provisional public CXS contract; explicit opt-in required."""

    def listing(self, url, slug, offset=0):
        return f"https://{urlsplit(url).hostname}/wday/cxs/{slug}/jobs", dict(
            appliedFacets={}, limit=20, offset=offset, searchText=""
        )

    def parse(self, url, payload, board, detail=False, offset=0):
        prefix = self.listing(board, tenant(board))[0].removesuffix("/jobs")

        def convert(j):
            if detail:
                return dict(
                    j,
                    title=j["title"],
                    url=j.get("externalUrl")
                    or board.rstrip("/") + "/" + url.split(prefix + "/")[-1],
                    description=j.get("jobDescription"),
                    requisition=j.get("jobReqId"),
                    published=j.get("startDate"),
                    employment=j.get("timeType"),
                    arrangement=j.get("remoteType"),
                )
            path = j["externalPath"]
            if not path.startswith("/job/"):
                raise ValueError
            return dict(
                j,
                title=j["title"],
                url=board.rstrip("/") + path,
                location=j.get("locationsText"),
                ref=safe_url(prefix + path),
            )

        items = [payload["jobPostingInfo"]] if detail else payload["jobPostings"]
        total = None if detail else payload.get("total")
        batch = self.rows(items, convert, total)
        if not detail:
            n = offset + len(items)
            if items and (n < total if total is not None else len(items) == 20):
                link, body = self.listing(board, tenant(board), n)
                batch.follow.append(dict(url=link, body=body, kind="page", offset=n))
            batch.follow.extend(
                dict(url=j["ref"], kind="detail", listing_url=j["url"])
                for j in batch.jobs
            )
        return batch


ADAPTERS = {
    "greenhouse": Greenhouse(),
    "lever": Lever(),
    "ashby": Ashby(),
    "smartrecruiters": Smart(),
    "workday": Workday(),
}
