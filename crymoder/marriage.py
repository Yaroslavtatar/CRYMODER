"""Браки в стиле Iris: регистрация, карточка «Мой брак» с кнопками, управление семьёй (название, описание,
дети, рейтинг), развод с 3 днями на восстановление, режим развода при выходе из чата, топ браков.
Кнопки: callback_data `mr:` — предложение брака, `fm:` — меню брака и семьи."""
import logging
import secrets
from datetime import datetime

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters

from . import core as core_mod
from .commands import Ctx
from .core import Core
from .fun import plural
from .registry import cmd
from .utils import TZ, esc, now

log = logging.getLogger("crymoder.marriage")
router = Router(name="marriage")

RESTORE_SECS = 3 * 86400          # столько дней после развода брак можно восстановить
PAGE = 10
TITLE_MAX, ABOUT_MAX, NAME_MAX = 40, 300, 24
PROPOSAL_TTL = 86400
PENDING_TTL = 600

# (дней, значок, название) — годовщины
ANNIV = [(30, "🌱", "Зелёная свадьба"), (100, "🌹", "Алая свадьба"), (182, "🍃", "Полугодовая свадьба"),
         (365, "🧵", "Ситцевая свадьба"), (730, "📄", "Бумажная свадьба"), (1095, "👜", "Кожаная свадьба"),
         (1460, "🌷", "Цветочная свадьба"), (1825, "🪵", "Деревянная свадьба"), (2190, "⛓", "Чугунная свадьба"),
         (2555, "🥉", "Медная свадьба"), (2920, "🥫", "Жестяная свадьба"), (3285, "🍽", "Фаянсовая свадьба"),
         (3650, "🌹", "Розовая свадьба"), (5475, "💎", "Хрустальная свадьба"), (7300, "🏺", "Фарфоровая свадьба"),
         (9125, "🥈", "Серебряная свадьба"), (10950, "🦪", "Жемчужная свадьба"), (18250, "🥇", "Золотая свадьба")]
# (до скольких дней, заголовок, пожелание)
STAGES = [(30, "🫶 Молодожёны", "Счастья молодым!"), (365, "💞 Крепкая пара", "Любви и согласия!"),
          (1825, "🏡 Семья", "Мира и тепла в вашем доме!"), (None, "👑 Золотая пара", "Пример для всего чата!")]

PENDING: dict[tuple[int, int], dict] = {}     # (чат, пользователь) -> ожидается текст ответом на сообщение бота
PROPOSALS: dict[tuple[int, int], dict] = {}   # (чат, адресат) -> предложение брака
TOKENS: dict[str, dict] = {}                  # токены согласия партнёра на ребёнка


# ============================================================ данные

def _pair(a: int, b: int):
    return (a, b) if a < b else (b, a)


def active(core: Core, chat_id: int, uid: int):
    return core.db.one("SELECT * FROM marriages WHERE chat_id=? AND divorced_at=0 AND (a=? OR b=?)",
                       (chat_id, uid, uid))


def divorced(core: Core, chat_id: int, uid: int):
    return core.db.one("SELECT * FROM marriages WHERE chat_id=? AND divorced_at>0 AND (a=? OR b=?)"
                       " ORDER BY divorced_at DESC", (chat_id, uid, uid))


def pair_row(core: Core, chat_id: int, a: int, b: int):
    x, y = _pair(a, b)
    return core.db.one("SELECT * FROM marriages WHERE chat_id=? AND a=? AND b=?", (chat_id, x, y))


def other(row, uid: int) -> int:
    return row["b"] if row["a"] == uid else row["a"]


def kids_of(core: Core, row) -> list:
    return core.db.query("SELECT * FROM family_kids WHERE chat_id=? AND a=? AND b=? ORDER BY id",
                         (row["chat_id"], row["a"], row["b"]))


def register(core: Core, chat_id: int, a: int, b: int) -> str | None:
    """Создаёт или восстанавливает брак. Возвращает текст ошибки или None."""
    if a == b:
        return "Нужны два разных человека."
    if core.me_id in (a, b):
        return "Боты не вступают в браки."
    for u in (a, b):
        if active(core, chat_id, u):
            return f"{core.name(u)} уже состоит в браке."
    x, y = _pair(a, b)
    if pair_row(core, chat_id, a, b):
        core.db.execute("UPDATE marriages SET divorced_at=0, divorced_by=0 WHERE chat_id=? AND a=? AND b=?",
                        (chat_id, x, y))
    else:
        for r in core.db.query("SELECT a,b FROM marriages WHERE chat_id=? AND divorced_at>0 AND (a IN (?,?) OR b IN (?,?))",
                               (chat_id, a, b, a, b)):          # старые расторгнутые браки с другими не нужны
            core.db.execute("DELETE FROM family_kids WHERE chat_id=? AND a=? AND b=?", (chat_id, r["a"], r["b"]))
            core.db.execute("DELETE FROM marriages WHERE chat_id=? AND a=? AND b=?", (chat_id, r["a"], r["b"]))
        core.db.execute("INSERT INTO marriages(chat_id,a,b,at) VALUES(?,?,?,?)", (chat_id, x, y, now()))
    return None


