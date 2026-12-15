# Telegram cleanup — phase 1

- Telegram is the notification and authorized signal surface. The replacement public website/Mini App is a separate project; no website feature is added here.
- Ranking, prize pool, rewards, season controls and automated ranking announcements are retired from Telegram. Historical data, points computation and legacy web/API storage stay intact until migration is verified.
- Only existing superadmins (ADMIN_IDS) may submit new signals via Telegram. VIP helpers retain review access; other users cannot submit via buttons, commands, photo captions or stale forms. The legacy web app is not changed in this phase.
- Keep notification outbox, users, VIP, signal/result synchronization and operational diagnostics. No database reset or live deployment.
- Next: agree on remaining menu and cross-service integration contract before replacing the legacy Mini App URL.

Repository audit: 11 feature branches diverge from main. Retain them until patch-equivalence or archive review proves deletion is safe. No open PRs at audit time.
