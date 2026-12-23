"""HTTP-сервер мини-приложения (Telegram Web App) и его API."""
import hashlib
import hmac
import json
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import db
from config import MAX_ITEM_LENGTH, today
from planning import compute_habit_stats, day_label
from utils import is_day_in_range

STATIC_DIR = Path(__file__).parent / "webapp"
BOT_TOKEN_KEY = web.AppKey("bot_token", str)
INIT_DATA_MAX_AGE = 24 * 3600


def validate_init_data(init_data: str, bot_token: str, max_age: int = INIT_DATA_MAX_AGE) -> dict | None:
    """Проверка подписи initData по документации Telegram. Возвращает user или None."""
    if not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calculated = hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated, received_hash):
        return None

    try:
        auth_date = int(pairs.get("auth_date", "0"))
        user = json.loads(pairs.get("user", "null"))
    except (ValueError, json.JSONDecodeError):
        return None
    now = time.time()
    if auth_date > now + 300:
        return None
    if max_age and now - auth_date > max_age:
        return None
    if not isinstance(user, dict) or "id" not in user:
        return None
    return user


async def build_overview(user_id: int, days: int = 7) -> dict:
    t = date.fromisoformat(today())
    end = t + timedelta(days=days - 1)

    schedule_rows = await db.fetch_schedule(user_id, t.isoformat(), end.isoformat())
    schedule = []
    for i in range(days):
        d = t + timedelta(days=i)
        schedule.append({
            "day": d.isoformat(),
            "label": day_label(d, t),
            "items": [
                {"id": r[0], "time": r[2], "title": r[3], "done": bool(r[4])}
                for r in schedule_rows if r[1] == d.isoformat()
            ],
        })

    habits_rows, marks = await db.fetch_habit_marks_range(
        user_id, (t - timedelta(days=29)).isoformat(), t.isoformat()
    )
    habits = []
    for habit_id, name, created in habits_rows:
        created_d = date.fromisoformat(created) if created else None
        stats = compute_habit_stats(marks.get(habit_id, set()), t, created_d)
        habits.append({"id": habit_id, "name": name, **stats})

    task_rows, task_stats = await db.fetch_tasks_for_day(user_id, t.isoformat())
    tasks = []
    for task_id, title, done in task_rows:
        sub_total, sub_done = task_stats.get(task_id, (0, 0))
        tasks.append({
            "id": task_id, "title": title, "done": bool(done),
            "sub_total": sub_total, "sub_done": sub_done,
        })

    return {"today": t.isoformat(), "schedule": schedule, "habits": habits, "tasks": tasks}


@web.middleware
async def auth_middleware(request: web.Request, handler):
    if request.path.startswith("/api/"):
        user = validate_init_data(
            request.headers.get("X-Telegram-Init-Data", ""),
            request.app[BOT_TOKEN_KEY],
        )
        if not user:
            resp = web.json_response({"error": "unauthorized"}, status=401)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Cache-Control"] = "no-store"
            return resp
        request["user_id"] = int(user["id"])
    resp = await handler(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def api_overview(request: web.Request) -> web.Response:
    try:
        days = max(1, min(14, int(request.query.get("days", "7"))))
    except ValueError:
        days = 7
    return web.json_response(await build_overview(request["user_id"], days))


async def api_toggle_habit(request: web.Request) -> web.Response:
    ok = await db.toggle_habit_mark(request["user_id"], int(request.match_info["id"]), today())
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def api_toggle_task(request: web.Request) -> web.Response:
    status = await db.toggle_task_status(request["user_id"], int(request.match_info["id"]))
    code = {"updated": 200, "not_found": 404, "has_subtasks": 409}[status]
    return web.json_response({"status": status}, status=code)


async def api_toggle_schedule(request: web.Request) -> web.Response:
    ok = await db.toggle_schedule_item(request["user_id"], int(request.match_info["id"]))
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def api_delete_schedule(request: web.Request) -> web.Response:
    ok = await db.delete_schedule_item(request["user_id"], int(request.match_info["id"]))
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def api_add_schedule(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        parsed_day = date.fromisoformat(str(body.get("day", "")))
        if not is_day_in_range(parsed_day, date.fromisoformat(today()), past_days=1, future_days=730):
            raise ValueError
        day = parsed_day.isoformat()
        title = str(body.get("title", "")).strip()[:MAX_ITEM_LENGTH]
        time_str = (body.get("time") or "").strip() or None
        if time_str:
            hours, minutes = (int(p) for p in time_str.split(":")[:2])
            if not (0 <= hours <= 23 and 0 <= minutes <= 59):
                raise ValueError
            time_str = f"{hours:02d}:{minutes:02d}"
        if not title:
            raise ValueError
    except (ValueError, TypeError, json.JSONDecodeError):
        return web.json_response({"error": "bad request"}, status=400)

    ids = await db.add_schedule_items(request["user_id"], [(day, time_str, title)])
    return web.json_response({"id": ids[0]}, status=201)


def create_web_app(bot_token: str) -> web.Application:
    app = web.Application(middlewares=[auth_middleware], client_max_size=64 * 1024)
    app[BOT_TOKEN_KEY] = bot_token
    app.router.add_get("/", index)
    app.router.add_get("/api/overview", api_overview)
    app.router.add_post("/api/habits/{id:\\d+}/toggle", api_toggle_habit)
    app.router.add_post("/api/tasks/{id:\\d+}/toggle", api_toggle_task)
    app.router.add_post("/api/schedule", api_add_schedule)
    app.router.add_post("/api/schedule/{id:\\d+}/toggle", api_toggle_schedule)
    app.router.add_delete("/api/schedule/{id:\\d+}", api_delete_schedule)
    return app
