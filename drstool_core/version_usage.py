"""Which games and profiles use a Proton / Wine build — before it is removed.

Reads the build each launcher has configured for a game (Steam
``CompatToolMapping``, Lutris ``wine.version``, Heroic ``wineVersion``, the
Bottles runner) and profile values that point at the build's folder
(``PROTONPATH``, ``WINE`` …). ``migration_preview`` lists, without writing
anything, which setting of which file would change if the games moved to an
alternative build.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Mapping, Optional, Sequence

from . import game_info, game_scan


def tool_names(path: Path) -> List[str]:
    """Names a launcher may use for an installed build: the folder name and, for
    Steam compatibility tools, the internal name from compatibilitytool.vdf."""
    path = Path(path)
    names = [path.name]
    try:
        text = (path / 'compatibilitytool.vdf').read_text(errors='replace')
        m = re.search(r'"compat_tools"\s*\{\s*"([^"]+)"', text)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    except OSError:
        pass
    return names


def mentions(value, names: Sequence[str]) -> bool:
    """True when `value` is one of `names` or contains it as a whole path/word part
    ("GE-Proton9-2" does not match "GE-Proton9-20")."""
    text = str(value or '')
    for n in names:
        if n and (text == n or re.search(r'(?:^|[\s/\\:="\'])' + re.escape(n) + r'(?:$|[\s/\\:"\'])', text)):
            return True
    return False


def _config_file(game, home: Optional[Path]) -> str:
    key = game.key.split(':', 1)[1]
    if game.launcher == 'Steam':
        for root in game_scan.steam_roots(home):
            f = root / 'config' / 'config.vdf'
            if f.is_file():
                return str(f)
    elif game.launcher == 'Lutris':
        for base in game_scan.lutris_dirs(home):
            f = base / 'games' / f'{key}.yml'
            if f.is_file():
                return str(f)
    elif game.launcher == 'Heroic':
        for root in game_scan.heroic_roots(home):
            f = root / 'GamesConfig' / f'{key}.json'
            if f.is_file():
                return str(f)
    elif game.launcher == 'Bottles' and game.prefix is not None:
        return str(game.prefix / 'bottle.yml')
    return ''


_FIELD = {'Steam': 'CompatToolMapping/{id}/name', 'Lutris': 'wine.version',
          'Heroic': '{id}.wineVersion.name', 'Bottles': 'Runner'}


def games_using(games: Iterable, names: Sequence[str], *, home: Optional[Path] = None) -> List[dict]:
    out = []
    for g in games:
        try:
            info = game_info.runtime_info(g, home)
        except (OSError, ValueError, TypeError):
            continue
        configured = info.get('configured') or ''
        if g.launcher == 'Steam' and not configured:
            # runtime_info() reports a game without a prefix yet as native, but a
            # CompatToolMapping entry still picks the build for its first run.
            configured = game_info.steam_compat_tool(game_info.steam_appid(g), home)
        if mentions(configured, names):
            out.append({'key': g.key, 'name': g.name, 'launcher': g.launcher,
                        'configured': configured, 'file': _config_file(g, home),
                        'field': _FIELD.get(g.launcher, '').format(id=g.key.split(':', 1)[1])})
        elif mentions(info.get('last_used') or '', names):
            # The prefix was last run with it, but the launcher picks something else now.
            out.append({'key': g.key, 'name': g.name, 'launcher': g.launcher,
                        'configured': configured, 'last_used': info['last_used'],
                        'file': '', 'field': '', 'note': 'prefix last ran with this build'})
    return sorted(out, key=lambda x: (x['name'].casefold(), x['key']))


def profiles_pinning(profiles: Mapping[str, Mapping], names: Sequence[str]) -> List[dict]:
    """[{profile, where, value}] for every profile string that points at the build."""
    out = []

    def walk(profile, node, where):
        if isinstance(node, Mapping):
            for k, v in node.items():
                walk(profile, v, f'{where}.{k}' if where else str(k))
        elif isinstance(node, (list, tuple)):
            for i, v in enumerate(node):
                walk(profile, v, f'{where}[{i}]')
        elif isinstance(node, str) and mentions(node, names):
            out.append({'profile': profile, 'where': where, 'value': node})
    for name, prof in profiles.items():
        walk(name, prof, '')
    return out


def migration_preview(used: Sequence[dict], names: Sequence[str], alternative: str) -> List[dict]:
    """Per game: the value that would change. Only games whose launcher setting
    names the build are listed; nothing is written."""
    out = []
    for u in used:
        if not u.get('field'):
            continue
        old = u['configured']
        new = alternative
        for n in sorted(names, key=len, reverse=True):     # keep a Heroic "Proton - " label prefix
            if n in old and old != n:
                new = old.replace(n, alternative)
                break
        out.append({'key': u['key'], 'name': u['name'], 'launcher': u['launcher'],
                    'file': u['file'], 'field': u['field'], 'old': old, 'new': new,
                    'note': ('Heroic also stores the build path (wineVersion.bin)'
                             if u['launcher'] == 'Heroic' else '')})
    return out


def report(path: Path, games: Iterable, profiles: Mapping[str, Mapping], *,
           alternative: str = '', home: Optional[Path] = None) -> dict:
    names = tool_names(path)
    used = games_using(games, names, home=home)
    result = {'tool': str(path), 'names': names, 'games': used,
              'profiles': profiles_pinning(profiles, names), 'read_only': True}
    if alternative:
        result['alternative'] = alternative
        result['migration_preview'] = migration_preview(used, names, alternative)
    return result
