"""Bounded, opt-in HTTPS reads. Pinned direct connections without ambient proxy settings."""

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
from datetime import timedelta
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from sqlalchemy import func, select

from jobegal.discovery.providers import now, retry_seconds
from jobegal.discovery.strategies import host
from jobegal.models import PublicRequest
from jobegal.workflow import context

LIMIT = 2_000_000
TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/json",
    "application/xml",
    "text/xml",
    "application/pdf",
}
AGENT = "JobEgal"


class Denied(Exception):
    pass


def safe_url(raw, base=""):
    if (
        not isinstance(raw, str)
        or not raw.strip()
        or raw.startswith("#")
        or re.search(r"[\\\x00-\x1f]", raw)
    ):
        raise ValueError("bad link")
    p = urlsplit(urljoin(base, raw.strip()))
    h = host("https://" + p.netloc)
    if p.scheme != "https" or not h or p.username or ":" in p.netloc or len(raw) > 4096:
        raise ValueError("unsafe address")
    path = p.path or "/"
    if (
        re.search(r"%(?![0-9a-fA-F]{2})|%(?:25|2f|5c|00|3f|23|3b)", path, re.I)
        or any(x in {".", ".."} for x in unquote(path).split("/"))
        or ";" in path
        or "//" in path
    ):
        raise ValueError("ambiguous path")
    query = []
    for key, value in parse_qsl(p.query, keep_blank_values=True, max_num_fields=32):
        if key.lower().startswith("utm_") or key.lower() in {
            "gclid",
            "fbclid",
            "gh_src",
        }:
            continue
        if (
            re.search(
                r"token|password|secret|signature|session|auth|api.?key|redirect|returnurl|callback|^url$|email",
                key,
                re.I,
            )
            or "://" in value
            or "@" in value
        ):
            raise ValueError("sensitive query")
        query.append((key, value))
    return f"https://{h}{path}" + ("?" + urlencode(sorted(query)) if query else "")


def allowed(url, paths):
    p = urlsplit(safe_url(url))
    path = unquote(p.path)
    if not any(
        prefix.startswith("/")
        and (path == prefix.rstrip("/") or path.startswith(prefix.rstrip("/") + "/"))
        for prefix in paths.get(p.hostname, [])
    ):
        raise Denied("host or path not permitted")


async def resolve(h):
    info = await asyncio.get_running_loop().getaddrinfo(h, 443, type=socket.SOCK_STREAM)
    return [entry[4][0] for entry in info]


def public_ip(values):
    if not values:
        raise Denied("DNS failure")
    for value in values:
        ip = ipaddress.ip_address(value)
        if (
            not ip.is_global
            or ip.is_reserved
            or ip.is_multicast
            or getattr(ip, "ipv4_mapped", None)
            or getattr(ip, "sixtofour", None)
            or getattr(ip, "teredo", None)
        ):
            raise Denied("non-public address")
    return values[0]


def robots_policy(body, url):
    # Fail closed on wildcard and percent-encoded disallows unsupported by robotparser.
    parser = RobotFileParser()
    parser.parse(body.splitlines())
    if not parser.can_fetch(AGENT, url):
        raise Denied("robots denied")
    for line in body.splitlines():
        field, _, value = line.partition(":")
        if field.strip().lower() == "disallow":
            rule = unquote(value.split("#")[0].strip())
            if rule and re.match(
                re.escape(rule.rstrip("$")).replace(r"\*", ".*"),
                unquote(urlsplit(url).path)
                + ("?" + urlsplit(url).query if urlsplit(url).query else ""),
            ):
                raise Denied("robots denied")
    rate = parser.request_rate(AGENT)
    if rate and not rate.requests:
        raise Denied("robots rate")
    return max(
        1, parser.crawl_delay(AGENT) or 0, rate.seconds / rate.requests if rate else 0
    )


def pinned_client(transport=None):
    # HTTP pools key by URL origin (the IP here), not Host or TLS SNI.
    # A fresh HTTP/1 connection per request prevents cross-host TLS reuse.
    return httpx.AsyncClient(
        transport=transport,
        trust_env=False,
        verify=True,
        http2=False,
        limits=httpx.Limits(max_keepalive_connections=0),
        timeout=10,
    )


