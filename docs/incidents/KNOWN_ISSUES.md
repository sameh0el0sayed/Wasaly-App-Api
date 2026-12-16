# Wasaly known issues (C-20261216-03)

Signature -> cause -> safe fix -> risk -> RCA.

| Signature | Cause | Safe fix | Risk | RCA |
|---|---|---|---|---|
| `UndefinedColumnError` on users/merchants after a deploy; Alembic head looks right | two migrations with the same revision id, or a model column without its migration | new idempotent repair migration with the next free id; `python scripts/check_migrations.py` (and `db` mode) | low (adds columns only) | 2026-12-14-wasaly-api-outage.md |
| API restarts forever, `TypeError: _AsyncGeneratorContextManager can't be used in 'await'`, nginx 502 | code inserted between `@asynccontextmanager` and `lifespan` | restore the decorator; the build import test catches it | low | 2026-12-14-wasaly-api-outage.md |
| App shows "Check your internet connection" while the API answers | bootstrap endpoint (translations/app-config/auth/Phoenix ID) blocked by maintenance or stop mode | keep those endpoints open in every mode | low | 2026-12-14-wasaly-api-outage.md |
| Raw keys (e.g. `v72.login.sub`) shown in the app | translation seed only loaded into an empty table | seed adds missing keys at every start | low | 2026-12-14-wasaly-api-outage.md |
| Deploy `rolled_back` with an nginx error about another system's file (e.g. `phx-upstreams/property.conf`) | server-wide `nginx -t` broken by another system | plugin recreates in place; ask PCC to restore the file | low | 2026-12-16-deploy-rollbacks-nginx.md |
| 502 after a refused switch; upstream points at 8013 (API) / 8042 (landing) with no GREEN container | upstream left on the GREEN port | plugin self-repairs the upstream to the running port at the next deploy | low | 2026-12-16-deploy-rollbacks-nginx.md |
