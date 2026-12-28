"""Temporary synthetic SQLite database. No candidate files or network."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.matching.profiles import correct
from jobegal.matching.runner import run
from jobegal.models import Base, Company, Job


def benchmark(n):
    with TemporaryDirectory() as tmp:
        cfg = Settings(_env_file=None, jobegal_db=Path(tmp) / "synthetic.sqlite")
        engine = make_engine(cfg)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(
                Company(
                    name="Synthetic",
                    domain="example.com",
                    source_url="https://example.com",
                    verification_status="verified",
                )
            )
            db.flush()
            for skill in ["Django", "FastAPI", "LangChain"]:
                correct(
                    db,
                    skill,
                    dict(
                        titles=["Python Developer"],
                        years=3,
                        projects=["Develop Python APIs using " + skill],
                    ),
                    dict(locations=["Ahmedabad"]),
                )
            for i in range(n):
                url = f"https://example.com/jobs/{i}"
                db.add(
                    Job(
                        company_id=1,
                        title="Python Developer",
                        source_url=url,
                        url=url,
                        posting_url=url,
                        description="Develop Python APIs with testing and documentation",
                        location="Ahmedabad",
                        details=json.dumps(
                            dict(
                                minimum=2,
                                maximum=4,
                                required="Python and Django or FastAPI",
                                preferred="Postgres",
                            )
                        ),
                    )
                )
            db.commit()
        engine.dispose()
        times = []
        for mode in ["maximum", "quick"]:
            start = perf_counter()
            result = run(cfg, mode, duration=600)
            times.append(round(perf_counter() - start, 3))
            assert (
                result["status"] == "complete"
                and result["computed" if mode == "maximum" else "reused"] == 3 * n
            ), result
        print(
            dict(jobs=n, assessments=n * 3, cold=times[0], unchanged=times[1]),
            flush=True,
        )


if __name__ == "__main__":
    for n in (100, 1000, 5000):
        benchmark(n)
