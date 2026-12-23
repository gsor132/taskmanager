from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ai_service import AIConfigError, AIServiceError, split_task_with_ai
from callbacks import AiSplitCb, SubtaskCb, TaskCb, TaskListCb
from config import (
    AI_DAILY_LIMIT,
    AI_RATE_LIMIT_SECONDS,
    MAX_BATCH_ITEMS,
    MAX_SUBTASKS_PER_TASK,
    MAX_TASKS_PER_DAY,
    SAFE_MESSAGE_LEN,
    today,
)
from db import (
    add_subtasks_to_task,
    consume_ai_quota,
    count_subtasks,
    count_user_entities,
    create_tasks_batch,
    delete_subtask,
    delete_task,
    fetch_task_with_subtasks,
    set_all_subtasks_status,
    task_exists,
    toggle_subtask_status,
    toggle_task_status,
)
from middlewares import SimpleCooldown
from states import AddSubtask, AddTask, AiSplitTask
from utils import esc, join_lines_safely, parse_items, parse_tasks_payload
from views import build_task_card, render_task_card, render_tasks_list

router = Router(name="tasks")
_ai_split_cooldown = SimpleCooldown(AI_RATE_LIMIT_SECONDS)


async def add_tasks_from_text(message: Message, text: str) -> None:
    if not message.from_user:
        return

    items = parse_tasks_payload(text)
    if not items:
        await message.answer("Не получилось распознать задачи. Проверьте формат.")
        return

    day = today()
    counts = await count_user_entities(message.from_user.id, day)
    remaining = max(0, MAX_TASKS_PER_DAY - counts["tasks_today"])
    if remaining == 0:
        await message.answer(f"⚠️ Достигнут дневной лимит задач ({MAX_TASKS_PER_DAY}).")
        return

    truncated_tasks = False
    max_add = min(MAX_BATCH_ITEMS, remaining)
    if len(items) > max_add:
        items = items[:max_add]
        truncated_tasks = True

    cleaned_items: list[tuple[str, list[str]]] = []
    for title, subtasks in items:
        cleaned_items.append((title, subtasks[:MAX_SUBTASKS_PER_TASK]))

    await create_tasks_batch(message.from_user.id, day, cleaned_items)

    preview_limit = 25
    lines: list[str] = []
    for i, (title, subtasks) in enumerate(cleaned_items[:preview_limit], 1):
        if subtasks:
            lines.append(f"{i}. {esc(title)} <code>+{len(subtasks)} подзадач(и)</code>")
        else:
            lines.append(f"{i}. {esc(title)}")

    if len(cleaned_items) > preview_limit:
        lines.append(f"<i>…и ещё {len(cleaned_items) - preview_limit} задач(и)</i>")

    footer = (
        f"⚠️ <i>За один раз добавлено не более {max_add} задач (лимит на день: {MAX_TASKS_PER_DAY}).</i>"
        if truncated_tasks
        else ""
    )

    await message.answer(
        join_lines_safely(lines, header="✅ Добавлено:", footer=footer, max_len=SAFE_MESSAGE_LEN)
    )


