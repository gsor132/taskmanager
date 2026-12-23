"""Middleware для ограничения доступа, защиты от флуда и обработки RetryAfter."""
import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import ALLOWED_USER_IDS, ONLY_PRIVATE_CHATS, RATE_LIMIT_SECONDS

logger = logging.getLogger(__name__)


class AccessAndRateLimitMiddleware(BaseMiddleware):
    def __init__(
        self,
        min_interval: float = RATE_LIMIT_SECONDS,
        only_private: bool = ONLY_PRIVATE_CHATS,
        allowed_users: frozenset[int] = ALLOWED_USER_IDS,
    ) -> None:
        self.min_interval = min_interval
        self.only_private = only_private
        self.allowed_users = allowed_users
        self._last_seen: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)

        # 1. Фильтр личных чатов (защита от злоупотребления в группах)
        if self.only_private:
            chat = None
            if isinstance(event, Message):
                chat = event.chat
            elif isinstance(event, CallbackQuery) and event.message:
                chat = event.message.chat
            if chat is not None and chat.type != "private":
                return None

        # 2. Белый список пользователей (если задан ALLOWED_USER_IDS)
        if self.allowed_users and user.id not in self.allowed_users:
            if isinstance(event, CallbackQuery):
                await event.answer("Доступ ограничен", show_alert=False)
            elif isinstance(event, Message):
                await event.answer("⛔ Доступ к боту ограничен.")
            return None

        # 3. Простой per-user rate limit
        now = time.monotonic()
        if self.min_interval > 0:
            last = self._last_seen.get(user.id, 0.0)
            if now - last < self.min_interval:
                if isinstance(event, CallbackQuery):
                    await event.answer("Слишком часто, подождите секунду")
                return None
            self._last_seen[user.id] = now

        # Периодическая очистка словаря, чтобы не рос бесконечно
        if len(self._last_seen) > 10000:
            cutoff = now - 60.0
            self._last_seen = {uid: ts for uid, ts in self._last_seen.items() if ts >= cutoff}

        # 4. Безопасная обработка TelegramRetryAfter (429)
        try:
            return await handler(event, data)
        except TelegramRetryAfter as exc:
            wait_sec = min(float(exc.retry_after), 5.0)
            logger.warning("TelegramRetryAfter: sleeping %.1fs", wait_sec)
            await asyncio.sleep(wait_sec)
            return await handler(event, data)


class SimpleCooldown:
    """In-memory cooldown по user_id для дорогих операций (голос, ИИ)."""

    def __init__(self, interval_seconds: float) -> None:
        self.interval = interval_seconds
        self._last: dict[int, float] = {}

    def check_and_touch(self, user_id: int) -> float:
        """
        Возвращает 0.0, если действие разрешено (и обновляет метку времени),
        либо оставшееся число секунд ожидания.
        """
        now = time.monotonic()
        last = self._last.get(user_id, 0.0)
        elapsed = now - last
        if self.interval > 0 and elapsed < self.interval:
            return self.interval - elapsed
        self._last[user_id] = now
        if len(self._last) > 5000:
            cutoff = now - max(60.0, self.interval * 2)
            self._last = {uid: ts for uid, ts in self._last.items() if ts >= cutoff}
        return 0.0
