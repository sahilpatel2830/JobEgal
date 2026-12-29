"""Convert bounded Boolean skill expressions to ANDs of OR groups."""

import re

from .skills import mentions


def groups(text, structured, unresolved):
    names = []
    parts = re.split(r"(\(|\)|\band\b|\bor\b|,)", text, flags=re.I)
    stream = []
    disjunction = bool(re.search(r"\bor\b|one of", text, re.I)) and not re.search(
        r"\band\b", text, re.I
    )
    for part in parts:
        op = part.lower()
        if op in {"(", ")", "and", "or", ","}:
            if op == ",":
                op = "or" if disjunction else "and"
            if op in {"and", "or"} and (not stream or stream[-1] in ("and", "or", "(")):
                continue
            stream.append(op)
            continue
        terms = [k for k, _ in mentions(part, structured)]
        if (
            not terms
            and re.search(r"[A-Za-z]", part)
            and (structured or stream and stream[-1] in ("and", "or"))
        ):
            if not re.fullmatch(
                r"(?i)[\s:.-]*(?:(?:required|preferred|mandatory|either|skills|optional|and|experience|is|one of)\b[\s:.-]*)+",
                part,
            ):
                unresolved.append(part.strip())
        for term in terms:
            if stream and stream[-1] not in ("and", "or", "("):
                stream.append("and")
            names.append(term)
            stream.append([term])
    if not names:
        return []
    if not any(s in ["(", ")"] for s in stream):
        if (
            "or" in stream
            and "and" in stream
            and stream.index("or") < stream.index("and")
            and not re.search(r"\b(?:either|one of)\b", text, re.I)
        ) or stream[-1] in ("or", "and"):
            unresolved.append(text)
        # Natural requirement lists group adjacent alternatives.
        result = []
        for i, t in enumerate(stream):
            if isinstance(t, list):
                if i and stream[i - 1] == "or" and result:
                    result[-1].extend(t)
                else:
                    result.append(t)
        return result
    if len(stream) > 80:
        unresolved.append(text)
        return []
    pos = 0

    def atom():
        nonlocal pos
        item = stream[pos]
        pos += 1
        if isinstance(item, list):
            return [item]
        if item != "(":
            raise ValueError
        expr = parse("or")
        if stream[pos] != ")":
            raise ValueError
        pos += 1
        return expr

    def parse(op):
        nonlocal pos

        def operand():
            return atom() if op == "and" else parse("and")

        left = operand()
        while pos < len(stream) and stream[pos] == op:
            pos += 1
            right = operand()
            if len(left) * len(right) > 128:
                raise ValueError
            left = (
                left + right
                if op == "and"
                else [list(dict.fromkeys(a + b)) for a in left for b in right]
            )
        return left

    try:
        result = parse("or")
        if pos != len(stream):
            raise ValueError
        return result
    except (IndexError, ValueError):
        unresolved.append(text)
        return []
