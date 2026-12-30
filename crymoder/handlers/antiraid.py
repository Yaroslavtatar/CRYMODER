"""Антирейд: много входов за минуту → на время включается сложная капча или новых не пускают.
Состояние живёт в памяти: после перезапуска бота режим снимается."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import Core

router = Router(name="antiraid")

WINDOW = 60
_joins: dict[int, deque[float]] = defaultdict(deque)
_until: dict[int, float] = {}


def active(chat_id: int) -> bool:
    return _until.get(chat_id, 0) > time.monotonic()


def stop(chat_id: int) -> None:
    _until.pop(chat_id, None)
    _joins.pop(chat_id, None)


async def on_join(core: Core, bot: Bot, chat_id: int) -> str:
    """Учитывает вход. Возвращает действие ('captcha' | 'close'), если идёт рейд, иначе ''."""
    if not core.get(chat_id, "antiraid"):
        return ""
    t = time.monotonic()
    q = _joins[chat_id]
    q.append(t)
    while q and t - q[0] > WINDOW:
        q.popleft()
    action = core.get(chat_id, "antiraid_action")
    if len(q) >= core.get(chat_id, "antiraid_joins"):
        started = not active(chat_id)
        minutes = core.get(chat_id, "antiraid_minutes")
        _until[chat_id] = t + minutes * 60
        if started:
            await _alert(core, bot, chat_id, len(q), action, minutes)
    return action if active(chat_id) else ""


async def _alert(core: Core, bot: Bot, chat_id: int, count: int, action: str, minutes: int) -> None:
    what = "новые участники не допускаются" if action == "close" else "для новых включена сложная капча"
    core.audit(chat_id, 0, "антирейд", f"{count} входов за минуту: {action}", "auto")
    staff = [s["user_id"] for s in core.staff(chat_id) if s["user_id"] != core.me_id][:10]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Снять режим", callback_data="raid:off")]])
    try:
        await bot.send_message(chat_id, f"🛑 <b>Похоже на рейд</b>: {count} входов за минуту. На {minutes} мин. {what}.\n"
                               + " ".join(core.m(u) for u in staff), reply_markup=kb)
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "raid:off")
async def on_raid_off(call: CallbackQuery, core: Core) -> None:
    if not call.message:
        return await call.answer()
    chat_id = call.message.chat.id
    if not core.has_access(chat_id, call.from_user.id, "настройки"):
        return await call.answer("Недостаточно прав.", show_alert=True)
    stop(chat_id)
    core.audit(chat_id, call.from_user.id, "антирейд", "режим снят", "chat")
    await call.answer("Режим рейда снят.")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass
