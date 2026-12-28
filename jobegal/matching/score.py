import re

from .compensation import salary_check
from .experience import assess
from .requirements import seniority
from .skills import VECTORS, family, mentions, related


def words(s):
    return set(re.findall(r"[a-z0-9+#]{3,}", s.casefold())) - {
        "the",
        "for",
        "with",
        "and",
        "from",
        "you",
        "are",
        "our",
        "will",
        "have",
        "that",
        "this",
        "your",
    }


def match_group(group, evidence):
    names = set(group["options"])
    found = names & set(evidence)
    if "Vector database" in names:
        found |= VECTORS & set(evidence)
    if found:

        def strength(name):
            return any(e["confidence"] == "demonstrated" for e in evidence[name])

        skill = max(sorted(found), key=strength)
        label = (
            "exact"
            if skill in names
            and any(e["term"].casefold() == skill.casefold() for e in evidence[skill])
            else "equivalent"
        )
        return label, skill, 1 if strength(skill) else 0.75
    near = sorted({r for n in names for r in related(n, evidence)})
    if near:
        return "transferable", near[0], 0.25
    return ("missing" if evidence else "unknown"), None, (0 if evidence else None)


def same(text, choices):
    return any(v.casefold() == text.casefold() for v in choices)


def match(candidate, job, row, prefs):
    fields = candidate["fields"]
    evidence = candidate["evidence"]
    failures = []
    uncertain = ["Check mandatory unparsed requirement"] if job["unresolved"] else []
    gaps = []
    components = {}
    checks = []

    def part(key, value, reason, coverage=None):
        weight = prefs.weights[key]
        components[key] = dict(
            points=round(
                weight * (prefs.unknown_credit if value is None else value), 2
            ),
            weight=weight,
            coverage=float(value is not None) if coverage is None else coverage,
            reason=reason,
        )

    for kind in ("required", "preferred"):
        groups = [g for g in job["groups"] if g["kind"] == kind]
        values = []
        for g in groups:
            label, skill, credit = match_group(g, evidence)
            name = " or ".join(g["options"])
            checks.append(
                dict(
                    skill=name,
                    kind=kind,
                    match=label,
                    evidence_status={
                        "missing": "Not documented among recognized skills",
                        "unknown": "Insufficient CV evidence",
                        "transferable": "Related evidence only",
                    }.get(label, "Direct evidence"),
                    via=skill,
                    evidence=evidence.get(skill, []),
                )
            )
            if credit is not None:
                values.append(credit)
            if label in {"transferable", "missing", "unknown"}:
                gaps.append(dict(skill=name, kind=kind, reason=label, related=skill))
                if kind == "required":
                    uncertain.append("Required skill lacks direct evidence — " + name)
        part(
            kind,
            sum(values) / len(groups) if values else None,
            ", ".join(
                c["skill"] + " " + c["match"] for c in checks if c["kind"] == kind
            )
            or "No explicit skills found",
            len(values) / len(groups) if groups else 0,
        )
    years = candidate["years"]
    rules, exp, covered, reason = assess(
        candidate, job["experience_requirements"], prefs, failures, uncertain
    )
    part("experience", exp, reason, covered)
    titles = fields["titles"] + prefs.titles
    roles = set(prefs.roles) | {family(t) for t in titles}
    role = job["role"]
    score = None
    if titles or prefs.roles:
        if same(job["title"], titles):
            score = 1
        elif role and role in roles:
            score = 0.9
        elif (
            role == "nontechnical"
            or role
            and role != "software"
            and "nontechnical" in roles
        ):
            score = 0
            failures.append("Unrelated role family")
        elif role:
            score = 0.55 if "software" in roles or role == "software" else 0.2
    level = job["seniority"]
    if (
        level
        and score is not None
        and level.lower() in {"senior", "lead", "staff", "sr", "principal", "manager"}
        and (years is not None and years < 5)
        and not any(
            seniority(t) in {"senior", "lead", "staff", "principal", "sr", "manager"}
            for t in fields["titles"]
        )
    ):
        score *= 0.5
        uncertain.append("Review seniority mismatch")
    part(
        "role",
        score,
        f"Job family {role}, seniority {level}, profile families {sorted(filter(None, roles))}",
    )

    def work_terms(text):
        actions = {
            "build",
            "develop",
            "deploy",
            "integrate",
            "maintain",
            "monitor",
            "design",
            "optimize",
            "services",
            "apis",
            "backend",
            "frontend",
            "automation",
            "testing",
            "data",
            "pipelines",
            "models",
            "systems",
            "applications",
            "performance",
            "scale",
            "train",
            "inference",
            "retrieval",
            "security",
        }
        return (words(text) & actions) | {name.lower() for name, _ in mentions(text)}

    project = work_terms(" ".join(fields["projects"] + fields["employment"]))
    tasks = work_terms(job["responsibilities"] or job["description"] or "")
    shared = project & tasks
    part(
        "projects",
        len(shared) / max(3, min(len(project), len(tasks)))
        if project and tasks
        else None,
        "Shared work terms — " + ", ".join(sorted(shared)[:12]),
    )
    location = job["location"]
    arrangement = job["arrangement"]
    location_tests = []
    for key, value, wanted in [
        ("location", location, prefs.locations),
        ("arrangement", arrangement, prefs.arrangements),
    ]:
        if not wanted:
            continue
        if not value:
            uncertain.append("Unknown " + key)
            continue
        ok = any(w.casefold() in value.casefold() for w in wanted)
        if (
            key == "location"
            and arrangement
            and arrangement.lower() == "remote"
            and value.casefold() == "india"
        ):
            ok |= same("Remote India", wanted)
        location_tests.append(ok)
        if not ok:
            (
                failures if key == "location" and prefs.relocate is False else uncertain
            ).append("Mismatch — " + key)
    part(
        "location",
        sum(location_tests) / len(location_tests) if location_tests else None,
        f"{location}, {arrangement}",
        len(location_tests) / max(1, bool(prefs.locations) + bool(prefs.arrangements)),
    )
    for label, text in job["eligibility"]:
        if (
            any(
                re.search(r"\b(?:not authorized|ineligible|no work permit)\b", v, re.I)
                for v in fields[label]
            )
            and label == "eligibility"
            and re.search(r"work authori|work permit|eligible to work", text, re.I)
        ):
            failures.append("Mandatory work eligibility conflict")
        elif not any(
            words(text) - {"required", "must", "mandatory"} <= words(v)
            for v in fields[label]
        ):
            uncertain.append("Check mandatory " + label)
    if same(row["employer"], prefs.excluded_employers) or same(
        job["industry"] or "", prefs.excluded_industries
    ):
        failures.append("Excluded employer or industry")
    if (
        prefs.employment
        and job["employment"]
        and not same(job["employment"], prefs.employment)
    ):
        failures.append("Employment type mismatch")
    if prefs.experience and any(
        r["scope"] == "total"
        and r["kind"] == "required"
        and (
            (r["minimum"] is not None and r["minimum"] > prefs.experience[1])
            or (r["maximum"] is not None and r["maximum"] < prefs.experience[0])
        )
        for r in rules
    ):
        failures.append("Outside preferred experience range")
    pay = salary_check(job["salary"], prefs)
    if pay == "below":
        failures.append("Salary below requested minimum")
    elif pay == "incomparable":
        uncertain.append("Salary period, currency, basis or amount unconfirmed")
    tech = {
        n
        for g in job["groups"]
        if g["kind"] not in {"negated", "optional"}
        for n in g["options"]
    }

    def present(s):
        return any(n in tech for n, _ in mentions(s, True))

    for s in prefs.mandatory:
        if not present(s):
            uncertain.append("Mandatory technology not confirmed — " + s)
    preference = sum(present(s) for s in prefs.preferred) + int(
        same(job["industry"] or "", prefs.industries)
    )
    if fields["industries"] and same(job["industry"] or "", fields["industries"]):
        preference += 1
    total = round(sum(x["points"] for x in components.values()))
    coverage = round(sum(x["coverage"] * x["weight"] for x in components.values()))
    category = next(
        (
            label
            for threshold, label in zip(
                prefs.bands, ["Excellent", "Strong", "Good", "Partial"]
            )
            if total >= threshold
        ),
        "Low",
    )
    if coverage < 70:
        category = "Limited" if total >= 80 else category
        category += " · limited evidence"
    if total < prefs.minimum_score:
        failures.append("Below minimum score")
    mandatory_warnings = [
        x
        for x in uncertain
        if "mandatory" in x.lower() or x.startswith("Required skill")
    ]
    return dict(
        mandatory_warnings=mandatory_warnings,
        experience_evidence=rules,
        salary_comparison=pay,
        score=total,
        coverage=coverage,
        components=components,
        checks=checks,
        gaps=gaps,
        failures=failures,
        uncertain=uncertain,
        category=category,
        preference=preference,
        explanation=f"{category} compatibility with {coverage}% evidence coverage. "
        + "; ".join(failures + uncertain),
    )
