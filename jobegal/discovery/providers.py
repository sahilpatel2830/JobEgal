"""Only the runner's locked, quota-checked transport may dispatch provider calls."""

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from uuid import uuid4

import httpx
from sqlalchemy import func, select

from jobegal.logging_config import application_logger
from jobegal.models import ApiUsage

from .strategies import domain, host, normal, suffix

URLS = {
    "search": "https://api.search.tinyfish.ai/",
    "fetch": "https://api.fetch.tinyfish.ai/",
    "map": "https://api.firecrawl.dev/v2/map",
    "scrape": "https://api.firecrawl.dev/v2/scrape",
}
log = application_logger()


class Blocked(Exception):
    pass


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def service(op):
    return "tinyfish" if op in ("search", "fetch") else "firecrawl"


def request(op, target, page, key):
    headers = (
        {"X-API-Key": key}
        if service(op) == "tinyfish"
        else {"Authorization": f"Bearer {key}"}
    )
    if op == "search":
        if not 0 <= page <= 10:
            raise ValueError("page")
        return httpx.Request(
            "GET", URLS[op], headers=headers, params={"query": target, "page": page}
        )
    body = {
        "fetch": {"urls": [target], "format": "markdown", "links": True},
        "map": {"url": target, "limit": 20, "includeSubdomains": False},
        "scrape": {"url": target, "formats": ["markdown", "links"]},
    }[op]
    return httpx.Request("POST", URLS[op], headers=headers, json=body)


def parse(op, data, target):
    if not isinstance(data, dict) or data.get("success") is False:
        raise ValueError
    if op == "search":
        if "-site:linkedin.com" in target:
            # Discard personal snippets before caching. Keep only site brand matches.
            public = []
            for hit in data["results"]:
                url = hit["url"]
                brand = re.split(r"\s+[|–—-]\s+", hit["title"])[0]
                if (
                    domain(url)
                    and normal(brand).replace(" ", "")
                    == suffix(host(url)).domain.replace("-", "")
                    and re.search(r"/(team|engineering|people|about)(/)?$", url, re.I)
                ):
                    public.append(dict(url=url, title=brand, text=brand + " " + url))
            return public
        return [
            dict(url=r["url"], title=r["title"], text=r["snippet"])
            for r in data["results"]
            if host(r["url"])
        ]
    if op == "map":
        links = [x if isinstance(x, str) else x["url"] for x in data["links"]]
        return [dict(url=target, text="", links=links)]
    if op == "fetch":
        r = data["results"][0]
        url = r.get("final_url") or r["url"]
        title = r.get("title")
        text = r["text"]
    else:
        r = data["data"]
        meta = r.get("metadata") or {}
        if int(meta.get("statusCode", 200)) >= 400:
            raise ValueError
        url = meta.get("url") or meta.get("sourceURL") or target
        title = meta.get("title")
        text = r["markdown"]
    if host(url) != host(target) or not text:
        raise ValueError
    return [dict(url=url, title=title or "", text=text, links=r.get("links") or [])]


def allowance(settings, session, provider, op):
    grant = settings.free_grants.get(provider)
    utc = datetime.now(UTC)
    if (
        not grant
        or not utc - timedelta(hours=24) <= grant.confirmed_at <= utc < grant.expires_at
    ):
        raise Blocked("unverified or stale free quota")
    credits = grant.max_credits.get(op, 0)
    month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    spent = (
        session.scalar(
            select(func.sum(ApiUsage.cost_usd_micros)).where(
                ApiUsage.created_at >= month
            )
        )
        or 0
    )
    if (
        grant.price_usd > 0 and not settings.paid_api_enabled
    ) or spent + grant.price_usd * 1000000 > settings.budget_usd * 1000000:
        raise Blocked("paid budget rejected")
    if credits <= 0 or grant.price_usd != 0:
        raise Blocked("unknown or paid pricing")
    # Count the whole UTC month, including failed and interrupted attempts.
    used = (
        session.scalar(
            select(func.sum(ApiUsage.credits_reserved)).where(
                ApiUsage.provider == provider,
                ApiUsage.created_at >= month,
            )
        )
        or 0
    )
    # Require a fresh confirmation at a UTC month boundary too.
    if grant.confirmed_at.astimezone(UTC).date().replace(day=1) != utc.date().replace(
        day=1
    ):
        raise Blocked("new month requires quota confirmation")
    if used + credits > grant.available:
        raise Blocked("free quota exhausted")
    return credits


def retry_seconds(value):
    try:
        return max(1, int(value))
    except ValueError:
        try:
            return max(
                1,
                int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
                + 1,
            )
        except (ValueError, TypeError, OverflowError):
            return 60


