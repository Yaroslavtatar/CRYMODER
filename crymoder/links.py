"""Белый список ссылок чата: общий для защиты чата и автомодерации."""
from urllib.parse import urlsplit


def _parts(link: str):
    low = link.strip().lower()
    u = urlsplit(low if "://" in low else "//" + low)
    host = (u.hostname or "").removeprefix("www.")
    segments = u.path.replace("%2e", ".").split("/")
    if "\\" in low or "@" in u.netloc or "." in segments or ".." in segments:
        raise ValueError("подозрительная ссылка")
    return host, u.path.rstrip("/"), u.query


def link_allowed(link: str, allowed: list[str]) -> bool:
    """Домен должен совпасть целиком, путь — по границе «/» (example.com не пропускает example.com.evil.ru)."""
    if link.startswith("@"):
        return link.lower() in (a.lower() for a in allowed)
    try:
        host, path, query = _parts(link)
    except ValueError:
        return False
    for a in allowed:
        if a.startswith("@"):
            continue
        try:
            a_host, a_path, a_query = _parts(a)
        except ValueError:
            continue
        if not a_host or host != a_host:
            continue
        if a_query:                             # в списке адрес с параметрами — нужен именно он
            if path == a_path and query == a_query:
                return True
        elif not a_path or path == a_path or path.startswith(a_path + "/"):
            return True
    return False


def allowed_for(core, chat_id: int) -> list[str]:
    return [r["link"] for r in core.db.query("SELECT link FROM allowed_links WHERE chat_id=?", (chat_id,))]
