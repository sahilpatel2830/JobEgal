import re

from .skills import ALIASES, family, mentions

NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve".split()
NUM = r"(?:\d{1,2}(?:\.\d+)?|" + "|".join(NUMBERS) + ")"
SPAN = re.compile(
    rf"\b(?:(up to|at most|maximum)\s+)?({NUM})(?:\s*(?:-|–|to)\s*({NUM}))?\+?\s*(?:years?|yrs?)\b",
    re.I,
)
INDUSTRY = re.compile(
    r"\b(banking|finance|fintech|insurance|pharma(?:ceuticals?)?|healthcare|manufacturing|retail|automotive|e-commerce|telecom|[a-z]+(?= (?:industry|sector|domain)))\b",
    re.I,
)


def value(s):
    return NUMBERS.index(s.lower()) if s.lower() in NUMBERS else float(s)


def constraints(text, field, kind, provenance):
    spans = list(SPAN.finditer(text))
    for index, m in enumerate(spans):
        end = spans[index + 1].start() if index + 1 < len(spans) else len(text)
        after = re.split(
            r"[,;]|\b(?:including|plus)\b", text[m.end() : end], maxsplit=1, flags=re.I
        )[0]
        before = text[: m.start()].split(",")[-1]
        target = after
        if not after.strip(" .") or re.fullmatch(
            r"\s*(?:of )?experience\s*", after, re.I
        ):
            target = re.split(r"\band\b", before, flags=re.I)[-1]
        keys = [("technology", name) for name, _ in mentions(target, True)]
        industry = INDUSTRY.search(target)
        role = family(target)
        if not keys:
            if industry:
                keys = [("industry", industry[0].casefold())]
            elif role:
                keys = [("role", role)]
            elif re.search(
                r"\b(?:of|in|with)\s+(?!(?:total|professional|work|experience|relevant|overall|the)\b)\w+",
                after,
                re.I,
            ) or re.match(r"\s*[A-Z]{2,}\b", after):
                keys = [("unknown", after.strip())]
            else:
                keys = [("total", "total")]
        lo, hi = value(m[2]), value(m[3]) if m[3] else None
        if m[1]:
            lo, hi = None, lo
        if re.search(r"\bor\b", target, re.I):
            keys = [("unknown", target.strip())]
        for scope, name in dict.fromkeys(keys):
            yield dict(
                explicit_maximum=bool(m[1]),
                scope=scope,
                name=name,
                minimum=lo,
                maximum=hi,
                text=text,
                field=field,
                provenance=provenance,
                kind="required" if kind == "context" else kind,
            )


def assess(candidate, rules, prefs, failures, uncertain):
    checks = []
    for rule in rules:
        scope, key = rule["scope"], rule["name"]
        lo, hi = rule["minimum"], rule["maximum"]
        if scope == "total":
            actual = candidate["years"]
            source = candidate["years_source"]
        elif scope == "role":
            actual = candidate["relevant"].get(key)
            source = candidate["relevant_sources"].get(key)
        else:
            estimates = candidate["fields"].get(scope + "_years", {})
            matches = {
                v
                for k, v in estimates.items()
                if k.casefold() == key.casefold()
                or scope == "technology"
                and ALIASES.get(k.casefold()) == key
            }
            actual = next(iter(matches)) if len(matches) == 1 else None
            source = scope + "_years" if matches else None
        credit = None
        required = rule["kind"] == "required"
        if actual is None:
            if required:
                uncertain.append(f"Missing mandatory {key} experience evidence")
        elif lo is not None and actual < lo:
            credit = 0
            if required:
                failures.append(
                    "Insufficient "
                    + {"total": "total", "role": "relevant"}.get(scope, key)
                    + " experience"
                )
        elif hi is not None and actual > hi and rule.get("explicit_maximum"):
            credit = 0
            if required:
                uncertain.append(f"Check mandatory upper bound for {key} experience")
        else:
            credit = 0.6 if hi is not None and actual > hi else 1
        checks.append(
            dict(**rule, actual=actual, candidate_source=source, credit=credit)
        )
    scored = [x for x in checks if x["kind"] == "required"]
    reason = "; ".join(
        f"{x['name']} {x['minimum']}–{x['maximum']} years, documented {x['actual']}"
        for x in checks
    )
    return (
        checks,
        sum(
            x["credit"] if x["credit"] is not None else prefs.unknown_credit
            for x in scored
        )
        / len(scored)
        if scored
        else None,
        sum(x["credit"] is not None for x in scored) / max(1, len(scored)),
        reason or "No experience requirement",
    )
