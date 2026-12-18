import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from datetime import date, timedelta
from urllib.parse import urlencode

import db
import views_planner
from config import today
from planning import compute_habit_stats, parse_schedule_line, parse_schedule_payload
from webapp import build_overview, create_web_app, validate_init_data


class FakeMessage:
    def __init__(self):
        self.sent = []

    async def answer(self, text, **kwargs):
        self.sent.append((text, kwargs.get("reply_markup")))

    async def edit_text(self, text, **kwargs):
        self.sent.append((text, kwargs.get("reply_markup")))


class PlanningTests(unittest.TestCase):
    T = date(2026, 12, 16)

    def test_parse_schedule_line(self):
        self.assertEqual(parse_schedule_line("завтра 10:00 Встреча", self.T), ("2026-12-17", "10:00", "Встреча"))
        self.assertEqual(parse_schedule_line("20.12 9:05 — Спорт", self.T), ("2026-12-20", "09:05", "Спорт"))
        self.assertEqual(parse_schedule_line("Купить хлеб", self.T), ("2026-12-16", None, "Купить хлеб"))
        # прошедшая дата без года — следующий год
        self.assertEqual(parse_schedule_line("05.01 Отчёт", self.T)[0], "2027-01-05")
        with self.assertRaises(ValueError):
            parse_schedule_line("завтра 25:00 Ночь", self.T)
        with self.assertRaises(ValueError):
            parse_schedule_line("31.02 Ошибка", self.T)

    def test_parse_payload_collects_errors(self):
        items, errors = parse_schedule_payload("завтра 10:00 А; 99:99 ; послезавтра Б", self.T)
        self.assertEqual(len(items), 2)
        self.assertEqual(errors, ["99:99"])

    def test_streak_stats(self):
        t = self.T
        marks = {(t - timedelta(days=i)).isoformat() for i in (1, 2, 3, 5)}
        s = compute_habit_stats(marks, t, created=t - timedelta(days=10))
        self.assertEqual(s["streak"], 3)          # сегодня не отмечено → считаем со вчера
        self.assertEqual(s["best"], 3)
        self.assertEqual(s["done"], 4)
        self.assertEqual(s["possible"], 11)
        self.assertEqual([d["status"] for d in s["days"][-7:]],
                         ["miss", "done", "miss", "done", "done", "done", "pending"])
        self.assertEqual(s["days"][0]["status"], "na")


class InitDataTests(unittest.TestCase):
    TOKEN = "123:TEST"

    def _sign(self, fields):
        dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", self.TOKEN.encode(), hashlib.sha256).digest()
        return urlencode({**fields, "hash": hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()})

    def test_valid_and_tampered(self):
        fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 42, "first_name": "A"})}
        signed = self._sign(fields)
        self.assertEqual(validate_init_data(signed, self.TOKEN)["id"], 42)
        self.assertIsNone(validate_init_data(signed.replace("42", "43"), self.TOKEN))
        self.assertIsNone(validate_init_data(signed, "other:token"))
        self.assertIsNone(validate_init_data("", self.TOKEN))

    def test_expired(self):
        fields = {"auth_date": str(int(time.time()) - 3 * 86400), "user": json.dumps({"id": 1})}
        self.assertIsNone(validate_init_data(self._sign(fields), self.TOKEN))

    def test_app_builds(self):
        self.assertIsNotNone(create_web_app(self.TOKEN))


class PlannerDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "t.db")
        await db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._orig
        self.tmp.cleanup()

    async def test_schedule_crud_and_overview(self):
        uid = 7
        t = date.fromisoformat(today())
        tomorrow = (t + timedelta(days=1)).isoformat()
        ids = await db.add_schedule_items(uid, [
            (tomorrow, "18:00", "Вечер"),
            (tomorrow, None, "Весь день"),
            (tomorrow, "09:00", "Утро"),
        ])
        rows = await db.fetch_schedule(uid, t.isoformat(), tomorrow)
        self.assertEqual([r[3] for r in rows], ["Весь день", "Утро", "Вечер"])

        self.assertFalse(await db.toggle_schedule_item(999, ids[0]))
        self.assertTrue(await db.toggle_schedule_item(uid, ids[0]))
        self.assertFalse(await db.delete_schedule_item(999, ids[1]))
        self.assertTrue(await db.delete_schedule_item(uid, ids[1]))

        await db.create_habits_batch(uid, ["Вода"], created_day=(t - timedelta(days=3)).isoformat())
        habits, _ = await db.fetch_habit_marks_range(uid, t.isoformat(), t.isoformat())
        await db.toggle_habit_mark(uid, habits[0][0], t.isoformat())
        await db.create_tasks_batch(uid, t.isoformat(), [("Задача", ["a", "b"])])

        ov = await build_overview(uid, days=7)
        self.assertEqual(len(ov["schedule"]), 7)
        self.assertEqual([i["title"] for i in ov["schedule"][1]["items"]], ["Утро", "Вечер"])
        self.assertTrue(ov["schedule"][1]["items"][1]["done"])
        self.assertEqual(ov["habits"][0]["streak"], 1)
        self.assertEqual(ov["habits"][0]["possible"], 4)
        self.assertEqual(ov["tasks"][0]["sub_total"], 2)
        json.dumps(ov, ensure_ascii=False)

        msg = FakeMessage()
        await views_planner.render_schedule(msg, uid)
        self.assertIn("Утро", msg.sent[-1][0])
        await views_planner.render_streaks(msg, uid)
        self.assertIn("🟩", msg.sent[-1][0])
        await views_planner.render_habit_month(msg, uid, habits[0][0], edit=False)
        self.assertIn("последние 30 дней", msg.sent[-1][0])


if __name__ == "__main__":
    unittest.main()
