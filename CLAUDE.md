# Wasaly API - instructions for Claude sessions

## Server rules (mandatory, from PCC incident 2026-11-22)
Incident: the shared server (1 CPU core, 3.8 GB RAM, 6 systems, 30+ containers) went down for hours: autoheal containers restarted everything under load, a crashing image restarted endlessly, a wrong-compose rollback created empty databases, and after the hard reboot nothing came back (restart=no).
These rules can only be changed by the owner through PCC.

- Your system is one app on a shared server. Never touch the server, docker.sock, other systems' containers, networks, volumes or .env files. Server-level needs go to PCC as a handoff.
- No autoheal, no watchdog containers, no privileged/host-pid/host-network containers.
- NEVER create a new database, volume or compose project for an existing system. Always use the existing compose project name (-p) and compose file; never run a dev/root compose file on the server.
- Rollback is the plugin's own `rollback` argument (header `# phx-rollback: yes`): retag :previous and recreate only this service with the exact project/file/env.
- Restart policy: unless-stopped for long-running services; on-failure:5 for workers/consumers. Never `no` on production services.
- Healthchecks: interval 30s, timeout 5s, retries 3, start_period 30s.
- CPU/memory limits on every service (API 0.5 CPU / 384M, workers 0.25 CPU / 256M, static/nginx 64M, redis 96M with maxmemory 64mb).
- 1 API replica, 1 worker process.
- Every image is import-tested during the build (`python -c 'import app.main'`); a broken image must fail the build, never reach production.
- Logs: json-file max-size 10m, max-file 3.
- Heavy jobs (backups, reports, OCR, AI batches) only between 02:00 and 05:00 Bahrain time, with nice.
- Migrations run automatically in the deploy and must be backward compatible (no drop/rename of columns in the same release).
- Before any change to docker-compose, volumes or DATABASE_URL: stop and send PCC a handoff instead.

## Working rules (owner)
- Replies to the owner: short, Modern Standard Arabic. JSON handoffs for other agents: English.
- Deploys are done by the owner from PCC; after a push just say it is pushed and ready to deploy from PCC.
- Work starts only on the word «موافق» (except when a JSON spec/handoff is received).

## Language rules (mandatory, owner 2026-11-24)
- English is the default everywhere. All API responses (detail, message, errors, validation) are English; no Arabic in responses, logs or codes.
- Error shape: `{"detail": ..., "code": "STABLE_UPPER_SNAKE_CODE", "status": 422, "message": "English sentence"}`. Clients translate by code, never by parsing text. Codes list: docs/ERROR_CODES.md.
- Accept-Language (en|ar) only affects end-user texts (notifications, SMS/WhatsApp/e-mail, receipts, PDFs); default en. Users have a saved `language` (default en).
- New strings are written in English; add an Arabic pair in app/i18n.py PAIRS when Arabic users must see it.
- Apps/frontends: English first launch, language switch, LTR/RTL automatic, no hard-coded UI text, Western digits, BHD 3 decimals, VAT 10% shown separately.

## Owner circulars
- Central file: https://phoenixsystems.online/control-api/api/v1/public/circular (source: phoenix-command-control-api, CIRCULAR.md). There is no per-repo CIRCULAR.md.
- Read it only when a new session starts and whenever the owner messages. No scheduled circular checks (C-20261201-05).
- Execute circulars addressed to this system (wasaly / all) whose id is not yet in this repo's git log as 'Circular-Ack: <id>' and whose DONE line does not list this repo, following all other rules (own repo only, server rules, language rules). Commit with 'Circular-Ack: <id>' and push. Never copy or edit the central file.
- Replies (done, question, blocker, note) go as ONE appended line in REPLIES.md in the PCC repo (owner exception: only that file, append only), never to the owner.
- A check that finds nothing new writes nothing at all (C-20261201-04).

## Urgent deploys (C-20261205-01)
- A security fix or a very urgent update goes live the moment it is pushed: put [urgent], [security] or [hotfix] in the commit title (or a line "Deploy: urgent" in the message). PCC deploys it at once and stops a running deploy of the same system.
- Use it ONLY for: security holes, data loss or leaks; payments or login broken, or stopping wrong/duplicate charges or payouts; the system down for customers, or a runaway loop/job flooding messages, the database, the server or the logs; a live announcement, ad or offer customers see with nothing behind it yet (fix or hide it now).
- Normal work, UI, features and refactors are pushed without the tag.

## Root fixes, not patches (C-20261209-03)
- Every problem is solved at the root: find the cause, fix it, add a self-watch that detects it coming back, add automatic recovery, and send PCC an alert event (`command.emit`) when it happens. A workaround alone is not a fix. Report the cause and what now watches it.

## One push per task (C-20261212-03)
- ONE push per task, only after it is completely finished and verified (imports/build). Commit locally as often as needed; never push work in progress or quick follow-ups. Urgent exception: a real security/payment/login/outage fix tagged [urgent]/[security]/[hotfix] may go alone at once.

## SERIOUS INCIDENT 2026-12-14 (never repeat) - read docs/incidents/2026-12-14-wasaly-api-outage.md
- Never reuse a migration revision id; every model column ships with its migration; never put code between a decorator and its function.
- Before every API push: `ruff check app scripts alembic && python scripts/check_migrations.py && python -m py_compile app/main.py`.
- Translations, app-config, auth and Phoenix ID endpoints are never blocked by maintenance/stop modes.

## Sign-in (owner order 2026-12-14)
- Phoenix ID is the ONLY sign-in. No password, passkey or emergency sign-in in any app or API; if Phoenix ID is down, nobody signs in.

## Test it yourself (C-20261214-31)
- At the end of every task: run the import/build check of what changed, test the real behaviour with the cheapest real check (test client, local throwaway Postgres for migrations, local build), think about what else it breaks, fix, test again. After the PCC deploy check the live result once. The report always says what was tested, how, what passed and what could not be tested and why. No load tests or long suites on the shared server.

## Backup freeze (C-20261215-01, C-20261215-04)
- The backup/freeze day comes only from PCC > Backups via GET https://phoenixsystems.online/control-api/api/v1/public/freeze ({active, backup_at, from, schedule}); never hard-code a day or time.
- Read it ONCE at session start (with the circulars) and note `from` and `backup_at`. On other days push normally; ONLY on the freeze date (from `from` until `backup_at` + 6 h) read it again before each push and push only if `active` is false. If it cannot be reached on the freeze date, do not push.
- A push rejected on a locked branch is the freeze: wait, never work around it (no new branch, no force push). Maintenance from PCC arrives as PUT /control/v1/mode with `until` and must end by itself.