@router.message(Command("add"))
async def cmd_add(msg: Message, state: FSMContext) -> None:
    await state.clear()

    parts = (msg.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""

    if payload:
        await add_tasks_from_text(msg, payload)
        return

    await state.set_state(AddTask.waiting_title)
    await msg.answer(
        "✏️ Отправьте одну или несколько задач.\n"
        "Можно через <code>;</code> или с новой строки.\n"
        "Для подзадач используйте формат:\n"
        "<code>Задача | подзадача 1; подзадача 2</code>"
    )


@router.message(Command("tasks"))
async def cmd_tasks(msg: Message, state: FSMContext) -> None:
    await state.clear()
    if not msg.from_user:
        return
    await render_tasks_list(msg, msg.from_user.id, edit=False)


@router.message(AddTask.waiting_title)
async def add_task_title(msg: Message, state: FSMContext) -> None:
    text = msg.text or ""

    if not parse_tasks_payload(text):
        await msg.answer("Название не может быть пустым. Попробуйте ещё раз или /cancel.")
        return

    await add_tasks_from_text(msg, text)
    await state.clear()


@router.message(AddSubtask.waiting_text)
async def add_subtask_text(msg: Message, state: FSMContext) -> None:
    if not msg.from_user:
        return

    data = await state.get_data()
    task_id = data.get("task_id")

    if not task_id:
        await state.clear()
        return

    items = parse_items(msg.text or "")
    if not items:
        await msg.answer("Нужно ввести хотя бы одну подзадачу (или /cancel).")
        return

    items = items[:MAX_BATCH_ITEMS]
    current_subs = await count_subtasks(task_id)
    remaining = max(0, MAX_SUBTASKS_PER_TASK - current_subs)
    if remaining == 0:
        await state.clear()
        await msg.answer(f"⚠️ Достигнут лимит подзадач на задачу ({MAX_SUBTASKS_PER_TASK}).")
        return
    items = items[:remaining]

    added = await add_subtasks_to_task(msg.from_user.id, task_id, items)
    await state.clear()

    if not added:
        await msg.answer("Задача не найдена.")
        return

    text, kb = await build_task_card(msg.from_user.id, task_id)
    if not text:
        await msg.answer("Задача не найдена.")
        return

    chat_id = data.get("card_chat_id") or msg.chat.id
    card_message_id = data.get("card_message_id")

    edited = False
    if card_message_id:
        try:
            await msg.bot.edit_message_text(
                text,
                chat_id=chat_id,
                message_id=card_message_id,
                reply_markup=kb,
            )
            edited = True
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                edited = True

    if not edited:
        await msg.answer(text, reply_markup=kb)

    for message_id in (data.get("prompt_message_id"), msg.message_id):
        if message_id:
            try:
                await msg.bot.delete_message(msg.chat.id, message_id)
            except TelegramBadRequest:
                pass


@router.callback_query(TaskListCb.filter())
async def task_list_callbacks(
    cb: CallbackQuery,
    callback_data: TaskListCb,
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

    await render_tasks_list(
        cb.message,
        cb.from_user.id,
        edit=True,
        page=callback_data.page,
    )


@router.callback_query(TaskCb.filter())
async def task_callbacks(
    cb: CallbackQuery,
    callback_data: TaskCb,
    state: FSMContext,
) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    user_id = cb.from_user.id
    task_id = callback_data.task_id
    action = callback_data.action

    if action in ("toggle", "toggle_card"):
        status = await toggle_task_status(user_id, task_id)
        if status == "not_found":
            await cb.answer("Задача не найдена")
            return
        if status == "has_subtasks":
            await cb.answer("У задачи есть подзадачи")
            await render_task_card(cb.message, user_id, task_id, edit=True)
            return

        await cb.answer("Обновлено")
        if action == "toggle":
            await render_tasks_list(
                cb.message,
                user_id,
                edit=True,
                page=callback_data.page,
            )
        else:
            await render_task_card(cb.message, user_id, task_id, edit=True)
        return

    if action == "open":
        await cb.answer()
        await render_task_card(
            cb.message,
            user_id,
            task_id,
            edit=True,
            sub_page=callback_data.page,
            delete_sub_mode=False,
        )
        return

    if action == "sub_del_mode":
        await cb.answer()
        await render_task_card(
            cb.message,
            user_id,
            task_id,
            edit=True,
            sub_page=callback_data.page,
            delete_sub_mode=True,
        )
        return

    if action == "del":
        deleted = await delete_task(user_id, task_id)
        if not deleted:
            await cb.answer("Задача не найдена")
            return
        await cb.answer("Задача удалена")
        await render_tasks_list(cb.message, user_id, edit=True)
        return

    if action in ("all_done", "all_reset"):
        done_val = 1 if action == "all_done" else 0
        ok = await set_all_subtasks_status(user_id, task_id, done_val)
        if not ok:
            await cb.answer("Задача не найдена")
            return
        await cb.answer("Обновлено")
        await render_task_card(
            cb.message,
            user_id,
            task_id,
            edit=True,
            sub_page=callback_data.page,
        )
        return

    if action == "sub_add":
        if not await task_exists(user_id, task_id):
            await cb.answer("Задача не найдена")
            return

        prompt = await cb.message.answer(
            "📝 Отправьте одну или несколько подзадач через <code>;</code> или с новой строки."
        )
        await state.update_data(
            task_id=task_id,
            card_chat_id=cb.message.chat.id,
            card_message_id=cb.message.message_id,
            prompt_message_id=prompt.message_id,
        )
        await state.set_state(AddSubtask.waiting_text)
        await cb.answer()
        return

    if action == "ai_split":
        await _start_ai_split(cb, state, user_id, task_id)
        return


@router.callback_query(SubtaskCb.filter())
async def subtask_callbacks(
    cb: CallbackQuery,
    callback_data: SubtaskCb,
    state: FSMContext,
) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    user_id = cb.from_user.id

    if callback_data.action == "toggle":
        task_id = await toggle_subtask_status(user_id, callback_data.sub_id)
        if task_id is None:
            await cb.answer("Подзадача не найдена")
            return
        await cb.answer("Обновлено")
        await render_task_card(
            cb.message,
            user_id,
            task_id,
            edit=True,
            sub_page=callback_data.page,
        )
        return

    if callback_data.action == "del":
        task_id = await delete_subtask(user_id, callback_data.sub_id)
        if task_id is None:
            await cb.answer("Подзадача не найдена")
            return
        await cb.answer("Подзадача удалена")
        await render_task_card(
            cb.message,
            user_id,
            task_id,
            edit=True,
            sub_page=callback_data.page,
            delete_sub_mode=True,
        )
        return


# Поддержка старых inline-кнопок на случай уже отправленных в чат сообщений
@router.callback_query(
    F.data.startswith(
        (
            "toggle:",
            "toggle_card:",
            "task_open:",
            "sub_toggle:",
            "sub_all_done:",
            "sub_all_reset:",
            "sub_add:",
        )
    )
    | F.data.in_({"refresh_tasks", "back_tasks", "close_tasks"})
)
async def legacy_task_callbacks(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if not cb.message:
        await cb.answer()
        return

    if cb.data == "close_tasks":
        await cb.answer()
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
        return

    await cb.answer("Клавиатура обновлена")
    await render_tasks_list(cb.message, cb.from_user.id, edit=True)


async def _start_ai_split(
    cb: CallbackQuery,
    state: FSMContext,
    user_id: int,
    task_id: int,
    preview_message: Message | None = None,
) -> None:
    task, subtasks = await fetch_task_with_subtasks(user_id, task_id)
    if not task:
        await cb.answer("Задача не найдена")
        return

    wait = _ai_split_cooldown.check_and_touch(user_id)
    if wait > 0:
        await cb.answer(f"Подождите {int(wait) + 1} сек перед новым запросом")
        return

    if not await consume_ai_quota(user_id, today(), AI_DAILY_LIMIT):
        await cb.answer(f"Достигнут дневной лимит ИИ ({AI_DAILY_LIMIT})")
        return

    await cb.answer("⏳ Генерирую подзадачи…")
    existing_titles = [sub_title for _, sub_title, _ in subtasks]
    try:
        proposed = await split_task_with_ai(task[0], existing_titles)
    except (AIConfigError, AIServiceError) as exc:
        await cb.message.answer(f"⚠️ {esc(str(exc))}")
        return

    await state.set_state(AiSplitTask.confirming)
    await state.update_data(
        ai_task_id=task_id,
        ai_subtasks=proposed,
        card_chat_id=cb.message.chat.id,
        card_message_id=cb.message.message_id,
    )

    lines = [
        f"✨ <b>Предложенные подзадачи для:</b> {esc(task[0])}",
        "",
        *[f"{i}. {esc(item)}" for i, item in enumerate(proposed, 1)],
    ]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Добавить",
                    callback_data=AiSplitCb(action="apply", task_id=task_id).pack(),
                ),
                InlineKeyboardButton(
                    text="🔄 Другой вариант",
                    callback_data=AiSplitCb(action="regen", task_id=task_id).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=AiSplitCb(action="cancel", task_id=task_id).pack(),
                )
            ],
        ]
    )

    if preview_message is not None:
        try:
            await preview_message.edit_text("\n".join(lines), reply_markup=kb)
            return
        except TelegramBadRequest:
            pass
    await cb.message.answer("\n".join(lines), reply_markup=kb)


