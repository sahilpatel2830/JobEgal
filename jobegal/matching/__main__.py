import argparse
import json
from pathlib import Path

from filelock import FileLock, Timeout
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.models import Profile, Revision

from .profiles import Preferences, import_cv, read_local, remove
from .report import export, recommend
from .runner import run


def main():
    parser = argparse.ArgumentParser(description="Offline candidate matching")
    sub = parser.add_subparsers(dest="mode", required=True)
    add = sub.add_parser("import-cv")
    add.add_argument("path", type=Path)
    add.add_argument("--name", required=True)
    add.add_argument("--label", default="")
    add.add_argument("--preferences", type=Path)
    sub.add_parser("profiles")
    results = sub.add_parser("recommendations")
    results.add_argument("--cv", type=int, action="append")
    results.add_argument("--minimum-score", type=int, default=0)
    for action in ("archive", "activate", "delete"):
        sub.add_parser(action).add_argument("profile_id", type=int)
    for name in ["quick", "deep", "maximum", "resume"]:
        p = sub.add_parser(name)
        p.add_argument("--max-duration", dest="duration", type=float, default=120)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--offline", action="store_true")
        if name == "resume":
            p.add_argument("--run-id", required=True)
            continue
        p.add_argument("--cv", type=int, dest="versions", action="append")
        p.add_argument("--employer", "--company", dest="company", type=int)
        p.add_argument("--vacancy", "--job", dest="job", type=int)
        p.add_argument("--max-vacancies", dest="limit", type=int)
        p.add_argument("--minimum-score", type=int, default=0)
        for key in ["location", "role", "status"]:
            p.add_argument("--" + key)
    args = parser.parse_args()
    try:
        cfg = Settings()
        if hasattr(args, "offline"):
            opts = vars(args)
            opts.pop("offline")
            result = run(cfg, **opts)
        else:
            engine = make_engine(cfg)
            with (
                FileLock(str(cfg.jobegal_db.resolve()) + ".lock", timeout=0),
                Session(engine) as db,
                db.begin(),
            ):
                if args.mode == "recommendations":
                    result = json.loads(
                        export(recommend(db, args.cv, args.minimum_score), "json")
                    )
                elif args.mode == "profiles":
                    result = [
                        dict(
                            profile=p.id,
                            version=v.id,
                            number=v.number,
                            archived=p.archived,
                        )
                        for p, v in db.execute(select(Profile, Revision).join(Revision))
                    ]
                elif args.mode == "import-cv":
                    prefs = (
                        Preferences.model_validate_json(read_local(args.preferences))
                        if args.preferences
                        else None
                    )
                    v = import_cv(
                        db,
                        args.name,
                        args.path.name,
                        read_local(args.path),
                        prefs,
                        args.label,
                    )
                    result = dict(profile=v.profile_id, version=v.id)
                else:
                    p = db.get(Profile, args.profile_id)
                    if not p:
                        raise ValueError
                    if args.mode == "delete":
                        remove(db, p.id)
                    else:
                        p.archived = args.mode == "archive"
                    result = dict(action=args.mode)
            engine.dispose()
        print(json.dumps(result, indent=2))
    except (ValueError, Timeout, OSError, SQLAlchemyError, RecursionError):
        parser.error(
            "Check active CV IDs, migration, file format, size and limits. Scanned PDFs need a text copy."
        )


if __name__ == "__main__":
    main()
