"""Shared Wine prefix map: which games use the same real prefix.

Lutris, Bottles, Heroic and custom folders can point several games at one
prefix (directly, through a symlink or a bind mount). A DLL or Winetricks
change in that prefix then affects all of them. Read-only.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, List, Optional


def prefix_identity(prefix: Path) -> Optional[tuple]:
    """(st_dev, st_ino) of the prefix folder after following links, or None."""
    try:
        st = os.stat(prefix)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _real(prefix: Path) -> str:
    try:
        return str(Path(prefix).resolve())
    except OSError:
        return str(prefix)


def _game(g) -> dict:
    return {'key': g.key, 'name': g.name, 'launcher': g.launcher,
            'prefix': str(g.prefix), 'prefix_manager': g.prefix_manager}


def shared_prefixes(games: Iterable) -> List[dict]:
    """Groups of two or more games whose prefixes are the same folder."""
    groups: dict = {}
    for g in games:
        if getattr(g, 'prefix', None) is None:
            continue
        ident = prefix_identity(g.prefix)
        if ident is None:
            continue
        group = groups.setdefault(ident, {'prefix': _real(g.prefix), 'games': []})
        if all(x['key'] != g.key for x in group['games']):
            group['games'].append(_game(g))
    out = [g for g in groups.values() if len(g['games']) > 1]
    for g in out:
        g['games'].sort(key=lambda x: (x['name'].casefold(), x['key']))
    return sorted(out, key=lambda g: g['prefix'])


def affected_games(games: Iterable, prefix: Path) -> List[dict]:
    """Every game whose prefix is the same folder as `prefix` (the game being
    changed included). Empty when the prefix does not exist."""
    ident = prefix_identity(Path(prefix))
    if ident is None:
        return []
    out = [_game(g) for g in games
           if getattr(g, 'prefix', None) is not None and prefix_identity(g.prefix) == ident]
    return sorted(out, key=lambda x: (x['name'].casefold(), x['key']))


def other_games(games: Iterable, game) -> List[dict]:
    """Games other than `game` that a change to `game`'s prefix would also hit."""
    if getattr(game, 'prefix', None) is None:
        return []
    return [g for g in affected_games(games, game.prefix) if g['key'] != game.key]
