"""Telegram webhook transport for the Azure runtime."""
import asyncio
import logging
import os
import re
import signal
from urllib.parse import urlsplit

from aiohttp import web
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application


async def run_webhook(dp, bot):
    url = os.environ.get('NEBULA_WEBHOOK_URL', '')
    secret = os.environ.get('NEBULA_WEBHOOK_SECRET', '')
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.path != '/telegram/webhook' or parsed.query or parsed.fragment:
        raise ValueError('NEBULA_WEBHOOK_URL must be a public HTTPS URL ending in /telegram/webhook')
    if not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', secret):
        raise ValueError('Configure NEBULA_WEBHOOK_SECRET (32-256 URL-safe characters)')
    app = web.Application(client_max_size=4 * 1024 * 1024)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret,
                         handle_in_background=False).register(app, path='/telegram/webhook')
    setup_application(app, dp, bot=bot)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=60)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await runner.setup()
        await web.TCPSite(runner, '127.0.0.1', int(os.getenv('NEBULA_WEBHOOK_PORT', '8781'))).start()
        await bot.set_webhook(url=url, secret_token=secret,
                              allowed_updates=dp.resolve_used_update_types(),
                              drop_pending_updates=False, max_connections=10)
        logging.info('Telegram webhook registered; polling disabled')
        await stop.wait()
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)
        await runner.cleanup()
