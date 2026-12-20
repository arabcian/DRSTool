#!/usr/bin/env python3
"""Offline repeatable MangoHud / FLM frame benchmark (3+ captures per setting)."""
import argparse
import csv
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core.benchmark import compare_repeats


def load(path, quality_warnings=None, measurement_sources=None):
    with open(path, encoding='utf-8-sig', errors='replace', newline='') as f:
        lines = (x for x in f if x.strip() and not x.startswith('#'))
        for line in lines:
            columns = [c.strip().lower() for c in line.split(',')]
            if 'frametime' in columns or ('interval_ns' in columns and 'flip_ns' in columns):
                break
        else:
            raise ValueError(f'{path}: frametime / interval_ns header not found')
        key = 'frametime' if 'frametime' in columns else 'interval_ns'
        ix = columns.index(key)
        unit = 1 if key == 'frametime' else 1_000_000
        values = []
        event_ix = columns.index('event') if key == 'interval_ns' and 'event' in columns else -1
        sources, sessions = set(), set()
        source_ix = columns.index('source') if 'source' in columns else -1
        session_ix = columns.index('session_id') if 'session_id' in columns else -1
        slot_ix = columns.index('slot') if 'slot' in columns else -1
        submitted = 0
        discontinuous = False
        for row in csv.reader(lines):
            if event_ix >= 0:
                if 0 <= source_ix < len(row):
                    sources.add(row[source_ix])
                if 0 <= session_ix < len(row):
                    sessions.add(row[session_ix])
                if event_ix >= len(row):
                    continue
                if row[event_ix] != 'frame':
                    if row[event_ix] == 'summary' and 0 <= slot_ix < len(row):
                        try:
                            submitted += max(0, int(row[slot_ix]))
                        except ValueError:
                            discontinuous = True
                    else:
                        discontinuous = True
                    continue
            try:
                v = float(row[ix]) / unit
            except (ValueError, IndexError):
                continue
            if 0 < v < 10000:
                values.append(v)
        if measurement_sources is not None:
            measurement_sources.update(sources)
        if event_ix >= 0 and quality_warnings is not None and (
                discontinuous or not submitted or len(values) / submitted < 0.90
                or len(sources) != 1 or len(sessions) != 1):
            quality_warnings.append(f'{path}: FLM measurement incomplete or discontinuous')
        return values


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--a', nargs='+', required=True, help='baseline captures (3 or more)')
    p.add_argument('--b', nargs='+', required=True, help='candidate captures (3 or more)')
    p.add_argument('--same-scene', action='store_true', help='confirm identical test scene and conditions')
    args = p.parse_args()
    try:
        quality_warnings = []
        sources = set()
        result = compare_repeats([load(x, quality_warnings, sources) for x in args.a],
                                 [load(x, quality_warnings, sources) for x in args.b],
                                 same_scene_confirmed=args.same_scene)
        if len(sources) > 1:
            quality_warnings.append('FLM captures use different timing sources')
        if quality_warnings:
            result['warnings'].extend(quality_warnings)
            result['comparable'] = False
            result['verdict'] = 'inconclusive'
    except (ValueError, OSError) as ex:
        p.error(str(ex))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
