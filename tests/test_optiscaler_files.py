"""OptiScaler files in a game folder: release, archive, plan, install, removal (no network)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import file_transactions as tx, optiscaler, optiscaler_files as of, recovery_center, safe_archive  # noqa: E402

PE = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86" + bytes(100)
INI = "[Upscalers]\n; comment = x\nDx12Upscaler=auto\nDx11Upscaler=auto\n"


def snapshot(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        env = mock.patch.dict(os.environ, {f"XDG_{k}_HOME": str(self.tmp / k) for k in ("STATE", "CACHE", "DATA", "CONFIG")})
        env.start()
        self.addCleanup(env.stop)
        self.top = self.tmp / "Game"
        self.bin = self.top / "Proj" / "Binaries" / "Win64"
        self.bin.mkdir(parents=True)
        (self.top / "Start.exe").write_bytes(PE)
        (self.bin / "Proj-Win64-Shipping.exe").write_bytes(PE)
        self.game = SimpleNamespace(key="steam:1", name="G", launcher="steam", folders=[self.top], prefix=self.tmp / "pfx")

    def release_files(self, name="release", ini=INI) -> Path:
        root = self.tmp / name
        (root / "D3D12_Optiscaler").mkdir(parents=True)
        for file, data in {"OptiScaler.dll": PE, "OptiScaler.ini": ini.encode(), "fakenvapi.dll": PE + b"f", "libxess.dll": PE + b"x",
                           "D3D12_Optiscaler/D3D12Core.dll": PE + b"c", "setup_linux.sh": b"rm", "!! README.txt": b"r"}.items():
            (root / file).write_bytes(data)
        return root

    def install(self, version="1.0", proxy="dxgi.dll"):
        return of.install(of.plan(self.game, self.release_files(f"r{version}"), self.bin, version, proxy))


class ReleaseTests(Case):
    def data(self, **asset):
        base = {"name": "Optiscaler_1.0-final._MM.7z", "size": 5, "digest": "sha256:" + hashlib.sha256(b"hello").hexdigest(),
                "browser_download_url": "https://github.com/optiscaler/OptiScaler/releases/download/v1.0/Optiscaler_1.0-final._MM.7z"}
        return {"tag_name": "v1.0", "assets": [{"name": "source.zip"}, {**base, **asset}]}

    def test_only_a_stable_release_with_a_checksum_from_the_official_repository(self):
        self.assertEqual(of.parse_release(self.data()).version, "1.0")
        for bad in (self.data(digest=None), self.data(digest="md5:1"), self.data(size=0), self.data(size=1 << 40),
                    self.data(browser_download_url="https://github.com/someone/OptiScaler/releases/download/v1/x.7z"),
                    self.data(name="../OptiScaler.7z"), {**self.data(), "prerelease": True}, {}, []):
            with self.assertRaises(of.Unavailable):
                of.parse_release(bad)

    def test_a_download_that_does_not_match_is_not_kept(self):
        release = of.parse_release(self.data())
        with mock.patch.object(of.http_download, "download", lambda url, dest, *a, **k: dest.write_bytes(b"other")):
            with self.assertRaises(of.Unavailable):
                of.fetch(release)
        self.assertEqual(list(of.cache_dir().iterdir()), [])
        (of.cache_dir() / "Optiscaler_0.9.7z").write_bytes(b"old")
        with mock.patch.object(of.http_download, "download", lambda url, dest, *a, **k: dest.write_bytes(b"hello")) as _d:
            done = of.fetch(release)
        self.assertEqual(list(of.cache_dir().iterdir()), [done])
        with mock.patch.object(of.http_download, "download", side_effect=AssertionError):
            self.assertEqual(of.fetch(release), done)


class ArchiveTests(Case):
    def pack(self, root: Path) -> Path:
        out = self.tmp / "a.7z"
        if shutil.which("bsdtar"):
            subprocess.run(["bsdtar", "-cf", out, "--format=7zip", "-C", root, *(p.name for p in root.iterdir())], check=True)
        elif shutil.which("7z"):
            subprocess.run(["7z", "a", "-snl", out, *(p.name for p in root.iterdir())], cwd=root, check=True,
                           stdout=subprocess.DEVNULL)
        else:
            self.skipTest("no 7z tool")
        return out

    def tools(self):
        for tool in ("bsdtar", "7z"):
            if shutil.which(tool):
                which = shutil.which
                with self.subTest(tool), mock.patch.object(safe_archive.shutil, "which",
                                                           lambda name, tool=tool: which(name) if name == tool else None):
                    yield tool

    def test_unpack(self):
        root = self.release_files()
        archive = self.pack(root)
        for tool in self.tools():
            found = of.unpack(archive, self.tmp / tool)
            self.assertEqual(snapshot(found), snapshot(root))
            self.assertRaises((ValueError, FileExistsError), safe_archive.extract_7z, archive, self.tmp / tool)

    def test_links_and_broken_archives(self):
        root = self.release_files()
        (root / "link").symlink_to("/etc")
        archive = self.pack(root)
        for tool in self.tools():
            with self.assertRaises((ValueError, RuntimeError)):
                safe_archive.extract_7z(archive, self.tmp / tool)
        archive.write_bytes(archive.read_bytes()[:200])
        for tool in self.tools():
            with self.assertRaises((ValueError, RuntimeError)):
                safe_archive.extract_7z(archive, self.tmp / f"{tool}-broken")

    def test_without_a_tool(self):
        with mock.patch.object(safe_archive.shutil, "which", return_value=None):
            self.assertFalse(safe_archive.can_extract_7z())
            with self.assertRaisesRegex(RuntimeError, "bsdtar"):
                safe_archive.extract_7z(self.tmp / "a.7z", self.tmp / "x")

    def test_something_else_in_the_archive(self):
        root = self.tmp / "other"
        root.mkdir()
        (root / "OptiScaler.dll").write_bytes(b"text")
        (root / "OptiScaler.ini").write_text(INI)
        with mock.patch.object(safe_archive, "extract_7z", lambda _a, dest, **_k: shutil.copytree(root, dest)):
            with self.assertRaises(of.Unavailable):
                of.unpack(self.tmp / "a.7z", self.tmp / "x")


class PlanTests(Case):
    def test_the_unreal_folder_comes_first(self):
        engine = self.top / "Engine" / "Binaries" / "Win64"
        engine.mkdir(parents=True)
        (engine / "UE-Win64-Shipping.exe").write_bytes(PE)
        (self.top / "CrashReporter.exe").write_bytes(PE)
        (self.top / "old32.exe").write_bytes(PE.replace(b"\x64\x86", b"\x4c\x01"))
        self.assertEqual(of.exe_folders(self.game), [(self.bin, "Proj-Win64-Shipping.exe"), (self.top, "Start.exe")])

    def test_files_of_the_game_stay(self):
        (self.bin / "DXGI.dll").write_bytes(b"reshade")
        (self.bin / "LibXeSS.dll").write_bytes(b"game")
        self.assertEqual(of.free_names(self.bin)[0], "winmm.dll")
        root = self.release_files()
        with self.assertRaisesRegex(ValueError, "dxgi.dll"):
            of.plan(self.game, root, self.bin, "1", "dxgi.dll")
        plan = of.plan(self.game, root, self.bin, "1", "winmm.dll")
        self.assertEqual(plan.kept, ["libxess.dll"])
        names = [target.name for _s, target in plan.files]
        self.assertEqual(names[-1], "winmm.dll")
        self.assertFalse({"setup_linux.sh", "!! README.txt", "OptiScaler.dll", "libxess.dll"} & set(names))

    def test_refused(self):
        root = self.release_files()
        for folder, proxy in ((self.tmp, "dxgi.dll"), (self.bin, "nvngx.dll")):
            with self.assertRaises(ValueError):
                of.plan(self.game, root, folder, "1", proxy)
        (self.top / "EasyAntiCheat").mkdir()
        with self.assertRaisesRegex(ValueError, "anti-cheat"):
            of.plan(self.game, root, self.bin, "1", "dxgi.dll")
        (self.top / "EasyAntiCheat").rmdir()
        (self.bin / "optiscaler.ini").write_text("")
        with self.assertRaisesRegex(ValueError, "already"):
            of.plan(self.game, root, self.bin, "1", "dxgi.dll")
        (self.bin / "optiscaler.ini").unlink()
        self.game.prefix = None
        with self.assertRaises(ValueError):
            of.plan(self.game, root, self.bin, "1", "dxgi.dll")

    def test_blockers(self):
        self.assertEqual(of.blockers(optiscaler.Status(reasons=[optiscaler.INSTALLED]), self.game, own=True), [])
        self.game.prefix = None
        status = optiscaler.Status(enabled=True, reasons=[optiscaler.ANTI_CHEAT, optiscaler.INSTALLED])
        self.assertEqual(of.blockers(status, self.game),
                         [optiscaler.ANTI_CHEAT, optiscaler.INSTALLED, of.NOT_WINDOWS, of.PROTON_WAY])


class InstallTests(Case):
    def test_install_and_remove_leave_the_folder_as_it_was(self):
        (self.bin / "libxess.dll").write_bytes(b"game")
        before = snapshot(self.top)
        it = self.install()
        self.assertTrue(of.installed("steam:1").complete)
        self.assertEqual((self.bin / "dxgi.dll").read_bytes(), PE)
        self.assertEqual((self.bin / "libxess.dll").read_bytes(), b"game")
        self.assertRaises(ValueError, of.install, of.Plan("steam:1", "G", self.bin, "1", "dxgi.dll", []))
        (self.bin / "OptiScaler.log").write_text("log")
        self.assertEqual(of.remove(it, keep_settings=False), [])
        self.assertEqual(snapshot(self.top), before)
        self.assertIsNone(of.installed("steam:1"))

    def test_edited_settings_go_to_the_next_installation(self):
        before = snapshot(self.top)
        it = self.install()
        (self.bin / "OptiScaler.ini").write_text(INI.replace("Dx12Upscaler=auto", "Dx12Upscaler=fsr31"))
        self.assertEqual(of.changed_settings(it), [self.bin / "OptiScaler.ini"])
        of.remove(it, keep_settings=True)
        self.assertEqual(snapshot(self.top), before)
        it = self.install("1.1")
        self.assertEqual((self.bin / "OptiScaler.ini").read_text(), INI.replace("Dx12Upscaler=auto", "Dx12Upscaler=fsr31"))
        self.assertEqual(of.changed_settings(it), [])
        of.remove(it, keep_settings=False)
        self.install("1.2")
        self.assertEqual((self.bin / "OptiScaler.ini").read_text(), INI)

    def test_files_that_something_else_replaced_are_left(self):
        it = self.install()
        (self.bin / "libxess.dll").write_bytes(b"from a game update")
        (self.bin / "D3D12_Optiscaler" / "mine.txt").write_text("x")
        self.assertEqual(of.remove(it, keep_settings=False), [str(self.bin / "libxess.dll")])
        self.assertTrue((self.bin / "D3D12_Optiscaler" / "mine.txt").exists())
        self.assertFalse((self.bin / "dxgi.dll").exists())

    def test_the_game_was_uninstalled(self):
        it = self.install()
        shutil.rmtree(self.bin / "D3D12_Optiscaler")
        self.assertEqual(of.remove(it, keep_settings=False), [])
        it = self.install("2")
        shutil.rmtree(self.top)
        self.assertEqual(of.remove(it, keep_settings=False), [])
        self.assertIsNone(of.installed("steam:1"))

    def test_an_error_takes_everything_back(self):
        before = snapshot(self.top)
        copy, done = tx.atomic_copy, []

        def fail(src, dst):
            if len(done) == 2:
                raise OSError("disk full")
            done.append(dst)
            copy(src, dst)
        with mock.patch.object(tx, "atomic_copy", fail), self.assertRaisesRegex(OSError, "disk full"):
            self.install()
        self.assertEqual(snapshot(self.top), before)
        self.assertIsNone(of.installed("steam:1"))

    def test_a_killed_installation_is_listed_and_can_be_undone(self):
        before = snapshot(self.top)
        root = self.release_files()
        code = ("import os, sys\nfrom pathlib import Path\nfrom types import SimpleNamespace as N\n"
                "from drstool_core import file_transactions as tx, optiscaler_files as of\n"
                "top, folder, root = map(Path, sys.argv[1:])\ncopy, done = tx.atomic_copy, []\n"
                "def kill(src, dst):\n    if len(done) == 2:\n"
                "        (dst.parent / ('.drstool-' + 'a' * 32 + '.tmp')).write_bytes(b'x')\n        os._exit(9)\n"
                "    done.append(1)\n    copy(src, dst)\ntx.atomic_copy = kill\n"
                "game = N(key='steam:1', name='G', folders=[top], prefix=top)\n"
                "of.install(of.plan(game, root, folder, '1', 'dxgi.dll'))\n")
        run = subprocess.run([sys.executable, "-c", code, self.top, self.bin, root],
                             env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
        self.assertEqual(run.returncode, 9)
        self.assertNotEqual(snapshot(self.top), before)
        entry, = [e for e in recovery_center.inventory(home=self.tmp)["entries"] if e["kind"] == "optiscaler-install"]
        self.assertEqual((entry["state"], entry["target"]), ("prepared", "OptiScaler"))
        it = of.read_record(Path(entry["path"]))
        self.assertFalse(it.complete)
        self.assertEqual(of.remove(it, keep_settings=False), [])
        self.assertEqual(snapshot(self.top), before)

    def test_update(self):
        before = snapshot(self.top)
        old = self.install()
        of.note_override(old, "P", "b")
        (self.bin / "OptiScaler.ini").write_text(INI.replace("Dx11Upscaler=auto", "Dx11Upscaler=xess"))
        plan = of.plan(self.game, self.release_files("new", INI + "New=auto\n"), self.bin, "2.0", "dxgi.dll", replaces=old)
        self.assertEqual(plan.kept, [])
        new = of.replace(old, plan)
        self.assertEqual((new.version, new.in_profile, new.before), ("2.0", "P", "b"))
        self.assertEqual((self.bin / "OptiScaler.ini").read_text(), INI.replace("Dx11Upscaler=auto", "Dx11Upscaler=xess") + "New=auto\n")
        self.assertEqual(json.loads((new.record / "install.json").read_text())["before"], "b")
        of.remove(new, keep_settings=False)
        self.assertEqual(snapshot(self.top), before)


class OverrideTests(unittest.TestCase):
    def test_merge_and_take_back(self):
        for old, new in (("", "dxgi=n,b"), ("winhttp=n,b", "winhttp=n,b;dxgi=n,b"), ("dxgi,d3d11=b;x=", "d3d11=b;x=;dxgi=n,b"),
                         ("DXGI.dll=d", "dxgi=n,b")):
            self.assertEqual(of.set_override(old, "dxgi.dll", of.MODE), new)
            self.assertTrue(of.loads_native(new, "dxgi.dll"))
            self.assertFalse(of.loads_native(old, "dxgi.dll"))
        self.assertEqual(of.set_override("winhttp=n,b;dxgi=n,b", "dxgi.dll", None), "winhttp=n,b")
        self.assertEqual(of.override_mode("dxgi=b;dxgi=n", "dxgi.dll"), "n")
        self.assertIsNone(of.override_mode("dxgi", "dxgi.dll"))
        self.assertEqual(of.override_ops({of.KEY: "dxgi=n,b"}, "dxgi.dll", None)[0]["kind"], "env_unset")
        self.assertEqual(of.override_ops({of.KEY: "dxgi=n,b"}, "dxgi.dll", of.MODE), [])


if __name__ == "__main__":
    unittest.main()