def divorce(core: Core, row, by: int = 0) -> None:
    core.db.execute("UPDATE marriages SET divorced_at=?, divorced_by=? WHERE chat_id=? AND a=? AND b=?",
                    (now(), by, row["chat_id"], row["a"], row["b"]))


def dissolvable(core: Core, chat_id: int, mode: str | None = None) -> list:
    """Браки, подлежащие разводу по режиму: one — вышел один из супругов, two — оба."""
    mode = mode or core.get(chat_id, "marriage_divorce_mode")
    if mode not in ("one", "two"):
        return []

    def gone(u):
        return core.db.scalar("SELECT left FROM members WHERE chat_id=? AND user_id=?", (chat_id, u), 0) == 1

    out = []
    for r in core.db.query("SELECT * FROM marriages WHERE chat_id=? AND divorced_at=0", (chat_id,)):
        if (gone(r["a"]) or gone(r["b"])) if mode == "one" else (gone(r["a"]) and gone(r["b"])):
            out.append(r)
    return out


def _on_left(core: Core, chat_id: int, uid: int) -> None:
    if not core.module_on(chat_id, "marriage"):
        return
    for r in dissolvable(core, chat_id):
        if uid in (r["a"], r["b"]):
            divorce(core, r, 0)


core_mod.LEFT_HOOKS.append(_on_left)


# ============================================================ текст

def _dur(secs: int) -> str:
    secs = max(int(secs), 0)
    d, h, m = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    if d:
        return f"{d} {plural(d, ('день', 'дня', 'дней'))} {h} ч"
    return f"{h} ч {m} мин" if h else f"{m} мин"


def _date(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y")


def stage_of(days: float):
    for lim, title, wish in STAGES:
        if lim is None or days < lim:
            return title, wish


def next_anniv(secs: int):
    for d, icon, name in ANNIV:
        if secs < d * 86400:
            return icon, name, d * 86400 - secs
    return None


def card_text(core: Core, row, full: bool = False) -> str:
    a, b = row["a"], row["b"]
    out = f"👩‍❤️‍👨 Брак между {core.m(a)} и {core.m(b)}"
    if row["title"]:
        out += f"\n🏷 Семья «{esc(row['title'])}»"
    spent = now() - row["at"]
    out += f"\n📅 Зарегистрирован {_date(row['at'])}\n⏱ Длится уже {_dur(spent)}"
    n = len(kids_of(core, row))
    if n:
        out += f"\n👶 {plural(n, ('Ребёнок', 'Ребёнка', 'Детей'))}: {n}"
    if full:
        title, wish = stage_of(spent / 86400)
        out += f"\n\n<b>{title}</b>\n{esc(row['about']) if row['about'] else wish}"
        nx = next_anniv(spent)
        if nx:
            out += f"\n\n{nx[0]} Следующая годовщина: {nx[1]}\n⏱ Через {_dur(nx[2])}"
        else:
            out += "\n\n🎉 Вы прошли все юбилеи!"
    return out


def family_text(core: Core, row) -> str:
    kids = kids_of(core, row)
    mx = core.get(row["chat_id"], "marriage_kids_max")
    out = (f"👨‍👩‍👧 <b>Семья «{esc(row['title']) if row['title'] else 'без названия'}»</b>\n"
           f"{core.m(row['a'])} + {core.m(row['b'])}\n"
           f"📝 {esc(row['about']) if row['about'] else 'Описание не задано'}\n"
           f"🏆 Рейтинг: {'скрыт' if row['top_hidden'] else 'показывается в топе браков'}\n"
           f"\n👶 <b>Дети ({len(kids)}/{mx})</b>")
    if not kids:
        out += "\nПока нет детей."
    for i, k in enumerate(kids, 1):
        icon = "👦" if k["gender"] == "m" else "👧" if k["gender"] == "f" else "🧒"
        out += f"\n{i}. {icon} {esc(k['name'])} — {_dur(now() - k['born_at'])}"
    return out


def _kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in r]
                                                 for r in rows if r])


def card_kb(row, full: bool = False) -> InlineKeyboardMarkup:
    a, b = row["a"], row["b"]
    return _kb([("🔼 Свернуть" if full else "ℹ️ Подробнее", f"fm:{'c' if full else 'm'}:{a}:{b}"),
                ("👨‍👩‍👧 Семья", f"fm:f:{a}:{b}")],
               [("🏆 Топ браков", "fm:t:0"), ("💔 Развод", f"fm:d:{a}:{b}")])


def family_kb(core: Core, row) -> InlineKeyboardMarkup:
    a, b = row["a"], row["b"]
    return _kb([("✏️ Название", f"fm:nm:{a}:{b}"), ("📝 Описание", f"fm:ab:{a}:{b}")],
               [("👶 Завести ребёнка", f"fm:k:{a}:{b}"), ("🗑 Удалить ребёнка", f"fm:kd:{a}:{b}")],
               [("🙈 Скрыть из топа" if not row["top_hidden"] else "🏆 Показать в топе", f"fm:rt:{a}:{b}")],
               [("⬅️ К браку", f"fm:c:{a}:{b}")])


