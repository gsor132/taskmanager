from datetime import date, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from callbacks import CommonCb, ScheduleCb, StreakCb
from config import today
from db import fetch_habit_marks_range, fetch_schedule
from planning import WEEKDAYS_SHORT, compute_habit_stats, day_label
from utils import edit_or_send, esc

STATUS_EMOJI = {"done": "🟩", "miss": "🟥", "pending": "⬜", "na": "▫️"}
MAX_TEXT = 3800


def _close_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="✖️ Закрыть", callback_data=CommonCb(action="close").pack())


# ---------- Стрики ----------

async def _load_stats(user_id: int):
    t = date.fromisoformat(today())
    start = t - timedelta(days=29)
    habits, marks = await fetch_habit_marks_range(user_id, start.isoformat(), t.isoformat())
    result = []
    for habit_id, name, created in habits:
        created_d = date.fromisoformat(created) if created else None
        result.append((habit_id, name, compute_habit_stats(marks.get(habit_id, set()), t, created_d)))
    return t, result


async def render_streaks(message: Message, user_id: int, edit: bool = False) -> None:
    _, stats = await _load_stats(user_id)
    if not stats:
        await edit_or_send(message, "📭 Привычек нет. Добавьте: /habit", None, edit, parse_mode=None)
        return

    lines = [
        "📈 <b>Стрики привычек</b>",
        "<i>Последние 7 дней: 🟩 выполнено · 🟥 пропуск · ⬜ сегодня ещё не отмечено</i>",
        "",
    ]
    kb_rows = []
    for habit_id, name, s in stats:
        last7 = "".join(STATUS_EMOJI[d["status"]] for d in s["days"][-7:])
        block = (
            f"<b>{esc(name)}</b>\n{last7}\n"
            f"🔥 серия: {s['streak']} дн. · рекорд: {s['best']} · месяц: {s['done']}/{s['possible']}\n"
        )
        if len("\n".join(lines)) + len(block) > MAX_TEXT:
            lines.append("<i>…остальные привычки — в мини-приложении</i>")
            break
        lines.append(block)
        if len(kb_rows) < 30:
            kb_rows.append([
                InlineKeyboardButton(
                    text=f"📅 {name[:28]} — месяц",
                    callback_data=StreakCb(action="habit", habit_id=habit_id).pack(),
                )
            ])

    kb_rows.append([
        InlineKeyboardButton(text="🔄 Обновить", callback_data=StreakCb(action="list").pack()),
        _close_btn(),
    ])
    await edit_or_send(message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows), edit)


async def render_habit_month(message: Message, user_id: int, habit_id: int, edit: bool = True) -> None:
    t, stats = await _load_stats(user_id)
    found = next((item for item in stats if item[0] == habit_id), None)
    if not found:
        await edit_or_send(message, "Привычка не найдена.", None, edit, parse_mode=None)
        return

    _, name, s = found
    status_by_day = {d["day"]: d["status"] for d in s["days"]}
    first = date.fromisoformat(s["days"][0]["day"])
    cursor = first - timedelta(days=first.weekday())  # понедельник

    grid = ["<code>" + " ".join(f"{w[:2]}" for w in WEEKDAYS_SHORT) + "</code>"]
    while cursor <= t:
        row = []
        for _ in range(7):
            iso = cursor.isoformat()
            row.append(STATUS_EMOJI[status_by_day[iso]] if iso in status_by_day else "▫️")
            cursor += timedelta(days=1)
        grid.append("".join(row))

    text = (
        f"📅 <b>{esc(name)}</b> — последние 30 дней\n\n"
        + "\n".join(grid)
        + f"\n\n🔥 Текущая серия: <b>{s['streak']}</b> дн.\n"
        f"🏆 Рекорд за месяц: <b>{s['best']}</b> дн.\n"
        f"✅ Выполнено: <b>{s['done']}/{s['possible']}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ Ко всем стрикам", callback_data=StreakCb(action="list").pack()),
        _close_btn(),
    ]])
    await edit_or_send(message, text, kb, edit)


# ---------- Расписание ----------

async def render_schedule(
    message: Message,
    user_id: int,
    edit: bool = False,
    offset: int = 0,
    delete_mode: bool = False,
) -> None:
    t = date.fromisoformat(today())
    start = t + timedelta(days=offset * 7)
    end = start + timedelta(days=6)
    items = await fetch_schedule(user_id, start.isoformat(), end.isoformat())

    by_day: dict[str, list] = {}
    for item in items:
        by_day.setdefault(item[1], []).append(item)

    dm = 1 if delete_mode else 0
    lines = [f"🗓 <b>Расписание {start:%d.%m} – {end:%d.%m}</b>"]
    if delete_mode:
        lines[0] += " <i>(режим удаления)</i>"
    kb_rows: list[list[InlineKeyboardButton]] = []

    for i in range(7):
        d = start + timedelta(days=i)
        lines.append(f"\n<b>{day_label(d, t)}</b>")
        day_items = by_day.get(d.isoformat(), [])
        if not day_items:
            lines.append("<i>— свободно</i>")
        for item_id, _, time_str, title, done in day_items:
            mark = "✅" if done else "▫️"
            lines.append(f"{mark} <code>{time_str or 'весь день'}</code> {esc(title)}")
            if len(kb_rows) < 60:
                prefix = "🗑" if delete_mode else mark
                kb_rows.append([
                    InlineKeyboardButton(
                        text=f"{prefix} {d:%d.%m} {time_str or ''} {title[:22]}".replace("  ", " "),
                        callback_data=ScheduleCb(
                            action="del" if delete_mode else "toggle",
                            item_id=item_id, offset=offset, delete_mode=dm,
                        ).pack(),
                    )
                ])

    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n<i>…</i>"

    kb_rows.append([
        InlineKeyboardButton(text="◀️", callback_data=ScheduleCb(action="week", offset=offset - 1, delete_mode=dm).pack()),
        InlineKeyboardButton(text="Сегодня", callback_data=ScheduleCb(action="week", offset=0, delete_mode=dm).pack()),
        InlineKeyboardButton(text="▶️", callback_data=ScheduleCb(action="week", offset=offset + 1, delete_mode=dm).pack()),
    ])
    kb_rows.append([
        InlineKeyboardButton(text="➕ Добавить", callback_data=ScheduleCb(action="add", offset=offset).pack()),
        InlineKeyboardButton(
            text="✔️ Готово" if delete_mode else "🗑 Удаление",
            callback_data=ScheduleCb(action="mode", offset=offset, delete_mode=0 if delete_mode else 1).pack(),
        ),
        _close_btn(),
    ])
    await edit_or_send(message, text, InlineKeyboardMarkup(inline_keyboard=kb_rows), edit)
