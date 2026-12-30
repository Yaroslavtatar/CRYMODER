"""Автомодерация 0.6: правки, альбомы, флуд, разрядка, белый список, капча, антирейд, репорты."""
import asyncio
import time

from aiogram import Bot
from aiogram.methods import BanChatMember, DeleteMessage, DeleteMessages, RestrictChatMember
from aiogram.types import Update, User

from crymoder.badwords import find_bad_word, find_global
from crymoder.config import Config
from crymoder.core import Core
from crymoder.db import DB
from crymoder.handlers import antiraid, automod
from crymoder.handlers.events import build_dispatcher
from crymoder.links import link_allowed

from test_smoke import ADMIN, CHAT, Fake, upd


def test_spaced_and_links():
    for bad in ("х у й", "х.у.й", "а х у й", "б л я"):
        assert find_global(bad), bad
    for ok in ("я и он тут", "а в и б", "привет всем"):
        assert not find_global(ok), ok
    assert find_bad_word("с п а м", ["спам"])
    assert not find_global("варианты: а, б, л, я")
    assert not link_allowed("https://evil.ru\\@example.com", ["example.com"])
    assert not link_allowed("t.me/goodchat/../evilchat", ["t.me/goodchat"])
    assert not link_allowed("youtube.com/watch?v=evil", ["youtube.com/watch?v=good"])
    assert link_allowed("https://www.example.com/a", ["example.com"])
    assert not link_allowed("example.com.evil.ru", ["example.com"])
    assert not link_allowed("https://example.com@evil.ru", ["example.com"])
    assert not link_allowed("t.me/goodchat_evil", ["t.me/goodchat"])


def test_album_counts_once():
    assert all(automod.flood_hit(-1, 1, 3, 8, now=1.0 + i / 10, message_id=i, album="a") is None for i in range(10))
    assert automod.flood_hit(-1, 1, 3, 8, now=3.0, message_id=20) is None
    assert automod.flood_hit(-1, 1, 3, 8, now=3.1, message_id=21) == [*range(1, 10), 20, 21]


def _join(uid, n):
    u = {"id": uid, "is_bot": False, "first_name": f"u{uid}"}
    return {"update_id": n, "chat_member": {
        "chat": {"id": CHAT, "type": "supergroup", "title": "T"}, "from": u, "date": int(time.time()),
        "old_chat_member": {"status": "left", "user": u}, "new_chat_member": {"status": "member", "user": u}}}


def _press(uid, data, n):
    return {"update_id": n, "callback_query": {
        "id": str(n), "chat_instance": "c", "data": data, "from": {"id": uid, "is_bot": False, "first_name": "x"},
        "message": {"message_id": 9, "date": int(time.time()),
                    "chat": {"id": CHAT, "type": "supergroup", "title": "T"}, "text": "c"}}}


async def scenario(tmp):
    db = DB(str(tmp / "p.db"))
    sess = Fake()
    bot = Bot("1:" + "A" * 35, session=sess)
    bot._me = User(id=999, is_bot=True, first_name="bot", username="crymoder_bot")
    core = Core(db, bot, Config("1:x", frozenset(), "", None, "INFO"))
    core.me_id, core.me_username = 999, "crymoder_bot"
    dp = build_dispatcher(core, core.config)

    async def feed(d):
        sess.calls.clear()
        await dp.feed_update(bot, Update.model_validate(d, context={"bot": bot}))

    def has(kind):
        return any(isinstance(c, kind) for c in sess.calls)

    # правка с матом удаляется
    await feed(upd(11, "привет"))
    assert not has(DeleteMessage)
    d = upd(11, "х у й")
    d["edited_message"] = d.pop("message")
    await feed(d)
    assert has(DeleteMessage) and len(core.active_warns(CHAT, 11)) == 1

    # флуд: мут и удаление всей серии
    for i in range(6):
        await feed(upd(12, f"m{i}"))
    assert has(RestrictChatMember) and any(isinstance(c, DeleteMessages) and len(c.message_ids) == 6 for c in sess.calls)

    # неверный ответ дважды — кик
    await feed(_join(20, 500))
    assert core.captcha_get(CHAT, 20)["answer"]
    await feed(_press(20, "cap:20:nope", 501))
    assert core.captcha_get(CHAT, 20) and not has(BanChatMember)
    await feed(_press(20, "cap:20:nope", 502))
    assert core.captcha_get(CHAT, 20) is None and has(BanChatMember)

    # антирейд «close»: третий вход за минуту не пускаем
    antiraid.stop(core, CHAT)
    core.put(CHAT, "antiraid", 1)
    core.put(CHAT, "antiraid_joins", 3)
    core.put(CHAT, "antiraid_action", "close")
    for n, uid in enumerate((31, 32, 33)):
        await feed(_join(uid, 600 + n))
    assert antiraid.active(core, CHAT) and has(BanChatMember) and core.captcha_get(CHAT, 33) is None
    await feed(_press(40, "raid:off", 700))
    assert antiraid.active(core, CHAT), "обычный участник не снимает режим"
    core.db.execute("INSERT OR REPLACE INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,2,0,0)", (CHAT, ADMIN))
    await feed(_press(ADMIN, "raid:off", 701))
    assert not antiraid.active(core, CHAT)

    # режим держится, пока идут входы, и снимается после тишины
    for n, uid in enumerate((34, 35, 36)):
        await feed(_join(uid, 710 + n))
    await antiraid.expire(core, bot)
    assert antiraid.active(core, CHAT)
    core.db.execute("UPDATE raids SET until=? WHERE chat_id=?", (int(time.time()) - 1, CHAT))
    await antiraid.expire(core, bot)
    assert not antiraid.active(core, CHAT) and db.scalar("SELECT COUNT(*) FROM raids") == 0

    # текстовые команды, подсказка при опечатке, меню по разделам
    await feed(upd(ADMIN, "капча эмодзи"))
    assert core.get(CHAT, "captcha_type") == "emoji"
    await feed(upd(ADMIN, "-пересылки"))
    assert core.get(CHAT, "antiforward") == 1
    await feed(upd(ADMIN, "!антирей"))
    assert any("антирейд" in getattr(c, "text", "") for c in sess.calls)
    await feed(_press(ADMIN, "set:v:captcha_type:math", 720))
    assert core.get(CHAT, "captcha_type") == "math"
    await feed(_press(40, "set:v:captcha_type:button", 721))
    assert core.get(CHAT, "captcha_type") == "math"

    # репорт: кнопки только модераторам
    await feed(upd(50, "!репорт спам", reply_to=51))
    rid = db.scalar("SELECT MAX(id) FROM reports")
    assert rid
    await feed(_press(50, f"rp:ban:{rid}", 800))
    assert not has(BanChatMember)
    await feed(_press(ADMIN, f"rp:ban:{rid}", 801))
    assert has(BanChatMember) and db.scalar("SELECT closed FROM reports WHERE id=?", (rid,)) == 1
    for r in dp.sub_routers:          # роутеры модулей общие: освобождаем для других тестов
        r._parent_router = None
    db.close()


def test_protection_scenario(tmp_path):
    asyncio.run(scenario(tmp_path))
