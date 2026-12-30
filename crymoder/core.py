"""Ядро: все действия модерации. Используется и командами бота, и веб-панелью,
поэтому права проверяются здесь, а не в обработчиках."""
import asyncio
import logging
import random
import string
import time
from dataclasses import dataclass

from aiogram.types import ChatPermissions

from . import modules, registry
from .utils import spawn
from .utils import FOREVER, esc, fmt_duration, fmt_until, full_name, mention, now, today_str, day_ago

RANK_NAMES = {0: "участник", 1: "младший модератор", 2: "старший модератор",
              3: "младший администратор", 4: "старший администратор", 5: "создатель"}
DISABLED = 6
ANON_ADMIN_ID = 1087968824   # от этого «пользователя» Telegram приходят сообщения анонимных админов
ANON_ADMIN_RANK = 2          # анонимный админ действует как старший модератор
TG_ADMIN_RANK = 2            # ранг, который получают Telegram-админы с правом блокировки участников

log = logging.getLogger("crymoder.core")
LEFT_HOOKS: list = []          # функции (core, chat_id, user_id), вызываются при выходе участника

# ключ: (тип, по умолчанию, описание)
SETTINGS = {
    "warn_limit": ("int", 3, "Лимит предупреждений до наказания"),
    "warn_action": ("choice:mute,ban,kick", "mute", "Наказание при лимите предупреждений"),
    "warn_mute_secs": ("secs", 86400, "Срок мута при лимите варнов"),
    "warn_ban_secs": ("secs", 0, "Срок бана при лимите варнов (0 — навсегда)"),
    "warn_ttl_secs": ("secs", 0, "Срок хранения предупреждения (0 — бессрочно)"),
    "mute_default_secs": ("secs", 604800, "Срок мута по умолчанию"),
    "ban_default_secs": ("secs", 0, "Срок бана по умолчанию (0 — навсегда)"),
    "greeting": ("text", "", "Приветствие ({имя}, {ж|м|мн})"),
    "rules": ("text", "", "Правила чата"),
    "allow_chats": ("bool", 1, "Разрешить ссылки на частные чаты"),
    "allow_sites": ("bool", 1, "Разрешить ссылки на сторонние сайты"),
    "allow_tags": ("bool", 1, "Разрешить @теги и ссылки на ресурсы Telegram"),
    "allow_channels": ("bool", 1, "Разрешить писать от имени каналов"),
    "allow_bots": ("bool", 1, "Разрешить участникам приглашать ботов"),
    "invites_limit": ("int", 0, "Лимит приглашений за 10 минут (0 — без лимита)"),
    "auto_requests": ("bool", 0, "Автоматически принимать заявки на вступление"),
    "show_joins": ("bool", 0, "Уведомлять о входах"),
    "show_leaves": ("bool", 0, "Уведомлять о выходах"),
    "autokick_n": ("int", 0, "Автокик: число выходов (0 — выключен)"),
    "autokick_window": ("int", 60, "Автокик: окно, минут"),
    "autokick_action": ("choice:kick,ban", "kick", "Автокик: наказание"),
    "autokick_silent_secs": ("secs", 0, "Автокик молчунов: срок без сообщений (0 — выключен)"),
    "mod_tags": ("bool", 0, "Показывать ID модератора в ответах"),
    # автомодерация
    "antiflood": ("bool", 1, "Антифлуд: мут за поток сообщений"),
    "flood_limit": ("int", 6, "Антифлуд: сообщений в окне"),
    "flood_window": ("int", 8, "Антифлуд: окно, секунд"),
    "antilink": ("bool", 0, "Автомодерация: удалять любые ссылки и предупреждать"),
    "antiinvite": ("bool", 1, "Автомодерация: удалять инвайт-ссылки и предупреждать"),
    "badwords": ("bool", 1, "Автомодерация: фильтр запрещённых слов"),
    "global_badwords": ("bool", 1, "Автомодерация: общая база запрещённых слов сервера"),
    "captcha": ("bool", 1, "Капча для новых участников"),
    "captcha_timeout": ("int", 120, "Капча: время на прохождение, секунд"),
    "captcha_type": ("choice:button,math,emoji", "math", "Капча: вид (button — кнопка, math — пример, emoji — эмодзи)"),
    "antiforward": ("bool", 0, "Автомодерация: удалять пересылки из чужих каналов"),
    "cas": ("bool", 0, "Банить вошедших из базы спамеров CAS (нужен CAS_API_KEY на сервере)"),
    "antiraid": ("bool", 0, "Антирейд: реагировать на массовый вход"),
    "antiraid_joins": ("int", 10, "Антирейд: входов за минуту"),
    "antiraid_action": ("choice:captcha,close", "captcha",
                        "Антирейд: действие (captcha — сложная капча, close — не пускать новых)"),
    "antiraid_minutes": ("int", 10, "Антирейд: длительность режима, минут"),
    "delete_service": ("bool", 0, "Удалять служебные сообщения о входе и выходе"),
    # браки
    "marriage_divorce_mode": ("choice:off,one,two", "off",
                              "Браки: развод при выходе из чата (off — нет, one — вышел один, two — оба)"),
    "marriage_kids_max": ("int", 6, "Браки: максимум детей в семье"),
    "marriage_inline_notify": ("bool", 1, "Браки: уведомлять о нажатии кнопок в предложении"),
}

# включённость модулей (Развлечения, РП, Заметки…) — отдельная вкладка панели, не «Настройки чата»
for _m in modules.MODULES.values():
    SETTINGS[modules.setting_key(_m.code)] = ("bool", int(_m.default), f"Модуль «{_m.title}»")

# допустимые границы числовых настроек: ключ -> (мин, макс)
RANGES = {"marriage_kids_max": (1, 20), "warn_limit": (1, 50), "flood_limit": (3, 30), "flood_window": (3, 60), "captcha_timeout": (30, 600),
          "antiraid_joins": (3, 100), "antiraid_minutes": (1, 1440)}


@dataclass
class Result:
    ok: bool
    text: str

    def __iter__(self):
        yield self.ok
        yield self.text


def OK(t):
    return Result(True, t)


def ERR(t):
    return Result(False, t)


