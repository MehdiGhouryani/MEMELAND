"""Minimal internal bot HTTP service; old web and payment APIs are retired."""
import logging

from aiohttp import web

from signal_bot.config import settings
from signal_bot.site import routes as site_routes


def create_web_app(bot) -> web.Application:
    app = web.Application(client_max_size=1024 * 1024)
    app["telegram_bot"] = bot
    site_routes.register_runtime(app)
    return app


async def start_web_server(bot):
    runner = web.AppRunner(create_web_app(bot))
    await runner.setup()
    try:
        listener = web.TCPSite(runner, settings.IPN_WEBHOOK_HOST, settings.IPN_WEBHOOK_PORT)
        await listener.start()
    except BaseException:
        await runner.cleanup()
        raise
    logging.info("Bot HTTP ready: host=%s port=%s", settings.IPN_WEBHOOK_HOST, settings.IPN_WEBHOOK_PORT)
    return runner
