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

AI_API_KEY = os.getenv("AI_API_KEY", "").strip() or None
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini").strip()
AI_STT_MODE = os.getenv("AI_STT_MODE", "local").strip().lower()  # local | chat | whisper
LOCAL_WHISPER_MODEL = os.getenv("LOCAL_WHISPER_MODEL", "small").strip()
AI_AUDIO_MODEL = (
    os.getenv("AI_AUDIO_MODEL", "").strip()
    or os.getenv("AI_STT_MODEL", "").strip()
    or AI_MODEL
)
AI_AUDIO_FORMAT = os.getenv("AI_AUDIO_FORMAT", "ogg").strip().lower()  # ogg | mp3 | wav
AI_STT_API_KEY = os.getenv("AI_STT_API_KEY", "").strip() or AI_API_KEY
AI_STT_BASE_URL = os.getenv("AI_STT_BASE_URL", "").strip().rstrip("/") or AI_BASE_URL
AI_STT_MODEL = os.getenv("AI_STT_MODEL", "whisper-1").strip()
VOICE_MAX_DURATION = int(os.getenv("VOICE_MAX_DURATION", "60") or 60)

_runtime_webapp_url: str | None = WEBAPP_URL


def get_webapp_url() -> str | None:
    return _runtime_webapp_url


def set_webapp_url(url: str | None) -> None:
    global _runtime_webapp_url
    _runtime_webapp_url = url.strip() if url else None

MAX_ITEM_LENGTH = 200
MAX_BATCH_ITEMS = 50
VOICE_MAX_BATCH_ITEMS = 10
PAGE_SIZE = 15
SAFE_MESSAGE_LEN = 3800

VOICE_MAX_FILE_SIZE = 2 * 1024 * 1024  # 2 МБ
MAX_TASKS_PER_DAY = 100
MAX_SUBTASKS_PER_TASK = 50
MAX_HABITS_PER_USER = 50
MAX_SCHEDULE_ITEMS = 300

ONLY_PRIVATE_CHATS = os.getenv("ONLY_PRIVATE_CHATS", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
ALLOWED_USER_IDS: frozenset[int] = frozenset(
    int(part.strip())
    for part in os.getenv("ALLOWED_USER_IDS", "").split(",")
    if part.strip().isdigit()
)
RATE_LIMIT_SECONDS = float(os.getenv("RATE_LIMIT_SECONDS", "0.5") or 0.5)
AI_RATE_LIMIT_SECONDS = float(os.getenv("AI_RATE_LIMIT_SECONDS", "5") or 5)
AI_DAILY_LIMIT = int(os.getenv("AI_DAILY_LIMIT", "30") or 30)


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
