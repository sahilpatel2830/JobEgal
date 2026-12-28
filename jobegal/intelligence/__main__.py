import argparse
import asyncio
import json
from pathlib import Path

from filelock import Timeout
from sqlalchemy.exc import SQLAlchemyError

from jobegal.config import Settings

from .classify import Document
from .runner import QUERIES, run


def main():
    p = argparse.ArgumentParser(
        description="Research employers without inferring vacancies"
    )
    p.add_argument("mode", choices=[*QUERIES, "resume"])
    p.add_argument(
        "--company",
        "--company-id",
        action="append",
        type=int,
        help="Existing company ID, repeatable",
    )
    p.add_argument("--industry")
    p.add_argument("--location", "--geography")
    p.add_argument("--max-companies", type=int)
    p.add_argument("--max-api-calls", type=int)
    p.add_argument(
        "--max-duration", type=int, default=120, help="Seconds per invocation"
    )
    p.add_argument("--offline", action="store_true")
    p.add_argument(
        "--records",
        "--import",
        type=Path,
        help="Reviewed public JSONL. Implies offline.",
    )
    p.add_argument("--run-id")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if (a.mode == "resume") != bool(a.run_id):
        p.error("Use --run-id only with resume")
    if a.mode == "resume" and (
        a.company
        or a.industry
        or a.location
        or a.offline
        or a.records
        or a.dry_run
        or a.max_companies is not None
        or a.max_api_calls is not None
    ):
        p.error("Resume uses the stored selection and limits")
    try:
        docs = []
        if a.records:
            docs = [
                Document.model_validate_json(line)
                for line in a.records.read_text(encoding="utf8").splitlines()
                if line.strip()
            ]
            if not docs:
                p.error("No public evidence supplied")
        result = asyncio.run(
            run(
                Settings(),
                a.mode,
                companies=a.company,
                industry=a.industry,
                location=a.location,
                documents=docs,
                limit=25 if a.max_companies is None else a.max_companies,
                calls=20 if a.max_api_calls is None else a.max_api_calls,
                duration=a.max_duration,
                offline=a.offline,
                dry_run=a.dry_run,
                run_id=a.run_id,
            )
        )
    except (ValueError, OSError, Timeout, SQLAlchemyError):
        p.error(
            "Check scan lock, migration, selection, limits, run ID and evidence format"
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
