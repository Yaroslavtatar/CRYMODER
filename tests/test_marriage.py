"""Браки (меню, семья, дети, развод), редактор команд и бан админов — без Telegram."""
import asyncio
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from crymoder import commands as handlers, marriage
from crymoder.config import Config
from crymoder.core import Core
from crymoder.db import DB
from crymoder.web.main import create_app

CHAT = -1001
CONFIG = Config("1:x", frozenset({1}), ":memory:", None, "INFO", public_url="http://panel.test",
                super_admins=frozenset({1}))
CALLS = []
FAIL = {}          # имя метода -> список ошибок, которые он выбросит по очереди


class FakeBot:
    def __getattr__(self, name):
        async def f(*a, **kw):
            CALLS.append((name, a, kw))
            if FAIL.get(name):
                raise Exception(FAIL[name].pop(0))
            if name == "send_message":
                return NS(message_id=5000 + len(CALLS))
            if name == "get_chat_administrators":
                return []
            return True
        return f


def U(i, un=None):
    return NS(id=i, username=un, first_name=un or f"u{i}", last_name=None, is_bot=False)


NAMES = {1: "boss", 2: "mod", 3: "user", 4: "victim", 5: "extra"}
_mid = [100]


def M(text, uid, reply=None):
    _mid[0] += 1
    return NS(text=text, caption=None, from_user=U(uid, NAMES.get(uid)), chat=NS(id=CHAT, type="supergroup", title="T"),
              message_id=_mid[0], reply_to_message=reply, entities=None, caption_entities=None,
              is_topic_message=False, message_thread_id=None)


def texts():
    out = []
    for n, a, kw in CALLS:
        if n == "send_message":
            out.append(str(kw.get("text") or (a[1] if len(a) > 1 else "")))
        elif n == "edit_message_text":
            out.append(str(a[0] if a else kw.get("text")))
    return " | ".join(out)


def make():
    core = Core(DB(":memory:"), FakeBot(), CONFIG)
    core.me_id = 999
    core.me_username = "crymoder_bot"
    for i, n in NAMES.items():
        core.reg_user(U(i, n))
        core.upsert_member(CHAT, U(i, n))
    core.ensure_chat(CHAT, "T")
    core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,5,1,0)", (CHAT, 1))
    core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,2,1,0)", (CHAT, 2))
    marriage.PENDING.clear(), marriage.PROPOSALS.clear(), marriage.TOKENS.clear()
    FAIL.clear()
    return core


async def say(core, text, uid, reply=None):
    CALLS.clear()
    await handlers.handle_message(core, core.bot, M(text, uid, reply))
    return texts()


async def press(core, data, uid):
    CALLS.clear()
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    cq = NS(data=data, from_user=U(uid, NAMES.get(uid)), answer=answer,
            message=NS(chat=NS(id=CHAT), message_id=77))
    await marriage.on_family(cq, core) if data.startswith("fm:") else await marriage.on_marry(cq, core)
    return texts(), answers


def run(coro):
    return asyncio.run(coro)


def wed(core, a=3, b=4):
    assert marriage.register(core, CHAT, a, b) is None
    return marriage.pair_row(core, CHAT, a, b)


def test_propose_and_accept_button():
    async def main():
        core = make()
        t = await say(core, "!брак", 3, reply=M("я", 4))
        assert "предлагает" in t
        t, _ = await press(core, "mr:y:3:4", 5)          # чужой не может принять
        assert marriage.active(core, CHAT, 3) is None
        t, _ = await press(core, "mr:y:3:4", 4)
        assert "теперь в браке" in t and marriage.active(core, CHAT, 3)
        t = await say(core, "!брак", 5, reply=M("я", 3))
        assert "уже состоит" in t
    run(main())


def test_propose_accept_by_command():
    async def main():
        core = make()
        await say(core, "!брак", 3, reply=M("я", 4))
        t = await say(core, "!брак да", 4)
        assert "теперь в браке" in t
        t = await say(core, "!брак да", 5)
        assert "никто не предлагал" in t
    run(main())


def test_card_menu_more_and_family():
    async def main():
        core = make()
        wed(core)
        core.db.execute("UPDATE marriages SET at=? WHERE chat_id=?", (marriage.now() - 11 * 86400 - 3 * 3600, CHAT))
        t = await say(core, "!мой брак", 3)
        assert "Брак между" in t and "11 дней 3 ч" in t and "Следующая" not in t
        t, _ = await press(core, "fm:m:3:4", 5)          # подробности видит любой
        assert "Молодожёны" in t and "Зелёная свадьба" in t and "Через 18 дней" in t
        t, a = await press(core, "fm:f:3:4", 5)          # а управлять — только супруги
        assert "Семья" not in t and a
        t, _ = await press(core, "fm:f:3:4", 3)
        assert "без названия" in t and "Дети (0/6)" in t
    run(main())


