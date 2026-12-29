# Offline CV matching

This personal tool runs in the same process environment as the database. Use synthetic
data on shared infrastructure. A browser upload sends bytes to the Streamlit host.
Only use real CVs on a private instance you control after approval. No employer or AI
service receives data. No model is downloaded. Use an encrypted private volume with
restricted permissions. SQLite content, labels, skills and evidence are sensitive and
are not encrypted by the application. Keep files under ignored private/ or outside Git.

### Privacy boundary

Run Streamlit from this repository with its loopback, CORS and XSRF defaults.
Keep Uvicorn on 127.0.0.1. There is no user authentication or tenant isolation.
Anyone reaching the dashboard can read or change candidate records. Do not expose it
through a public bind, preview or reverse proxy. The matching API is an in-process
Python interface for trusted callers with database access. The HTTP health endpoint
does not serve candidate data. Do not log exception objects, validation details or
SQL parameters. Treat local exports as sensitive even though the CSV writer quotes
cells and prefixes potential spreadsheet formulas.

The parser passes document bytes in memory through pipes without staging files.
The upload widget and editor are reset on dashboard deletion. Close other sessions,
discard any application-held objects and remove originals and downloads separately.
Logical deletion removes revision evidence and historical matches, redacts affected
checkpoints and leaves vacancy-only requirement caches and other profiles intact.
SQLite secure_delete is enabled on application connections. This does **not**
guarantee forensic erasure. SQLite files, WAL and journal files, browser memory,
snapshots, SSD blocks and backups can retain content. Encrypt the storage and
backups, restrict access and expire backup copies under a retention policy.
Restores can reintroduce deleted profiles.

## Manual commands

Use the existing environment and migration 0007. The commands below document future
operation. Substitute actual private filenames and numeric IDs.

```sh
python -m jobegal.matching import-cv private/backend.pdf --name backend --label primary --preferences examples/backend-ai.json
python -m jobegal.matching import-cv private/ai.docx --name ai
python -m jobegal.matching profiles
python -m jobegal.matching quick --cv 1 --cv 2 --dry-run
python -m jobegal.matching deep --cv 1 --cv 2 --role engineer --location Ahmedabad
python -m jobegal.matching maximum --offline --max-duration 300
python -m jobegal.matching recommendations --minimum-score 70
python -m jobegal.matching resume --run-id RUN_ID
python -m jobegal.matching archive 1
python -m jobegal.matching activate 1
```

Use version IDs with --cv and profile IDs with archive, activate and delete. Without
--cv the CLI uses the newest revision of each active profile. Explicit old versions
can be compared while their profile is active. A new document under the same name
adds a revision. Byte-identical files return their existing version. Change preferences
or correct fields through the dashboard to create a revision without changing the source.
The dashboard requires an explicit version selection. Delete a profile there or use
`python -m jobegal.matching delete PROFILE_ID` to remove all its revisions, assessments
and match rows. Deletion does not erase the user's original, downloads, backups or
residual storage blocks. Close the browser session to clear transient uploaded content.

Quick skips current matches and processes up to 100 changed vacancies by default.
Deep evaluates the full selection with explanations and skill gaps. Maximum uses the
same full offline algorithm across all eligible records by default. --employer and
--vacancy take numeric IDs. --status matches the canonical state. --role and --location
are substring filters. --max-vacancies bounds processing. --minimum-score counts qualifying
assessments without discarding other comparisons. Filter stored results with recommendations.
Use Ctrl+C or --max-duration to pause between records. Resume repeats an unfinished batch,
retaining committed work. Matching and review are always manual.

## Parsing and evidence

Accept UTF-8 TXT and JSON, text PDFs and DOCX main document text. The 5 MB input cap,
150,000-character text limit and line limits keep inputs bounded. PDF and DOCX processing
uses an isolated Python worker with a wall timeout, Linux memory and CPU limits, no
inherited secrets and suppressed diagnostics. The worker reads up to 40 PDF pages or
a bounded ZIP with up to 300 entries and 12 MB expanded size. It never unpacks files,
executes macros or follows relationships. This resource isolation is not a full OS
sandbox. Scanned PDFs require a text copy. Multi-column layouts, headers, tables,
embedded graphics and unusual headings may lose structure. Review every import.

