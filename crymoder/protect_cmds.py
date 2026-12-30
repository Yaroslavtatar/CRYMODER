"""Текстовое управление защитой. Импортируется последним, чтобы не сдвигать номера старых команд («дк 12 2»)."""
from .commands import Ctx
from .handlers import antiraid
from .registry import cmd

_SECTION = "Автомодерация"


async def _set(ctx: Ctx, key: str, value, done: str):
    r = ctx.core.set_setting(ctx.chat_id, key, value, ctx.uid, "chat")
    await ctx.reply(f"✅ {done}" if r.ok else f"❌ {r.text}")


@cmd("антирейд вкл", "Включить / выключить антирейд", _SECTION, 2, ["+антирейд", "-антирейд"], log=True)
async def h_raid_toggle(ctx: Ctx):
    on = ctx.phrase.startswith("+")
    if not on:
        antiraid.stop(ctx.core, ctx.chat_id)
    await _set(ctx, "antiraid", int(on), f"Антирейд {'включён' if on else 'выключен'}.")


@cmd("антирейд", "Состояние антирейда", _SECTION, 2, ["антирейд"])
async def h_raid(ctx: Ctx):
    if ctx.tokens and not ctx.prefixed:
        return                                   # обычный разговор про антирейд
    g = lambda k: ctx.core.get(ctx.chat_id, k)
    state = "идёт рейд" if antiraid.active(ctx.core, ctx.chat_id) else ("включён" if g("antiraid") else "выключен")
    await ctx.reply(f"🛑 Антирейд: {state}.\nПорог: {g('antiraid_joins')} входов в минуту, снимается после "
                    f"{g('antiraid_calm')} мин. тишины.\nКоманды: +антирейд, -антирейд, антирейд стоп, "
                    "антирейд входы 10, антирейд покой 5, антирейд режим капча|закрыть")


@cmd("антирейд стоп", "Снять режим рейда", _SECTION, 2, ["антирейд стоп"], log=True)
async def h_raid_stop(ctx: Ctx):
    antiraid.stop(ctx.core, ctx.chat_id)
    await ctx.reply("✅ Режим рейда снят.")


@cmd("антирейд настройка", "Настроить антирейд", _SECTION, 2,
     ["антирейд входы", "антирейд покой", "антирейд режим"], log=True)
async def h_raid_cfg(ctx: Ctx):
    arg = ctx.tokens[0].lower() if ctx.tokens else ""
    if ctx.phrase == "антирейд режим":
        value = {"капча": "captcha", "закрыть": "close"}.get(arg)
        if not value:
            return await ctx.err("Формат: антирейд режим капча|закрыть")
        return await _set(ctx, "antiraid_action", value, f"При рейде: {arg}.")
    if not arg.isdigit():
        return await ctx.err(f"Формат: {ctx.phrase} {{число}}")
    key = "antiraid_joins" if ctx.phrase.endswith("входы") else "antiraid_calm"
    await _set(ctx, key, arg, "Сохранено.")


@cmd("капча вкл", "Включить / выключить капчу", _SECTION, 2, ["+капча", "-капча"], log=True)
async def h_captcha_toggle(ctx: Ctx):
    on = ctx.phrase.startswith("+")
    await _set(ctx, "captcha", int(on), f"Капча {'включена' if on else 'выключена'}.")


_KINDS = {"капча кнопка": "button", "капча пример": "math", "капча эмодзи": "emoji"}


@cmd("капча вид", "Вид капчи", _SECTION, 2, list(_KINDS), log=True)
async def h_captcha_kind(ctx: Ctx):
    await _set(ctx, "captcha_type", _KINDS[ctx.phrase], f"Вид капчи: {ctx.phrase.split()[1]}.")


@cmd("пересылки", "Пересылки из чужих каналов", _SECTION, 2, ["+пересылки", "-пересылки"], log=True)
async def h_forwards(ctx: Ctx):
    allowed = ctx.phrase.startswith("+")          # как у «-ссылки»: минус — запретить
    await _set(ctx, "antiforward", int(not allowed),
               f"Пересылки из чужих каналов {'разрешены' if allowed else 'запрещены'}.")