def test_family_title_and_about():
    async def main():
        core = make()
        wed(core)
        t = await say(core, "!брак название Крепкие орешки", 3)
        assert "Крепкие орешки" in t
        assert marriage.active(core, CHAT, 3)["title"] == "Крепкие орешки"
        t = await say(core, "!брак описание Любим друг друга", 4)
        assert marriage.active(core, CHAT, 3)["about"] == "Любим друг друга"
        # через кнопку: бот просит ответить на сообщение
        t, _ = await press(core, "fm:nm:3:4", 3)
        prompt = marriage.PENDING[(CHAT, 3)]["prompt"]
        assert prompt
        await say(core, "Новое имя", 3)                        # не ответом — игнорируется
        assert marriage.active(core, CHAT, 3)["title"] == "Крепкие орешки"
        CALLS.clear()
        handled = await marriage.pending_input(core, core.bot, M("Новое имя", 3, reply=NS(message_id=prompt)))
        assert handled and marriage.active(core, CHAT, 3)["title"] == "Новое имя"
        await say(core, "!брак название -", 3)
        assert marriage.active(core, CHAT, 3)["title"] == ""
        t = await say(core, "!брак название х", 5)
        assert "не в браке" in t
    run(main())


def test_kids_need_partner_consent():
    async def main():
        core = make()
        wed(core)
        t = await say(core, "!ребёнок м Вася", 3)
        assert "Вася" in t and "согласны" in t
        tok = next(iter(marriage.TOKENS))
        t, a = await press(core, f"fm:ky:{tok}", 3)       # инициатор не может согласиться за партнёра
        assert not marriage.kids_of(core, marriage.active(core, CHAT, 3))
        marriage.TOKENS[tok]["until"] = marriage.now() + 100
        t, _ = await press(core, f"fm:ky:{tok}", 4)
        kids = marriage.kids_of(core, marriage.active(core, CHAT, 3))
        assert len(kids) == 1 and kids[0]["name"] == "Вася" and kids[0]["gender"] == "m"
        t = await say(core, "!семья", 4)
        assert "Вася" in t and "Дети (1/6)" in t
        # отказ и лимит
        await say(core, "!ребёнок ж Маша", 4)
        tok = next(iter(marriage.TOKENS))
        t, _ = await press(core, f"fm:kn:{tok}", 3)
        assert len(marriage.kids_of(core, marriage.active(core, CHAT, 3))) == 1
        core.put(CHAT, "marriage_kids_max", 1)
        t = await say(core, "!ребёнок ж Маша", 4)
        assert "максимум" in t
        # удаление
        t, _ = await press(core, f"fm:kdy:3:4:{kids[0]['id']}", 3)
        assert not marriage.kids_of(core, marriage.active(core, CHAT, 3))
    run(main())


def test_divorce_restore_and_expiry():
    async def main():
        core = make()
        wed(core)
        t = await say(core, "!развод", 3)
        assert "больше не в браке" in t and marriage.active(core, CHAT, 4) is None
        t = await say(core, "!мой брак", 3)
        assert "восстановить" in t
        t, _ = await press(core, "fm:rs:3:4", 4)
        assert "Брак восстановлен" in t and marriage.active(core, CHAT, 3)
        # кнопка развода с подтверждением
        t, _ = await press(core, "fm:d:3:4", 3)
        assert "точно" in t and marriage.active(core, CHAT, 3)
        t, _ = await press(core, "fm:dy:3:4", 3)
        assert marriage.active(core, CHAT, 3) is None
        # по истечении 3 дней — окончательно
        core.db.execute("UPDATE marriages SET divorced_at=?", (marriage.now() - 4 * 86400,))
        t, a = await press(core, "fm:rs:3:4", 3)
        assert a and marriage.active(core, CHAT, 3) is None
        core.maintenance()
        assert core.db.scalar("SELECT COUNT(*) FROM marriages") == 0
    run(main())


def test_moderator_commands_and_divorce_mode():
    async def main():
        core = make()
        t = await say(core, "!поженить пару @user @victim", 3)       # у участника нет прав
        assert "прав" in t
        t = await say(core, "!поженить пару @user @victim", 2)
        assert "теперь в браке" in t
        t = await say(core, "!топ браков", 3)
        assert "user" in t and "victim" in t
        await say(core, "-брак рейтинг", 3)
        assert "пока нет браков" in await say(core, "!топ браков", 3)
        t = await say(core, "!браки", 3)
        assert "user" in t                                         # в общем списке пара остаётся
        # режим развода: вышел один
        t = await say(core, "!брак режим развода один", 1)
        assert core.get(CHAT, "marriage_divorce_mode") == "one"
        core.mark_left(CHAT, 4)
        assert marriage.active(core, CHAT, 3) is None
        t = await say(core, "!поженить пару @user @victim", 2)      # восстановление через поженить
        assert "теперь в браке" in t
        core.put(CHAT, "marriage_divorce_mode", "off")
        t = await say(core, "!развести пару @user", 2)
        assert "разведены" in t
        # сброс всех браков — только ранг 4+, с подтверждением
        t = await say(core, "!сброс браков", 2)
        assert "прав" in t
    run(main())


