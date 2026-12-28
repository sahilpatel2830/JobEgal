# Architecture

JobEgal is a personal Python package with four local entry points including manual discovery and intelligence CLIs. FastAPI serves asynchronous GET /health for process liveness. Streamlit reads aggregate counts directly through SQLAlchemy. It needs no API connection. Both use Pydantic Settings. Application events use JSON with UTC time, logger, severity and event name. Server access logs retain their native format.

## Persistence

Alembic owns the schema. Revision 0001 installs seven tables with integer primary keys, creation timestamps and ORM-managed update timestamps in UTC. Every connection enables SQLite foreign keys.

| Table | Identity and purpose |
| --- | --- |
| companies | Unique domain, indexed name and location, optional industry |
| company_sources | Evidence unique by employer, channel and source URL |
| career_pages | Unique URL per employer with optional ATS name |
| jobs | Unique URL per employer, indexed location and optional career page belonging to that employer |
| job_matches | One score from 0 to 100 and rationale per job and CV hash |
| scan_history | Unique run key, checkpoint, completion time and module/status index |
| api_usage | Unique request key tied to a scan, operation, nonnegative integer micro-USD cost and provider/time index |

Companies, sources, pages and jobs carry source URL, indexed verification status (initially unverified) and optional verification time.
Matches inherit attribution from jobs. A domain key assumes one employer per canonical domain. Shared corporate domains require a later identity policy.

## Discovery

Revision 0002 adds JSON observation history to company_sources and reservation, reported credits,
outcome, cache and cooldown fields to api_usage. Revision 0003 adds directory_profiles for unresolved evidence and account attribution on api_usage. No new database service is required.
The manual CLI in jobegal/discovery uses the same settings and engine as the read-only dashboard.
The planner emits source-specific queries. The gateway handles HTTPX, free quota checks and cached
provider results. The runner commits evidence and cursor advancement together. A file lock prevents
two local runners sharing the same database from racing a reservation. Report projections group the
actual stored data. See the [discovery guide](discovery.md) for recovery, limits and source policy.

The original jobegal/modules protocols describe future boundaries. The eight employer strategies
share the planner and evidence processing implementation instead of requiring separate network clients.
Brave Search and Gemini remain protocols in contracts.py. Jobs, ATS adapters, CV matching and
applications remain outside this phase.

## Employer intelligence

Revision 0004 adds four tables. A company owns deduplicated hiring_signals and one current
company_intelligence assessment. Each signal has signal_sources observations linked to an
intelligence_scan_history row. That row shares a scan_history parent with api_usage.
Foreign keys and unique constraints prevent duplicate assessments, duplicate event fingerprints per
category and employer, or repeated observations for a single source and event in one scan.

The intelligence CLI reads existing companies, runs the shared discovery gateway under the same
SQLite file lock, and records a task cursor atomically with its observations and score. The gateway
commits conservative quota reservations before dispatch. Intelligence requests use an employer-specific
cache namespace because their stored responses contain only selected organizational excerpts and links.
The Streamlit projections reevaluate freshness without starting a scan or updating stored rows.
Career candidates reuse career_pages. No job rows are created. See [intelligence](intelligence.md).
