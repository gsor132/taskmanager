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


def utf16_len(text: str) -> int:
    """Длина строки в единицах UTF-16 (именно так её считает Telegram Bot API)."""
    return len(text.encode("utf-16-le")) // 2


def join_lines_safely(
    lines: list[str],
    header: str = "",
    footer: str = "",
    max_len: int = 3800,
    ellipsis: str = "<i>…(список сокращён)</i>",
) -> str:
    """
    Собирает сообщение из готовых HTML-строк, не разрезая ни одну строку/тег,
    и гарантирует, что итоговая длина в UTF-16 не превысит max_len.
    """
    reserve = (utf16_len(header) + 1 if header else 0) + (utf16_len(footer) + 1 if footer else 0)
    ellipsis_cost = utf16_len(ellipsis) + 1
    budget = max(0, max_len - reserve)

    chosen: list[str] = []
    used = 0
    truncated = False

    for line in lines:
        cost = utf16_len(line) + (1 if chosen else 0)
        if used + cost > budget:
            truncated = True
            break
        chosen.append(line)
        used += cost

    if truncated:
        while chosen and used + ellipsis_cost > budget:
            removed = chosen.pop()
            used -= utf16_len(removed) + (1 if chosen else 0)
        if utf16_len(ellipsis) <= budget:
            chosen.append(ellipsis)

    parts = [p for p in (header, "\n".join(chosen), footer) if p]
    return "\n".join(parts)


def is_day_in_range(target, base, past_days: int = 365, future_days: int = 730) -> bool:
    """Проверяет, что дата находится в разумном диапазоне относительно base."""
    delta = (target - base).days
    return -past_days <= delta <= future_days
