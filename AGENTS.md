# JobEgal development

- Keep the single-user modular monolith on Python 3.12. Work in the existing checkout.
- Stop at Phase 6 until the owner approves further work. Keep unfinished integrations as typed protocols.
- Use explicit on-demand actions only. Never schedule jobs or use unverified or paid endpoints in Phase 6.
- Respect site terms, robots policies, rate limits and access controls. Never bypass authentication or restrictions.
- Never fabricate employers or openings. Preserve evidence and distinguish leads from verified vacancies.
- Never commit credentials, private CVs, local databases or logs. Log fixed event names without payloads.
- Future paid requests must require opt-in, available budget and a prior cost reservation. Fail closed on unknown cost.
- Use async interfaces for future network I/O. Keep database transactions short. Add reviewed Alembic revisions for schema changes.
- Mock network boundaries. Use temporary databases for tests. Run the README verification commands before handoff.
