"""Модули «Развлечения» и «РП-команды», управление модулями и общая база слов.
Подключается из commands.py (после основных команд), поэтому может использовать Ctx."""
import random
import re

from aiogram.types import ReplyParameters

from . import badwords, modules, registry
from .commands import Ctx
from .core import DISABLED
from .registry import cmd, find_command
from .utils import esc, norm, now, today_str


def plural(n: int, forms: tuple[str, str, str]) -> str:
    n = abs(n)
    if 11 <= n % 100 <= 14:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def pick_members(core, chat_id: int, n: int = 1, exclude=()) -> list[int]:
    """Случайные участники чата (не боты, не вышедшие)."""
    rows = core.db.query("SELECT m.user_id FROM members m LEFT JOIN users u ON u.user_id=m.user_id"
                         " WHERE m.chat_id=? AND m.left=0 AND COALESCE(u.is_bot,0)=0", (chat_id,))
    ids = [r["user_id"] for r in rows if r["user_id"] not in exclude]
    return random.sample(ids, min(n, len(ids)))


# ============================================================ развлечения

_WHO_INTROS = ("Без сомнений", "Звёзды говорят", "Однозначно", "Думаю, это", "Сомнений нет", "Кажется, это")


@cmd("кто", "Кто из участников…", "Развлечения", 0, ["кто"])
async def h_who(ctx: Ctx):
    q = ctx.text_arg().rstrip("?!. ").strip()
    if not q:
        return await ctx.err("Формат: !кто самый умный")
    ids = pick_members(ctx.core, ctx.chat_id) or [ctx.uid]
    await ctx.reply(f"🔮 {random.choice(_WHO_INTROS)}: <b>{esc(q)}</b> — {ctx.core.m(ids[0])}")


@cmd("шанс", "Вероятность события", "Развлечения", 0, ["шанс", "вероятность"])
async def h_chance(ctx: Ctx):
    q = ctx.text_arg().rstrip("?!. ").strip()
    if not q:
        return await ctx.err("Формат: !шанс что завтра будет дождь")
    await ctx.reply(f"🎲 Вероятность того, что {esc(q)}: <b>{random.randint(0, 100)}%</b>")


@cmd("инфа", "Достоверность информации", "Развлечения", 0, ["инфа"])
async def h_info(ctx: Ctx):
    q = ctx.text_arg().rstrip("?!. ").strip()
    if not q:
        return await ctx.err("Формат: !инфа завтра выходной")
    n = random.choice((random.randint(0, 100), random.randint(0, 100), 100))
    await ctx.reply(f"📈 Инфа {'сотка' if n == 100 else str(n) + '%'}: {esc(q)}")


_BALL = ("Бесспорно", "Предрешено", "Никаких сомнений", "Определённо да", "Можешь быть уверен",
         "Мне кажется — да", "Вероятнее всего", "Хорошие перспективы", "Знаки говорят — да", "Да",
         "Пока не ясно, попробуй снова", "Спроси позже", "Лучше не рассказывать", "Сейчас нельзя предсказать",
         "Сконцентрируйся и спроси опять", "Даже не думай", "Мой ответ — нет", "По моим данным — нет",
         "Перспективы не очень", "Весьма сомнительно")


@cmd("шар", "Магический шар", "Развлечения", 0, ["шар", "8ball"])
async def h_ball(ctx: Ctx):
    if not ctx.tokens:
        return await ctx.err("Задайте вопрос: !шар я стану миллионером?")
    await ctx.reply(f"🔮 {random.choice(_BALL)}")


@cmd("выбери", "Случайный выбор", "Развлечения", 0, ["выбери", "выбор"])
async def h_choose(ctx: Ctx):
    parts = [p.strip(" ,?!.") for p in re.split(r"\s+или\s+|\s*,\s*|\s*\|\s*", ctx.text_arg()) if p.strip(" ,?!.")]
    if len(parts) < 2:
        return await ctx.err("Формат: !выбери чай или кофе")
    await ctx.reply(f"🤔 Я выбираю: <b>{esc(random.choice(parts))}</b>")


@cmd("монетка", "Подбросить монетку", "Развлечения", 0, ["монетка", "монета", "орёл или решка", "орел или решка"])
async def h_coin(ctx: Ctx):
    await ctx.reply("🪙 " + random.choice(("Орёл", "Решка")))


