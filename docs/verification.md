# Phase 5 manual vacancy review

Use a migrated database containing real employer and vacancy evidence. All commands are
on demand. Default HTTP and provider budgets are zero. No CVs or form submissions are involved.

```sh
python -m jobegal.verification quick --dry-run
python -m jobegal.verification deep --company 1 --offline
python -m jobegal.verification maximum --records evidence.jsonl
python -m jobegal.verification deduplicate --max-jobs 100
python -m jobegal.verification resume --run-id RUN_ID
```

Quick evaluates stored evidence for due jobs, prioritizing unverified, high-intelligence
and recent openings. Specifying a job or importing records overrides routine due selection.
Deep includes public posting and application reads only when explicitly enabled.
Maximum adds optional provider hints for inconclusive posting HTML and pair comparison.
Deduplicate only compares stored records. Select --company, --job, --location, --ats,
--status or --due-only. A targeted deduplication also loads same-company peers up to
the cap. Comparisons are limited to selected jobs and scale quadratically within employers.
Use --max-jobs (100), --max-duration (120 seconds), --max-http-requests (0) and
--max-api-calls (0). A time limit or Ctrl+C preserves committed progress.
Resume uses the original selection, evidence and request caps with a new duration.
A failed source is recorded for later manual retry. Completion describes processing
of the selected records, independent of each verification outcome.

### Evidence

Use one JSON object per line with job_id, exact posting or application url, observed_at
(ISO timestamp with timezone), public HTML content, optional HTTP status and final_url.
Imports force offline processing. Use sanitized, trustworthy captures. Imports are operator
assertions and can affect status. They never advance the live verification timestamp.
Checkpoints retain supplied content, so keep private material and secrets out of files.
Use an isolated temporary database for test fixtures.

Direct HTML is read through the Phase 4 HTTPS gateway. Each redirect stays within the
permitted host and tenant. Cache replays, legacy rows without provenance, provider hints
and untimed Phase 4 imports cannot refresh a live check. The extraction path supplies
ATS membership and count evidence. Refresh boards via the vacancy CLI after live testing
is approved. There is no automatic recrawl. Search, TinyFetch and Firecrawl use existing
switches and verified free grants. Provider hints cannot establish availability.

### Lifecycle

Each decision preserves the previous state, reasons, timestamps and observed sources.
Phase 4 discovery status stays separate. Newly discovered jobs begin unverified.
Contradictory extraction can put previously verified jobs into pending verification.
At each manual review apply these guards in order.

| Evidence | Result |
| --- | --- |
| Missing ownership or explicit rejection | Unverified or rejected. Re-evaluate only with sufficient ownership |
| Simultaneous official closure and listing | Conflicting evidence |
| Explicit closure newer than listing | Explicitly closed |
| Past UTC closing date | Expired, or conflicting evidence for a subsequent official listing |
| Fresh listing after closure | Reopened candidate until a separate newer check |
| Missing from one complete count-matched board | Potentially stale |
| Missing on at least two distinct complete board dates | Inferred closed, separate from explicit closure |
| Network, access or rate failure | Temporarily inaccessible unless stronger closure evidence applies |
| Soft 404 or old listing | Potentially stale |
| Recent attributable posting or ATS membership | Verified listed |
| Recent job-specific page with an enabled public application form | Verified application available |

No state proves a submission would succeed. Missing fields stay unknown. Repeated reads
of the same evidence do not confirm reopening. A later authoritative observation may
resolve a conflict. Closed states have no routine due date. New board evidence makes them
eligible. For safety, absence inference requires a complete run and complete single
count-matched Greenhouse, SmartRecruiters or Ashby page for the same portal. Empty,
partial, cached, filtered Workday and uncounted boards cannot establish absence.

Configure VERIFICATION as JSON in Settings. Defaults allocate 25 ownership, 20 official
authority, 20 recent listing, 25 application and 10 freshness points. Supply all five
weights (ownership, authority, listing, application, fresh) totaling 100 to override.
Points describe evidence quality. Lifecycle guards take precedence. Defaults include
active_days 3, unknown_days 1, fresh_days 7, absences 2, retry_hours {"default":24}
with optional platform or web overrides and recorded Retry-After cooldowns.
secondary_hosts lists reviewed secondary domains. Secondary observations cannot confirm activity.

### Duplicate decisions

Employer IDs bound every comparison. Conflicting requisitions, scoped IDs, locations,
levels, employment or other known role fields prevent merging. Compare normalized
titles and attributes and Jaccard similarity after removing common boilerplate.
Default possible and probable thresholds are 0.52 and 0.80. Titles alone are insufficient.
Automatic confirmation requires official sources and compatible titles plus scoped ID,
compatible requisition or both specific URLs with high text agreement. Different ATS
tenants cannot merge automatically. Preserve location sets. Every pair in a group
must qualify, preventing chain merges. A conservative partition can leave competing
confirmed edges outside the selected cluster.

The dashboard shows original IDs, descriptions, source URLs and pair reasons.
Confirm or reject a candidate, or reset to algorithmic treatment. Rebuilding membership
preserves original records, observations and alternate links. Canonical selection prefers
ownership, source authority, requisition, application evidence, freshness, description
length, confidence and finally the lower ID.

### Read interface

`jobegal.verification.report.canonical_vacancies(session)` yields version 1 dictionaries
for all canonical and ungrouped jobs. Each includes employer and member IDs, titles,
description, skills, experience bounds, geography, arrangement, approved application URL,
status, confidence, timestamps, field provenance, source observations, pair decisions,
and missing-field names. Uncertain records are retained. Datetimes use naive UTC.
The interface performs no matching or candidate ranking.
