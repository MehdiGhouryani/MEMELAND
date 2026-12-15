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