@cmd("ролл", "Случайное число", "Развлечения", 0, ["ролл", "roll"])
async def h_roll(ctx: Ctx):
    top = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 100
    top = min(max(top, 2), 10**9)
    await ctx.reply(f"🎲 Выпало: <b>{random.randint(1, top)}</b> (1–{top})")


_WHEN = ("сегодня", "завтра", "послезавтра", "на этой неделе", "на следующей неделе", "в следующем месяце",
         "в следующем году", "никогда")


@cmd("когда", "Когда произойдёт событие", "Развлечения", 0, ["когда"])
async def h_when(ctx: Ctx):
    q = ctx.text_arg().rstrip("?!. ").strip()
    if not q:
        return await ctx.err("Формат: !когда я разбогатею")
    if random.random() < 0.5:
        n = random.randint(2, 60)
        ans = f"через {n} {plural(n, ('день', 'дня', 'дней'))}"
    else:
        ans = random.choice(_WHEN)
    await ctx.reply(f"🗓 {esc(q[:1].upper() + q[1:])}: <b>{ans}</b>")


@cmd("оцени", "Оценка от бота", "Развлечения", 0, ["оцени", "оценка"])
async def h_rate(ctx: Ctx):
    q = ctx.text_arg()
    if not q:
        return await ctx.err("Формат: !оцени мой план")
    await ctx.reply(f"⭐ Оцениваю на <b>{random.randint(0, 10)}/10</b>: {esc(q[:100])}")


@cmd("рулетка", "Русская рулетка", "Развлечения", 0, ["рулетка"])
async def h_roulette(ctx: Ctx):
    await ctx.reply("💥 Бах! Не повезло." if random.randint(1, 6) == 1 else "🔫 Щёлк. Повезло.")


@cmd("пара дня", "Пара дня", "Развлечения", 0, ["пара дня", "пара"])
async def h_pair(ctx: Ctx):
    day = today_str()
    row = ctx.core.db.one("SELECT a,b FROM pair_day WHERE chat_id=? AND day=?", (ctx.chat_id, day))
    if not row:
        ids = pick_members(ctx.core, ctx.chat_id, 2)
        if len(ids) < 2:
            return await ctx.err("Мало участников: бот ещё не видел в чате двух человек.")
        ctx.core.db.execute("INSERT OR IGNORE INTO pair_day(chat_id,day,a,b) VALUES(?,?,?,?)",
                            (ctx.chat_id, day, ids[0], ids[1]))
        row = {"a": ids[0], "b": ids[1]}
    await ctx.reply(f"💞 Пара дня: {ctx.core.m(row['a'])} + {ctx.core.m(row['b'])}")


def _dice(code, title, emoji, phrases):
    @cmd(code, title, "Развлечения", 0, phrases)
    async def _h(ctx: Ctx):
        kw = {}
        if getattr(ctx.msg, "is_topic_message", False) and getattr(ctx.msg, "message_thread_id", None):
            kw["message_thread_id"] = ctx.msg.message_thread_id
        await ctx.bot.send_dice(ctx.chat_id, emoji=emoji, reply_parameters=ReplyParameters(
            message_id=ctx.msg.message_id, allow_sending_without_reply=True), **kw)


_dice("кубик", "Бросить кубик", "🎲", ["кубик", "кости"])
_dice("дартс", "Дартс", "🎯", ["дартс"])
_dice("баскетбол", "Баскетбол", "🏀", ["баскет", "баскетбол"])
_dice("футбол", "Футбол", "⚽", ["футбол"])
_dice("боулинг", "Боулинг", "🎳", ["боулинг"])
_dice("слоты", "Игровой автомат", "🎰", ["слоты", "казино"])


# ============================================================ РП-команды

