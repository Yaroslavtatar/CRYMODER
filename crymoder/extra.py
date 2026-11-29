"""Модули в стиле Iris: заметки, закладки, таймеры, браки, дуэли, розыгрыши, репорты, награды.
Кнопочные сценарии (брак, дуэль, розыгрыш) обрабатываются роутером `router` (callback_data: mr:/du:/gw:)."""
import logging
import random

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from .commands import Ctx
from .core import Core
from .fun import plural
from .registry import cmd
from .utils import FOREVER, esc, fmt_duration, fmt_ts, now, take_period

log = logging.getLogger("crymoder.extra")
router = Router(name="extra")


def _kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in r]
                                                 for r in rows])


def _on(core: Core, chat_id: int, code: str) -> bool:
    return core.module_on(chat_id, code)


# ============================================================ заметки

_NOTE_LIMIT = 100


@cmd("заметка добавить", "Сохранить заметку", "Заметки", 1, ["+заметка"], log=True)
async def h_note_add(ctx: Ctx):
    if not ctx.tokens:
        return await ctx.err("Формат: +заметка {название} {текст}")
    name = ctx.tokens[0].lower().lstrip("#")[:30]
    body = ctx.text_arg()[len(ctx.tokens[0]):].strip()
    r = ctx.real_reply()
    if not body and r:
        body = (r.text or r.caption or "").strip()
    if not body:
        return await ctx.err("Добавьте текст заметки или ответьте на сообщение.")
    n = ctx.core.db.scalar("SELECT COUNT(*) FROM notes WHERE chat_id=?", (ctx.chat_id,), 0)
    if n >= _NOTE_LIMIT and not ctx.core.db.one("SELECT 1 FROM notes WHERE chat_id=? AND name=?", (ctx.chat_id, name)):
        return await ctx.err(f"Лимит заметок: {_NOTE_LIMIT}.")
    ctx.core.db.execute("INSERT INTO notes(chat_id,name,text,by_id,at) VALUES(?,?,?,?,?)"
                        " ON CONFLICT(chat_id,name) DO UPDATE SET text=excluded.text, by_id=excluded.by_id,"
                        " at=excluded.at", (ctx.chat_id, name, body[:3000], ctx.uid, now()))
    await ctx.reply(f"✅ Заметка <code>{esc(name)}</code> сохранена. Вызвать: заметка {esc(name)}")


@cmd("заметка удалить", "Удалить заметку", "Заметки", 1, ["-заметка"], log=True)
async def h_note_del(ctx: Ctx):
    name = ctx.tokens[0].lower().lstrip("#") if ctx.tokens else ""
    row = ctx.core.db.one("SELECT 1 FROM notes WHERE chat_id=? AND name=?", (ctx.chat_id, name))
    if not row:
        return await ctx.err("Такой заметки нет.")
    ctx.core.db.execute("DELETE FROM notes WHERE chat_id=? AND name=?", (ctx.chat_id, name))
    await ctx.reply(f"✅ Заметка <code>{esc(name)}</code> удалена.")


@cmd("заметка", "Показать заметку", "Заметки", 0, ["заметка"])
async def h_note(ctx: Ctx):
    name = ctx.tokens[0].lower().lstrip("#") if ctx.tokens else ""
    row = ctx.core.db.one("SELECT text FROM notes WHERE chat_id=? AND name=?", (ctx.chat_id, name)) if name else None
    if not row:
        return await ctx.err("Заметка не найдена. Список: заметки")
    await ctx.reply(esc(row["text"]))


@cmd("заметки", "Список заметок", "Заметки", 0, ["заметки"])
async def h_notes(ctx: Ctx):
    names = [r["name"] for r in ctx.core.db.query("SELECT name FROM notes WHERE chat_id=? ORDER BY name",
                                                  (ctx.chat_id,))]
    await ctx.reply("📝 Заметки: " + ", ".join(f"<code>{esc(n)}</code>" for n in names) if names
                    else "Заметок пока нет. Создать: +заметка {название} {текст}")


# ============================================================ закладки

_BM_LIMIT = 30


def _msg_link(chat_id: int, message_id: int) -> str:
    s = str(chat_id)
    return f"https://t.me/c/{s[4:]}/{message_id}" if s.startswith("-100") else ""