Example synthetic candidate JSON:

```json
{
  "titles": ["Backend Engineer"],
  "years": 3,
  "relevant": {"backend": 2},
  "technology_years": {"Python": 2, "GenAI": 1},
  "industry_years": {"banking": 1},
  "skills": ["Postgres"],
  "projects": ["Built Python APIs with Django"],
  "employment": ["Backend Engineer 2022-01 to 2023-12"]
}
```

Other available fields include summary, education, certifications, industries,
leadership, location, arrangement and eligibility. See Candidate in profiles.py.
Recognized section headings and inline labels control text extraction. Explicit years
take precedence over the union of inclusive employment months. Use YYYY-MM or English
month and year ranges. Present is evaluated at import. Relevant years are computed
separately per recognized role on dated rows. Year-only or ambiguous periods remain
unknown. Evidence references use the saved field and zero-based line index. A project
or employment mention is stronger than a list entry but cannot prove proficiency.

Edit taxonomy.json to add category entries with canonical name and aliases separated
by |. RELATED and VECTORS in skills.py define partial transfers and vector database
examples. Review unsupported product names manually. Requirement parsing uses English
section and clause cues, alternatives, optional language and negation. Raw clauses and
source provenance remain visible. Complex mixed expressions and unrecognized mandatory
terms may need manual interpretation. Professional keywords and explicit qualifications
are used for matching. No demographic fields are requested.

Each duration is retained in `experience_requirements` with scope, bounds, source
clause, field and provenance. Read `experience_evidence` for the corresponding
candidate value, source and credit. Only explicit technology and industry durations
count for those scopes. Neither total years nor a technology mention establishes
tenure. Legacy minimum and maximum are summary fields. Matching evaluates the
individual rules and checks preferred ranges only against total experience.
Conflicting aliases, unsupported scopes and missing mandatory durations need review.

Adjacent OR choices form one group. For example, Python and either AWS or Azure
requires Python plus one cloud. Parentheses support nested alternatives through
bounded expansion into groups. Use explicit parentheses for ambiguous precedence.
Unknown mandatory clauses and contradictory skill cues are retained for review.
Optional uncertainties are separate. Check unfamiliar terminology, compound clauses,
ambiguous scope and extracted CV years manually before relying on a recommendation.

## Scoring and ranking

Preferences in profiles.py accept the optional [example](../examples/backend-ai.json).
Configure titles, role families, locations, arrangements, employment, industries,
excluded_industries, excluded_employers, minimum_salary, currency, relocate, experience,
mandatory and preferred technologies, minimum_score, weights and bands. Set minimum_salary in
base currency units with currency, salary_period (annual, monthly or hourly) and
salary_basis (CTC, gross or take-home). For example, 9 LPA CTC corresponds to
900000 INR annual CTC. Only a known ceiling on the same basis, currency and period
can fail a threshold. With annualize_salary enabled, monthly amounts are multiplied by twelve only for the same currency and compensation basis. The default keeps unequal periods incomparable. Hourly schedules, exchange rates and deductions are never inferred. Explicit upper experience limits and ambiguous alternatives can require review.
Ambiguous or absent pay goes to review when a threshold is configured.

| Component | Default | Interpretation |
| --- | ---: | --- |
| Required skills | 35 | Mean of evidence credits over mandatory groups |
| Preferred skills | 10 | Separate mean over desirable groups |
| Experience | 20 | Range check with role-specific evidence for scoped requirements |
| Role | 15 | Title, role family and seniority compatibility |
| Projects | 10 | Shared technical and work vocabulary divided by the smaller set size with a minimum divisor of three |
| Location | 10 | Mean of requested geography and work arrangement checks |

