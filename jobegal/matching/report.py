import csv
import io
import json
from collections import defaultdict
from itertools import batched

from sqlalchemy import select

from jobegal.discovery.providers import now
from jobegal.models import Assessment, CompanyIntelligence, JobMatch
from jobegal.verification.lifecycle import ACTIVE, CLOSED

from .runner import batch, job_ids, selection


def history(db, version):
    return db.execute(
        select(Assessment, JobMatch)
        .join(JobMatch)
        .where(Assessment.revision_id == version)
        .order_by(Assessment.id.desc())
    ).all()


def recommend(db, versions=(), minimum=0):
    selected = selection(db, versions)
    ids = [v.id for v in selected]
    hiring = dict(
        db.execute(
            select(CompanyIntelligence.company_id, CompanyIntelligence.score)
        ).all()
    )
    rows = []
    for group in batched(job_ids(db), 100):
        for r, _, q, results in batch(db, group, ids):
            if not all(results.values()):
                continue
            comparisons = {k: json.loads(m.rationale) for k, m in results.items()}

            def quality(k):
                x = comparisons[k]
                return (
                    not x["failures"],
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
            state = r["status"]
            if (
                state in CLOSED | {"rejected", "conflicting evidence"}
                or info["failures"]
            ):
                bucket = "Excluded"
            elif (
                state not in ACTIVE
                or info["uncertain"]
                or info["coverage"] < 70
                or not r["application_url"]
                or info["score"] < 50
            ):
                bucket = "Review"
            else:
                bucket = "Actionable"
            freshness = r["last_verified"] or r["last_listed"]
            age = (now() - freshness).days if freshness else None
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
                    rank=rank,
                    versions=ties,
                    explanation=info["explanation"]
                    + f" Top version(s) {ties} by eligibility, direct mandatory evidence, score, coverage and preferences. {state} · {bucket}.",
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
    writer = csv.DictWriter(out, fieldnames=keys)
    writer.writeheader()
    for row in safe:
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "-", "+", "@"))
                else v
                for k, v in row.items()
            }
        )
    return out.getvalue()
