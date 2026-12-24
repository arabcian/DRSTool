"""One answer to "does this setting do anything here?" for the badge next to it. Qt-free.

Merges the dependency rules, what the system probe rules out and the notes for the installed
driver, so the user sees one result instead of three warnings. A setting nothing is known about has
no result: no badge is better than one that looks like an approval.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Mapping, Optional, Tuple

from .setting_dependencies import explain, has_rule

DRS_VAR = "DXVK_NVAPI_DRS_SETTINGS"

UNSUPPORTED, OVERRIDDEN, INACTIVE, NOTE, UNKNOWN, NO_OBSTACLE = (
    "unsupported", "overridden", "inactive", "note", "unknown", "no-obstacle")
BLOCKED = (UNSUPPORTED, OVERRIDDEN, INACTIVE)


@dataclass
class Effect:
    status: str
    reasons: List[str] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)
    missing: List[Tuple[str, str]] = field(default_factory=list)      # (variable, value to add)

    @property
    def blocked(self) -> bool:
        return self.status in BLOCKED


def _same_drs(a: str, b: str) -> bool:
    try:
        return int(a, 16) == int(b, 16)
    except ValueError:
        return False


def effect(section: str, key: str, env: Mapping[str, str], *, unavailable: str = "", notes: List[dict] = (),
           tr: Callable[[str], str] = str) -> Optional[Effect]:
    """Effect of a *set* entry; None = it is not set, or nothing is known about it.

    `section` = "Env" or "DRS"; `unavailable` = why this system rules it out ("" = it does not);
    `notes` = driver_advisor.evaluate() for the whole configuration."""
    if section == "DRS":
        name, env = DRS_VAR, {**env, DRS_VAR: env.get(DRS_VAR) or "set"}
        hits = [n for n in notes if any(_same_drs(key, i) for i in n["involved"] if i.lower().startswith("0x"))]
    elif section == "Env" and str(env.get(key, "")).strip():
        name = key
        hits = [n for n in notes if key in n["involved"]]
    else:
        return None
    known = has_rule(name)
    if not (known or unavailable or hits):
        return None
    out = Effect(NO_OBSTACLE)
    if unavailable:
        out.status = UNSUPPORTED
        out.reasons.append(unavailable)
        out.evidence.append(tr("System probe of this computer"))
    if known:
        found = explain(name, env)

        def note(entry):
            return f" ({tr(entry['note'])})" if entry["note"] else ""
        for d in found["disabled_by"]:
            if d["active"]:
                text = tr("{name}={value} turns it off") if d["certain"] else tr("{name}={value} may turn it off")
                out.reasons.append(text.format(name=d["var"], value=d["value"]) + note(d))
        for q in found["requires"]:
            if not q["satisfied"]:
                text = tr("It needs {name}") if q["missing"] == "inactive" else tr("It may need {name}")
                out.reasons.append(text.format(name=q["var"]) + note(q))
                out.missing.append((q["var"], q["suggest"]))
        out.reasons += [tr("Depends on: {condition}").format(condition=tr(c)) for c in found["conditions"]]
        out.evidence += [tr(e).replace("env_vars.json:", "DRSTool catalog:") for e in found["evidence"]]
        if out.status == NO_OBSTACLE:
            out.status = {"overridden": OVERRIDDEN, "inactive": INACTIVE, "unknown": UNKNOWN}.get(
                found["expected"], NO_OBSTACLE)
    if hits:
        out.reasons += [tr(n["msg"]) for n in hits]
        out.evidence.append(tr("NVIDIA driver release notes"))
        if not out.blocked:
            out.status = NOTE
    if not out.reasons:
        out.reasons.append(tr("Nothing known stands in its way. Whether the game uses it is not checked here."))
    out.evidence = list(dict.fromkeys(out.evidence))
    return out
