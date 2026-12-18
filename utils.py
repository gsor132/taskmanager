import html
import logging
import re

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

from config import MAX_ITEM_LENGTH

logger = logging.getLogger(__name__)


def esc(value: str | None) -> str:
    return html.escape(value or "")


def truncate(value: str, limit: int = MAX_ITEM_LENGTH) -> str:
    value = value.strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def progress_bar(pct: int, length: int = 10) -> str:
    pct = max(0, min(100, pct))
    filled = int(pct / 100 * length)
    return "█" * filled + "░" * (length - filled)


def parse_items(text: str | None) -> list[str]:
    """
    Разбивает текст по переносам строк и точке с запятой.
    Пример:
    "дело 1; дело 2" -> ["дело 1", "дело 2"]
    """
    if not text:
        return []
    return [
        truncate(item)
        for item in re.split(r"[\n;]+", text)
        if item.strip()
    ]


def parse_tasks_payload(text: str | None) -> list[tuple[str, list[str]]]:
    """
    Разбирает задачи.

    Обычные задачи:
    - через ;
    - или с новой строки

    Задачи с подзадачами:
    - каждая задача с новой строки
    - внутри строки формат:
      Название задачи | подзадача 1; подзадача 2; подзадача 3
    """
    if not text:
        return []

    if "|" in text:
        raw_lines = [line.strip() for line in text.splitlines() if line.strip()]
    else:
        raw_lines = [item.strip() for item in re.split(r"[\n;]+", text) if item.strip()]

    result: list[tuple[str, list[str]]] = []

    for line in raw_lines:
        if "|" in line:
            title_part, subtasks_part = line.split("|", 1)
            title = truncate(title_part)
            subtasks = parse_items(subtasks_part)
            if title:
                result.append((title, subtasks))
        else:
            title = truncate(line)
            if title:
                result.append((title, []))

    return result


async def edit_or_send(
    message: Message,
    text: str,
    reply_markup=None,
    edit: bool = False,
    parse_mode: str | None = "HTML",
) -> None:
    """
    Если edit=True — пытается отредактировать сообщение.
    Если сообщение нельзя отредактировать — отправляет новое.
    """
    try:
        if edit:
            await message.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
        else:
            await message.answer(text, parse_mode=parse_mode, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        err = str(exc).lower()

        if "message is not modified" in err:
            return

        if edit and any(
            phrase in err
            for phrase in (
                "message can't be edited",
                "message to edit not found",
                "there is no text in the message to edit",
            )
        ):
            try:
                await message.delete()
            except TelegramBadRequest:
                pass

            await message.answer(text, parse_mode=parse_mode, reply_markup=reply_markup)
            return

        logger.warning("TelegramBadRequest in edit_or_send (edit=%s): %s", edit, exc)
        raise
