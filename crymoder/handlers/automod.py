"""Автомодерация: антифлуд, ссылки, инвайты, запрещённые слова. Вызывается из общего конвейера сообщений
(events.on_group_message) после защиты чата и до разбора команд. Наказания идут через Core (варны, муты),
поэтому лимит предупреждений, ранги и журнал у автомодерации и ручных команд общие."""
from __future__ import annotations

import re
import time
from collections import defaultdict, deque

from aiogram import Bot
from aiogram.enums import MessageEntityType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from .. import badwords
from ..badwords import find_bad_word  # noqa: F401  (используется в тестах и команде)
from ..core import Core
from ..links import allowed_for, link_allowed
from ..utils import is_anonymous_admin, is_staff, notify

INVITE_RE = re.compile(r"(?:t\.me|telegram\.me|telegram\.dog)/(?:\+|joinchat/|[A-Za-z0-9_]{4,})", re.IGNORECASE)
FLOOD_MUTE_SECONDS = 300
NOTICE_TTL = 10

ALBUM_TTL = 60
BURST_SECONDS = 10

_flood: dict[tuple[int, int], deque[tuple[float, list[int], str | None]]] = defaultdict(deque)
_burst: dict[tuple[int, int], float] = {}                 # до какого момента дочищать хвост флуда
_albums: dict[tuple[int, str], tuple[float, list[int], bool]] = {}   # (чат, альбом) -> (время, id, наказан)


def flood_hit(chat_id: int, user_id: int, limit: int, window: int, now: float | None = None,
              message_id: int = 0, album: str | None = None) -> list[int] | None:
    """Учитывает сообщение (альбом — за одно). При флуде возвращает id всех сообщений серии."""
    now = time.monotonic() if now is None else now
    q = _flood[(chat_id, user_id)]
    while q and now - q[0][0] > window:
        q.popleft()
    same = next((e for e in q if album and e[2] == album), None)
    if same:
        same[1].append(message_id)
        return None
    q.append((now, [message_id], album))
    if len(q) >= limit:
        ids = [i for e in q for i in e[1] if i]
        q.clear()
        return ids
    return None


def is_flooding(chat_id: int, user_id: int, limit: int, window: int, now: float | None = None) -> bool:
    return flood_hit(chat_id, user_id, limit, window, now) is not None


def _album(chat_id: int, group: str, message_id: int, now: float):
    for key in [k for k, v in _albums.items() if now - v[0] > ALBUM_TTL]:
        del _albums[key]
    _, ids, punished = _albums.get((chat_id, group), (now, [], False))
    if message_id not in ids:
        ids.append(message_id)
    _albums[(chat_id, group)] = (now, ids, punished)
    return ids, punished


def has_link(message: Message, allowed: list[str] = ()) -> bool:
    """Есть ссылка, которой нет в белом списке."""
    for text, entities in ((message.text, message.entities), (message.caption, message.caption_entities)):
        for e in entities or []:
            if e.type == MessageEntityType.URL:
                if not link_allowed(e.extract_from(text or ""), allowed):
                    return True
            elif e.type == MessageEntityType.TEXT_LINK and not link_allowed(e.url or "", allowed):
                return True
    return False


