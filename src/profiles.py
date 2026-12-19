# Profiles (tray menu: the item above Load, showing the profile in use): independent saved desktop layouts in
# layout.json (layout.WindowLayout: "Profiles" [{"Name", "Setups"}] and "Profile", the one in use; the file's
# own "Setups" = the default profile, shown as "Default"). Here: what a new profile's name may be
# (name_problem), when two names are the same (name_key), and the filter for names that read as the default
# profile (reads_as_default). User's rule: never ".default", "default", "Profile: default", "default profile"
# or anything like them, in any letter case, spelling or leetspeak; "New Default", "Default backup" and
# "default.old" are fine. So every disguise counts: letter case, accents, look-alike letters of other scripts
# and symbols (Cyrillic е, small capitals, fullwidth and maths letters, emoji letters), leetspeak (d3f4ult,
# |)3|=@|_|£+, dephault), spacing and punctuation (d e f a u l t, [default], default!!!), doubled letters
# (deefault), one typo (defualt, defaul, defaults), abbreviations (dflt), filler words (Profile: default, the
# default, defaultlayout), repeats (default default, defaultdefault), upside-down and mirrored text; another
# word with letters or digits of its own does not ("New Default", "default.old", "Default 2").
# Loaded only when a file has profiles or a profile is added (unicodedata).
from __future__ import annotations

import re
import unicodedata

NAME_MAX = 32  # characters of a profile's name

# Character kinds a name may not hold at all: control and format characters (zero-width, right-to-left
# overrides: "tluafed" shown as "default"), private use, surrogates, unassigned, line and paragraph breaks
_BANNED = frozenset(("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"))

# What reads as the default profile: the word with one edit allowed, its abbreviations exactly
TARGETS = (("default", 1), ("dflt", 0), ("deflt", 0), ("dfalt", 0))

# Words that only decorate a name ("Profile: default", "the default", "default layout"): skipped, whole or
# glued to the start or end of a word, in any disguise
FILLERS = ("profile", "profiles", "prof", "layout", "layouts", "setup", "setups", "desktop", "desktops", "preset",
           "presets", "setting", "settings", "config", "configuration", "cfg", "conf", "mode", "the", "my", "a",
           "an", "our", "your", "is", "named", "name", "called", "this", "current", "active", "user",
           "displaydesktop", "dd")

# Letter -> the characters that can stand for it once a name is folded (_fold: compatibility forms, lower case,
# no accents): digits and symbols of leetspeak, look-alikes of other scripts
_LOOK = {
    "a": "4@^ªαаɑɐᴀꓮᎪ",
    "b": "68ßбвьъβʙ",
    "c": "(<¢©сϲᴄ",
    "d": "ԁɗɖđðᴅꓓᎠδд∂",
    "e": "3€зеєэεɛəǝᴇꓰᎬ",
    "f": "ƒφфꜰꓝ",
    "g": "69ɢ",
    "h": "#нһʜ",
    "i": "1!|¡ıіɩιɪ",
    "j": "јᴊ",
    "k": "кκᴋ",
    "l": "1|!iıɫłӏιλлʟꓡᏞ£",
    "m": "мᴍ",
    "n": "ипηπᴎɴ",
    "o": "0°øοσоөᴏ",
    "p": "9ρрþᴘ",
    "q": "9ԛ",
    "r": "гя®ʀ",
    "s": "5$§ѕꜱ",
    "t": "7+†τтʈŧᴛꓔᎢ",
    "u": "vwμυцуսᴜꓴ",
    "v": "νᴠ",
    "w": "ωшщԝᴡ",
    "x": "×хχ",
    "y": "уүγ¥ʏ",
    "z": "2ᴢ",
}
_FORMS: dict[str, frozenset] = {}
for _letter in "abcdefghijklmnopqrstuvwxyz":
    _FORMS[_letter] = frozenset(_letter)
for _letter, _chars in _LOOK.items():
    for _c in _chars:
        _FORMS[_c] = _FORMS.get(_c, frozenset()) | {_letter}

# Several characters for one letter (leetspeak); they may hold separators ("|_|")
_MULTI = {
    "|)": "d", "[)": "d", "|]": "d", "cl": "d",
    "|=": "f", "/=": "f", "ph": "f",
    "/\\": "a", "/-\\": "a",
    "|_|": "u", "(_)": "u", "|_": "l",
    "-|-": "t", "']['": "t",
    "()": "o", "[]": "o", "<>": "o",
    "|3": "b", "13": "b", "|2": "r", "|-|": "h", "]-[": "h", "|<": "k",
    "|\\|": "n", "/\\/": "n", "|\\/|": "m", "/\\/\\": "m", "rn": "m",
    "\\/\\/": "w", "vv": "w", "\\/": "v", "><": "x", "`/": "y", "|*": "p", "|o": "p",
}
_MULTI_LENGTHS = tuple(sorted({len(k) for k in _MULTI}))

