# INC-20261214-01 - Wasaly API down after a duplicate migration id and a broken startup fix

## Summary
The Wasaly API and the admin web app were unusable for customers, drivers and admins on 2026-12-14 for about
45 minutes. Caused by the Wasaly agent's own changes: a reused Alembic revision id left the database without two
user columns, and the first fix moved a decorator so the API crash-looped. Resolved the same morning.

| Field | Value |
|---|---|
| Incident ID | INC-20261214-01 |
| Severity | P1 (customer-facing down) |
| Systems down | Wasaly API, Wasaly web app (/app/), admin |
| Systems up | every other Phoenix system |
| Start - end (Bahrain) | about 04:20 - 05:05, 2026-12-14 |
| Detected by | owner (screenshots: "Check your internet connection", then 502) and PCC deploy check |
| Status | resolved; preventive checks live |

## Timeline (Bahrain, UTC+3)
| Time | Event | Source |
|---|---|---|
| ~04:20 | Deploy with `0053_public_profile.py` (revision id 0053 already used by `0053_company_vat.py`); requests loading a user fail with UndefinedColumnError; PCC PUT /control/v1/unified-config gets 500 | API logs, PCC deploy log |
| ~04:25 | PCC rolls the API back to `wasaly-api:previous` | PCC deploy log |
| 04:36 | Commit 1072249 [urgent]: migration 0055 schema repair + model/migration drift check | git log |
| ~04:45 | New image crash-loops: `TypeError: _AsyncGeneratorContextManager can't be used in 'await'`; nginx answers 502 | `docker compose logs api` pasted by the owner |
| 04:55 | Commit 0bfe9f6 [hotfix]: `@asynccontextmanager` restored on `lifespan`; build asserts startup wiring | git log |
| 05:00 | Commit bbf5902 [hotfix]: app dictionary open during maintenance (the app showed the offline screen instead of the maintenance screen) | git log |
| ~05:05 | API healthy, app opens | owner, /health |

## Impact
- Customers and drivers could not use the app for about 45 minutes. Orders lost: not yet checked (no order rows are expected to be lost: requests failed before writing).
- Data: no data deleted; two columns were missing until migration 0055 added them.
- Money: no payments are expected to be affected; not yet checked against PPay records.
- Other systems: none.

## Root cause and contributing factors
- Direct cause (proven): two migration files with revision id 0053. Alembic applied one, reported head 0053, and `users.public_profile` / `public_fields` never existed (UndefinedColumnError in the logs).
- Second cause (proven): the DB-wait helper was inserted between `@asynccontextmanager` and `lifespan`, so the decorator moved to the helper (TypeError at startup).
- Contributing: code was pushed without running the migration chain or importing the app; no build check for duplicate revision ids; the dictionary endpoint was blocked by maintenance, which made the outage look like a network error.

## Resolution and verification
- 1072249: migration 0055 (idempotent, adds missing columns only where absent); `scripts/check_migrations.py` (static: unique ids, one head, known down_revision; `db` mode compares models with the database in the deploy before the switch).
- 0bfe9f6: decorator restored; build asserts `lifespan` is an async context manager.
- bbf5902: translations, app-config, auth and Phoenix ID endpoints never blocked by maintenance/stop modes.
- Verified: deploy log shows `alembic current` 0055 and `schema ok`, /health 200, app opens (owner).

## Corrective and preventive actions
| # | Action | Prevents | Owner | Target date |
|---|---|---|---|---|
| 1 | Build fails on duplicate/missing revision ids or several heads (check_migrations.py) | reused migration ids | Wasaly agent | done 2026-12-14 |
| 2 | Deploy stops before the switch when models and database differ (`check_migrations.py db`); old API keeps serving | missing columns in production | Wasaly agent | done 2026-12-14 |
| 3 | Build asserts the startup wiring; blue/green switch only after /health answers | crash loops reaching users | Wasaly agent | done 2026-12-14 |
| 4 | Bootstrap endpoints open in every mode | offline screen during maintenance | Wasaly agent | done 2026-12-14 |
| 5 | Pre-push check in CLAUDE.md: `ruff check app scripts alembic && python scripts/check_migrations.py && python -m py_compile app/main.py` | pushing unchecked code | Wasaly agent | done 2026-12-14 |

## Open items and evidence
- [ ] Count of failed requests and any lost orders during the window (not yet checked).
- Evidence: owner screenshots and pasted `docker compose ps` / logs (chat 2026-12-14), PCC deploy logs, commits 1072249, 0bfe9f6, bbf5902.

## Permanent rules for every Wasaly agent (never break)
1. A new migration takes the next free revision id: run `ls alembic/versions | tail` and `python scripts/check_migrations.py` before committing. Never reuse an id.
2. Every model column change ships with its migration in the same commit.
3. Never insert code between a decorator and the function it decorates; after editing app/main.py run `ruff check app` and `python -m py_compile app/main.py`.
4. Before pushing API changes run: `ruff check app scripts alembic && python scripts/check_migrations.py && python -m py_compile app/main.py`.
5. Startup code (lifespan, bootstrap) must never crash the process on a recoverable condition; changes there are reviewed twice.
6. The app's bootstrap endpoints (translations, app-config, auth, Phoenix ID) are never blocked by maintenance/stop modes.
7. Any incident caused by an agent is recorded here and reported to PCC in docs/handoff/REPLIES_TO_PCC.md the same day.