# (код, [фразы], шаблон). {я} — автор, {ты} — цель, {м|ж} — форма по полу автора.
RP_BUILTIN = [
    ("обнять", ["обнять", "обнимашки"], "🤗 {я} {обнял|обняла} {ты}"),
    ("поцеловать", ["поцеловать", "чмок"], "😘 {я} {поцеловал|поцеловала} {ты}"),
    ("погладить", ["погладить"], "🫳 {я} {погладил|погладила} {ты} по голове"),
    ("ударить", ["ударить", "стукнуть"], "👊 {я} {ударил|ударила} {ты}"),
    ("пнуть", ["пнуть"], "🦶 {я} {пнул|пнула} {ты}"),
    ("толкнуть", ["толкнуть"], "{я} {толкнул|толкнула} {ты}"),
    ("шлёпнуть", ["шлепнуть"], "👋 {я} {шлёпнул|шлёпнула} {ты}"),
    ("дать леща", ["дать леща"], "🖐 {я} {дал|дала} леща {ты}"),
    ("укусить", ["укусить", "кусь"], "😬 {я} {укусил|укусила} {ты}"),
    ("лизнуть", ["лизнуть"], "👅 {я} {лизнул|лизнула} {ты}"),
    ("ущипнуть", ["ущипнуть"], "🤏 {я} {ущипнул|ущипнула} {ты}"),
    ("щекотать", ["пощекотать", "щекотать"], "🤭 {я} {защекотал|защекотала} {ты}"),
    ("дать пять", ["дать пять"], "🙏 {я} {дал|дала} пять {ты}"),
    ("пожать руку", ["пожать руку"], "🤝 {я} {пожал|пожала} руку {ты}"),
    ("похвалить", ["похвалить"], "👏 {я} {похвалил|похвалила} {ты}"),
    ("пожалеть", ["пожалеть"], "🥺 {я} {пожалел|пожалела} {ты}"),
    ("успокоить", ["успокоить"], "😌 {я} {успокоил|успокоила} {ты}"),
    ("поздравить", ["поздравить"], "🎉 {я} {поздравил|поздравила} {ты}"),
    ("подмигнуть", ["подмигнуть"], "😉 {я} {подмигнул|подмигнула} {ты}"),
    ("помахать", ["помахать"], "👋 {я} {помахал|помахала} {ты}"),
    ("накормить", ["накормить"], "🍲 {я} {накормил|накормила} {ты}"),
    ("напоить", ["напоить"], "🥤 {я} {напоил|напоила} {ты}"),
    ("угостить", ["угостить"], "🍰 {я} {угостил|угостила} {ты}"),
    ("согреть", ["согреть"], "🧣 {я} {согрел|согрела} {ты}"),
    ("подарить", ["подарить"], "🎁 {я} {подарил|подарила} подарок {ты}"),
    ("уложить спать", ["уложить спать"], "😴 {я} {уложил|уложила} {ты} спать"),
]

CUSTOM_RP_LIMIT = 50
_TRIGGER_RE = re.compile(r"^[а-яa-z0-9\-]{2,20}$")


def render_rp(template: str, actor_html: str, target_html: str = "", gender: str = "м") -> str:
    def g(m):
        a, b = m.group(1).split("|", 1)
        return b if gender == "ж" else a
    out = re.sub(r"\{([^{}|]+\|[^{}|]+)\}", g, esc(template))
    return out.replace("{я}", actor_html).replace("{ты}", target_html)


def _gender(core, chat_id: int, uid: int) -> str:
    r = core.db.one("SELECT gender FROM profiles WHERE chat_id=? AND user_id=?", (chat_id, uid))
    return "ж" if r and r["gender"] == "ж" else "м"


async def _do_rp(core, bot, ctx: Ctx, template: str, tokens) -> None:
    need_target = "{ты}" in template
    target = None
    if need_target:
        ids, _ = await ctx.targets(tokens)
        target = ids[0] if ids else None
        if target is None:
            if ctx.prefixed:
                await ctx.err("Укажите цель: ответом на сообщение или @ником.")
            return
        if target == ctx.uid:
            return await ctx.reply("🙃 Выберите другого участника.")
    text = render_rp(template, core.m(ctx.uid), core.m(target) if target else "", _gender(core, ctx.chat_id, ctx.uid))
    await ctx.reply(text)


def _rp_handler(template: str):
    async def _h(ctx: Ctx):
        await _do_rp(ctx.core, ctx.bot, ctx, template, ctx.tokens)
    return _h


for _code, _phrases, _tpl in RP_BUILTIN:
    cmd(f"рп {_code}", f"РП: {_code}", "РП", 0, _phrases)(_rp_handler(_tpl))


async def custom_rp(core, bot, msg, lines, first: str, prefixed: bool) -> bool:
    """Свои РП-команды чата. Вызывается, если фраза не найдена в реестре. True — это была РП-команда."""
    if msg.chat.type not in ("group", "supergroup"):
        return False
    toks = first.split()
    if not toks or len(toks[0]) > 20:
        return False
    row = core.db.one("SELECT template FROM rp_cmds WHERE chat_id=? AND trigger=?", (msg.chat.id, norm(toks[0])))
    if not row or not core.module_on(msg.chat.id, "rp"):
        return False
    if not prefixed and (len(toks) > 2 or (len(toks) == 2 and not toks[1].startswith("@"))):
        return False
    ctx = Ctx(core, bot, msg, toks[1:], lines, prefixed, 0, norm(toks[0]))
    await _do_rp(core, bot, ctx, row["template"], ctx.tokens)
    return True


