"""Employer eligibility and vacancy relevance are different decisions."""

import json
import re

from sqlalchemy import select

from jobegal.models import Company, ScanHistory, Stage

from .context import checkpoint
from .profile import Profile


def words(text):
    return set(re.findall(r"[\w+#]+", (text or "").casefold()))


def eligible(db, p):
    # A registered office cannot rule out a remote job or a branch elsewhere.
    deny = {x.casefold() for x in p.exclude}
    ids = []
    for c in db.scalars(select(Company)):
        checkpoint()
        if deny.intersection({c.name.casefold(), c.domain.casefold()}):
            continue
        if (
            p.industries
            and c.industry
            and c.industry.casefold() != "unknown"
            and not any(words(i) <= words(c.industry) for i in p.industries)
        ):
            continue
        ids.append(c.id)
    return ids


def relevant(row, p):
    if p.roles and not any(words(role) <= words(row["title"]) for role in p.roles):
        return False
    location = words(row.get("location"))
    remote = "remote" in (location | words(row.get("arrangement")))
    if remote and not p.remote:
        return False
    if not p.cities and not p.countries:
        return True
    if any(words(city) <= location for city in p.cities):
        return True
    country = any(words(c) <= location for c in p.countries)
    if remote:
        return (
            country
            or not p.countries
            or bool(location & {"global", "worldwide", "anywhere"})
        )
    return not p.cities and country


def run_scope(db, key):
    parent = db.scalar(select(ScanHistory).filter_by(module="workflow", run_key=key))
    if not parent or parent.status == "redacted":
        raise ValueError("Run unavailable")
    p = Profile.model_validate(json.loads(parent.checkpoint)["profile"])
    scan = db.scalar(
        select(ScanHistory)
        .join(Stage, Stage.child_key == ScanHistory.run_key)
        .where(Stage.parent_id == parent.id, Stage.name == "matching")
    )
    if not scan or scan.status != "complete" or not p.versions:
        return p, set()
    data = json.loads(scan.checkpoint)
    # Never broaden old runs that predate explicit membership.
    return p, set(data.get("included", []))