async def _send(core: Core, chat_id: int, text: str, markup=None, reply_to=None):
    kw = {}
    if reply_to:
        kw["reply_parameters"] = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
    return await core.bot.send_message(chat_id, text, reply_markup=markup, **kw)


async def _show(core: Core, msg, text: str, markup=None):
    try:
        await core.bot.edit_message_text(text, chat_id=msg.chat.id, message_id=msg.message_id, reply_markup=markup)
    except Exception:
        pass        # «message is not modified» и подобное


# ============================================================ предложение брака

@cmd("брак", "Предложить брак", "Браки", 0, ["брак", "пожениться"])
async def h_marry(ctx: Ctx):
    core = ctx.core
    ans = ctx.tokens[0].lower() if ctx.tokens else ""
    if ans in ("да", "нет", "yes", "no"):
        p = PROPOSALS.get((ctx.chat_id, ctx.uid))
        if not p or p["until"] < now():
            return await ctx.err("Вам никто не предлагал брак (или предложение устарело).")
        PROPOSALS.pop((ctx.chat_id, ctx.uid), None)
        if ans in ("да", "yes"):
            err = register(core, ctx.chat_id, p["from"], ctx.uid)
            if err:
                return await ctx.reply("💔 " + esc(err))
            row = pair_row(core, ctx.chat_id, p["from"], ctx.uid)
            return await ctx.reply(f"💒 {core.m(p['from'])} и {core.m(ctx.uid)} теперь в браке! Совет да любовь!",
                                   markup=card_kb(row))
        return await ctx.reply(f"💔 {core.m(ctx.uid)} отказал(а) {core.m(p['from'])}.")
    ids, _ = await ctx.targets()
    if not ids:
        return await ctx.err("Ответьте на сообщение или укажите @ника: !брак @ник")
    t = ids[0]
    if t == ctx.uid or t == core.me_id:
        return await ctx.err("Выберите другого человека.")
    if active(core, ctx.chat_id, ctx.uid):
        return await ctx.err("Вы уже в браке. Сначала: развод")
    if active(core, ctx.chat_id, t):
        return await ctx.err("Этот участник уже состоит в браке.")
    PROPOSALS[(ctx.chat_id, t)] = {"from": ctx.uid, "until": now() + PROPOSAL_TTL}
    await ctx.reply(f"💍 {core.m(t)}, {core.m(ctx.uid)} предлагает вам брак!\n"
                    "Ответьте кнопкой или командой «брак да» / «брак нет».",
                    markup=_kb([("Согласиться 💞", f"mr:y:{ctx.uid}:{t}"), ("Отказать 💔", f"mr:n:{ctx.uid}:{t}")]))


@router.callback_query(F.data.startswith("mr:"))
async def on_marry(cq: CallbackQuery, core: Core):
    try:
        _, ans, a, b = cq.data.split(":")
        a, b = int(a), int(b)
    except ValueError:
        return await cq.answer()
    msg = cq.message
    if not msg:
        return await cq.answer()
    chat = msg.chat.id
    if cq.from_user.id != b:
        if core.get(chat, "marriage_inline_notify"):
            return await cq.answer("Это предложение адресовано не вам.", show_alert=True)
        return await cq.answer()
    PROPOSALS.pop((chat, b), None)
    if ans == "y":
        err = register(core, chat, a, b)
        if err:
            await _show(core, msg, "💔 " + esc(err))
        else:
            row = pair_row(core, chat, a, b)
            await _show(core, msg, f"💒 {core.m(a)} и {core.m(b)} теперь в браке! Совет да любовь!", card_kb(row))
    else:
        await _show(core, msg, f"💔 {core.m(b)} отказал(а) {core.m(a)}.")
    await cq.answer()


@cmd("брак инлайны", "Уведомления о нажатии кнопок брака", "Браки", 3, ["+инлайны", "-инлайны"], log=True)
async def h_inlines(ctx: Ctx):
    on = ctx.phrase.startswith("+")
    ctx.core.put(ctx.chat_id, "marriage_inline_notify", 1 if on else 0)
    await ctx.reply("✅ Уведомления при нажатии чужих кнопок " + ("включены." if on else "выключены."))


