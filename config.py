import os
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "taskbot.db")
BOT_PROXY = os.getenv("BOT_PROXY", "").strip() or None
TZ_NAME = os.getenv("TZ", "").strip()

WEBAPP_HOST = os.getenv("WEBAPP_HOST", "0.0.0.0")
WEBAPP_PORT = int(os.getenv("WEBAPP_PORT", "8080") or 0)  # 0 — не запускать сервер
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip() or None  # публичный https-адрес
WEBAPP_TUNNEL = os.getenv("WEBAPP_TUNNEL", "auto").strip().lower()  # auto | cloudflared | ngrok | off

_runtime_webapp_url: str | None = WEBAPP_URL


def get_webapp_url() -> str | None:
    return _runtime_webapp_url


def set_webapp_url(url: str | None) -> None:
    global _runtime_webapp_url
    _runtime_webapp_url = url.strip() if url else None

MAX_ITEM_LENGTH = 200
MAX_BATCH_ITEMS = 50
PAGE_SIZE = 15


def get_bot_token() -> str:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан. Проверьте .env")
    return token


def get_timezone():
    if not TZ_NAME:
        return None
    try:
        return ZoneInfo(TZ_NAME)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(f"Неизвестный часовой пояс TZ={TZ_NAME!r}") from exc


def today() -> str:
    tz = get_timezone()
    if tz is not None:
        return datetime.now(tz).date().isoformat()
    return datetime.now().astimezone().date().isoformat()
