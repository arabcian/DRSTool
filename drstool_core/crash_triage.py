"""Crash triage: match a game / Proton log and kernel log lines against known signatures.

Rules live in data/crash_signatures.json. Each line counts for the first rule that matches.
kind "fatal" means the run crashed; kind "noise" marks errors also seen in runs that did not.
A rule may name "suspects" ("env:NAME", "vkd3d:flag", "settings:0xID") that the bisect tests first.

Besides signatures the log yields a fingerprint of the run (VKD3D_CONFIG as vkd3d-proton saw it,
swapchain size, frame latency, exit code, duration, …) so a crashed and a clean run can be
compared line by line.
"""
from __future__ import annotations

import json
import re
from collections import deque
from datetime import datetime
from typing import Callable, Iterable

from . import xid_analysis
from .catalog import DATA_DIR

RULES = [dict(r, rx=re.compile(r["regex"]), suspects=r.get("suspects", []))
         for r in json.loads((DATA_DIR / "crash_signatures.json").read_text(encoding="utf-8"))]

_XID_CODE = re.compile(r"\bXid\b\s*(?:\([^)]*\))?\s*:\s*(\d{1,4})\b")
_XID_FIELDS = {name: re.compile(rf"\b{rx}\s+(?:0x)?([0-9a-fA-F]+)\b")
               for name, rx in (("channel", "ChI[dD]"), ("class", "Class"),
                                ("offset", "Offset"), ("error_code", "ErrorCode"))}

# fingerprint key -> regex with one group; the last match in the log wins
_FINGERPRINT = {
    "vkd3d_config": re.compile(r"vkd3d_config_flags_init_once: VKD3D_CONFIG='([^']*)'"),
    "dxvk_version": re.compile(r"\bDXVK: (v\S+)"),
    "game_version": re.compile(r"\bGameVersion: ([\w.]+)"),
    "runner": re.compile(r"/((?:wine|proton|GE-Proton|Proton)[^/\s]*)/(?:bin|files)/", re.I),
    "swapchain_images": re.compile(r"Got (\d+) swapchain images"),
    "swapchain_buffers": re.compile(r"Creating swapchain \(\d+ x \d+\), BufferCount = (\d+)"),
    "max_latency_frames": re.compile(r"maximum latency of (\d+) frames"),
    "exit_code": re.compile(r"return code:? (-?\d+)"),
}
# Lower-case substrings, one of which every match contains: most log lines are decided by these
# instead of by a dozen regexes. A key without an entry always runs its regex.
_GATES = {
    "xid-69": ("xid",), "xid": ("xid",),
    "device-lost": ("device",),
    "reflex-mfg": ("failed",),
    "vkd3d_config": ("vkd3d_config",),
    "dxvk_version": ("dxvk: v",),
    "game_version": ("gameversion: ",),
    "runner": ("/bin/", "/files/"),
    "swapchain_images": ("swapchain images",),
    "swapchain_buffers": ("creating swapchain",),
    "max_latency_frames": ("maximum latency",),
    "exit_code": ("return code",),
}
_FINGERPRINT_GATES = [(_GATES.get(key, ("",)), key, rx) for key, rx in _FINGERPRINT.items()]
_GAME_TS = re.compile(r"^\((\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\)")
CONTEXT_LINES = 8


def parse_xid(line: str) -> dict | None:
    """Xid number and, when present, ChId / Class / Offset / ErrorCode as 0x… strings."""
    m = _XID_CODE.search(line)
    if not m:
        return None
    out = {"xid": int(m.group(1))}
    for name, rx in _XID_FIELDS.items():
        f = rx.search(line, m.end())
        if f:
            out[name] = hex(int(f.group(1), 16))
    return out


