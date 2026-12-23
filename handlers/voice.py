from datetime import date
from io import BytesIO

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ai_service import (
    AIConfigError,
    AIServiceError,
    find_best_match,
    process_voice_command,
)
from callbacks import VoiceUndoCb
from config import (
    AI_DAILY_LIMIT,
    AI_RATE_LIMIT_SECONDS,
    MAX_SCHEDULE_ITEMS,
    MAX_TASKS_PER_DAY,
    SAFE_MESSAGE_LEN,
    VOICE_MAX_DURATION,
    VOICE_MAX_FILE_SIZE,
    today,
)
from db import (
    add_schedule_items,
    consume_ai_quota,
    count_user_entities,
    create_tasks_batch_returning_ids,
    delete_schedule_by_ids,
    delete_tasks_by_ids,
    fetch_day_progress,
    fetch_habits_with_marks,
    fetch_tasks_for_day,
    toggle_habit_mark,
    toggle_task_status,
)
from middlewares import SimpleCooldown
from planning import WEEKDAYS_SHORT
from utils import esc, join_lines_safely, progress_bar
from views import render_habits_list, render_tasks_list
from views_planner import render_schedule

router = Router(name="voice")
_voice_cooldown = SimpleCooldown(AI_RATE_LIMIT_SECONDS)


def _undo_markup(kind: str, ids: list[int]) -> InlineKeyboardMarkup | None:
    if not ids:
        return None
    ids_str = ",".join(str(i) for i in ids)
    cb = VoiceUndoCb(kind=kind, ids=ids_str).pack()
    if len(cb.encode("utf-8")) > 64:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="↩️ Отменить", callback_data=cb)]
        ]
    )


