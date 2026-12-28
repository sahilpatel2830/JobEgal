import argparse
import asyncio
import json
from pathlib import Path

from filelock import Timeout
from sqlalchemy.exc import SQLAlchemyError

from jobegal.config import Settings

from .evidence import Document
from .runner import run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode", choices=["quick", "deep", "maximum", "deduplicate", "resume"]
    )
    parser.add_argument("--job", "--vacancy", type=int)
    parser.add_argument("--company", "--employer", type=int)
    for name in ["location", "ats", "status", "run-id"]:
        parser.add_argument("--" + name)
    for name in ["due-only", "offline", "dry-run"]:
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--records", type=Path)
    parser.add_argument("--max-jobs", "--max-vacancies", type=int)
    parser.add_argument("--max-http-requests", dest="max_http", type=int)
    parser.add_argument("--max-api-calls", type=int)
    parser.add_argument("--max-duration", dest="duration", type=int)
    args = {
        k: v
        for k, v in vars(parser.parse_args()).items()
        if v is not None and v is not False
    }
    if args["mode"] == "resume" and args.keys() - {
        "mode",
        "run_id",
        "duration",
        "dry_run",
    }:
        parser.error("Resume retains original filters and budgets")
    try:
        if "records" in args:
            args["records"] = [
                Document.model_validate_json(line)
                for line in args["records"].read_text().splitlines()
                if line.strip()
            ]
            if not args["records"]:
                raise ValueError
        print(json.dumps(asyncio.run(run(Settings(), **args)), indent=2))
    except (ValueError, OSError, SQLAlchemyError, Timeout):
        parser.error(
            "Check migration, lock, limits, filters, run ID and evidence documents"
        )


if __name__ == "__main__":
    main()
