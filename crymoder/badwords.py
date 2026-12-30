"""Фильтр запрещённых слов: общая база сервера + слова конкретного чата.

Слово в списке: «спам» — только целое слово, «спам*» — любое слово, начинающееся с «спам».
Общая база (BASE + слова, добавленные владельцем сервера) работает с нормализацией: регистр, «ё», растянутые
буквы («хууууй»), латинские двойники в русских словах («пиздeц»). Чистые латинские слова не трогаем,
чтобы не ловить английский язык."""
import re

# Основы нецензурной лексики. «*» на конце — по началу слова.
BASE: tuple[str, ...] = (
    "хуй*", "хуе*", "хуя*", "хуев*", "нахуй*", "похуй*", "охуе*", "охуи*", "нихуя*", "нихуй*", "захуя*", "схуя*",
    "пизд*", "пезд*",
    "бля", "бляд*", "блят*", "выблядк*",
    "ебан*", "ебат*", "ебал*", "ебну*", "ебуч*", "ебл*", "ебаш*", "заеб*", "наеб*", "уеб*", "выеб*", "доеб*",
    "разъеб*", "съеб*", "отъеб*", "объеб*", "долбоеб*", "долбаеб*",
    "мудак*", "мудил*", "мудозвон*",
    "пидор*", "пидар*", "пидр*",
    "гандон*", "гондон*", "залуп*", "дроч*",
    "шлюх*", "сука", "суки", "сучар*", "сукин*", "ублюд*", "мразь", "мрази", "чмо",
)

_LAT_TO_CYR = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у", "k": "к",
                             "m": "м", "t": "т", "h": "н", "0": "о"})
_ZERO_WIDTH = re.compile("[​‌‍⁠­﻿]")
_REPEAT = re.compile(r"(.)\1{2,}")
_TOKEN = re.compile(r"[\w]+", re.UNICODE)
_CYR = re.compile("[а-я]")
_LAT = re.compile("[a-z]")


def _prep(text: str) -> str:
    s = _ZERO_WIDTH.sub("", text.lower().replace("ё", "е"))
    return s


# три и более одиночных буквы через пробелы или знаки: «х у й», «х.у.й»
# разделитель один и тот же; запятые и переносы строк не считаются, чтобы не ловить списки
_SPACED = re.compile(r"(?<!\w)[^\W\d_]([ \t.\-_*+|/]{1,3})[^\W\d_](?:\1[^\W\d_])+(?!\w)")


def spaced_words(text: str) -> list[str]:
    """Склеенные «разреженные» слова и все их окончания (чтобы «а х у й» тоже ловилось)."""
    out = []
    for m in _SPACED.finditer(_prep(text)):
        word = "".join(c for c in m.group(0) if c.isalpha())
        out.extend(word[i:] for i in range(len(word) - 2))
    return out


def tokens(text: str) -> list[str]:
    """Слова текста в нормальной форме для поиска по общей базе."""
    out = []
    for tok in (*_TOKEN.findall(_prep(text)), *spaced_words(text)):
        if _CYR.search(tok) and (_LAT.search(tok) or "0" in tok):   # подмена букв латиницей / нулём
            tok = tok.translate(_LAT_TO_CYR)
        if _LAT.search(tok) and not _CYR.search(tok):      # чисто латинское слово — не наша зона
            continue
        out.append(_REPEAT.sub(r"\1", tok))
    return out


def _hit(tok: str, entry: str) -> bool:
    return tok.startswith(entry[:-1]) if entry.endswith("*") else tok == entry


def find_global(text: str, extra=(), allow=()) -> str | None:
    """Слово из общей базы (BASE + extra), найденное в тексте; allow — исключения (точные слова)."""
    toks = [t for t in tokens(text) if t not in allow]
    if not toks:
        return None
    for entry in (*BASE, *extra):
        for t in toks:
            if _hit(t, entry):
                return entry
    return None


def find_bad_word(text: str, words: list[str]) -> str | None:
    """Слова чата: целое слово, а при «*» на конце — по началу слова."""
    low = _prep(text)
    glued = spaced_words(text)
    for w in words:
        if any(_hit(t, w) for t in glued):
            return w
        if w.endswith("*"):
            stem = w[:-1]
            if stem and re.search(rf"(?<!\w){re.escape(stem)}\w*", low):
                return w
        elif re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low):
            return w
    return None