@router.message(F.voice)
async def handle_voice_command(msg: Message, state: FSMContext) -> None:
    if not msg.from_user or not msg.voice:
        return

    if msg.voice.duration > VOICE_MAX_DURATION:
        await msg.answer(
            f"⚠️ Голосовое сообщение слишком длинное ({msg.voice.duration} сек). "
            f"Максимум — {VOICE_MAX_DURATION} сек."
        )
        return

    if msg.voice.file_size and msg.voice.file_size > VOICE_MAX_FILE_SIZE:
        await msg.answer("⚠️ Файл голосового сообщения слишком большой (максимум 2 МБ).")
        return

    user_id = msg.from_user.id
    wait = _voice_cooldown.check_and_touch(user_id)
    if wait > 0:
        await msg.answer(f"⏳ Подождите {int(wait) + 1} сек перед следующим голосовым.")
        return

    day = today()
    if not await consume_ai_quota(user_id, day, AI_DAILY_LIMIT):
        await msg.answer(f"⚠️ Достигнут дневной лимит ИИ-запросов ({AI_DAILY_LIMIT}).")
        return

    await state.clear()
    await msg.bot.send_chat_action(msg.chat.id, "typing")

    buf = BytesIO()
    await msg.bot.download(msg.voice, destination=buf)
    audio_bytes = buf.getvalue()

    t_date = date.fromisoformat(day)
    weekday_name = WEEKDAYS_SHORT[t_date.weekday()]

    task_rows, _ = await fetch_tasks_for_day(user_id, day)
    habit_rows, _ = await fetch_habits_with_marks(user_id, day)

    try:
        transcript, intent = await process_voice_command(
            audio_bytes=audio_bytes,
            current_day=day,
            weekday_name=weekday_name,
            tasks=[r[1] for r in task_rows],
            habits=[r[1] for r in habit_rows],
        )
    except (AIConfigError, AIServiceError) as exc:
        await msg.answer(f"⚠️ {esc(str(exc))}")
        return

    header = f"🎙 <i>«{esc(transcript)}»</i>\n\n"
    action = intent.action

    if action == "add_tasks" and intent.tasks:
        counts = await count_user_entities(user_id, day)
        remaining = max(0, MAX_TASKS_PER_DAY - counts["tasks_today"])
        if remaining == 0:
            await msg.answer(header + f"⚠️ Достигнут лимит задач на день ({MAX_TASKS_PER_DAY}).")
            return
        payload = [(t.title, t.subtasks) for t in intent.tasks[:remaining]]
        ids = await create_tasks_batch_returning_ids(user_id, day, payload)
        lines = []
        for i, (title, subs) in enumerate(payload, 1):
            if subs:
                lines.append(f"{i}. {esc(title)} <code>+{len(subs)} подзадач(и)</code>")
            else:
                lines.append(f"{i}. {esc(title)}")
        await msg.answer(
            join_lines_safely(lines, header=header + "✅ Добавлены задачи:", max_len=SAFE_MESSAGE_LEN),
            reply_markup=_undo_markup("task", ids),
        )
        return

    if action == "add_schedule" and intent.schedule:
        counts = await count_user_entities(user_id, day)
        remaining = max(0, MAX_SCHEDULE_ITEMS - counts["schedule_total"])
        if remaining == 0:
            await msg.answer(header + f"⚠️ Достигнут лимит записей в расписании ({MAX_SCHEDULE_ITEMS}).")
            return
        payload = [(s.day, s.time, s.title) for s in intent.schedule[:remaining]]
        ids = await add_schedule_items(user_id, payload)
        lines = [
            f"• {date.fromisoformat(d):%d.%m} <code>{tm or 'весь день'}</code> {esc(title)}"
            for d, tm, title in payload
        ]
        await msg.answer(
            join_lines_safely(lines, header=header + "🗓 Добавлено в расписание:", max_len=SAFE_MESSAGE_LEN),
            reply_markup=_undo_markup("sched", ids),
        )
        return

    if action == "toggle_habit" and intent.query:
        match = find_best_match(intent.query, habit_rows)
        if not match:
            await msg.answer(header + f"❓ Привычка «{esc(intent.query)}» не найдена.")
            return
        habit_id, habit_name = match
        await toggle_habit_mark(user_id, habit_id, day)
        await msg.answer(header + f"🔥 Привычка <b>{esc(habit_name)}</b> обновлена.")
        return

    if action == "toggle_task" and intent.query:
        match = find_best_match(intent.query, [(r[0], r[1]) for r in task_rows])
        if not match:
            await msg.answer(header + f"❓ Задача «{esc(intent.query)}» на сегодня не найдена.")
            return
        task_id, task_name = match
        status = await toggle_task_status(user_id, task_id)
        if status == "has_subtasks":
            await msg.answer(
                header + f"🧩 У задачи <b>{esc(task_name)}</b> есть подзадачи — отмечайте их в /tasks."
            )
        else:
            await msg.answer(header + f"✅ Задача <b>{esc(task_name)}</b> обновлена.")
        return

    if action == "show_tasks":
        await msg.answer(header + "Открываю задачи:")
        await render_tasks_list(msg, user_id, edit=False)
        return

    if action == "show_schedule":
        await msg.answer(header + "Открываю расписание:")
        await render_schedule(msg, user_id, edit=False)
        return

    if action == "show_habits":
        await msg.answer(header + "Открываю привычки:")
        await render_habits_list(msg, user_id, edit=False)
        return

    if action == "show_progress":
        total, done, sub_total, sub_done, h_total, h_done = await fetch_day_progress(user_id, day)
        pct = int(done / total * 100) if total else 0
        sub_pct = int(sub_done / sub_total * 100) if sub_total else 0
        await msg.answer(
            header
            + f"📊 <b>Прогресс на {day}</b>\n\n"
            f"Задачи: <b>{done}/{total}</b>\n<code>{progress_bar(pct)}</code> {pct}%\n\n"
            f"Подзадачи: <b>{sub_done}/{sub_total}</b>\n<code>{progress_bar(sub_pct)}</code> {sub_pct}%\n\n"
            f"Привычки: <b>{h_done}/{h_total}</b> отмечено"
        )
        return

    reply = intent.reply or "Не удалось понять команду. Попробуйте сказать, например: «Добавь задачу купить хлеб» или «Запланируй завтра на 10:00 встречу»."
    await msg.answer(header + f"❓ {esc(reply)}")


@router.callback_query(VoiceUndoCb.filter())
async def voice_undo_callback(
    cb: CallbackQuery,
    callback_data: VoiceUndoCb,
) -> None:
    if not cb.message:
        await cb.answer()
        return

    try:
        ids = [int(x) for x in callback_data.ids.split(",") if x]
    except ValueError:
        await cb.answer("Некорректные данные")
        return

    user_id = cb.from_user.id
    if callback_data.kind == "task":
        removed = await delete_tasks_by_ids(user_id, ids)
    elif callback_data.kind == "sched":
        removed = await delete_schedule_by_ids(user_id, ids)
    else:
        removed = 0

    await cb.answer("Отменено" if removed else "Уже удалено")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
