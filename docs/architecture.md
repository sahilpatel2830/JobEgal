# Architecture

JobEgal is a personal Python package with seven local entry points including manual discovery, intelligence, vacancy, verification and matching CLIs. FastAPI serves asynchronous GET /health for process liveness. Streamlit reads aggregate counts directly through SQLAlchemy. It needs no API connection. Both use Pydantic Settings. Application events use JSON with UTC time, logger, severity and event name. Server access logs retain their native format.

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
The manual CLI in jobegal/discovery uses the same settings and engine as the dashboard.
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

## Vacancy discovery

Main at `87d5928` includes Phase 3 correction `6f7ac5c`. The intelligence scorer
tiers primary, supporting and general technologies and recognizes corroborated domains.
The vacancy planner consumes that assessment when present. Unscored employers remain eligible.

Revision 0005 extends career_pages with tenant, ownership and check metadata. Jobs retain their
legacy locator and gain employer-scoped identity, posting and application URLs, external IDs,
normalized fields and JSON details. The identity uses platform and external ID, then requisition
or stable URL. A listing can retain its URL identity as detail evidence adds an ID.
A locator fragment disambiguates different IDs sharing a URL. The separate posting URL stays intact.

Each scan_history checkpoint owns a vacancy_scans summary. Public requests are reserved and
committed before dispatch in public_requests, independently of the existing api_usage ledger.
A vacancy_extractions row records each source attempt, digest, counters and limitations.
vacancy_observations preserves one extracted payload per job and attempt. The runner commits
observations with the queue cursor under the shared database lock. A cancelled or timed-out
step can replay from that cursor. The dashboard reads these tables without running discovery.
See [operation and limitations](vacancies.md).

## Verification and duplicate review

Main merge 5429b88 includes the Phase 4 HTTP and evidence fixes in 8c2dd97.
Phase 5 records extraction origin and original observation time to distinguish cache
replays from direct reads. It also checks tenant and requisition compatibility on legacy
identity collisions. Ambiguous pre-existing consolidated rows require manual review.

Revision 0006 adds job_verifications, duplicate_pairs and canonical_members.
Scan_history records the ordered selection and limits. Vacancy_scans supplies the resume
cursor and the foreign key for the existing direct-request ledger. Provider reservations
continue through api_usage. Each verification row stores previous and resulting state,
evidence timeline, scoring, last confirmed listing and next manual review date.
The scan and job combination is unique. Each ordered pair is unique. The membership
table maps each consolidated job to one original canonical job. It can be rebuilt
without deleting a vacancy. See [verification](verification.md).

## Candidate matching

Merge 311db1a contains Phase 5 hardening 2501dba. The Phase 6 reader selects canonical
IDs and passes batches of up to 100 to canonical_vacancies. It requests complete member
groups so reconciliation, conflicting statuses and link restrictions remain authoritative.
The projection additionally carries industry, responsibilities, qualifications, salary,
currency, seniority, department and employment fields. No new discovery is triggered.

Revision 0007 adds candidate_profiles, cv_versions, job_requirements and match_history.
Version rows store normalized profile JSON with skill references and an immutable preference
snapshot. A document digest detects duplicates. The prior job_matches table still holds the
score and rationale. Its cv_hash slot now stores a composite digest of version ID and
requirement fingerprint for new records, permitting historical scores to coexist. Indexed
match_history connects the match, requirement, version and scan with coverage and a scoring
configuration fingerprint. Original documents are never copied into the database.
Match checkpoints reuse scan_history and the database lock. Deletion removes all versions
and their associated matches and redacts affected checkpoints. Vacancy data remains intact.

See [the matching guide](matching.md) for the version 1 API, scoring and privacy boundaries.