def save_rp(core, chat_id: int, uid: int, trigger: str, body: str, source: str = "chat"):
    """Создаёт или обновляет свою РП-команду. Возвращает Result (общая логика для чата и веб-панели)."""
    from .core import ERR, OK
    trig = norm(trigger)
    body = (body or "").strip()
    if not _TRIGGER_RE.match(trig):
        return ERR("Команда: одно слово, 2–20 символов (буквы, цифры, дефис).")
    if find_command(trig)[0]:
        return ERR("Это слово уже занято командой бота.")
    if not body:
        return ERR("Добавьте текст, например: {я} {укусил|укусила} {ты}")
    if len(body) > 300:
        return ERR("Текст — до 300 символов.")
    if "{я}" not in body:
        body = "{я} " + body
    n = core.db.scalar("SELECT COUNT(*) FROM rp_cmds WHERE chat_id=?", (chat_id,), 0)
    exists = core.db.one("SELECT 1 FROM rp_cmds WHERE chat_id=? AND trigger=?", (chat_id, trig))
    if n >= CUSTOM_RP_LIMIT and not exists:
        return ERR(f"Лимит своих РП-команд: {CUSTOM_RP_LIMIT}.")
    core.db.execute("INSERT INTO rp_cmds(chat_id,trigger,template,by_id,at) VALUES(?,?,?,?,?)"
                    " ON CONFLICT(chat_id,trigger) DO UPDATE SET template=excluded.template,"
                    " by_id=excluded.by_id, at=excluded.at", (chat_id, trig, body, uid, now()))
    core.audit(chat_id, uid, "+рп", trig, source)
    return OK(f"РП-команда <code>{esc(trig)}</code> {'обновлена' if exists else 'добавлена'}.\n"
              f"Пример: {render_rp(body, 'Вы', 'Собеседник')}")


def remove_rp(core, chat_id: int, uid: int, trigger: str, source: str = "chat"):
    from .core import ERR, OK
    trig = norm(trigger)
    if not core.db.one("SELECT 1 FROM rp_cmds WHERE chat_id=? AND trigger=?", (chat_id, trig)):
        return ERR("Такой своей РП-команды нет.")
    core.db.execute("DELETE FROM rp_cmds WHERE chat_id=? AND trigger=?", (chat_id, trig))
    core.audit(chat_id, uid, "-рп", trig, source)
    return OK(f"РП-команда <code>{esc(trig)}</code> удалена.")


@cmd("рп добавить", "Создать свою РП-команду", "РП", 2, ["+рп"], log=True)
async def h_rp_add(ctx: Ctx):
    if not ctx.tokens:
        return await ctx.err("Формат: +рп кусь {я} {укусил|укусила} {ты}\n"
                             "{я} — автор, {ты} — цель, {м|ж} — форма по полу автора.")
    r = save_rp(ctx.core, ctx.chat_id, ctx.uid, ctx.tokens[0], ctx.text_arg()[len(ctx.tokens[0]):])
    await ctx.reply(("✅ " if r.ok else "❌ ") + r.text)


@cmd("рп удалить", "Удалить свою РП-команду", "РП", 2, ["-рп"], log=True)
async def h_rp_del(ctx: Ctx):
    if not ctx.tokens:
        return await ctx.err("Формат: -рп {команда}")
    r = remove_rp(ctx.core, ctx.chat_id, ctx.uid, ctx.tokens[0])
    await ctx.reply(("✅ " if r.ok else "❌ ") + r.text)


@cmd("рп список", "Список РП-команд", "РП", 0, ["рп", "рп список", "рп команды"])
async def h_rp_list(ctx: Ctx):
    core = ctx.core
    ready = [p[0] for c, p, _ in RP_BUILTIN if core.required_rank(ctx.chat_id, f"рп {c}") < DISABLED]
    own = [r["trigger"] for r in core.db.query("SELECT trigger FROM rp_cmds WHERE chat_id=? ORDER BY trigger",
                                               (ctx.chat_id,))]
    out = ["🎭 <b>РП-команды</b> (ответом на сообщение или с @ником)",
           "Готовые: " + (", ".join(esc(x) for x in ready) or "—"),
           "Свои: " + (", ".join(esc(x) for x in own) or "нет. Создать: +рп кусь {я} {укусил|укусила} {ты}")]
    await ctx.reply("\n".join(out))