class Core:
    def __init__(self, db, bot=None, config=None):
        self.db = db
        self.bot = bot
        self.config = config
        self.me_id = 0
        self.me_username = ""
        self.privacy_mode = False     # True — Telegram отдаёт боту в группах только команды и ответы
        self._admin_sync: dict[int, float] = {}
        self._tg_counts: dict[int, int] = {}
        self._words: dict[int, list[str]] = {}
        self._gwords: list[str] | None = None
        self._cd: dict[tuple, float] = {}          # кулдауны команд: (chat, code, кто) -> время запуска

    @property
    def owners(self) -> frozenset:
        """Владельцы сервера из .env (OWNER_IDS / SUPER_ADMINS). Из панели не меняются."""
        return self.config.super_admins if self.config else frozenset()

    @property
    def super_admins(self) -> frozenset:
        """Владельцы + администраторы панели, добавленные владельцем. Видят все чаты этого сервера."""
        extra = frozenset(r["user_id"] for r in self.db.query("SELECT user_id FROM panel_admins"))
        return self.owners | extra

    # ---------- Telegram helper ----------
    async def _tg(self, coro):
        try:
            await coro
            return True, ""
        except Exception as e:  # TelegramAPIError и прочее
            msg = getattr(e, "message", None) or str(e)
            return False, msg

    # ---------- пользователи ----------
    def reg_user(self, u) -> None:
        if u is None:
            return
        self.db.execute(
            "INSERT INTO users(user_id,username,first_name,last_name,is_bot,first_seen) VALUES(?,?,?,?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,"
            " first_name=excluded.first_name,last_name=excluded.last_name",
            (u.id, (u.username or "").lower() or None, u.first_name, u.last_name, int(bool(u.is_bot)), now()))

    def name(self, uid: int) -> str:
        r = self.db.one("SELECT * FROM users WHERE user_id=?", (uid,))
        if not r:
            return str(uid)
        return full_name(r["first_name"], r["last_name"], r["username"], uid)

    def m(self, uid: int) -> str:
        return mention(uid, self.name(uid))

    def user_by_username(self, uname: str):
        r = self.db.one("SELECT user_id FROM users WHERE username=?", (uname.lower().lstrip("@"),))
        return r["user_id"] if r else None

    # ---------- чаты ----------
    def ensure_chat(self, chat_id: int, title: str = "") -> None:
        r = self.db.one("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,))
        if r:
            if title:
                self.db.execute("UPDATE chats SET title=?, active=1 WHERE chat_id=?", (title, chat_id))
            return
        while True:
            code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
            if not self.db.one("SELECT 1 FROM chats WHERE code=?", (code,)):
                break
        self.db.execute("INSERT INTO chats(chat_id,title,code,created_at) VALUES(?,?,?,?)",
                        (chat_id, title, code, now()))

    def chat_code(self, chat_id: int) -> str:
        return self.db.scalar("SELECT code FROM chats WHERE chat_id=?", (chat_id,), "")

    def chat_by_code(self, code: str):
        r = self.db.one("SELECT chat_id FROM chats WHERE code=?", (code.upper(),))
        return r["chat_id"] if r else None

    def creator_of(self, chat_id: int):
        return self.db.scalar("SELECT creator_id FROM chats WHERE chat_id=?", (chat_id,))

    def upsert_member(self, chat_id: int, user, joined: bool = False, invited_by=None) -> None:
        """Регистрирует пользователя как участника чата (и в users). Не трогает счётчики сообщений.
        joined=True — человек только что вошёл: обновляет joined_at и снимает пометку «вышел»."""
        if user is None:
            return
        self.reg_user(user)
        t = now()
        if joined:
            self.db.execute(
                "INSERT INTO members(chat_id,user_id,first_seen,last_seen,msg_count,joined_at,left,invited_by)"
                " VALUES(?,?,?,?,0,?,0,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET left=0,"
                " joined_at=excluded.joined_at, invited_by=COALESCE(excluded.invited_by, invited_by)",
                (chat_id, user.id, t, t, t, invited_by))
        else:
            self.db.execute(
                "INSERT INTO members(chat_id,user_id,first_seen,last_seen,msg_count,joined_at,left)"
                " VALUES(?,?,?,?,0,?,0) ON CONFLICT(chat_id,user_id) DO UPDATE SET left=0",
                (chat_id, user.id, t, t, t))

    def mark_left(self, chat_id: int, uid: int) -> None:
        self.db.execute("UPDATE members SET left=1 WHERE chat_id=? AND user_id=?", (chat_id, uid))
        for hook in LEFT_HOOKS:
            try:
                hook(self, chat_id, uid)
            except Exception:
                log.warning("left hook failed", exc_info=True)

    async def refresh_tg_count(self, chat_id: int) -> int | None:
        """Реальное число участников из Telegram (Bot API не отдаёт список, только количество)."""
        try:
            n = await self.bot.get_chat_member_count(chat_id)
        except Exception:
            return None
        if isinstance(n, int) and not isinstance(n, bool):
            self._tg_counts[chat_id] = n
            return n
        return None

    def tg_count(self, chat_id: int):
        return self._tg_counts.get(chat_id)

    async def sync_members(self, chat_id: int, limit: int = 150) -> dict:
        """Обновляет список участников: админы из Telegram, реальное число участников и проверка статуса
        давно не проверявшихся известных участников (вышедшие/исключённые помечаются «вышел»).
        Bot API не умеет перечислять всех участников чата — остальные появляются, когда пишут или входят."""
        await self.sync_admins(chat_id)
        total = await self.refresh_tg_count(chat_id)
        checked = removed = 0
        rows = self.db.query("SELECT user_id FROM members WHERE chat_id=? AND left=0"
                             " ORDER BY checked_at ASC, last_seen DESC LIMIT ?", (chat_id, max(limit, 0)))
        for r in rows:
            uid = r["user_id"]
            try:
                cm = await self.bot.get_chat_member(chat_id, uid)
            except Exception as e:
                text = str(e).lower()
                if "user not found" in text or "participant_id_invalid" in text:
                    self.mark_left(chat_id, uid)
                    removed += 1
                self.db.execute("UPDATE members SET checked_at=? WHERE chat_id=? AND user_id=?",
                                (now(), chat_id, uid))
                continue
            status = getattr(cm, "status", "")
            gone = status in ("left", "kicked") or (status == "restricted" and getattr(cm, "is_member", True) is False)
            if gone:
                self.mark_left(chat_id, uid)
                removed += 1
            elif getattr(cm, "user", None) is not None:
                self.reg_user(cm.user)
            self.db.execute("UPDATE members SET checked_at=? WHERE chat_id=? AND user_id=?", (now(), chat_id, uid))
            checked += 1
            await asyncio.sleep(0.04)       # ~25 запросов/с — в пределах лимитов Telegram
        known = self.db.scalar("SELECT COUNT(*) FROM members WHERE chat_id=? AND left=0", (chat_id,), 0)
        return {"known": known, "telegram": total, "checked": checked, "removed": removed}

    async def sync_admins(self, chat_id: int) -> None:
        """Подтягивает администраторов из Telegram: создатель получает 5 ранг, а админы с правом
        блокировки участников — 2 ранг (если ранга у них ещё нет). Так команды, доступные админам
        раньше, продолжают работать. Автоматически выданный 2 ранг снимается, когда админ разжалован.
        Все админы (не боты) заодно попадают в список участников чата."""
        self._admin_sync[chat_id] = time.monotonic()
        try:
            admins = await self.bot.get_chat_administrators(chat_id)
        except Exception:
            return
        tg_mods = set()
        for a in admins:
            status = getattr(a, "status", "")
            if status in ("creator", "administrator") and not getattr(a.user, "is_bot", False):
                self.upsert_member(chat_id, a.user)
            if status == "creator":
                self.reg_user(a.user)
                old = self.creator_of(chat_id)
                self.db.execute("UPDATE chats SET creator_id=? WHERE chat_id=?", (a.user.id, chat_id))
                if old != a.user.id and self.rank_of(chat_id, a.user.id) < 5:
                    self._put_rank(chat_id, a.user.id, 5, 0)
            elif status == "administrator" and getattr(a, "can_restrict_members", False) and not a.user.is_bot:
                self.reg_user(a.user)
                tg_mods.add(a.user.id)
                if self.rank_of(chat_id, a.user.id) == 0:
                    self._put_rank(chat_id, a.user.id, TG_ADMIN_RANK, 0)
        for r in self.db.query("SELECT user_id FROM ranks WHERE chat_id=? AND rank=? AND appointed_by=0",
                               (chat_id, TG_ADMIN_RANK)):
            if r["user_id"] not in tg_mods:
                self._put_rank(chat_id, r["user_id"], 0, 0)

    async def sync_creator(self, chat_id: int) -> None:
        await self.sync_admins(chat_id)

    async def maybe_sync_admins(self, chat_id: int, min_interval: float = 600) -> None:
        """Синхронизация не чаще раза в min_interval секунд (чтобы не долбить Telegram API)."""
        last = self._admin_sync.get(chat_id)
        if last is None or time.monotonic() - last >= min_interval:
            await self.sync_admins(chat_id)

    # ---------- настройки ----------
    def get(self, chat_id: int, key: str):
        typ, default, _ = SETTINGS[key]
        r = self.db.one("SELECT value FROM settings WHERE chat_id=? AND key=?", (chat_id, key))
        if not r:
            return default
        v = r["value"]
        if typ in ("int", "secs", "bool"):
            try:
                return int(v)
            except ValueError:
                return default
        return v

    def put(self, chat_id: int, key: str, value) -> None:
        self.db.execute("INSERT INTO settings(chat_id,key,value) VALUES(?,?,?)"
                        " ON CONFLICT(chat_id,key) DO UPDATE SET value=excluded.value",
                        (chat_id, key, str(value)))

    def all_settings(self, chat_id: int) -> list[dict]:
        out = []
        for k, (typ, default, desc) in SETTINGS.items():
            if k.startswith("mod_"):
                continue
            out.append({"key": k, "type": typ, "value": self.get(chat_id, k), "default": default, "desc": desc})
        return out

    def set_setting(self, chat_id: int, key: str, raw, by: int, source="web") -> Result:
        if key not in SETTINGS:
            return ERR("Неизвестная настройка")
        typ = SETTINGS[key][0]
        try:
            if typ == "bool":
                raw = 1 if str(raw).lower() in ("1", "true", "on", "да") else 0
            elif typ in ("int", "secs"):
                raw = int(raw)
                if key in RANGES and not RANGES[key][0] <= raw <= RANGES[key][1]:
                    return ERR(f"{SETTINGS[key][2]}: от {RANGES[key][0]} до {RANGES[key][1]}")
                if typ == "int" and raw < 0:
                    return ERR("Значение не может быть отрицательным")
            elif typ.startswith("choice:"):
                if str(raw) not in typ.split(":", 1)[1].split(","):
                    return ERR("Недопустимое значение")
            else:
                raw = str(raw)
                if len(raw) > 4000:
                    return ERR("Слишком длинный текст")
        except ValueError:
            return ERR("Нужно число")
        self.put(chat_id, key, raw)
        self.audit(chat_id, by, "настройка", f"{key} = {str(raw)[:80]}", source)
        return OK("Сохранено")

    # ---------- журнал ----------
    def audit(self, chat_id, by, action, detail="", source="chat") -> None:
        self.db.execute("INSERT INTO audit(chat_id,by_id,action,detail,source,at) VALUES(?,?,?,?,?,?)",
                        (chat_id, by, action, detail, source, now()))
        log_chat = self.config.log_chat_id if self.config else None
        if log_chat and self.bot:
            try:
                spawn(self._send_log(log_chat, chat_id, by, action, detail, source))
            except RuntimeError:     # нет работающего цикла событий (скрипты, тесты)
                pass

    async def _send_log(self, log_chat, chat_id, by, action, detail, source) -> None:
        title = self.db.scalar("SELECT title FROM chats WHERE chat_id=?", (chat_id,), "") or chat_id
        who = self.m(by) if by else "система"
        text = f"🛡 <b>{esc(action)}</b> · {esc(title)} (<code>{chat_id}</code>)\nКто: {who} [{esc(source)}]"
        if detail:
            text += f"\n{esc(detail)}"
        await self._tg(self.bot.send_message(log_chat, text, disable_notification=True))

    # ---------- ранги ----------
    def rank_of(self, chat_id: int, uid: int) -> int:
        if uid == self.me_id and uid:
            return 5
        if uid == ANON_ADMIN_ID:
            return ANON_ADMIN_RANK
        if uid in self.super_admins:   # администраторы сервера: полный доступ ко всем чатам
            return 5
        return self.db.scalar("SELECT rank FROM ranks WHERE chat_id=? AND user_id=?", (chat_id, uid), 0)

    def _put_rank(self, chat_id, uid, new, by) -> int:
        old = self.rank_of(chat_id, uid)
        if new <= 0:
            self.db.execute("DELETE FROM ranks WHERE chat_id=? AND user_id=?", (chat_id, uid))
        else:
            self.db.execute("INSERT INTO ranks(chat_id,user_id,rank,appointed_by,at) VALUES(?,?,?,?,?)"
                            " ON CONFLICT(chat_id,user_id) DO UPDATE SET rank=excluded.rank,"
                            " appointed_by=excluded.appointed_by, at=excluded.at",
                            (chat_id, uid, new, by, now()))
        if old != new:
            self.db.execute("INSERT INTO rank_log(chat_id,user_id,old,new,by_id,at) VALUES(?,?,?,?,?,?)",
                            (chat_id, uid, old, new, by, now()))
        return old

    def set_rank(self, chat_id, target, new, by, source="chat") -> Result:
        if not 0 <= new <= 5:
            return ERR("Ранг от 0 до 5")
        if target == self.me_id:
            return ERR("Боту ранг назначать нельзя")
        br, tr = self.rank_of(chat_id, by), self.rank_of(chat_id, target)
        if by != 0:
            if br < 5 and (br <= new or br <= tr):
                return ERR("Недостаточно прав: можно назначать только ранг ниже своего "
                           "и только тем, кто ниже вас по рангу.")
            if br == 5 and tr == 5 and target != by and new < 5 and self.creator_of(chat_id) == target:
                return ERR("Создателя чата нельзя разжаловать другим создателем.")
        old = self._put_rank(chat_id, target, new, by)
        self.audit(chat_id, by, "ранг", f"{target}: {old} → {new}", source)
        if new == 0:
            return OK(f"{self.m(target)} больше не модератор.")
        return OK(f"{self.m(target)} теперь {esc(RANK_NAMES[new])} ({new} ранг).")

    def staff(self, chat_id: int):
        return self.db.query("SELECT user_id, rank, appointed_by, at FROM ranks WHERE chat_id=? AND rank>0"
                             " ORDER BY rank DESC, at", (chat_id,))

    # ---------- доступ команд ----------
    def required_rank(self, chat_id: int, code: str) -> int:
        r = self.db.one("SELECT rank FROM cmd_access WHERE chat_id=? AND code=?", (chat_id, code))
        if r:
            return r["rank"]
        return registry.COMMANDS[code].default_rank

    def has_access(self, chat_id: int, uid: int, code: str) -> bool:
        pr = self.db.one("SELECT allowed FROM cmd_access_user WHERE chat_id=? AND user_id=? AND code=?",
                         (chat_id, uid, code))
        req = self.required_rank(chat_id, code)
        if req >= DISABLED:
            return False
        if pr is not None:
            return bool(pr["allowed"])
        return self.rank_of(chat_id, uid) >= req

    def set_access(self, chat_id: int, code: str, rank: int, by: int, source="chat") -> Result:
        if code not in registry.COMMANDS:
            return ERR("Неизвестная команда")
        if not 0 <= rank <= 6:
            return ERR("Ранг от 0 до 5, 6 — отключить")
        old = self.required_rank(chat_id, code)
        default = registry.COMMANDS[code].default_rank
        if rank == default:
            self.db.execute("DELETE FROM cmd_access WHERE chat_id=? AND code=?", (chat_id, code))
        else:
            self.db.execute("INSERT INTO cmd_access(chat_id,code,rank) VALUES(?,?,?)"
                            " ON CONFLICT(chat_id,code) DO UPDATE SET rank=excluded.rank", (chat_id, code, rank))
        self.db.execute("INSERT INTO access_log(chat_id,code,old,new,by_id,at) VALUES(?,?,?,?,?,?)",
                        (chat_id, code, old, rank, by, now()))
        self.audit(chat_id, by, "дк", f"{code}: {old} → {rank}", source)
        title = registry.COMMANDS[code].title
        return OK(f"Доступ «{esc(title)}»: {'отключена' if rank >= DISABLED else 'ранг ' + str(rank)}.")

    def reset_access(self, chat_id: int, by: int, code: str = None, source="chat") -> Result:
        if code:
            self.db.execute("DELETE FROM cmd_access WHERE chat_id=? AND code=?", (chat_id, code))
        else:
            self.db.execute("DELETE FROM cmd_access WHERE chat_id=?", (chat_id,))
        self.audit(chat_id, by, "дк сброс", code or "все", source)
        return OK("Настройки доступа сброшены.")

    def set_personal(self, chat_id, uid, code, allowed: int | None, by, source="chat") -> Result:
        if code not in registry.COMMANDS:
            return ERR("Неизвестная команда")
        if registry.COMMANDS[code].section == "Доступ команд":
            return ERR("Для раздела управления доступом исключения ставить нельзя.")
        if allowed is None:
            self.db.execute("DELETE FROM cmd_access_user WHERE chat_id=? AND user_id=? AND code=?",
                            (chat_id, uid, code))
        else:
            self.db.execute("INSERT INTO cmd_access_user(chat_id,user_id,code,allowed) VALUES(?,?,?,?)"
                            " ON CONFLICT(chat_id,user_id,code) DO UPDATE SET allowed=excluded.allowed",
                            (chat_id, uid, code, allowed))
        self.audit(chat_id, by, "лдк", f"{uid}:{code}={allowed}", source)
        return OK("Личный доступ обновлён.")

    # ---------- расширенные настройки команды (как «Редактирование команды» у Juniper) ----------
    CMD_CFG_FIELDS = ("hidden", "delete_msg", "cooldown", "cd_scope", "max_rank",
                      "allow_topics", "deny_topics", "deny_users")

    def cmd_cfg(self, chat_id: int, code: str) -> dict:
        r = self.db.one("SELECT * FROM cmd_cfg WHERE chat_id=? AND code=?", (chat_id, code))
        base = {"hidden": 0, "delete_msg": 0, "cooldown": 0, "cd_scope": "user", "max_rank": 5,
                "allow_topics": "", "deny_topics": "", "deny_users": ""}
        if r:
            base.update({k: r[k] for k in base})
        return base

    @staticmethod
    def _ids(text) -> list[int]:
        return [int(x) for x in str(text or "").replace(";", ",").replace(" ", ",").split(",") if x.strip().lstrip("-").isdigit()]

    def set_cmd_cfg(self, chat_id: int, code: str, by: int, data: dict, source="chat") -> Result:
        if code not in registry.COMMANDS:
            return ERR("Неизвестная команда")
        cur = self.cmd_cfg(chat_id, code)
        new = dict(cur)
        for k in self.CMD_CFG_FIELDS:
            if k not in data:
                continue
            v = data[k]
            if k in ("hidden", "delete_msg"):
                new[k] = 1 if v in (True, 1, "1", "true", "on") else 0
            elif k == "cooldown":
                try:
                    new[k] = max(0, min(int(v), 86400))
                except (TypeError, ValueError):
                    return ERR("Кулдаун — число секунд (0 — выключен)")
            elif k == "cd_scope":
                if v not in ("user", "chat"):
                    return ERR("Область кулдауна: user (по участнику) или chat (на весь чат)")
                new[k] = v
            elif k == "max_rank":
                try:
                    new[k] = max(0, min(int(v), 5))
                except (TypeError, ValueError):
                    return ERR("Максимальный ранг — число 0–5")
            else:
                new[k] = ",".join(str(i) for i in self._ids(v))
        if new == cur:
            return OK("Без изменений.")
        self.db.execute(
            "INSERT INTO cmd_cfg(chat_id,code,hidden,delete_msg,cooldown,cd_scope,max_rank,allow_topics,deny_topics,"
            "deny_users) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(chat_id,code) DO UPDATE SET hidden=excluded.hidden,"
            " delete_msg=excluded.delete_msg, cooldown=excluded.cooldown, cd_scope=excluded.cd_scope,"
            " max_rank=excluded.max_rank, allow_topics=excluded.allow_topics, deny_topics=excluded.deny_topics,"
            " deny_users=excluded.deny_users",
            (chat_id, code, new["hidden"], new["delete_msg"], new["cooldown"], new["cd_scope"], new["max_rank"],
             new["allow_topics"], new["deny_topics"], new["deny_users"]))
        self.audit(chat_id, by, "настройка команды", f"{code}: " + ", ".join(
            f"{k}={new[k]}" for k in self.CMD_CFG_FIELDS if new[k] != cur[k]), source)
        return OK(f"Настройки команды «{esc(registry.COMMANDS[code].title)}» сохранены.")

    def reset_cmd_cfg(self, chat_id: int, code: str, by: int, source="chat") -> Result:
        self.db.execute("DELETE FROM cmd_cfg WHERE chat_id=? AND code=?", (chat_id, code))
        self.audit(chat_id, by, "настройка команды", f"{code}: сброс", source)
        return OK("Настройки команды сброшены.")

    def cmd_gate(self, chat_id: int, uid: int, code: str, thread_id=None, rank: int = 0):
        """None — команду можно выполнять; иначе строка с отказом ('' — отказать молча)."""
        cfg = self.cmd_cfg(chat_id, code)
        if uid in self._ids(cfg["deny_users"]):
            return ""
        if rank > cfg["max_rank"]:
            return ""
        tid = int(thread_id or 0)
        allow, deny = self._ids(cfg["allow_topics"]), self._ids(cfg["deny_topics"])
        if allow and tid not in allow:
            return ""
        if tid in deny:
            return ""
        cd = cfg["cooldown"]
        if cd and rank < 5:
            key = (chat_id, code, uid if cfg["cd_scope"] == "user" else 0)
            t = time.monotonic()
            left = cd - (t - self._cd.get(key, -1e9))
            if left > 0:
                return f"⏳ Команда будет доступна через {int(left) + 1} с."
            self._cd[key] = t
        return None

    # ---------- проверки для наказаний ----------
    def _check(self, chat_id, by, target) -> Result | None:
        """Можно ли наказывать цель. Ранг 5 (создатель чата / администратор сервера) наказывает кого угодно,
        включая админов Telegram и других рангов 5, кроме себя, бота, владельца чата и админов сервера."""
        if target == self.me_id:
            return ERR("Бота наказывать нельзя.")
        if not by:
            return None
        br, tr = self.rank_of(chat_id, by), self.rank_of(chat_id, target)
        if br >= 5 and target != by:
            if target in self.super_admins and by not in self.super_admins:
                return ERR("Администратора сервера бота наказать нельзя.")
            creator = self.creator_of(chat_id)
            if creator and target == creator and by != creator and by not in self.super_admins:
                return ERR("Владельца чата наказать нельзя.")
            return None
        if br <= tr:
            return ERR("Недостаточно прав: ранг цели не ниже вашего.")
        return None

    async def _tg_punish(self, chat_id, target, op):
        """Выполняет наказание в Telegram. Если Telegram отказал из-за того, что цель — админ,
        бот снимает с неё права админа и повторяет попытку (работает, если права выдавал сам бот)."""
        ok, err = await self._tg(op())
        if ok:
            return True, ""
        low = err.lower()
        if "owner" in low or "creator" in low:
            return False, "Telegram не позволяет наказать владельца чата."
        if not any(k in low for k in ("administrator", "admin", "not enough rights", "can't remove",
                                      "cant remove", "user_admin_invalid", "rights")):
            return False, err
        off = {k: False for k in (
            "is_anonymous", "can_manage_chat", "can_delete_messages", "can_manage_video_chats",
            "can_restrict_members", "can_promote_members", "can_change_info", "can_invite_users",
            "can_post_messages", "can_edit_messages", "can_pin_messages", "can_manage_topics")}
        dok, derr = await self._tg(self.bot.promote_chat_member(chat_id, target, **off))
        if not dok:
            return False, ("этот админ назначен не ботом, поэтому Telegram не даёт его снять. "
                           "Разжалуйте его вручную (Управление чатом → Администраторы) и повторите. "
                           f"Ответ Telegram: {derr}")
        ok, err = await self._tg(op())
        return ok, err

    def _tag(self, chat_id, by) -> str:
        return f" <code>[{by}]</code>" if by and self.get(chat_id, "mod_tags") else ""

    # ---------- предупреждения ----------
    def active_warns(self, chat_id, uid):
        return self.db.query("SELECT * FROM warns WHERE chat_id=? AND user_id=?"
                             " AND (expires_at=0 OR expires_at>?) ORDER BY id", (chat_id, uid, now()))

    async def warn(self, chat_id, target, by, secs=None, reason="", source="chat") -> Result:
        bad = self._check(chat_id, by, target)
        if bad:
            return bad
        if secs is None:
            ttl = self.get(chat_id, "warn_ttl_secs")
            secs = ttl if ttl > 0 else 0
        exp = 0 if secs in (0, FOREVER) else now() + secs
        self.db.execute("INSERT INTO warns(chat_id,user_id,by_id,reason,created_at,expires_at) VALUES(?,?,?,?,?,?)",
                        (chat_id, target, by, reason, now(), exp))
        n = len(self.active_warns(chat_id, target))
        limit = self.get(chat_id, "warn_limit")
        self.audit(chat_id, by, "варн", f"{target} ({n}/{limit}) {reason}"[:200], source)
        out = f"⚠️ {self.m(target)} получает предупреждение ({n}/{limit}).{self._tag(chat_id, by)}"
        if reason:
            out += f"\nПричина: {esc(reason)}"
        if n >= limit:
            self.db.execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (chat_id, target))
            r = await self._warn_punish(chat_id, target, source)
            out += "\n🚫 Лимит предупреждений достигнут. " + (r.text if r.ok else "Не удалось наказать: " + r.text)
        return OK(out)

    async def _warn_punish(self, chat_id, target, source) -> Result:
        """Наказание за лимит предупреждений по настройке warn_action (мут / бан / кик)."""
        action = self.get(chat_id, "warn_action")
        reason = "лимит предупреждений"
        if action == "ban":
            bsecs = self.get(chat_id, "warn_ban_secs")
            return await self.ban(chat_id, target, 0, bsecs if bsecs > 0 else FOREVER, reason, source)
        if action == "kick":
            return await self._remove(chat_id, target, 0, reason=reason, source=source)
        return await self.mute(chat_id, target, 0, self.get(chat_id, "warn_mute_secs") or 86400, reason, source)

    def unwarn(self, chat_id, target, by, count=1, number=None, all_=False, source="chat") -> Result:
        ws = self.active_warns(chat_id, target)
        if not ws:
            return ERR("У пользователя нет предупреждений.")
        if by and self.rank_of(chat_id, by) < self.rank_of(chat_id, target):
            return ERR("Недостаточно прав.")
        if all_:
            ids = [w["id"] for w in ws]
        elif number:
            if not 1 <= number <= len(ws):
                return ERR("Нет предупреждения с таким номером.")
            ids = [ws[number - 1]["id"]]
        else:
            ids = [w["id"] for w in ws][-count:]
        for i in ids:
            self.db.execute("DELETE FROM warns WHERE id=?", (i,))
        self.audit(chat_id, by, "-варн", f"{target} x{len(ids)}", source)
        return OK(f"✅ Снято предупреждений: {len(ids)}. У {self.m(target)} осталось {len(ws) - len(ids)}.")

    # ---------- мут ----------
    async def _perms_default(self, chat_id) -> ChatPermissions:
        try:
            ch = await self.bot.get_chat(chat_id)
            if ch.permissions:
                return ch.permissions
        except Exception:
            pass
        return ChatPermissions(can_send_messages=True, can_send_audios=True, can_send_documents=True,
                               can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
                               can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
                               can_add_web_page_previews=True)

    async def mute(self, chat_id, target, by, secs=None, reason="", source="chat") -> Result:
        bad = self._check(chat_id, by, target)
        if bad:
            return bad
        if secs is None:
            secs = self.get(chat_id, "mute_default_secs") or FOREVER
        until = 0 if secs == FOREVER else now() + max(secs, 60)
        perms = ChatPermissions(**{k: False for k in (
            "can_send_messages", "can_send_audios", "can_send_documents", "can_send_photos", "can_send_videos",
            "can_send_video_notes", "can_send_voice_notes", "can_send_polls", "can_send_other_messages",
            "can_add_web_page_previews")})
        ok, err = await self._tg_punish(chat_id, target, lambda: self.bot.restrict_chat_member(
            chat_id, target, permissions=perms, until_date=until or None))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        self.db.execute("INSERT INTO mutes(chat_id,user_id,by_id,reason,until,created_at) VALUES(?,?,?,?,?,?)"
                        " ON CONFLICT(chat_id,user_id) DO UPDATE SET by_id=excluded.by_id,reason=excluded.reason,"
                        " until=excluded.until, created_at=excluded.created_at",
                        (chat_id, target, by, reason, until, now()))
        self.audit(chat_id, by, "мут", f"{target} {fmt_duration(secs)} {reason}"[:200], source)
        out = f"🔇 {self.m(target)} лишён права писать {fmt_until(until)}.{self._tag(chat_id, by)}"
        if reason:
            out += f"\nПричина: {esc(reason)}"
        return OK(out)

    async def unmute(self, chat_id, target, by, source="chat") -> Result:
        if by and self.rank_of(chat_id, by) < self.rank_of(chat_id, target):
            return ERR("Недостаточно прав.")
        perms = await self._perms_default(chat_id)
        ok, err = await self._tg(self.bot.restrict_chat_member(chat_id, target, permissions=perms))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        self.db.execute("DELETE FROM mutes WHERE chat_id=? AND user_id=?", (chat_id, target))
        self.audit(chat_id, by, "-мут", str(target), source)
        return OK(f"🔊 С {self.m(target)} снят мут.")

    # ---------- бан / кик ----------
    async def ban(self, chat_id, target, by, secs=None, reason="", source="chat") -> Result:
        bad = self._check(chat_id, by, target)
        if bad:
            return bad
        if secs is None:
            secs = self.get(chat_id, "ban_default_secs") or FOREVER
        until = 0 if secs == FOREVER else now() + max(secs, 60)
        ok, err = await self._tg_punish(chat_id, target, lambda: self.bot.ban_chat_member(
            chat_id, target, until_date=until or None))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        if self.rank_of(chat_id, target) and target not in self.super_admins:
            self._put_rank(chat_id, target, 0, by)       # забаненный теряет ранг модератора
        self.db.execute("INSERT INTO bans(chat_id,user_id,by_id,reason,until,created_at) VALUES(?,?,?,?,?,?)"
                        " ON CONFLICT(chat_id,user_id) DO UPDATE SET by_id=excluded.by_id,reason=excluded.reason,"
                        " until=excluded.until, created_at=excluded.created_at",
                        (chat_id, target, by, reason, until, now()))
        self.db.execute("UPDATE members SET left=1 WHERE chat_id=? AND user_id=?", (chat_id, target))
        self.audit(chat_id, by, "бан", f"{target} {fmt_duration(secs)} {reason}"[:200], source)
        out = f"🚫 {self.m(target)} заблокирован {fmt_until(until)}.{self._tag(chat_id, by)}"
        if reason:
            out += f"\nПричина: {esc(reason)}"
        return OK(out)

    async def unban(self, chat_id, target, by, source="chat") -> Result:
        row = self.db.one("SELECT by_id FROM bans WHERE chat_id=? AND user_id=?", (chat_id, target))
        if row and by and self.rank_of(chat_id, by) < self.rank_of(chat_id, row["by_id"]):
            return ERR("Бан выдал модератор выше вас по рангу.")
        ok, err = await self._tg(self.bot.unban_chat_member(chat_id, target, only_if_banned=True))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        self.db.execute("DELETE FROM bans WHERE chat_id=? AND user_id=?", (chat_id, target))
        if by:
            self.db.execute("INSERT OR IGNORE INTO cas_exempt(chat_id,user_id) VALUES(?,?)", (chat_id, target))
        self.audit(chat_id, by, "разбан", str(target), source)
        return OK(f"✅ {self.m(target)} разблокирован.")

    async def _remove(self, chat_id, target, by, ban=False, reason="", source="chat") -> Result:
        """Исключение без записи в банлист (кик): бан + мгновенный разбан."""
        if by:
            bad = self._check(chat_id, by, target)
            if bad:
                return bad
        ok, err = await self._tg_punish(chat_id, target, lambda: self.bot.ban_chat_member(chat_id, target))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        await self._tg(self.bot.unban_chat_member(chat_id, target, only_if_banned=True))
        self.db.execute("UPDATE members SET left=1 WHERE chat_id=? AND user_id=?", (chat_id, target))
        self.audit(chat_id, by, "кик", f"{target} {reason}"[:200], source)
        return OK(f"👢 {self.m(target)} исключён из чата.{self._tag(chat_id, by)}")

    async def kick(self, chat_id, target, by, reason="", source="chat") -> Result:
        return await self._remove(chat_id, target, by, reason=reason, source=source)

    async def amnesty(self, chat_id, by, source="chat") -> Result:
        rows = self.db.query("SELECT user_id FROM bans WHERE chat_id=?", (chat_id,))
        n = 0
        for r in rows:
            ok, _ = await self._tg(self.bot.unban_chat_member(chat_id, r["user_id"], only_if_banned=True))
            if ok:
                n += 1
        self.db.execute("DELETE FROM bans WHERE chat_id=?", (chat_id,))
        self.audit(chat_id, by, "амнистия", f"{n}", source)
        return OK(f"🕊 Амнистия: разблокировано {n}.")

    # ---------- чистка по активности ----------
    def inactive_ids(self, chat_id, secs=None, count=None, only_silent=False, newcomers_secs=None,
                     active_secs=None, min_msgs=None, period=None):
        base = "SELECT m.user_id FROM members m JOIN users u ON u.user_id=m.user_id " \
               "WHERE m.chat_id=? AND m.left=0 AND u.is_bot=0 AND m.user_id NOT IN " \
               "(SELECT user_id FROM ranks WHERE chat_id=? AND rank>0)"
        args = [chat_id, chat_id]
        t = now()
        if secs is not None:
            base += " AND m.last_seen < ?"
            args.append(t - secs)
            rows = self.db.query(base, args)
        elif count is not None:
            rows = self.db.query(base + " ORDER BY m.last_seen ASC LIMIT ?", args + [count])
        elif only_silent:
            base += " AND m.msg_count=0"
            if period:
                base += " AND m.joined_at < ?"
                args.append(t - period)
            rows = self.db.query(base, args)
        elif newcomers_secs is not None:
            rows = self.db.query(base + " AND m.joined_at >= ?", args + [t - newcomers_secs])
        elif active_secs is not None:
            rows = self.db.query(base + " AND m.last_seen >= ?", args + [t - active_secs])
        elif min_msgs is not None:
            since = day_ago(max(1, (period or 604800) // 86400))
            rows = self.db.query(
                base + " AND COALESCE((SELECT SUM(cnt) FROM msg_daily d WHERE d.chat_id=m.chat_id"
                       " AND d.user_id=m.user_id AND d.day>=?),0) < ?", args + [since, min_msgs])
        else:
            rows = []
        return [r["user_id"] for r in rows]

    async def kick_many(self, chat_id, ids, by, source="chat") -> Result:
        done = 0
        for uid in ids:
            if by and self.rank_of(chat_id, by) <= self.rank_of(chat_id, uid):
                continue
            ok, _ = await self._tg(self.bot.ban_chat_member(chat_id, uid))
            if ok:
                await self._tg(self.bot.unban_chat_member(chat_id, uid, only_if_banned=True))
                self.db.execute("UPDATE members SET left=1 WHERE chat_id=? AND user_id=?", (chat_id, uid))
                done += 1
        self.audit(chat_id, by, "чистка", f"исключено {done} из {len(ids)}", source)
        return OK(f"🧹 Исключено: {done} из {len(ids)}.")

    # ---------- закрыть / открыть чат ----------
    async def set_chat_open(self, chat_id, open_: bool, by, source="chat") -> Result:
        if open_:
            raw = self.db.scalar("SELECT value FROM settings WHERE chat_id=? AND key='perms_backup'", (chat_id,))
            perms = ChatPermissions.model_validate_json(raw) if raw else await self._perms_default(chat_id)
            ok, err = await self._tg(self.bot.set_chat_permissions(chat_id, perms))
            if not ok:
                return ERR(f"Telegram отказал: {esc(err)}")
            self.put(chat_id, "chat_open", 1)
            self.audit(chat_id, by, "+чат", "", source)
            return OK("🔓 Чат открыт: участники снова могут писать.")
        try:
            ch = await self.bot.get_chat(chat_id)
            cur = ch.permissions
        except Exception:
            cur = None
        if self.get_raw(chat_id, "chat_open") != "0" and cur:
            self.put(chat_id, "perms_backup", cur.model_dump_json(exclude_none=True))
        closed = ChatPermissions(**{k: False for k in (
            "can_send_messages", "can_send_audios", "can_send_documents", "can_send_photos", "can_send_videos",
            "can_send_video_notes", "can_send_voice_notes", "can_send_polls", "can_send_other_messages",
            "can_add_web_page_previews")})
        ok, err = await self._tg(self.bot.set_chat_permissions(chat_id, closed))
        if not ok:
            return ERR(f"Telegram отказал: {esc(err)}")
        self.put(chat_id, "chat_open", 0)
        self.audit(chat_id, by, "-чат", "", source)
        return OK("🔒 Чат закрыт: писать могут только администраторы.")

    def get_raw(self, chat_id, key):
        return self.db.scalar("SELECT value FROM settings WHERE chat_id=? AND key=?", (chat_id, key))

    # ---------- статистика ----------
    def top(self, chat_id, period: str, limit: int = 10):
        if period == "вся":
            return self.db.query(
                "SELECT m.user_id, m.msg_count AS cnt FROM members m WHERE m.chat_id=? AND m.left=0"
                " ORDER BY m.msg_count DESC LIMIT ?", (chat_id, limit))
        days = {"сутки": 0, "неделя": 6, "месяц": 29}[period]
        return self.db.query(
            "SELECT d.user_id, SUM(d.cnt) AS cnt FROM msg_daily d JOIN members m ON m.chat_id=d.chat_id"
            " AND m.user_id=d.user_id AND m.left=0 WHERE d.chat_id=? AND d.day>=? GROUP BY d.user_id"
            " ORDER BY cnt DESC LIMIT ?", (chat_id, day_ago(days), limit))

    def msgs_in(self, chat_id, uid, days: int) -> int:
        return self.db.scalar("SELECT SUM(cnt) FROM msg_daily WHERE chat_id=? AND user_id=? AND day>=?",
                              (chat_id, uid, day_ago(days)), 0)

    # ---------- данные для панели ----------
    def chat_overview(self, chat_id: int) -> dict:
        d = self.db
        row = d.one("SELECT * FROM chats WHERE chat_id=?", (chat_id,))
        return {
            "chat_id": chat_id, "title": row["title"], "code": row["code"],
            "members": d.scalar("SELECT COUNT(*) FROM members WHERE chat_id=? AND left=0", (chat_id,), 0),
            "msgs_today": d.scalar("SELECT SUM(cnt) FROM msg_daily WHERE chat_id=? AND day=?",
                                   (chat_id, today_str()), 0),
            "msgs_week": d.scalar("SELECT SUM(cnt) FROM msg_daily WHERE chat_id=? AND day>=?",
                                  (chat_id, day_ago(6)), 0),
            "bans": d.scalar("SELECT COUNT(*) FROM bans WHERE chat_id=?", (chat_id,), 0),
            "mutes": d.scalar("SELECT COUNT(*) FROM mutes WHERE chat_id=?", (chat_id,), 0),
            "warns": d.scalar("SELECT COUNT(*) FROM warns WHERE chat_id=? AND (expires_at=0 OR expires_at>?)",
                              (chat_id, now()), 0),
            "staff": d.scalar("SELECT COUNT(*) FROM ranks WHERE chat_id=? AND rank>0", (chat_id,), 0),
            "tg_members": self.tg_count(chat_id),
        }

    def activity(self, chat_id: int, days: int = 14) -> list[dict]:
        """Сообщения по дням (с нулями для пустых дней) — для графика дашборда."""
        rows = {r["day"]: r["c"] for r in self.db.query(
            "SELECT day, SUM(cnt) AS c FROM msg_daily WHERE chat_id=? AND day>=? GROUP BY day",
            (chat_id, day_ago(days - 1)))}
        return [{"day": day_ago(i), "msgs": rows.get(day_ago(i), 0)} for i in range(days - 1, -1, -1)]

    def joins_leaves(self, chat_id: int, days: int = 7) -> dict:
        since = now() - days * 86400
        return {
            "joined": self.db.scalar("SELECT COUNT(*) FROM members WHERE chat_id=? AND joined_at>? AND left=0",
                                     (chat_id, since), 0),
            "left": self.db.scalar("SELECT COUNT(*) FROM leaves WHERE chat_id=? AND at>?", (chat_id, since), 0),
        }

    def members_list(self, chat_id: int, q: str = "", limit: int = 50, offset: int = 0,
                     flt: str = "all", sort: str = "rank") -> dict:
        d = self.db
        like = f"%{q.lower()}%"
        where = "m.chat_id=? AND m.left=0"
        args = [chat_id]
        if q:
            where += " AND (LOWER(COALESCE(u.username,'')) LIKE ? OR LOWER(COALESCE(u.first_name,'')) LIKE ?" \
                     " OR LOWER(COALESCE(u.last_name,'')) LIKE ? OR CAST(m.user_id AS TEXT) LIKE ?)"
            args += [like, like, like, like]
        t = now()
        if flt == "staff":
            where += " AND COALESCE(r.rank,0)>0"
        elif flt == "bots":
            where += " AND COALESCE(u.is_bot,0)=1"
        elif flt == "muted":
            where += " AND mu.user_id IS NOT NULL"
        elif flt == "warned":
            where += f" AND (SELECT COUNT(*) FROM warns w WHERE w.chat_id=m.chat_id AND w.user_id=m.user_id" \
                     f" AND (w.expires_at=0 OR w.expires_at>{t}))>0"
        elif flt == "silent":
            where += " AND m.msg_count=0"
        order = {"rank": "rank DESC, m.last_seen DESC", "msgs": "m.msg_count DESC", "seen": "m.last_seen DESC",
                 "joined": "m.joined_at DESC", "name": "LOWER(COALESCE(u.first_name,u.username,'')) ASC"
                 }.get(sort, "rank DESC, m.last_seen DESC")
        # LEFT JOIN: участник без записи в users (не успели получить имя) не должен пропадать из списка
        frm = ("FROM members m LEFT JOIN users u ON u.user_id=m.user_id"
               " LEFT JOIN ranks r ON r.chat_id=m.chat_id AND r.user_id=m.user_id"
               " LEFT JOIN mutes mu ON mu.chat_id=m.chat_id AND mu.user_id=m.user_id")
        total = d.scalar(f"SELECT COUNT(*) {frm} WHERE {where}", args, 0)
        rows = d.query(
            f"SELECT m.user_id, u.username, u.first_name, u.last_name, COALESCE(u.is_bot,0) AS is_bot, m.msg_count,"
            f" m.last_seen, m.joined_at, COALESCE(r.rank,0) AS rank,"
            f" (SELECT COUNT(*) FROM warns w WHERE w.chat_id=m.chat_id AND w.user_id=m.user_id"
            f"  AND (w.expires_at=0 OR w.expires_at>{t})) AS warns, mu.until AS muted, mu.user_id AS mu_uid"
            f" {frm} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", args + [limit, offset])
        items = [{
            "user_id": r["user_id"], "name": full_name(r["first_name"], r["last_name"], r["username"], r["user_id"]),
            "username": r["username"], "is_bot": bool(r["is_bot"]), "msgs": r["msg_count"],
            "last_seen": r["last_seen"], "joined_at": r["joined_at"], "rank": r["rank"], "warns": r["warns"],
            "muted": r["mu_uid"] is not None, "muted_until": r["muted"] or 0,
        } for r in rows]
        return {"total": total, "items": items}

    def punishments(self, chat_id: int) -> dict:
        d = self.db

        def rows(sql, args):
            return [dict(r) for r in d.query(sql, args)]
        bans = rows("SELECT user_id, by_id, reason, until, created_at FROM bans WHERE chat_id=?"
                    " ORDER BY created_at DESC", (chat_id,))
        mutes = rows("SELECT user_id, by_id, reason, until, created_at FROM mutes WHERE chat_id=?"
                     " ORDER BY created_at DESC", (chat_id,))
        warns = rows("SELECT id, user_id, by_id, reason, created_at, expires_at FROM warns WHERE chat_id=?"
                     " AND (expires_at=0 OR expires_at>?) ORDER BY id DESC", (chat_id, now()))
        for lst in (bans, mutes, warns):
            for r in lst:
                r["name"] = self.name(r["user_id"])
                r["by_name"] = self.name(r["by_id"]) if r.get("by_id") else "система"
        return {"bans": bans, "mutes": mutes, "warns": warns}

    # ---------- админка сервера (все чаты этого экземпляра бота) ----------
    def admin_overview(self) -> dict:
        d = self.db
        t = now()
        return {
            "chats": d.scalar("SELECT COUNT(*) FROM chats WHERE active=1", (), 0),
            "chats_inactive": d.scalar("SELECT COUNT(*) FROM chats WHERE active=0", (), 0),
            "users": d.scalar("SELECT COUNT(*) FROM users", (), 0),
            "members": d.scalar("SELECT COUNT(*) FROM members m JOIN chats c ON c.chat_id=m.chat_id"
                                " WHERE m.left=0 AND c.active=1", (), 0),
            "msgs_today": d.scalar("SELECT SUM(cnt) FROM msg_daily WHERE day=?", (today_str(),), 0),
            "msgs_week": d.scalar("SELECT SUM(cnt) FROM msg_daily WHERE day>=?", (day_ago(6),), 0),
            "bans": d.scalar("SELECT COUNT(*) FROM bans", (), 0),
            "mutes": d.scalar("SELECT COUNT(*) FROM mutes", (), 0),
            "warns": d.scalar("SELECT COUNT(*) FROM warns WHERE expires_at=0 OR expires_at>?", (t,), 0),
            "staff": d.scalar("SELECT COUNT(*) FROM ranks WHERE rank>0", (), 0),
            "sessions": d.scalar("SELECT COUNT(*) FROM web_sessions WHERE expires_at>?", (t,), 0),
            "panel_admins": d.scalar("SELECT COUNT(*) FROM panel_admins", (), 0),
        }

    def admin_chats(self, q: str = "", only_inactive: bool = False) -> list[dict]:
        like = f"%{q.lower()}%"
        where, args = ["c.active=?"], [0 if only_inactive else 1]
        if q:
            where.append("(LOWER(COALESCE(c.title,'')) LIKE ? OR CAST(c.chat_id AS TEXT) LIKE ? OR c.code LIKE ?)")
            args += [like, like, q.upper() + "%"]
        rows = self.db.query(
            "SELECT c.chat_id, c.title, c.code, c.creator_id, c.created_at,"
            " (SELECT COUNT(*) FROM members m WHERE m.chat_id=c.chat_id AND m.left=0) AS members,"
            " (SELECT SUM(cnt) FROM msg_daily d WHERE d.chat_id=c.chat_id AND d.day>=?) AS msgs_week,"
            " (SELECT COUNT(*) FROM bans b WHERE b.chat_id=c.chat_id) AS bans,"
            " (SELECT COUNT(*) FROM ranks r WHERE r.chat_id=c.chat_id AND r.rank>0) AS staff,"
            " (SELECT MAX(id) FROM audit a WHERE a.chat_id=c.chat_id) AS last_audit"
            f" FROM chats c WHERE {' AND '.join(where)} ORDER BY c.title COLLATE NOCASE LIMIT 500",
            [day_ago(6)] + args)
        return [{"chat_id": r["chat_id"], "title": r["title"] or str(r["chat_id"]), "code": r["code"],
                 "creator": self.name(r["creator_id"]) if r["creator_id"] else "—",
                 "created_at": r["created_at"], "members": r["members"], "msgs_week": r["msgs_week"] or 0,
                 "bans": r["bans"], "staff": r["staff"]} for r in rows]

    def global_audit(self, limit: int = 200) -> list[dict]:
        rows = self.db.query("SELECT a.*, c.title FROM audit a LEFT JOIN chats c ON c.chat_id=a.chat_id"
                             " ORDER BY a.id DESC LIMIT ?", (limit,))
        return [{"at": r["at"], "chat_id": r["chat_id"], "chat": r["title"] or (str(r["chat_id"]) if r["chat_id"] else "сервер"),
                 "by": self.name(r["by_id"]) if r["by_id"] else "система", "action": r["action"],
                 "detail": r["detail"], "source": r["source"]} for r in rows]

    def find_users(self, q: str = "", limit: int = 30, offset: int = 0) -> dict:
        """Поиск по общей базе всех чатов сервера.

        Слова запроса ищутся независимо (И) по имени, фамилии, @нику и ID — поэтому «иван петров» находит
        «Иван Петров». Пользователи без записи в users (известны только по участию в чатах, банам, варнам)
        тоже находятся. Пустой запрос — весь список, свежие сверху.
        """
        tokens = [t for t in q.strip().lower().replace("@", " ").split() if t][:5]
        base = ("SELECT user_id FROM users UNION SELECT user_id FROM members UNION SELECT user_id FROM bans"
                " UNION SELECT user_id FROM warns UNION SELECT user_id FROM ranks")
        frm = f"FROM ({base}) k LEFT JOIN users u ON u.user_id=k.user_id"
        where, args = ["k.user_id>0"], []
        for t in tokens:
            like = f"%{t}%"
            where.append("(LOWER(COALESCE(u.username,'')) LIKE ? OR LOWER(COALESCE(u.first_name,'')) LIKE ?"
                         " OR LOWER(COALESCE(u.last_name,'')) LIKE ? OR CAST(k.user_id AS TEXT) LIKE ?)")
            args += [like, like, like, like]
        w = " AND ".join(where)
        total = self.db.scalar(f"SELECT COUNT(*) {frm} WHERE {w}", args, 0)
        rows = self.db.query(
            f"SELECT k.user_id, u.username, u.first_name, u.last_name, COALESCE(u.is_bot,0) AS is_bot,"
            f" (SELECT MAX(last_seen) FROM members m WHERE m.user_id=k.user_id) AS last_seen"
            f" {frm} WHERE {w} ORDER BY last_seen DESC, k.user_id LIMIT ? OFFSET ?",
            args + [max(1, min(limit, 100)), max(offset, 0)])
        t_now = now()
        items = []
        for r in rows:
            uid = r["user_id"]
            items.append({
                "user_id": uid, "name": full_name(r["first_name"], r["last_name"], r["username"], uid),
                "username": r["username"], "is_bot": bool(r["is_bot"]), "last_seen": r["last_seen"],
                "chats": self.db.scalar("SELECT COUNT(*) FROM members WHERE user_id=? AND left=0", (uid,), 0),
                "bans": self.db.scalar("SELECT COUNT(*) FROM bans WHERE user_id=?", (uid,), 0),
                "warns": self.db.scalar("SELECT COUNT(*) FROM warns WHERE user_id=? AND (expires_at=0 OR expires_at>?)",
                                        (uid, t_now), 0),
                "admin": uid in self.super_admins,
            })
        return {"total": total, "items": items}

    def admin_feed(self, chat_id: int = 0, limit: int = 100) -> list[dict]:
        """Единая лента событий всех чатов (или одного): действия модерации, сообщения (кто/где/когда),
        выходы участников. Текст сообщений бот не хранит — только метаданные."""
        limit = max(1, min(limit, 300))
        cw, ca = ("WHERE chat_id=?", (chat_id,)) if chat_id else ("", ())
        ev: list[dict] = []
        for r in self.db.query(f"SELECT chat_id, by_id, action, detail, source, at FROM audit {cw}"
                               " ORDER BY id DESC LIMIT ?", ca + (limit,)):
            ev.append({"at": r["at"], "chat_id": r["chat_id"], "kind": "mod",
                       "user": self.name(r["by_id"]) if r["by_id"] else "система",
                       "text": f"{r['action']}: {r['detail'] or ''}".strip(": ")})
        for r in self.db.query(f"SELECT chat_id, user_id, message_id, ts, kind FROM msgs {cw} ORDER BY ts DESC LIMIT ?",
                               ca + (limit,)):
            ev.append({"at": r["ts"], "chat_id": r["chat_id"], "kind": "msg", "user": self.name(r["user_id"]),
                       "user_id": r["user_id"],
                       "text": f"сообщение #{r['message_id']}" + (f" · {r['kind']}" if r["kind"] else "")})
        for r in self.db.query(f"SELECT chat_id, user_id, at FROM leaves {cw} ORDER BY at DESC LIMIT ?",
                               ca + (limit,)):
            ev.append({"at": r["at"], "chat_id": r["chat_id"], "kind": "leave", "user": self.name(r["user_id"]),
                       "user_id": r["user_id"], "text": "вышел(а) из чата"})
        ev.sort(key=lambda e: e["at"] or 0, reverse=True)
        ev = ev[:limit]
        titles = {r["chat_id"]: r["title"] for r in self.db.query("SELECT chat_id, title FROM chats")}
        for e in ev:
            e["chat"] = titles.get(e["chat_id"]) or (str(e["chat_id"]) if e["chat_id"] else "сервер")
        return ev

    def add_panel_admin(self, uid: int, by: int) -> Result:
        if uid <= 0:
            return ERR("Некорректный ID")
        if uid in self.owners:
            return ERR("Этот пользователь уже владелец сервера.")
        if self.db.one("SELECT 1 FROM panel_admins WHERE user_id=?", (uid,)):
            return ERR("Уже администратор панели.")
        self.db.execute("INSERT INTO panel_admins(user_id,added_by,at) VALUES(?,?,?)", (uid, by, now()))
        self.audit(0, by, "админ панели +", str(uid), "web")
        return OK("Администратор добавлен.")

    def remove_panel_admin(self, uid: int, by: int) -> Result:
        if uid in self.owners:
            return ERR("Владельцев из .env через панель убрать нельзя.")
        if not self.db.one("SELECT 1 FROM panel_admins WHERE user_id=?", (uid,)):
            return ERR("Такого администратора нет.")
        self.db.execute("DELETE FROM panel_admins WHERE user_id=?", (uid,))
        self.db.execute("DELETE FROM web_sessions WHERE user_id=?", (uid,))
        self.audit(0, by, "админ панели -", str(uid), "web")
        return OK("Администратор удалён.")

    async def global_punish(self, uid: int, by: int, ban: bool, reason: str = "") -> Result:
        """Бан / разбан пользователя во всех активных чатах этого сервера."""
        if uid in self.super_admins or uid == self.me_id:
            return ERR("Администраторов сервера и бота банить нельзя.")
        ok = fail = 0
        for r in self.db.query("SELECT chat_id FROM chats WHERE active=1"):
            if ban:
                res = await self.ban(r["chat_id"], uid, 0, None, reason or "глобальный бан сервера", "web")
            else:
                res = await self.unban(r["chat_id"], uid, 0, "web")
            ok, fail = (ok + 1, fail) if res.ok else (ok, fail + 1)
        self.audit(0, by, "глобальный бан" if ban else "глобальный разбан", f"{uid}: ok={ok} fail={fail} {reason}"[:200], "web")
        return OK(f"{'Забанен' if ban else 'Разбанен'} в чатах: {ok}, не удалось: {fail}.")

    async def broadcast(self, text: str, by: int) -> Result:
        sent = fail = 0
        for r in self.db.query("SELECT chat_id FROM chats WHERE active=1"):
            ok, _ = await self._tg(self.bot.send_message(r["chat_id"], esc(text)))
            if ok:
                sent += 1
            else:
                fail += 1
            await asyncio.sleep(0.05)
        self.audit(0, by, "рассылка", f"отправлено {sent}, ошибок {fail}", "web")
        return OK(f"Рассылка: отправлено {sent}, ошибок {fail}.")

    async def leave_chat(self, chat_id: int, by: int) -> Result:
        ok, err = await self._tg(self.bot.leave_chat(chat_id))
        self.db.execute("UPDATE chats SET active=0 WHERE chat_id=?", (chat_id,))
        self.audit(chat_id, by, "бот покинул чат", "" if ok else esc(err)[:100], "web")
        return OK("Бот покинул чат." if ok else f"Чат скрыт, но Telegram ответил: {esc(err)}")

    def restore_chat(self, chat_id: int, by: int) -> Result:
        if not self.db.one("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,)):
            return ERR("Чат не найден")
        self.db.execute("UPDATE chats SET active=1 WHERE chat_id=?", (chat_id,))
        self.audit(chat_id, by, "чат восстановлен", "", "web")
        return OK("Чат снова активен.")

    # ---------- фоновое обслуживание ----------
    # ---------- запрещённые слова ----------
    def words(self, chat_id: int) -> list[str]:
        if chat_id not in self._words:
            self._words[chat_id] = [r["word"] for r in self.db.query(
                "SELECT word FROM badwords WHERE chat_id=? ORDER BY word", (chat_id,))]
        return self._words[chat_id]

    def add_word(self, chat_id: int, word: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO badwords(chat_id,word) VALUES(?,?)", (chat_id, word))
        self._words.pop(chat_id, None)

    def del_word(self, chat_id: int, word: str) -> bool:
        had = bool(self.db.one("SELECT 1 FROM badwords WHERE chat_id=? AND word=?", (chat_id, word)))
        self.db.execute("DELETE FROM badwords WHERE chat_id=? AND word=?", (chat_id, word))
        self._words.pop(chat_id, None)
        return had

    # ---------- общая база слов сервера ----------
    def global_words(self) -> list[str]:
        """Слова, добавленные владельцем сервера (сверх встроенной базы badwords.BASE)."""
        if self._gwords is None:
            self._gwords = [r["word"] for r in self.db.query("SELECT word FROM global_words ORDER BY word")]
        return self._gwords

    def add_global_word(self, word: str, by: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO global_words(word,added_by,at) VALUES(?,?,?)", (word, by, now()))
        self._gwords = None

    def del_global_word(self, word: str) -> bool:
        had = bool(self.db.one("SELECT 1 FROM global_words WHERE word=?", (word,)))
        self.db.execute("DELETE FROM global_words WHERE word=?", (word,))
        self._gwords = None
        return had

    # ---------- модули ----------
    def module_on(self, chat_id: int, code: str) -> bool:
        return bool(self.get(chat_id, modules.setting_key(code)))

    def set_module(self, chat_id: int, code: str, on: bool, by: int, source="chat") -> Result:
        m = modules.MODULES.get(code)
        if not m:
            return ERR("Неизвестный модуль")
        self.put(chat_id, modules.setting_key(code), int(on))
        self.audit(chat_id, by, "модуль", f"{code}: {'вкл' if on else 'выкл'}", source)
        return OK(f"Модуль «{esc(m.title)}» {'включён' if on else 'выключен'}.")

    def cas_exempt(self, chat_id: int, user_id: int) -> bool:
        """Разбаненных вручную по базе CAS повторно не баним."""
        return bool(self.db.one("SELECT 1 FROM cas_exempt WHERE chat_id=? AND user_id=?", (chat_id, user_id)))

    # ---------- капча ----------
    def captcha_add(self, chat_id: int, user_id: int, message_id: int, expires_at: int, answer: str = "") -> None:
        self.db.execute("INSERT OR REPLACE INTO captcha(chat_id,user_id,message_id,expires_at,answer,tries)"
                        " VALUES(?,?,?,?,?,0)", (chat_id, user_id, message_id, expires_at, answer))

    def captcha_fail(self, chat_id: int, user_id: int) -> int:
        """Засчитывает неверный ответ; возвращает число ошибок."""
        self.db.execute("UPDATE captcha SET tries=tries+1 WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        return self.db.scalar("SELECT tries FROM captcha WHERE chat_id=? AND user_id=?", (chat_id, user_id), 0)

    def captcha_get(self, chat_id: int, user_id: int):
        return self.db.one("SELECT * FROM captcha WHERE chat_id=? AND user_id=?", (chat_id, user_id))

    def captcha_del(self, chat_id: int, user_id: int) -> None:
        self.db.execute("DELETE FROM captcha WHERE chat_id=? AND user_id=?", (chat_id, user_id))

    def captcha_all(self):
        return self.db.query("SELECT * FROM captcha")

    def maintenance(self) -> None:
        t = now()
        self.db.execute("DELETE FROM mutes WHERE until>0 AND until<?", (t,))
        self.db.execute("DELETE FROM bans WHERE until>0 AND until<?", (t,))
        self.db.execute("DELETE FROM warns WHERE expires_at>0 AND expires_at<?", (t,))
        self.db.execute("DELETE FROM web_tokens WHERE expires_at<?", (t,))
        self.db.execute("DELETE FROM web_sessions WHERE expires_at<?", (t,))
        self.db.execute("DELETE FROM leaves WHERE at<?", (t - 7 * 86400,))
        self.db.execute("UPDATE votes SET closed=1 WHERE closed=0 AND created_at<?", (t - 86400,))
        for r in self.db.query("SELECT chat_id,a,b FROM marriages WHERE divorced_at>0 AND divorced_at<?",
                               (t - 3 * 86400,)):                  # 3 дня на восстановление брака
            self.db.execute("DELETE FROM family_kids WHERE chat_id=? AND a=? AND b=?", (r["chat_id"], r["a"], r["b"]))
            self.db.execute("DELETE FROM marriages WHERE chat_id=? AND a=? AND b=?", (r["chat_id"], r["a"], r["b"]))