@router.callback_query(AiSplitCb.filter())
async def ai_split_callbacks(
    cb: CallbackQuery,
    callback_data: AiSplitCb,
    state: FSMContext,
) -> None:
    if not cb.message:
        await cb.answer()
        return

    user_id = cb.from_user.id
    task_id = callback_data.task_id
    action = callback_data.action

    if action == "cancel":
        await state.clear()
        await cb.answer("Отменено")
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
        return

    if action == "regen":
        await _start_ai_split(cb, state, user_id, task_id, preview_message=cb.message)
        return

    if action == "apply":
        data = await state.get_data()
        proposed = data.get("ai_subtasks") or []
        saved_task_id = data.get("ai_task_id")
        if saved_task_id != task_id or not proposed:
            await state.clear()
            await cb.answer("Черновик устарел, нажмите «✨ Разбить ИИ» снова")
            return

        added = await add_subtasks_to_task(user_id, task_id, proposed)
        await state.clear()
        if not added:
            await cb.answer("Задача не найдена")
            return

        await cb.answer("Подзадачи добавлены")
        card_chat_id = data.get("card_chat_id")
        card_message_id = data.get("card_message_id")
        if card_chat_id and card_message_id:
            text, kb = await build_task_card(user_id, task_id)
            if text:
                try:
                    await cb.bot.edit_message_text(
                        text,
                        chat_id=card_chat_id,
                        message_id=card_message_id,
                        reply_markup=kb,
                    )
                except TelegramBadRequest:
                    pass
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
