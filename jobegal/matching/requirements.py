"""Deterministic clause extraction. Preserve the original and field origin."""

import re

from jobegal.vacancies.normalize import experience

from .skills import family, mentions


def seniority(text):
    m = re.search(
        r"\b(senior|sr|lead|staff|principal|junior|jr|intern|entry|manager)\b",
        text,
        re.I,
    )
    return m[0].lower() if m else None


def clauses(text, section):
    # Keep alternatives together while separating clauses with different modalities.
    text = re.sub(
        r"(?i)\s+but\s+|,\s*(?=[\w+#.]+ (?:is )?(?:not required|optional|preferred|mandatory|a plus)\b)",
        ";",
        text,
    )
    for part in re.split(r"[;\n•]|(?<=[a-zA-Z])\.\s+", text):
        for s in re.split(
            r",\s*(?=(?:but |and )?(?:preferred|optional|required|must|nice to have)\b)",
            part,
            flags=re.I,
        ):
            if re.search(
                r"\b(?:not (?:required|necessary|mandatory)|no .{0,50}required|without|need not|not a requirement)\b",
                s,
                re.I,
            ):
                yield "negated", s
            elif re.search("preferred|nice.to.have|bonus|desirable|a plus", s, re.I):
                yield "preferred", s
            elif re.search(r"\boptional\b", s, re.I):
                yield "optional", s
            elif re.search(
                r"\b(?:required|requirements|must|mandatory|essential|minimum|proficient in|you need)\b",
                s,
                re.I,
            ):
                yield "required", s
            elif s.strip():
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
        education=[],
        certifications=[],
        experience_text=None,
    )
    if not result["salary"]:
        salary = re.search(
            r"(?i)\b(INR|USD|EUR|GBP)\s*([0-9][0-9,]*)\s*(?:-|–|to)\s*([0-9][0-9,]*)\b",
            row.get("description") or "",
        )
        if salary:
            result["currency"] = salary[1].upper()
            result["salary"] = dict(
                min=int(salary[2].replace(",", "")),
                max=int(salary[3].replace(",", "")),
                text=salary[0],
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
                numeric = original
                for i, n in enumerate(
                    "one two three four five six seven eight nine ten".split(), 1
                ):
                    numeric = re.sub(r"\b" + n + r"\b", str(i), numeric, flags=re.I)
                if kind not in {"preferred", "optional"} and re.search(
                    r"experience|minimum|years?\s+of", original, re.I
                ):
                    lo, hi = experience(numeric)
                    if lo is not None or hi is not None:
                        result["experience_text"] = original
                        if result["minimum"] is None:
                            result["minimum"] = lo
                        if result["maximum"] is None:
                            result["maximum"] = hi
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
            for phrase in re.split(r"\band\b", original, flags=re.I):
                names = list(
                    dict.fromkeys(
                        n
                        for n, _ in mentions(phrase, field in {"required", "preferred"})
                    )
                )
                options = (
                    [names]
                    if re.search(r"\bor\b|one of|either", phrase, re.I)
                    else [[n] for n in names]
                )
                for group in options:
                    key = (kind, tuple(sorted(group)))
                    if group and key not in seen:
                        result["groups"].append(
                            dict(kind=kind, options=group, text=original, field=field)
                        )
                        seen.add(key)
    return result
