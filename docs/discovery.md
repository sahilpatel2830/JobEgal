# On-demand employer discovery

Run from the project root after installing requirements and running `alembic upgrade head`.
Back up an existing database before upgrading. Downgrading 0003 deletes unresolved profile history and usage account attribution. Downgrading 0002 discards observations, usage
metadata and cache fields. Keep the SQLite file and public input files private.

## Operating modes

```sh
python -m jobegal.discovery quick --max-companies 10 --max-api-calls 5 --max-duration 60
python -m jobegal.discovery deep --max-companies 100 --max-api-calls 50 --max-duration 300
python -m jobegal.discovery maximum --dry-run
python -m jobegal.discovery resume --run-id RUN_ID --max-duration 120
```

- Quick uses a short directory, IT and general search plan and revisits permitted sources from the ten most recently updated records. It also retries up to ten recent unresolved directory profiles when their exact hosts are permitted.
- Deep covers all sectors and all strategies except employee signals.
- Maximum includes all eight groups and requests pages 0 and 1. Locations and group queries are interleaved. Coverage depends on the limits.
- Add repeated `--query` terms to prioritize searches, or `--site` public URLs for mapping and extraction. These precede the standard plan. Do not put secrets or personal information in queries, records or URLs.
- Defaults are 50 distinct domains seen, 20 outbound attempts including retries per run, and 120 seconds per invocation. Zero calls permits cached reads. Duration expiry pauses work, including in-flight HTTP. Local checkpoint cleanup may finish after the deadline.
- Dry-run previews static tasks without reading the database or calling providers. Recent sources and response-dependent links are added at execution time.
- Press Ctrl+C once to cancel. Resume a cancelled, paused or interrupted run by its ID shown on the dashboard. Task writes commit with progress. Interrupted attempts retain reservations and block replay of the same request pending review. Terminal runs, including partial runs and count limits, return their saved state. Start a new run to revisit failed sources after correcting settings. The response cache lasts 24 hours for reuse. Older rows remain as local history.
- Use Streamlit to inspect observed employers, evidence, scan status, failed sources, possible duplicates, reported usage and remaining monthly budget. Refresh after running the CLI.

## Sources and limits

| Group | Discovery method |
| --- | --- |
| IT | Clutch, GoodFirms, The Manifest, GESIA and software directory queries |
| enterprise | Industry queries including food, FMCG, healthcare, energy, logistics, finance, engineering and manufacturing |
| GCC | Capability centre and internal technology group searches |
| directory | GIDC, IFSCA, Startup India, association, startup and multinational directories |
| technology | GitHub organizations, blogs, technical case studies, cloud stories and conferences |
| employee | Public organizational team pages only. Drop personal snippets and exclude LinkedIn. |
| expansion | Office launches, GCC announcements, investment, expansion and hiring news |
| search | Technology, engineering and experience queries from the target profile |

TinySearch supplies indexed results. These are query strategies, not privileged directory integrations.
Third-party directories may omit the employer website, require login or prohibit extraction.
A recognizable directory profile with a title but no matching website remains in Directory leads. It does not count as a company. Supply reviewed public evidence or permit specific
public hosts for enrichment. No access controls may be bypassed. Do not approve a host unless
all targeted public paths and provider-assisted access comply with site terms and robots policy.
The app does not fetch robots rules itself. It does not crawl arbitrary result websites directly.

For offline use, pass `--offline --records data/public.jsonl` with a reviewed UTF-8 JSON object per line.
Provide group (exact spelling above), url (public source URL), text (public evidence), and either
company and website (explicit directory attribution), title (page title), or labelled Markdown links
in text. Provide organization-only records without personal information. Use temporary databases for fixtures.
No example companies are seeded. The import trusts the operator's provenance review.

Domain validation uses the bundled public suffix snapshot without network updates. It rejects
credentials, query strings, ports, private IPs and known portal domains. It collapses www, careers, jobs, engineering, blog and about prefixes into the registrable domain.
Other subdomains remain separate and need explicit aliases. Provider redirects must remain on
the requested host without HTTPS downgrade. Requested and final URLs are recorded separately.
The application validates returned metadata and cannot inspect a provider’s internal redirect chain.
Names use Unicode normalization, punctuation folding and terminal legal suffix removal.
Only exact normalized brand matches and owner-reviewed aliases qualify. VERIFIED_ALIASES is
a JSON object keyed by canonical domain with an array of independently confirmed employer
names as values. Keep it empty until evidence is reviewed. Never add automatic fuzzy aliases.
Profiles are keyed by source URL and normalized name. A matching website links the profile
to an employer without marking it verified. Separate listing URLs preserve namesakes. Unknown technology and
location remain unknown. Classification uses explicit terms in the evidence and can miss synonyms.
Domain matches aggregate observations. RapidFuzz only flags similar names for review. Matching
first-party and external attribution can raise confidence to corroborated. This is not proof of ownership.
Unrelated brands on a shared domain and unsupported page layouts need manual review.

