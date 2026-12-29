"""One offline-first command surface. Exports go to stdout only."""

import argparse
import json
import tempfile
from pathlib import Path

from sqlalchemy.orm import Session

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.matching.profiles import correct, read_local
from jobegal.models import Base
from jobegal.workflow.engine import control, execute, history, recover
from jobegal.workflow.maintenance import backup, doctor, restore
from jobegal.workflow.profile import Bundle, load
from jobegal.workflow.reports import KINDS, encode, report


def fixture(path, p, mode, dry=False):
    payload = json.loads(read_local(path))
    cvs = payload.pop("candidates", [])
    bundle = Bundle.model_validate(payload)
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Settings(
            _env_file=None,
            jobegal_db=Path(tmp) / "fixture.sqlite",
            paid_api_enabled=False,
            budget_usd=0,
        )
        cfg._sandbox = True
        engine = make_engine(cfg)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for i, c in enumerate(cvs):
                correct(db, f"Fixture {i}", c["fields"], c.get("preferences", {}))
            db.commit()
        result = execute(
            cfg, mode, p.model_copy(update={"offline": True}), bundle=bundle, dry=dry
        )
        if cvs and not dry:
            with Session(engine) as db:
                result["recommendations"] = report(db, "recommendations", p)
        engine.dispose()
        return result | {"synthetic": True}


def main():
    parser = argparse.ArgumentParser(prog="python -m jobegal")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan")
    scan.add_argument(
        "mode",
        choices=["quick", "deep", "maximum", "status", "pause", "cancel", "resume"],
    )
    scan.add_argument("--run-id")
    scan.add_argument("--extend", nargs=3, metavar=("STAGE", "RESOURCE", "ADDITIONAL"))
    scan.add_argument("--fixture")
    scan.add_argument("--dry-run", action="store_true")
    scan.add_argument("--offline", action="store_true", default=None)
    for flag in ("jobs", "api", "http", "seconds", "employers", "minimum", "pages"):
        scan.add_argument("--" + flag, type=int)
    for flag, dest in [
        ("city", "cities"),
        ("industry", "industries"),
        ("strategy", "strategies"),
        ("provider", "providers"),
        ("cv", "versions"),
        ("role", "roles"),
        ("exclude", "exclude"),
    ]:
        scan.add_argument(
            "--" + flag, action="append", dest=dest, type=int if flag == "cv" else str
        )
    for cmd in (
        scan,
        sub.add_parser("doctor"),
        sub.add_parser("report"),
        sub.add_parser("export"),
    ):
        cmd.add_argument("--profile")
        if cmd.prog.split()[-1] in ("report", "export"):
            cmd.add_argument("--run-id")
            cmd.add_argument("kind", choices=KINDS, nargs="?", default="coverage")
            cmd.add_argument("--format", choices=["json", "csv"])
    sub.add_parser("backup").add_argument("--keep", type=int, default=0)
    restore_cmd = sub.add_parser("restore")
    restore_cmd.add_argument("file")
    restore_cmd.add_argument("--confirm", action="store_true")
    args = vars(parser.parse_args())
    cmd = args.pop("command")
    try:
        cfg = Settings()
        if cmd == "backup":
            result = backup(cfg, args["keep"])
        elif cmd == "restore":
            result = restore(cfg, args["file"], args["confirm"])
        elif cmd == "doctor":
            result = doctor(cfg, load(args["profile"]))
        elif cmd == "scan":
            mode, key, path, dry, profile = (
                args.pop(k) for k in ("mode", "run_id", "fixture", "dry_run", "profile")
            )
            extension = args.pop("extend")
            if extension:
                if mode != "resume":
                    raise ValueError
                extension[2] = int(extension[2])
            if mode in ("quick", "deep", "maximum"):
                if key:
                    raise ValueError
                p = load(profile, **args)
                result = (
                    fixture(path, p, mode, dry)
                    if path
                    else execute(cfg, mode, p, dry=dry)
                )
            elif (
                not key
                or path
                or dry
                or profile
                or any(v is not None for v in args.values())
            ):
                raise ValueError
            elif mode == "resume":
                result = execute(cfg, key=key, extension=extension)
            else:
                with Session(make_engine(cfg)) as db:
                    recover(db, cfg)
                    result = (
                        history(db, key) if mode == "status" else control(db, key, mode)
                    )
        else:
            if args["run_id"] and args["profile"]:
                raise ValueError
            p = load(args["profile"])
            with Session(make_engine(cfg)) as db:
                print(
                    encode(
                        report(db, args["kind"], p, args["run_id"]),
                        args["format"] or (p.format if cmd == "export" else "json"),
                    )
                )
                return
        print(json.dumps(result, default=str))
    except Exception as exc:
        parser.error(
            f"{type(exc).__name__}: check configuration, selection, migration, lock and permissions"
        )


if __name__ == "__main__":
    main()
