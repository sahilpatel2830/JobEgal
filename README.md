# JobEgal

A personal workspace for finding software engineering and AI opportunities beyond job portals.
The unified workflow runs on demand in one local process with SQLite. Live discovery
accuracy and release readiness still require [owner validation](docs/final-validation.md).
Follow [Ubuntu installation, CLI and recovery](docs/installation.md) first.

```sh
python -m jobegal doctor
python -m jobegal scan quick --profile examples/search.json --dry-run
python -m jobegal scan maximum --fixture examples/offline.json
python -m streamlit run jobegal/dashboard.py --server.address 127.0.0.1
```

The fixture uses a temporary database. Real scans default to offline evidence and zero
requests. The [architecture](docs/architecture.md) describes orchestration, source
coverage, worker controls and benchmarks. Synthetic dashboard screenshots show the
[overview](docs/screenshots/overview.png), [controls](docs/screenshots/discover.png)
and [recommendations](docs/screenshots/recommendations.png).

## Match private CV versions

Phase 6 uses canonical vacancies from the same database. See [offline matching](docs/matching.md) for supported files, private storage, scoring, examples and deletion. No external AI account or model download is required. Use only synthetic profiles in the shared development environment.


## Review vacancies

Run migrations through head. Preview the selection with
`python -m jobegal.verification quick --dry-run`. The [verification guide](docs/verification.md)
covers manual scans, evidence imports, reversible consolidation and the canonical read interface.
Direct and provider request limits default to zero. Keep live testing deferred pending approval.

## Discover vacancies

After migrations, preview the queue with `python -m jobegal.vacancies quick --dry-run`.
See [vacancy discovery](docs/vacancies.md) for offline imports, permissions, limits and ATS support.
Live tests remain deferred pending approval.

## Assess employers already discovered

Phase 3 analyzes organizational evidence for research priority without inferring an active vacancy.
After migrations, preview the selection or run with existing local evidence.

```sh
python -m jobegal.intelligence quick --dry-run
python -m jobegal.intelligence quick --offline
```

Use the dashboard's **Employer intelligence** views to inspect reasons and sources.
See the [intelligence guide](docs/intelligence.md) and [deferred end-to-end checks](docs/final-validation.md).
Live validation is deferred until all seven phases are complete.

## Discover employers

After installation and migration, preview the query plan with no writes or requests.

```sh
python -m jobegal.discovery quick --dry-run
python -m jobegal.discovery deep --dry-run
python -m jobegal.discovery maximum --dry-run
```

Read the [discovery guide](docs/discovery.md) before enabling providers. With default settings
network operations are disabled and a run reports the skipped sources. You can process reviewed
public records locally with `python -m jobegal.discovery quick --offline --records data/public.jsonl`.

## Run locally

Use Python 3.12 and a POSIX shell from the repository root.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
alembic upgrade head
python -m uvicorn jobegal.api:app --host 127.0.0.1 --port 8000
```

In a second terminal from the same directory run

```sh
source .venv/bin/activate
curl -fsS http://127.0.0.1:8000/health
python -m streamlit run jobegal/dashboard.py
```

Open http://127.0.0.1:8501 in your browser. Expect three zero counts on a new database.
Stop each process with Ctrl+C. Either can run independently. Windows users can activate with
`.venv\Scripts\Activate.ps1` in PowerShell. For runtime only, use requirements.txt.
Playwright browser binaries are unnecessary for employer discovery.

## Configuration

No .env file is required. To customize settings copy .env.example to .env if absent.
Shell variables take precedence. JOBEGAL_DB points to a local SQLite file (default jobegal.sqlite3).
Use an existing writable parent directory and run migrations against the same path before startup.
Back up the file with services stopped before upgrades. Downgrading to base deletes the tables.

Keys are optional. PAID_API_ENABLED defaults to false and BUDGET_USD to zero.
The gateway blocks all paid requests even if these settings change. The CLI requires separate
operation switches and a current confirmed free allowance for provider requests.

## Verify

```sh
python -m pip check
alembic check
pytest -q
ruff check .
ruff format --check .
```

Tests use temporary SQLite databases. See [architecture](docs/architecture.md) and [roadmap](docs/roadmap.md).
