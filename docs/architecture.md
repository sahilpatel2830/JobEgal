# Architecture

JobEgal is a personal Python package with two local entry points. FastAPI serves asynchronous GET /health for process liveness. Streamlit reads aggregate counts directly through SQLAlchemy. It needs no API connection. Both use Pydantic Settings. Application events use JSON with UTC time, logger, severity and event name. Server access logs retain their native format.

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

## Planned boundaries

The fourteen modules in jobegal/modules are async Protocol definitions only. jobegal/contracts.py defines immutable values. The dashboard is the fifteenth module and is operational.

1. Company, non-IT, GCC, employee, technology and expansion discovery independently accept a search profile and emit attributed employer leads. No employer allowlist is required. Employee signals must use permitted public evidence without collecting private profiles.
2. Career discovery maps a lead to URLs. ATS adapters and HTML extraction return openings. Future HTTPX, BeautifulSoup and Playwright adapters must check access rules before retrieval.
3. Duplicate detection looks up existing jobs. Verification returns a status and evidence URL. CV matching returns a score and explanation. A business signal alone cannot establish a job.
4. A future on-demand runner will persist checkpoints after successful writes and resume by run key. Usage accounting must reserve an upper bound before dispatch and settle actual cost once per request key. No runner, provider or budget enforcement service exists today.
