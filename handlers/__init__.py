from aiogram import Router

from handlers.common import router as common_router
from handlers.habits import router as habits_router
from handlers.planner import router as planner_router
from handlers.tasks import router as tasks_router
from handlers.voice import router as voice_router


def setup_routers() -> Router:
    root = Router(name="root")
    root.include_router(common_router)
    # planner раньше tasks/habits: его команды должны перехватываться до FSM-обработчиков ввода
    root.include_router(planner_router)
    root.include_router(tasks_router)
    root.include_router(habits_router)
    root.include_router(voice_router)
    return root
