"""Чистые функции: разбор расписания и расчёт стриков привычек."""
import re
from datetime import date, timedelta

from utils import truncate

WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

_DATE_RE = re.compile(
    r"^(сегодня|завтра|послезавтра|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)(?=\s|$)",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?=\s|$)")


def parse_day(token: str, today: date) -> date:
    tk = token.lower()
    if tk == "сегодня":
        return today
    if tk == "завтра":
        return today + timedelta(days=1)
    if tk == "послезавтра":
        return today + timedelta(days=2)
    if "-" in tk:
        y, m, d = (int(p) for p in tk.split("-"))
        return date(y, m, d)

    parts = [int(p) for p in tk.split(".")]
    d, m = parts[0], parts[1]
    y = parts[2] if len(parts) == 3 else today.year
    if y < 100:
        y += 2000
    result = date(y, m, d)
    if len(parts) == 2 and result < today:
        result = date(y + 1, m, d)
    return result


def parse_schedule_line(line: str, today: date) -> tuple[str, str | None, str]:
    """
    Формат: [дата] [ЧЧ:ММ] название
    Дата: сегодня / завтра / послезавтра / ДД.ММ / ДД.ММ.ГГГГ / ГГГГ-ММ-ДД.
    Без даты — сегодня. Без времени — «весь день».
    """
    rest = line.strip()
    day = today

    m = _DATE_RE.match(rest)
    if m:
        day = parse_day(m.group(1), today)
        rest = rest[m.end():].strip()

    time_str = None
    m = _TIME_RE.match(rest)
    if m:
        hours, minutes = int(m.group(1)), int(m.group(2))
        if hours > 23 or minutes > 59:
            raise ValueError("неверное время")
        time_str = f"{hours:02d}:{minutes:02d}"
        rest = rest[m.end():].strip()

    rest = rest.lstrip("-—– ").strip()
    if not rest:
        raise ValueError("нет названия")
    return day.isoformat(), time_str, truncate(rest)


def parse_schedule_payload(
    text: str | None, today: date
) -> tuple[list[tuple[str, str | None, str]], list[str]]:
    items: list[tuple[str, str | None, str]] = []
    errors: list[str] = []
    for raw in re.split(r"[\n;]+", text or ""):
        if not raw.strip():
            continue
        try:
            items.append(parse_schedule_line(raw, today))
        except ValueError:
            errors.append(raw.strip())
    return items, errors


def day_label(d: date, today: date) -> str:
    label = f"{WEEKDAYS_SHORT[d.weekday()]}, {d:%d.%m}"
    delta = (d - today).days
    if delta == 0:
        label += " · сегодня"
    elif delta == 1:
        label += " · завтра"
    return label


def compute_habit_stats(
    marks: set[str],
    today: date,
    created: date | None = None,
    window: int = 30,
) -> dict:
    """
    Статусы дней: done — выполнено, miss — пропуск,
    pending — сегодня ещё не отмечено, na — привычки ещё не было.
    """
    days = []
    for i in range(window - 1, -1, -1):
        d = today - timedelta(days=i)
        iso = d.isoformat()
        if created and d < created:
            status = "na"
        elif iso in marks:
            status = "done"
        elif d == today:
            status = "pending"
        else:
            status = "miss"
        days.append({"day": iso, "status": status})

    # Текущая серия: если сегодня ещё не отмечено — считаем со вчера
    cursor = today if today.isoformat() in marks else today - timedelta(days=1)
    streak = 0
    while cursor.isoformat() in marks:
        streak += 1
        cursor -= timedelta(days=1)

    best = run = 0
    for item in days:
        run = run + 1 if item["status"] == "done" else 0
        best = max(best, run)

    done = sum(1 for item in days if item["status"] == "done")
    possible = sum(1 for item in days if item["status"] in ("done", "miss", "pending"))

    return {
        "days": days,
        "streak": streak,
        "best": best,
        "done": done,
        "possible": possible,
    }
