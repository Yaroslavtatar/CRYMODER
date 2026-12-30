"""Проверка по базе спамеров CAS (cas.chat). Работает, только если задан CAS_API_KEY и настройка «cas» включена.
Наружу уходит только Telegram ID вошедшего. Любая ошибка сервиса — «не спамер», чтобы не банить вслепую."""
import logging

import aiohttp

log = logging.getLogger(__name__)
URL = "https://api.cas.chat/check"


async def is_banned(api_key: str, user_id: int) -> bool:
    if not api_key:
        return False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as s:
            async with s.get(URL, params={"user_id": str(user_id)},
                             headers={"Authorization": f"Bearer {api_key}"}) as r:
                data = await r.json(content_type=None)
        if data.get("error_code") in (401, 403):
            log.warning("CAS: ключ не принят (%s)", data.get("error_code"))
        result = data.get("result")
        return bool(data.get("ok") is True and isinstance(result, dict)
                    and (result.get("offenses") or result.get("banned") is True))
    except Exception as exc:
        log.warning("CAS недоступен: %s", type(exc).__name__)
        return False


async def check(core, user_id: int) -> bool:
    return await is_banned(getattr(core.config, "cas_api_key", "") if core.config else "", user_id)
