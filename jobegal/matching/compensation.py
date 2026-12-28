"""Only explicit pay units may support a negative decision."""

import math
import re

PERIODS = {
    "annual": r"\b(?:annual(?:ly)?|year(?:ly)?|annum|lpa|pa|yr)\b",
    "monthly": r"\b(?:month(?:ly)?|mo|pm)\b",
    "hourly": r"\b(?:hour(?:ly)?|hr)\b",
}
BASES = {
    "ctc": r"\b(?:ctc|cost to company)\b",
    "gross": r"\bgross\b",
    "take-home": r"\b(?:take[ -]?home|in[ -]?hand|net pay|net salary)\b",
}
CUR = r"(?:INR|USD|GBP|EUR|₹|Rs\.?)"
NUMBER = r"\d[\d,]*(?:\.\d+)?"
AMOUNT = re.compile(
    rf"(?<![\w.])(?P<currency>{CUR})?\s*(?P<low>{NUMBER})(?:\s*(?:-|–|—|to)\s*(?:{CUR})?\s*(?P<high>{NUMBER}))?\s*(?P<unit>lpa|lakhs?|lacs?)?(?![\w])",
    re.I,
)


def unit(text, patterns):
    matches = [k for k, p in patterns.items() if re.search(p, text, re.I)]
    return matches[0] if len(matches) == 1 else None


def numeric(v):
    try:
        n = float(str(v).replace(",", ""))
        return n if math.isfinite(n) and n >= 0 else None
    except ValueError:
        return None


def salary(row):
    raw = row.get("salary")
    data = raw if isinstance(raw, dict) else {}
    if isinstance(data.get("value"), dict):
        data = {**data, **data["value"]}
    text = str(
        data.get("text")
        or (raw if isinstance(raw, str) else "")
        or (row.get("description") if not data else "")
        or ""
    )
    low = numeric(data.get("min", data.get("minValue", data.get("value"))))
    high = numeric(data.get("max", data.get("maxValue", data.get("value"))))
    if not data or low is None and high is None:
        found = [
            m
            for m in AMOUNT.finditer(text)
            if m["currency"]
            or m["unit"]
            or re.match(rf"\s*{CUR}\b", text[m.end() :], re.I)
        ]
        if len(found) != 1:
            return dict(text=text, ambiguous=True) if found or raw else None
        m = found[0]
        low = numeric(m["low"])
        high = numeric(m["high"]) if m["high"] else low
        if not m["high"] and re.search(
            r"(?:minimum|from|starting at|at least)\s*$", text[: m.start()], re.I
        ):
            high = None
        if not m["high"] and re.match(r"\s*\+", text[m.end() :]):
            high = None
        if m["unit"]:
            low = low * 100000 if low is not None else None
            high = high * 100000 if high is not None else None
        text = (
            re.split(r"[;\n]|\.\s+", text[: m.start()])[-1]
            + m[0]
            + re.split(r"[;\n]|\.\s+", text[m.end() :])[0]
        )
    # Free prose often mentions a year of experience or month of notice.
    # Bare units are safe in structured unitText but need a pay marker in prose.
    period_text = re.sub(
        r"(?<!/)(?<!per )(?<!an )(?<!a )\b(?:year|yr|month|mo|hour|hr|pa|pm)\b",
        "",
        re.sub(r"/\s+", "/", text),
        flags=re.I,
    )
    context = (
        " ".join(
            str(data.get(k) or "")
            for k in ("unitText", "period", "interval", "basis", "compensation_basis")
        )
        + " "
        + period_text
    )
    currencies = {
        str(c).upper() for c in (row.get("currency"), data.get("currency")) if c
    }
    currencies.update(
        "INR" if c.lower().startswith(("rs", "₹")) else c.upper()
        for c in re.findall(r"(?<!\w)" + CUR, context, re.I)
    )
    if re.search(r"\b(?:lpa|lakhs?|lacs?)\b", context, re.I):
        currencies.add("INR")
    return dict(
        min=low,
        max=high,
        currency=next(iter(currencies)) if len(currencies) == 1 else None,
        period=unit(context, PERIODS),
        basis=unit(context, BASES),
        text=text,
        ambiguous=low is not None and high is not None and low > high,
    )


def salary_check(pay, prefs):
    if prefs.minimum_salary is None:
        return "no threshold"
    expected = (
        str(prefs.currency or "").upper(),
        unit(prefs.salary_period or "", PERIODS),
        unit(prefs.salary_basis or "", BASES),
    )
    if (
        not pay
        or pay.get("ambiguous")
        or not all(expected)
        or pay.get("currency") != expected[0]
        or pay.get("basis") != expected[2]
        or pay.get("max") is None
    ):
        return "incomparable"
    ceiling, minimum = pay["max"], prefs.minimum_salary
    if pay.get("period") != expected[1]:
        if not prefs.annualize_salary or {pay.get("period"), expected[1]} != {
            "annual",
            "monthly",
        }:
            return "incomparable"
        ceiling *= 12 if pay["period"] == "monthly" else 1
        minimum *= 12 if expected[1] == "monthly" else 1
    return "below" if ceiling < minimum else "compatible"
