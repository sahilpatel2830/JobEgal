# Manual vacancy discovery

Run migrations through 0005. Keep live scans disabled until the Phase 7 review.
No scheduler or browser installation is required. Examples use an existing employer ID
and a private evidence file. Use an isolated database for fixtures.

```sh
python -m jobegal.vacancies quick --dry-run
python -m jobegal.vacancies deep --company 1 --records evidence.jsonl
python -m jobegal.vacancies maximum --dry-run --industry manufacturing --max-employers 5
python -m jobegal.vacancies resume --run-id RUN_ID
```

Each JSONL object requires company_id, url and content (HTML text or a JSON object/array).
Optional media defaults to text/html. Use offset for later API pages. Include the official
linking page and the exact linked board or listing endpoint plus each continuation and detail.
Imports force offline mode. Missing documents produce gaps. An offline run without records
cannot fetch missing evidence. The checkpoint stores the imports, so use only public,
sanitized content. Keep the database private, including cached bodies and historical evidence.
Cache reuse expires after 30 minutes for direct reads. Historical rows remain until removed.

Quick queues known portals or an employer root if none are known. Deep adds the root and
sitemap. Maximum also queues mapping and site search through the existing provider gateway.
Least recently attempted employers go first, with intelligence score breaking ties.
Use --company repeatedly, --industry, --location (employer geography), --priority or --ats
(known platform). Bounds default to 20 employers, 100 source tasks including details,
200 unique jobs, 10 provider calls, 100 direct requests and 120 seconds. Override with
--max-employers, --max-pages, --max-jobs, --max-api-calls, --max-http-requests and --max-duration.
Ctrl+C or timeout leaves a resumable checkpoint. Resume preserves selection and caps.
Start a new scan to raise exhausted caps. Inspect the dashboard for run IDs and failed sources.

## Trust and cost

The planner follows observed links from navigation, footers, sitemaps and Phase 3 candidates.
A career-shaped path alone proves nothing. Require a verified or corroborated employer domain
or an attributable employer link to the ATS tenant. Search hits alone cannot establish
third-party ownership. Portal verification indicates extraction evidence only.

VACANCY_PATHS defaults to {}. After review, allow exact hosts with path prefixes such as
`{"example.com":["/careers"]}`. A slash permits the whole host. Approve each API host separately.
The gateway checks robots.txt on approved hosts, rejects non-public DNS answers, pins HTTPS
connections, rechecks same-host redirects, limits retries and reads at most 2 MB per response.
Encoded bodies, inaccessible robots policies and challenges may prevent extraction.
Provider calls additionally use existing operation switches, site permissions for URL operations,
and current confirmed free grants. No paid fallback exists. Do not authorize a mapping service
unless its crawl scope and policies are acceptable. Remote providers control their own transport.

Prefer cached reads and public ATS JSON. Otherwise parse permitted HTML, JSON-LD, embedded JSON,
cards and linked details. Follow explicit page, cursor, load-more, department and location URLs.
PDF text extraction looks for Job Title or Position in the first five pages. No OCR.
If direct HTML yields no usable data, try eligible TinyFetch or Firecrawl text, then optional
VACANCY_BROWSER inline JavaScript rendering with external traffic blocked and three scrolls.
This requires sandboxed Chromium. Remote scripts, arbitrary interactions and opaque cursors
can leave gaps. Provider text and bounded rendering always carry limitations.

## Contract assumptions and support

All adapters are fixture-tested only. These interfaces may change.

| Platform | Support | Assumed public contract |
| --- | --- | --- |
| Greenhouse | Dedicated | boards-api.greenhouse.io /v1/boards/{board}/jobs?content=true and /jobs/{id}, departments, offices, absolute_url |
| Lever | Dedicated | api.lever.co or api.eu.lever.co /v0/postings/{site}, JSON skip/limit, categories and applyUrl |
| Ashby | Dedicated | api.ashbyhq.com /posting-api/job-board/{board}, listed jobs and application URLs |
| SmartRecruiters | Dedicated | api.smartrecruiters.com /v1/companies/{company}/postings, offset/limit and ID details |
| Workday | Provisional dedicated | Tenant host /wday/cxs/{tenant}/{site}/jobs POST and externalPath detail GET |
| SAP SuccessFactors, Oracle Recruiting, iCIMS, Jobvite, Recruitee, Workable, BambooHR, Zoho Recruit, Darwinbox, Freshteam, Keka, Rippling, Teamtailor | Detection plus generic fallback | Only attributable portals with readable public markup or structured data |
| Recognized hosts with unresolved tenant | Detection only | No trusted adapter dispatch |
| Unknown third-party platforms, protected or private endpoints | Unsupported | No authentication or bypass |

Workday defaults to generic HTML outside imports. Enable VACANCY_WORKDAY only after confirming
permission and the provisional contract. VACANCY_WORKDAY_LOCATIONS maps tenant/site to public
location facet IDs, for example `{"example/India":["facet-id"]}`. Never guess IDs.
Check the employer portal for regional URL variants before enabling any adapter.

A complete scan means the planned queue finished without known gaps. It cannot establish
employer-wide completeness. Empty, failed, repeated, truncated or count-deficient boards
require follow-up. A failed read never closes jobs. Explicit closure evidence is retained.
Application URLs and profile hints support manual review. Missing fields remain unknown.
Ambiguous roles stay visible. Active checks, cross-source matching and CV ranking remain deferred.

## Evidence and transport rules

Pinned direct requests use fresh HTTP/1 connections with the original DNS hostname for TLS
verification, SNI and Host. Environment proxies and custom environment CA settings are ignored
for these reads. Leave direct access disabled on networks requiring a proxy. Host and path
permissions and the current cached robots policy apply before content cache hits. Robots
rules expire after 30 minutes. Remote changes cannot be detected until refresh.

Each projected field records its source URL, extraction ID, method and confidence under
`details.field_sources`. Skip missing values and preserve known locations over unknown ones.
Prefer higher confidence, then detail over summary, then longer descriptive text.
The latest observation wins remaining ties. Weaker evidence can fill gaps. A newer listing
after explicit closure changes the displayed observation status and remains unverified.
Earlier closure payloads stay in the observation history for future review.

Offline TLS regression tests use the OpenSSL CLI to create a short-lived test certificate
in a temporary directory. No external server is contacted.