# Upside-down and mirrored letters: such a name is also read turned back (reversed, each letter mapped)
_FLIPPED = {"ɐ": "a", "q": "b", "ɔ": "c", "p": "d", "ǝ": "e", "ɟ": "f", "ƃ": "g", "ɥ": "h", "ᴉ": "i", "ɾ": "j",
            "ʞ": "k", "ɯ": "m", "u": "n", "d": "p", "b": "q", "ɹ": "r", "ʇ": "t", "n": "u", "ʌ": "v", "ʍ": "w",
            "ʎ": "y"}
_FLIPPED_ONLY = frozenset("ɐɔǝɟƃɥᴉɾʞɯɹʇʌʍʎ")
_MIRRORED = {"ɒ": "a", "d": "b", "ɔ": "c", "b": "d", "ɘ": "e", "ꟻ": "f", "ᴎ": "n", "ɿ": "r", "ƨ": "s", "ƚ": "t",
             "ꓘ": "k", "ↄ": "c"}
_MIRRORED_ONLY = frozenset("ɒɘꟻᴎɿƨƚꓘↄ")

# Emoji letters with no compatibility form: negative circled, negative squared, regional indicators (A to Z)
_LETTER_BLOCKS = (0x1F150, 0x1F170, 0x1F1E6)


def _pattern(word: str) -> str:
    # A filler word as a regular expression: each letter in any of its forms, repeated or not
    out = []
    for letter in word:
        alts = sorted({letter} | {c for c, f in _FORMS.items() if letter in f} |
                      {k for k, v in _MULTI.items() if v == letter}, key=len, reverse=True)
        out.append("(?:" + "|".join(map(re.escape, alts)) + ")+")
    return "".join(out)


_filler = None


def _filler_match():
    # The filler words' pattern (symbols before or after count with the word: "(profile)"), made on first use: a
    # start reading a file's profiles never needs it
    global _filler
    if _filler is None:
        _filler = re.compile(r"\W*(?:" + "|".join(_pattern(w) for w in sorted(FILLERS, key=len, reverse=True)) +
                             r")\W*").fullmatch
    return _filler


def clean(name: str) -> str:
    # A name as it is kept: Unicode NFC, every run of spaces one space, none at either end
    return " ".join(unicodedata.normalize("NFC", name).split())


def name_key(name: str) -> str:
    # Two names are the same profile's when their keys are equal (letter case and compatibility forms aside)
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def has_banned(name: str) -> bool:
    return any(unicodedata.category(c) in _BANNED for c in name)


def usable(name: str) -> bool:
    # A name read from layout.json that can be shown (clean() first): not empty, not too long, no banned
    # characters (the default-name filter is for new names only: a file's profile is never dropped for it)
    return bool(name) and len(name) <= NAME_MAX and not has_banned(name)


def name_problem(name: str, taken=()) -> str:
    # Why `name` can't be a new profile's name (a strings.py key, formatted with NAME_MAX), or "" when it can.
    # `taken`: the names of the profiles there are
    if has_banned(name):
        return "prof.nameChars"
    name = clean(name)
    if not name:
        return "prof.nameEmpty"
    if len(name) > NAME_MAX:
        return "prof.nameLong"
    if reads_as_default(name):
        return "prof.nameDefault"
    key = name_key(name)
    if any(name_key(t) == key for t in taken):
        return "prof.nameTaken"
    return ""


def _fold(text: str) -> str:
    # Lower case without accents, compatibility forms as their letters (fullwidth, maths, circled, ligatures),
    # emoji letters as theirs; format characters dropped
    s = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).casefold())
    out = []
    for c in s:
        cat = unicodedata.category(c)
        if cat in ("Mn", "Me", "Mc") or cat in _BANNED:
            continue
        o = ord(c)
        for base in _LETTER_BLOCKS:
            if base <= o < base + 26:
                c = chr(97 + o - base)
                break
        out.append(c)
    return "".join(out)


class _Text:
    # A folded name, ready for _distance: per character what it can stand for, whether it is a letter or digit
    # (deleting one is an edit; a symbol goes for free), whether it separates words, the leetspeak sequences
    # starting there, its words and the filler spans that may be skipped
    __slots__ = ("s", "forms", "alnum", "sep", "multi", "words", "skips")

    def __init__(self, s: str):
        n = len(s)
        self.s = s
        self.forms = [_FORMS.get(c, frozenset()) for c in s]
        self.alnum = [c.isalnum() for c in s]
        self.sep = [not a and not f for a, f in zip(self.alnum, self.forms)]
        self.multi = [[] for _ in range(n)]
        for i in range(n):
            for k in _MULTI_LENGTHS:
                letter = _MULTI.get(s[i:i + k]) if i + k <= n else None
                if letter:
                    self.multi[i].append((k, letter, any(self.alnum[i:i + k])))
        self.words = []
        i = 0
        while i < n:
            if self.sep[i]:
                i += 1
                continue
            j = i
            while j < n and not self.sep[j]:
                j += 1
            self.words.append((i, j))
            i = j
        self.skips: dict[int, list[int]] = {}
        match = _filler_match()
        for lo, hi in self.words:
            for b in range(lo + 1, hi + 1):  # (a filler at the start: the whole word too)
                if match(s, lo, b):
                    self.skips.setdefault(lo, []).append(b)
            for a in range(lo + 1, hi):  # (a filler at the end)
                if match(s, a, hi):
                    self.skips.setdefault(a, []).append(hi)