@cmd("поженить пару", "Поженить пару (в обход предложения)", "Браки", 2, ["поженить пару", "поженить"], log=True)
async def h_wed(ctx: Ctx):
    ids, _ = await ctx.targets()
    r = ctx.real_reply()
    if len(ids) == 1 and r and r.from_user and r.from_user.id != ids[0]:
        ctx.core.reg_user(r.from_user)
        ids.append(r.from_user.id)
    if len(ids) < 2:
        return await ctx.err("Укажите двоих: поженить пару @ник @ник (или один ник и ответ на сообщение).")
    a, b = ids[:2]
    err = register(ctx.core, ctx.chat_id, a, b)
    if err:
        return await ctx.err(esc(err))
    ctx.core.audit(ctx.chat_id, ctx.uid, "поженить пару", f"{a}+{b}")
    row = pair_row(ctx.core, ctx.chat_id, a, b)
    await ctx.reply(f"💒 {ctx.core.m(a)} и {ctx.core.m(b)} теперь в браке! Совет да любовь!", markup=card_kb(row))


# ============================================================ карточки

async def _card_for(ctx: Ctx, uid: int, own: bool):
    row = active(ctx.core, ctx.chat_id, uid)
    if not row:
        d = divorced(ctx.core, ctx.chat_id, uid)
        who = "Вы не в браке" if own else f"{ctx.core.m(uid)} не в браке"
        if d and own and d["divorced_at"] + RESTORE_SECS > now():
            left = d["divorced_at"] + RESTORE_SECS - now()
            return await ctx.reply(f"💔 {who}. Брак с {ctx.core.m(other(d, uid))} можно восстановить ещё {_dur(left)}.",
                                   markup=_kb([("💞 Восстановить брак", f"fm:rs:{d['a']}:{d['b']}")]))
        return await ctx.reply(who + ("." if not own else ". Предложить: !брак @ник"))
    await ctx.reply(card_text(ctx.core, row), markup=card_kb(row))


@cmd("мой брак", "Мой брак", "Браки", 0, ["мой брак", "моя пара", "брак инфо"])
async def h_my_marriage(ctx: Ctx):
    await _card_for(ctx, ctx.uid, True)


@cmd("твой брак", "Брак другого участника", "Браки", 0, ["твой брак", "брак пользователя"])
async def h_his_marriage(ctx: Ctx):
    ids, _ = await ctx.targets()
    if not ids:
        return await ctx.err("Укажите участника: твой брак @ник (или ответом на сообщение).")
    await _card_for(ctx, ids[0], ids[0] == ctx.uid)