# ============================================================ модули

@cmd("модули", "Список модулей и их команд", "Настройка чата", 0, ["модули", "модуль"])
async def h_modules(ctx: Ctx):
    core = ctx.core
    if ctx.tokens:
        m = modules.find(" ".join(ctx.tokens))
        if not m:
            return await ctx.err("Нет такого модуля. Список: модули")
        rows = []
        for c in registry.COMMANDS.values():
            if c.section == m.section and c.phrases and not core.cmd_cfg(ctx.chat_id, c.code)["hidden"]:
                off = core.required_rank(ctx.chat_id, c.code) >= DISABLED
                rows.append(f"{'❌' if off else '✅'} {esc(c.phrases[0])}")
        head = f"{'✅' if core.module_on(ctx.chat_id, m.code) else '❌'} <b>{esc(m.title)}</b> — {esc(m.desc)}"
        return await ctx.reply(head + "\n" + ", ".join(rows))
    lines = [f"{'✅' if core.module_on(ctx.chat_id, m.code) else '❌'} <b>{esc(m.title)}</b> — {esc(m.desc)}"
             for m in modules.MODULES.values()]
    await ctx.reply("🧩 <b>Модули</b>\n" + "\n".join(lines) +
                    "\n\nПодробнее: модули {название}. Включить: +модуль {название}, выключить: -модуль {название}.")


@cmd("модуль вкл выкл", "Включить / выключить модуль", "Настройка чата", 3, ["+модуль", "-модуль"], log=True)
async def h_module_toggle(ctx: Ctx):
    m = modules.find(" ".join(ctx.tokens)) if ctx.tokens else None
    if not m:
        return await ctx.err("Формат: +модуль {название}. Список: модули")
    r = ctx.core.set_module(ctx.chat_id, m.code, ctx.phrase.startswith("+"), ctx.uid, "chat")
    await ctx.reply(("✅ " if r.ok else "❌ ") + r.text)


# ============================================================ общая база слов

def _gw_guard(ctx: Ctx) -> bool:
    return ctx.uid in ctx.core.super_admins


_GW_RE = re.compile(r"^[\w\-]{2,40}\*?$")


@cmd("глслово добавить", "Добавить слово в общую базу", "Автомодерация", 5, ["+глслово"], log=True)
async def h_gw_add(ctx: Ctx):
    if not _gw_guard(ctx):
        return await ctx.err("Общая база слов меняется только администраторами сервера.")
    w = norm(ctx.tokens[0]) if ctx.tokens else ""
    if not _GW_RE.match(w):
        return await ctx.err("Формат: +глслово {слово} или {основа*}")
    ctx.core.add_global_word(w, ctx.uid)
    ctx.core.audit(ctx.chat_id, ctx.uid, "+глслово", w, "chat")
    await ctx.reply(f"✅ Слово <code>{esc(w)}</code> добавлено в общую базу сервера.")


@cmd("глслово удалить", "Убрать слово из общей базы", "Автомодерация", 5, ["-глслово"], log=True)
async def h_gw_del(ctx: Ctx):
    if not _gw_guard(ctx):
        return await ctx.err("Общая база слов меняется только администраторами сервера.")
    w = norm(ctx.tokens[0]) if ctx.tokens else ""
    if not ctx.core.del_global_word(w):
        return await ctx.err("Такого слова нет среди добавленных. Встроенная база не редактируется.")
    ctx.core.audit(ctx.chat_id, ctx.uid, "-глслово", w, "chat")
    await ctx.reply(f"✅ Слово <code>{esc(w)}</code> убрано из общей базы.")


@cmd("глслова", "Общая база слов", "Автомодерация", 2, ["глслова", "общая база"])
async def h_gw_list(ctx: Ctx):
    extra = ctx.core.global_words()
    on = ctx.core.get(ctx.chat_id, "global_badwords")
    await ctx.reply(f"🚫 Общая база слов сервера: {'включена' if on else 'выключена'} в этом чате "
                    f"(переключатель в /settings).\nВстроенных основ: {len(badwords.BASE)}. "
                    f"Добавлено владельцем: " + (", ".join(f"<code>{esc(w)}</code>" for w in extra) or "нет"))
