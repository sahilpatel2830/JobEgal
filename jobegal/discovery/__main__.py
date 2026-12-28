import argparse
import asyncio
import json
from pathlib import Path

from filelock import Timeout

from jobegal.config import Settings

from .runner import initial, run


def main():
    parser = argparse.ArgumentParser(description="On-demand public employer discovery")
    parser.add_argument("mode", choices=["quick", "deep", "maximum", "resume"])
    parser.add_argument("--run-id")
    parser.add_argument("--records", type=Path, help="Reviewed public JSONL evidence")
    parser.add_argument(
        "--query",
        action="append",
        default=[],
        help="Prioritize a public employer search term",
    )
    parser.add_argument("--site", action="append", default=[])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--max-companies", type=int)
    parser.add_argument("--max-api-calls", type=int)
    parser.add_argument(
        "--max-duration", type=int, default=120, help="seconds per invocation"
    )
    parser.add_argument("--dry-run", action="store_true")
    a = parser.parse_args()
    if (
        a.max_duration <= 0
        or (a.max_companies is not None and a.max_companies <= 0)
        or (a.max_api_calls or 0) < 0
    ):
        parser.error("Invalid limit")
    if (a.mode == "resume") != bool(a.run_id):
        parser.error("Only resume requires --run-id")
    if a.mode == "resume" and (
        a.records
        or a.query
        or a.site
        or a.offline
        or a.max_companies is not None
        or a.max_api_calls is not None
        or a.dry_run
    ):
        parser.error("Resume uses persisted plan and limits")
    if a.offline and (a.query or a.site):
        parser.error("Offline runs accept records only")
    try:
        records = (
            [
                json.loads(line)
                for line in a.records.read_text().splitlines()
                if line.strip()
            ]
            if a.records
            else []
        )
        args = dict(
            records=records,
            sites=a.site,
            queries=a.query,
            offline=a.offline,
            companies=a.max_companies or 50,
            calls=20 if a.max_api_calls is None else a.max_api_calls,
        )
        if a.dry_run:
            state = initial(a.mode, **args)
            print(
                json.dumps(
                    [
                        {k: v for k, v in task.items() if k != "row"}
                        for task in state["tasks"]
                    ],
                    indent=2,
                )
            )
            return
        print(
            json.dumps(
                asyncio.run(
                    run(
                        Settings(),
                        a.mode,
                        **args,
                        duration=a.max_duration,
                        run_id=a.run_id,
                    )
                ),
                indent=2,
            )
        )
    except Timeout:
        parser.error("Another scan is running")
    except (OSError, ValueError, AttributeError, TypeError):
        parser.error("Invalid settings, public records, site or run ID")


if __name__ == "__main__":
    main()