A demonstrated mention receives 1, a listed mention 0.75 and a related technology
0.25. A missing named skill with other CV evidence receives zero. Alternatives count
once. Unknown components receive zero coverage. The configurable
`unknown_credit` defaults to 0.35 for continuity and accepts 0 through 0.49.
Use zero for strict scoring. Missing from recognized skills and insufficient CV
evidence are distinct observations. Neither establishes that the candidate lacks
a required skill. Both hold mandatory matches for review. Coverage is the
weighted share of assessed evidence. The 90/80/70/50 thresholds are configurable.
These heuristics do not predict interviews. Uncertain mandatory evidence is visible
and holds a recommendation for review. Confirmed failures take precedence over scores.

Evaluate each CV independently, then prefer Actionable over Review over Excluded.
Within a category prefer no mandatory warnings, then score, coverage and preference
count. Each comparison includes eligibility and eligibility_reasons. Preserve all ties and display per-component
differences. The gap report uses the first tied version by ID, counts each vacancy
once per skill or alternative group and weights required gaps twice as heavily.

Sort actionable, review and excluded groups separately. Closed, expired, rejected,
conflicting and confirmed ineligible items cannot be actionable. Require active status,
a Phase 5 link, at least 70% coverage, at least 50 compatibility points and no unresolved
warnings. Only actionable rows expose a link. Phase 5 due dates are checked again at
read time. Overdue or malformed verification dates trigger review without closing
the vacancy or changing compatibility. Invalid or future observations earn no
freshness bonus. A legacy verified listing without dates earns no freshness points.
An expired form observation cannot authorize its former link. Ranking uses 72% compatibility, 10% coverage,
8% verification confidence, up to 5 freshness points decreasing over ten days, up to
3 preference points and up to 2 hiring-intelligence points. Hiring intelligence cannot
establish vacancy status. CSV and JSON exports omit profile identity, CV text and rationale.

## Integration API v1

Import from jobegal.matching.api. Session operations use caller-owned transactions.
Use the shared database lock for writes. run owns its lock and transaction.

| Interface | Purpose |
| --- | --- |
| text_of, parse_text, normalize, Candidate | Decode and structure local evidence |
| import_cv, correct, Preferences, selection, remove | Manage immutable revisions, preferences and deletion |
| extract_requirements, match | Evaluate one canonical row against one normalized version |
| run | Manual incremental matching and resume |
| recommend, gaps, export | Current ranked rows, comparisons, gap frequency and private exports |
| history | Stored assessment and score records per version |
| SemanticMatcher | Unbound consent-aware protocol for potential future local or approved providers |

No semantic adapter is bound. Any future remote integration requires explicit consent
and the existing quota and budget gates. Current results require all selected versions
to have matching fingerprints. Content, preferences, taxonomy, membership and verification
changes invalidate stale views. Bump the algorithm version in runner.py for scoring rule
changes. Prior results remain available through history until deletion.
The matching-v3 fingerprint requires a fresh manual scan after upgrading. Earlier
assessments used a summary object for experience_evidence. New results use a list
of independent checks. Review older imported profiles and correct scoped durations
since a rescan does not rewrite immutable CV data.

## Synthetic performance

Run `python -m benchmarks.matching` in the cloud development environment. One measured
run with temporary SQLite files, one synthetic employer, short similar postings and
three independently stored synthetic CVs produced these wall times.

| Vacancies | Assessments | First maximum pass | Unchanged quick pass |
| ---: | ---: | ---: | ---: |
| 100 | 300 | 0.485 s | 0.224 s |
| 1,000 | 3,000 | 3.920 s | 2.062 s |
| 5,000 | 15,000 | 19.138 s | 10.061 s |

Times include canonical projection, cache lookup, scoring when needed, persistence
and checkpoints. Fixture creation, parsing, ranking display and exports are excluded.
The unchanged pass rechecks canonical evidence and skips scoring. Larger documents
and many-member clusters can take longer. Matching batches hold 100 vacancies at a
time plus selection IDs and selected profiles. Sorting the dashboard materializes
the requested recommendations.
