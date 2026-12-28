# JobEgal

A personal workspace for finding software engineering and AI opportunities beyond job portals.
Phase 1 provides a local database, health API and read-only dashboard. It contains no employer or vacancy data and runs no discovery.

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
Playwright browser binaries are unnecessary in Phase 1.

## Configuration

No .env file is required. To customize settings copy .env.example to .env if absent.
Shell variables take precedence. JOBEGAL_DB points to a local SQLite file (default jobegal.sqlite3).
Use an existing writable parent directory and run migrations against the same path before startup.
Back up the file with services stopped before upgrades. Downgrading to base deletes the tables.

Keep keys blank. PAID_API_ENABLED defaults to false and BUDGET_USD to zero.
Even changing these cannot trigger provider requests in Phase 1. No scheduler runs.

## Verify

```sh
python -m pip check
alembic check
pytest -q
ruff check .
ruff format --check .
```

Tests use temporary SQLite databases. See [architecture](docs/architecture.md) and [roadmap](docs/roadmap.md).
