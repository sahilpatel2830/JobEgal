"""Only the runner's locked, quota-checked transport may dispatch provider calls."""

import asyncio
import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy import func, select

from jobegal.logging_config import application_logger
from jobegal.models import ApiUsage
from jobegal.workflow import context

from .strategies import brand_matches, canonical, host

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


def failure(url, reason):
    # Never persist provider error strings, which may include credentials.
    return dict(url=url if host(url) else None, text="", failure=reason)


def link_list(items, issues, target):
    links = []
    if not isinstance(items, list):
        issues.append(failure(target, "invalid links"))
        return links
    for entry in items:
        url = entry.get("url") if isinstance(entry, dict) else entry
        if not host(url) or (isinstance(entry, dict) and entry.get("error")):
            issues.append(failure(url, "invalid or failed link"))
        else:
            links.append(canonical(url))
    return links


def publication(value):
    """Carry only explicit ISO publication dates, never infer them from crawl times."""
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.*)?", value):
        try:
            return date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    return None


def parse(op, data, target):
    if not isinstance(data, dict) or data.get("success") is False:
        raise ValueError
    if op in {"map", "scrape"} and data.get("success") is not True:
        raise ValueError
    rows = []
    issues = []
    errors = data.get("errors") or []
    if not isinstance(errors, list):
        raise ValueError
    for error in errors:
        issues.append(
            failure(
                error.get("url") if isinstance(error, dict) else target,
                "provider URL error",
            )
        )
    if data.get("warning"):
        issues.append(failure(target, "provider warning"))
    if op == "map":
        links = link_list(data["links"], issues, target)
        rows.append(dict(url=target, text="", links=links))
    else:
        entries = (
            [data["data"]]
            if op == "scrape"
            else data.get("results", [] if issues else None)
        )
        if not isinstance(entries, list):
            raise ValueError
        for item in entries:
            url = target
            try:
                if not isinstance(item, dict) or item.get("error"):
                    raise ValueError
                if op == "search":
                    url = item["url"]
                    title = item["title"]
                    if (
                        not host(url)
                        or not isinstance(title, str)
                        or not isinstance(item["snippet"], str)
                    ):
                        raise ValueError
                    if "-site:linkedin.com" in target:
                        brand = re.split(r"\s+[|–—-]\s+", title)[0]
                        if brand_matches(brand, url) and re.search(
                            r"/(team|engineering|people|about)/?$", url, re.I
                        ):
                            rows.append(
                                dict(url=url, title=brand, text=brand + " " + url)
                            )
                    else:
                        rows.append(
                            dict(
                                url=url,
                                title=title,
                                text=item["snippet"],
                                published=publication(item.get("date")),
                            )
                        )
                    continue
                if op == "fetch":
                    url = item["url"]
                    if canonical(url) != canonical(target):
                        raise ValueError
                    url = item.get("final_url") or url
                    title = item.get("title")
                    content = item["text"]
                else:
                    meta = item.get("metadata") or {}
                    if not 200 <= int(meta.get("statusCode", 200)) < 300 or meta.get(
                        "error"
                    ):
                        raise ValueError
                    if meta.get("sourceURL") and canonical(
                        meta["sourceURL"]
                    ) != canonical(target):
                        raise ValueError
                    url = meta.get("url") or meta.get("sourceURL") or target
                    title = meta.get("title")
                    content = item["markdown"]
                if (
                    host(url) != host(target)
                    or not isinstance(content, str)
                    or not content.strip()
                    or not isinstance(title or "", str)
                ):
                    raise ValueError
                if (
                    urlsplit(target).scheme == "https"
                    and urlsplit(url).scheme != "https"
                ):
                    raise ValueError
                if item.get("warning"):
                    issues.append(failure(target, "document warning"))
                rows.append(
                    dict(
                        url=canonical(url),
                        requested_url=target,
                        published=publication(
                            item.get("published_date")
                            if op == "fetch"
                            else meta.get("article:published_time")
                            or meta.get("publishedTime")
                        ),
                        title=title or "",
                        text=content,
                        links=link_list(item.get("links", []), issues, target),
                    )
                )
            except (TypeError, KeyError, ValueError, AttributeError):
                issues.append(failure(url, "invalid or denied result"))
    if not rows and op in {"fetch", "scrape"} and not data.get("errors"):
        raise ValueError
    return rows + issues


