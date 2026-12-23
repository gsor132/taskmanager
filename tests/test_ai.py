import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import ai_service
import db
import views
from callbacks import AiSplitCb, TaskCb, VoiceUndoCb


class AiServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_task_filters_existing_and_truncates(self):
        mocked = {
            "subtasks": [
                "Купить продукты",  # уже есть
                "Помыть полы",
                "помыть полы",  # дубликат
                "Вынести мусор",
            ]
        }
        with patch.object(ai_service, "_chat_json", AsyncMock(return_value=mocked)):
            res = await ai_service.split_task_with_ai("Уборка", ["купить продукты"])
        self.assertEqual(res, ["Помыть полы", "Вынести мусор"])

    async def test_parse_voice_intent_normalizes_schedule_and_tasks(self):
        mocked = {
            "action": "add_schedule",
            "tasks": [],
            "schedule": [
                {"day": "2026-12-22", "time": "9:5", "title": "Встреча"},
                {"day": "bad-date", "time": "25:99", "title": "Без времени"},
            ],
            "query": None,
            "reply": None,
        }
        with patch.object(ai_service, "_chat_json", AsyncMock(return_value=mocked)):
            intent = await ai_service.parse_voice_intent(
                transcript="завтра в 9:05 встреча",
                current_day="2026-12-21",
                weekday_name="Пн",
                tasks=[],
                habits=[],
            )
        self.assertEqual(intent.action, "add_schedule")
        self.assertEqual(intent.schedule[0].day, "2026-12-22")
        self.assertEqual(intent.schedule[0].time, "09:05")
        self.assertEqual(intent.schedule[1].day, "2026-12-21")
        self.assertIsNone(intent.schedule[1].time)

    async def test_parse_voice_with_multimodal(self):
        mocked = {
            "transcript": "добавь задачу купить молоко",
            "action": "add_tasks",
            "tasks": [{"title": "Купить молоко", "subtasks": []}],
            "schedule": [],
            "query": None,
            "reply": None,
        }
        mock_chat = AsyncMock(return_value=mocked)
        with patch.object(ai_service, "_chat_json", mock_chat), patch.object(
            ai_service, "AI_STT_MODE", "chat"
        ):
            transcript, intent = await ai_service.process_voice_command(
                audio_bytes=b"fake-ogg",
                current_day="2026-12-21",
                weekday_name="Пн",
                tasks=[],
                habits=[],
            )
        self.assertEqual(transcript, "добавь задачу купить молоко")
        self.assertEqual(intent.action, "add_tasks")
        self.assertEqual(intent.tasks[0].title, "Купить молоко")
        # Проверяем, что передан input_audio в формате base64
        user_content = mock_chat.call_args[0][1]
        self.assertEqual(user_content[1]["type"], "input_audio")
        self.assertEqual(user_content[1]["input_audio"]["format"], "ogg")

    async def test_process_voice_local_mode(self):
        mocked_intent = {
            "action": "add_tasks",
            "tasks": [{"title": "Позвонить врачу", "subtasks": []}],
            "schedule": [],
            "query": None,
            "reply": None,
        }
        with (
            patch.object(ai_service, "AI_STT_MODE", "local"),
            patch.object(
                ai_service, "transcribe_voice_local", AsyncMock(return_value="добавь задачу позвонить врачу")
            ),
            patch.object(ai_service, "_chat_json", AsyncMock(return_value=mocked_intent)),
        ):
            transcript, intent = await ai_service.process_voice_command(
                audio_bytes=b"ogg",
                current_day="2026-12-21",
                weekday_name="Пн",
                tasks=[],
                habits=[],
            )
        self.assertEqual(transcript, "добавь задачу позвонить врачу")
        self.assertEqual(intent.action, "add_tasks")
        self.assertEqual(intent.tasks[0].title, "Позвонить врачу")

    async def test_transcribe_requires_key(self):
        with patch.object(ai_service, "AI_STT_API_KEY", None):
            with self.assertRaises(ai_service.AIConfigError):
                await ai_service.transcribe_voice(b"ogg")

    def test_find_best_match(self):
        items = [(1, "Пить воду 2л"), (2, "Утренняя зарядка"), (3, "Чтение книги")]
        self.assertEqual(ai_service.find_best_match("вода", items), None)
        self.assertEqual(ai_service.find_best_match("воду", items), (1, "Пить воду 2л"))
        self.assertEqual(ai_service.find_best_match("зарядка", items), (2, "Утренняя зарядка"))
        self.assertEqual(ai_service.find_best_match("книги", items), (3, "Чтение книги"))


class VoiceUndoAndCardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "t_ai.db")
        await db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._orig
        self.tmp.cleanup()

    async def test_undo_deletes_only_owned_records(self):
        task_ids = await db.create_tasks_batch_returning_ids(
            10, "2026-12-21", [("Задача 1", ["шаг"]), ("Задача 2", [])]
        )
        self.assertEqual(await db.delete_tasks_by_ids(999, task_ids), 0)
        self.assertEqual(await db.delete_tasks_by_ids(10, task_ids), 2)

        sched_ids = await db.add_schedule_items(10, [("2026-12-21", "12:00", "Обед")])
        self.assertEqual(await db.delete_schedule_by_ids(999, sched_ids), 0)
        self.assertEqual(await db.delete_schedule_by_ids(10, sched_ids), 1)

    async def test_task_card_has_ai_split_button(self):
        ids = await db.create_tasks_batch_returning_ids(1, "2026-12-21", [("Проект", [])])
        _, kb = await views.build_task_card(1, ids[0])
        cbs = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn(TaskCb(action="ai_split", task_id=ids[0]).pack(), cbs)

    def test_callbacks(self):
        self.assertLessEqual(len(AiSplitCb(action="apply", task_id=123).pack()), 64)
        self.assertLessEqual(len(VoiceUndoCb(kind="sched", ids="1,2,3").pack()), 64)


if __name__ == "__main__":
    unittest.main()
