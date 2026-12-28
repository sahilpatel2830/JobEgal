"""Deterministic clause extraction. Preserve the original and field origin."""

import re

from .compensation import salary
from .experience import constraints
from .expression import groups
from .skills import family, mentions


def seniority(text):
    m = re.search(
        r"\b(senior|sr|lead|staff|principal|junior|jr|intern|entry|manager)\b",
        text,
        re.I,
    )
    return m[0].lower() if m else None


def clauses(text, section):
    headings = {
        "required": "required",
        "requirements": "required",
        "mandatory": "required",
        "must have": "required",
        "preferred": "preferred",
        "nice to have": "preferred",
        "optional": "optional",
        "responsibilities": "context",
        "about us": "context",
        "benefits": "context",
        "qualifications": "required",
    }
    for part in re.split(r"[;\n•]|(?<=[a-zA-Z])\.\s+", text):
        line = part.strip(" -\t")
        key, _, rest = line.partition(":")
        heading = key.strip().casefold().replace(" skills", "").replace("-", " ")
        if heading in headings:
            section = headings[heading]
            line = rest.strip()
        line = re.sub(
            r"(?i)\b(required|preferred|mandatory|optional)\s+and\s+(?=[\w+#.]+ (?:is )?(?:required|preferred|mandatory|optional|not required)\b)",
            r"\1 while ",
            line,
        )
        for s in re.split(
            r"(?i),?\s+while\s+|\s+but\s+(?!not mandatory)|,\s*(?=(?:preferred|optional|required|must|nice to have)\b|[\w+#.]+ (?:is )?(?:not required|optional|preferred|mandatory|a plus)\b)",
            line,
        ):
            if not s.strip():
                continue
            if re.search(r"preferred but not mandatory", s, re.I):
                yield "preferred", s
            elif re.search(
                r"\b(?:not (?:required|necessary|mandatory)|no .{0,50}required|without|need not|not a requirement)\b",
                s,
                re.I,
            ):
                yield "negated", s
            elif re.search(r"preferred|nice.to.have|bonus|desirable|a plus", s, re.I):
                yield "preferred", s
            elif re.search(r"\boptional\b", s, re.I):
                yield "optional", s
            elif re.search(
                r"\b(?:required|requirements|must|mandatory|essential|minimum|proficient in|you need)\b",
                s,
                re.I,
            ):
                yield "required", s
            else:
                yield section, s


def extract_requirements(row):
    result = {
        k: row.get(k)
        for k in (
            "title",
            "minimum",
            "maximum",
            "seniority",
            "responsibilities",
            "location",
            "arrangement",
            "employment",
            "salary",
            "currency",
            "industry",
            "qualifications",
            "field_provenance",
            "description",
        )
    }
    result.update(
        role=family(row["title"]),
        groups=[],
        eligibility=[],
        unresolved=[],
        optional_uncertainties=[],
        education=[],
        certifications=[],
        experience_text=None,
    )
    result["salary"] = salary(row)
    result["experience_requirements"] = []
    provenance = row.get("field_provenance") or {}
    if row.get("minimum") is not None or row.get("maximum") is not None:
        result["experience_requirements"].append(
            dict(
                scope="total",
                name="total",
                minimum=row.get("minimum"),
                maximum=row.get("maximum"),
                kind="required",
                text=None,
                field="structured",
                provenance={k: provenance.get(k) for k in ("minimum", "maximum")},
            )
        )
    result["seniority"] = result["seniority"] or seniority(row["title"])
    seen = set()
    for field in (
        "required",
        "preferred",
        "qualifications",
        "description",
        "responsibilities",
    ):
        text = str(row.get(field) or "")
        for kind, original in clauses(
            text, field if field in {"required", "preferred"} else "context"
        ):
            if (
                kind == "required"
                and not list(mentions(original, True))
                and not re.search(
                    r"years?|yrs?|degree|bachelor|master|certifi|license|eligible|work permit|clearance",
                    original,
                    re.I,
                )
            ):
                result["unresolved"].append(original)
            if kind != "negated":
                for rule in constraints(original, field, kind, provenance.get(field)):
                    result["experience_requirements"].append(rule)
                    if rule["kind"] == "required" and result["experience_text"] is None:
                        result["experience_text"] = original
                        if result["minimum"] is None:
                            result["minimum"], result["maximum"] = (
                                rule["minimum"],
                                rule["maximum"],
                            )
                for label, pattern in [
                    ("education", "degree|bachelor|master|phd|b.tech"),
                    ("certifications", "certifi"),
                ]:
                    if re.search(pattern, original, re.I):
                        result[label].append(original)
                        if kind == "required":
                            result["eligibility"].append([label, original])
                if kind == "required" and re.search(
                    r"work authori|work permit|license|clearance|eligible to work|willing to|available to",
                    original,
                    re.I,
                ):
                    result["eligibility"].append(["eligibility", original])
            structured = kind in {"required", "preferred", "optional"} or field in {
                "required",
                "preferred",
            }
            issues = []
            for group in groups(original, structured, issues):
                group = list(dict.fromkeys(group))
                key = (kind, tuple(sorted(group)))
                if key not in seen:
                    result["groups"].append(
                        dict(kind=kind, options=group, text=original, field=field)
                    )
                    seen.add(key)
            if (
                issues
                and kind in {"required", "preferred", "optional"}
                and not (
                    list(constraints(original, field, kind, None))
                    and not list(mentions(original, True))
                )
            ):
                result[
                    "unresolved" if kind == "required" else "optional_uncertainties"
                ].extend(issues)
    rules = result["experience_requirements"]
    if rules and rules[0]["field"] == "structured":
        # Phase 4 also projects the first textual duration into minimum/maximum.
        # A repeated bound cannot prove an independent total-years requirement.
        if any(
            (r["minimum"], r["maximum"]) == (rules[0]["minimum"], rules[0]["maximum"])
            for r in rules[1:]
        ):
            rules.pop(0)
    for g in result["groups"]:
        if g["kind"] == "required" and any(
            other["kind"] in {"negated", "preferred", "optional"}
            and set(g["options"]) & set(other["options"])
            for other in result["groups"]
        ):
            result["unresolved"].append("Contradictory requirement — " + g["text"])
    result["unresolved"] = list(dict.fromkeys(result["unresolved"]))
    return result
