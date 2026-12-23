from contextlib import asynccontextmanager
from typing import AsyncIterator

import aiosqlite

from config import DB_PATH, today


@asynccontextmanager
async def get_db(db_path: str | None = None) -> AsyncIterator[aiosqlite.Connection]:
    path = db_path or DB_PATH
    async with aiosqlite.connect(path) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.execute("PRAGMA busy_timeout = 5000")
        yield db


async def init_db(db_path: str | None = None) -> None:
    async with get_db(db_path) as db:
        await db.execute("PRAGMA journal_mode = WAL")

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                title TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS habits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS habit_marks (
                habit_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                PRIMARY KEY (habit_id, day),
                FOREIGN KEY (habit_id) REFERENCES habits(id) ON DELETE CASCADE
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS subtasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS schedule (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                time TEXT,
                title TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_usage (
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day)
            )
            """
        )

        # Миграция: дата создания привычки (для корректного стрика)
        async with db.execute("PRAGMA table_info(habits)") as cur:
            habit_cols = {row[1] for row in await cur.fetchall()}
        if "created_day" not in habit_cols:
            await db.execute("ALTER TABLE habits ADD COLUMN created_day TEXT")

        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_schedule_user_day ON schedule(user_id, day)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tasks_user_day ON tasks(user_id, day)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_habits_user ON habits(user_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_subtasks_task ON subtasks(task_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_habit_marks_day ON habit_marks(day, habit_id)"
        )

        await db.commit()


async def sync_task_done(db: aiosqlite.Connection, task_id: int) -> None:
    """
    Если у задачи есть подзадачи:
    - задача считается выполненной, если выполнены все подзадачи;
    - иначе задача считается невыполненной.
    """
    async with db.execute(
        "SELECT COUNT(*), COALESCE(SUM(done), 0) FROM subtasks WHERE task_id=?",
        (task_id,),
    ) as cur:
        total, done_count = await cur.fetchone()

    if total > 0:
        new_done = 1 if done_count == total else 0
        await db.execute(
            "UPDATE tasks SET done=? WHERE id=?",
            (new_done, task_id),
        )


async def create_tasks_batch(
    user_id: int,
    day: str,
    items: list[tuple[str, list[str]]],
    db_path: str | None = None,
) -> None:
    async with get_db(db_path) as db:
        for title, subtasks in items:
            cur = await db.execute(
                "INSERT INTO tasks (user_id, day, title) VALUES (?, ?, ?)",
                (user_id, day, title),
            )
            task_id = cur.lastrowid
            if subtasks:
                await db.executemany(
                    "INSERT INTO subtasks (task_id, title) VALUES (?, ?)",
                    [(task_id, sub) for sub in subtasks],
                )
        await db.commit()


async def create_habits_batch(
    user_id: int,
    names: list[str],
    db_path: str | None = None,
    created_day: str | None = None,
) -> None:
    created = created_day or today()
    async with get_db(db_path) as db:
        await db.executemany(
            "INSERT INTO habits (user_id, name, created_day) VALUES (?, ?, ?)",
            [(user_id, name, created) for name in names],
        )
        await db.commit()


async def fetch_tasks_for_day(
    user_id: int,
    day: str,
    db_path: str | None = None,
) -> tuple[list[tuple[int, str, int]], dict[int, tuple[int, int]]]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT id, title, done FROM tasks WHERE user_id=? AND day=? ORDER BY id",
            (user_id, day),
        ) as cur:
            rows = await cur.fetchall()

        if not rows:
            return [], {}

        task_ids = [row[0] for row in rows]
        placeholders = ",".join(["?"] * len(task_ids))
        async with db.execute(
            f"""
            SELECT task_id, COUNT(*), COALESCE(SUM(done), 0)
            FROM subtasks
            WHERE task_id IN ({placeholders})
            GROUP BY task_id
            """,
            task_ids,
        ) as cur:
            stats = {row[0]: (row[1], row[2]) for row in await cur.fetchall()}

    return rows, stats


async def fetch_task_with_subtasks(
    user_id: int,
    task_id: int,
    db_path: str | None = None,
) -> tuple[tuple[str, int] | None, list[tuple[int, str, int]]]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT title, done FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            task = await cur.fetchone()

        if not task:
            return None, []

        async with db.execute(
            "SELECT id, title, done FROM subtasks WHERE task_id=? ORDER BY id",
            (task_id,),
        ) as cur:
            subtasks = await cur.fetchall()

    return (task[0], task[1]), subtasks


async def task_exists(
    user_id: int,
    task_id: int,
    db_path: str | None = None,
) -> bool:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            return (await cur.fetchone()) is not None


async def toggle_task_status(
    user_id: int,
    task_id: int,
    db_path: str | None = None,
) -> str:
    """
    Возвращает: 'not_found' | 'has_subtasks' | 'updated'
    """
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return "not_found"

        async with db.execute(
            "SELECT COUNT(*) FROM subtasks WHERE task_id=?",
            (task_id,),
        ) as cur:
            if (await cur.fetchone())[0] > 0:
                return "has_subtasks"

        await db.execute(
            "UPDATE tasks SET done = 1 - done WHERE id=? AND user_id=?",
            (task_id, user_id),
        )
        await db.commit()
    return "updated"


async def delete_task(
    user_id: int,
    task_id: int,
    db_path: str | None = None,
) -> bool:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return False

        # Явно удаляем подзадачи и на случай старых таблиц без FOREIGN KEY CASCADE
        await db.execute("DELETE FROM subtasks WHERE task_id=?", (task_id,))
        await db.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (task_id, user_id))
        await db.commit()
    return True


async def add_subtasks_to_task(
    user_id: int,
    task_id: int,
    subtask_titles: list[str],
    db_path: str | None = None,
) -> bool:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return False

        await db.executemany(
            "INSERT INTO subtasks (task_id, title) VALUES (?, ?)",
            [(task_id, item) for item in subtask_titles],
        )
        await sync_task_done(db, task_id)
        await db.commit()
    return True


async def toggle_subtask_status(
    user_id: int,
    sub_id: int,
    db_path: str | None = None,
) -> int | None:
    """
    Переключает статус подзадачи и возвращает её реальный task_id (или None, если не найдена).
    """
    async with get_db(db_path) as db:
        async with db.execute(
            """
            SELECT s.task_id
            FROM subtasks s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.id=? AND t.user_id=?
            """,
            (sub_id, user_id),
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return None
            task_id = row[0]

        await db.execute("UPDATE subtasks SET done = 1 - done WHERE id=?", (sub_id,))
        await sync_task_done(db, task_id)
        await db.commit()
    return task_id


async def delete_subtask(
    user_id: int,
    sub_id: int,
    db_path: str | None = None,
) -> int | None:
    """
    Удаляет подзадачу и возвращает её task_id (или None, если не найдена).
    """
    async with get_db(db_path) as db:
        async with db.execute(
            """
            SELECT s.task_id
            FROM subtasks s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.id=? AND t.user_id=?
            """,
            (sub_id, user_id),
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return None
            task_id = row[0]

        await db.execute("DELETE FROM subtasks WHERE id=?", (sub_id,))
        await sync_task_done(db, task_id)
        await db.commit()
    return task_id


async def set_all_subtasks_status(
    user_id: int,
    task_id: int,
    done_value: int,
    db_path: str | None = None,
) -> bool:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return False

        await db.execute(
            "UPDATE subtasks SET done=? WHERE task_id=?",
            (done_value, task_id),
        )
        await sync_task_done(db, task_id)
        await db.commit()
    return True


async def fetch_habits_with_marks(
    user_id: int,
    day: str,
    db_path: str | None = None,
) -> tuple[list[tuple[int, str]], set[int]]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT id, name FROM habits WHERE user_id=? ORDER BY id",
            (user_id,),
        ) as cur:
            habits = await cur.fetchall()

        if not habits:
            return [], set()

        habit_ids = [row[0] for row in habits]
        placeholders = ",".join(["?"] * len(habit_ids))
        async with db.execute(
            f"""
            SELECT habit_id
            FROM habit_marks
            WHERE day=? AND habit_id IN ({placeholders})
            """,
            [day, *habit_ids],
        ) as cur:
            marked_ids = {row[0] for row in await cur.fetchall()}

    return habits, marked_ids


async def toggle_habit_mark(
    user_id: int,
    habit_id: int,
    day: str,
    db_path: str | None = None,
) -> bool:
    """
    Атомарно переключает отметку привычки без гонки INSERT/SELECT.
    Возвращает False, если привычка не принадлежит пользователю.
    """
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM habits WHERE id=? AND user_id=?",
            (habit_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return False

        cur = await db.execute(
            "INSERT OR IGNORE INTO habit_marks (habit_id, day) VALUES (?, ?)",
            (habit_id, day),
        )
        if cur.rowcount == 0:
            await db.execute(
                "DELETE FROM habit_marks WHERE habit_id=? AND day=?",
                (habit_id, day),
            )
        await db.commit()
    return True


async def delete_habit(
    user_id: int,
    habit_id: int,
    db_path: str | None = None,
) -> bool:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT 1 FROM habits WHERE id=? AND user_id=?",
            (habit_id, user_id),
        ) as cur:
            if not await cur.fetchone():
                return False

        # Явно удаляем отметки на случай старой БД без FOREIGN KEY CASCADE
        await db.execute("DELETE FROM habit_marks WHERE habit_id=?", (habit_id,))
        await db.execute("DELETE FROM habits WHERE id=? AND user_id=?", (habit_id, user_id))
        await db.commit()
    return True


async def fetch_day_progress(
    user_id: int,
    day: str,
    db_path: str | None = None,
) -> tuple[int, int, int, int, int, int]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT COUNT(*), COALESCE(SUM(done), 0) FROM tasks WHERE user_id=? AND day=?",
            (user_id, day),
        ) as cur:
            total, done = await cur.fetchone()

        async with db.execute(
            """
            SELECT COUNT(s.id), COALESCE(SUM(s.done), 0)
            FROM subtasks s
            JOIN tasks t ON t.id = s.task_id
            WHERE t.user_id=? AND t.day=?
            """,
            (user_id, day),
        ) as cur:
            sub_total, sub_done = await cur.fetchone()

        async with db.execute(
            "SELECT COUNT(*) FROM habits WHERE user_id=?",
            (user_id,),
        ) as cur:
            h_total = (await cur.fetchone())[0]

        async with db.execute(
            """
            SELECT COUNT(*)
            FROM habit_marks hm
            JOIN habits h ON h.id = hm.habit_id
            WHERE h.user_id=? AND hm.day=?
            """,
            (user_id, day),
        ) as cur:
            h_done = (await cur.fetchone())[0]

    return total, done, sub_total, sub_done, h_total, h_done


# ---------- Стрики привычек ----------

async def fetch_habit_marks_range(
    user_id: int,
    from_day: str,
    to_day: str,
    db_path: str | None = None,
) -> tuple[list[tuple[int, str, str | None]], dict[int, set[str]]]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT id, name, created_day FROM habits WHERE user_id=? ORDER BY id",
            (user_id,),
        ) as cur:
            habits = await cur.fetchall()

        async with db.execute(
            """
            SELECT hm.habit_id, hm.day
            FROM habit_marks hm
            JOIN habits h ON h.id = hm.habit_id
            WHERE h.user_id=? AND hm.day BETWEEN ? AND ?
            """,
            (user_id, from_day, to_day),
        ) as cur:
            marks: dict[int, set[str]] = {}
            for habit_id, day in await cur.fetchall():
                marks.setdefault(habit_id, set()).add(day)

    return habits, marks


# ---------- Расписание ----------

async def add_schedule_items(
    user_id: int,
    items: list[tuple[str, str | None, str]],
    db_path: str | None = None,
) -> list[int]:
    ids: list[int] = []
    async with get_db(db_path) as db:
        for day, time_str, title in items:
            cur = await db.execute(
                "INSERT INTO schedule (user_id, day, time, title) VALUES (?, ?, ?, ?)",
                (user_id, day, time_str, title),
            )
            ids.append(cur.lastrowid)
        await db.commit()
    return ids


async def fetch_schedule(
    user_id: int,
    from_day: str,
    to_day: str,
    db_path: str | None = None,
) -> list[tuple[int, str, str | None, str, int]]:
    async with get_db(db_path) as db:
        async with db.execute(
            """
            SELECT id, day, time, title, done
            FROM schedule
            WHERE user_id=? AND day BETWEEN ? AND ?
            ORDER BY day, time IS NOT NULL, time, id
            """,
            (user_id, from_day, to_day),
        ) as cur:
            return await cur.fetchall()


async def toggle_schedule_item(
    user_id: int, item_id: int, db_path: str | None = None
) -> bool:
    async with get_db(db_path) as db:
        cur = await db.execute(
            "UPDATE schedule SET done = 1 - done WHERE id=? AND user_id=?",
            (item_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_schedule_item(
    user_id: int, item_id: int, db_path: str | None = None
) -> bool:
    async with get_db(db_path) as db:
        cur = await db.execute(
            "DELETE FROM schedule WHERE id=? AND user_id=?",
            (item_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def create_tasks_batch_returning_ids(
    user_id: int,
    day: str,
    items: list[tuple[str, list[str]]],
    db_path: str | None = None,
) -> list[int]:
    ids: list[int] = []
    async with get_db(db_path) as db:
        for title, subtasks in items:
            cur = await db.execute(
                "INSERT INTO tasks (user_id, day, title) VALUES (?, ?, ?)",
                (user_id, day, title),
            )
            task_id = cur.lastrowid
            ids.append(task_id)
            if subtasks:
                await db.executemany(
                    "INSERT INTO subtasks (task_id, title) VALUES (?, ?)",
                    [(task_id, sub) for sub in subtasks],
                )
        await db.commit()
    return ids


async def delete_tasks_by_ids(
    user_id: int,
    task_ids: list[int],
    db_path: str | None = None,
) -> int:
    if not task_ids:
        return 0
    placeholders = ",".join(["?"] * len(task_ids))
    async with get_db(db_path) as db:
        async with db.execute(
            f"SELECT id FROM tasks WHERE user_id=? AND id IN ({placeholders})",
            [user_id, *task_ids],
        ) as cur:
            owned_ids = [row[0] for row in await cur.fetchall()]
        if not owned_ids:
            return 0
        owned_ph = ",".join(["?"] * len(owned_ids))
        await db.execute(f"DELETE FROM subtasks WHERE task_id IN ({owned_ph})", owned_ids)
        cur = await db.execute(
            f"DELETE FROM tasks WHERE user_id=? AND id IN ({owned_ph})",
            [user_id, *owned_ids],
        )
        await db.commit()
        return cur.rowcount


async def delete_schedule_by_ids(
    user_id: int,
    item_ids: list[int],
    db_path: str | None = None,
) -> int:
    if not item_ids:
        return 0
    placeholders = ",".join(["?"] * len(item_ids))
    async with get_db(db_path) as db:
        cur = await db.execute(
            f"DELETE FROM schedule WHERE user_id=? AND id IN ({placeholders})",
            [user_id, *item_ids],
        )
        await db.commit()
        return cur.rowcount


# ---------- Квоты ИИ и лимиты записей ----------

async def consume_ai_quota(
    user_id: int,
    day: str,
    daily_limit: int,
    db_path: str | None = None,
) -> bool:
    """
    Атомарно увеличивает счётчик AI-запросов пользователя за день.
    Возвращает False, если дневной лимит исчерпан.
    """
    if daily_limit <= 0:
        return True
    async with get_db(db_path) as db:
        await db.execute(
            "INSERT OR IGNORE INTO ai_usage (user_id, day, count) VALUES (?, ?, 0)",
            (user_id, day),
        )
        cur = await db.execute(
            "UPDATE ai_usage SET count = count + 1 WHERE user_id=? AND day=? AND count < ?",
            (user_id, day, daily_limit),
        )
        await db.commit()
        return cur.rowcount > 0


async def count_user_entities(
    user_id: int,
    day: str,
    db_path: str | None = None,
) -> dict[str, int]:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM tasks WHERE user_id=? AND day=?", (user_id, day)
        ) as cur:
            tasks_today = (await cur.fetchone())[0]
        async with db.execute(
            "SELECT COUNT(*) FROM habits WHERE user_id=?", (user_id,)
        ) as cur:
            habits_total = (await cur.fetchone())[0]
        async with db.execute(
            "SELECT COUNT(*) FROM schedule WHERE user_id=?", (user_id,)
        ) as cur:
            schedule_total = (await cur.fetchone())[0]
    return {
        "tasks_today": tasks_today,
        "habits_total": habits_total,
        "schedule_total": schedule_total,
    }


async def count_subtasks(task_id: int, db_path: str | None = None) -> int:
    async with get_db(db_path) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM subtasks WHERE task_id=?", (task_id,)
        ) as cur:
            return (await cur.fetchone())[0]
