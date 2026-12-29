"""Local health checks and exclusive, validated SQLite snapshots."""

import importlib.metadata
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobegal.db import make_engine
from jobegal.models import ScanHistory

from .engine import MODULE, mutex, recover
from .profile import configure
from .reports import readiness

HEAD = "0008"


def validate(db):
    if (
        db.execute("pragma integrity_check").fetchall() != [("ok",)]
        or db.execute("pragma foreign_key_check").fetchone()
    ):
        raise ValueError("Invalid database")
    versions = db.execute("select version_num from alembic_version").fetchall()
    if len(versions) != 1 or versions[0][0] not in {
        f"{n:04d}" for n in range(1, int(HEAD) + 1)
    }:
        raise ValueError("Unknown schema")
    rev = versions[0][0]
    tables = {
        r[0] for r in db.execute("select name from sqlite_master where type='table'")
    }
    required = {"companies", "jobs", "scan_history", "api_usage"}
    if rev >= "0007":
        required.update({"candidate_profiles", "cv_versions", "match_history"})
    if rev >= "0008":
        required.update({"workflow_stages", "personal_tracking"})
    if not required <= tables:
        raise ValueError("Incomplete schema")
    return rev


def snapshot(source, target):
    if (
        any(parent.is_symlink() for path in (source, target) for parent in path.parents)
        or source.is_symlink()
        or not source.is_file()
        or target.is_symlink()
        or any(
            target.with_name(target.name + suffix).exists()
            for suffix in ("-wal", "-shm", "-journal")
        )
    ):
        raise ValueError
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        with (
            closing(
                sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            revision = validate(src)
            src.backup(dst)
            if validate(dst) != revision:
                raise ValueError
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return str(target)


def backup(cfg, keep=0):
    if keep < 0:
        raise ValueError
    root = cfg.jobegal_db.parent / (cfg.jobegal_db.name + ".backups")
    if root.is_symlink():
        raise ValueError
    if (
        cfg.jobegal_db.is_symlink()
        or not cfg.jobegal_db.is_file()
        or any(p.is_symlink() for p in root.parents)
    ):
        raise ValueError
    root.mkdir(mode=0o700, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise ValueError("Private backup directory required")
    with mutex(cfg):
        with closing(
            sqlite3.connect(cfg.jobegal_db.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            rev = validate(db)
        name = datetime.now(UTC).strftime(f"jobegal-%Y%m%dT%H%M%S%f-{rev}.sqlite")
        path = snapshot(cfg.jobegal_db, root / name)
        if keep:
            for old in sorted(
                root.glob(
                    "jobegal-" + "[0-9]" * 8 + "T" + "[0-9]" * 12 + f"-{rev}.sqlite"
                ),
                reverse=True,
            )[keep:]:
                if old.name < name and old.is_file() and not old.is_symlink():
                    try:
                        with closing(
                            sqlite3.connect(
                                old.resolve().as_uri() + "?mode=ro", uri=True
                            )
                        ) as prior:
                            if validate(prior) != rev:
                                continue
                    except (ValueError, sqlite3.Error):
                        continue
                    old.unlink()
        return path


def restore(cfg, path, confirmed):
    if not confirmed or cfg.jobegal_db.exists():
        raise ValueError
    with mutex(cfg):
        return snapshot(Path(path), cfg.jobegal_db)


def doctor(cfg, p):
    configured = configure(cfg, p)
    path = cfg.jobegal_db
    folder = path.parent
    dependencies = (
        subprocess.run(
            [sys.executable, "-m", "pip", "--disable-pip-version-check", "check"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        ).returncode
        == 0
    )
    for line in (
        (Path(__file__).resolve().parents[2] / "requirements.txt")
        .read_text()
        .splitlines()
    ):
        name, sep, version = line.partition("==")
        if sep:
            try:
                dependencies &= importlib.metadata.version(name) == version
            except importlib.metadata.PackageNotFoundError:
                dependencies = False
    result = dict(
        version="0.7.0",
        python=sys.version.split()[0],
        python312=sys.version_info[:2] == (3, 12),
        dependencies=dependencies,
        configuration=True,
        directory=os.access(folder, os.W_OK),
        free_bytes=shutil.disk_usage(folder).free if folder.exists() else 0,
        database=path.is_file(),
        schema=None,
        dashboard=False,
        permissions=list(cfg.vacancy_paths),
        sites=cfg.permitted_sites,
        grants=list(cfg.free_grants),
        credentials={
            k: bool(getattr(cfg, k))
            for k in type(cfg).model_fields
            if k.endswith("_api_key")
        },
    )
    if not path.is_file():
        return result
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        try:
            result["schema"] = validate(db)
        except (ValueError, sqlite3.Error, TypeError):
            return result
    if result["schema"] == HEAD:
        engine = make_engine(cfg)
        with Session(engine) as db:
            recover(db, cfg)
            result["providers"] = list(readiness(db, configured))
            result["runs"] = list(
                db.scalars(
                    select(ScanHistory.status)
                    .filter_by(module=MODULE)
                    .order_by(ScanHistory.id.desc())
                    .limit(10)
                )
            )
            result["dashboard"] = (
                result["python312"]
                and dependencies
                and result["directory"]
                and result["free_bytes"] > 0
            )
        engine.dispose()
    return result
