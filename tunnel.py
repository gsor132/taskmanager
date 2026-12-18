"""Автоматический запуск HTTPS-туннеля (cloudflared / ngrok) для мини-приложения."""
import asyncio
import contextlib
import logging
import os
import re
import shutil
from pathlib import Path

import aiohttp

logger = logging.getLogger(__name__)

_CLOUDFLARED_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
_NGROK_API_URL = "http://127.0.0.1:4040/api/tunnels"


def extract_cloudflared_url(line: str) -> str | None:
    match = _CLOUDFLARED_URL_RE.search(line)
    return match.group(0) if match else None


def extract_ngrok_url(payload: dict) -> str | None:
    for tunnel in payload.get("tunnels", []):
        url = tunnel.get("public_url", "")
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


def _find_ngrok_binary() -> str | None:
    found = shutil.which("ngrok")
    if found:
        return found
    local_app = os.getenv("LOCALAPPDATA")
    if not local_app:
        return None
    winget_dir = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if winget_dir.is_dir():
        for exe in winget_dir.glob("Ngrok.Ngrok_*/ngrok.exe"):
            return str(exe)
    return None
    for tunnel in payload.get("tunnels", []):
        url = tunnel.get("public_url", "")
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


class TunnelManager:
    """Управляет фоновым процессом туннеля и корректно останавливает его при выходе."""

    def __init__(self, port: int, mode: str = "auto", timeout: float = 25.0) -> None:
        self.port = port
        self.mode = (mode or "auto").strip().lower()
        self.timeout = timeout
        self.url: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._drain_task: asyncio.Task | None = None

    async def start(self) -> str | None:
        if self.mode in ("off", "false", "0", "none", "no"):
            return None

        if self.mode == "cloudflared":
            return await self._start_cloudflared()
        if self.mode == "ngrok":
            return await self._start_ngrok()

        # mode == "auto": пробуем cloudflared, затем ngrok
        if shutil.which("cloudflared"):
            url = await self._start_cloudflared()
            if url:
                return url

        existing = await self._poll_ngrok_once()
        if existing:
            self.url = existing
            return existing

        if _find_ngrok_binary():
            return await self._start_ngrok()

        logger.warning(
            "Авто-туннель не запущен: не найдены cloudflared и ngrok. "
            "Установите cloudflared или укажите WEBAPP_URL в .env."
        )
        return None

    async def _start_cloudflared(self) -> str | None:
        binary = shutil.which("cloudflared")
        if not binary:
            logger.warning("cloudflared не найден в PATH.")
            return None

        target = f"http://127.0.0.1:{self.port}"
        logger.info("Запуск cloudflared tunnel для %s…", target)
        try:
            self._proc = await asyncio.create_subprocess_exec(
                binary,
                "tunnel",
                "--url",
                target,
                "--no-autoupdate",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            logger.warning("Не удалось запустить cloudflared: %s", exc)
            return None

        try:
            url = await asyncio.wait_for(self._read_cloudflared_url(), timeout=self.timeout)
        except asyncio.TimeoutError:
            logger.warning("Таймаут ожидания URL от cloudflared (%ss).", self.timeout)
            await self.stop()
            return None

        if not url:
            logger.warning("cloudflared завершился, не выдав публичный URL.")
            await self.stop()
            return None

        self.url = url
        # Продолжаем вычитывать вывод процесса, чтобы не переполнился буфер pipe
        self._drain_task = asyncio.create_task(self._drain_output())
        return url

    async def _read_cloudflared_url(self) -> str | None:
        assert self._proc and self._proc.stdout
        while True:
            raw = await self._proc.stdout.readline()
            if not raw:
                return None
            line = raw.decode("utf-8", errors="ignore")
            url = extract_cloudflared_url(line)
            if url:
                return url

    async def _drain_output(self) -> None:
        if not self._proc or not self._proc.stdout:
            return
        try:
            while await self._proc.stdout.readline():
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _poll_ngrok_once(self) -> str | None:
        try:
            timeout = aiohttp.ClientTimeout(total=1.5)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(_NGROK_API_URL) as resp:
                    if resp.status == 200:
                        return extract_ngrok_url(await resp.json())
        except Exception:
            return None
        return None

    async def _start_ngrok(self) -> str | None:
        existing = await self._poll_ngrok_once()
        if existing:
            self.url = existing
            return existing

        binary = _find_ngrok_binary()
        if not binary:
            logger.warning("ngrok не найден в PATH.")
            return None

        logger.info("Запуск ngrok http %s…", self.port)
        try:
            self._proc = await asyncio.create_subprocess_exec(
                binary,
                "http",
                str(self.port),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exc:
            logger.warning("Не удалось запустить ngrok: %s", exc)
            return None

        deadline = asyncio.get_running_loop().time() + self.timeout
        while asyncio.get_running_loop().time() < deadline:
            if self._proc.returncode is not None:
                break
            url = await self._poll_ngrok_once()
            if url:
                self.url = url
                return url
            await asyncio.sleep(0.5)

        logger.warning("Не удалось получить URL от ngrok.")
        await self.stop()
        return None

    async def stop(self) -> None:
        if self._drain_task:
            self._drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._drain_task
            self._drain_task = None

        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._proc.kill()
                with contextlib.suppress(Exception):
                    await self._proc.wait()
        self._proc = None
