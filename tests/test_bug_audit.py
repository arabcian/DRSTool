"""Regressions from the December 2026 bug audit: drstool_core (no Qt needed)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import _home  # noqa: E402,F401 - fake HOME for the backup and cache folders

from drstool_core import (  # noqa: E402
    dll_ops, driver_advisor, frametime_csv, game_scan, session_artifacts, session_recorder,
    setting_dependencies, storage_budget,
)
from drstool_core.yaml_merge import merge_lutris_yaml  # noqa: E402


def dll(content: bytes) -> bytes:
    head = bytearray(128)
    head[:2] = b"MZ"
    head[0x3c] = 128
    return bytes(head) + b"PE\0\0\x64\x86" + b"\0" * 18 + content


class CoreBugAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_session_records_the_open_kernel_module_driver(self):
        version = self.dir / "version"
        version.write_text("NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  590.44.01  Release Build\n")
        real = driver_advisor.installed_driver
        with mock.patch.object(driver_advisor, "installed_driver", lambda: real(version)):
            self.assertEqual(session_recorder._runtime_versions({})["nvidia_driver"], "590.44.01")

    def test_long_custom_game_path_is_a_valid_key(self):
        key = "custom:/" + "games/" * 60
        self.assertEqual(session_recorder._safe_game_key(key), key)

    def test_storage_budget_adds_up_every_session_of_a_game(self):
        for n in (1, 2):
            folder = self.dir / f"s{n}.d"
            folder.mkdir()
            (folder / "log").write_bytes(b"x" * 100)
        store = SimpleNamespace(directory=self.dir, recent=lambda **_k: [
            {"id": f"s{n}", "game_key": "steam:1", "status": "completed"} for n in (1, 2)])
        with mock.patch.object(storage_budget, "_du", lambda _p: 100):
            result = storage_budget.budget(dll_root=self.dir / "none", sessions=store, log_dirs=())
        self.assertIn('"bytes": 200', json.dumps(result))

    def test_yaml_merge_is_idempotent_for_typed_scalars(self):
        text = "system:\n  prefix_command: 'mangohud'\n  gamemode: 1\n"
        once = merge_lutris_yaml(text, {"prefix_command": "mangohud", "gamemode": True}, {})
        self.assertIn("gamemode: true", once[0])
        again = merge_lutris_yaml(once[0], {"prefix_command": "mangohud", "gamemode": True}, {})
        self.assertEqual((again[0], *map(set, again[1:])), (once[0], set(), set(), set(), set()))

    def test_oldest_backup_restores_after_the_ones_between_were_pruned(self):
        game = self.dir / "nvngx_dlss.dll"
        game.write_bytes(dll(b"original"))
        root = self.dir / "backups"
        for n in range(4):
            src = self.dir / f"build{n}.dll"
            src.write_bytes(dll(b"build%d" % n))
            dll_ops.replace_files("steam:1", "Game", [(game, src, str(n))], lambda _m: None, root=root)
        dll_ops.prune("steam:1", root=root, keep=2)
        backups = [b for b, _m in dll_ops.list_backups("steam:1", root=root)]
        self.assertLess(len(backups), 4)
        restored, notes = dll_ops.restore(sorted(backups)[0])
        self.assertEqual((restored, game.read_bytes()), (1, dll(b"original")), notes)

    def test_independently_patched_dll_is_still_left_alone(self):
        game, src = self.dir / "nvngx_dlss.dll", self.dir / "new.dll"
        game.write_bytes(dll(b"original"))
        src.write_bytes(dll(b"new"))
        root = self.dir / "backups"
        dll_ops.replace_files("steam:1", "Game", [(game, src, "new")], lambda _m: None, root=root)
        game.write_bytes(dll(b"patched by the game"))
        self.assertEqual(dll_ops.restore(dll_ops.list_backups("steam:1", root=root)[0][0])[0], 0)
        self.assertEqual(game.read_bytes(), dll(b"patched by the game"))

    def test_folder_that_appears_later_is_scanned(self):
        folder = self.dir / "game"
        game = game_scan.GameEntry("Custom", "custom:x", "Game", [folder])
        self.assertEqual(game_scan.find_dlls(game).dlls, [])
        folder.mkdir()
        (folder / "nvngx_dlss.dll").write_bytes(dll(b""))
        self.assertEqual(len(game_scan.find_dlls(game).dlls), 1)

    def test_dxvk_core_logs_are_recognised(self):
        self.assertEqual(session_artifacts._kind("game_d3d10core.log"), session_artifacts._kind("game_d3d11.log"))
        self.assertEqual(session_artifacts._kind("game_d3d12core.log"), session_artifacts._kind("game_d3d12.log"))

    def test_off_and_no_do_not_count_as_enabled(self):
        for value in ("0", "false", "off", "No"):
            self.assertFalse(setting_dependencies._on(value), value)

    def test_malformed_csv_is_a_value_error(self):
        path = self.dir / "capture.csv"
        path.write_text("fps,frametime\n60,16\n60,\"" + "9" * 200_000 + "\"\n")
        with self.assertRaises(ValueError):
            frametime_csv.load_frametimes(str(path))


if __name__ == "__main__":
    unittest.main()
