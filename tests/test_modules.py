"""Модули (развлечения, РП, заметки, браки…), общая база слов и панель модулей."""
import asyncio
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from crymoder import badwords, commands as handlers, extra
from crymoder.config import Config
from crymoder.core import Core
from crymoder.db import DB
from crymoder.web.main import create_app

CHAT = -1001
CONFIG = Config("1:x", frozenset({1}), ":memory:", None, "INFO", public_url="http://panel.test",
                super_admins=frozenset({1}))
CALLS = []


class FakeBot:
    def __getattr__(self, name):
        async def f(*a, **kw):
            CALLS.append((name, a, kw))
            if name == "get_chat_administrators":
                return []
            if name == "get_chat_member_count":
                return 4
            return True
        return f


def U(i, un=None):
    return NS(id=i, username=un, first_name=un or f"u{i}", last_name=None, is_bot=False)


_mid = [100]


def M(text, uid, reply=None):
    _mid[0] += 1
    return NS(text=text, caption=None, from_user=U(uid, {1: "boss", 2: "mod", 3: "user", 4: "victim"}.get(uid)),
              chat=NS(id=CHAT, type="supergroup", title="Test"), message_id=_mid[0], reply_to_message=reply,
              entities=None, caption_entities=None, is_topic_message=False, message_thread_id=None)


def texts():
    return " | ".join(str(kw.get("text") or (a[1] if len(a) > 1 else "")) for n, a, kw in CALLS
                      if n == "send_message")


def make():
    db = DB(":memory:")
    core = Core(db, FakeBot(), CONFIG)
    core.me_id = 999
    core.me_username = "crymoder_bot"
    for i, n in ((1, "boss"), (2, "mod"), (3, "user"), (4, "victim")):
        core.reg_user(U(i, n))
        core.upsert_member(CHAT, U(i, n))
    core.ensure_chat(CHAT, "Test")
    core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,5,1,0)", (CHAT, 1))
    core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,2,1,0)", (CHAT, 2))
    return core


async def say(core, text, uid, reply=None):
    CALLS.clear()
    handled = await handlers.handle_message(core, core.bot, M(text, uid, reply))
    return handled, texts()


def run(coro):
    return asyncio.run(coro)


def test_badwords_global_base():
    assert badwords.find_global("ты хуууй") == "хуй*"
    assert badwords.find_global("пиздeц") == "пизд*"          # латинская «e» внутри русского слова
    assert badwords.find_global("hello world, ebay") is None   # чистая латиница не трогается
    assert badwords.find_global("хлеб и похлёбка") is None
    assert badwords.find_global("казино тут", extra=["казино"]) == "казино"
    assert badwords.find_bad_word("Спамеры!", ["спам*"]) == "спам*"
    assert badwords.find_bad_word("спамер", ["спам"]) is None


def test_global_words_commands_and_automod_flag():
    async def main():
        core = make()
        h, t = await say(core, "!+глслово тест*", 2)            # ранг 2 — не хватает прав
        assert core.global_words() == [] and "прав" in t
        h, t = await say(core, "!+глслово тест*", 1)
        assert core.global_words() == ["тест*"]
        h, t = await say(core, "!глслова", 2)
        assert "тест*" in t
        await say(core, "!-глслово тест*", 1)
        assert core.global_words() == []
        assert core.get(CHAT, "global_badwords") == 1
    run(main())


def test_fun_commands():
    async def main():
        core = make()
        h, t = await say(core, "!кто самый умный", 3)
        assert h and "самый умный" in t
        h, t = await say(core, "!шанс завтра дождь", 3)
        assert "%" in t
        h, t = await say(core, "!выбери чай или кофе", 3)
        assert "чай" in t or "кофе" in t
        h, t = await say(core, "кто", 3)                       # без префикса — не команда
        assert not h or t == ""
        h, t = await say(core, "!пара", 3)
        assert "Пара дня" in t
        h, t2 = await say(core, "!пара", 3)
        assert t == t2                                          # пара дня одна на сутки
    run(main())


