"""Current Telegram surface policy; legacy web storage is unchanged."""
from signal_bot.services import access

RETIRED_FEATURES = frozenset({
    "bot.main.ranking", "bot.caller.prize_pool",
    "bot.ranking.leaderboard", "bot.ranking.hall_of_fame",
    "bot.ranking.my_rewards", "bot.ranking.prize_pool",
    "bot.admin.season_controls", "bot.admin.donations", "bot.admin.export",
})
SUBMISSION_FEATURE = "bot.main.submit_signal"
ADMIN_SIGNAL_FEATURES = frozenset({SUBMISSION_FEATURE, "bot.main.caller_hub", "bot.caller.my_signals", "bot.caller.report_result"})
SUBMISSION_DENIED = "ثبت سیگنال فقط برای مدیران مجاز است."


def can_submit_signal(user_id):
    return access.is_admin(user_id)