@cmd("закладка добавить", "Сохранить закладку на сообщение", "Закладки", 0, ["+закладка"])
async def h_bm_add(ctx: Ctx):
    r = ctx.real_reply()
    if not r:
        return await ctx.err("Ответьте командой на сообщение: +закладка {название}")
    n = ctx.core.db.scalar("SELECT COUNT(*) FROM bookmarks WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.uid), 0)
    if n >= _BM_LIMIT:
        return await ctx.err(f"Лимит закладок: {_BM_LIMIT}.")
    title = " ".join(ctx.tokens)[:60] or (r.text or r.caption or "сообщение")[:40]
    i = ctx.core.db.execute("INSERT INTO bookmarks(chat_id,user_id,message_id,title,at) VALUES(?,?,?,?,?)",
                            (ctx.chat_id, ctx.uid, r.message_id, title, now()))
    await ctx.reply(f"🔖 Закладка №{i} сохранена.")


@cmd("закладки", "Мои закладки", "Закладки", 0, ["закладки", "мои закладки"])
async def h_bms(ctx: Ctx):
    rows = ctx.core.db.query("SELECT * FROM bookmarks WHERE chat_id=? AND user_id=? ORDER BY id",
                             (ctx.chat_id, ctx.uid))
    if not rows:
        return await ctx.err("Закладок нет. Ответьте на сообщение: +закладка {название}")
    lines = []
    for r in rows:
        link = _msg_link(ctx.chat_id, r["message_id"])
        label = esc(r["title"])
        lines.append(f"{r['id']}. " + (f'<a href="{link}">{label}</a>' if link else label))
    await ctx.reply("🔖 <b>Ваши закладки</b>\n" + "\n".join(lines))


@cmd("закладка удалить", "Удалить закладку", "Закладки", 0, ["-закладка"])
async def h_bm_del(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        return await ctx.err("Формат: -закладка {номер}")
    row = ctx.core.db.one("SELECT 1 FROM bookmarks WHERE id=? AND chat_id=? AND user_id=?",
                          (int(ctx.tokens[0]), ctx.chat_id, ctx.uid))
    if not row:
        return await ctx.err("Такой закладки у вас нет.")
    ctx.core.db.execute("DELETE FROM bookmarks WHERE id=?", (int(ctx.tokens[0]),))
    await ctx.reply("✅ Закладка удалена.")


# ============================================================ таймеры

_TIMER_LIMIT = 10
_TIMER_MAX = 365 * 86400


@cmd("таймер", "Поставить напоминание", "Таймеры", 0, ["таймер", "напомни", "напомнить"])
async def h_timer(ctx: Ctx):
    secs, rest = take_period(list(ctx.tokens))
    if secs is None or secs == FOREVER or secs < 10:
        return await ctx.err("Формат: !таймер 30m позвонить маме (срок: 10m, 2h, 1d или «2 часа»; от 10 секунд).")
    if secs > _TIMER_MAX:
        return await ctx.err("Максимальный срок — 1 год.")
    n = ctx.core.db.scalar("SELECT COUNT(*) FROM timers WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.uid), 0)
    if n >= _TIMER_LIMIT:
        return await ctx.err(f"Не больше {_TIMER_LIMIT} активных таймеров.")
    text = " ".join(rest)[:300]
    i = ctx.core.db.execute("INSERT INTO timers(chat_id,user_id,message_id,fire_at,text) VALUES(?,?,?,?,?)",
                            (ctx.chat_id, ctx.uid, ctx.msg.message_id, now() + secs, text))
    await ctx.reply(f"⏰ Таймер №{i} через {fmt_duration(secs)}" + (f": {esc(text)}" if text else "."))


@cmd("таймеры", "Мои таймеры", "Таймеры", 0, ["таймеры", "мои таймеры"])
async def h_timers(ctx: Ctx):
    rows = ctx.core.db.query("SELECT * FROM timers WHERE chat_id=? AND user_id=? ORDER BY fire_at",
                             (ctx.chat_id, ctx.uid))
    if not rows:
        return await ctx.reply("Активных таймеров нет.")
    await ctx.reply("⏰ <b>Ваши таймеры</b>\n" + "\n".join(
        f"{r['id']}. {fmt_ts(r['fire_at'])}" + (f" — {esc(r['text'])}" if r["text"] else "") for r in rows))


@cmd("таймер удалить", "Отменить таймер", "Таймеры", 0, ["-таймер"])
async def h_timer_del(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        return await ctx.err("Формат: -таймер {номер}")
    row = ctx.core.db.one("SELECT 1 FROM timers WHERE id=? AND chat_id=? AND user_id=?",
                          (int(ctx.tokens[0]), ctx.chat_id, ctx.uid))
    if not row:
        return await ctx.err("Такого таймера у вас нет.")
    ctx.core.db.execute("DELETE FROM timers WHERE id=?", (int(ctx.tokens[0]),))
    await ctx.reply("✅ Таймер отменён.")


async def fire_timers(core: Core, bot) -> int:
    """Отправляет сработавшие таймеры. Вызывается из фонового цикла."""
    rows = core.db.query("SELECT * FROM timers WHERE fire_at<=? ORDER BY fire_at LIMIT 50", (now(),))
    for r in rows:
        core.db.execute("DELETE FROM timers WHERE id=?", (r["id"],))
        if not core.module_on(r["chat_id"], "timers"):
            continue
        try:
            await bot.send_message(r["chat_id"], f"⏰ {core.m(r['user_id'])}, напоминание"
                                   + (f": {esc(r['text'])}" if r["text"] else "!"),
                                   reply_to_message_id=r["message_id"], allow_sending_without_reply=True)
        except Exception:
            log.warning("timer %s not delivered", r["id"], exc_info=True)
    return len(rows)


# ============================================================ браки

def _pair(a: int, b: int):
    return (a, b) if a < b else (b, a)


def _spouse(core: Core, chat_id: int, uid: int):
    r = core.db.one("SELECT a,b,at FROM marriages WHERE chat_id=? AND (a=? OR b=?)", (chat_id, uid, uid))
    return (r["b"] if r["a"] == uid else r["a"], r["at"]) if r else (None, 0)


@cmd("брак", "Предложить брак", "Браки", 0, ["брак", "пожениться"])
async def h_marry(ctx: Ctx):
    ids, _ = await ctx.targets()
    if not ids:
        return await ctx.err("Ответьте на сообщение или укажите @ника: !брак @ник")
    t = ids[0]
    if t == ctx.uid or t == ctx.core.me_id:
        return await ctx.err("Выберите другого человека.")
    if _spouse(ctx.core, ctx.chat_id, ctx.uid)[0]:
        return await ctx.err("Вы уже в браке. Сначала: развод")
    if _spouse(ctx.core, ctx.chat_id, t)[0]:
        return await ctx.err("Этот участник уже состоит в браке.")
    await ctx.reply(f"💍 {ctx.core.m(t)}, {ctx.core.m(ctx.uid)} предлагает вам брак!",
                    markup=_kb([("Согласиться 💞", f"mr:y:{ctx.uid}:{t}"), ("Отказать 💔", f"mr:n:{ctx.uid}:{t}")]))


@router.callback_query(F.data.startswith("mr:"))
async def on_marry(cq: CallbackQuery, core: Core):
    _, ans, a, b = cq.data.split(":")
    a, b = int(a), int(b)
    msg = cq.message
    if not msg:
        return await cq.answer()
    if cq.from_user.id != b:
        return await cq.answer("Это предложение адресовано не вам.", show_alert=True)
    chat = msg.chat.id
    if ans == "y":
        if _spouse(core, chat, a)[0] or _spouse(core, chat, b)[0]:
            await _edit(msg, "💔 Один из участников уже в браке.")
        else:
            core.db.execute("INSERT OR IGNORE INTO marriages(chat_id,a,b,at) VALUES(?,?,?,?)", (chat, *_pair(a, b), now()))
            await _edit(msg, f"💒 {core.m(a)} и {core.m(b)} теперь в браке! Совет да любовь!")
    else:
        await _edit(msg, f"💔 {core.m(b)} отказал(а) {core.m(a)}.")
    await cq.answer()


async def _edit(msg, text: str):
    try:
        await msg.edit_text(text)
    except Exception:
        pass


@cmd("развод", "Развестись", "Браки", 0, ["развод", "развестись"])
async def h_divorce(ctx: Ctx):
    sp, _ = _spouse(ctx.core, ctx.chat_id, ctx.uid)
    if not sp:
        return await ctx.err("Вы не в браке.")
    ctx.core.db.execute("DELETE FROM marriages WHERE chat_id=? AND a=? AND b=?", (ctx.chat_id, *_pair(ctx.uid, sp)))
    await ctx.reply(f"💔 {ctx.core.m(ctx.uid)} и {ctx.core.m(sp)} больше не в браке.")


@cmd("мой брак", "Мой брак", "Браки", 0, ["мой брак", "моя пара"])
async def h_my_marriage(ctx: Ctx):
    sp, at = _spouse(ctx.core, ctx.chat_id, ctx.uid)
    if not sp:
        return await ctx.reply("Вы не в браке. Предложить: !брак @ник")
    days = max((now() - at) // 86400, 0)
    await ctx.reply(f"💞 Ваш брак: {ctx.core.m(ctx.uid)} + {ctx.core.m(sp)}, уже {days} {plural(days, ('день', 'дня', 'дней'))}.")


@cmd("браки", "Список браков чата", "Браки", 0, ["браки"])
async def h_marriages(ctx: Ctx):
    rows = ctx.core.db.query("SELECT a,b FROM marriages WHERE chat_id=? ORDER BY at LIMIT 30", (ctx.chat_id,))
    if not rows:
        return await ctx.reply("В чате пока нет браков.")
    await ctx.reply("💒 <b>Браки чата</b>\n" + "\n".join(
        f"{ctx.core.m(r['a'])} + {ctx.core.m(r['b'])}" for r in rows))


# ============================================================ дуэли

@cmd("дуэль", "Вызвать на дуэль", "Дуэли", 0, ["дуэль"])
async def h_duel(ctx: Ctx):
    ids, _ = await ctx.targets()
    if not ids:
        return await ctx.err("Ответьте на сообщение или укажите @ника: !дуэль @ник")
    t = ids[0]
    if t == ctx.uid or t == ctx.core.me_id:
        return await ctx.err("Выберите другого соперника.")
    await ctx.reply(f"⚔️ {ctx.core.m(t)}, {ctx.core.m(ctx.uid)} вызывает вас на дуэль!",
                    markup=_kb([("Принять ⚔️", f"du:y:{ctx.uid}:{t}"), ("Отказаться 🏳", f"du:n:{ctx.uid}:{t}")]))


@router.callback_query(F.data.startswith("du:"))
async def on_duel(cq: CallbackQuery, core: Core):
    _, ans, a, b = cq.data.split(":")
    a, b = int(a), int(b)
    msg = cq.message
    if not msg:
        return await cq.answer()
    if cq.from_user.id != b:
        return await cq.answer("Вызов адресован не вам.", show_alert=True)
    chat = msg.chat.id
    if ans == "n":
        await _edit(msg, f"🏳 {core.m(b)} отказался от дуэли с {core.m(a)}.")
        return await cq.answer()
    win, lose = random.sample((a, b), 2)
    for uid, col in ((win, "wins"), (lose, "losses")):
        core.db.execute(f"INSERT INTO duels(chat_id,user_id,{col}) VALUES(?,?,1)"
                        f" ON CONFLICT(chat_id,user_id) DO UPDATE SET {col}={col}+1", (chat, uid))
    await _edit(msg, f"⚔️ Дуэль {core.m(a)} vs {core.m(b)}\n🏆 Победил(а) {core.m(win)}!")
    await cq.answer()


@cmd("дуэли топ", "Рейтинг дуэлянтов", "Дуэли", 0, ["дуэли", "дуэль топ", "дуэли топ"])
async def h_duel_top(ctx: Ctx):
    rows = ctx.core.db.query("SELECT * FROM duels WHERE chat_id=? ORDER BY wins DESC, losses ASC LIMIT 10",
                             (ctx.chat_id,))
    if not rows:
        return await ctx.reply("Дуэлей пока не было.")
    await ctx.reply("🏆 <b>Дуэлянты чата</b>\n" + "\n".join(
        f"{i}. {ctx.core.m(r['user_id'])} — {r['wins']} поб. / {r['losses']} пор." for i, r in enumerate(rows, 1)))


# ============================================================ розыгрыши

def _gw_markup(gid: int, n: int):
    return _kb([(f"🎁 Участвовать ({n})", f"gw:{gid}")])


@cmd("розыгрыш", "Начать розыгрыш", "Розыгрыши", 1, ["розыгрыш"], log=True)
async def h_giveaway(ctx: Ctx):
    toks = list(ctx.tokens)
    winners = 1
    if toks and toks[0].isdigit():
        winners, toks = min(max(int(toks[0]), 1), 20), toks[1:]
    prize = " ".join(toks)[:200]
    if not prize:
        return await ctx.err("Формат: !розыгрыш [число победителей] приз")
    msg = await ctx.bot.send_message(ctx.chat_id, f"🎉 <b>Розыгрыш!</b>\nПриз: {esc(prize)}\n"
                                     f"Победителей: {winners}. Жмите кнопку, чтобы участвовать.")
    gid = ctx.core.db.execute("INSERT INTO giveaways(chat_id,message_id,prize,by_id,winners,created_at) VALUES(?,?,?,?,?,?)",
                              (ctx.chat_id, getattr(msg, "message_id", 0), prize, ctx.uid, winners, now()))
    try:
        await ctx.bot.edit_message_reply_markup(chat_id=ctx.chat_id, message_id=getattr(msg, "message_id", 0),
                                                reply_markup=_gw_markup(gid, 0))
    except Exception:
        pass
    ctx.core.audit(ctx.chat_id, ctx.uid, "розыгрыш", prize, "chat")


@router.callback_query(F.data.startswith("gw:"))
async def on_giveaway(cq: CallbackQuery, core: Core):
    gid = int(cq.data.split(":")[1])
    msg = cq.message
    g = core.db.one("SELECT * FROM giveaways WHERE id=?", (gid,))
    if not msg or not g or g["closed"]:
        return await cq.answer("Розыгрыш завершён.", show_alert=True)
    core.reg_user(cq.from_user)
    core.db.execute("INSERT OR IGNORE INTO giveaway_users(gid,user_id) VALUES(?,?)", (gid, cq.from_user.id))
    n = core.db.scalar("SELECT COUNT(*) FROM giveaway_users WHERE gid=?", (gid,), 0)
    try:
        await msg.edit_reply_markup(reply_markup=_gw_markup(gid, n))
    except Exception:
        pass
    await cq.answer("Вы участвуете!")


@cmd("итоги розыгрыша", "Подвести итоги розыгрыша", "Розыгрыши", 1, ["итоги", "итоги розыгрыша"], log=True)
async def h_giveaway_end(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        g = ctx.core.db.one("SELECT * FROM giveaways WHERE id=? AND chat_id=? AND closed=0",
                            (int(ctx.tokens[0]), ctx.chat_id))
    else:
        g = ctx.core.db.one("SELECT * FROM giveaways WHERE chat_id=? AND closed=0 ORDER BY id DESC LIMIT 1",
                            (ctx.chat_id,))
    if not g:
        return await ctx.err("Активных розыгрышей нет.")
    ids = [r["user_id"] for r in ctx.core.db.query("SELECT user_id FROM giveaway_users WHERE gid=?", (g["id"],))]
    ctx.core.db.execute("UPDATE giveaways SET closed=1 WHERE id=?", (g["id"],))
    if not ids:
        return await ctx.say(f"🎉 Розыгрыш «{esc(g['prize'])}» завершён: участников не было.")
    won = random.sample(ids, min(g["winners"], len(ids)))
    await ctx.say(f"🎉 Итоги розыгрыша «{esc(g['prize'])}» ({len(ids)} {plural(len(ids), ('участник', 'участника', 'участников'))}):\n"
                  + "\n".join(f"🏆 {ctx.core.m(u)}" for u in won))
    try:
        await ctx.bot.edit_message_reply_markup(chat_id=ctx.chat_id, message_id=g["message_id"], reply_markup=None)
    except Exception:
        pass


# ============================================================ репорты

@cmd("репорт", "Пожаловаться на сообщение", "Репорты", 0, ["репорт", "report", "жалоба"])
async def h_report(ctx: Ctx):
    r = ctx.real_reply()
    if not r or not r.from_user:
        return await ctx.err("Ответьте командой на сообщение нарушителя: !репорт причина")
    if r.from_user.id == ctx.uid:
        return await ctx.err("На себя жаловаться не нужно.")
    ctx.core.reg_user(r.from_user)
    reason = " ".join(ctx.tokens)[:300]
    i = ctx.core.db.execute("INSERT INTO reports(chat_id,by_id,target_id,message_id,reason,at) VALUES(?,?,?,?,?,?)",
                            (ctx.chat_id, ctx.uid, r.from_user.id, r.message_id, reason, now()))
    staff = [s["user_id"] for s in ctx.core.staff(ctx.chat_id) if s["user_id"] != ctx.core.me_id][:10]
    await ctx.reply(f"🚨 Репорт №{i} принят. Модераторы уведомлены."
                    + ("\n" + " ".join(ctx.core.m(u) for u in staff) if staff else ""))


@cmd("репорты", "Открытые репорты", "Репорты", 1, ["репорты"])
async def h_reports(ctx: Ctx):
    rows = ctx.core.db.query("SELECT * FROM reports WHERE chat_id=? AND closed=0 ORDER BY id DESC LIMIT 15",
                             (ctx.chat_id,))
    if not rows:
        return await ctx.reply("Открытых репортов нет.")
    out = []
    for r in rows:
        link = _msg_link(ctx.chat_id, r["message_id"])
        out.append(f"№{r['id']} {ctx.core.m(r['by_id'])} → {ctx.core.m(r['target_id'])}"
                   + (f": {esc(r['reason'])}" if r["reason"] else "")
                   + (f' (<a href="{link}">сообщение</a>)' if link else ""))
    await ctx.reply("🚨 <b>Открытые репорты</b>\n" + "\n".join(out) + "\nЗакрыть: репорт закрыть {номер}")


@cmd("репорт закрыть", "Закрыть репорт", "Репорты", 1, ["репорт закрыть", "закрыть репорт"], log=True)
async def h_report_close(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        return await ctx.err("Формат: репорт закрыть {номер}")
    row = ctx.core.db.one("SELECT 1 FROM reports WHERE id=? AND chat_id=? AND closed=0", (int(ctx.tokens[0]), ctx.chat_id))
    if not row:
        return await ctx.err("Открытого репорта с таким номером нет.")
    ctx.core.db.execute("UPDATE reports SET closed=1, closed_by=? WHERE id=?", (ctx.uid, int(ctx.tokens[0])))
    await ctx.reply(f"✅ Репорт №{ctx.tokens[0]} закрыт.")


# ============================================================ награды

@cmd("наградить", "Выдать награду", "Награды", 2, ["наградить", "+награда"], log=True)
async def h_award(ctx: Ctx):
    ids, rest = await ctx.targets()
    text = " ".join(rest)[:100]
    if not ids or not text:
        return await ctx.err("Формат: !наградить @ник текст награды")
    n = ctx.core.db.scalar("SELECT COUNT(*) FROM awards WHERE chat_id=? AND user_id=?", (ctx.chat_id, ids[0]), 0)
    if n >= 20:
        return await ctx.err("У участника уже 20 наград.")
    ctx.core.db.execute("INSERT INTO awards(chat_id,user_id,text,by_id,at) VALUES(?,?,?,?,?)",
                        (ctx.chat_id, ids[0], text, ctx.uid, now()))
    await ctx.reply(f"🏅 {ctx.core.m(ids[0])} награждён(а): {esc(text)}")


@cmd("награды", "Награды участника", "Награды", 0, ["награды", "мои награды"])
async def h_awards(ctx: Ctx):
    ids, _ = await ctx.targets()
    uid = ids[0] if ids else ctx.uid
    rows = ctx.core.db.query("SELECT id,text FROM awards WHERE chat_id=? AND user_id=? ORDER BY id", (ctx.chat_id, uid))
    if not rows:
        return await ctx.reply("У участника пока нет наград.")
    await ctx.reply(f"🏅 <b>Награды {ctx.core.m(uid)}</b>\n" + "\n".join(f"{r['id']}. {esc(r['text'])}" for r in rows))


@cmd("снять награду", "Снять награду", "Награды", 2, ["-награда", "снять награду"], log=True)
async def h_award_del(ctx: Ctx):
    nums = [t for t in ctx.tokens if t.isdigit() and len(t) < 8]
    if not nums:
        return await ctx.err("Формат: -награда {номер} (номера — в команде «награды»)")
    row = ctx.core.db.one("SELECT 1 FROM awards WHERE id=? AND chat_id=?", (int(nums[-1]), ctx.chat_id))
    if not row:
        return await ctx.err("Такой награды нет.")
    ctx.core.db.execute("DELETE FROM awards WHERE id=?", (int(nums[-1]),))
    await ctx.reply("✅ Награда снята.")
