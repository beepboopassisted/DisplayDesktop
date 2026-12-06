"""Windows closed and opened again while DisplayDesktop runs go back to the display and position the
closed one had (DesktopManager._reopen).

Every open window of an app (program and window class, layout.WindowLayout.app_key_of) has an
instance number: the lowest one free when it first appeared (#1, #2, #3...), kept while it is open.
A closed window frees its number, and its last known place (places.json's record) is remembered for
that number in the display setup it was recorded in. A new window of the app takes the lowest free
number; if a closed window of that number is remembered for the display setup attached now, the new
window goes to its display and position. Two browser windows on display 1 (#1, #2), a third dragged
to display 2 (#3): #2 closed and a new one opened → it takes #2 → display 1, #2's position.
"""
from __future__ import annotations

KEYS_MAX = 256   # (setup, app) pairs with remembered closed windows (the least recently closed dropped)
SLOTS_MAX = 64   # remembered closed windows per app and setup (the highest numbers dropped)


class Instances:
    __slots__ = ("open", "_used", "_closed")

    def __init__(self):
        self.open: dict[int, tuple[tuple, int]] = {}      # window -> (app key, its instance number)
        self._used: dict[tuple, set[int]] = {}             # app key -> numbers of its open windows
        self._closed: dict[tuple, dict[int, object]] = {}  # (setup, app key) -> number -> last place (Entry)

    def number(self, h: int, key: tuple) -> int:
        """The window's instance number: the lowest one no open window of its app has."""
        used = self._used.setdefault(key, set())
        n = 1
        while n in used:
            n += 1
        used.add(n)
        self.open[h] = (key, n)
        return n

    def closed(self, h: int, entry) -> None:
        """The window closed: its number is free, and `entry` (its last known place; None: none)
        is remembered for that number in the entry's setup."""
        got = self.open.pop(h, None)
        if got is None:
            return
        key, n = got
        used = self._used.get(key)
        if used is not None:
            used.discard(n)
            if not used:
                del self._used[key]
        if entry is None or not entry.Setup:
            return
        k = (entry.Setup, key)
        slots = self._closed.pop(k, None) or {}  # (put back last: the most recently closed)
        slots[n] = entry
        if len(slots) > SLOTS_MAX:
            del slots[max(slots)]
        self._closed[k] = slots
        while len(self._closed) > KEYS_MAX:
            del self._closed[next(iter(self._closed))]

    def prune(self, is_window) -> None:
        """Numbers of windows gone without being seen closing (hidden by their app, then closed): free."""
        for h in [h for h in self.open if not is_window(h)]:
            self.closed(h, None)

    def take(self, setup: tuple, h: int):
        """The place remembered for the window's number in `setup` (None: none), forgotten now."""
        key, n = self.open[h]
        slots = self._closed.get((setup, key))
        if not slots:
            return None
        entry = slots.pop(n, None)
        if not slots:
            del self._closed[(setup, key)]
        return entry
