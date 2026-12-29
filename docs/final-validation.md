# Cumulative end-to-end validation

Run only after all seven phases are complete and live testing is approved. Keep this list
updated with each phase. Checkboxes require observed results. No live items have been verified.

## Release gates in execution order

Record date, commit, configuration, sample size, discrepancies and redacted evidence
for each gate. Obtain separate owner approval for installation, each new live scope
and private CV use. No step authorizes spending. Skip uncertain costs. Stop on a
permission denial, unaccounted credit, unexpected external traffic, credential or
CV exposure, invalid identity, unsafe link, destructive migration or false merge.
Correct the cause and repeat the affected gates before expanding scope.

| Gate | Required observation before proceeding |
| --- | --- |
| 1 · Installation | Follow [installation](installation.md) in a clean Python 3.12 environment. All pins install and pip check passes. |
| 2 · Offline health | Doctor passes, loopback health returns 200, nine dashboard tabs load and isolated fixture leaves normal counts unchanged. |
| 3 · Migration | Restore a copy, compare all earlier table counts and keys, upgrade to 0008 and verify zero foreign key errors and no schema drift. Test rollback on a disposable copy. |
| 4 · Credentials | Enable only intended adapters. Inspect redacted readiness output and confirm no keys in logs or exports. |
| 5 · Connectivity | After approval check permitted DNS/TLS and only documented free unauthenticated endpoints. Defer any metered operation until gate 6. |
| 6 · Grant | Record dedicated account, confirmed balances, reset windows, per-operation ceiling and zero billing. Reconcile one permitted request with exactly one reservation. Stop on ambiguous outcomes. |
| 7 · Controlled discovery | Start with one strategy and one attempt. Review every employer and directory-only lead. Require explicit independent ownership evidence for every corroborated domain. |
| 8 · Career extraction | Inspect at least one IT and one non-IT board. Compare every extracted title, location, source and ID to the observed sample. Reconcile missing entries and pagination before marking complete. |
| 9 · ATS | For every enabled adapter inspect at least one authorized tenant and a negative tenant test. Require zero cross-employer links. Keep untested adapters out of validated coverage. |
| 10 · Verification | Inspect all sampled actionable links without submission. Require zero false active closures, generic pages, expired forms or blocked URLs classified as available. |
| 11 · Duplicates | Review all automatic clusters plus at least ten near matches or the entire smaller sample. Require zero false consolidations and demonstrate reversal with sources intact. |
| 12 · CV parsing | With consent compare every role, date, duration, skill and qualification against each original. Correct discrepancies locally before ranking. |
| 13 · Matching | Hand-review ten highest actionable and ten review or excluded rows, or all if fewer. Record agreement counts, every incorrect exclusion, CV winner and mandatory gap. Require zero actionable mandatory violations. |
| 14 · End to end | Run a bounded Quick scan. Reconcile every stage counter, current recommendation, usage entry and export. Pause, resume and check no repeated completed request. |
| 15 · Deep | Increase one limit at a time. Record newly observed domains and opportunities by sector, inaccessible sources and checked coverage. Recheck gates 7–13. |
| 16 · Maximum | Confirm all eight strategies have an explicit outcome, caps held, no expenditure and no unsupported completeness claims. Review newly added sources individually. |
| 17 · Privacy and recovery | Test crash recovery, profile deletion, spreadsheet escaping and restoring a validated copy. Verify zero exposed secrets, external CV transmissions, duplicate workers or background schedules. Review backup expiry. |

Document unresolved gaps and obtain independent sign-off before any operational
readiness claim. The detailed checklists below remain unexecuted live checks.

## Phase 1 — Environment
- [ ] Validate a clean Python 3.12 installation, database backup/restore, all migrations, API health and dashboard.
- [ ] Verify secret routing without printing credentials. Check the effective network policy and TLS trust.

## Phase 2 — Discovery
- [ ] Recheck current official provider contracts, pricing, available free credits, hard caps and UTC reset semantics.
- [ ] Confirm exact domain permissions and permitted public paths. Skip every operation with uncertain charges.
- [ ] With a bounded isolated ledger, verify TinySearch, TinyFetch, Firecrawl Map and Scrape authentication, response fields, redirects, partial errors and credits.
- [ ] Test known IT and non-IT examples and unknown employers in Ahmedabad and Gandhinagar. Record real query, source, evidence and independent identity review.
- [ ] Verify namesakes, directory-only leads, alias handling, cancellation, resume, caching and account-level spending controls.

