"""Деление длинного текста на сообщения Telegram (не больше 4096 символов)."""
import re

LIMIT = 4096
# Новый блок сводки начинается с заголовка: «<b>Курсы: …», «<b>Где выгоднее», «<b>Банковские металлы…»
_BLOCK = re.compile(r"\n\n(?=<b>)")


def split_message(text: str, limit: int = LIMIT) -> list[str]:
    """Режет текст по границам блоков; блок длиннее лимита режет по строкам.

    Длина считается в символах Python, а Telegram считает её после разбора HTML, поэтому
    с тегами запас всегда есть. Теги внутри строки не разрываются: режем только по переводам строк.
    """
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    for block in _BLOCK.split(text):
        pieces += [block] if len(block) <= limit else _by_lines(block, limit)
    messages: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if len(candidate) <= limit:
            current = candidate
        else:
            messages.append(current)
            current = piece
    if current:
        messages.append(current)
    return messages


def _by_lines(block: str, limit: int) -> list[str]:
    parts: list[str] = []
    current = ""
    for line in block.split("\n"):
        line = line[:limit]  # строка сама по себе длиннее лимита: такого в боте нет, но не падаем
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            parts.append(current)
            current = line
    if current:
        parts.append(current)
    return parts
