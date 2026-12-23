import math
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from callbacks import CommonCb, HabitCb, HabitListCb, SubtaskCb, TaskCb, TaskListCb
from config import PAGE_SIZE, today
from db import fetch_habits_with_marks, fetch_task_with_subtasks, fetch_tasks_for_day
from utils import edit_or_send, esc, progress_bar


def _clamp_page(page: int, total_items: int, page_size: int = PAGE_SIZE) -> tuple[int, int]:
    total_pages = max(1, math.ceil(total_items / page_size))
    clamped = max(0, min(page, total_pages - 1))
    return clamped, total_pages


async def render_tasks_list(
    message: Message,
    user_id: int,
    edit: bool = False,
    page: int = 0,
) -> None:
    rows, stats = await fetch_tasks_for_day(user_id, today())

    if not rows:
        text = "📭 На сегодня задач нет. Добавьте: /add"
        empty_kb = InlineKeyboardMarkup(inline_keyboard=[])
        await edit_or_send(
            message,
            text,
            empty_kb if edit else None,
            edit,
            parse_mode=None,
        )
        return

    page, total_pages = _clamp_page(page, len(rows))
    start = page * PAGE_SIZE
    page_rows = rows[start : start + PAGE_SIZE]

    lines: list[str] = []
    kb_rows: list[list[InlineKeyboardButton]] = []

    for i, (task_id, title, done) in enumerate(page_rows, start + 1):
        sub_total, sub_done = stats.get(task_id, (0, 0))

        if sub_total > 0:
            pct = int(sub_done / sub_total * 100)
            icon = "✅" if sub_done == sub_total else "⬜"

            lines.append(
                f"{icon} {i}. {esc(title)} "
                f"<code>[{sub_done}/{sub_total} {pct}%]</code>"
            )

            kb_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"🧩 {title[:26]} ({pct}%)",
                        callback_data=TaskCb(
                            action="open", task_id=task_id, page=page
                        ).pack(),
                    )
                ]
            )
        else:
            icon = "✅" if done else "⬜"
            lines.append(f"{icon} {i}. {esc(title)}")

            kb_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"{icon} {title[:26]}",
                        callback_data=TaskCb(
                            action="toggle", task_id=task_id, page=page
                        ).pack(),
                    ),
                    InlineKeyboardButton(
                        text="⚙️",
                        callback_data=TaskCb(
                            action="open", task_id=task_id, page=page
                        ).pack(),
                    ),
                ]
            )

    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    text="⬅️",
                    callback_data=TaskListCb(action="page", page=page - 1).pack(),
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                text=f"Стр. {page + 1}/{total_pages}",
                callback_data=TaskListCb(action="refresh", page=page).pack(),
            )
        )
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton(
                    text="➡️",
                    callback_data=TaskListCb(action="page", page=page + 1).pack(),
                )
            )
        kb_rows.append(nav_row)

    kb_rows.append(
        [
            InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data=TaskListCb(action="refresh", page=page).pack(),
            ),
            InlineKeyboardButton(
                text="✖️ Закрыть",
                callback_data=CommonCb(action="close").pack(),
            ),
        ]
    )

    header = "📋 <b>Задачи на сегодня:</b>"
    if total_pages > 1:
        header += f" <i>(стр. {page + 1}/{total_pages})</i>"

    text = header + "\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

    await edit_or_send(message, text, kb, edit)