## Provider safety

All switches default off. TinySearch and TinyFetch use TINYFISH_API_KEY separately with
TINYSEARCH_ENABLED and TINYFETCH_ENABLED. FIRECRAWL_ENABLED controls mapping and scraping
with FIRECRAWL_API_KEY. Use secure environment settings. PERMITTED_SITES is a JSON list of
exact lowercase hostnames for fetch, map and scrape, including www where applicable.

| Operation | Contract checked against official package |
| --- | --- |
| search | GET https://api.search.tinyfish.ai/ with X-API-Key, query and zero-based page. Read results with title, snippet and URL. |
| fetch | POST https://api.fetch.tinyfish.ai/ with X-API-Key, urls, markdown and links. Read results, text and final_url. |
| map | POST https://api.firecrawl.dev/v2/map with bearer authentication. Read links and select relevant same-host pages. |
| scrape | POST https://api.firecrawl.dev/v2/scrape with bearer authentication. Extract structured evidence locally from data.markdown, metadata and links. |

References are [TinyFish 0.11.1](https://pypi.org/project/tinyfish/0.11.1/) and
[Firecrawl 4.63.0](https://pypi.org/project/firecrawl-py/4.63.0/). No agent, AI extraction,
browser actions or paid upgrade is requested. A permitted seed can use Firecrawl if TinyFetch
is disabled, unavailable before dispatch or times out. Authentication and access denials do not
trigger an extraction retry through another service. A 429 persists a cooldown. Transient
failures have at most two retries with exponential backoff. Client timeout is 12 seconds.

FREE_GRANTS defaults to an empty JSON object. No automatic account balance endpoint has
been validated as free. A manual grant is an operator attestation, not a balance lookup.
Leave it empty unless the provider confirms **no billable overage**, a known upper bound per
operation including options, and a dedicated free quota with no other consumers.
For each provider key (tinyfish or firecrawl) the object must contain:

- confirmed_at and expires_at as timezone-aware ISO timestamps from the account check.
- hard_free_cap set to true, price_usd equal to zero and available set to the confirmed free units.
- max_credits mapping each approved operation above to its positive integer worst-case credit count.

Use the same unit across each provider. Omit unknown operations. Set account to a stable nonsecret identifier for the dedicated provider account (default `default`).
Set period to daily, monthly (default) or account for non-resetting allowances. The available
field caps that period. Optional daily_limit, monthly_limit and account_limit impose simultaneous
caps in the same units. The smallest remaining allowance governs. Windows use UTC midnight
and the first day of the UTC month. Confirmations expire within 24 hours, at expires_at, or
at an applicable reset, whichever comes first. Account reservations have no automatic reset.
Legacy unattributed reservations count against every account. All attempts, including failures,
reserve the full bound. The manual allowance may underuse credits when remaining balances already
reflect these attempts. Do not change account labels or delete the ledger to reset a quota. Unknown reported credit usage stays null.
Paid dispatch is prohibited even with a positive monthly budget. Do not change account plans.

## Partial responses

Successful rows survive a malformed sibling. TinyFetch errors are recorded by URL with fixed
reason codes. The client requests a single URL and rejects unrelated results. Firecrawl requires
the success envelope. Document warnings, invalid links and rejected results appear in failed
sources. Responses with valid rows and errors are cached as partial. Error-only fetches are
recorded as failed. No raw provider error strings are written to the dashboard.

## Validation boundary

The cloud proxy rejected unauthenticated HEAD probes for agent.tinyfish.ai,
api.search.tinyfish.ai, api.fetch.tinyfish.ai and api.firecrawl.dev with CONNECT 403.
No verified free quota was available. No authenticated validation was attempted. To prioritize
the deferred checks after permission and quota review, preview the following command first.

```sh
python -m jobegal.discovery quick --dry-run --max-api-calls 3 \
  --query 'Inexture Ahmedabad software' --query 'Kraft Heinz technology Ahmedabad' \
  --query 'Gandhinagar internal engineering teams'
```

The cap includes enrichment. The preview does not guarantee three search calls.
