import csv
import io
import json
import re
from collections import defaultdict
from datetime import UTC, datetime
from itertools import batched

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import Assessment, CompanyIntelligence, JobMatch
from jobegal.verification.lifecycle import ACTIVE, CLOSED
from jobegal.workflow.context import checkpoint
from jobegal.workflow.scope import relevant

from .runner import batch, job_ids, selection


def history(db, version):
    return db.execute(
        select(Assessment, JobMatch)
        .join(JobMatch)
        .where(Assessment.revision_id == version)
        .order_by(Assessment.id.desc())
    ).all()


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt
    except (ValueError, OverflowError):
        return None


def availability(row, clock):
    reasons = []
    if row["status"] not in ACTIVE:
        reasons.append(row["status"])
    if not row["application_url"]:
        reasons.append("No authorized application URL")
    due = timestamp(row.get("due"))
    if row.get("due") is not None and (not due or due <= clock):
        reasons.append("Verification overdue or invalid")
    dates = [
        timestamp(row[k])
        for k in ("last_verified", "last_listed")
        if row.get(k) is not None
    ]
    if any(not d or d > clock for d in dates):
        reasons.append("Invalid evidence timestamp")
        return None, reasons
    age = (clock - dates[0]).days if dates else None
    if row["status"] == "verified application available" and not dates:
        reasons.append("Undated application evidence")
    if not due and age is not None and age >= 7:
        reasons.append("Reverification needed")
    return age, reasons


def eligibility(x, status, reasons):
    if status in CLOSED | {"rejected", "conflicting evidence"} or x["failures"]:
        return "Excluded", x["failures"] or [status]
    concerns = reasons + x["uncertain"]
    if x["coverage"] < 70:
        concerns.append("Limited evidence")
    if x["score"] < 50:
        concerns.append("Low compatibility")
    return ("Review" if concerns else "Actionable"), concerns


def recommend(db, versions=(), minimum=0, *, allowed=None, scope=None):
    clock = now()
    selected = selection(db, versions)
    ids = [v.id for v in selected]
    hiring = dict(
        db.execute(
            select(CompanyIntelligence.company_id, CompanyIntelligence.score)
        ).all()
    )
    rows = []
    jobs = job_ids(db)
    if allowed is not None:
        jobs = [id_ for id_ in jobs if id_ in allowed]
    for group in batched(jobs, 100):
        checkpoint()
        for r, _, q, results in batch(db, group, ids):
            checkpoint()
            if scope and not relevant(r, scope):
                continue
            if not all(results.values()):
                continue
            comparisons = {k: json.loads(m.rationale) for k, m in results.items()}

            state = r["status"]
            age, reasons = availability(r, clock)
            for x in comparisons.values():
                x["eligibility"], x["eligibility_reasons"] = eligibility(
                    x, state, reasons
                )

            def quality(k):
                x = comparisons[k]
                return (
                    {"Actionable": 2, "Review": 1, "Excluded": 0}[x["eligibility"]],
                    not x["mandatory_warnings"],
                    x["score"],
                    x["coverage"],
                    x["preference"],
                )

            best = max(ids, key=quality)
            info = comparisons[best]
            if info["score"] < minimum:
                continue
            ties = [k for k in ids if quality(k) == quality(best)]
            differences = {
                k: {
                    part: round(data["points"] - info["components"][part]["points"], 2)
                    for part, data in x["components"].items()
                }
                for k, x in comparisons.items()
            }
            bucket = info["eligibility"]
            decision = " ".join(
                f"CV {k} {x['eligibility']} ({x['score']}) "
                + ", ".join(x["eligibility_reasons"])
                for k, x in comparisons.items()
            )
            potential = hiring.get(r["company_id"])
            rank = round(
                0.72 * info["score"]
                + 0.1 * info["coverage"]
                + 0.08 * (r["confidence"] or 0)
                + (0.05 * max(0, 100 - 10 * age) if age is not None else 0)
                + min(3, info["preference"])
                + (potential or 0) * 0.02,
                2,
            )
            rows.append(
                dict(
                    job=r["id"],
                    first_seen=r.get("first_seen"),
                    employer=r["employer"],
                    title=r["title"],
                    location=r["location"],
                    status=state,
                    verification_confidence=r["confidence"],
                    last_verified=r["last_verified"],
                    age_days=age,
                    hiring=potential,
                    preference=info["preference"],
                    application_url=r["application_url"]
                    if bucket == "Actionable"
                    else None,
                    category=bucket,
                    score=info["score"],
                    coverage=info["coverage"],
                    rank=max(0, min(100, rank)),
                    versions=ties,
                    explanation=info["explanation"]
                    + f" Top version(s) {ties} by eligibility, direct mandatory evidence, score, coverage and preferences. {state} · {bucket}. {decision}",
                    matched_required=", ".join(
                        c["skill"]
                        for c in info["checks"]
                        if c["kind"] == "required"
                        and c["match"] in {"exact", "equivalent"}
                    ),
                    missing_skills=", ".join(g["skill"] for g in info["gaps"]),
                    experience=info["components"]["experience"]["reason"],
                    location_fit=info["components"]["location"]["reason"],
                    warnings="; ".join(info["failures"] + info["mandatory_warnings"]),
                    differences=differences,
                    comparisons=comparisons,
                    requirements=json.loads(q.content),
                )
            )
    return sorted(
        rows,
        key=lambda r: (
            ["Actionable", "Review", "Excluded"].index(r["category"]),
            -r["rank"],
            r["job"],
        ),
    )


def gaps(rows):
    stats = defaultdict(
        lambda: dict(required=set(), preferred=set(), missing=set(), related=set())
    )
    relevant = sum(r["category"] != "Excluded" for r in rows)
    for r in rows:
        if r["category"] == "Excluded":
            continue
        detail = r["comparisons"][r["versions"][0]]
        for c in detail["checks"]:
            s = stats[c["skill"]]
            s[c["kind"]].add(r["job"])
            if c["match"] in {"unknown", "missing", "transferable"}:
                s["missing"].add(r["job"])
                if c["via"]:
                    s["related"].add(c["via"])
    return sorted(
        [
            dict(
                skill=k,
                vacancies=len(v["required"] | v["preferred"]),
                required=len(v["required"]),
                preferred=len(v["preferred"]),
                gaps=len(v["missing"]),
                request_percent=round(
                    100 * len(v["required"] | v["preferred"]) / max(1, relevant), 1
                ),
                suggestion="Prioritize evidence or practice"
                if v["required"] & v["missing"]
                else "Optional practice"
                if v["missing"]
                else "Evidence present",
                related=", ".join(sorted(v["related"])),
                priority=len(v["missing"] & v["required"]) * 2
                + len(v["missing"] & v["preferred"]),
            )
            for k, v in stats.items()
        ],
        key=lambda s: -s["priority"],
    )


def export(rows, fmt):
    keys = [
        "job",
        "employer",
        "title",
        "location",
        "status",
        "score",
        "coverage",
        "category",
        "rank",
        "application_url",
    ]
    safe = [{k: r[k] for k in keys} for r in rows]
    if fmt == "json":
        return json.dumps(safe)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=keys, quoting=csv.QUOTE_ALL)
    writer.writeheader()
    for row in safe:
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str)
                and re.match(r"^[\s\x00-\x1f\ufeff]*[=+@-]|^[\t\r\n]", v)
                else v
                for k, v in row.items()
            }
        )
    return out.getvalue()