def _distance(t: _Text, lo: int, hi: int, target: str, limit: int) -> int:
    # The fewest edits making t.s[lo:hi] read as `target` (limit + 1 when more than `limit`). Free: a character
    # standing for the target's next letter (in any of its forms or as a leetspeak sequence), a repeat of the
    # letter just read, a symbol left out, a separator, a filler skipped. One edit each: a letter or digit left
    # out, one read as another letter, a letter missing, two letters swapped. Every word holding a letter or a
    # digit must give the target a letter: a word of its own ("New Default", "Default 2") makes it no match.
    # State per character position: target letters read (j) and 4 flags (bit 0: the word so far holds a
    # letter or digit; bit 1: it gave a letter)
    m = len(target)
    inf = limit + 1
    rows = [[inf] * ((m + 1) * 4) for _ in range(hi - lo + 1)]
    rows[0][0] = 0
    forms, alnum, sep, multi, skips = t.forms, t.alnum, t.sep, t.multi, t.skips
    for r in range(hi - lo + 1):
        i = lo + r
        cur = rows[r]
        nxt = rows[r + 1] if i < hi else None
        for j in range(m + 1):
            for f in range(4):
                v = cur[j * 4 + f]
                if v >= inf:
                    continue
                if j < m and v + 1 < cur[(j + 1) * 4 + f]:  # (a letter missing)
                    cur[(j + 1) * 4 + f] = v + 1
                if i == hi:
                    continue
                for k, letter, al in multi[i]:  # (a leetspeak sequence for one letter)
                    if j < m and i + k <= hi:
                        nv, idx = v + (letter != target[j]), (j + 1) * 4 + (f | al | 2)
                        row = rows[r + k]
                        if nv < row[idx]:
                            row[idx] = nv
                if sep[i]:
                    if not (f & 1) or f & 2:  # (the word before gave a letter, or holds none)
                        if v < nxt[j * 4]:
                            nxt[j * 4] = v
                    continue
                for b in skips.get(i, ()):  # (a filler)
                    if b <= hi and v < rows[b - lo][j * 4 + f]:
                        rows[b - lo][j * 4 + f] = v
                a = alnum[i]
                fa = f | a
                nv = v + a  # (left out: a letter or digit is an edit, a symbol isn't)
                if nv < nxt[j * 4 + fa]:
                    nxt[j * 4 + fa] = nv
                fi = forms[i]
                if j < m:  # (read as the target's next letter, or as another one)
                    nv = v + (target[j] not in fi)
                    if nv < nxt[(j + 1) * 4 + (fa | 2)]:
                        nxt[(j + 1) * 4 + (fa | 2)] = nv
                if j and target[j - 1] in fi and v < nxt[j * 4 + (fa | 2)]:  # (a doubled letter)
                    nxt[j * 4 + (fa | 2)] = v
                if j + 1 < m and i + 1 < hi and not sep[i + 1] and target[j] in forms[i + 1] and \
                        target[j + 1] in fi:  # (two letters swapped)
                    idx = (j + 2) * 4 + (fa | alnum[i + 1] | 2)
                    if v + 1 < rows[r + 2][idx]:
                        rows[r + 2][idx] = v + 1
    last = rows[hi - lo]
    return min(last[m * 4 + f] for f in range(4) if not (f & 1) or f & 2)


def _matches(t: _Text, lo: int, hi: int) -> bool:
    return any(_distance(t, lo, hi, word, tol) <= tol for word, tol in TARGETS)


def _reads(s: str, depth: int = 0) -> bool:
    t = _Text(s)
    if _matches(t, 0, len(s)):
        return True
    # The words with letters or digits that aren't fillers: each reads as default ("default default", "default
    # dflt"), or together they repeat one that does ("defaultdefault", "d3fault!d3fault")
    words = [(lo, hi) for lo, hi in t.words if any(t.alnum[lo:hi]) and hi not in t.skips.get(lo, ())]
    if len(words) > 1 and all(_matches(t, lo, hi) for lo, hi in words):
        return True
    if depth < 2:
        core = "".join(s[lo:hi] for lo, hi in words)
        for whole in (core, "".join(c for c in core if c.isalnum())):
            n = len(whole)
            p = next((p for p in range(1, n // 2 + 1) if n % p == 0 and whole[:p] * (n // p) == whole), 0)
            if p and _reads(whole[:p], depth + 1):
                return True
    return False


def reads_as_default(name: str) -> bool:
    # Whether a name reads as the default profile's (see the top of this file)
    s = _fold(name)
    if _reads(s):
        return True
    if any(c in _FLIPPED_ONLY for c in s) and _reads("".join(_FLIPPED.get(c, c) for c in reversed(s))):
        return True
    return any(c in _MIRRORED_ONLY for c in s) and _reads("".join(_MIRRORED.get(c, c) for c in reversed(s)))
