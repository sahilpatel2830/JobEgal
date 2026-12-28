"""Run from repo root with python -m benchmarks.verification."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.models import Base, Company, Job, Membership
from jobegal.verification.runner import run


def fixture(n):
    for i in range(n):
        # One duplicate per ten inputs. Alternate URL, same requisition.
        original = i - 1 if i % 10 == 9 else i
        company = original // 10 % 10 + 1
        role = original % 8
        title = [
            "Backend Engineer",
            "Python Developer",
            "AI Engineer",
            "Data Analyst",
            "QA Engineer",
            "Platform Engineer",
            "Django Developer",
            "ML Engineer",
        ][role]
        url = f"https://firm{company}.com/jobs/{i}"
        yield Job(
            company_id=company,
            title=title,
            normalized_title=title.lower(),
            location="Ahmedabad",
            url=url,
            posting_url=url,
            source_url=url,
            requisition=None if i % 10 == 0 else f"R{original}",
            external_id=str(original),
            description=f"Develop and maintain Python applications for division {role} with automated tests and monitoring",
        )


def benchmark(n):
    with TemporaryDirectory() as tmp:
        cfg = Settings(_env_file=None, jobegal_db=Path(tmp) / "offline.sqlite")
        engine = make_engine(cfg)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add_all(
                Company(
                    id=i,
                    name=f"Fixture {i}",
                    domain=f"firm{i}.com",
                    verification_status="verified",
                    source_url=f"https://firm{i}.com/",
                )
                for i in range(1, 11)
            )
            db.flush()
            db.add_all(fixture(n))
            db.commit()
        start = perf_counter()
        result = asyncio.run(
            run(cfg, "deduplicate", offline=True, max_jobs=n, duration=600)
        )
        elapsed = perf_counter() - start
        with Session(engine) as db:
            clusters = db.scalar(
                select(func.count(func.distinct(Membership.canonical_id)))
            )
        engine.dispose()
        assert (
            result["status"] == "complete"
            and clusters == n // 10
            and not result["http"]
            and not result["api"]
        )
        return dict(
            size=n,
            seconds=round(elapsed, 3),
            candidates=result["comparisons"],
            clusters=clusters,
        )


if __name__ == "__main__":
    for n in [100, 1000, 5000]:
        print(json.dumps(benchmark(n)), flush=True)
