import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web

from config import (
    BOT_PROXY,
    WEBAPP_HOST,
    WEBAPP_PORT,
    WEBAPP_TUNNEL,
    get_bot_token,
    get_webapp_url,
    set_webapp_url,
)
from db import init_db
from handlers import setup_routers
from middlewares import AccessAndRateLimitMiddleware
from tunnel import TunnelManager
from webapp import create_web_app


def create_bot(token: str | None = None) -> Bot:
    session = AiohttpSession(proxy=BOT_PROXY) if BOT_PROXY else None
    return Bot(
        token=token or get_bot_token(),
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    guard = AccessAndRateLimitMiddleware()
    dp.message.outer_middleware(guard)
    dp.callback_query.outer_middleware(guard)
    dp.include_router(setup_routers())
    return dp


async def start_web_server(token: str) -> web.AppRunner | None:
    if not WEBAPP_PORT:
        return None
    runner = web.AppRunner(create_web_app(token))
    await runner.setup()
    await web.TCPSite(runner, WEBAPP_HOST, WEBAPP_PORT).start()
    logging.info("Mini app server on http://%s:%s", WEBAPP_HOST, WEBAPP_PORT)
    return runner


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    await init_db()
    token = get_bot_token()
    bot = create_bot(token)
    dp = create_dispatcher()
    runner = await start_web_server(token)

    tunnel: TunnelManager | None = None
    webapp_url = get_webapp_url()
    if runner and not webapp_url:
        tunnel = TunnelManager(WEBAPP_PORT, mode=WEBAPP_TUNNEL)
        webapp_url = await tunnel.start()
        if webapp_url:
            set_webapp_url(webapp_url)
            logging.info("Mini app public URL: %s", webapp_url)

    if webapp_url:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Планер", web_app=WebAppInfo(url=webapp_url))
            )
        except Exception as exc:  # не критично для работы бота
            logging.warning("Не удалось установить кнопку меню: %s", exc)

    logging.info("Bot started")
    try:
        await dp.start_polling(bot)
    finally:
        if tunnel:
            await tunnel.stop()
        if runner:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
