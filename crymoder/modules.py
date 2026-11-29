"""Модули чата: наборы команд, которые включаются и выключаются целиком (как в Iris / Juniper).
Модуль привязан к разделу команд (Command.section). Состояние хранится в настройке chat `mod_<code>`;
отдельные команды модуля выключаются обычным механизмом «доступа команд» (ранг 6)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    code: str
    title: str
    section: str          # раздел в реестре команд
    desc: str
    default: bool = True


MODULES: dict[str, Module] = {m.code: m for m in (
    Module("fun", "Развлечения", "Развлечения", "!кто, шанс, шар, выбери, монетка, инфа, когда, пара дня"),
    Module("rp", "РП-команды", "РП", "обнять, поцеловать, ударить… и свои РП-команды"),
    Module("notes", "Заметки", "Заметки", "именованные заметки чата"),
    Module("bookmarks", "Закладки", "Закладки", "личные закладки на сообщения"),
    Module("timers", "Таймеры", "Таймеры", "напоминания через заданное время"),
    Module("marriage", "Браки", "Браки", "брак, меню «мой брак», семья и дети, развод, топ"),
    Module("duels", "Дуэли", "Дуэли", "дуэли между участниками и их рейтинг"),
    Module("giveaways", "Розыгрыши", "Розыгрыши", "розыгрыши с кнопкой участия", False),
    Module("reports", "Репорты", "Репорты", "жалобы участников на сообщения"),
    Module("awards", "Награды", "Награды", "награды участникам", False),
)}

BY_SECTION: dict[str, Module] = {m.section: m for m in MODULES.values()}


def setting_key(code: str) -> str:
    return "mod_" + code


def find(token: str):
    """Модуль по коду или названию (без регистра)."""
    t = token.strip().lower().replace("ё", "е")
    for m in MODULES.values():
        if t in (m.code, m.title.lower().replace("ё", "е"), m.section.lower().replace("ё", "е")):
            return m
    for m in MODULES.values():
        if m.title.lower().replace("ё", "е").startswith(t) and len(t) >= 3:
            return m
    return None