def test_module_off_silences_marriage():
    async def main():
        core = make()
        await say(core, "!-модуль браки", 1)
        t = await say(core, "!брак", 3, reply=M("я", 4))
        assert t == ""
    run(main())


def test_owner_can_ban_admin_and_demote_first():
    async def main():
        core = make()
        core.db.execute("UPDATE chats SET creator_id=1 WHERE chat_id=?", (CHAT,))
        # коллега-админ ранга 5 (не создатель)
        core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,5,1,0)", (CHAT, 5))
        FAIL["ban_chat_member"] = ["Bad Request: user is an administrator of the chat"]
        CALLS.clear()
        r = await core.ban(CHAT, 5, 1, None, "тест")
        assert r.ok, r.text
        names = [c[0] for c in CALLS]
        assert names.count("promote_chat_member") == 1 and names.count("ban_chat_member") == 2
        assert core.rank_of(CHAT, 5) == 0                      # забаненный теряет ранг
        # админ Telegram (ранг 2) тоже банится владельцем
        r = await core.ban(CHAT, 2, 1)
        assert r.ok
        # обычный модератор не может наказать равного или выше
        core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,2,1,0)", (CHAT, 3))
        assert not (await core.ban(CHAT, 3, 4)).ok
        # владельца чата наказать нельзя никому, кроме него самого
        core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,5,1,0)", (CHAT, 5))
        core.db.execute("UPDATE chats SET creator_id=5 WHERE chat_id=?", (CHAT,))
        r = await core.ban(CHAT, 5, 3)
        assert not r.ok
        core.db.execute("DELETE FROM ranks WHERE user_id=1")
        core.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,5,1,0)", (CHAT, 4))
        r = await core.ban(CHAT, 5, 4)
        assert not r.ok and "владельц" in r.text.lower()
    run(main())


def test_ban_admin_not_demotable_gives_clear_error():
    async def main():
        core = make()
        FAIL["ban_chat_member"] = ["Bad Request: user is an administrator of the chat"]
        FAIL["promote_chat_member"] = ["Bad Request: CHAT_ADMIN_REQUIRED"]
        r = await core.ban(CHAT, 3, 1)
        assert not r.ok and "вручную" in r.text
        assert core.db.scalar("SELECT COUNT(*) FROM bans") == 0
    run(main())


def test_command_editor_gate_and_web():
    async def main():
        core = make()
        r = core.set_cmd_cfg(CHAT, "брак", 1, {"cooldown": 60, "cd_scope": "chat", "delete_msg": True})
        assert r.ok
        t = await say(core, "!брак", 3, reply=M("я", 4))
        assert "предлагает" in t
        assert any(c[0] == "delete_message" for c in CALLS)
        t = await say(core, "!брак", 5, reply=M("я", 4))
        assert "будет доступна" in t
        core.set_cmd_cfg(CHAT, "брак", 1, {"cooldown": 0, "deny_users": "3"})
        assert await say(core, "!брак", 3, reply=M("я", 4)) == ""
        core.set_cmd_cfg(CHAT, "брак", 1, {"deny_users": "", "allow_topics": "12"})
        assert await say(core, "!брак", 3, reply=M("я", 4)) == ""         # не та тема
        core.reset_cmd_cfg(CHAT, "брак", 1)
        assert core.cmd_cfg(CHAT, "брак")["cooldown"] == 0
        assert not core.set_cmd_cfg(CHAT, "брак", 1, {"cooldown": "abc"}).ok
        core.set_cmd_cfg(CHAT, "мой брак", 1, {"hidden": True})
        t = await say(core, "!модули браки", 3)
        assert "✅ твой брак" in t and "мой брак</" not in t and "✅ мой брак" not in t and "❌ мой брак" not in t
    run(main())


def test_web_cmdcfg():
    core = make()
    app = create_app(core)
    web = TestClient(app)
    tok = "t1"
    core.db.execute("INSERT INTO web_tokens(token,user_id,expires_at) VALUES(?,?,?)", (tok, 1, marriage.now() + 600))
    web.get(f"/login?t={tok}", follow_redirects=False)
    r = web.get(f"/api/chats/{CHAT}/cmdcfg", params={"code": "брак"})
    assert r.status_code == 200 and r.json()["cooldown"] == 0
    r = web.post(f"/api/chats/{CHAT}/cmdcfg", json={"code": "брак", "rank": 1, "cooldown": 30, "hidden": True,
                                                     "deny_topics": "5, 7"})
    assert r.json()["ok"]
    cfg = core.cmd_cfg(CHAT, "брак")
    assert cfg["cooldown"] == 30 and cfg["hidden"] == 1 and cfg["deny_topics"] == "5,7"
    assert core.required_rank(CHAT, "брак") == 1
    r = web.post(f"/api/chats/{CHAT}/cmdcfg/reset", json={"code": "брак"})
    assert r.json()["ok"] and core.cmd_cfg(CHAT, "брак")["cooldown"] == 0 and core.required_rank(CHAT, "брак") == 0
    assert web.get(f"/api/chats/{CHAT}/cmdcfg", params={"code": "нет такой"}).status_code == 400
