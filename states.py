from aiogram.fsm.state import State, StatesGroup


class AddTask(StatesGroup):
    waiting_title = State()


class AddHabit(StatesGroup):
    waiting_name = State()


class AddSubtask(StatesGroup):
    waiting_text = State()


class AddSchedule(StatesGroup):
    waiting_text = State()


class AiSplitTask(StatesGroup):
    confirming = State()
