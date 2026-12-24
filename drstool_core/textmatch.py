"""Search as people type it: any word order, any letter case, with or without accents.

"golge" finds "Gölge", "istemci" finds "İSTEMCİ" and "dlss preset" finds "Preset (DLSS)"."""
from __future__ import annotations

import unicodedata
from functools import lru_cache


class _FoldMap(dict):
    """Code point -> one folded character. One for one, so a match position in the folded text is
    also the position in the original (the lists mark the match)."""

    def __missing__(self, cp: int) -> str:
        ch = chr(cp)
        plain = "".join(c for c in unicodedata.normalize("NFKD", ch.casefold()) if not unicodedata.combining(c))
        self[cp] = out = plain if len(plain) == 1 else ch
        return out


_MAP = _FoldMap({ord("ı"): "i"})


@lru_cache(maxsize=8192)                    # the catalog texts, folded again on every keystroke otherwise
def fold(text: str) -> str:
    return text.translate(_MAP)


def words(query: str) -> list[str]:
    return fold(query).split()


def matches(query_words: list[str], *fields: str) -> bool:
    """Every word occurs in at least one of the fields."""
    folded = [fold(f) for f in fields if f]
    return all(any(w in f for f in folded) for w in query_words)


def hits(query: str, text: str) -> list[tuple[int, int]]:
    """(start, length) of the first occurrence of each word."""
    folded = fold(text)
    return [(at, len(w)) for w in dict.fromkeys(words(query)) if (at := folded.find(w)) >= 0]
