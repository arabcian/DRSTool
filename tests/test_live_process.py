"""drstool_core.live_process on a made-up /proc (no Qt needed)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core import live_process as lp  # noqa: E402


def fake_process(proc: Path, pid: int, argv, env=None, *, pages=1000, exe="/opt/wine/bin/wine64-preloader", maps=()):
    d = proc / str(pid)
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (d / "environ").write_bytes(b"".join(f"{k}={v}\0".encode() for k, v in (env or {}).items()))
    (d / "statm").write_text(f"{pages * 2} {pages} 0 0 0 0 0")
    (d / "comm").write_text(argv[0].rsplit("\\", 1)[-1][:15] + "\n")
    (d / "maps").write_text("".join(f"7f00-7f01 r-xp 00000000 08:01 {i}    {p}\n" for i, p in enumerate(maps)))
    os.symlink(exe, d / "exe")
    return d


class LiveProcessTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.proc = Path(td.name)

    def test_needs_no_qt(self):
        code = "import sys, drstool_core.live_process; sys.exit(any(m.startswith('PySide6') for m in sys.modules))"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode, 0)

    def test_games_biggest_first_without_wine_helpers(self):
        fake_process(self.proc, 10, ["Z:\\g\\Launcher.exe"], pages=10)
        fake_process(self.proc, 11, ["Z:\\g\\Game.exe"], pages=5000)
        fake_process(self.proc, 12, ["C:\\windows\\system32\\services.exe"])
        fake_process(self.proc, 13, ["kate", "notes.exe"], exe="/usr/bin/kate")
        self.assertEqual([r[0] for r in lp.list_game_procs(proc=str(self.proc))], [11, 10])
        self.assertEqual(len(lp.list_game_procs(False, proc=str(self.proc))), 4)

    def test_environment_and_modules(self):
        fake_process(self.proc, 5, ["Game.exe"], {"A": "x=y"},
                     maps=["/p/lib/dxvk-nvapi/nvapi64.dll", "/p/lib/dxvk-nvapi/nvapi64.dll", "/usr/lib/libc.so.6"])
        self.assertEqual(lp.read_proc_environ(5, str(self.proc)), {"A": "x=y"})
        mods = lp.read_proc_modules(5, str(self.proc))
        self.assertEqual(lp.mapped_components(mods), [("dxvk-nvapi", "/p/lib/dxvk-nvapi/nvapi64.dll")])


if __name__ == "__main__":
    unittest.main()
