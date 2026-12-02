"""Кэш готовых картинок графиков.

Рисование в matplotlib на слабом сервере занимает заметное время, а одинаковый график смотрят
по нескольку раз (переключая периоды туда-обратно). Храним PNG и file_id, который Telegram
выдал при первой отправке: повторно картинку можно не загружать вовсе.
"""
import hashlib
from collections import OrderedDict
from dataclasses import dataclass

from .history import ChartData


@dataclass
class Entry:
    png: bytes
    file_id: str | None = None


def chart_key(title: str, data: ChartData) -> str:
    """Один ключ для одинаковых точек; время округляем до часа, чтобы кэш жил, пока данные те же."""
    h = hashlib.sha256(title.encode())
    h.update(f"{data.start:%Y%m%d%H}|{data.end:%Y%m%d%H}".encode())
    for s in data.series:
        h.update(s.label.encode())
        for x, y in zip(s.xs, s.ys, strict=True):
            # Время точек тоже до часа: последняя точка графика это «сейчас», и с точностью
            # до секунды ключ менялся бы при каждом запросе, кэш бы не срабатывал
            h.update(f"{x:%Y%m%d%H}:{y!r};".encode())
    return h.hexdigest()


class ChartCache:
    def __init__(self, size: int = 64):
        self.size = size
        self._items: OrderedDict[str, Entry] = OrderedDict()

    def get(self, key: str) -> Entry | None:
        entry = self._items.get(key)
        if entry is not None:
            self._items.move_to_end(key)
        return entry

    def put(self, key: str, png: bytes) -> Entry:
        entry = Entry(png)
        self._items[key] = entry
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)
        return entry

    def __len__(self) -> int:
        return len(self._items)
