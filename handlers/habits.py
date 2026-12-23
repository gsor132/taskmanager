from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from callbacks import HabitCb, HabitListCb
from config import MAX_BATCH_ITEMS, MAX_HABITS_PER_USER, SAFE_MESSAGE_LEN, today
from db import count_user_entities, create_habits_batch, delete_habit, toggle_habit_mark
from states import AddHabit
from utils import esc, join_lines_safely, parse_items
from views import render_habits_list

router = Router(name="habits")


async def add_habits_from_text(message: Message, text: str) -> None:
    if not message.from_user:
        return

    items = parse_items(text)
    if not items:
        await message.answer("Не получилось распознать привычки. Проверьте формат.")
        return

    counts = await count_user_entities(message.from_user.id, today())
    remaining = max(0, MAX_HABITS_PER_USER - counts["habits_total"])
    if remaining == 0:
        await message.answer(f"⚠️ Достигнут лимит привычек ({MAX_HABITS_PER_USER}).")
        return

    truncated = False
    max_add = min(MAX_BATCH_ITEMS, remaining)
    if len(items) > max_add:
        items = items[:max_add]
        truncated = True

    await create_habits_batch(message.from_user.id, items)

    preview_limit = 25
    lines = [f"{i}. {esc(name)}" for i, name in enumerate(items[:preview_limit], 1)]
    if len(items) > preview_limit:
        lines.append(f"<i>…и ещё {len(items) - preview_limit} привычек</i>")
    footer = (
        f"⚠️ <i>Добавлено не более {max_add} привычек (общий лимит: {MAX_HABITS_PER_USER}).</i>"
        if truncated
        else ""
    )

    await message.answer(
        join_lines_safely(lines, header="🔥 Добавлено:", footer=footer, max_len=SAFE_MESSAGE_LEN)
    )


@router.message(Command("habit"))
async def cmd_habit(msg: Message, state: FSMContext) -> None:
    await state.clear()

    parts = (msg.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""

    if payload:
        await add_habits_from_text(msg, payload)
        return

    await state.set_state(AddHabit.waiting_name)
    await msg.answer(
        "🌱 Отправьте одну или несколько привычек через <code>;</code> или с новой строки."
    )


@router.message(Command("habits"))
async def cmd_habits(msg: Message, state: FSMContext) -> None:
    await state.clear()
    if not msg.from_user:
        return
    await render_habits_list(msg, msg.from_user.id, edit=False)


@router.message(AddHabit.waiting_name)
async def add_habit_name(msg: Message, state: FSMContext) -> None:
    text = msg.text or ""

    if not parse_items(text):
        await msg.answer("Название не может быть пустым. Попробуйте ещё раз или /cancel.")
        return

    await add_habits_from_text(msg, text)
    await state.clear()


@router.callback_query(HabitListCb.filter())
async def habit_list_callbacks(
    cb: CallbackQuery,
    callback_data: HabitListCb,
    state: FSMContext,
) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    if callback_data.action == "refresh":
        await cb.answer("Обновлено")
    else:
        await cb.answer()

    await render_habits_list(
        cb.message,
        cb.from_user.id,
        edit=True,
        page=callback_data.page,
        delete_mode=bool(callback_data.delete_mode),
    )


@router.callback_query(HabitCb.filter())
async def habit_callbacks(
    cb: CallbackQuery,
    callback_data: HabitCb,
    state: FSMContext,
) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    user_id = cb.from_user.id

    if callback_data.action == "toggle":
        ok = await toggle_habit_mark(user_id, callback_data.habit_id, today())
        if not ok:
            await cb.answer("Привычка не найдена")
            return
        await cb.answer("Обновлено")
        await render_habits_list(
            cb.message,
            user_id,
            edit=True,
            page=callback_data.page,
            delete_mode=False,
        )
        return

    if callback_data.action == "del":
        deleted = await delete_habit(user_id, callback_data.habit_id)
        if not deleted:
            await cb.answer("Привычка не найдена")
            return
        await cb.answer("Привычка удалена")
        await render_habits_list(
            cb.message,
            user_id,
            edit=True,
            page=callback_data.page,
            delete_mode=True,
        )
        return


# Поддержка старых inline-кнопок привычек на случай старых сообщений в чате
@router.callback_query(
    F.data.startswith("habit:") | F.data.in_({"refresh_habits", "close_habits"})
)
async def legacy_habit_callbacks(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    if cb.data == "close_habits":
        await cb.answer()
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
        return

    await cb.answer("Клавиатура обновлена")
    await render_habits_list(cb.message, cb.from_user.id, edit=True)