@cmd("семья", "Управление семьёй", "Браки", 0, ["семья", "моя семья"])
async def h_family(ctx: Ctx):
    row = active(ctx.core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.reply("У вас нет семьи: сначала нужен брак. Предложить: !брак @ник")
    await ctx.reply(family_text(ctx.core, row), markup=family_kb(ctx.core, row))


def _page(rows: list, p: int):
    pages = max((len(rows) + PAGE - 1) // PAGE, 1)
    p = min(max(p, 0), pages - 1)
    return rows[p * PAGE:(p + 1) * PAGE], p, pages


def list_text(core: Core, chat_id: int, p: int, top: bool):
    if top:
        rows = core.db.query("SELECT * FROM marriages WHERE chat_id=? AND divorced_at=0 AND top_hidden=0"
                             " ORDER BY at", (chat_id,))
    else:
        rows = core.db.query("SELECT * FROM marriages WHERE chat_id=? AND divorced_at=0 ORDER BY at", (chat_id,))
    if not rows:
        return "В чате пока нет браков.", None
    chunk, p, pages = _page(rows, p)
    lines = []
    for i, r in enumerate(chunk, p * PAGE + 1):
        t = f" «{esc(r['title'])}»" if r["title"] else ""
        lines.append(f"{i}. {core.m(r['a'])} + {core.m(r['b'])}{t} — {_dur(now() - r['at'])}")
    key = "t" if top else "l"
    nav = []
    if p > 0:
        nav.append(("◀️", f"fm:{key}:{p - 1}"))
    if p < pages - 1:
        nav.append(("▶️", f"fm:{key}:{p + 1}"))
    head = "🏆 <b>Топ браков</b>" if top else "💒 <b>Браки чата</b>"
    return f"{head} (стр. {p + 1}/{pages})\n" + "\n".join(lines), _kb(nav)


@cmd("браки", "Список браков чата", "Браки", 0, ["браки"])
async def h_marriages(ctx: Ctx):
    p = int(ctx.tokens[0]) - 1 if ctx.tokens and ctx.tokens[0].isdigit() else 0
    text, kb = list_text(ctx.core, ctx.chat_id, p, False)
    await ctx.reply(text, markup=kb)


@cmd("топ браков", "Самые долгие браки чата", "Браки", 0, ["топ браков"])
async def h_top_marriages(ctx: Ctx):
    p = int(ctx.tokens[0]) - 1 if ctx.tokens and ctx.tokens[0].isdigit() else 0
    text, kb = list_text(ctx.core, ctx.chat_id, p, True)
    await ctx.reply(text, markup=kb)


@cmd("брак рейтинг", "Показать / скрыть пару в топе", "Браки", 0, ["+брак рейтинг", "-брак рейтинг"])
async def h_rating(ctx: Ctx):
    row = active(ctx.core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.err("Вы не в браке.")
    hide = ctx.phrase.startswith("-")
    ctx.core.db.execute("UPDATE marriages SET top_hidden=? WHERE chat_id=? AND a=? AND b=?",
                        (int(hide), ctx.chat_id, row["a"], row["b"]))
    await ctx.reply("🙈 Ваша пара скрыта из топа браков." if hide else "🏆 Ваша пара снова в топе браков.")


# ============================================================ название и описание

async def _set_text(ctx: Ctx, field: str, limit: int, label: str):
    row = active(ctx.core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.err("Вы не в браке.")
    text = ctx.text_arg().strip()
    if not text:
        PENDING[(ctx.chat_id, ctx.uid)] = {"kind": field, "a": row["a"], "b": row["b"], "until": now() + PENDING_TTL}
        sent = await ctx.core.bot.send_message(ctx.chat_id, f"✏️ Введите {label} (до {limit} символов) — "
                                               f"ответом на это сообщение. Чтобы убрать — «-».",
                                               reply_parameters=ReplyParameters(message_id=ctx.msg.message_id,
                                                                                allow_sending_without_reply=True))
        PENDING[(ctx.chat_id, ctx.uid)]["prompt"] = getattr(sent, "message_id", 0)
        return
    await _apply_text(ctx.core, ctx.chat_id, row, field, text, limit, label, ctx.reply)


async def _apply_text(core: Core, chat_id: int, row, field: str, text: str, limit: int, label: str, reply):
    text = "" if text.strip() == "-" else " ".join(text.split())[:limit]
    core.db.execute(f"UPDATE marriages SET {field}=? WHERE chat_id=? AND a=? AND b=?",
                    (text, chat_id, row["a"], row["b"]))
    await reply(f"✅ {label.capitalize()} " + (f"установлено: <b>{esc(text)}</b>" if text else "удалено."))


@cmd("брак название", "Название семьи", "Браки", 0, ["брак название", "семья название"])
async def h_title(ctx: Ctx):
    await _set_text(ctx, "title", TITLE_MAX, "название семьи")


@cmd("брак описание", "Описание семьи", "Браки", 0, ["брак описание", "семья описание"])
async def h_about(ctx: Ctx):
    await _set_text(ctx, "about", ABOUT_MAX, "описание семьи")


# ============================================================ дети

def _kid_gender(tok: str):
    t = tok.lower()
    if t in ("м", "мальчик", "сын", "парень", "m"):
        return "m"
    if t in ("ж", "д", "девочка", "дочь", "дочка", "f"):
        return "f"
    return None


async def _ask_partner(core: Core, row, init: int, name: str, gender: str, reply_to=None):
    partner = other(row, init)
    mx = core.get(row["chat_id"], "marriage_kids_max")
    if len(kids_of(core, row)) >= mx:
        return f"В семье уже максимум детей ({mx})."
    name = " ".join(name.split())[:NAME_MAX]
    if not name:
        return "Введите имя ребёнка."
    tok = secrets.token_hex(4)
    TOKENS[tok] = {"chat": row["chat_id"], "a": row["a"], "b": row["b"], "name": name, "g": gender,
                   "init": init, "until": now() + PENDING_TTL}
    icon = "сына 👦" if gender == "m" else "дочь 👧"
    await _send(core, row["chat_id"], f"👶 {core.m(partner)}, {core.m(init)} хочет завести {icon} по имени "
                f"<b>{esc(name)}</b>. Вы согласны?",
                _kb([("Согласен(на) 💞", f"fm:ky:{tok}"), ("Против 💔", f"fm:kn:{tok}")]), reply_to)
    return None


@cmd("ребёнок", "Завести ребёнка", "Браки", 0, ["ребенок", "завести ребенка", "ребенок завести", "+ребенок"])
async def h_kid(ctx: Ctx):
    core = ctx.core
    row = active(core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.err("Нужен брак: !брак @ник")
    toks = list(ctx.tokens)
    if toks and toks[0].lower() in ("завести",):
        toks = toks[1:]
    g = _kid_gender(toks[0]) if toks else None
    if not g or len(toks) < 2:
        return await ctx.reply("Формат: <code>ребёнок м Имя</code> или <code>ребёнок ж Имя</code> — "
                               "либо кнопка «Завести ребёнка» в меню «семья».",
                               markup=_kb([("👨‍👩‍👧 Открыть семью", f"fm:f:{row['a']}:{row['b']}")]))
    err = await _ask_partner(core, row, ctx.uid, " ".join(toks[1:]), g, ctx.msg.message_id)
    if err:
        await ctx.err(err)


@cmd("ребёнок удалить", "Удалить ребёнка", "Браки", 0, ["ребенок удалить", "-ребенок"])
async def h_kid_del(ctx: Ctx):
    row = active(ctx.core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.err("Вы не в браке.")
    kids = kids_of(ctx.core, row)
    if not kids:
        return await ctx.err("В вашей семье нет детей.")
    await ctx.reply("🗑 Кого удалить из семьи?", markup=_kb(
        *[[(f"{k['name']}", f"fm:kx:{row['a']}:{row['b']}:{k['id']}")] for k in kids],
        [("Отмена", f"fm:f:{row['a']}:{row['b']}")]))


# ============================================================ развод

@cmd("развод", "Развестись", "Браки", 0, ["развод", "развестись"])
async def h_divorce(ctx: Ctx):
    core = ctx.core
    row = active(core, ctx.chat_id, ctx.uid)
    if not row:
        return await ctx.err("Вы не в браке.")
    divorce(core, row, ctx.uid)
    sp = other(row, ctx.uid)
    await ctx.reply(f"💔 {core.m(ctx.uid)} и {core.m(sp)} больше не в браке.\n"
                    f"У вас {RESTORE_SECS // 86400} дня, чтобы восстановить брак.",
                    markup=_kb([("💞 Восстановить брак", f"fm:rs:{row['a']}:{row['b']}")]))


@cmd("развести пару", "Развести пару", "Браки", 2, ["развести пару", "развести"], log=True)
async def h_divorce_pair(ctx: Ctx):
    core = ctx.core
    ids, _ = await ctx.targets()
    if not ids:
        return await ctx.err("Укажите участника или обоих супругов: развести пару @ник @ник")
    row = active(core, ctx.chat_id, ids[0])
    if not row:
        return await ctx.err("Этот участник не в браке.")
    if len(ids) > 1 and not (ids[1] in (row["a"], row["b"])):
        return await ctx.err("Эти двое не состоят в браке друг с другом.")
    divorce(core, row, ctx.uid)
    core.audit(ctx.chat_id, ctx.uid, "развести пару", f"{row['a']}+{row['b']}")
    await ctx.reply(f"💔 {core.m(row['a'])} и {core.m(row['b'])} разведены. Брак можно восстановить "
                    f"в течение {RESTORE_SECS // 86400} дней: «поженить пару».")


@cmd("развести вышедших", "Развести пары по режиму развода", "Браки", 2, ["развести вышедших"], log=True)
async def h_divorce_left(ctx: Ctx):
    mode = ctx.core.get(ctx.chat_id, "marriage_divorce_mode")
    if mode not in ("one", "two"):
        return await ctx.err("Режим развода выключен. Включить: брак режим развода один|два")
    rows = dissolvable(ctx.core, ctx.chat_id)
    for r in rows:
        divorce(ctx.core, r, ctx.uid)
    await ctx.reply(f"💔 Разведено пар: {len(rows)}.")


@cmd("сброс браков", "Развести все пары чата", "Браки", 4, ["сброс браков"], log=True)
async def h_reset(ctx: Ctx):
    n = ctx.core.db.scalar("SELECT COUNT(*) FROM marriages WHERE chat_id=? AND divorced_at=0", (ctx.chat_id,), 0)
    if not n:
        return await ctx.err("В чате нет браков.")
    await ctx.reply(f"⚠️ Развести все пары чата ({n})? Восстановить можно в течение {RESTORE_SECS // 86400} дней.",
                    markup=_kb([("Да, развести всех", "fm:rsy"), ("Отмена", "fm:rsn")]))


_MODES = {"один": "one", "одного": "one", "1": "one", "one": "one", "два": "two", "оба": "two", "2": "two",
          "two": "two", "выключить": "off", "выкл": "off", "off": "off", "нет": "off"}
_MODE_TXT = {"off": "выключен", "one": "брак распадается, если вышел один из супругов",
             "two": "брак распадается, если вышли оба супруга"}


def _mode_view(core: Core, chat_id: int):
    cur = core.get(chat_id, "marriage_divorce_mode")
    mark = lambda k, t: (("✅ " if cur == k else "") + t, f"fm:dm:{k}")      # noqa: E731
    return (f"⚙️ <b>Режим развода:</b> {_MODE_TXT.get(cur, cur)}.",
            _kb([mark("one", "Один"), mark("two", "Оба"), mark("off", "Выключить")]))


@cmd("брак режим развода", "Режим развода при выходе из чата", "Браки", 3, ["брак режим развода"], log=True)
async def h_mode(ctx: Ctx):
    if ctx.tokens:
        m = _MODES.get(ctx.tokens[0].lower())
        if not m:
            return await ctx.err("Режимы: один, два, выключить.")
        ctx.core.put(ctx.chat_id, "marriage_divorce_mode", m)
    text, kb = _mode_view(ctx.core, ctx.chat_id)
    await ctx.reply(text, markup=kb)


# ============================================================ ввод текста ответом

async def pending_input(core: Core, bot, msg) -> bool:
    """Ответ на запрос бота («введите название семьи / имя ребёнка»). True — сообщение обработано."""
    uid = msg.from_user.id if msg.from_user else 0
    key = (msg.chat.id, uid)
    p = PENDING.get(key)
    if not p:
        return False
    if p["until"] < now():
        PENDING.pop(key, None)
        return False
    r = getattr(msg, "reply_to_message", None)
    text = (msg.text or "").strip()
    if not r or r.message_id != p.get("prompt") or not text:
        return False
    PENDING.pop(key, None)
    row = pair_row(core, msg.chat.id, p["a"], p["b"])
    if not row or row["divorced_at"] or uid not in (row["a"], row["b"]):
        return True

    async def reply(t):
        await _send(core, msg.chat.id, t, None, msg.message_id)

    if p["kind"] == "title":
        await _apply_text(core, msg.chat.id, row, "title", text, TITLE_MAX, "название семьи", reply)
    elif p["kind"] == "about":
        await _apply_text(core, msg.chat.id, row, "about", text, ABOUT_MAX, "описание семьи", reply)
    elif p["kind"] == "kid":
        err = await _ask_partner(core, row, uid, text, p["g"], msg.message_id)
        if err:
            await reply("❌ " + err)
    return True


# ============================================================ кнопки меню

async def _deny(core: Core, cq: CallbackQuery, text: str):
    chat = cq.message.chat.id if cq.message else 0
    await cq.answer(text if core.get(chat, "marriage_inline_notify") else None,
                    show_alert=bool(core.get(chat, "marriage_inline_notify")))


@router.callback_query(F.data.startswith("fm:"))
async def on_family(cq: CallbackQuery, core: Core):
    msg = cq.message
    if not msg:
        return await cq.answer()
    chat, uid = msg.chat.id, cq.from_user.id
    parts = cq.data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    try:
        # --- без привязки к браку
        if act in ("t", "l"):
            text, kb = list_text(core, chat, int(parts[2]), act == "t")
            await _show(core, msg, text, kb)
            return await cq.answer()
        if act == "dm":                                   # режим развода (ранг 3+)
            if core.rank_of(chat, uid) < 3:
                return await _deny(core, cq, "Нужен 3 ранг.")
            core.put(chat, "marriage_divorce_mode", parts[2])
            text, kb = _mode_view(core, chat)
            await _show(core, msg, text, kb)
            return await cq.answer("Сохранено")
        if act in ("rsy", "rsn"):                         # сброс всех браков (ранг 4+)
            if core.rank_of(chat, uid) < 4:
                return await _deny(core, cq, "Нужен 4 ранг.")
            if act == "rsn":
                await _show(core, msg, "Отменено.")
                return await cq.answer()
            rows = core.db.query("SELECT * FROM marriages WHERE chat_id=? AND divorced_at=0", (chat,))
            for r in rows:
                divorce(core, r, uid)
            core.audit(chat, uid, "сброс браков", str(len(rows)))
            await _show(core, msg, f"💔 Разведено пар: {len(rows)}.")
            return await cq.answer()
        if act in ("ky", "kn"):                           # согласие партнёра на ребёнка
            return await _kid_consent(core, cq, msg, act, parts[2])
        a, b = int(parts[2]), int(parts[3])
        row = pair_row(core, chat, a, b)
        if act == "rs":                                   # восстановление брака
            if uid not in (a, b) and core.rank_of(chat, uid) < 2:
                return await _deny(core, cq, "Это не ваш брак.")
            if not row or not row["divorced_at"]:
                return await cq.answer("Брак уже действует.", show_alert=True)
            if row["divorced_at"] + RESTORE_SECS < now():
                return await cq.answer("Время на восстановление вышло.", show_alert=True)
            err = register(core, chat, a, b)
            if err:
                return await cq.answer(err, show_alert=True)
            row = pair_row(core, chat, a, b)
            await _show(core, msg, "💞 Брак восстановлен!\n\n" + card_text(core, row), card_kb(row))
            return await cq.answer()
        if not row or row["divorced_at"]:
            await _show(core, msg, "💔 Этот брак уже расторгнут.")
            return await cq.answer()
        if act in ("c", "m"):                             # карточку может открыть любой — менять только супруги
            await _show(core, msg, card_text(core, row, act == "m"), card_kb(row, act == "m"))
            return await cq.answer()
        if uid not in (a, b):
            return await _deny(core, cq, "Управлять браком могут только супруги.")
        if act == "f":
            await _show(core, msg, family_text(core, row), family_kb(core, row))
        elif act == "d":
            await _show(core, msg, f"💔 {core.m(a)} и {core.m(b)}: точно развестись?",
                        _kb([("Да, развестись", f"fm:dy:{a}:{b}"), ("Отмена", f"fm:c:{a}:{b}")]))
        elif act == "dy":
            divorce(core, row, uid)
            await _show(core, msg, f"💔 {core.m(a)} и {core.m(b)} больше не в браке.\n"
                        f"У вас {RESTORE_SECS // 86400} дня, чтобы восстановить брак.",
                        _kb([("💞 Восстановить брак", f"fm:rs:{a}:{b}")]))
        elif act in ("nm", "ab"):
            kind, label, lim = (("title", "название семьи", TITLE_MAX) if act == "nm"
                                else ("about", "описание семьи", ABOUT_MAX))
            sent = await _send(core, chat, f"✏️ {core.m(uid)}, введите {label} (до {lim} символов) — ответом на "
                               "это сообщение. Чтобы убрать — «-».", None, msg.message_id)
            PENDING[(chat, uid)] = {"kind": kind, "a": a, "b": b, "until": now() + PENDING_TTL,
                                    "prompt": getattr(sent, "message_id", 0)}
        elif act == "rt":
            core.db.execute("UPDATE marriages SET top_hidden=? WHERE chat_id=? AND a=? AND b=?",
                            (0 if row["top_hidden"] else 1, chat, a, b))
            row = pair_row(core, chat, a, b)
            await _show(core, msg, family_text(core, row), family_kb(core, row))
        elif act == "k":
            mx = core.get(chat, "marriage_kids_max")
            if len(kids_of(core, row)) >= mx:
                return await cq.answer(f"В семье уже максимум детей ({mx}).", show_alert=True)
            await _show(core, msg, "👶 Кого вы хотите завести?",
                        _kb([("👦 Сын", f"fm:kg:{a}:{b}:m"), ("👧 Дочь", f"fm:kg:{a}:{b}:f")],
                            [("⬅️ Назад", f"fm:f:{a}:{b}")]))
        elif act == "kg":
            sent = await _send(core, chat, f"👶 {core.m(uid)}, как назовёте {'сына' if parts[4] == 'm' else 'дочь'}? "
                               f"Введите имя (до {NAME_MAX} символов) ответом на это сообщение.", None, msg.message_id)
            PENDING[(chat, uid)] = {"kind": "kid", "g": parts[4], "a": a, "b": b, "until": now() + PENDING_TTL,
                                    "prompt": getattr(sent, "message_id", 0)}
            await _show(core, msg, family_text(core, row), family_kb(core, row))
        elif act == "kd":
            kids = kids_of(core, row)
            if not kids:
                return await cq.answer("В вашей семье нет детей.", show_alert=True)
            await _show(core, msg, "🗑 Кого удалить из семьи?", _kb(
                *[[(k["name"], f"fm:kx:{a}:{b}:{k['id']}")] for k in kids], [("Отмена", f"fm:f:{a}:{b}")]))
        elif act == "kx":
            k = core.db.one("SELECT * FROM family_kids WHERE id=? AND chat_id=? AND a=? AND b=?",
                            (int(parts[4]), chat, a, b))
            if not k:
                return await cq.answer("Ребёнка уже нет.", show_alert=True)
            await _show(core, msg, f"Точно удалить {esc(k['name'])} из семьи?",
                        _kb([("Да", f"fm:kdy:{a}:{b}:{k['id']}"), ("Отмена", f"fm:f:{a}:{b}")]))
        elif act == "kdy":
            core.db.execute("DELETE FROM family_kids WHERE id=? AND chat_id=? AND a=? AND b=?",
                            (int(parts[4]), chat, a, b))
            await _show(core, msg, family_text(core, row), family_kb(core, row))
        await cq.answer()
    except Exception:
        log.exception("family callback %s failed", cq.data)
        await cq.answer("Что-то пошло не так.", show_alert=True)


async def _kid_consent(core: Core, cq: CallbackQuery, msg, act: str, tok: str):
    t = TOKENS.get(tok)
    if not t or t["until"] < now():
        TOKENS.pop(tok, None)
        await _show(core, msg, "⌛ Предложение устарело.")
        return await cq.answer()
    chat, uid = msg.chat.id, cq.from_user.id
    partner = t["b"] if t["a"] == t["init"] else t["a"]
    if uid != partner:
        return await _deny(core, cq, "Согласие должен дать второй супруг.")
    TOKENS.pop(tok, None)
    row = pair_row(core, chat, t["a"], t["b"])
    if not row or row["divorced_at"]:
        await _show(core, msg, "💔 Этот брак уже расторгнут.")
        return await cq.answer()
    if act == "kn":
        await _show(core, msg, f"💔 {core.m(uid)} пока не готов(а) к ребёнку.")
        return await cq.answer()
    mx = core.get(chat, "marriage_kids_max")
    if len(kids_of(core, row)) >= mx:
        await _show(core, msg, f"В семье уже максимум детей ({mx}).")
        return await cq.answer()
    core.db.execute("INSERT INTO family_kids(chat_id,a,b,name,gender,born_at) VALUES(?,?,?,?,?,?)",
                    (chat, row["a"], row["b"], t["name"], t["g"], now()))
    row = pair_row(core, chat, t["a"], t["b"])
    await _show(core, msg, f"🍼 В семье {core.m(row['a'])} и {core.m(row['b'])} пополнение: "
                f"{'сын' if t['g'] == 'm' else 'дочь'} <b>{esc(t['name'])}</b>! Поздравляем!",
                _kb([("👨‍👩‍👧 Семья", f"fm:f:{row['a']}:{row['b']}")]))
    await cq.answer()


def cleanup() -> None:
    t = now()
    for d in (PENDING, PROPOSALS, TOKENS):
        for k in [k for k, v in d.items() if v.get("until", 0) < t]:
            d.pop(k, None)
