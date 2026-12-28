"""Evidence strength, never a probability. Use only the strongest observation per factor."""

import json
from datetime import timedelta

from jobegal.discovery.strategies import host

from .classify import TECH_TIERS, belongs


def reliability(doc, company, channel, policy):
    source = policy.trusted_hosts.get(host(doc.url), "other")
    own = belongs(doc.url, company)
    snippet = channel in {"search", "discovery"}
    if own and company.verification_status == "corroborated":
        cap = min(policy.corroborated_cap, 55 if snippet else 100)
        quality = min(policy.reliability["official"], cap)
        kind = "snippet" if snippet else "first-party evidence"
        return (
            "corroborated",
            quality,
            f"Phase 2 corroborated domain, {kind} ({quality}%)",
            "unverified",
        )
    if own and company.verification_status == "verified":
        source = "official"
    quality = policy.reliability[source]
    reason = f"{source} source ({quality}%)"
    confirmed = source in {"official", "government", "partner"} and not snippet
    if not confirmed:
        quality = min(quality, 55)
        reason += "; unverified snippet or attribution (cap 55%)"
    return source, quality, reason, "confirmed" if confirmed else "unverified"


def freshness(published, today, policy):
    if not published:
        return "unknown", 0.6, today + timedelta(days=policy.fresh_days)
    age = (today - published).days
    expiry = published + timedelta(days=policy.expire_days)
    if age < 0:
        return "future", 0, today
    if age >= policy.expire_days:
        return "outdated", 0, expiry
    if age >= policy.fresh_days:
        return "aging", 0.5, expiry
    return "fresh", 1, published + timedelta(days=policy.fresh_days)


def effective_ages(pairs, today, policy):
    """Use the oldest known publication across identical statements."""
    originals = {}
    first_seen = {}
    for signal, source in pairs:
        if source.published:
            originals[signal.id] = min(
                source.published, originals.get(signal.id, source.published)
            )
        else:
            first_seen[signal.id] = min(
                source.review_on, first_seen.get(signal.id, source.review_on)
            )
    for signal, source in pairs:
        original = originals.get(signal.id)
        age, factor, review = freshness(original, today, policy)
        if not source.published:
            review = min(review, first_seen[signal.id])
            if today >= review or not factor:
                age, factor = "outdated", 0
            else:
                age, factor = "undated", min(factor, 0.6)
        yield signal, source, age, factor, review


def technology_match(signal, policy):
    """Return the strongest recognized match once, even for multi-stack evidence."""
    matches = []
    for label in json.loads(signal.technologies):
        tier = TECH_TIERS.get(label.strip().casefold())
        if tier:
            matches.append((getattr(policy.technology_weights, tier), tier, label))
    return max(matches, default=(0, None, None))


def score(pairs, today, policy):
    best = {
        key: {"points": 0, "weight": weight, "reason": "No eligible evidence"}
        for key, weight in policy.weights.items()
    }
    for signal, source, age, factor, _ in effective_ages(list(pairs), today, policy):
        if not factor:
            continue
        dims = set()
        if signal.category == "hiring":
            dims.add("hiring")
        if signal.category == "technology":
            dims.add("technology")
        if signal.category == "team":
            dims.add("team")
        if signal.category in {"growth", "expansion"}:
            dims.add("growth")
        if signal.geography:
            dims.add("geography")
        if source.published:
            dims.add("freshness")
        for key in dims:
            weight = policy.weights[key]
            percent = 100
            reason = f"{source.reason}, {age} × {factor}"
            if key == "technology":
                percent, tier, label = technology_match(signal, policy)
                if not tier:
                    continue
                reason = f"{label} ({tier}, {percent}% of {weight}), {reason}"
            points = round(weight * percent / 100 * source.confidence / 100 * factor, 2)
            if points > best[key]["points"]:
                best[key] = dict(
                    points=points,
                    weight=weight,
                    reason=reason,
                    source=source.source_url,
                    signal=signal.id,
                )
    total = sum(item["points"] for item in best.values())
    if not total:
        return None, "Insufficient evidence", best
    value = min(100, round(total))
    priority = next(
        (
            label
            for cutoff, label in zip(
                policy.thresholds,
                ("High priority", "Promising", "Monitor"),
                strict=True,
            )
            if value >= cutoff
        ),
        "Low priority",
    )
    return value, priority, best
