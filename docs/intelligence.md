# Hidden hiring intelligence

Research priorities help decide which employers to investigate. The score is an uncalibrated
heuristic. A company can score highly without an open position. Even confirmed evidence means
only that a trusted public source made a statement. No CV, job application or LLM is involved.

## Manual operation

After backing up SQLite, use `alembic upgrade head`. Revision 0004 adds the intelligence schema.
Downgrading removes the four intelligence tables. Shared history, usage and career rows remain.
The dashboard shows employer IDs on intelligence results. Select existing company IDs only.

```sh
python -m jobegal.intelligence quick --offline
python -m jobegal.intelligence deep --industry manufacturing --location Ahmedabad --dry-run
python -m jobegal.intelligence maximum --company 1 --max-companies 1 --max-api-calls 3 --max-duration 60 --dry-run
python -m jobegal.intelligence quick --records data/evidence.jsonl
python -m jobegal.intelligence resume --run-id RUN_ID --max-duration 120
```

Quick processes Phase 2 evidence, prioritizing recruitment, teams and career queries.
Deep adds GCC, engineering, investment and expansion searches, plus TinyFetch for enabled,
permitted company domains. Maximum adds GitHub, conference, documentation, cloud, partnership,
internal capability and growth searches and permitted Firecrawl mapping. All modes classify
all applicable categories on evidence they actually receive. Limits can truncate a plan.
Phase 2 provider switches, exact site permissions, current free grants and paid-request
prohibition still apply. Keep live access deferred. See [provider safety](discovery.md).
No scheduler is installed. Default limits are 25 employers, 20 attempts per run including retries,
and 120 seconds per invocation. Local planning and cleanup can take additional time.
Press Ctrl+C once to cancel. Resume uses stored selection and call limits. Completed runs
are not repeated. Uncertain in-flight attempts remain reserved. Check Runs and API usage.
Use offline mode for zero network access. A dry run previews static tasks without creating a run.

### Reviewed public records

Use UTF-8 JSON Lines. Each record requires integer company_id, public source url and text.
Optional published accepts an actual publication date in YYYY-MM-DD format. Optional links
accepts a list of public URLs or relative paths. Import implies offline mode and filters to the
specified existing IDs. Record files, extracts and SQLite are private local data. Never include
personal profiles, contact details, confidential content or authenticated URLs. Do not import
fixtures into the real database. Do not assume automatic filters guarantee anonymization.

### Evidence rules

| Category | Intended evidence |
| --- | --- |
| Expansion | Offices, development centres, divisions, investment, funding and digital transformation |
| GCC | Capability, research, shared service and internal innovation centres |
| Technology | Actual use or deployment language near target technologies |
| Teams | Organizational engineering, platform, backend, AI, data and internal product functions |
| Hiring | Direct organizational recruitment announcements and campaigns |
| Non-IT | Enterprise industry plus technical activity or team evidence |
| Career | Recruitment infrastructure and candidate sites linked from employer domains |
| Growth | Products, customer projects, investment, acquisitions and engineering initiatives |

English patterns operate at sentence level. External evidence needs the employer name in context.
Unknown stacks and locations remain empty. Dates come from reviewed records or explicit provider
publication fields. Crawl timestamps never substitute for publication dates. Repeated statements
share a category-specific normalized fingerprint per employer. Sources retain individual scan history.
Candidate URLs are unverified, even when the source itself is confirmed. ATS references require
review. No role details are extracted.

## Scoring

Optional INTELLIGENCE accepts a JSON object. The default policy is equivalent to the following.

```json
{
  "weights":{"hiring":25,"technology":20,"geography":20,"team":15,"growth":10,"freshness":10},
  "technology_weights":{"primary":100,"supporting":60,"general":25},
  "corroborated_cap":75,
  "thresholds":[80,60,40],
  "fresh_days":90,
  "expire_days":365,
  "reliability":{"official":100,"government":90,"partner":80,"publication":70,"directory":45,"other":30},
  "trusted_hosts":{}
}
```

Weights must total 100. Trusted hosts map reviewed exact domains to third-party tiers.
The official tier requires a verified employer domain. Phase 2 corroborates a domain
when first-party and directory evidence agree. Full evidence from that domain or a subdomain
gets the lower of official reliability and corroborated_cap (75 by default). It remains
unverified. Unverified or unknown employer domains receive no first-party boost.
Search and discovery snippets stay capped at 55%, including on corroborated domains.
External sources retain their independent host tier. Only reviewed full official, government or partner evidence qualifies
for confirmed status. Confidence and reasons are captured at observation time.

Technology percentages scale the existing technology weight. Values must decrease strictly
from primary to general within 0–100. For fresh verified evidence at the default weight:

| Match | Examples | Points |
| --- | --- | ---: |
| Primary | Python, Django, FastAPI, LangChain, LangGraph, RAG, GenAI, LLM integrations | 20 |
| Supporting | PostgreSQL, AWS, Azure, Docker, Kubernetes, Terraform | 12 |
| General | Java, React, Node.js, generic AI or backend engineering | 5 |

Only detected usage qualifies. An engineering team alone can earn team points without
technology points. Mixed stacks use the strongest match per observation. The best adjusted
observation wins across sources. No stacking applies. For example, a fresh full AWS
observation on a corroborated domain earns 20 × 0.60 × 0.75 = 9 technology points.
Score details identify the winning technology, tier, percentage, source and age.
Saved observations retain their original confidence. Reprocess evidence after status changes.

Each factor uses its strongest eligible observation. Points equal weight times confidence
fraction times freshness. Expansion and business growth share a factor. GCC, enterprise
and career labels have no separate bonus. Geography requires a target in the evidence.
Fresh evidence earns full strength, 90–364 days earns half and older evidence expires.
Unknown dates earn 60% strength, zero freshness points and require review after 90 days.
The earliest known date on an identical statement prevents syndication from renewing it.
There is no corroboration bonus. Paraphrases may remain separate observations. No eligible
points yields Insufficient evidence. The rounded score tiers are High priority at 80,
Promising at 60, Monitor at 40 and Low priority below 40.

Synthetic test only: a fresh verified employer statement about a platform engineering team
using Python in Ahmedabad and a new office earns 20 + 20 + 15 + 10 + 10 = 75.
It earns no recruitment points. See [final validation](final-validation.md) for deferred checks.
