# Offline CV matching

This personal tool runs in the same process environment as the database. Use synthetic
data on shared infrastructure. A browser upload sends bytes to the Streamlit host.
Only use real CVs on a private instance you control after approval. No employer or AI
service receives data. No model is downloaded. Use an encrypted private volume with
restricted permissions. SQLite content, labels, skills and evidence are sensitive and
are not encrypted by the application. Keep files under ignored private/ or outside Git.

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

## Scoring and ranking

Preferences in profiles.py accept the optional [example](../examples/backend-ai.json).
Configure titles, role families, locations, arrangements, employment, industries,
excluded_industries, excluded_employers, minimum_salary, currency, relocate, experience,
mandatory and preferred technologies, minimum_score, weights and bands. Salary is
compared only with a numeric ceiling in the configured currency. Check units manually.
Missing compensation never implies a salary failure.

| Component | Default | Interpretation |
| --- | ---: | --- |
| Required skills | 35 | Mean of evidence credits over mandatory groups |
| Preferred skills | 10 | Separate mean over desirable groups |
| Experience | 20 | Range check with role-specific evidence for scoped requirements |
| Role | 15 | Title, role family and seniority compatibility |
| Projects | 10 | Shared technical and work vocabulary divided by the smaller set size |
| Location | 10 | Mean of requested geography and work arrangement checks |

A demonstrated mention receives 1, a listed mention 0.75 and a related technology
0.25. A missing named skill with other CV evidence receives zero. Alternatives count
once. Unknown components get 35% of their weight and zero coverage. Coverage is the
weighted share of assessed evidence. The 90/80/70/50 thresholds are configurable.
These heuristics do not predict interviews. Uncertain mandatory evidence is visible
and holds a recommendation for review. Confirmed failures take precedence over scores.

Choose each CV independently by absence of failures, absence of mandatory warnings,
score, coverage and preference count. Preserve all ties and display per-component
differences. The gap report uses the first tied version by ID, counts each vacancy
once per skill or alternative group and weights required gaps twice as heavily.

Sort actionable, review and excluded groups separately. Closed, expired, rejected,
conflicting and confirmed ineligible items cannot be actionable. Require active status,
a Phase 5 link, at least 70% coverage, at least 50 compatibility points and no unresolved
warnings. Only actionable rows expose a link. Ranking uses 72% compatibility, 10% coverage,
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

## Synthetic performance

Run `python -m benchmarks.matching` in the cloud development environment. One measured
run with temporary SQLite files, one synthetic employer, short similar postings and
three independently stored synthetic CVs produced these wall times.

| Vacancies | Assessments | First maximum pass | Unchanged quick pass |
| ---: | ---: | ---: | ---: |
| 100 | 300 | 0.430 s | 0.193 s |
| 1,000 | 3,000 | 3.758 s | 1.988 s |
| 5,000 | 15,000 | 18.443 s | 10.306 s |

Times include canonical projection, cache lookup, scoring when needed, persistence
and checkpoints. Fixture creation, parsing, ranking display and exports are excluded.
The unchanged pass rechecks canonical evidence and skips scoring. Larger documents
and many-member clusters can take longer. Matching batches hold 100 vacancies at a
time plus selection IDs and selected profiles. Sorting the dashboard materializes
the requested recommendations.
