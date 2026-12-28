import argparse
import asyncio
import json
from pathlib import Path

from filelock import Timeout
from sqlalchemy.exc import SQLAlchemyError

from jobegal.config import Settings

from .ats import HOSTS
from .plan import Record
from .runner import run


def main():
    p = argparse.ArgumentParser(
        description="Discover public listings without verifying applications"
    )
    p.add_argument("mode", choices=["quick", "deep", "maximum", "resume"])
    p.add_argument(
        "--company",
        "--employer",
        "--company-id",
        dest="companies",
        type=int,
        action="append",
    )
    p.add_argument("--industry")
    p.add_argument("--location", "--geography")
    p.add_argument(
        "--priority",
        choices=[
            "High priority",
            "Promising",
            "Monitor",
            "Low priority",
            "Insufficient evidence",
        ],
    )
    p.add_argument("--ats", choices=HOSTS)
    p.add_argument("--records", "--import", type=Path)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--run-id")
    p.add_argument("--max-companies", "--max-employers", type=int)
    p.add_argument("--max-career-pages", "--max-pages", dest="max_pages", type=int)
    p.add_argument("--max-jobs", type=int)
    p.add_argument("--max-api-calls", type=int)
    p.add_argument("--max-http-requests", dest="max_http", type=int)
    p.add_argument("--max-duration", type=int, dest="duration")
    a = vars(p.parse_args())
    if (a["mode"] == "resume") != bool(a["run_id"]):
        p.error("Use --run-id only with resume")
    args = {k: v for k, v in a.items() if v is not None and v is not False}
    if a["mode"] == "resume" and args.keys() - {"mode", "run_id", "duration"}:
        p.error("Resume retains the original limits and selection")
    try:
        if a["records"]:
            args["records"] = [
                Record.model_validate_json(line)
                for line in a["records"].read_text().splitlines()
                if line.strip()
            ]
            if not args["records"]:
                raise ValueError
        print(json.dumps(asyncio.run(run(Settings(), **args)), indent=2))
    except (OSError, ValueError, Timeout, SQLAlchemyError):
        p.error("Check migrations, records, run ID, filters, lock and limits")


if __name__ == "__main__":
    main()