async def build_task_card(
    user_id: int,
    task_id: int,
    sub_page: int = 0,
    delete_sub_mode: bool = False,
) -> tuple[str | None, InlineKeyboardMarkup | None]:
    task, subtasks = await fetch_task_with_subtasks(user_id, task_id)
    if not task:
        return None, None

    title, done = task

    lines = [
        f"📌 <b>Задача:</b> {esc(title)}",
        f"Статус: {'✅ Выполнена' if done else '⬜ В работе'}",
        "",
    ]

    kb_rows: list[list[InlineKeyboardButton]] = []

    if subtasks:
        total = len(subtasks)
        done_count = sum(1 for _, _, sub_done in subtasks if sub_done)
        pct = int(done_count / total * 100)

        sub_page, total_pages = _clamp_page(sub_page, total)
        start = sub_page * PAGE_SIZE
        page_subs = subtasks[start : start + PAGE_SIZE]

        lines.append(f"Прогресс: <b>{done_count}/{total}</b> ({pct}%)")
        lines.append(f"<code>{progress_bar(pct)}</code>")
        if total_pages > 1:
            lines.append(f"<i>Страница подзадач: {sub_page + 1}/{total_pages}</i>")
        lines.append("")

        for i, (sub_id, sub_title, sub_done) in enumerate(page_subs, start + 1):
            mark = "✅" if sub_done else "⬜"
            lines.append(f"{mark} {i}. {esc(sub_title)}")

            if delete_sub_mode:
                kb_rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"🗑 Удалить: {sub_title[:24]}",
                            callback_data=SubtaskCb(
                                action="del", sub_id=sub_id, page=sub_page
                            ).pack(),
                        )
                    ]
                )
            else:
                kb_rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"{mark} {sub_title[:30]}",
                            callback_data=SubtaskCb(
                                action="toggle", sub_id=sub_id, page=sub_page
                            ).pack(),
                        )
                    ]
                )

        lines.append("")

        if total_pages > 1:
            nav_row: list[InlineKeyboardButton] = []
            if sub_page > 0:
                nav_row.append(
                    InlineKeyboardButton(
                        text="⬅️",
                        callback_data=TaskCb(
                            action="sub_del_mode" if delete_sub_mode else "open",
                            task_id=task_id,
                            page=sub_page - 1,
                        ).pack(),
                    )
                )
            nav_row.append(
                InlineKeyboardButton(
                    text=f"Стр. {sub_page + 1}/{total_pages}",
                    callback_data=TaskCb(
                        action="sub_del_mode" if delete_sub_mode else "open",
                        task_id=task_id,
                        page=sub_page,
                    ).pack(),
                )
            )
            if sub_page < total_pages - 1:
                nav_row.append(
                    InlineKeyboardButton(
                        text="➡️",
                        callback_data=TaskCb(
                            action="sub_del_mode" if delete_sub_mode else "open",
                            task_id=task_id,
                            page=sub_page + 1,
                        ).pack(),
                    )
                )
            kb_rows.append(nav_row)

        kb_rows.append(
            [
                InlineKeyboardButton(
                    text="➕ Подзадача",
                    callback_data=TaskCb(
                        action="sub_add", task_id=task_id, page=sub_page
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="✨ Разбить ИИ",
                    callback_data=TaskCb(
                        action="ai_split", task_id=task_id, page=sub_page
                    ).pack(),
                ),
            ]
        )
        kb_rows.append(
            [
                InlineKeyboardButton(
                    text="✔️ Готово" if delete_sub_mode else "✂️ Удалить подзадачу",
                    callback_data=TaskCb(
                        action="open" if delete_sub_mode else "sub_del_mode",
                        task_id=task_id,
                        page=sub_page,
                    ).pack(),
                ),
            ]
        )

        bulk_row: list[InlineKeyboardButton] = []
        if done_count < total:
            bulk_row.append(
                InlineKeyboardButton(
                    text="✅ Выполнить все",
                    callback_data=TaskCb(
                        action="all_done", task_id=task_id, page=sub_page
                    ).pack(),
                )
            )
        if done_count > 0:
            bulk_row.append(
                InlineKeyboardButton(
                    text="⬜ Сбросить все",
                    callback_data=TaskCb(
                        action="all_reset", task_id=task_id, page=sub_page
                    ).pack(),
                )
            )
        if bulk_row:
            kb_rows.append(bulk_row)
    else:
        lines.append("Подзадач нет.")

        kb_rows.append(
            [
                InlineKeyboardButton(
                    text="⬜ Снять отметку" if done else "✅ Выполнить задачу",
                    callback_data=TaskCb(action="toggle_card", task_id=task_id).pack(),
                )
            ]
        )
        kb_rows.append(
            [
                InlineKeyboardButton(
                    text="➕ Добавить подзадачу",
                    callback_data=TaskCb(action="sub_add", task_id=task_id).pack(),
                ),
                InlineKeyboardButton(
                    text="✨ Разбить ИИ",
                    callback_data=TaskCb(action="ai_split", task_id=task_id).pack(),
                ),
            ]
        )

    kb_rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ К списку",
                callback_data=TaskListCb(action="page", page=0).pack(),
            ),
            InlineKeyboardButton(
                text="🗑 Удалить задачу",
                callback_data=TaskCb(action="del", task_id=task_id).pack(),
            ),
        ]
    )

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


