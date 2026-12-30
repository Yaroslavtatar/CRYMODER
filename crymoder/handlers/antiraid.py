"""Антирейд: много входов за минуту → на время включается сложная капча или новых не пускают.
Состояние живёт в памяти: после перезапуска бота режим снимается."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import Core
from ..utils import now

router = Router(name="antiraid")

WINDOW = 60
_joins: dict[int, deque[float]] = defaultdict(deque)


def active(core: Core, chat_id: int) -> bool:
    return core.db.scalar("SELECT until FROM raids WHERE chat_id=?", (chat_id,), 0) > now()


def _extend(core: Core, chat_id: int) -> None:
    until = now() + core.get(chat_id, "antiraid_calm") * 60
    core.db.execute("INSERT OR REPLACE INTO raids(chat_id,until) VALUES(?,?)", (chat_id, until))


def stop(core: Core, chat_id: int) -> None:
    core.db.execute("DELETE FROM raids WHERE chat_id=?", (chat_id,))
    _joins.pop(chat_id, None)


def touch(core: Core, chat_id: int) -> bool:
    """Идёт ли рейд; любая попытка входа во время рейда отодвигает его окончание."""
    if not core.get(chat_id, "antiraid") or not active(core, chat_id):
        return False
    _extend(core, chat_id)
    return True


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
    if touch(core, chat_id):
        return action
    if len(q) >= core.get(chat_id, "antiraid_joins"):
        _extend(core, chat_id)
        await _alert(core, bot, chat_id, len(q), action, core.get(chat_id, "antiraid_calm"))
        return action
    return ""


async def expire(core: Core, bot: Bot) -> None:
    """Снимает режим там, где наступила тишина (вызывается фоновой задачей)."""
    for r in core.db.query("SELECT chat_id FROM raids WHERE until<=?", (now(),)):
        stop(core, r["chat_id"])
        core.audit(r["chat_id"], 0, "антирейд", "режим снят: тишина", "auto")
        try:
            await bot.send_message(r["chat_id"], "✅ Стало тихо, режим рейда снят.")
        except TelegramAPIError:
            pass


async def _alert(core: Core, bot: Bot, chat_id: int, count: int, action: str, minutes: int) -> None:
    what = "новые участники не допускаются" if action == "close" else "для новых включена сложная капча"
    core.audit(chat_id, 0, "антирейд", f"{count} входов за минуту: {action}", "auto")
    staff = [s["user_id"] for s in core.staff(chat_id) if s["user_id"] != core.me_id][:10]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Снять режим", callback_data="raid:off")]])
    try:
        await bot.send_message(chat_id, f"🛑 <b>Похоже на рейд</b>: {count} входов за минуту. Пока не будет {minutes} мин. тишины, {what}.\n"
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
    stop(core, chat_id)
    core.audit(chat_id, call.from_user.id, "антирейд", "режим снят", "chat")
    await call.answer("Режим рейда снят.")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass
