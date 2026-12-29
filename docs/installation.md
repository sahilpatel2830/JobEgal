# JobEgal 0.7 · private installation and recovery

For the owner after review and approval. Start with the isolated fixture. No provider,
real CV or payment is needed. Never expose the dashboard, a file share or a preview
to other users. Anyone with access to the dashboard can read and change local data.
The FastAPI app only provides liveness. The matching API is a trusted Python interface.

## Ubuntu 22.04 and compatible Linux systems

Install Git and a trusted Python 3.12 distribution with pip, SQLite and venv support.
Ubuntu 22.04 ships an older system interpreter. Keep it intact. If Python 3.12 is
absent, one option is an approved Python.org 3.12 source release. Verify the tarball
against the publisher before extracting. In the extracted source directory run

```sh
sudo apt update
sudo apt install git build-essential pkg-config libssl-dev libsqlite3-dev zlib1g-dev libffi-dev libbz2-dev liblzma-dev libreadline-dev libncurses-dev uuid-dev
./configure --prefix="$HOME/.local/python312" --with-ensurepip=install
make -j2
make altinstall
export PATH="$HOME/.local/python312/bin:$PATH"
```

Keep that PATH in future shells if needed. Use encrypted private storage. After
merge, clone main with your existing GitHub authorization. From a private directory run

```sh
umask 077
git clone https://github.com/sahilpatel2830/JobEgal.git
cd JobEgal
python3.12 -c 'import sqlite3,sys,venv; print(sys.version,sqlite3.sqlite_version)'
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
mkdir -p private
cp -n .env.example .env
chmod 600 .env
cp -n examples/search.json private/search.json
export JOBEGAL_PROFILE="$PWD/private/search.json"
alembic upgrade head
alembic current
alembic check
python -m jobegal doctor
python -m jobegal scan maximum --fixture examples/offline.json
python -m jobegal scan quick --dry-run
```

Always use the repository root, the activated environment and the same JOBEGAL_DB
in each terminal. Defaults use jobegal.sqlite3 in the current directory. Choose a
private path in .env before initializing if desired. Doctor should show schema
0008, a ready dashboard, working dependencies and no network test. An absent
database needs migration. Missing credentials are normal. The example fixture uses a
temporary isolated database and two synthetic versions. The unverified opening should
appear in Review without an application link. Fixture IDs expire when the command exits.
Never import fixture material into your normal database.

## Interfaces

```sh
python -m uvicorn jobegal.api:app --host 127.0.0.1 --port 8000
# In a second activated terminal at the repository root
curl -fsS http://127.0.0.1:8000/health
python -m streamlit run jobegal/dashboard.py --server.address 127.0.0.1
```

Open http://127.0.0.1:8501. Either process can run independently. Discover previews
the snapshot before Start scan. Use History or Refresh progress to inspect a run.
For large datasets tabs load on selection. The CVs tab accepts PDF, DOCX, TXT and JSON.
After separate privacy approval, put a private file outside Git and inspect parsed
fields, durations and preferences before saving a correction. See [matching](matching.md).

```sh
python -m jobegal.matching import-cv private/backend.pdf --name backend
python -m jobegal.matching profiles
python -m jobegal scan quick --offline --cv 1 --jobs 20 --seconds 120
python -m jobegal scan deep --offline --city Ahmedabad --industry manufacturing
python -m jobegal scan maximum --profile private/search.json --offline
python -m jobegal scan status --run-id RUN_ID
python -m jobegal scan pause --run-id RUN_ID
python -m jobegal scan resume --run-id RUN_ID
python -m jobegal scan cancel --run-id RUN_ID
python -m jobegal report coverage
python -m jobegal report recommendations --profile private/search.json
python -m jobegal export verified --format csv > private/verified.csv
python -m jobegal export gaps --format json > private/gaps.json
```

Substitute actual version and parent run IDs. Use another terminal for controls
while a CLI scan is running. Repeat --cv, --city, --role, --strategy, --industry,
--exclude and --provider as needed. Flags replace corresponding profile lists.
--minimum, --api, --http, --seconds, --employers, --pages and --jobs override caps.
The CLI prints summaries and checkpoints. Reports and dashboard views project current
evidence. Choose employers, verified, recommendations, gaps, coverage or usage for
either report or export. Save stdout to a new private path, avoid shared directories
and symlinks, and use a text-only spreadsheet import. Reports omit notes and CV text.
No automatic cloud or Sheets export is installed.

## Permissions and the first controlled scan

Leave offline true until the [acceptance checklist](final-validation.md) authorizes
each source. Offline reads existing evidence. An empty database will remain empty.
The dashboard loads examples/search.json unless JOBEGAL_PROFILE is exported.
The CLI defaults to offline with empty provider selection. The example threshold
of 70 is editable. The role and location fields guide search. Use CV preferences
for job-specific eligibility. Existing employer filters keep unknown industries and
locations for review. A matching employer name or domain exclusion removes it from
downstream processing. Profiles contain public search scope only. Never put keys,
personal names or private CV text in them.

Store secrets in private environment variables or .env only. Settings uses
TINYFISH_API_KEY or FIRECRAWL_API_KEY, switches TINYSEARCH_ENABLED,
TINYFETCH_ENABLED and FIRECRAWL_ENABLED, and JSON FREE_GRANTS. See the
[grant contract](discovery.md). Require a dedicated non-billable account and
independently verify credit balances, per-operation ceilings, UTC windows, account
ID and expiry. Never copy a published free-tier estimate into a grant. Unsettled
requests retain reservations. Investigate provider receipts before retrying.
PAID_API_ENABLED must remain false and BUDGET_USD zero. Brave and Gemini have no
dispatch adapters.

For permitted URLs, set PERMITTED_SITES to an exact host list for providers.
VACANCY_PATHS controls direct requests, for example
`{"example.com":["/careers"]}` illustrates syntax only. Review robots and terms,
each host, path and ATS tenant separately. See [vacancy policies](vacancies.md).
Restricted Chromium renders inline content offline. Only install a compatible
browser after approval with `python -m playwright install chromium` if required.
Keep browser rendering and Workday disabled until independently reviewed.

After approval, create private/controlled.json from the example. Select one provider,
set offline false, limit to one permitted strategy, one employer, one API attempt and
zero direct requests. Change only the matching provider and stage caps from zero.
Review the effective plan and readiness before the first explicitly approved scan.

```sh
python -m jobegal doctor --profile private/controlled.json
python -m jobegal scan quick --profile private/controlled.json --dry-run
python -m jobegal scan quick --profile private/controlled.json
python -m jobegal report usage
```

## Recovery, shutdown and troubleshooting

Pause first, wait for the committed checkpoint, then use Ctrl+C to stop each
server. Dashboard workers run in the server process and finish at safe boundaries.
Never remove lock files to force a second scan. After a crash use doctor and
resume the parent. A busy database may have a worker or standalone writer. Inspect
History first. A terminal partial scan may need a new manual run after correcting
permissions or limits. Recompute after CV or scoring changes. If package checks
fail, confirm the interpreter and rerun installation inside the venv.

### Continue a request-limited run

Check History or scan status for blocked stages. Regular resume grants no requests.
For example, only if you authorize two additional API attempts for blocked discovery,
use the History extension control or run

```sh
python -m jobegal scan resume --run-id RUN_ID --extend discovery api 2
```

This increases the cumulative run cap and any explicit discovery cap. Provider
caps, free allowance checks and permission rules still apply. Use http for public
requests. The session clock restarts on resume. Completed downstream work stays
complete. Run Quick manually to process newly available evidence after continuation.

Without a run selection the dashboard and reports query the database. Select
a run for scoped recommendations, gaps and coverage. For example, run

```sh
python -m jobegal report recommendations --run-id RUN_ID
python -m jobegal export gaps --run-id RUN_ID --format csv
```

### Before upgrading an existing database

Stop all writers. With the new code and JOBEGAL_DB pointing to the original
database, back up **before** running Alembic. Revision 0007 is supported directly.
Copy the returned path without its JSON quotes. Prefer migrating a separate copy.

```sh
umask 077
mkdir -p private
python -m jobegal backup
JOBEGAL_DB=private/restored.sqlite python -m jobegal restore "BACKUP_PATH" --confirm
JOBEGAL_DB=private/restored.sqlite alembic upgrade head
JOBEGAL_DB=private/restored.sqlite alembic check
JOBEGAL_DB=private/restored.sqlite python -m jobegal doctor
```

Use a new destination and private directories without symlinks. On failure keep
the original and restore the snapshot again to another unused path. Snapshot
files are owner-only. Default retention keeps all snapshots. Optional
`python -m jobegal backup --keep 5` prunes older validated backups for that
revision. Migration, backup and workflow execution share the database lock.

Backups retain schema metadata in alembic_version. Restore verifies integrity and
foreign keys, refuses an existing target and requires confirmation. Inspect record
counts and history before switching JOBEGAL_DB. Only practice rollback on a disposable
copy with `alembic downgrade 0007` and `alembic upgrade head`. Downgrade discards
tracking and workflow stage metadata. Never downgrade a working database to base.
Store backups encrypted, restrict permissions and expire them separately. SQLite
journals, WAL, snapshots and backups can retain logically deleted private data.
There is no forensic deletion guarantee.