class Gateway:
    def __init__(self, session, settings, scan, client, max_calls):
        self.db = session
        self.settings = settings
        self.scan = scan
        self.client = client
        self.max_calls = max_calls
        self.disabled = set()
        self.denied_sites = set()

    async def get(self, op, target, page=0):
        provider = service(op)
        cfg = self.settings
        db = self.db
        if op != "search" and (
            not host(target)
            or host(target) in self.denied_sites
            or host(target) not in cfg.permitted_sites
        ):
            raise Blocked("site permission missing")
        digest = hashlib.sha256(json.dumps([op, target, page]).encode()).hexdigest()
        cached = db.scalar(
            select(ApiUsage)
            .where(
                ApiUsage.cache_key == digest,
                ApiUsage.outcome == "ok",
                ApiUsage.created_at > now() - timedelta(hours=24),
            )
            .order_by(ApiUsage.id.desc())
        )
        self.checked = now().isoformat()
        if cached:
            self.checked = cached.created_at.isoformat()
            return json.loads(cached.payload)
        if not getattr(
            cfg,
            {"search": "tinysearch_enabled", "fetch": "tinyfetch_enabled"}.get(
                op, "firecrawl_enabled"
            ),
        ):
            raise Blocked("disabled")
        key = getattr(cfg, provider + "_api_key")
        if not key or not key.get_secret_value().strip():
            raise Blocked("missing credentials")
        if provider in self.disabled:
            raise Blocked("provider suspended")
        for attempt in range(3):
            calls = db.scalar(
                select(func.count())
                .select_from(ApiUsage)
                .where(ApiUsage.scan_id == self.scan.id)
            )
            if calls >= self.max_calls:
                raise Blocked("call limit")
            delay = db.scalar(
                select(func.max(ApiUsage.retry_after)).where(
                    ApiUsage.provider == provider
                )
            )
            if delay and delay > now():
                raise Blocked("rate limited")
            allowance(cfg, db, provider, op)
            last = db.scalar(
                select(func.max(ApiUsage.created_at)).where(
                    ApiUsage.provider == provider
                )
            )
            if last:
                await asyncio.sleep(max(0, 2 - (now() - last).total_seconds()))
            bound = allowance(cfg, db, provider, op)
            await asyncio.sleep(0)
            if db.scalar(
                select(ApiUsage.id).filter_by(cache_key=digest, outcome="uncertain")
            ):
                raise Blocked("unsettled attempt requires review")
            item = ApiUsage(
                scan_id=self.scan.id,
                request_key=uuid4().hex,
                provider=provider,
                operation=op,
                credits_reserved=bound,
                cache_key=digest,
                outcome="uncertain",
            )
            db.add(item)
            db.commit()
            log.info(f"discovery.{op}.attempt")
            retry = False
            try:
                response = await self.client.send(
                    request(op, target, page, key.get_secret_value()),
                    follow_redirects=False,
                )
                response.raise_for_status()
                data = response.json()
                rows = parse(op, data, target)
                for row in rows:
                    if (
                        not isinstance(row.get("text"), str)
                        or not isinstance(row.get("title", ""), str)
                        or not isinstance(row.get("links", []), list)
                    ):
                        raise ValueError
                count = data.get(
                    "creditsUsed",
                    (data.get("data") or {}).get("metadata", {}).get("creditsUsed")
                    if op == "scrape"
                    else None,
                )
                if type(count) is int and count >= 0:
                    item.credits_used = count
                    if count > bound:
                        item.credits_reserved = count
                        self.disabled.add(provider)
                        raise ValueError
                item.payload = json.dumps(rows)
                if key.get_secret_value() in item.payload:
                    item.payload = None
                    raise ValueError
                item.outcome = "ok"
                db.commit()
                return rows
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                item.outcome = f"HTTP {status}"
                if op != "search" and status in (401, 403, 429):
                    self.denied_sites.add(host(target))
                if status in (401, 402, 403):
                    self.disabled.add(provider)
                if status == 429:
                    seconds = retry_seconds(
                        exc.response.headers.get("retry-after", "60")
                    )
                    item.retry_after = now() + timedelta(seconds=min(seconds, 31536000))
                retry = status >= 500 and status != 501
            except (httpx.HTTPError, TimeoutError) as exc:
                item.outcome = type(exc).__name__
                retry = not isinstance(exc, httpx.ProxyError)
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                item.outcome = "invalid response"
            db.commit()
            log.warning(f"discovery.{op}.failed")
            if not retry or attempt == 2:
                raise Blocked(item.outcome)
            await asyncio.sleep(2**attempt)


def relevant(url):
    return host(url) and re.search(
        "about|compan|member|director|partner|engineering|technology|team|invest|industry",
        url,
        re.I,
    )