_FULL_LINK = re.compile(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/[^\s<>\"']+", re.IGNORECASE)


def has_invite(message: Message, allowed: list[str] = ()) -> bool:
    text = message.text or message.caption or ""
    entities = (message.entities or []) + (message.caption_entities or [])
    urls = [e.url for e in entities if e.type == MessageEntityType.TEXT_LINK and e.url]
    for source in [text, *urls]:
        for m in _FULL_LINK.finditer(source):
            link = m.group(0).rstrip(".,!?;:)")
            if INVITE_RE.search(link) and not link_allowed(link, allowed):
                return True
    return False


LINKED_TTL = 600
_linked: dict[int, tuple[float, int | None]] = {}


async def is_foreign_forward(bot: Bot, message: Message) -> bool:
    """Пересылка из канала, не привязанного к этому чату."""
    origin = message.forward_origin
    if not origin or getattr(origin, "type", "") != "channel":
        return False
    chat_id = message.chat.id
    at, linked = _linked.get(chat_id, (None, None))
    if at is None or time.monotonic() - at > LINKED_TTL:
        try:
            linked = (await bot.get_chat(chat_id)).linked_chat_id
        except TelegramAPIError:
            return False                # не знаем привязанный канал — не наказываем вслепую
        _linked[chat_id] = (time.monotonic(), linked)
    return origin.chat.id not in (chat_id, linked)


async def check(core: Core, bot: Bot, message: Message, edited: bool = False) -> bool:
    """Применяет автомодерацию. True — сообщение признано нарушением (дальше его разбирать не нужно)."""
    chat = message.chat
    user = message.from_user
    if (
        not user
        or user.is_bot
        or is_anonymous_admin(message)
        or message.is_automatic_forward          # пересылки из привязанного канала
        or message.sender_chat                   # сообщения от имени каналов
        or core.rank_of(chat.id, user.id) >= 1   # модераторы бота
        or await is_staff(bot, chat.id, user.id)  # любые админы Telegram
    ):
        return False

    get = core.get
    text = message.text or message.caption or ""

    now = time.monotonic()
    key = (chat.id, user.id)
    group = message.media_group_id
    album_ids, album_punished = _album(chat.id, group, message.message_id, now) if group else ([], False)

    async def delete(ids: list[int]) -> bool:
        ok = True
        for i in range(0, len(ids), 100):
            try:
                await bot.delete_messages(chat.id, ids[i:i + 100])
            except TelegramAPIError:
                ok = False
        return ok

    if album_punished:                # остальные части уже наказанного альбома: удаляем без нового варна
        await delete([message.message_id])
        return True

    async def punish_message(reason: str) -> bool:
        try:
            await message.delete()
        except TelegramAPIError:
            return False  # нет прав удалять — не наказываем вслепую
        if group:
            _albums[(chat.id, group)] = (now, album_ids, True)
            rest = [i for i in album_ids if i != message.message_id]
            if rest:
                await delete(rest)
        r = await core.warn(chat.id, user.id, 0, None, reason, "auto")
        await notify(bot, chat.id, r.text, ttl=NOTICE_TTL)
        return True

    # 1. Антифлуд (правки не считаются)
    if not edited and get(chat.id, "antiflood"):
        if _burst.get(key, 0) > now:  # сообщения, отправленные до того, как подействовал мут
            await delete([message.message_id])
            return True
        ids = flood_hit(chat.id, user.id, get(chat.id, "flood_limit"), get(chat.id, "flood_window"),
                        message_id=message.message_id, album=group)
        if ids is not None:
            r = await core.mute(chat.id, user.id, 0, FLOOD_MUTE_SECONDS, "флуд", "auto")
            if r.ok:
                _burst[key] = now + BURST_SECONDS
                await notify(bot, chat.id, r.text, ttl=NOTICE_TTL)
            await delete(ids)
            return True

    # 2. Пересылки из чужих каналов
    if get(chat.id, "antiforward") and await is_foreign_forward(bot, message):
        return await punish_message("пересылка из чужого канала")

    allowed = allowed_for(core, chat.id)

    # 3. Инвайт-ссылки на другие чаты / каналы
    if get(chat.id, "antiinvite") and has_invite(message, allowed):
        return await punish_message("реклама / инвайт-ссылка")

    # 4. Любые ссылки
    if get(chat.id, "antilink") and has_link(message, allowed):
        return await punish_message("ссылки запрещены")

    # 5. Запрещённые слова
    if get(chat.id, "badwords") and text:
        words = core.words(chat.id)
        if words and find_bad_word(text, words):
            return await punish_message("запрещённое слово")
        if get(chat.id, "global_badwords") and badwords.find_global(text, core.global_words()):
            return await punish_message("запрещённое слово (общая база)")
    return False
