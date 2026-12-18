import os
import tempfile
import unittest

import db
import views
from callbacks import HabitCb, SubtaskCb, TaskCb
from main import create_dispatcher
from utils import parse_items, parse_tasks_payload, progress_bar


class UtilsTests(unittest.TestCase):
    def test_parse_items(self):
        self.assertEqual(parse_items("  хлеб ; молоко \n сыр ; "), ["хлеб", "молоко", "сыр"])
        self.assertEqual(parse_items(""), [])

    def test_parse_tasks_payload_with_subtasks(self):
        payload = "Уборка | кухня; ванная\nКупить хлеб"
        parsed = parse_tasks_payload(payload)
        self.assertEqual(
            parsed,
            [
                ("Уборка", ["кухня", "ванная"]),
                ("Купить хлеб", []),
            ],
        )

    def test_progress_bar_bounds(self):
        self.assertEqual(progress_bar(0), "░░░░░░░░░░")
        self.assertEqual(progress_bar(50), "█████░░░░░")
        self.assertEqual(progress_bar(150), "██████████")


class DatabaseAndViewsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test.db")
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = self.db_path
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        db.DB_PATH = self._orig_db_path
        self.tmp_dir.cleanup()

    async def test_tasks_subtasks_lifecycle_and_deletion(self):
        user_id = 101
        day = "2026-12-16"

        await db.create_tasks_batch(
            user_id,
            day,
            [("Простая задача", []), ("Сложная", ["шаг 1", "шаг 2"])],
            db_path=self.db_path,
        )

        rows, stats = await db.fetch_tasks_for_day(user_id, day, db_path=self.db_path)
        self.assertEqual(len(rows), 2)
        simple_id, complex_id = rows[0][0], rows[1][0]
        self.assertEqual(stats[complex_id], (2, 0))

        # Карточка простой задачи открывается и позволяет добавить подзадачу
        card_text, card_kb = await views.build_task_card(user_id, simple_id)
        self.assertIn("Подзадач нет.", card_text)
        cb_values = [btn.callback_data for row in card_kb.inline_keyboard for btn in row]
        self.assertIn(TaskCb(action="sub_add", task_id=simple_id).pack(), cb_values)
        self.assertIn(TaskCb(action="del", task_id=simple_id).pack(), cb_values)

        # Переключение простой задачи
        self.assertEqual(
            await db.toggle_task_status(user_id, simple_id, db_path=self.db_path),
            "updated",
        )
        # Нельзя переключить задачу с подзадачами напрямую
        self.assertEqual(
            await db.toggle_task_status(user_id, complex_id, db_path=self.db_path),
            "has_subtasks",
        )

        # Выполнение всех подзадач синхронизирует done родительской задачи
        _, subs = await db.fetch_task_with_subtasks(
            user_id, complex_id, db_path=self.db_path
        )
        for sub_id, _, _ in subs:
            t_id = await db.toggle_subtask_status(user_id, sub_id, db_path=self.db_path)
            self.assertEqual(t_id, complex_id)

        task, _ = await db.fetch_task_with_subtasks(
            user_id, complex_id, db_path=self.db_path
        )
        self.assertEqual(task[1], 1)

        # Удаление одной подзадачи и затем всей задачи
        await db.delete_subtask(user_id, subs[0][0], db_path=self.db_path)
        _, subs_after = await db.fetch_task_with_subtasks(
            user_id, complex_id, db_path=self.db_path
        )
        self.assertEqual(len(subs_after), 1)

        self.assertTrue(await db.delete_task(user_id, complex_id, db_path=self.db_path))
        task_deleted, _ = await db.fetch_task_with_subtasks(
            user_id, complex_id, db_path=self.db_path
        )
        self.assertIsNone(task_deleted)

    async def test_habits_atomic_toggle_and_delete(self):
        user_id = 202
        day = "2026-12-16"

        await db.create_habits_batch(user_id, ["Вода", "Спорт"], db_path=self.db_path)
        habits, marked = await db.fetch_habits_with_marks(
            user_id, day, db_path=self.db_path
        )
        self.assertEqual(len(habits), 2)
        self.assertEqual(marked, set())

        h_id = habits[0][0]
        self.assertTrue(await db.toggle_habit_mark(user_id, h_id, day, db_path=self.db_path))
        _, marked = await db.fetch_habits_with_marks(user_id, day, db_path=self.db_path)
        self.assertEqual(marked, {h_id})

        self.assertTrue(await db.toggle_habit_mark(user_id, h_id, day, db_path=self.db_path))
        _, marked = await db.fetch_habits_with_marks(user_id, day, db_path=self.db_path)
        self.assertEqual(marked, set())

        # Чужой пользователь не может удалить или отметить привычку
        self.assertFalse(await db.toggle_habit_mark(999, h_id, day, db_path=self.db_path))
        self.assertFalse(await db.delete_habit(999, h_id, db_path=self.db_path))

        self.assertTrue(await db.delete_habit(user_id, h_id, db_path=self.db_path))
        habits_after, _ = await db.fetch_habits_with_marks(
            user_id, day, db_path=self.db_path
        )
        self.assertEqual(len(habits_after), 1)

    def test_dispatcher_and_callbacks_compile(self):
        dp = create_dispatcher()
        self.assertIsNotNone(dp)
        self.assertTrue(len(TaskCb(action="open", task_id=1, page=0).pack()) <= 64)
        self.assertTrue(len(SubtaskCb(action="del", sub_id=1, page=0).pack()) <= 64)
        self.assertTrue(len(HabitCb(action="toggle", habit_id=1, page=0).pack()) <= 64)


if __name__ == "__main__":
    unittest.main()
