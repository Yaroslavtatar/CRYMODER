"""Веб-панель: вход по одноразовой ссылке из бота, JSON API и статическая страница."""
import re
import secrets
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from .. import __version__, badwords, commands, fun, modules, registry  # commands: заполняет реестр команд
from ..core import DISABLED, SETTINGS, Core
from ..utils import now, take_period

STATIC = Path(__file__).parent / "static"
SESSION_TTL = 7 * 86400

# действие панели -> код команды для проверки прав (те же права, что и в чате)
ACTION_CODE = {"warn": "варн", "unwarn": "снять варн", "clear_warns": "снять варн", "mute": "мут",
               "unmute": "снять мут", "ban": "бан", "unban": "разбан", "kick": "кик", "rank": "модер"}
CLEAN_CODE = {"inactive": "кик неактив", "silent": "кик молчунов", "newcomers": "кик новичков",
              "deleted": "кик удалённых", "active": "кик актив"}


def create_app(core: Core) -> FastAPI:
    app = FastAPI(title="CRYMODER", docs_url=None, redoc_url=None, openapi_url=None)
    sync_at: dict[int, int] = {}   # chat_id -> время последней синхронизации участников

    # ---------- авторизация ----------
    def current_user(request: Request) -> int:
        sid = request.cookies.get("sid")
        r = core.db.one("SELECT user_id FROM web_sessions WHERE sid=? AND expires_at>?", (sid, now())) if sid else None
        if not r:
            raise HTTPException(401, "Нужен вход: напишите боту «панель»")
        return r["user_id"]

    def is_super(uid: int) -> bool:
        return uid in core.super_admins

    def is_owner(uid: int) -> bool:
        return uid in core.owners

    def require_super(uid: int) -> None:
        if not is_super(uid):
            raise HTTPException(403, "Раздел только для администраторов сервера")

    def require_owner(uid: int) -> None:
        if not is_owner(uid):
            raise HTTPException(403, "Только для владельца сервера (OWNER_IDS в .env)")

    def target_id(body: dict) -> int:
        try:
            uid = int(body.get("user_id"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Не указан пользователь")
        if uid <= 0:
            raise HTTPException(400, "Некорректный ID")
        return uid

    def chat_rank(chat_id: int, uid: int) -> int:
        return 5 if is_super(uid) else core.rank_of(chat_id, uid)

    def require_chat(chat_id: int, uid: int) -> None:
        # администратор сервера открывает любой чат из базы, в том числе скрытый (бот вышел)
        if not core.db.one("SELECT 1 FROM chats WHERE chat_id=?" + ("" if is_super(uid) else " AND active=1"),
                           (chat_id,)):
            raise HTTPException(404, "Чат не найден")
        if chat_rank(chat_id, uid) < 1:
            raise HTTPException(403, "Нет доступа к этому чату")

    def require_access(chat_id: int, uid: int, code: str) -> None:
        require_chat(chat_id, uid)
        if not is_super(uid) and not core.has_access(chat_id, uid, code):
            raise HTTPException(403, f"Недостаточно прав: «{registry.COMMANDS[code].title}»")

    @app.get("/login")
    async def login(t: str = ""):
        r = core.db.one("SELECT user_id FROM web_tokens WHERE token=? AND expires_at>?", (t, now()))
        if not r:
            return JSONResponse({"error": "Ссылка недействительна или устарела. Напишите боту «панель» ещё раз."},
                                status_code=400)
        core.db.execute("DELETE FROM web_tokens WHERE token=?", (t,))
        sid = secrets.token_urlsafe(32)
        core.db.execute("INSERT INTO web_sessions(sid,user_id,expires_at) VALUES(?,?,?)",
                        (sid, r["user_id"], now() + SESSION_TTL))
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("sid", sid, max_age=SESSION_TTL, httponly=True, samesite="lax",
                        secure=core.config.public_url.startswith("https://") if core.config else False)
        return resp

    @app.post("/api/logout")
    async def logout(request: Request):
        sid = request.cookies.get("sid")
        if sid:
            core.db.execute("DELETE FROM web_sessions WHERE sid=?", (sid,))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie("sid")
        return resp

    # CSRF: изменяющие запросы принимаем только как JSON (браузер не шлёт кросс-сайтовый JSON без CORS)
    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        if request.method == "POST" and request.url.path != "/api/logout":
            if "application/json" not in request.headers.get("content-type", ""):
                return JSONResponse({"detail": "Ожидается JSON"}, status_code=415)
        return await call_next(request)

    # ---------- чтение ----------
    @app.get("/api/me")
    async def me(uid: int = Depends(current_user)):
        if is_super(uid):
            rows = core.db.query("SELECT chat_id FROM chats WHERE active=1 ORDER BY title")
        else:
            rows = core.db.query("SELECT c.chat_id FROM chats c JOIN ranks r ON r.chat_id=c.chat_id"
                                 " WHERE r.user_id=? AND r.rank>=1 AND c.active=1 ORDER BY c.title", (uid,))
        chats = [{"chat_id": r["chat_id"], "title": core.db.scalar("SELECT title FROM chats WHERE chat_id=?",
                                                                   (r["chat_id"],)),
                  "rank": chat_rank(r["chat_id"], uid)} for r in rows]
        return {"user_id": uid, "name": core.name(uid), "chats": chats, "is_super": is_super(uid),
                "is_owner": is_owner(uid), "version": __version__}

    @app.get("/api/chats/{chat_id}/overview")
    async def overview(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        if core.tg_count(chat_id) is None:
            await core.refresh_tg_count(chat_id)
        o = core.chat_overview(chat_id)
        o["my_rank"] = chat_rank(chat_id, uid)
        o["chat_open"] = core.get_raw(chat_id, "chat_open") != "0"
        return o

    @app.get("/api/chats/{chat_id}/members")
    async def members(chat_id: int, q: str = "", page: int = 0, flt: str = "all", sort: str = "rank",
                      uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        return core.members_list(chat_id, q.strip()[:64], 50, max(page, 0) * 50, flt, sort)

    @app.post("/api/chats/{chat_id}/members/sync")
    async def members_sync(chat_id: int, uid: int = Depends(current_user)):
        """Обновить список участников: админы из Telegram, реальное число и проверка статусов."""
        require_chat(chat_id, uid)
        last = sync_at.get(chat_id, 0)
        if now() - last < 20:
            raise HTTPException(429, "Синхронизация уже недавно выполнялась, подождите немного")
        sync_at[chat_id] = now()
        res = await core.sync_members(chat_id, limit=250)
        tg = f", в Telegram: {res['telegram']}" if res["telegram"] is not None else ""
        return {"ok": True, **res, "text": f"Обновлено: в списке {res['known']}{tg}, проверено {res['checked']},"
                                          f" вышедших убрано {res['removed']}"}

    @app.get("/api/chats/{chat_id}/stats")
    async def chat_stats(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        top = [{"user_id": r["user_id"], "name": core.name(r["user_id"]), "msgs": r["cnt"]}
               for r in core.top(chat_id, "неделя", 8)]
        return {"activity": core.activity(chat_id, 14), "top": top, "flow": core.joins_leaves(chat_id, 7)}

    @app.get("/api/chats/{chat_id}/punishments")
    async def punishments(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        return core.punishments(chat_id)

    @app.get("/api/chats/{chat_id}/staff")
    async def staff(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        return [{"user_id": r["user_id"], "name": core.name(r["user_id"]), "rank": r["rank"],
                 "by": core.name(r["appointed_by"]) if r["appointed_by"] else "система", "at": r["at"]}
                for r in core.staff(chat_id)]

    @app.get("/api/chats/{chat_id}/audit")
    async def audit(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        rows = core.db.query("SELECT * FROM audit WHERE chat_id=? ORDER BY id DESC LIMIT 200", (chat_id,))
        return [{"at": r["at"], "by": core.name(r["by_id"]) if r["by_id"] else "система", "action": r["action"],
                 "detail": r["detail"], "source": r["source"]} for r in rows]

    @app.get("/api/chats/{chat_id}/settings")
    async def get_settings(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        return core.all_settings(chat_id)

    @app.get("/api/chats/{chat_id}/access")
    async def get_access(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        return [{"code": c.code, "title": c.title, "section": c.section, "number": c.number,
                 "default": c.default_rank, "rank": core.required_rank(chat_id, c.code)}
                for c in registry.COMMANDS.values() if c.phrases]

    @app.get("/api/chats/{chat_id}/modules")
    async def get_modules(chat_id: int, uid: int = Depends(current_user)):
        require_chat(chat_id, uid)
        out = []
        for m in modules.MODULES.values():
            cmds = [{"code": c.code, "title": c.title, "number": c.number, "phrases": list(c.phrases),
                     "default": c.default_rank, "rank": core.required_rank(chat_id, c.code),
                     "enabled": core.required_rank(chat_id, c.code) < DISABLED}
                    for c in registry.COMMANDS.values() if c.section == m.section and c.phrases]
            out.append({"code": m.code, "title": m.title, "desc": m.desc, "enabled": core.module_on(chat_id, m.code),
                        "commands": cmds})
        custom = [{"trigger": r["trigger"], "template": r["template"]} for r in core.db.query(
            "SELECT trigger,template FROM rp_cmds WHERE chat_id=? ORDER BY trigger", (chat_id,))]
        return {"modules": out, "rp_custom": custom}

    @app.post("/api/chats/{chat_id}/modules")
    async def post_module(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "модуль вкл выкл")
        r = core.set_module(chat_id, str(body.get("code", "")), bool(body.get("enabled")), uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/modules/command")
    async def post_module_command(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        """Включить / выключить одну команду модуля (выключенная команда = ранг 6)."""
        require_access(chat_id, uid, "модуль вкл выкл")
        c = registry.COMMANDS.get(str(body.get("code", "")))
        if not c or c.section not in modules.BY_SECTION:
            raise HTTPException(400, "Команда не принадлежит модулю")
        r = core.set_access(chat_id, c.code, DISABLED if not body.get("enabled") else c.default_rank, uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/rp")
    async def post_rp(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "рп добавить")
        r = fun.save_rp(core, chat_id, uid, str(body.get("trigger", "")), str(body.get("template", "")), "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/rp/remove")
    async def remove_rp(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "рп удалить")
        r = fun.remove_rp(core, chat_id, uid, str(body.get("trigger", "")), "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    # ---------- изменения ----------
    @app.post("/api/chats/{chat_id}/action")
    async def action(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        act = str(body.get("action", ""))
        if act not in ACTION_CODE:
            raise HTTPException(400, "Неизвестное действие")
        code = ACTION_CODE[act]
        if act == "rank" and int(body.get("rank", 1)) == 0:
            code = "снять"
        require_access(chat_id, uid, code)
        try:
            target = int(body.get("user_id"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Не указан пользователь")
        reason = str(body.get("reason", ""))[:300]
        period = str(body.get("period", "")).strip()
        secs = None
        if period:
            secs, rest = take_period(period.split())
            if secs is None or rest:
                raise HTTPException(400, "Не понял срок. Примеры: «2 часа», «3 дня», «навсегда»")
        by = uid
        if act == "warn":
            r = await core.warn(chat_id, target, by, secs, reason, "web")
        elif act == "unwarn":
            r = core.unwarn(chat_id, target, by, source="web")
        elif act == "clear_warns":
            r = core.unwarn(chat_id, target, by, all_=True, source="web")
        elif act == "mute":
            r = await core.mute(chat_id, target, by, secs, reason, "web")
        elif act == "unmute":
            r = await core.unmute(chat_id, target, by, "web")
        elif act == "ban":
            r = await core.ban(chat_id, target, by, secs, reason, "web")
        elif act == "unban":
            r = await core.unban(chat_id, target, by, "web")
        elif act == "kick":
            r = await core.kick(chat_id, target, by, reason, "web")
        else:
            try:
                new = int(body.get("rank"))
            except (TypeError, ValueError):
                raise HTTPException(400, "Не указан ранг")
            r = core.set_rank(chat_id, target, new, by, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/amnesty")
    async def amnesty(chat_id: int, uid: int = Depends(current_user)):
        require_access(chat_id, uid, "амнистия")
        r = await core.amnesty(chat_id, uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/chat_open")
    async def chat_open(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "чат вкл выкл")
        r = await core.set_chat_open(chat_id, bool(body.get("open")), uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/settings")
    async def post_settings(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "безопасность")
        key = str(body.get("key", ""))
        if key not in SETTINGS:
            raise HTTPException(400, "Неизвестная настройка")
        r = core.set_setting(chat_id, key, body.get("value"), uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/access")
    async def post_access(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "дк")
        code = str(body.get("code", ""))
        if code not in registry.COMMANDS:
            raise HTTPException(400, "Неизвестная команда")
        try:
            rank = int(body.get("rank"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Не указан ранг")
        if code in ("дк", "доступ команд") and rank >= DISABLED:
            raise HTTPException(400, "Команды управления доступом отключить нельзя")
        r = core.set_access(chat_id, code, rank, uid, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.get("/api/chats/{chat_id}/cmdcfg")
    async def get_cmdcfg(chat_id: int, code: str, uid: int = Depends(current_user)):
        """Расширенные настройки команды (как «Редактирование команды» у Juniper)."""
        require_chat(chat_id, uid)
        c = registry.COMMANDS.get(code)
        if not c:
            raise HTTPException(400, "Неизвестная команда")
        return {"code": c.code, "title": c.title, "phrases": list(c.phrases), "default": c.default_rank,
                "rank": core.required_rank(chat_id, c.code), **core.cmd_cfg(chat_id, c.code)}

    @app.post("/api/chats/{chat_id}/cmdcfg")
    async def post_cmdcfg(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "дк")
        code = str(body.get("code", ""))
        if code not in registry.COMMANDS:
            raise HTTPException(400, "Неизвестная команда")
        if "rank" in body:
            try:
                rank = int(body["rank"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ранг — число 0–6")
            if code in ("дк", "доступ команд") and rank >= DISABLED:
                raise HTTPException(400, "Команды управления доступом отключить нельзя")
            r = core.set_access(chat_id, code, rank, uid, "web")
            if not r.ok:
                return {"ok": False, "text": _plain(r.text)}
        r = core.set_cmd_cfg(chat_id, code, uid, body, "web")
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/chats/{chat_id}/cmdcfg/reset")
    async def reset_cmdcfg(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        require_access(chat_id, uid, "дк")
        code = str(body.get("code", ""))
        if code not in registry.COMMANDS:
            raise HTTPException(400, "Неизвестная команда")
        core.set_access(chat_id, code, registry.COMMANDS[code].default_rank, uid, "web")
        return {"ok": True, "text": _plain(core.reset_cmd_cfg(chat_id, code, uid, "web").text)}

    @app.post("/api/chats/{chat_id}/access/reset")
    async def reset_access(chat_id: int, uid: int = Depends(current_user)):
        require_access(chat_id, uid, "сброс дк")
        return {"ok": True, "text": _plain(core.reset_access(chat_id, uid, None, "web").text)}

    def _clean_ids(chat_id: int, body: dict):
        mode = str(body.get("mode", ""))
        if mode not in CLEAN_CODE:
            raise HTTPException(400, "Неизвестный режим")
        try:
            val = int(body.get("value") or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, "Значение должно быть числом")
        unit = {"minutes": 60, "hours": 3600, "days": 86400}.get(str(body.get("unit", "days")), 86400)
        if mode == "inactive":
            if body.get("by") == "count":
                return mode, core.inactive_ids(chat_id, count=max(val, 0))
            if val * unit < 86400:
                raise HTTPException(400, "Минимальный период — 24 часа")
            return mode, core.inactive_ids(chat_id, secs=val * unit)
        if mode == "silent":
            return mode, core.inactive_ids(chat_id, only_silent=True, period=val * unit or None)
        if mode == "newcomers":
            return mode, core.inactive_ids(chat_id, newcomers_secs=max(val * unit, 60))
        if mode == "active":
            return mode, core.inactive_ids(chat_id, active_secs=min(max(val * unit, 60), 600))
        return mode, commands._deleted_ids(core, chat_id)

    @app.post("/api/chats/{chat_id}/clean/preview")
    async def clean_preview(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        mode = str(body.get("mode", ""))
        require_access(chat_id, uid, CLEAN_CODE.get(mode, "кик неактив"))
        _, ids = _clean_ids(chat_id, body)
        return {"count": len(ids), "sample": [core.name(i) for i in ids[:15]]}

    @app.post("/api/chats/{chat_id}/clean/run")
    async def clean_run(chat_id: int, body: dict = Body(...), uid: int = Depends(current_user)):
        mode = str(body.get("mode", ""))
        require_access(chat_id, uid, CLEAN_CODE.get(mode, "кик неактив"))
        _, ids = _clean_ids(chat_id, body)
        r = await core.kick_many(chat_id, ids, uid, "web")
        return {"ok": True, "text": _plain(r.text)}

    # ---------- админка сервера: все чаты этого экземпляра бота ----------
    @app.get("/api/admin/overview")
    async def admin_overview(uid: int = Depends(current_user)):
        require_super(uid)
        o = core.admin_overview()
        o["version"] = __version__
        o["db_bytes"] = _db_size(core)
        o["owners"] = len(core.owners)
        return o

    @app.get("/api/admin/chats")
    async def admin_chats(q: str = "", inactive: int = 0, uid: int = Depends(current_user)):
        require_super(uid)
        return core.admin_chats(q.strip()[:64], bool(inactive))

    @app.post("/api/admin/chats/{chat_id}/leave")
    async def admin_leave(chat_id: int, uid: int = Depends(current_user)):
        require_owner(uid)
        r = await core.leave_chat(chat_id, uid)
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/admin/chats/{chat_id}/restore")
    async def admin_restore(chat_id: int, uid: int = Depends(current_user)):
        require_owner(uid)
        r = core.restore_chat(chat_id, uid)
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.get("/api/admin/admins")
    async def admin_admins(uid: int = Depends(current_user)):
        require_super(uid)
        rows = core.db.query("SELECT user_id, added_by, at FROM panel_admins ORDER BY at")
        return {"owners": [{"user_id": i, "name": core.name(i)} for i in sorted(core.owners)],
                "admins": [{"user_id": r["user_id"], "name": core.name(r["user_id"]), "at": r["at"],
                            "by": core.name(r["added_by"]) if r["added_by"] else "—"} for r in rows],
                "can_edit": is_owner(uid)}

    @app.post("/api/admin/admins")
    async def admin_add(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        r = core.add_panel_admin(target_id(body), uid)
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/admin/admins/remove")
    async def admin_remove(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        r = core.remove_panel_admin(target_id(body), uid)
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.get("/api/admin/audit")
    async def admin_audit(uid: int = Depends(current_user)):
        require_super(uid)
        return core.global_audit(200)

    @app.get("/api/admin/words")
    async def admin_words(uid: int = Depends(current_user)):
        require_super(uid)
        return {"builtin": len(badwords.BASE), "words": core.global_words(), "can_edit": is_owner(uid)}

    @app.post("/api/admin/words")
    async def admin_word_add(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        w = str(body.get("word", "")).lower().replace("ё", "е").strip()
        if not re.fullmatch(r"[\w\-]{2,40}\*?", w):
            raise HTTPException(400, "Слово: 2–40 символов, «*» на конце — по началу слова")
        core.add_global_word(w, uid)
        return {"ok": True, "text": f"Слово «{w}» добавлено в общую базу"}

    @app.post("/api/admin/words/remove")
    async def admin_word_remove(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        ok = core.del_global_word(str(body.get("word", "")).lower().strip())
        return {"ok": ok, "text": "Слово убрано" if ok else "Такого слова нет среди добавленных"}

    @app.get("/api/admin/users")
    async def admin_users(q: str = "", page: int = 0, uid: int = Depends(current_user)):
        require_super(uid)
        return core.find_users(q[:64], 30, max(page, 0) * 30)

    @app.get("/api/admin/feed")
    async def admin_feed(chat_id: int = 0, limit: int = 100, uid: int = Depends(current_user)):
        """Лента событий всех чатов сервера (или одного): модерация, сообщения, выходы."""
        require_super(uid)
        return core.admin_feed(chat_id, limit)

    @app.get("/api/admin/feed_info")
    async def admin_feed_info(uid: int = Depends(current_user)):
        require_super(uid)
        return {"privacy_mode": core.privacy_mode}

    @app.get("/api/admin/users/{user_id}/chats")
    async def admin_user_chats(user_id: int, uid: int = Depends(current_user)):
        require_super(uid)
        rows = core.db.query(
            "SELECT c.chat_id, c.title, m.msg_count, m.last_seen, m.left, COALESCE(r.rank,0) AS rank"
            " FROM members m JOIN chats c ON c.chat_id=m.chat_id"
            " LEFT JOIN ranks r ON r.chat_id=m.chat_id AND r.user_id=m.user_id"
            " WHERE m.user_id=? ORDER BY m.last_seen DESC", (user_id,))
        return [{"chat_id": r["chat_id"], "title": r["title"] or str(r["chat_id"]), "msgs": r["msg_count"],
                 "last_seen": r["last_seen"], "left": bool(r["left"]), "rank": r["rank"]} for r in rows]

    @app.post("/api/admin/global_ban")
    async def admin_global_ban(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        r = await core.global_punish(target_id(body), uid, ban=bool(body.get("ban", True)),
                                     reason=str(body.get("reason", ""))[:200])
        return {"ok": r.ok, "text": _plain(r.text)}

    @app.post("/api/admin/broadcast")
    async def admin_broadcast(body: dict = Body(...), uid: int = Depends(current_user)):
        require_owner(uid)
        text = str(body.get("text", "")).strip()
        if not text or len(text) > 3500:
            raise HTTPException(400, "Текст: от 1 до 3500 символов")
        r = await core.broadcast(text, uid)
        return {"ok": r.ok, "text": _plain(r.text)}

    # ---------- страница ----------
    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    return app


def _db_size(core: Core) -> int:
    import os
    path = core.config.db_path if core.config else ""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _plain(html_text: str) -> str:
    import re
    import html as _h
    return _h.unescape(re.sub(r"<[^>]+>", "", html_text))