async def render_task_card(
    message: Message,
    user_id: int,
    task_id: int,
    edit: bool = False,
    sub_page: int = 0,
    delete_sub_mode: bool = False,
) -> None:
    text, kb = await build_task_card(
        user_id,
        task_id,
        sub_page=sub_page,
        delete_sub_mode=delete_sub_mode,
    )
    if not text:
        await edit_or_send(message, "Задача не найдена.", None, edit, parse_mode=None)
        return

    await edit_or_send(message, text, kb, edit)


async def render_habits_list(
    message: Message,
    user_id: int,
    edit: bool = False,
    page: int = 0,
    delete_mode: bool = False,
) -> None:
    habits, marked_ids = await fetch_habits_with_marks(user_id, today())

    if not habits:
        text = "📭 Привычек нет. Добавьте: /habit"
        empty_kb = InlineKeyboardMarkup(inline_keyboard=[])
        await edit_or_send(
            message,
            text,
            empty_kb if edit else None,
            edit,
            parse_mode=None,
        )
        return

    page, total_pages = _clamp_page(page, len(habits))
    start = page * PAGE_SIZE
    page_habits = habits[start : start + PAGE_SIZE]
    del_flag = 1 if delete_mode else 0

    lines: list[str] = []
    kb_rows: list[list[InlineKeyboardButton]] = []

    for i, (habit_id, name) in enumerate(page_habits, start + 1):
        mark = "✅" if habit_id in marked_ids else "⬜"
        lines.append(f"{mark} {i}. {esc(name)}")

        if delete_mode:
            kb_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"🗑 Удалить: {name[:24]}",
                        callback_data=HabitCb(
                            action="del", habit_id=habit_id, page=page
                        ).pack(),
                    )
                ]
            )
        else:
            kb_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"{mark} {name[:30]}",
                        callback_data=HabitCb(
                            action="toggle", habit_id=habit_id, page=page
                        ).pack(),
                    )
                ]
            )

    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    text="⬅️",
                    callback_data=HabitListCb(
                        action="page", page=page - 1, delete_mode=del_flag
                    ).pack(),
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                text=f"Стр. {page + 1}/{total_pages}",
                callback_data=HabitListCb(
                    action="refresh", page=page, delete_mode=del_flag
                ).pack(),
            )
        )
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton(
                    text="➡️",
                    callback_data=HabitListCb(
                        action="page", page=page + 1, delete_mode=del_flag
                    ).pack(),
                )
            )
        kb_rows.append(nav_row)

    kb_rows.append(
        [
            InlineKeyboardButton(
                text="✔️ Готово" if delete_mode else "🗑 Удаление",
                callback_data=HabitListCb(
                    action="mode", page=page, delete_mode=0 if delete_mode else 1
                ).pack(),
            ),
            InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data=HabitListCb(
                    action="refresh", page=page, delete_mode=del_flag
                ).pack(),
            ),
            InlineKeyboardButton(
                text="✖️ Закрыть",
                callback_data=CommonCb(action="close").pack(),
            ),
        ]
    )

    header = "🔥 <b>Привычки на сегодня:</b>"
    if delete_mode:
        header += " <i>(режим удаления)</i>"
    elif total_pages > 1:
        header += f" <i>(стр. {page + 1}/{total_pages})</i>"

    text = header + "\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

    await edit_or_send(message, text, kb, edit)
