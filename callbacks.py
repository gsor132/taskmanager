from aiogram.filters.callback_data import CallbackData


class TaskCb(CallbackData, prefix="t"):
    action: str  # toggle, open, toggle_card, del, all_done, all_reset, sub_add
    task_id: int
    page: int = 0


class TaskListCb(CallbackData, prefix="tl"):
    action: str  # page, refresh
    page: int = 0


class SubtaskCb(CallbackData, prefix="st"):
    action: str  # toggle, del
    sub_id: int
    page: int = 0


class HabitCb(CallbackData, prefix="h"):
    action: str  # toggle, del
    habit_id: int
    page: int = 0


class HabitListCb(CallbackData, prefix="hl"):
    action: str  # page, refresh, mode
    page: int = 0
    delete_mode: int = 0


class StreakCb(CallbackData, prefix="sk"):
    action: str  # list, habit
    habit_id: int = 0


class ScheduleCb(CallbackData, prefix="sc"):
    action: str  # week, toggle, del, add, mode
    item_id: int = 0
    offset: int = 0
    delete_mode: int = 0


class AiSplitCb(CallbackData, prefix="ais"):
    action: str  # apply, regen, cancel
    task_id: int


class VoiceUndoCb(CallbackData, prefix="vu"):
    kind: str  # task, sched
    ids: str


class CommonCb(CallbackData, prefix="c"):
    action: str  # close
