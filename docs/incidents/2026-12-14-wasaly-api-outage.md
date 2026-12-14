# SERIOUS INCIDENT 2026-12-14 - Wasaly API down (must never happen again)

Severity: critical (Wasaly API and admin web app unusable for customers, drivers and admin).
Window: about 04:20 - 05:05 Bahrain time, 2026-12-14. Caused by the Wasaly agent's own changes.

## What happened
1. Duplicate migration id: `0053_public_profile.py` reused revision id `0053` already taken by `0053_company_vat.py`.
   Alembic ran only one of them, reported head 0053, and the database never got `users.public_profile` / `public_fields`.
   Every request that loaded a user failed (`UndefinedColumnError`), PUT /control/v1/unified-config returned 500.
   PCC rolled the API back to `wasaly-api:previous`.
2. Crash loop in the fix: the DB-wait helper `_wait_for_db()` was inserted between `@asynccontextmanager` and `lifespan`,
   so the decorator moved to the helper. Startup failed (`TypeError: _AsyncGeneratorContextManager can't be used in 'await'`),
   the container restarted forever and nginx answered 502.
3. The app dictionary `/api/app/translations` was blocked by maintenance mode, so the app showed
   "Check your internet connection" instead of its maintenance screen.
4. Code was pushed without the startup and migration chain ever being checked.

## Root fixes (in the code now)
- Migration 0055 (idempotent schema repair) adds the missing columns only where absent.
- Build: `scripts/check_migrations.py` fails the image on a duplicate revision id, more than one head or an unknown down_revision.
- Build: the import test asserts the startup wiring (`lifespan` is an async context manager, `_wait_for_db` is a coroutine).
- Deploy: after `alembic upgrade head`, `check_migrations.py db` compares every model table/column with the database and stops before the API switch (old API keeps serving).
- Deploy: the blue/green switch only moves traffic after the new API answers /health.
- `/api/app/translations` stays open in maintenance and stopped modes.

## Permanent rules for every Wasaly agent (never break)
1. A new migration takes the next free revision id: run `ls alembic/versions | tail` and `python scripts/check_migrations.py` before committing. Never reuse an id.
2. Every model column change ships with its migration in the same commit.
3. Never insert code between a decorator and the function it decorates; after editing app/main.py run `ruff check app` and `python -m py_compile app/main.py`.
4. Before pushing API changes run: `ruff check app scripts alembic && python scripts/check_migrations.py && python -m py_compile app/main.py`.
5. Startup code (lifespan, bootstrap) must never crash the process on a recoverable condition; changes there are reviewed twice.
6. The app's bootstrap endpoints (translations, app-config, auth, Phoenix ID) are never blocked by maintenance/stop modes.
7. Any incident caused by an agent is recorded here and reported to PCC in docs/handoff/REPLIES_TO_PCC.md the same day.
