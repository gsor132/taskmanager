from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from callbacks import CommonCb
from config import today
from db import fetch_day_progress
from utils import progress_bar

router = Router(name="common")


@router.message(CommandStart())
async def cmd_start(msg: Message, state: FSMContext) -> None:
    await state.clear()

    await msg.answer(
        "👋 Привет! Я твой таск-менеджер.\n\n"
        "<b>Команды:</b>\n"
        "/add — добавить задачу(и) на сегодня\n"
        "/tasks — список задач на сегодня\n"
        "/habit — добавить привычку(и)\n"
        "/habits — список привычек и отметка\n"
        "/streak — стрики привычек (7 дней и месяц)\n"
        "/plan — добавить дела в расписание\n"
        "/schedule — расписание на неделю\n"
        "/app — мини-приложение\n"
        "/progress — прогресс дня\n"
        "/help — помощь\n"
        "/cancel — отменить текущий ввод\n\n"
        "<b>Массовое добавление:</b>\n"
        "• задачи и привычки можно перечислять через <code>;</code> или с новой строки;\n"
        "• подзадачи можно задать так:\n"
        "<code>Название задачи | подзадача 1; подзадача 2</code>\n"
        "• также можно отправлять <b>голосовые сообщения</b> и разбивать задачи на шаги через <b>✨ Разбить ИИ</b> в карточке задачи.\n\n"
        "Пример:\n"
        "<code>Уборка | кухня; ванная; вынести мусор\n"
        "Позвонить врачу\n"
        "Купить хлеб</code>"
    )


@router.message(Command("help"))
async def cmd_help(msg: Message, state: FSMContext) -> None:
    await cmd_start(msg, state)


@router.message(Command("cancel"))
async def cmd_cancel(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await msg.answer("Отменено.")


@router.message(Command("progress"))
async def cmd_progress(msg: Message, state: FSMContext) -> None:
    await state.clear()
    if not msg.from_user:
        return

    day = today()
    total, done, sub_total, sub_done, h_total, h_done = await fetch_day_progress(
        msg.from_user.id, day
    )

    pct = int(done / total * 100) if total else 0
    bar = progress_bar(pct)

    sub_pct = int(sub_done / sub_total * 100) if sub_total else 0
    sub_bar = progress_bar(sub_pct)

    await msg.answer(
        f"📊 <b>Прогресс на {day}</b>\n\n"
        f"Задачи: <b>{done}/{total}</b>\n"
        f"<code>{bar}</code> {pct}%\n\n"
        f"Подзадачи: <b>{sub_done}/{sub_total}</b>\n"
        f"<code>{sub_bar}</code> {sub_pct}%\n\n"
        f"Привычки: <b>{h_done}/{h_total}</b> отмечено"
    )


@router.callback_query(CommonCb.filter())
async def common_callbacks(
    cb: CallbackQuery,
    callback_data: CommonCb,
    state: FSMContext,
) -> None:
    await state.clear()

    if not cb.message:
        await cb.answer()
        return

    if callback_data.action == "close":
        await cb.answer()
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
