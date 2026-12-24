"""Nothing of an AppImage reaches a started program, and written lines name the file (no Qt)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core import appimage, run_target as rt  # noqa: E402


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, appimage, "_path", "")

    def clean(self, env, code="/tmp/.mount_x/usr/lib/drstool_core/appimage.py"):
        appimage.leave_environment(env, Path(code))
        return env

    def test_only_the_image_is_removed(self):
        env = self.clean({"APPDIR": "/tmp/.mount_x", "APPIMAGE": "/apps/D.AppImage", "ARGV0": "D", "OWD": "/home/me",
                          "LD_LIBRARY_PATH": "/tmp/.mount_x/usr/lib:/opt/mine", "QT_PLUGIN_PATH": "/tmp/.mount_x/plugins",
                          "PYTHONHOME": "/tmp/.mount_x/usr", "XDG_DATA_DIRS": "/usr/share:/tmp/.mount_x/usr/share",
                          "OTHER": "/tmp/.mount_xy", "PATH": "/usr/bin"})
        self.assertEqual(env, {"LD_LIBRARY_PATH": "/opt/mine", "XDG_DATA_DIRS": "/usr/share", "OTHER": "/tmp/.mount_xy",
                               "PATH": "/usr/bin"})
        self.assertEqual(appimage.path(), "/apps/D.AppImage")

    def test_another_programs_image_is_left_alone(self):
        env = {"APPDIR": "/tmp/.mount_heroic", "APPIMAGE": "/apps/Heroic.AppImage", "LD_LIBRARY_PATH": "/tmp/.mount_heroic/lib"}
        self.assertEqual(self.clean(dict(env)), env)
        self.assertEqual(self.clean({}), {})
        self.assertEqual(appimage.path(), "")

    @unittest.skipUnless(shutil.which("env"), "needs env")
    def test_run_starts_the_game_without_it(self):
        """The real --run path, from a folder laid out like the mounted image."""
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("PySide6 is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(os.path.realpath(tmp)) / "app"
            app.mkdir()
            for name in ("DRSTool.py", "drstool_launch.py"):
                shutil.copy(ROOT / name, app)
            for name in ("drstool_core", "drstool_gui"):
                shutil.copytree(ROOT / name, app / name, ignore=shutil.ignore_patterns("__pycache__"))
            conf = Path(tmp) / "conf/drstool"
            conf.mkdir(parents=True)
            (conf / "profiles.json").write_text('{"P": {"env_vars": {"DXVK_HUD": "fps"}}}')
            env = {**os.environ, "HOME": tmp, "XDG_CONFIG_HOME": f"{tmp}/conf", "APPDIR": str(app),
                   "APPIMAGE": "/apps/D.AppImage", "ARGV0": "D", "OWD": "/", "QT_PLUGIN_PATH": f"{app}/plugins",
                   "GST_PLUGIN_PATH": f"{app}/gst:/opt/gst"}
            out = subprocess.run([sys.executable, str(app / "drstool_launch.py"), "--run", "P", "--", "env"], env=env,
                                 capture_output=True, text=True, timeout=60, check=True).stdout
        seen = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        self.assertEqual((seen["DXVK_HUD"], seen["GST_PLUGIN_PATH"]), ("fps", "/opt/gst"))
        self.assertFalse({"APPDIR", "APPIMAGE", "ARGV0", "OWD", "QT_PLUGIN_PATH"} & set(seen))
        self.assertNotIn(str(app), out)


class LineTests(unittest.TestCase):
    def test_line_names_the_file(self):
        for image in ("/apps/DRSTool-1-x86_64.AppImage", "/my apps/drstool.appimage"):
            with mock.patch.object(appimage, "_path", image):
                line = rt.live_command("steam:42", guard=True)
                self.assertTrue(rt.is_live_command(line), line)
                self.assertTrue(rt.has_guard("FOO=1 " + line))
                self.assertIn(image, line)
                self.assertEqual(rt.live_unavailable("/x"), "")
                self.assertEqual(rt.mark(), {"mode": "live", "program": image})
        with mock.patch.object(appimage, "_path", "/apps/drs"):
            self.assertEqual(rt.live_unavailable("/x"), "renamed")

    def test_moved_file(self):
        with tempfile.NamedTemporaryFile(suffix=".AppImage") as f:
            target = {"mode": "live", "program": f.name}
            self.assertEqual(rt.missing_program(target), "")
        self.assertEqual(rt.missing_program(target), f.name)
        for other in ({"mode": "live"}, {"program": f.name}, {}, None):
            self.assertEqual(rt.missing_program(other), "")


class SourceTests(unittest.TestCase):
    def test_copy_outside_the_image_follows_the_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, cache = Path(tmp) / "src/tool", Path(tmp) / "cache"
            (src / "sub").mkdir(parents=True)
            (src / "sub/a").write_text("1")
            self.assertEqual(appimage.unpacked(src, cache), src)
            with mock.patch.object(appimage, "_path", "/x.AppImage"):
                copy = appimage.unpacked(src, cache)
                self.assertEqual((copy / "sub/a").read_text(), "1")
                (src / "sub/a").write_text("2")
                self.assertEqual((appimage.unpacked(src, cache) / "sub/a").read_text(), "2")


if __name__ == "__main__":
    unittest.main()
