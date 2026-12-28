import hashlib
import json
import re
from pathlib import Path
from typing import Protocol


def dump(x):
    return json.dumps(x, sort_keys=True, default=str, ensure_ascii=False)


def fingerprint(x):
    return hashlib.sha256(dump(x).encode()).hexdigest()


TAX = json.loads(Path(__file__).with_name("taxonomy.json").read_text())
ALIASES = {}
CATEGORY = {}
for group, rows in TAX.items():
    for row in rows:
        name, *aliases = row.split("|")
        CATEGORY[name] = group
        for alias in [name, *aliases]:
            ALIASES[alias.casefold()] = name
PATTERN = re.compile(
    r"(?<![\w+#])(?:"
    + "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True)))
    + r")(?![\w+#])",
    re.I,
)

RELATED = [
    {"Django", "Flask", "FastAPI"},
    {"Kubernetes", "Docker"},
    {"LangChain", "LangGraph"},
    {"AWS", "Azure", "GCP"},
    {"MySQL", "PostgreSQL", "SQLite"},
]
VECTORS = {"Pinecone", "Milvus", "pgvector", "Qdrant", "ChromaDB", "Weaviate"}


def mentions(text, structured=False):
    for m in PATTERN.finditer(text):
        name = ALIASES.get(m[0].casefold())
        if not name:
            continue
        if (
            name == "Go"
            and m[0].lower() == "go"
            and not (
                structured
                and m[0] == "Go"
                and re.match(r"(?:\s*[,;/]|\s*$|\s+(?:and|or)\b)", text[m.end() :])
                or re.search(
                    r"(?i)\bgo (developer|programming|language|engineer|services)|(?:using|in|with) Go\b",
                    text,
                )
            )
        ):
            continue
        if (
            name == "RAG"
            and m[0] == "rag"
            and not structured
            and not re.search("LLM|retriev|AI", text, re.I)
        ):
            continue
        yield name, m[0]


def related(name, have):
    return sorted(set().union(*(g for g in RELATED if name in g)) & set(have) - {name})


def family(text):
    for role, pattern in [
        (
            "nontechnical",
            r"\b(?:sales|recruiter|accountant|marketing|hr|pharmacist|mechanical|civil)\b",
        ),
        ("ai", r"\b(?:AI|ML|LLM|GenAI|NLP|RAG|machine learning|data scientist)\b"),
        ("backend", r"backend|back.end|python|django|fastapi|server.side"),
        ("frontend", r"frontend|front.end|react"),
        ("data", r"data engineer|analytics"),
        ("software", r"software|developer|programmer"),
    ]:
        if re.search(pattern, text, re.I):
            return role
    return None


class SemanticMatcher(Protocol):
    """Unbound extension point. No provider dispatch or model setup."""

    def similarity(self, left: str, right: str, *, consent: bool) -> float: ...
