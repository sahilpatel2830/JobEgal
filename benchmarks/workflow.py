"""Isolated workflow timing, including a simulated restart at a stage boundary."""

import json
import tempfile
from pathlib import Path
from time import perf_counter

from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.matching.profiles import correct
from jobegal.models import Base, Company, Job
from jobegal.workflow.engine import execute, lookup
from jobegal.workflow.profile import Profile
from jobegal.workflow.reports import encode, report


def benchmark(n):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Settings(_env_file=None, jobegal_db=Path(tmp) / "bench.sqlite")
        t = perf_counter()
        engine = make_engine(cfg)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for skill in ("FastAPI", "Django", "Flask"):
                correct(
                    db,
                    skill,
                    dict(
                        years=3,
                        titles=["Python Developer"],
                        projects=["Build Python APIs with " + skill],
                    ),
                    {},
                )
            for i in range(n):
                if i % 20 == 0:
                    host = f"employer{i}.example.org"
                    root = "https://" + host
                    db.add(
                        Company(
                            name=host,
                            domain=host,
                            source_url=root,
                            verification_status="verified",
                        )
                    )
                    db.flush()
                url = f"{root}/job/{i}"
                db.add(
                    Job(
                        company_id=i // 20 + 1,
                        url=url,
                        posting_url=url,
                        source_url=url,
                        location="Ahmedabad",
                        title="Python Developer",
                        external_id=str(i),
                        requisition=str(i),
                        description="Build Python APIs",
                        details=json.dumps(
                            dict(required="Python and FastAPI", minimum=2)
                        ),
                    )
                )
            db.commit()
        times = dict(n=n, seed=round(perf_counter() - t, 3))
        for mode in ("maximum", "quick"):
            t = perf_counter()
            row = execute(cfg, mode, Profile(jobs=n, employers=n, seconds=1800))
            times[mode] = round(perf_counter() - t, 3)
            assert row["status"] in ("partial", "completed"), row
            stages = {s["stage"]: s["elapsed"] for s in row["stages"]}
            times[mode + "_stages"] = stages
            times[mode + "_overhead"] = round(times[mode] - sum(stages.values()), 3)
            assert (
                row["stages"][5]["computed" if mode == "maximum" else "reused"] == n * 3
            ), row
        with Session(engine) as db:
            t = perf_counter()
            payload = encode(report(db, "recommendations", Profile()), "json")
            times["json_report"] = round(perf_counter() - t, 3)
            assert len(json.loads(payload)) == n
            lookup(db, row["run_id"]).status = "interrupted"
            db.commit()
        t = perf_counter()
        execute(cfg, key=row["run_id"])
        times["recover"] = round(perf_counter() - t, 4)
        engine.dispose()
        print(json.dumps(times), flush=True)


if __name__ == "__main__":
    for n in [100, 1000, 5000]:
        benchmark(n)
