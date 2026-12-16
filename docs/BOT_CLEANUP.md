# Bot transition — P0

Destination: [MemeLand website monorepo](https://github.com/MehdiGhouryani/Memeland_website/blob/main/PROJECT.md). This repository is the source baseline, not the final deployment. No production deployment or data migration.

## Retained
- Telegram identity, superadmin Call submission/results, support, membership/expiry, notification preferences and durable delivery.
- Internal HTTP readiness, constrained media serving, security and diagnostic logs.
- Legacy local product adapters (temporary): Call/result reconciliation, membership and staff, settings and publication lookup. No legacy HTTP product API in the runtime.

## Removed
- Mini App frontend, public SEO, ranking/rewards/season UX, scoring writes, payment and automatic token pricing. New result transactions retain only a zero-valued compatibility field; existing database records are not deleted.
- Old reports and superseded design documents; historical versions remain in Git.
- Runtime HTTP routes extracted from retired CMS/auth API. Regression tests use explicit isolated legacy adapters, and runtime readiness is tested directly.

## Readiness
- Last verified source before HTTP extraction: `f158aa16e84153bb78e21d9667d9914fb9331b88` — 42 Python test files green ([CI](https://github.com/MehdiGhouryani/MEMELAND/actions/runs/49683856655)).
- Next: verify this change, then isolate product capabilities behind fail-closed interfaces before importing the bot. Existing direct SQLite reconciliation is NOT the new site integration. Retain only the reviewed runtime and relevant tests in the destination; no old CMS, ranking, duplicate website DB or production secrets.
- One repository, two independent processes, one Compose command. Website owns identities/entitlements, content and Calls; bot owns delivery/preferences. Canonical contract and replacement adapters are subsequent phases per PROJECT.md. Keep source history until release acceptance.
