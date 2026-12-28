"""Structured postings before cards. Never turn bare navigation into jobs."""

import json
import re
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader

from .ats import Batch, detect
from .public import Denied, safe_url

CAREER = re.compile(
    r"/(?:careers?|jobs|join-us|work-with-us|opportunities|open-positions|vacancies|recruitment|life-at|current-openings)(?:/|$)",
    re.I,
)


def portal(url):
    p = urlsplit(url)
    return bool(
        detect(url)
        or CAREER.search(p.path)
        or re.match(r"^(?:jobs|careers?|recruitment)\.", p.hostname or "")
    )


def add_link(batch, base, raw, kind="portal"):
    try:
        url = safe_url(raw, base)
    except ValueError:
        if kind != "portal":
            batch.issues.append("unsafe continuation")
        return
    if kind == "portal":
        if portal(url) and url != base and url not in batch.portals:
            batch.portals.append(url)
    else:
        batch.follow.append(dict(kind=kind, url=url))


def structured(data, batch, base, job_context=False):
    if isinstance(data, list):
        for item in data:
            structured(item, batch, base, job_context)
    if not isinstance(data, dict):
        return
    if "JobPosting" in str(data.get("@type", "")).split("/")[-1] or (
        "title" in data
        and (
            any(k in data for k in ("jobLocation", "applyUrl", "jobUrl"))
            or (job_context and "description" in data)
        )
    ):
        batch.jobs.append(data)
        return
    for key in (
        "@graph",
        "jobs",
        "jobPostings",
        "openings",
        "positions",
        "data",
        "itemListElement",
        "item",
        "results",
        "props",
        "pageProps",
        "job",
    ):
        if key in data:
            structured(
                data[key],
                batch,
                base,
                key in {"jobs", "jobPostings", "openings", "positions", "job"},
            )
    for key in ("total", "totalCount", "totalResults"):
        if type(data.get(key)) is int:
            batch.total = data[key]
    next_url = data.get("next") or data.get("nextPageUrl") or data.get("next_url")
    if isinstance(next_url, str):
        add_link(batch, base, next_url, "page")
    elif (
        data.get("hasMore")
        or data.get("nextCursor")
        or data.get("nextPage")
        or next_url
    ):
        batch.issues.append("continuation lacks public URL")


def card(node, base, batch):
    def text(selector):
        el = node.select_one(selector)
        if el:
            return el.get_text(" ", strip=True)

    heading = text("[itemprop=title],.job-title,h1,h2,h3,h4")
    anchor = node.select_one(
        "a.job-title[href],h2 a[href],h3 a[href],a.job-link[href],a[href]"
    )
    apply = node.select_one("a.apply[href],a[data-apply][href]")
    title = heading or (anchor.get_text(" ", strip=True) if anchor else None)
    href = node.get("data-url") or (
        anchor.get("href") if anchor and anchor != apply else None
    )
    desc = text("[itemprop=description],.job-description,.description")
    if not title or not (desc or href or node.get("data-job-id") or apply):
        batch.skipped += 1
        batch.issues.append("incomplete card")
        return
    batch.jobs.append(
        dict(
            title=title,
            url=href or base,
            id=node.get("data-job-id"),
            description=desc,
            location=text(".location,.job-location,[itemprop=jobLocation]"),
            department=text(".department"),
            apply=apply["href"] if apply else None,
            status=node.get("data-status"),
        )
    )
    if href and not desc:
        add_link(batch, base, href, "detail")


