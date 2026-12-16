# Telegram cleanup — standalone bot to monorepo

Fresh launch, no legacy content/data migration required. Only this repository is changed until the bot is ready for the website repository.

## Completed in source
- Phase 1: retired ranking/reward/season UI and jobs; new signal submission restricted to existing superadmins.
- Phase 2: removed the legacy Mini App frontend, its dedicated SEO routes/module, browser-only JS harness/tests, and stale frontend prerequisites in CI/deploy. Root returns 410 with no-store; old academy and JS routes return 404. Kept managed image serving, health, protected legacy API, and shared service/security tests while dependencies are removed.
- Fixed stale navigation test mocks after removing ranking from welcome. Watermark font uses an optional explicit path or system fonts.

## Next
1. Verify CI; remove retired ranking, rewards, payment and per-token price jobs/domain code only after dependency analysis. Remove obsolete docs/tests alongside functionality.
2. Replace local legacy CMS, session, staff, VIP and signal sync adapters with versioned service interfaces; retain notification queue, bot identities, authorized signal/result commands, safe media, VIP/group lifecycle as needed, and diagnostics.
3. Retire duplicate legacy HTTP API and DB modules only when bot callers no longer depend on them. Keep health/readiness and integration security. Test fail-closed and retry behavior.
4. Transfer the cleaned Python service to `bot/` in the website monorepo; separate runtime processes, CI, env secrets and storage. No website implementation or deployment yet.

No live restart, deployment or database changes. Old frontend must not be deployed as the new Mini App; configure the final URL only after site acceptance. Old branch audit: 11 divergent refs; retain until verified safe to archive/delete.

Phase 3: remove retired Telegram handlers, season creation, prize payment command, ranking jobs and administrative reward/export/donation UI; retain legacy storage/compatibility tests pending adapter removal. Profile now shows membership instead of points/rank. CI must pass before import.

Phase 4: runtime HTTP now serves only health, retirement response and transitional media; retired website/auth/CMS and payment endpoints cannot be reached. Removed continuous token price refresh and payment notification jobs from startup. The one-time entry-price worker remains for existing Call semantics, until canonical Call commands replace it. Broadcast history is independent of the prize repository. Old domain code and its regression coverage are transitional, not new-product scope. CI executes every Python test and reports all failures.

## Target single-command architecture (proposed, not implemented)

Destination: website repo root with `src/` (Next.js), `bot/` (Python package), `contracts/` (versioned API/events), `compose.yaml` and shared CI. Run `docker compose up --build` after configuring local secrets; optional native `npm run dev:all` later. One orchestration command, two independent processes, restart policies, healthchecks, separate logs and volumes. Site publishes HTTP; bot polls Telegram and uses private network only. No shared SQLite files or bot tokens. Website owns user identity/entitlements, editorial content, Calls/results; bot owns Telegram delivery/opt-out/outbox. Authenticated commands and durable events with stable IDs, deduplication, retries and current entitlement recheck. Never start two polling instances on the same token. Do not copy transitional API/storage into final runtime until adapters and exact-head tests are green. The source repo stays available for rollback/reference; no archive, live deployment or website changes in this commit.

P0 refinement: removed ranking/score copy from active feed, result buttons, result notices and admin help. Caller hub and result changes restricted to authorized superadmins; stale callbacks denied. Legacy result transaction points retained solely for adapter compatibility until the canonical website Call service replaces them. Regression baseline 47c0e92: all 44 test files passed.

P0: retired scoring side effects in Call-result transactions. The result and outbox remain atomic; identical retries do not create duplicate events. Old points columns/payload fields stay compatible at zero for new/changed results; existing user profiles are not rewritten. Regression tests cover outbox rollback, concurrent submissions, corrections and invalid result keys. Legacy ranking/reporting modules still exist for isolated transitional tests, not product runtime.

P0 cleanup: payment/signature services, prize/reward/donation repositories, obsolete score engine, reward formatters, and payment-only tests/tools removed. Fresh bot databases no longer create retired payment/prize/reward tables. No DROP statements or existing-data migration. Runtime regression still checks retired payment URL returns 404 even with a legacy secret. Operations diagnostics no longer reference payment. Exact-head pre-change CI was green on both repositories (bot e768a30, website 1e7e786).

P0: removed automatic entry quote and per-token price feed modules, the scheduled entry alert, fresh quote-job schema and health metrics. Explicit entry terms and VIP redaction preserved, no invented price and no wait before announcements. Existing database files are untouched; no DROP or migration. Price-only tests replaced with manual-term and privacy regression; other security and delivery tests preserved.
