# INC-20261216-01 - Wasaly API and landing deploys rolled back (server nginx check failing)

## Summary
On 2026-12-16 every Wasaly API (`wasaly`) and landing (`wasaly-front`) deploy was rolled back, so finished work could
not go live. Customers kept the previous version (no outage). Cause: `nginx -t` failed for the whole server because
another system's upstream file was missing, and the Wasaly blue/green plugins treated that as a failed switch.

| Field | Value |
|---|---|
| Incident ID | INC-20261216-01 |
| Severity | P3 (internal: releases blocked, customers on the previous version) |
| Systems down | none; Wasaly releases blocked |
| Systems up | all |
| Start - end (Bahrain) | first rolled-back deploy on 2026-12-16 (exact time in the PCC deploy log) - 11:35 plugin fix pushed |
| Detected by | owner (PCC deploy logs: `rolled_back`) |
| Status | resolved in the Wasaly plugins; the missing file is PCC's to fix |

## Timeline (Bahrain, UTC+3)
| Time | Event | Source |
|---|---|---|
| 2026-12-16 morning | Landing deploy `rolled_back`: `nginx -t` reports a missing `/etc/nginx/phx-upstreams/property.conf` | PCC deploy log pasted by the owner |
| 2026-12-16 morning | API deploy `rolled_back` with the same nginx error, twice | PCC deploy log pasted by the owner |
| 2026-12-16 | Reported to PCC in REPLIES_TO_PCC.md (commit 2ee591f) | git log |
| 11:35 | ed1a562 / landing 1a88fee [hotfix]: plugins survive a broken nginx check | git log |

## Impact
- Customers: none (the old version kept serving).
- Data and money: none.
- Other systems: the missing file belongs to Sukna (property); its effect on Sukna is not yet checked.

## Root cause and contributing factors
- Direct cause (proven by the deploy log): `nginx -t` failed on a file of another system, so the plugin's switch step (`sed` the upstream, `nginx -t && reload`) failed and the plugin rolled back.
- Contributing: the upstream file could be left pointing at the GREEN port with no GREEN container (dead upstream) after a refused switch; the plugin did not restore the upstream backup.

## Resolution and verification
- Plugins: `NGINX_OK` pre-check; when nginx -t fails for a reason outside Wasaly, recreate in place (`docker compose up -d --no-deps --no-build --wait`) instead of failing; on a refused switch remove GREEN and restore the upstream backup; self-repair an upstream that points at a port with no container.
- Verified with a stubbed nginx/docker simulation: upstream 8013 repaired to 8003, in-place path used, exit 0. Live deploy result: to be checked after the next PCC deploy.

## Corrective and preventive actions
| # | Action | Prevents | Owner | Target date |
|---|---|---|---|---|
| 1 | In-place recreate when the server nginx check is broken by another system | blocked releases | Wasaly agent | done 2026-12-16 |
| 2 | Upstream backup restored on a refused switch; dead upstream self-repair at every deploy | 502 from a dead GREEN port | Wasaly agent | done 2026-12-16 |
| 3 | Restore `/etc/nginx/phx-upstreams/property.conf` and make PCC's guard alert when `nginx -t` fails server-wide | one system breaking every deploy | PCC | asked 2026-12-16 |

## Open items and evidence
- [ ] PCC restores property.conf and adds the server-wide nginx check alert.
- [ ] Next live Wasaly deploy confirmed `switched` or `in_place` (not rolled back).
- Evidence: PCC deploy logs pasted by the owner on 2026-12-16; commits 2ee591f, ed1a562, landing 1a88fee.