def test_rp_builtin_custom_and_toggle():
    async def main():
        core = make()
        h, t = await say(core, "обнять", 3, reply=M("привет", 4))
        assert "обнял" in t and "victim" in t
        h, t = await say(core, "!обнять", 3)
        assert "Укажите цель" in t
        h, t = await say(core, "+рп тык {я} {ткнул|ткнула} {ты}", 2)
        assert "добавлена" in t
        h, t = await say(core, "тык @victim", 3)
        assert "ткнул" in t
        core.db.execute("INSERT INTO profiles(chat_id,user_id,gender) VALUES(?,?,?)", (CHAT, 3, "ж"))
        h, t = await say(core, "тык", 3, reply=M("x", 4))
        assert "ткнула" in t
        h, t = await say(core, "+рп обнять что-то", 2)
        assert "занято" in t
        # выключить одну готовую команду
        core.set_access(CHAT, "рп обнять", 6, 1)
        h, t = await say(core, "обнять", 3, reply=M("привет", 4))
        assert t == ""
        # выключить модуль целиком — молчат и свои команды
        await say(core, "!-модуль рп", 1)
        assert not core.module_on(CHAT, "rp")
        h, t = await say(core, "тык", 3, reply=M("x", 4))
        assert t == ""
        h, t = await say(core, "!модули", 3)
        assert "РП-команды" in t
    run(main())


def test_extra_modules():
    async def main():
        core = make()
        h, t = await say(core, "!+заметка ключи лежат в сейфе", 2)
        assert "сохранена" in t
        h, t = await say(core, "!заметка ключи", 3)
        assert "сейфе" in t
        h, t = await say(core, "!таймер 1h позвонить", 3)
        assert "Таймер" in t and core.db.scalar("SELECT COUNT(*) FROM timers") == 1
        core.db.execute("UPDATE timers SET fire_at=1")
        assert await extra.fire_timers(core, core.bot) == 1
        assert "напоминание" in texts()
        h, t = await say(core, "!брак", 3, reply=M("я", 4))
        assert "предлагает" in t
        # репорт и закрытие
        h, t = await say(core, "!репорт спам", 3, reply=M("реклама", 4))
        assert "принят" in t
        h, t = await say(core, "!репорты", 2)
        assert "№1" in t
        h, t = await say(core, "!репорт закрыть 1", 2)
        assert "закрыт" in t
        # розыгрыши и награды по умолчанию выключены
        h, t = await say(core, "!розыгрыш приз", 2)
        assert core.db.scalar("SELECT COUNT(*) FROM giveaways", default=0) == 0
        await say(core, "!+модуль розыгрыши", 1)
        await say(core, "!розыгрыш 2 приз", 2)
        assert core.db.scalar("SELECT COUNT(*) FROM giveaways") == 1
    run(main())


def test_panel_modules_api():
    core = make()
    client = TestClient(create_app(core))
    core.db.execute("INSERT INTO web_sessions(sid,user_id,expires_at) VALUES('s',1,9999999999)")
    client.cookies.set("sid", "s")
    d = client.get(f"/api/chats/{CHAT}/modules").json()
    codes = {m["code"]: m for m in d["modules"]}
    assert codes["fun"]["enabled"] and not codes["giveaways"]["enabled"]
    assert any(c["code"] == "кто" for c in codes["fun"]["commands"])
    r = client.post(f"/api/chats/{CHAT}/modules", json={"code": "giveaways", "enabled": True}).json()
    assert r["ok"] and core.module_on(CHAT, "giveaways")
    r = client.post(f"/api/chats/{CHAT}/modules/command", json={"code": "кто", "enabled": False}).json()
    assert r["ok"] and core.required_rank(CHAT, "кто") == 6
    assert client.post(f"/api/chats/{CHAT}/modules/command", json={"code": "бан", "enabled": False}).status_code == 400
    r = client.post(f"/api/chats/{CHAT}/rp", json={"trigger": "тык", "template": "{я} {ткнул|ткнула} {ты}"}).json()
    assert r["ok"]
    assert client.get(f"/api/chats/{CHAT}/modules").json()["rp_custom"][0]["trigger"] == "тык"
    assert client.post("/api/admin/words", json={"word": "казино*"}).json()["ok"]
    w = client.get("/api/admin/words").json()
    assert w["words"] == ["казино*"] and w["builtin"] > 10
    # настройки чата не содержат служебных ключей модулей
    keys = [s["key"] for s in client.get(f"/api/chats/{CHAT}/settings").json()]
    assert "global_badwords" in keys and not any(k.startswith("mod_") for k in keys)
