# Architecture

JobEgal is a personal Python package with a unified entry point and standalone commands including manual discovery, intelligence, vacancy, verification and matching CLIs. FastAPI serves asynchronous GET /health for process liveness. Streamlit reads aggregate counts directly through SQLAlchemy. It needs no API connection. Both use Pydantic Settings. Application events use JSON with UTC time, logger, severity and event name. Server access logs retain their native format.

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

## Phase 7 workflow

Merge 5a4b101 includes hardening 615e6df. Revision 0008 reuses scan_history for
the parent and each independently resumable runner. workflow_stages has unique
parent and stage pairs, a reserved child key, an optional child foreign key,
timestamps, status and a compact result. The reserved key lets recovery locate a
child even after a crash between its first commit and the parent's next write.
personal_tracking uses one row per original job ID. A cluster split or change of
representative preserves each original's private state and notes. Settings remain
in private files and environment variables. Only public scan parameters and version
IDs enter the run snapshot. Deleting a selected profile redacts its parent and
matching checkpoint. Reports are current projections, never cached application links.

### Execution and evidence

1. Discovery interleaves enabled query templates and stores domains, attributed
   sources and unresolved leads. See the [source matrix](discovery.md) and Settings
   registry. Directories are discovery channels subject to permission. The registry
   uses local evidence dates and channel-level observations for generic sources.
2. Intelligence reads employer IDs and writes attributed organizational signals
   and assessments. Unprocessed and least recently assessed employers come first.
3. Vacancy discovery prioritizes unvisited employers and then research scores.
   Employer-owned navigation, supported ATS adapters and bounded extraction share
   one queue. Page completion, failures and unknown coverage stay distinct.
4. Verification reads observations, authority and application evidence. Offline
   imports alone cannot establish freshness. Deduplication uses a separate indexed
   pass over eligible jobs. Standalone Maximum retains its combined behavior.
5. Matching batches canonical records against a fixed set of active CV versions.
   Ranking reads fresh Phase 5 reconciliation and current matching fingerprints.
   A stale, closed, contradictory or ineligible recommendation has no application
   link. Vacancy reports show employer sites. Only actionable recommendations
   provide application links. Summaries distinguish database totals from stage work.
6. The report stage writes aggregate counts. CSV and JSON exports regenerate the
   selected read projection on demand. Private notes, documents, API payloads and
   candidate names are excluded. Treat all exports as private.

Quick uses shorter IT, directory and search plans, recent sources, due checks,
existing evidence and unchanged-match reuse. Deep adds broader employer and
career research. Maximum includes employee organizational evidence and all
enabled strategies, subject to caps. No mode proves exhaustive coverage. Excluded
employers remain stored. Exclusions match employer names and domains. Known
industries are filtered while unknown industries remain candidates. Headquarters
cannot disqualify a branch or remote job. Posting fields determine city, country,
remote eligibility and role token matches. CV preferences still apply independently.

Run recommendations and gaps require explicit canonical IDs from completed matching,
including assessed cache hits, and the run's frozen CV selection. Current evidence,
scope and redaction are checked again. First discovery dates distinguish existing
records. Older checkpoints without membership return no scoped recommendations.
Database views remain available separately.

### Safety and recovery

The dashboard starts one non-daemon thread without a shell. A process-wide SQLite
file lock shared with the standalone runners serializes writers. Each worker
uses its own sessions and a context-local lock, reserved key, filters and policy.
The dashboard reads committed progress outside the writer lock. Pause and cancel
requests update the parent. The worker polls at safe task or batch boundaries.
Requests in flight and atomic database steps can finish before the worker stops.
The only duration_policy is "session". Each invocation restarts elapsed time
and each resumed stage receives its own time window within that session.
Ranking and aggregate reporting poll for deadline and control changes. Stage limits live under limits by stage
name with api, http and seconds keys. Concurrency is deliberately restricted to one.

Provider requests reserve account credits under the lock before dispatch.
The coordinator computes remaining parent API and public HTTP budgets from
persistent ledgers. Each attempt including retries checks both cumulative limits before reservation.
The smaller remaining stage or parent allowance applies, floored at zero. Per-provider
caps apply to Tinyfish jointly across search and fetch and to Firecrawl across map
and scrape. Ambiguous outcomes retain reservations and suspend further provider
dispatch for this workflow. Authentication failures also suspend dispatch.
Free allowance verification stays in the existing gateway. Provider caches last
24 hours and direct reads 30 minutes under their normal permission rules.
Setting cache false disables reuse. No scheduler, background retry, paid fallback,
AI adapter, public dashboard authentication or Sheets connector is installed.

A hard failure stops dependent stages. Correct the cause and resume the parent.
A provider or extraction failure can leave a partial stage and allow downstream
processing of stored evidence. Completed and terminal partial stages are skipped
on recovery. Count-limited coverage requires a new scan. A blocked request
retains its cursor and makes a partial parent resumable only with an explicit
budget extension for that stage and resource. Other finished stages stay intact.
A plain resume never adds capacity. Fixture recovery cannot enter the real database.
An interrupted, paused or failed run can resume. Cancelled and redacted runs are
terminal. After process exit the OS releases the lock and doctor or History
reclassifies stale active runs. A restart never auto-launches work. The original
module CLIs continue to operate independently and cannot resume workflow children.

### Offline measurements

Run `python -m benchmarks.workflow` on Python 3.12. One cloud run produced
these elapsed seconds with temporary SQLite, 20 synthetic postings per employer,
three synthetic CVs, distinct requisitions and no network. The initial pass
includes all stages. Seed, JSON projection and final recovery are timed separately.

| Jobs | Seed | Maximum | Coordination | Verification | Dedup | Matching | Ranking | Aggregate report | Quick unchanged | JSON report | Recovery |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0.134 | 1.245 | 0.045 | 0.4105 | 0.0456 | 0.3669 | 0.2169 | 0.0045 | 0.728 | 0.204 | 0.0109 |
| 1,000 | 0.167 | 10.17 | 0.049 | 3.5784 | 0.1387 | 3.7379 | 2.442 | 0.0047 | 5.215 | 2.329 | 0.0119 |
| 5,000 | 0.47 | 57.943 | 0.045 | 19.9968 | 0.8085 | 21.409 | 14.9696 | 0.0048 | 30.655 | 14.934 | 0.0125 |

Coordination is elapsed time outside timed stage dispatch, including parent and
stage bookkeeping. JSON includes rebuilding recommendations from the database.
Recovery simulates interruption after the final stage commit and measures reopening
without replay. Mid-run interruption and continuation are separately tested.
Quick verified cache reuse of 300, 3,000 and 15,000 assessments. Large report
views can still take seconds because canonical evidence is reevaluated. These
numbers give no estimate of live discovery time or accuracy.
