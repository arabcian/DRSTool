"""Every literal passed to tr() in the GUI has a Turkish catalog entry. No Qt required."""
import ast
from pathlib import Path

from drstool_core import catalog, crash_triage, launch_preflight, pacing_advisor
from drstool_core.i18n import TR, _turkish_catalog, translate

ROOT = Path(__file__).resolve().parents[1]


def test_every_gui_tr_literal_is_in_the_catalog():
    known = TR.keys() | _turkish_catalog().keys()
    missing = []
    for path in sorted([*(ROOT / "drstool_gui").glob("*.py"), *(ROOT / "drstool_core").glob("*.py")]):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
                    and node.args[0].value not in known):
                missing.append(f"{path.name}:{node.lineno} {node.args[0].value[:60]!r}")
    assert missing == []


def test_bundled_setting_descriptions_have_turkish_entries():
    descriptions = {
        *(text for setting in catalog.drs_settings() for text in (setting.desc, setting.detailed_desc)),
        *(variable.desc for group in catalog.env_var_groups().values() for variable in group),
        *(flag.desc for flag in catalog.gamescope_flags()),
        *(key[3] for key in catalog.dxvk_config_keys()),
        *catalog.vkd3d_config_descs().values(),
    }
    known = TR.keys() | _turkish_catalog().keys()
    assert {text for text in descriptions if text.strip()} <= known
    assert all(_turkish_catalog().values())


def test_turkish_diagnostics_keep_codes_and_format_parameters():
    def turkish(text):
        return translate(text, "tr")

    result = launch_preflight.evaluate({}, command=["/missing/game.exe"],
                                       path_exists=lambda _: False, tr=turkish)
    finding = result["findings"][0]
    assert result["status"] == "blocked"
    assert finding["code"] == "executable-missing"
    assert finding["message"] == "Başlatılacak çalıştırılabilir dosya bulunamadı."
    assert finding["evidence"].endswith("game.exe")
    assert "MAILBOX_KHR" in pacing_advisor.advise(
        {}, present_mode="MAILBOX_KHR", tr=turkish)["findings"][-1]["message"]
    report = crash_triage.format_report(crash_triage.triage(["Exit with return code 3"]), tr=turkish)
    assert "Oyun 3 koduyla kapandı." in report
