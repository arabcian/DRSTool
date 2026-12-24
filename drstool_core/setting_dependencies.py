"""Setting dependency view: what a setting needs, what overrides it, and the
expected effect with the current values — without changing anything.

Rules live in data/setting_dependencies.json and are taken from the bundled
catalog descriptions only; version notes come from compatibility_rules.json.
A missing requirement whose effect the catalog does not state is ``unknown``,
never ``inactive``.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import List, Mapping

from . import compatibility

_DATA = Path(__file__).resolve().parent / 'data' / 'setting_dependencies.json'


@lru_cache(maxsize=1)
def rules() -> List[dict]:
    data = json.loads(_DATA.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('rules'), list):
        raise ValueError('invalid setting dependency catalog')
    return data['rules']


def matching_rules(name: str) -> List[dict]:
    out = []
    for r in rules():
        if name in r.get('names', ()):
            out.append(r)
        elif r.get('prefix') and name.startswith(r['prefix']) and name != r['prefix'] \
                and not any(name.startswith(x) for x in r.get('exclude_prefix', ())):
            out.append(r)
    return out


def _on(value, *, any_value: bool = False) -> bool:
    text = '' if value is None else str(value).strip()
    return bool(text) and (any_value or text.lower() not in ('0', 'false', 'off', 'no'))


def explain(name: str, env: Mapping[str, str]) -> dict:
    value = env.get(name)
    is_set = _on(value, any_value=True)
    layers, requires, disabled_by, conditions, evidence, reasons = [], [], [], [], [], []
    seen_req, seen_dis = set(), set()
    for r in matching_rules(name):
        if r.get('layer') and r['layer'] not in layers:
            layers.append(r['layer'])
        if r.get('condition'):
            conditions.append(r['condition'])
        evidence.append(r.get('evidence', ''))
        for q in r.get('requires', ()):
            if q['var'] in seen_req:
                continue
            seen_req.add(q['var'])
            requires.append({'var': q['var'], 'value': env.get(q['var'], ''),
                             'satisfied': _on(env.get(q['var'])),
                             'missing': q.get('missing', 'unknown'), 'note': q.get('note', '')})
        for d in r.get('disabled_by', ()):
            if d['var'] in seen_dis:
                continue
            seen_dis.add(d['var'])
            disabled_by.append({'var': d['var'], 'value': env.get(d['var'], ''),
                                'active': _on(env.get(d['var']), any_value=d.get('any_value', False)),
                                'note': d.get('note', '')})
    version = compatibility.rules().get(name)
    if version:
        if version.get('removed_upstream_at'):
            conditions.append(f"upstream {version.get('component', 'dxvk')} removed it in "
                              f"{version['removed_upstream_at']}")
        if version.get('fork_only'):
            conditions.append(f"fork-only {version.get('component', 'dxvk')} option")
        if version.get('note'):
            conditions.append(version['note'])
        evidence.append(version.get('evidence', ''))
    if not is_set:
        expected = 'not-set'
        reasons.append('the setting has no value in this configuration')
    elif any(d['active'] for d in disabled_by):
        expected = 'overridden'
        reasons += [f"{d['var']}={d['value']} turns it off" + (f" ({d['note']})" if d['note'] else '')
                    for d in disabled_by if d['active']]
    elif any(not q['satisfied'] and q['missing'] == 'inactive' for q in requires):
        expected = 'inactive'
        reasons += [f"needs {q['var']}" + (f" ({q['note']})" if q['note'] else '')
                    for q in requires if not q['satisfied'] and q['missing'] == 'inactive']
    elif any(not q['satisfied'] for q in requires) or conditions:
        expected = 'unknown'
        reasons += [f"may need {q['var']}" + (f" ({q['note']})" if q['note'] else '')
                    for q in requires if not q['satisfied']]
        reasons += [f'depends on: {c}' for c in conditions]
    else:
        expected = 'active'
        reasons.append('nothing in the bundled metadata prevents it; runtime use is not verified')
    return {'setting': name, 'value': '' if value is None else str(value), 'expected': expected,
            'reasons': reasons, 'layers': layers, 'requires': requires,
            'disabled_by': disabled_by, 'conditions': conditions,
            'evidence': [e for e in evidence if e], 'read_only': True}


def explain_all(env: Mapping[str, str]) -> List[dict]:
    """explain() for every set variable that is not expected to take effect."""
    out = []
    for name in sorted(env):
        item = explain(name, env)
        if item['expected'] in ('overridden', 'inactive'):
            out.append(item)
    return out
