from datetime import date

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from callbacks import ScheduleCb, StreakCb
from config import MAX_BATCH_ITEMS, MAX_SCHEDULE_ITEMS, SAFE_MESSAGE_LEN, get_webapp_url, today
from db import add_schedule_items, count_user_entities, delete_schedule_item, toggle_schedule_item
from planning import parse_schedule_payload
from states import AddSchedule
from utils import esc, is_day_in_range, join_lines_safely
from views_planner import render_habit_month, render_schedule, render_streaks

router = Router(name="planner")

PLAN_HELP = (
    "🗓 Отправьте одно или несколько дел (через <code>;</code> или с новой строки).\n"
    "Формат: <code>[дата] [ЧЧ:ММ] название</code>\n\n"
    "Примеры:\n"
    "<code>завтра 10:00 Встреча с командой\n"
    "20.12 18:30 Спортзал\n"
    "послезавтра Купить подарки\n"
    "15:00 Позвонить маме</code>\n\n"
    "Без даты — на сегодня, без времени — на весь день."
)


async def add_schedule_from_text(msg: Message, text: str) -> bool:
    today_date = date.fromisoformat(today())
    items, errors = parse_schedule_payload(text, today_date)
    if not items:
        await msg.answer("Не получилось распознать дела.\n\n" + PLAN_HELP)
        return False

    valid_items = []
    for d, t_str, title in items:
        if is_day_in_range(date.fromisoformat(d), today_date, past_days=1, future_days=730):
            valid_items.append((d, t_str, title))
        else:
            errors.append(f"{d} {title} (вне диапазона дат)")

    if not valid_items:
        await msg.answer("Не получилось распознать дела (даты вне допустимого диапазона).")
        return False

    counts = await count_user_entities(msg.from_user.id, today_date.isoformat())
    remaining = max(0, MAX_SCHEDULE_ITEMS - counts["schedule_total"])
    if remaining == 0:
        await msg.answer(f"⚠️ Достигнут лимит записей в расписании ({MAX_SCHEDULE_ITEMS}).")
        return False

    valid_items = valid_items[: min(MAX_BATCH_ITEMS, remaining)]
    await add_schedule_items(msg.from_user.id, valid_items)

    lines = [
        f"• {date.fromisoformat(d):%d.%m} <code>{t or 'весь день'}</code> {esc(title)}"
        for d, t, title in valid_items[:25]
    ]
    footer = ""
    if errors:
        footer = "⚠️ Не распознано:\n" + "\n".join(f"• {esc(e[:80])}" for e in errors[:10])
    await msg.answer(
        join_lines_safely(lines, header="✅ В расписание добавлено:", footer=footer, max_len=SAFE_MESSAGE_LEN)
    )
    return True


@router.message(Command("streak", "streaks"))
async def cmd_streak(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await render_streaks(msg, msg.from_user.id)


@router.message(Command("schedule"))
async def cmd_schedule(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await render_schedule(msg, msg.from_user.id)


@router.message(Command("plan"))
async def cmd_plan(msg: Message, state: FSMContext) -> None:
    await state.clear()
    parts = (msg.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        await add_schedule_from_text(msg, parts[1])
        return
    await state.set_state(AddSchedule.waiting_text)
    await msg.answer(PLAN_HELP)


@router.message(AddSchedule.waiting_text, ~F.text.startswith("/"))
async def plan_text(msg: Message, state: FSMContext) -> None:
    if await add_schedule_from_text(msg, msg.text or ""):
        await state.clear()
        await render_schedule(msg, msg.from_user.id)


@router.message(Command("app"))
async def cmd_app(msg: Message, state: FSMContext) -> None:
    await state.clear()
    webapp_url = get_webapp_url()
    if not webapp_url:
        await msg.answer(
            "Мини-приложение сейчас недоступно: авто-туннель не запустился и <code>WEBAPP_URL</code> не задан."
        )
        return
    await msg.answer(
        "📱 Расписание, привычки и задачи в одном окне:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть планер", web_app=WebAppInfo(url=webapp_url))
        ]]),
    )


@router.callback_query(StreakCb.filter())
async def streak_callbacks(cb: CallbackQuery, callback_data: StreakCb, state: FSMContext) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return
    await cb.answer()
    if callback_data.action == "habit":
        await render_habit_month(cb.message, cb.from_user.id, callback_data.habit_id)
    else:
        await render_streaks(cb.message, cb.from_user.id, edit=True)


@router.callback_query(ScheduleCb.filter())
async def schedule_callbacks(cb: CallbackQuery, callback_data: ScheduleCb, state: FSMContext) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    user_id = cb.from_user.id
    action = callback_data.action

    if action == "add":
        await state.set_state(AddSchedule.waiting_text)
        await cb.answer()
        await cb.message.answer(PLAN_HELP)
        return

    if action == "toggle":
        ok = await toggle_schedule_item(user_id, callback_data.item_id)
        await cb.answer("Обновлено" if ok else "Не найдено")
    elif action == "del":
        ok = await delete_schedule_item(user_id, callback_data.item_id)
        await cb.answer("Удалено" if ok else "Не найдено")
    else:
        await cb.answer()

    try:
        await render_schedule(
            cb.message, user_id, edit=True,
            offset=callback_data.offset,
            delete_mode=bool(callback_data.delete_mode),
        )
    except TelegramBadRequest:
        pass