def allowance(settings, session, provider, op, *, remaining=False):
    balances = []
    grant = settings.free_grants.get(provider)
    utc = datetime.now(UTC)
    if (
        not grant
        or not utc - timedelta(hours=24) <= grant.confirmed_at <= utc < grant.expires_at
    ):
        raise Blocked("unverified or stale free quota")
    credits = grant.max_credits.get(op, 0)
    month = utc.replace(tzinfo=None, day=1, hour=0, minute=0, second=0, microsecond=0)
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
    day = month.replace(day=utc.day)
    windows = {"daily": day, "monthly": month, "account": None}
    limits = {
        "daily": grant.daily_limit,
        "monthly": grant.monthly_limit,
        "account": grant.account_limit,
    }
    primary = limits[grant.period]
    limits[grant.period] = (
        grant.available if primary is None else min(primary, grant.available)
    )
    for kind, start in windows.items():
        limit = limits[kind]
        if limit is None:
            continue
        usage = select(func.sum(ApiUsage.credits_reserved)).where(
            ApiUsage.provider == provider,
            (ApiUsage.account == grant.account) | ApiUsage.account.is_(None),
        )
        if start:
            if grant.confirmed_at.astimezone(UTC).replace(tzinfo=None) < start:
                raise Blocked("new quota period requires confirmation")
            usage = usage.where(ApiUsage.created_at >= start)
        balances.append(limit - (session.scalar(usage) or 0))
        if balances[-1] < credits:
            raise Blocked("free quota exhausted")
    return (credits, min(balances)) if remaining else credits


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

    async def get(self, op, target, page=0, *, cache_scope="v2", minimize=None):
        provider = service(op)
        cfg = self.settings
        db = self.db
        if op != "search" and (
            not host(target)
            or host(target) in self.denied_sites
            or host(target) not in cfg.permitted_sites
        ):
            raise Blocked("site permission missing")
        legacy_key = hashlib.sha256(json.dumps([op, target, page]).encode()).hexdigest()
        if op != "search":
            target = canonical(target)
        grant = cfg.free_grants.get(provider)
        digest = hashlib.sha256(
            json.dumps(
                [cache_scope, grant.account if grant else None, op, target, page]
            ).encode()
        ).hexdigest()
        cached = db.scalar(
            select(ApiUsage)
            .where(
                ApiUsage.cache_key == digest,
                ApiUsage.outcome.in_(["ok", "partial"]),
                ApiUsage.created_at > now() - timedelta(hours=24),
            )
            .order_by(ApiUsage.id.desc())
        )
        self.checked = now().isoformat()
        if context.active.get() and not getattr(
            cfg,
            {"search": "tinysearch_enabled", "fetch": "tinyfetch_enabled"}.get(
                op, "firecrawl_enabled"
            ),
        ):
            raise Blocked("disabled")
        if cached and context.cache_enabled():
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
            context.before_request(db, "api")
            if not context.provider_allowed(db, provider):
                raise Blocked("workflow quota or suspension")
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
                select(ApiUsage.id).where(
                    ApiUsage.cache_key.in_([digest, legacy_key]),
                    ApiUsage.outcome == "uncertain",
                )
            ):
                raise Blocked("unsettled attempt requires review")
            context.before_request(db, "api")
            item = ApiUsage(
                scan_id=self.scan.id,
                request_key=uuid4().hex,
                provider=provider,
                account=cfg.free_grants[provider].account,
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
                if not isinstance(data, dict):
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
                rows = parse(op, data, target)
                if minimize is not None:
                    rows = minimize(rows)
                item.payload = json.dumps(rows)
                if key.get_secret_value() in item.payload:
                    item.payload = None
                    raise ValueError
                item.outcome = (
                    "partial" if any("failure" in row for row in rows) else "ok"
                )
                if rows and all("failure" in row for row in rows):
                    item.outcome = "failed"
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
            if context.active.get() and (retry or item.outcome == "invalid response"):
                item.outcome = "uncertain"
                retry = False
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