def _ts(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S") if text else None
    except ValueError:
        return None


def triage(lines: Iterable[str], *,
           collect_kernel: Callable[[float, float], Iterable[str]] | None = None) -> dict:
    """-> {"crashed", "verdict", "findings", "xid", "diagnosis", "fingerprint", "context", "suspects",
    "started", "ended"}; times are naive local datetimes from the game's own log lines.
    "diagnosis" is xid_analysis.diagnose() over the NVRM lines (root Xid, cascade, scope, linked settings).
    If supplied, collect_kernel appends events for the time window recorded in the game log."""
    found: dict = {}
    xids: list = []
    fp: dict = {}
    recent: deque = deque(maxlen=CONTEXT_LINES)
    context: list = []
    nvrm: list = []
    first = last = None
    rules = [(_GATES.get(r["id"], ("",)), r) for r in RULES]

    def with_kernel_log():
        yield from lines
        if collect_kernel is not None:
            window = kernel_window({"started": _ts(first), "ended": _ts(last)})
            if window:
                yield from collect_kernel(*window)

    for n, line in enumerate(with_kernel_log(), 1):
        if line.startswith("("):
            m = _GAME_TS.match(line)
            if m:
                first, last = first or m.group(1), m.group(1)
        if "NVRM" in line or "Xid" in line:
            nvrm.append(line)
        low = line.lower()
        rule = None
        for gates, r in rules:
            for gate in gates:
                if gate in low:
                    break
            else:
                continue
            if r["rx"].search(line):
                rule = r
                break
        if not rule or rule["kind"] != "noise":
            for gates, key, rx in _FINGERPRINT_GATES:
                for gate in gates:
                    if gate in low:
                        break
                else:
                    continue
                m = rx.search(line)
                if m:
                    fp[key] = m.group(1)
        if rule:
            rule_id = rule["id"]
            finding = found.get(rule_id)
            if finding is None:
                finding = {k: rule[k] for k in ("id", "kind", "title", "hint", "suspects")}
                finding.update(count=0, first_line=n, sample=line.strip()[:300])
                found[rule_id] = finding
            finding["count"] += 1
            if rule_id.startswith("xid"):
                x = parse_xid(line)
                if x and x not in xids:
                    xids.append(x)
            if rule["kind"] == "noise":
                continue
        stripped = line.strip()
        if rule and rule["kind"] == "fatal" and not context:
            context = list(recent) + [(n, stripped[:300])]
        if stripped:
            recent.append((n, stripped[:300]))
    first, last = _ts(first), _ts(last)
    if first and last:
        fp["duration_s"] = str(int((last - first).total_seconds()))
    findings = sorted(found.values(), key=lambda f: (f["kind"] != "fatal", f["first_line"]))
    crashed = any(f["kind"] == "fatal" for f in findings)
    suspects = list(dict.fromkeys(s for f in findings if f["kind"] == "fatal" for s in f["suspects"]))
    return {"crashed": crashed, "verdict": _verdict(crashed, findings, fp), "findings": findings,
            "xid": xids, "diagnosis": xid_analysis.diagnose(nvrm), "fingerprint": fp, "context": context,
            "suspects": suspects,
            "started": first, "ended": last}


def _verdict(crashed: bool, findings: list, fp: dict, *, tr: Callable[[str], str] = str) -> str:
    if crashed:
        titles = ", ".join(tr(f["title"]) for f in findings if f["kind"] == "fatal")
        return tr("Crashed: {titles}.").format(titles=titles)
    code = fp.get("exit_code")
    if code not in (None, "0"):
        return tr("No known crash signature, but the game exited with code {code}.").format(code=code)
    if any(f["kind"] == "noise" for f in findings):
        return tr("No crash signature. The errors found are also seen in runs that do not crash.")
    return tr("No crash signature found.")


def compare(crashed: dict, clean: dict) -> list:
    """(key, value in the crashed run, value in the clean run) for every fingerprint difference.
    VKD3D_CONFIG is compared flag by flag."""
    a, b = crashed["fingerprint"], clean["fingerprint"]
    rows = []
    for key in sorted(set(a) | set(b)):
        if key == "duration_s":
            continue
        if key == "vkd3d_config":
            fa = set(filter(None, a.get(key, "").replace(";", ",").split(",")))
            fb = set(filter(None, b.get(key, "").replace(";", ",").split(",")))
            rows += [(f"vkd3d:{f}", "on" if f in fa else None, "on" if f in fb else None)
                     for f in sorted(fa ^ fb)]
        elif a.get(key) != b.get(key):
            rows.append((key, a.get(key), b.get(key)))
    return rows


# fingerprint key -> the env var that sets it, for turning a crashed/clean difference into a suspect
_FINGERPRINT_ENV = {"swapchain_images": "VKD3D_SWAPCHAIN_IMAGES",
                    "max_latency_frames": "VKD3D_SWAPCHAIN_LATENCY_FRAMES"}


def suggest_suspects(result: dict, clean: dict | None = None, *, kb: bool = True) -> list:
    """Bisect items to test first: the matched rules' suspects, then VKD3D_CONFIG flags only the
    crashed run had and env vars behind other fingerprint differences, then the settings the Xid
    knowledge base links to the root Xid (strongest first)."""
    out = list(result["suspects"])
    for key, a, _b in (compare(result, clean) if clean else []):
        if key.startswith("vkd3d:") and a:
            out.append(key)
        elif key in _FINGERPRINT_ENV:
            out.append("env:" + _FINGERPRINT_ENV[key])
    d = result.get("diagnosis") or {}
    if kb and d.get("bisect") == "worth":
        out += [k for k, _w, _why in d["suspects"][:KB_SUSPECTS]]
    return list(dict.fromkeys(out))


KB_SUSPECTS = 12


def xid_hint(result: dict) -> dict | None:
    """What the search needs to weigh settings for this crash: root Xid, its subtypes, driver."""
    p = (result.get("diagnosis") or {}).get("primary")
    if not p or not p.get("root_known", True):
        return None
    return {"xid": p["root"]["xid"], "subtypes": list(p["subtypes"]), "driver": result["diagnosis"].get("driver")}


def kernel_window(result: dict, *, before: int = 30, after: int = 120):
    """(start, end) epoch seconds to read the kernel journal for this run, or None."""
    if not result.get("started") or not result.get("ended"):
        return None
    return result["started"].timestamp() - before, result["ended"].timestamp() + after


def format_report(result: dict, *, clean: dict | None = None, markdown: bool = False,
                  tr: Callable[[str], str] = str) -> str:
    h = (lambda s: f"## {s}") if markdown else (lambda s: f"── {s} ──")
    code = (lambda s: f"`{s}`") if markdown else (lambda s: s)
    verdict = _verdict(result["crashed"], result["findings"], result["fingerprint"], tr=tr)
    out = [(f"# {tr('Crash triage')}\n\n" if markdown else "") + verdict]
    if result["findings"]:
        out += ["", h(tr("Signatures"))]
        for f in result["findings"]:
            out += [tr("- [{kind}] {title} — {count}×, first at line {line}").format(
                kind=tr(f["kind"]), title=tr(f["title"]), count=f["count"], line=f["first_line"]),
                f"  {code(f['sample'])}", f"  {tr(f['hint'])}"]
    for x in result["xid"]:
        out.append("- " + " ".join([f"Xid {x['xid']}"] + [f"{k}={v}" for k, v in x.items() if k != "xid"]))
    xid_lines = xid_analysis.format_diagnosis(result.get("diagnosis") or {}, markdown=markdown, tr=tr)
    if xid_lines:
        out += ["", h(tr("Xid analysis"))] + xid_lines
    if result["context"]:
        out += ["", h(tr("Before the first fatal line"))]
        out += [f"    {n}: {ln}" for n, ln in result["context"]]
    if result["fingerprint"]:
        out += ["", h(tr("Run"))]
        out += [f"- {k}: {code(v)}" for k, v in sorted(result["fingerprint"].items())]
    suspects = suggest_suspects(result, clean, kb=False)        # knowledge-base links are in "Xid analysis"
    if suspects:
        out += ["", h(tr("Test first")), "- " + ", ".join(suspects)]
    if clean is not None:
        rows = compare(result, clean)
        out += ["", h(tr("Differences from the clean run"))]
        out += [tr("- {key}: {before} → clean {after}").format(key=k, before=code(a or "—"),
                                                               after=code(b or "—"))
                for k, a, b in rows] or [tr("- none in the log")]
    return "\n".join(out)