## Phase 3 — Intelligence
- [ ] Sample employers across industries and all four target locations including employers with no openings.
- [ ] Compare public originals against captured dates, redirects, source tiers, employer identity, excerpts and technology attribution.
- [ ] Review each strategy for false positives and missed signals. Include negated announcements, old reposts, unrelated clients and incidental skills.
- [ ] Compare stored points with dashboard explanations, expiry transitions and duplicate reruns. Measure ranking quality separately from confirmed vacancies.
- [ ] Review data minimization, role-page exclusions, ATS tenant ownership and candidate career URLs before downstream use.
- [ ] Reconcile shared usage and balances after interruption, retries and replay. Verify no paid dispatch.

## Phase 4 live checks after all seven phases

- [ ] Reconfirm public terms, robots, permitted paths, DNS/TLS and proxy restrictions, privacy and zero billing before access. Skip uncertain costs. Test denials, cooldowns and size caps in controlled fixtures.
- [ ] Check Phase 3 candidate provenance, official navigation, footer, sitemaps, country and division portals and employer-linked ATS tenants for IT and non-IT companies.
- [ ] Compare permitted Greenhouse listings, details, departments and offices, Lever region and paging, Ashby listed visibility, SmartRecruiters counts and details against public boards.
- [ ] Reconfirm Workday CXS permission, tenant, facet IDs, offsets, total and detail links before opt-in. Review each additional host in the [matrix](vacancies.md) for actual generic coverage.
- [ ] Compare HTML, JSON-LD, embedded JSON, filters, PDF, cursor and load-more results with visible evidence. Validate optional Chromium isolation and unresolved scroll coverage.
- [ ] Check free-only TinySearch, TinyFetch, Map and Scrape contracts, per-URL failures, scope, usage and remaining grants before and after minimal permitted calls.
- [ ] Compare reported counts and unique IDs. Inspect source links, application destinations without submission, Indian geography, unknown fields, explicit closures and unverified statuses.
- [ ] Check dashboard evidence, API ledger, cache expiry, cancellation, resume, fairness, idempotence, database backup and retention. Confirm outages and partial sources never imply closure.

### Phase 4 hardening follow-up

- [ ] On authorized infrastructure check two approved hostnames sharing an IP. Verify separate certificate checks, expected SNI and Host, and failure on hostname mismatch. Direct pinned reads ignore environment proxies. Keep them disabled wherever a proxy is mandatory.
- [ ] Revoke a permitted path with a warm cache, then repeat with refreshed robots rules. Confirm denied pages produce no new observations. Check the 30-minute robots cache window against site requirements.
- [ ] Review closed then relisted histories. Confirm original closure payloads survive, the newest listing is unverified and no activity is inferred.
- [ ] Compare field provenance across listing, detail and sparse refreshes. Verify source URLs and extraction IDs against actual evidence.
- [ ] Reconcile partial results for failed next pages, unsupported ATS markup, cursor gaps and count shortfalls. Check employer and tenant boundaries for application links without submitting applications.

## Phase 5 after Phase 7 approval

- [ ] Back up the database. Validate 0006 against existing evidence, legacy tenant collisions, ownership and original observation times. Verify restore and rollback on a copy.
- [ ] Sample IT and non-IT employer sites, subsidiaries, regional domains and attributed ATS tenants. Inspect collisions, secondary sources and evidence of employer authorization.
- [ ] Compare permitted ATS membership and official detail pages with public application availability. Check HTTPS, SNI, proxy policy, paths, redirects, soft 404s, blocked logins, and form ownership without submitting anything.
- [ ] Check partial, filtered, cached, repeated and complete board scans against counts. Reconcile UTC publication, observed, closing, verification and review timestamps. Check closure, conflict, inferred absence and reopening sequences.
- [ ] Confirm provider permissions, current verified free grants and zero billing before each minimal test. Validate quota exhaustion, cooldowns, request counts, cancellation and resume. Simulate outages and 429s without inducing them.
- [ ] Review scoring reasons, due selection, separate requisitions, similar names, location sets, boilerplate, cross-source duplicates and bridge cases against hand-reviewed evidence. Check canonical precedence and dashboard confirm, reject and reset actions.
- [ ] Reconcile canonical IDs with original sources, observations and alternate links. Check uncertain jobs and missing values in version 1 output. Verify no scheduled tasks or CV processing.