def generic(base, content, media="text/html"):
    batch = Batch()
    if media == "application/pdf":
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise Denied("protected PDF")
        text = "\n".join(page.extract_text() for page in list(reader.pages)[:5])
        heading = re.search(r"^(?:job title|position)\s*:\s*(.+)", text, re.M | re.I)
        if heading:
            batch.jobs.append(dict(title=heading[1], description=text, url=base))
        if len(reader.pages) > 5:
            batch.issues.append("PDF page cap")
        batch.method = "pdf"
        return batch
    if isinstance(content, bytes):
        content = content.decode("utf-8", "replace")
    if media == "application/json":
        batch.method = "embedded"
        structured(json.loads(content), batch, base)
        return batch
    if media in {"application/xml", "text/xml"}:
        batch.method = "sitemap"
        if re.search(r"<!DOCTYPE|<!ENTITY", content, re.I):
            raise ValueError
        from xml.etree.ElementTree import fromstring

        root = fromstring(content)
        for loc in root.findall(".//{*}loc"):
            add_link(
                batch,
                base,
                loc.text,
                "sitemap" if root.tag.endswith("sitemapindex") else "portal",
            )
        return batch
    soup = BeautifulSoup(content, "html.parser")
    if soup.select_one("input[type=password],.g-recaptcha,#captcha") or re.search(
        r"verify you are human|access denied|sign in to continue",
        soup.get_text(" ", strip=True),
        re.I,
    ):
        raise Denied("access challenge")
    for mime in ("application/ld+json", "application/json"):
        for script in soup.find_all("script", type=mime):
            try:
                structured(json.loads(script.get_text()), batch, base)
            except (ValueError, RecursionError):
                batch.issues.append("malformed structured data")
        if batch.jobs:
            batch.method = "json-ld" if mime.endswith("ld+json") else "embedded"
            break
    if not batch.jobs:
        batch.method = "html"
        for node in soup.select(
            '.job-card,.job-listing,.job-item,.job-detail,[data-job-id],[itemtype$="/JobPosting"]'
        ):
            card(node, base, batch)
    for element in soup.select(
        "a[href],link[rel=next],link[rel=sitemap],[data-next-url],[data-load-more],option[value]"
    ):
        href = (
            element.get("href")
            or element.get("data-next-url")
            or element.get("data-load-more")
            or element.get("value")
        )
        label = element.get_text(" ", strip=True)
        rel = element.get("rel", [])
        if (
            "next" in rel
            or element.has_attr("data-next-url")
            or element.has_attr("data-load-more")
            or re.fullmatch(
                r"next(?: page)?|load more|show more|next [»→]", label, re.I
            )
        ):
            add_link(batch, base, href, "page")
        elif "sitemap" in rel or (href or "").endswith("sitemap.xml"):
            add_link(batch, base, href, "sitemap")
        elif (
            element.name == "option"
            or "department" in parse_qs(urlsplit(href or "").query)
            or "location" in parse_qs(urlsplit(href or "").query)
        ):
            if href and href.startswith(("/", "https://", "?")):
                add_link(batch, base, href, "filter")
        elif (
            element.find_parent(
                class_=re.compile("job-card|job-item|job-listing|job-detail")
            )
            or "apply" in label.lower()
        ):
            continue
        elif re.search(
            r"/(?:jobs?|positions?|openings?)/[^/]+|\.pdf$", href or "", re.I
        ) and not detect(href or ""):
            add_link(batch, base, href, "detail")
        elif re.search(
            r"careers?|open positions|job openings|work with us|join us", label, re.I
        ):
            try:
                batch.portals.append(safe_url(href, base))
            except ValueError:
                pass
        else:
            add_link(batch, base, href)
    if (
        soup.select_one(
            ".infinite-scroll,[data-cursor],button.load-more,.pagination a[href],button[rel=next]"
        )
        or soup.find(
            "button",
            string=re.compile(r"^\s*(load more|show more|next( page)?)\s*$", re.I),
        )
    ) and not any(t["kind"] == "page" for t in batch.follow):
        batch.issues.append("unresolved dynamic pagination")
    return batch


def markdown(base, text, links):
    batch = Batch(method="markdown")
    for link in links:
        add_link(batch, base, link)
    for label, link in re.findall(r"\[([^\]]+)\]\((https?://[^ )]+)\)", text):
        if re.search(r"/(jobs?|openings?|positions?)/.", link) and not re.match(
            "apply|view|details", label, re.I
        ):
            batch.jobs.append(dict(title=label, url=link))
        else:
            add_link(batch, base, link)
    batch.issues.append("provider text has limited coverage")
    return batch
