"""Получение пользователей чата: админы в списке, проверка статусов, счётчик Telegram, фильтры панели."""
import asyncio
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from crymoder.config import Config
from crymoder.core import Core
from crymoder.db import DB
from crymoder.web.main import create_app

CHAT, OWNER = -1001, 1


def user(uid, name, bot=False):
    return NS(id=uid, first_name=name, last_name=None, username=None, is_bot=bot)


class TgBot:
    """Минимальный Telegram: создатель 10, админ 11, бот-админ 12; участник 20 вышел, 21 на месте."""
    def __init__(self):
        self.status = {20: "left", 21: "member", 22: "kicked"}

    async def get_chat_administrators(self, chat_id):
        return [NS(status="creator", user=user(10, "Создатель"), can_restrict_members=True),
                NS(status="administrator", user=user(11, "Админ"), can_restrict_members=True),
                NS(status="administrator", user=user(12, "Бот", bot=True), can_restrict_members=False)]

    async def get_chat_member_count(self, chat_id):
        return 42

    async def get_chat_member(self, chat_id, uid):
        if uid == 23:
            raise RuntimeError("Bad Request: user not found")
        return NS(status=self.status.get(uid, "member"), user=user(uid, f"u{uid}"))

    def __getattr__(self, name):
        async def f(*a, **kw):
            return True
        return f


def make(tmp_path):
    db = DB(str(tmp_path / "m.db"))
    cfg = Config("1:x", frozenset({OWNER}), str(tmp_path / "m.db"), None, "INFO",
                 public_url="http://panel.test", super_admins=frozenset({OWNER}))
    core = Core(db, TgBot(), cfg)
    core.me_id = 999
    core.ensure_chat(CHAT, "Чат")
    return core


def add_member(core, uid, msgs=0):
    core.db.execute("INSERT OR IGNORE INTO users(user_id,first_name,first_seen) VALUES(?,?,0)", (uid, f"u{uid}"))
    core.db.execute("INSERT INTO members(chat_id,user_id,first_seen,last_seen,msg_count,joined_at) VALUES(?,?,1,1,?,1)",
                    (CHAT, uid, msgs))


def ids(core):
    return {r["user_id"] for r in core.db.query("SELECT user_id FROM members WHERE chat_id=? AND left=0", (CHAT,))}


def test_admins_land_in_members_without_messages(tmp_path):
    core = make(tmp_path)
    asyncio.run(core.sync_admins(CHAT))
    assert ids(core) == {10, 11}          # бот-админ в список людей не попадает
    assert core.rank_of(CHAT, 10) == 5 and core.rank_of(CHAT, 11) == 2
    assert {m["user_id"] for m in core.members_list(CHAT)["items"]} == {10, 11}


def test_sync_members_marks_gone_and_counts(tmp_path):
    core = make(tmp_path)
    for u in (20, 21, 22, 23):
        add_member(core, u, msgs=3)
    res = asyncio.run(core.sync_members(CHAT, limit=50))
    assert res["telegram"] == 42 and core.tg_count(CHAT) == 42
    assert res["removed"] == 3            # 20 вышел, 22 исключён, 23 не найден
    assert 21 in ids(core) and not ({20, 22, 23} & ids(core))
    assert {10, 11} <= ids(core)


def test_members_list_keeps_users_without_profile_and_filters(tmp_path):
    core = make(tmp_path)
    add_member(core, 30, msgs=0)
    core.db.execute("INSERT INTO members(chat_id,user_id,first_seen,last_seen,msg_count,joined_at) VALUES(?,?,1,1,5,1)",
                    (CHAT, 31))           # записи в users нет: раньше такой участник пропадал из списка
    d = core.members_list(CHAT)
    assert d["total"] == 2 and {m["user_id"] for m in d["items"]} == {30, 31}
    assert [m["user_id"] for m in core.members_list(CHAT, flt="silent")["items"]] == [30]
    assert [m["user_id"] for m in core.members_list(CHAT, sort="msgs")["items"]] == [31, 30]
    core.db.execute("INSERT INTO mutes(chat_id,user_id,by_id,reason,until,created_at) VALUES(?,?,?,?,?,?)",
                    (CHAT, 30, 0, "", 0, 1))
    assert [m["user_id"] for m in core.members_list(CHAT, flt="muted")["items"]] == [30]


def test_upsert_member_and_left(tmp_path):
    core = make(tmp_path)
    core.upsert_member(CHAT, user(50, "Новый"), joined=True, invited_by=11)
    assert 50 in ids(core)
    core.mark_left(CHAT, 50)
    assert 50 not in ids(core)
    core.upsert_member(CHAT, user(50, "Новый"), joined=True)
    assert 50 in ids(core)
    assert core.db.scalar("SELECT invited_by FROM members WHERE chat_id=? AND user_id=?", (CHAT, 50)) == 11


def test_panel_sync_stats_and_overview(tmp_path):
    core = make(tmp_path)
    add_member(core, 21, msgs=2)
    core.db.execute("INSERT INTO web_tokens(token,user_id,expires_at) VALUES('t',?,9999999999)", (OWNER,))
    c = TestClient(create_app(core), follow_redirects=False)
    assert c.get("/login?t=t").status_code == 303
    o = c.get(f"/api/chats/{CHAT}/overview").json()
    assert o["tg_members"] == 42
    r = c.post(f"/api/chats/{CHAT}/members/sync", json={})
    assert r.status_code == 200 and r.json()["telegram"] == 42 and {10, 11} <= ids(core)
    assert c.post(f"/api/chats/{CHAT}/members/sync", json={}).status_code == 429   # защита от частых вызовов
    st = c.get(f"/api/chats/{CHAT}/stats").json()
    assert len(st["activity"]) == 14 and set(st["flow"]) == {"joined", "left"}
    m = c.get(f"/api/chats/{CHAT}/members?flt=staff&sort=name").json()
    assert {x["user_id"] for x in m["items"]} == {10, 11}