### Phase 5 hardening follow-up after live approval

- [ ] Inspect clusters containing official active, expired, closed and reopened members. Check member evidence, field origins, uncertainty, missing bounds and withheld application links against each original.
- [ ] Compare indexed results to exhaustive matching on a small reviewed sample with partial identifiers, cross-source title changes and varied departments. Measure dense missing-ID blocks separately from the synthetic benchmark.
- [ ] Validate shared application URLs, generic redirects, tenant rejection, soft 404s, transient failures and independent listings. Replay observations in reverse chronological order and check freshness cutoffs without submitting forms.
- [ ] Verify scoped reruns and review decisions leave unrelated memberships unchanged. Check the version 1 interface against dashboard decisions and source history.

## Phase 6 after Phase 7 approval

- [ ] Validate private storage permissions and backups on the intended host. Test PDF and DOCX limits, image-only notices, TXT encoding, structured input, corrections and archive boundaries. Check that deployment isolates user sessions.
- [ ] Only after owner consent, manually compare private CV sections, date ranges, simultaneous employment, technical evidence and relevant years with the original. Check multi-column layouts and review ambiguous abbreviations.
- [ ] With network access disabled, compare hand-labelled requirements, alternatives, negative wording, salary units, role families and experience thresholds against extracted evidence. Test IT and non-IT employer jobs.
- [ ] Validate recommended versions, ties, missing fields, recurring gaps, ranking and disagreement between compatibility and eligibility with the owner. Calibrate weights only against reviewed examples.
- [ ] Verify Phase 5 status changes, cluster splits, expired roles and suppressed links propagate before display. Verify stale results disappear after edits and are recomputed on demand.
- [ ] Exercise cancellation, migration rollback on a backup, repeat scans, the synthetic benchmark and realistic text sizes. Inspect exported columns, spreadsheet escaping, logs, retention and profile deletion including private backups.
- [ ] Confirm no CV bytes leave the trusted instance, no external AI integration or model download occurs and no application, outreach or scheduled task runs.

### Phase 6 hardening follow-up after all seven phases and approval

- [ ] Check each total, role, industry and technology duration against both original documents, including overlapping ranges, contradictory statements, qualifications and unknown skills.
- [ ] Confirm LPA, monthly INR and hourly ranges with the owner. Check currency, period and CTC, gross or take-home basis before accepting a salary exclusion.
- [ ] Compare every selected version and tie. Check mandatory gaps, unknown-credit calibration and generic project overlap. Recompute pre-v2 matches and verify historical assessments remain separate.
- [ ] Advance past a Phase 5 due date. Check stale forms, independent listings, invalid clocks and suppressed URLs against the recommendation, dashboard and exports.
- [ ] Confirm loopback-only access, redacted invalid input errors, formula escaping, session cleanup and scoped deletion of multiple revisions. Review WAL, journal, downloads, backup expiry and restore procedures separately from logical deletion.

### Release hardening checks

Offline regression coverage includes cumulative reservations across retries and
resumes, blocked discovery continuation, late pause and cancellation, worker
startup failure, report deadlines, run membership, redaction, spreadsheet prefixes,
linked backup paths and recovery after a failed upgrade. See the [measured offline
timings](architecture.md#offline-measurements). These checks do not establish live readiness.

Before operational use, complete the following in an approved private environment.

- [ ] Restore a 0007 snapshot to a fresh path and verify 0008 counts, permissions,
      schema, available disk space and retention before switching databases.
- [ ] Exercise worker interruption and dashboard reruns. Confirm one writer,
      no automatic restart, and no extra request until an explicit extension.
- [ ] Compare History and exported run membership with database totals for
      excluded employers, multi-location jobs, remote roles and deleted CVs.
- [ ] Check loopback binding, sensitive export storage and suppressed links.
- [ ] Only after separate authorization, validate provider free grants, retry
      accounting, redirect permissions and outage behavior with controlled traffic.
      Stop on any ambiguous charge. Validate CV accuracy privately with consent.