class PublicGateway:
    def __init__(self, db, run, client, paths, limit, resolver=resolve):
        self.db, self.run, self.client = db, run, client
        self.paths, self.limit, self.resolver = paths, limit, resolver
        self.delay = {}
        self.cached_at = None

    async def _read(self, url, body=None, robots=False):
        if not robots:
            allowed(url, self.paths)
        h = urlsplit(url).hostname
        key = hashlib.sha256(
            json.dumps(["pinned-v2", url, body], sort_keys=True).encode()
        ).hexdigest()
        db = self.db
        cached = db.scalar(
            select(PublicRequest)
            .where(
                PublicRequest.cache_key == key,
                PublicRequest.outcome == "ok",
                PublicRequest.created_at > now() - timedelta(minutes=30),
            )
            .order_by(PublicRequest.id.desc())
        )
        if not robots:
            self.cached_at = cached.created_at if cached else None
        if cached and not context.cache_enabled():
            cached = None
            self.cached_at = None
        if cached:
            return cached.media, cached.content
        for attempt in range(2):
            context.before_request(db, "http")
            if (
                db.scalar(
                    select(func.count())
                    .select_from(PublicRequest)
                    .filter_by(run_id=self.run.id)
                )
                >= self.limit
            ):
                raise Denied("HTTP limit")
            latest = db.scalar(
                select(PublicRequest)
                .filter_by(host=h)
                .order_by(PublicRequest.id.desc())
            )
            if latest:
                if latest.retry_after and latest.retry_after > now():
                    raise Denied("rate limited")
                await asyncio.sleep(
                    max(
                        0,
                        self.delay.get(h, 1)
                        + 1
                        - (now() - latest.created_at).total_seconds(),
                    )
                )
            ip = public_ip(await asyncio.wait_for(self.resolver(h), 5))
            # Pin the validated address while preserving Host and TLS identity.
            pinned = httpx.URL(url).copy_with(host=ip)
            context.before_request(db, "http")
            record = PublicRequest(
                run_id=self.run.id, host=h, cache_key=key, outcome="interrupted"
            )
            db.add(record)
            db.commit()
            try:
                headers = {
                    "Host": h,
                    "User-Agent": AGENT,
                    "Accept-Encoding": "identity",
                }
                req = httpx.Request(
                    "POST" if body is not None else "GET",
                    pinned,
                    headers=headers,
                    json=body,
                    extensions={"sni_hostname": h},
                )
                async with asyncio.timeout(12):
                    response = await self.client.send(
                        req, stream=True, follow_redirects=False
                    )
                    try:
                        status = response.status_code
                        if response.is_redirect and not robots and body is None:
                            record.outcome = "redirect"
                            return "redirect", safe_url(
                                response.headers["location"], url
                            )
                        if status == 429:
                            record.retry_after = now() + timedelta(
                                seconds=min(
                                    31536000,
                                    retry_seconds(
                                        response.headers.get("retry-after", "60")
                                    ),
                                )
                            )
                        if status in (502, 503, 504) and not attempt:
                            record.outcome = str(status)
                            continue
                        if status == 404 and robots:
                            media, data = "text/plain", b""
                        else:
                            if status != 200:
                                raise Denied(f"HTTP {status}")
                            media = (
                                response.headers.get("content-type", "")
                                .split(";")[0]
                                .lower()
                                .strip()
                            )
                            if media not in TYPES or (robots and media != "text/plain"):
                                raise Denied("unsupported content")
                            if (
                                response.headers.get("content-encoding", "identity")
                                != "identity"
                                or int(response.headers.get("content-length", 0))
                                > LIMIT
                            ):
                                raise Denied("encoded or oversized response")
                            data = bytearray()
                            async for chunk in response.aiter_bytes():
                                if len(data) + len(chunk) > LIMIT:
                                    raise Denied("response too large")
                                data.extend(chunk)
                            data = bytes(data)
                        record.media, record.content, record.outcome = media, data, "ok"
                        return media, data
                    finally:
                        await response.aclose()
            except (httpx.TimeoutException, TimeoutError):
                record.outcome = "timeout"
                if attempt:
                    raise Denied("timeout") from None
            except (ValueError, Denied, httpx.HTTPError):
                record.outcome = "blocked or unavailable"
                raise
            finally:
                db.commit()

    async def permitted(self, url):
        allowed(url, self.paths)
        h = urlsplit(url).hostname
        _, rules = await self._read(f"https://{h}/robots.txt", robots=True)
        self.delay[h] = robots_policy(rules.decode("utf-8-sig"), url)

    async def get(self, url, body=None):
        url = safe_url(url)
        origin = urlsplit(url).hostname
        for _ in range(4):
            await self.permitted(url)
            media, data = await self._read(url, body)
            if media != "redirect":
                return url, media, data
            if urlsplit(data).hostname != origin:
                raise Denied("cross-host redirect")
            from .ats import tenant

            if tenant(data) != tenant(url):
                raise Denied("different tenant after redirect")
            url = data
        raise Denied("redirect limit")
