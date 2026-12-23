import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import ai_service
import db
from middlewares import SimpleCooldown
from utils import is_day_in_range, join_lines_safely, utf16_len
from webapp import validate_init_data


class SecurityUtilsTests(unittest.TestCase):
    def test_utf16_len_and_safe_join(self):
        # Эмодзи занимает 2 единицы UTF-16
        self.assertEqual(utf16_len("🔥"), 2)
        lines = [f"<b>{i}.</b> Задача {'🔥' * 5}" for i in range(50)]
        out = join_lines_safely(lines, header="<b>Список:</b>", max_len=200)
        self.assertLessEqual(utf16_len(out), 200)
        # Теги <b> и </b> должны оставаться парными
        self.assertEqual(out.count("<b>"), out.count("</b>"))

    def test_day_range(self):
        t = date(2026, 12, 22)
        self.assertTrue(is_day_in_range(t, t))
        self.assertTrue(is_day_in_range(t + timedelta(days=30), t, past_days=1, future_days=365))
        self.assertFalse(is_day_in_range(t - timedelta(days=10), t, past_days=1, future_days=365))
        self.assertFalse(is_day_in_range(date(9999, 1, 1), t, past_days=1, future_days=730))

    def test_simple_cooldown(self):
        cd = SimpleCooldown(10.0)
        self.assertEqual(cd.check_and_touch(1), 0.0)
        self.assertGreater(cd.check_and_touch(1), 0.0)
        self.assertEqual(cd.check_and_touch(2), 0.0)

    def test_init_data_rejects_future_auth_date(self):
        token = "123:TEST"
        fields = {"auth_date": str(int(time.time()) + 3600), "user": json.dumps({"id": 1})}
        dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        sig = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
        signed = urlencode({**fields, "hash": sig})
        self.assertIsNone(validate_init_data(signed, token))


class SecurityDbAndAiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "sec.db")
        await db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._orig
        self.tmp.cleanup()

    async def test_ai_quota_and_entity_counts(self):
        uid, day = 42, "2026-12-22"
        self.assertTrue(await db.consume_ai_quota(uid, day, daily_limit=2))
        self.assertTrue(await db.consume_ai_quota(uid, day, daily_limit=2))
        self.assertFalse(await db.consume_ai_quota(uid, day, daily_limit=2))
        # Другой пользователь имеет свою квоту
        self.assertTrue(await db.consume_ai_quota(99, day, daily_limit=2))

        await db.create_tasks_batch(uid, day, [("A", ["s1", "s2"])])
        await db.create_habits_batch(uid, ["H1"])
        await db.add_schedule_items(uid, [(day, "10:00", "S1")])
        counts = await db.count_user_entities(uid, day)
        self.assertEqual(counts, {"tasks_today": 1, "habits_total": 1, "schedule_total": 1})

    async def test_voice_intent_caps_batch_and_date(self):
        mocked = {
            "action": "add_tasks",
            "tasks": [{"title": f"Task {i}", "subtasks": []} for i in range(30)],
            "schedule": [{"day": "9999-12-31", "time": "10:00", "title": "Far"}],
            "query": None,
            "reply": None,
        }
        with patch.object(ai_service, "_chat_json", AsyncMock(return_value=mocked)):
            intent = await ai_service.parse_voice_intent(
                transcript="добавь 30 задач",
                current_day="2026-12-22",
                weekday_name="Вт",
                tasks=[],
                habits=[],
            )
        self.assertEqual(len(intent.tasks), 10)
        self.assertEqual(intent.schedule[0].day, "2026-12-22")


if __name__ == "__main__":
    unittest.main()
