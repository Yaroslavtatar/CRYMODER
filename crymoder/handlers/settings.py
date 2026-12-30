"""Инлайн-панель /settings: переключатели автомодерации. Данные хранятся в общей таблице настроек,
поэтому то же самое можно менять и командами, и в веб-панели."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import RANGES, Core
from . import antiraid

router = Router(name="settings")

TITLE = "⚙️ <b>Настройки</b>\nВыберите раздел."

# раздел: (заголовок, пояснение, элементы)
PAGES = {
    "mod": ("🧹 Автомодерация", "Что удалять автоматически.", [
        ("t", "antiflood", "Антифлуд"), ("n", "flood_limit", "Сообщений", 1), ("n", "flood_window", "За секунд", 1),
        ("t", "antilink", "Запрет ссылок"), ("t", "antiinvite", "Запрет инвайтов"),
        ("t", "antiforward", "Запрет пересылок из каналов"), ("t", "badwords", "Фильтр слов"),
        ("t", "global_badwords", "Общая база слов")]),
    "cap": ("🤖 Капча", "Проверка новичков.", [
        ("t", "captcha", "Капча новичкам"),
        ("v", "captcha_type", {"button": "Кнопка", "math": "Пример", "emoji": "Эмодзи"}),
        ("n", "captcha_timeout", "Время, с", 30)]),
    "raid": ("🛑 Антирейд", "Массовый вход. Режим снимается после тишины.", [
        ("t", "antiraid", "Антирейд"), ("n", "antiraid_joins", "Входов в минуту", 1),
        ("n", "antiraid_calm", "Тишина, мин", 1),
        ("v", "antiraid_action", {"captcha": "Сложная капча", "close": "Не пускать"})]),
    "warn": ("⚠️ Предупреждения", "Что делать при лимите варнов.", [
        ("n", "warn_limit", "Варнов до наказания", 1),
        ("v", "warn_action", {"mute": "Мут", "ban": "Бан", "kick": "Кик"})]),
    "misc": ("🔧 Прочее", "", [("t", "delete_service", "Удалять служебные сообщения")]),
}
_PAGE_OF = {item[1]: page for page, (_, _, items) in PAGES.items() for item in items}
_KIND = {item[1]: item for _, _, items in PAGES.values() for item in items}


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def title(page: str) -> str:
    if page not in PAGES:
        return TITLE
    name, hint, _ = PAGES[page]
    text = f"<b>{name}</b>" + (f"\n{hint}" if hint else "")
    if page == "warn":
        text += "\nСрок мута или бана: «варны мут 1 день», «варны чс 3 дня»."
    return text


def build_keyboard(core: Core, chat_id: int, page: str = "") -> InlineKeyboardMarkup:
    if page not in PAGES:
        names = [_btn(name, f"set:p:{code}") for code, (name, _, _) in PAGES.items()]
        rows = [names[i:i + 2] for i in range(0, len(names), 2)]
        rows.append([_btn("✖️ Закрыть", "set:close")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    rows = []
    for item in PAGES[page][2]:
        kind, key = item[0], item[1]
        cur = core.get(chat_id, key)
        if kind == "t":
            rows.append([_btn(f"{'✅' if cur else '❌'} {item[2]}", f"set:t:{key}")])
        elif kind == "n":
            step = item[3]
            rows.append([_btn("➖", f"set:n:{key}:-{step}"), _btn(f"{item[2]}: {cur}", "set:noop"),
                         _btn("➕", f"set:n:{key}:{step}")])
        else:
            rows.append([_btn(("● " if cur == v else "○ ") + label, f"set:v:{key}:{v}")
                         for v, label in item[2].items()])
    if page == "raid" and antiraid.active(core, chat_id):
        rows.append([_btn("🔓 Идёт рейд — снять режим", "set:raidoff")])
    rows.append([_btn("‹ Назад", "set:p:main"), _btn("✖️ Закрыть", "set:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("set:"))
async def on_setting(call: CallbackQuery, core: Core):
    msg = call.message
    if not msg:
        return await call.answer()
    chat_id, uid = msg.chat.id, call.from_user.id
    if not core.has_access(chat_id, uid, "настройки"):
        return await call.answer("Недостаточно прав.", show_alert=True)
    parts = call.data.split(":")
    kind = parts[1]
    key = parts[2] if len(parts) > 2 else ""
    if kind == "close":
        await call.answer()
        try:
            await msg.delete()
        except Exception:
            pass
        return
    if kind == "p":
        page = key
    elif kind == "raidoff":
        antiraid.stop(core, chat_id)
        core.audit(chat_id, uid, "антирейд", "режим снят", "chat")
        page = "raid"
    elif key in _KIND and _KIND[key][0] == kind:
        page = _PAGE_OF[key]
        if kind == "t":
            value = 0 if core.get(chat_id, key) else 1
        elif kind == "n":
            lo, hi = RANGES.get(key, (0, 10**6))
            value = min(max(core.get(chat_id, key) + int(parts[3]), lo), hi)
        else:
            value = parts[3]
        core.set_setting(chat_id, key, value, uid, "chat")
        if key == "antiraid" and not value:
            antiraid.stop(core, chat_id)
    else:
        return await call.answer()
    try:
        await msg.edit_text(title(page), reply_markup=build_keyboard(core, chat_id, page))
    except Exception:
        pass   # «message is not modified» и подобное
    await call.answer()
