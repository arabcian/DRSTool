"""Offscreen GUI tests: the whole window starts, every tool page and sync tab is built,
and the new features work end to end against a fake home folder (no network).

Skipped automatically when PySide6 is not installed.

    QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_gui -v
"""

import contextlib
import importlib
import importlib.util
import io
import json
import pkgutil
import os
import shutil
import struct
import sys
import tarfile
import tempfile
import time
import traceback
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HAVE_QT = importlib.util.find_spec("PySide6") is not None


class GuiNamespace:
    """The old tests used one big DRSTool module; the GUI is now the drstool_gui package.
    Attribute reads look the name up in every submodule of the package."""

    def __init__(self):
        import drstool_gui
        names = sorted(i.name for i in pkgutil.iter_modules(drstool_gui.__path__))
        self.modules = [importlib.import_module(f"drstool_gui.{n}") for n in names]

    def __getattr__(self, name):
        for mod in self.modules:
            if name in vars(mod):
                return vars(mod)[name]
        raise AttributeError(name)


@contextlib.contextmanager
def patch_name(ns, name, **kw):
    """mock.patch a function in every module that imported it (each module has its own binding)."""
    with contextlib.ExitStack() as stack:
        hit = [mod for mod in ns.modules if name in vars(mod)]
        assert hit, f"{name} not found in drstool_gui"
        for mod in hit:
            stack.enter_context(mock.patch.object(mod, name, **kw))
        yield

sys.path.insert(0, str(ROOT / "tests"))
from _home import HOME  # noqa: E402 - shared with the other modules that load drstool_gui


def fake_dll(path: Path, ver=(310, 1, 0, 0), extra=b"") -> Path:
    ms, ls = (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3]
    path.parent.mkdir(parents=True, exist_ok=True)
    mz = bytearray(128)
    mz[:2] = b'MZ'
    struct.pack_into('<I', mz, 0x3c, 128)
    pe = b'PE\0\0' + struct.pack('<H', 0x8664) + b'\0' * 18
    path.write_bytes(bytes(mz) + pe + extra + b"\xbd\x04\xef\xfe"
                     + struct.pack("<III", 0x00010000, ms, ls) + b"\0" * 64)
    return path


def pe_bytes(content: bytes = b'', machine: int = 0x8664) -> bytes:
    """Small, PE-signature-valid test fixture (never executed)."""
    mz = bytearray(128)
    mz[:2] = b'MZ'
    struct.pack_into('<I', mz, 0x3c, 128)
    return bytes(mz) + b'PE\0\0' + struct.pack('<H', machine) + b'\0' * 18 + content


def dxvk_dll(path: Path, ver: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pe_bytes(b'DXVK\0' + b'\0' * 20 + f'v{ver}'.encode() + b'\0' * 64,
                              machine=0x14c if 'syswow64' in str(path) else 0x8664))
    return path


def build_fake_home():
    os.environ["HOME"] = str(HOME)
    for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        os.environ.pop(k, None)
    steam = HOME / ".local/share/Steam"
    apps = steam / "steamapps"
    (apps / "appmanifest_42.acf").parent.mkdir(parents=True, exist_ok=True)
    (apps / "appmanifest_42.acf").write_text('"AppState"\n{\n "appid" "42"\n "name" "Cool Game"\n'
                                             ' "installdir" "Cool Game"\n}\n')
    g = apps / "common/Cool Game/bin"
    fake_dll(g / "nvngx_dlss.dll", (310, 1, 0, 0))
    fake_dll(g / "sl.interposer.dll", (2, 7, 0, 0))
    fake_dll(g / "sl.dlss.dll", (2, 7, 0, 0))
    fake_dll(g / "sl.old_plugin.dll", (2, 7, 0, 0))
    (apps / "compatdata/42/pfx/drive_c/windows/system32").mkdir(parents=True)
    acc = steam / "userdata/12345/config"
    acc.mkdir(parents=True)
    (acc / "localconfig.vdf").write_text('"UserLocalConfigStore"\n{\n\t"friends"\n\t{\n\t\t"PersonaName"\t\t"tester"\n'
                                         '\t}\n\t"Software"\n\t{\n\t}\n}\n')
    (steam / "config").mkdir(parents=True)
    (steam / "config/config.vdf").write_text('"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n'
                                             '\t\t\t"Steam"\n\t\t\t{\n\t\t\t}\n\t\t}\n\t}\n}\n')
    ct = steam / "compatibilitytools.d/GE-Proton10-1"
    ct.mkdir(parents=True)
    (ct / "proton").write_text("#!/bin/sh\n")
    (ct / "compatibilitytool.vdf").write_text('"compatibilitytools"\n{\n "compat_tools"\n {\n  "GE-Proton10-1"\n'
                                              '  {\n   "display_name" "GE-Proton10-1"\n  }\n }\n}\n')
    # Lutris game with its own Wine prefix (DXVK 2.3 inside)
    lut = HOME / ".local/share/lutris/games"
    lut.mkdir(parents=True)
    pfx = HOME / "Games/rpg/prefix"
    for d in ("system32", "syswow64"):
        (pfx / "drive_c/windows" / d).mkdir(parents=True)
    for n in ("d3d11", "dxgi"):
        dxvk_dll(pfx / f"drive_c/windows/system32/{n}.dll", "2.3")
        dxvk_dll(pfx / f"drive_c/windows/syswow64/{n}.dll", "2.3")
    exe = HOME / "Games/rpg/game/rpg.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    fake_dll(exe.parent / "nvngx_dlssg.dll", (310, 1, 0, 0))
    (HOME / "Games/rpg/game/EasyAntiCheat").mkdir()
    (lut / "rpg-1.yml").write_text(f"game:\n  exe: {exe}\n  prefix: {pfx}\nsystem: {{}}\n")
    # NGX builds already in DRSTool's cache → no download
    cache = HOME / ".cache/drstool/dll-manager/ngx"
    fake_dll(cache / "dlss/310.4.0/nvngx_dlss.dll", (310, 4, 0, 0))
    fake_dll(cache / "dlssg/310.4.0/nvngx_dlssg.dll", (310, 4, 0, 0))
    fake_dll(cache / "sl_sdk_0/2.9.0/sl.interposer.dll", (2, 9, 0, 0))
    fake_dll(cache / "sl_sdk_0/2.9.0/sl.dlss.dll", (2, 9, 0, 0))
    # DXVK release archive already in the Prefix Doctor cache
    pdc = HOME / ".cache/drstool/prefix-doctor/v2.6"
    pdc.mkdir(parents=True)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for arch in ("x64", "x32"):
            for n in ("d3d11", "dxgi", "d3d9", "d3d10core", "d3d8"):
                data = pe_bytes(b'DXVK\0' + b'\0' * 20 + b'v2.6\0' + b'\0' * 64,
                                machine=0x8664 if arch == 'x64' else 0x14c)
                ti = tarfile.TarInfo(f"dxvk-2.6/{arch}/{n}.dll")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
    (pdc / "dxvk-2.6.tar.gz").write_bytes(buf.getvalue())
    import hashlib
    (pdc / 'dxvk-2.6.tar.gz.drstool.json').write_text(json.dumps({
        'url': 'https://invalid.example/never-used',
        'sha256': hashlib.sha256(buf.getvalue()).hexdigest(),
        'checked_at': int(time.time()), 'size': len(buf.getvalue())}))
    for feat, ver in [('dlss', '310.4.0'), ('dlssg', '310.4.0'), ('sl_sdk_0', '2.9.0')]:
        d = cache / feat / ver
        fhash = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in d.glob('*.dll')}
        (d / f'.drstool-ngx-{feat}-{ver}.json').write_text(json.dumps({
            'feature': feat, 'version': ver, 'files': fhash, 'verified_sidecar': True}))
    return pfx, exe


_PDB_TIERS = {"42": "gold", "777": "silver", "999": "borked"}


def _fake_hints(appid, use_cache=True):
    """Stands in for the ProtonDB / PCGamingWiki network lookup."""
    import drstool_gui.game_hints as gh
    tier = _PDB_TIERS.get(str(appid), "")
    pd = {"tier": tier, "trendingTier": tier, "bestReportedTier": tier, "total": 9, "confidence": "good"} \
        if tier else None
    return {"v": gh._HINT_CACHE_VER, "appid": str(appid), "ts": time.time(), "protondb": pd, "pcgw": None,
            "reports": None, "errors": [] if tier else ["ProtonDB: 404"]}


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class DriftCatalogTests(unittest.TestCase):
    """User catalog, fork analysis and drift worker. No network: fetches are mocked."""

    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        cls._tmp = tempfile.TemporaryDirectory(prefix="drstool-uc-")
        cls._xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = str(Path(cls._tmp.name) / "cfg")
        cls.m = GuiNamespace()

    @classmethod
    def tearDownClass(cls):
        if cls._xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = cls._xdg
        cls._tmp.cleanup()

    def setUp(self):                     # the catalog lists are shared with every other test: put them back
        m = self.m
        self._vk = next(e for e in m.VKD3D_ENV_VARS if e.name == "VKD3D_CONFIG")
        self._snap = (list(m.ALL_ENV_VARS), dict(m._ENV_BY_NAME), list(self._vk.options),
                      dict(m.VKD3D_CONFIG_DESCS), [(t, list(l)) for t, l in m.VKD3D_FLAG_GROUPS],
                      list(m.DXVK_CONFIG_KEYS), list(m.DXVK_CONFIG_KEY_NAMES),
                      [(t, list(l)) for t, l in m.DXVK_KEY_GROUPS], list(m.GAMESCOPE_FLAGS),
                      list(m.ALL_SETTINGS), dict(m._SETTING_BY_ID), dict(m._SETTING_BY_INT),
                      list(m.DRIFT_SOURCES), set(m.USER_CATALOG_KEYS))

    def tearDown(self):
        m, s = self.m, self._snap
        m.ALL_ENV_VARS[:] = s[0]
        m._ENV_BY_NAME.clear(); m._ENV_BY_NAME.update(s[1])
        self._vk.options[:] = s[2]
        m.VKD3D_CONFIG_DESCS.clear(); m.VKD3D_CONFIG_DESCS.update(s[3])
        m.VKD3D_FLAG_GROUPS[:] = s[4]
        m.DXVK_CONFIG_KEYS[:] = s[5]
        m.DXVK_CONFIG_KEY_NAMES[:] = s[6]
        m.DXVK_KEY_GROUPS[:] = s[7]
        m.GAMESCOPE_FLAGS[:] = s[8]
        m.ALL_SETTINGS[:] = s[9]
        m._SETTING_BY_ID.clear(); m._SETTING_BY_ID.update(s[10])
        m._SETTING_BY_INT.clear(); m._SETTING_BY_INT.update(s[11])
        m.DRIFT_SOURCES[:] = s[12]
        m.USER_CATALOG_KEYS.clear(); m.USER_CATALOG_KEYS.update(s[13])

    def cat_file(self):
        return self.m.user_catalog_path()

    # ── load / apply ────────────────────────────────────────────────────────
    def test_load_missing_and_corrupt(self):
        m, p = self.m, self.cat_file()
        self.assertFalse(p.exists())
        self.assertEqual(m.load_user_catalog()["env_vars"], [])
        p.parent.mkdir(parents=True, exist_ok=True)
        for junk in ("{not json", "[1, 2]", '{"env_vars": "x", "vkd3d_flags": [1, {"name": "a"}]}'):
            p.write_text(junk)
            d = m.load_user_catalog()
            self.assertEqual(d["env_vars"], [])
        self.assertEqual(d["vkd3d_flags"], [{"name": "a"}])
        p.unlink()

    def test_save_roundtrip(self):
        m = self.m
        d = m.load_user_catalog()
        d["env_vars"].append({"name": "X_ROUNDTRIP"})
        m.save_user_catalog(d)
        self.assertEqual(m.load_user_catalog()["env_vars"], [{"name": "X_ROUNDTRIP"}])
        self.cat_file().unlink()

    def test_apply_all_targets(self):
        m = self.m
        vk = self._vk
        data = {
            "env_vars": [{"name": "UC_TEST_ENV", "cat": "DXVK Forks", "vtype": "enum", "options": ["1"], "desc": "d"},
                         {"name": "DXVK_HUD"}],                              # built-in → skipped
            "vkd3d_flags": [{"name": "uc_flag", "desc": "vk desc", "group": "🔦 Raytracing (DXR)"}],
            "dxvk_conf_keys": [{"key": "ddraw.ucKey", "kind": "enum", "opt": ["True", "False"], "desc": "k",
                                "group": "🗿 DirectDraw (d7vk/Sarek)"},
                               {"key": "ddraw.bad", "kind": "enum", "opt": []}],  # invalid → skipped
            "gamescope_flags": [{"name": "Uc Flag", "flag": "--uc-flag", "cat": "Debug", "kind": "toggle", "desc": "g"}],
            "drs_settings": [{"id": "0xDEAD0001", "name": "UC SETTING", "cat": "Misc", "type": "enum", "default": "0x0",
                              "desc": "s", "values": [["Off", "0x0"], ["On", "0x1"]]},
                             {"id": "nope"}],
            "sources": [{"key": "uc-src", "title": "UcFork", "host": "gitlab", "repo": "a/b", "base": "vkd3d"}],
        }
        notes = m.apply_user_catalog(data)
        self.assertEqual(len(notes), 3, notes)                                # DXVK_HUD, bad conf, bad drs id
        ev = m._ENV_BY_NAME["UC_TEST_ENV"]
        self.assertIn(ev, m.ALL_ENV_VARS)
        self.assertEqual(ev.options, ["1"])
        self.assertIn("uc_flag", vk.options)
        self.assertEqual(m.VKD3D_CONFIG_DESCS["uc_flag"], "vk desc")
        groups = dict(m.grouped_names(m.VKD3D_FLAG_GROUPS, vk.options))
        self.assertIn("uc_flag", groups["🔦 Raytracing (DXR)"])
        self.assertIn("ddraw.ucKey", m.DXVK_CONFIG_KEY_NAMES)
        self.assertNotIn("ddraw.bad", m.DXVK_CONFIG_KEY_NAMES)
        self.assertIn("ddraw.ucKey", dict(m.grouped_names(m.DXVK_KEY_GROUPS, m.DXVK_CONFIG_KEY_NAMES))["🗿 DirectDraw (d7vk/Sarek)"])
        self.assertTrue(any(g.flag == "--uc-flag" for g in m.GAMESCOPE_FLAGS))
        st = m._SETTING_BY_ID["0XDEAD0001"]
        self.assertIs(m._SETTING_BY_INT[0xDEAD0001], st)
        self.assertIn(st, m.ALL_SETTINGS)
        self.assertEqual([v.val for v in st.values], ["0x0", "0x1"])
        self.assertEqual(next(s for s in m.DRIFT_SOURCES if s["key"] == "uc-src")["base"], "vkd3d")
        # the next drift scan sees them as catalogued
        cat = m._drift_catalog()
        self.assertIn("UC_TEST_ENV", cat["env_all"])
        self.assertIn("uc_flag", cat["vkd3d_flags"])
        self.assertIn("ddraw.ucKey", cat["conf_keys"])
        self.assertIn("uc-flag", cat["gs_flags"])
        self.assertIn("0XDEAD0001", cat["drs_ids"])
        self.assertIn("env:UC_TEST_ENV", m.USER_CATALOG_KEYS)

    def test_form_record_roundtrip_and_validate(self):
        m = self.m
        f = m._uc_form("drs", {"id": "0xAB", "name": "N", "type": "enum", "values": [["A", "0x1"]]})
        f["name"] = "0x0000ABCD"
        rec = m._uc_record(f)
        self.assertEqual((rec["id"], rec["values"]), ("0x0000ABCD", [["A", "0x1"]]))
        self.assertEqual(m._uc_validate(f), "")
        self.assertIn("8 hex", m._uc_validate(dict(f, name="0x12")))
        self.assertIn("option", m._uc_validate(dict(f, options=[])))
        self.assertIn("Label=", m._uc_validate(dict(f, options=["x"])))
        self.assertIn("empty", m._uc_validate(dict(f, name=" ")))
        self.assertIn("already", m._uc_validate({"target": "env", "name": "DXVK_HUD", "type": "string", "options": []},
                                                 m._drift_catalog()))
        self.assertEqual(json.loads(m._uc_as_json("drs", rec))["values"], [{"name": "A", "val": "0x1"}])
        d = {}
        self.assertTrue(m._uc_add(d, "env", {"name": "A"}))
        self.assertFalse(m._uc_add(d, "env", {"name": "a", "desc": "x"}))      # same key → replaced
        self.assertEqual(d["env_vars"], [{"name": "a", "desc": "x"}])
        self.assertEqual(m._uc_merge(d, {"env_vars": [{"name": "A"}, {"name": "B"}, "junk"]}), 1)

    # ── sources / urls ──────────────────────────────────────────────────────
    def test_raw_url_and_patch_lines(self):
        m = self.m
        up = {"repo": "o/r", "ref": "master"}
        self.assertEqual(m._drift_raw_url(up, "master", "a/b"), "https://raw.githubusercontent.com/o/r/master/a/b")
        fork = {"repo": "o/r", "ref": None}
        self.assertEqual(m._drift_raw_url(fork, "feat/x", "a"), "https://raw.githubusercontent.com/o/r/refs/heads/feat/x/a")
        gl = {"repo": "Ph/dx", "host": "gitlab", "ref": None}
        self.assertEqual(m._drift_raw_url(gl, "main", "p/a.patch"), "https://gitlab.com/Ph/dx/-/raw/main/p/a.patch")
        self.assertEqual(m._drift_patch_added_lines("--- a\n+++ b\n+x\n y\n-z\n+\"DXVK_ASYNC\"\n"), 'x\n"DXVK_ASYNC"')

    def test_builtin_fork_sources(self):
        srcs = {s["key"]: s for s in self.m.DRIFT_SOURCES}
        for k in ("dxvk-ll", "dxvk-gplall", "dxvk-sarek", "d7vk", "vkd3d-ll", "dxvk-gplasync", "proton-ge", "proton-cachyos",
                  "proton-wineland"):
            self.assertEqual(srcs[k]["kind"], "fork")
            self.assertIsNone(srcs[k]["ref"])                                   # never a pinned branch
            self.assertIn(srcs[k]["base"], srcs)
        self.assertEqual(srcs["dxvk"]["ref"], "master")                         # upstream untouched

    def test_resolve_ref_and_discover(self):
        m = self.m
        store = {}

        class QS:
            def __init__(self, *a): pass
            def value(self, k, d=None): return store.get(k, d)
            def setValue(self, k, v): store[k] = v

        src = dict(next(s for s in m.DRIFT_SOURCES if s["key"] == "dxvk-sarek"), discover=["src/dxvk/framepacer/*"])
        with patch_name(m, "QSettings", new=QS), \
                mock.patch.object(sys.modules["drstool_gui.upstream_drift"], "_drift_fetch_json",
                                   return_value=({"default_branch": "feat/x"}, "", None)) as fj:
            self.assertEqual(m._drift_resolve_ref(src), ("feat/x", ""))
            self.assertEqual(m._drift_resolve_ref(src), ("feat/x", ""))        # cached: one API call only
            self.assertEqual(fj.call_count, 1)
        store.clear()
        with patch_name(m, "QSettings", new=QS), \
                patch_name(m, "_drift_fetch_json", return_value=(None, "API rate limit (HTTP 403)", None)):
            ref, note = m._drift_resolve_ref(src)
            self.assertEqual(ref, "main")                                       # ref_fallback
            self.assertIn("403", note)
        tree = {"tree": [{"path": "src/dxvk/framepacer/a.cpp", "type": "blob"},
                         {"path": "src/dxvk/other.cpp", "type": "blob"},
                         {"path": "src/dxvk/framepacer", "type": "tree"}]}
        with patch_name(m, "_drift_fetch_json", return_value=(tree, "", None)):
            self.assertEqual(m._drift_discover(src, "main")[0], ["src/dxvk/framepacer/a.cpp"])
        with patch_name(m, "_drift_fetch_json", return_value=(None, "API rate limit (HTTP 403)", None)):
            self.assertEqual(m._drift_discover(src, "main"), ([], "API rate limit (HTTP 403)"))

    def test_fetch_json_rate_limit(self):
        m = self.m
        err = m.urllib.error.HTTPError("u", 403, "rate", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            data, note, _h = m._drift_fetch_json("https://api.github.com/x")
        self.assertIsNone(data)
        self.assertIn("rate limit", note)

    # ── fork analysis ───────────────────────────────────────────────────────
    def test_fork_delta_sarek_like(self):
        m = self.m
        sarek = next(s for s in m.DRIFT_SOURCES if s["key"] == "dxvk-sarek")
        base = next(s for s in m.DRIFT_SOURCES if s["key"] == "dxvk")
        cat = m._drift_catalog()
        base_files = {"src/dxvk/dxvk_options.cpp": 'x("dxvk.upstreamNew")\n'}
        fork_files = {"src/dxvk/dxvk_options.cpp": 'x("dxvk.upstreamNew")\nx("dxvk.forkOnlyKey")\n',
                      "src/ddraw/ddraw_options.cpp": '\nx("ddraw.forkDd")\n',
                      "README.md": "`DXVK_FORK_ONLY_ENV` and DXVK_HUD\n"}
        brows = m._drift_analyse(base, base_files, cat)
        frows = m._drift_analyse(sarek, fork_files, cat)
        rows = m._drift_fork_delta(sarek, fork_files, frows, brows, cat)
        fork = {(r["kind"], r["name"]) for r in rows if r["status"] == "fork"}
        self.assertEqual(fork, {("dxvk.conf key", "dxvk.forkOnlyKey"), ("dxvk.conf key", "ddraw.forkDd"),
                                ("env var", "DXVK_FORK_ONLY_ENV")})
        self.assertTrue(all(r["base"] == "dxvk" for r in rows if r["status"] == "fork"))
        gone = {(r["kind"], r["name"]) for r in rows if r["status"] == "gone"}
        self.assertIn(("env var", "DXVK_FRAME_PACE"), gone)                     # tagged for DXVK-Sarek, absent here
        self.assertFalse([g for g in gone if g[0] != "env var"])               # never "gone" relative to upstream
        m._drift_attach_ctx(rows, fork_files, sarek, "main")
        r = next(r for r in rows if r["name"] == "ddraw.forkDd")
        self.assertIn("ddraw.forkDd", r["ctx"]["text"])
        self.assertEqual(r["blob_url"], "https://github.com/pythonlover02/DXVK-Sarek/blob/main/src/ddraw/ddraw_options.cpp#L2")

    def test_worker_urls_fallback_and_patches(self):
        m = self.m
        gp = dict(next(s for s in m.DRIFT_SOURCES if s["key"] == "dxvk-gplasync"))
        urls = []

        def fetch(url, timeout=25.0):
            urls.append(url)
            if url.endswith("/dxvk.conf"):
                return "# dxvk.baseKey = 1\n"
            if url.endswith("a.patch"):
                return '--- a\n+++ b\n+  "DXVK_PATCH_ONLY_ENV"\n+  x("dxvk.enableAsyncPatch")\n'
            return None

        got = {}
        w = m._DriftWorker([gp], m._drift_catalog())
        w.done.connect(lambda rows, notes: got.update(rows=rows, notes=notes))
        tree = [{"path": "patches/a.patch", "type": "blob"}]
        calls = iter([({"default_branch": "feat/x"}, "", None), (tree, "", {})])
        with patch_name(m, "_drift_fetch", new=fetch), \
                patch_name(m, "_drift_fetch_json", new=lambda *a, **k: next(calls)), \
                patch_name(m, "QSettings", new=type("QS", (), {"__init__": lambda s, *a: None,
                                                               "value": lambda s, k, d=None: d,
                                                               "setValue": lambda s, k, v: None})):
            w.run()
        self.assertIn("https://gitlab.com/Ph42oN/dxvk-gplasync/-/raw/feat/x/patches/a.patch", urls)
        self.assertIn("https://gitlab.com/Ph42oN/dxvk-gplasync/-/raw/feat/x/dxvk.conf", urls)
        names = {r["name"]: r["status"] for r in got["rows"]}
        self.assertEqual(names.get("dxvk.enableAsyncPatch"), "fork")
        self.assertEqual(names.get("DXVK_PATCH_ONLY_ENV"), "fork")
        self.assertNotIn("DXVK_ASYNC", names)                                  # catalogued already
        self.assertNotIn("dxvk.baseKey", names)                                 # base-only: upstream's job

    def test_worker_network_error_is_a_note(self):
        m = self.m
        gp = next(s for s in m.DRIFT_SOURCES if s["key"] == "d7vk")
        got = {}
        w = m._DriftWorker([gp], m._drift_catalog())
        w.done.connect(lambda rows, notes: got.update(rows=rows, notes=notes))
        with patch_name(m, "_drift_fetch", side_effect=OSError("boom")), \
                patch_name(m, "_drift_fetch_json", return_value=(None, "API rate limit (HTTP 403)", None)):
            w.run()
        self.assertEqual(got["rows"], [])
        self.assertTrue(any("network error" in n for n in got["notes"]))

    def test_drs_header_ids_with_lowercase_names(self):
        # SET_POWER_THROTTLE_FOR_PCIe_COMPLIANCE_ID: the lowercase "e" made every scan report it as "gone".
        m = self.m
        src = next(s for s in m.DRIFT_SOURCES if s["key"] == "nvapi-hdr")
        hdr = ("enum ESetting {\n    OGL_AA_LINE_GAMMA_ID = 0x2089BF6C,\n"
               "    SET_POWER_THROTTLE_FOR_PCIe_COMPLIANCE_ID     = 0x00AE785C,\n};\n")
        rows = m._drift_analyse(src, {"NvApiDriverSettings.h": hdr}, m._drift_catalog())
        gone = [r["name"] for r in rows if r["status"] == "gone"]
        self.assertTrue(gone)              # two-ID header: the rest of the catalog is "gone", so the check ran
        self.assertFalse([n for n in gone if n.startswith("0x00AE785C")])

    def test_vkd3d_plain_flags_are_internal(self):
        m = self.m
        src = next(s for s in m.DRIFT_SOURCES if s["key"] == "vkd3d")
        decl = ('VKD3D_DECL_CONFIG("uc_public", UC_PUBLIC)\nVKD3D_DECL_CONFIG_PLAIN(UC_INTERNAL)\n'
                'VKD3D_DECL_CONFIG_PLAIN(UC_HAND_LISTED)\n')
        dev = ('static const struct o t[] = {\n#include "config_flag_decl.h"\n'
               '    {"uc_hand_listed", VKD3D_CONFIG_FLAG_INIT_STATIC(.UC_HAND_LISTED = 1)},\n};\n')
        rel = "include/private/config_flag_decl.h"

        def new_flags(files):
            rows = m._drift_analyse(src, files, m._drift_catalog())
            return {r["name"]: r["where"] for r in rows if r["kind"] == "VKD3D_CONFIG flag" and r["status"] == "new"}

        got = new_flags({rel: decl, "libs/vkd3d/device.c": dev})
        self.assertEqual(sorted(got), ["uc_hand_listed", "uc_public"])          # uc_internal: no config string
        self.assertNotIn("internal", got["uc_hand_listed"])
        got = new_flags({rel: decl})                                             # device.c missing: cannot tell
        self.assertIn("may be internal", got["uc_internal"])

    def test_guess(self):
        m = self.m
        conf = {"src": "DXVK", "kind": "dxvk.conf key", "name": "dxvk.latencySleep", "status": "new",
                "ctx": {"rel": "dxvk.conf", "line": 4, "text":
                        "\n# Enables foo.\n# Supported values: True, False, Auto\n# dxvk.latencySleep = Auto\n\n"}}
        g = m._drift_guess(conf)
        self.assertEqual((g["target"], g["type"], g["options"], g["default"]), ("conf", "enum", ["True", "False", "Auto"], "Auto"))
        self.assertEqual(g["desc"], "Enables foo. Supported values: True, False, Auto")
        self.assertEqual(g["group"], "⏱ Frame pacing & latency")
        cpp = {"src": "DXVK-Sarek", "kind": "dxvk.conf key", "name": "ddraw.forceProxy", "status": "fork", "fork_cat": "DXVK Forks",
               "ctx": {"rel": "src/ddraw/ddraw_options.cpp", "line": 9,
                       "text": 'this->x = config.getOption<bool>("ddraw.forceProxy", false);'}}
        g = m._drift_guess(cpp)
        self.assertEqual((g["type"], g["options"], g["default"], g["group"]), ("enum", ["True", "False"], "False", "🗿 DirectDraw (d7vk/Sarek)"))
        self.assertTrue(g["desc"].startswith("[DXVK-Sarek] "))
        env = {"src": "Proton-GE", "kind": "env var", "name": "PROTON_USE_HDR", "status": "fork", "fork_cat": "Proton",
               "ctx": {"rel": "README.md", "line": 3, "text": "- `PROTON_USE_HDR` - Enable HDR.\n"}}
        g = m._drift_guess(env)
        self.assertEqual((g["cat"], g["desc"]), ("Proton", "[Proton-GE] PROTON_USE_HDR - Enable HDR."))
        vk = {"src": "vkd3d-proton", "kind": "VKD3D_CONFIG flag", "name": "pacer_debug", "status": "new",
              "ctx": {"rel": "README.md", "line": 1, "text": "- `pacer_debug`: Log pacing.\n"}}
        self.assertEqual(m._drift_guess(vk)["desc"], "Log pacing.")
        drs = {"src": "NVAPI header", "kind": "DRS setting", "name": "0x1234ABCD  FOO_BAR", "status": "new"}
        g = m._drift_guess(drs)
        self.assertEqual((g["name"], g["label"], g["type"]), ("0x1234ABCD", "FOO_BAR", "hex"))


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        cls.pfx, cls.exe = build_fake_home()
        m = GuiNamespace()      # imports the package after the fake home is in place
        cls.m = m
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        m.apply_theme(cls.app)
        cls.errors = []
        sys.excepthook = lambda *a: cls.errors.append("".join(traceback.format_exception(*a)))
        import drstool_gui.game_hints as gh
        cls._hint_patches = [mock.patch.object(gh, "fetch_game_hints", _fake_hints),
                             mock.patch.object(gh, "steam_appid_search", return_value=[])]
        for pt in cls._hint_patches:
            pt.start()
        cls.win = m.MainWindow()
        cls.win.resize(1400, 900)
        cls.win.show()
        cls.pump()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        for pt in cls._hint_patches:
            pt.stop()
        cls.pump()

    @classmethod
    def pump(cls, n=5):
        for _ in range(n):
            cls.app.processEvents()

    # Regression coverage for the Sol UI/performance handoff.
    def test_sol_handoff_profile_history_share(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit, QMessageBox
        from drstool_core.share_code import unpack
        w = self.win
        sm = w.settings_manager
        key = "DXVK_LOG_PATH"
        sm.save_profile("SolB", {})
        sm.save_profile("SolA", {key: "old"})
        w.load_profile_by_name("SolA", confirm_unsaved=False)
        w.navigate_to(dict(kind="env", key=key))
        QTest.qWait(600)

        def enter(value):
            edit = next(x for x in w._env_editor.findChildren(QLineEdit) if x.isVisible())
            edit.selectAll()
            QTest.keyClicks(edit, value)

        try:
            enter("new")
            w.copy_share_code()
            self.assertEqual(unpack(self.app.clipboard().text())["profile"]["env_vars"][key], "new")
            enter("third")
            w.undo()
            w.redo()
            self.assertEqual(w._env_widget.get_value(key), "third")
            enter("fourth")
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
                self.assertFalse(w.load_profile_by_name("SolB"))
            self.assertEqual(sm.get_current_profile(), "SolA")
            self.assertEqual(w._env_widget.get_value(key), "fourth")
        finally:
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
                w.load_profile_by_name("SolA", confirm_unsaved=False)

    def test_sol_handoff_profile_switch_paths_and_failed_save(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit, QMessageBox
        w = self.win
        sm, k = w.settings_manager, "DXVK_LOG_PATH"
        sm.save_profile("SolSwitchB", {})
        sm.save_profile("SolSwitchA", {k: "original"})
        w.load_profile_by_name("SolSwitchA", confirm_unsaved=False)

        def enter(text):
            w.navigate_to(dict(kind="env", key=k))
            ed = next(x for x in w._env_editor.findChildren(QLineEdit) if x.isVisible())
            ed.selectAll()
            QTest.keyClicks(ed, text)

        try:
            for delay, source in ((0, "menu"), (150, "list"), (250, "palette"), (600, "menu")):
                with self.subTest(delay=delay, source=source):
                    text = f"edit-{delay}"
                    enter(text)
                    QTest.qWait(delay)
                    self.assertTrue(w._dirty)
                    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as ask:
                        if source == "menu":
                            menu = w._build_profile_menu()
                            next(a for a in menu.actions() if a.text() == "SolSwitchB").trigger()
                            menu.deleteLater()
                        elif source == "list":
                            w._profiles_widget._load("SolSwitchB")
                        else:
                            w.navigate_to(dict(kind="profile", key="SolSwitchB"))
                        ask.assert_called_once()
                    self.assertEqual(sm.get_current_profile(), "SolSwitchA")
                    self.assertEqual(w._env_widget.get_value(k), text)

            enter("failed-save")
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Save), \
                    mock.patch.object(sm, "_save_profiles", return_value=False):
                self.assertFalse(w.load_profile_by_name("SolSwitchB"))
            self.assertEqual(sm.get_current_profile(), "SolSwitchA")
            self.assertEqual(w._env_widget.get_value(k), "failed-save")
            self.assertEqual(sm.get_profile("SolSwitchA")["env_vars"][k], "original")

            enter("saved-to-A")
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
                self.assertTrue(w.load_profile_by_name("SolSwitchB"))
            self.assertEqual(sm.get_profile("SolSwitchA")["env_vars"][k], "saved-to-A")
            self.assertNotIn(k, sm.get_profile("SolSwitchB")["env_vars"])
            w.undo()
            self.assertEqual(w._env_widget.get_value(k), "saved-to-A")
        finally:
            w.load_profile_by_name("SolSwitchA", confirm_unsaved=False)

    def test_sol_handoff_filters_and_events(self):
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        w = self.win
        e, d, s = w._env_widget, w._settings_list, w._search
        sm = w.settings_manager
        key = "DXVK_LOG_PATH"
        try:
            w.navigate_to(dict(kind="env", key=key))
            e.set_value(key, "zzqq888")
            s.setText("zzqq888")
            QTest.qWait(220)
            self.assertIn(key, e._visible)
            e.set_value(key, "other")
            QTest.qWait(350)
            self.assertNotIn(key, e._visible)
            e.set_value(key, "zzqq888")
            QTest.qWait(350)
            self.assertIn(key, e._visible)
            w._clear_search()
            w._gamescope._enable_chk.setChecked(True)
            w._chip_set.setChecked(True)
            self.assertIn(e.GAMESCOPE_KEY, e._visible)
            w._gamescope._enable_chk.setChecked(False)
            QTest.qWait(350)
            self.assertNotIn(e.GAMESCOPE_KEY, e._visible)
            w._chip_set.setChecked(False)
            for tab, lw, editor, method in ((w.TAB_ENV, e, w._env_editor, "set_var"),
                                            (w.TAB_DRS, d, w._setting_editor, "set_setting")):
                w._switch_tab(tab)
                self.pump()
                lw.setCurrentRow(1)
                with mock.patch.object(editor, method, wraps=getattr(editor, method)) as opened:
                    for row in (2, 3, 2, 2):
                        QTest.mouseClick(lw.viewport(), Qt.LeftButton,
                                         pos=lw.visualItemRect(lw.item(row)).center())
                        self.pump()
                    self.assertEqual(opened.call_count, 4)
                s.setText("dxvk")
                QTest.qWait(220)
                with mock.patch.object(lw, "populate", wraps=lw.populate) as populated:
                    w._clear_search()
                    QTest.qWait(250)
                    self.assertEqual(populated.call_count, 1)
                    populated.reset_mock()
                    for _ in range(20):
                        w._switch_tab(tab)
                    self.assertEqual(populated.call_count, 0)
            sid = "0x2089BF6C"
            sm.set_setting(sid, "0xBA9876")
            s.setText("BA9876")
            QTest.qWait(220)
            self.assertIn(sid, d._visible)
            sm.remove_setting(sid)
            QTest.qWait(350)
            self.assertNotIn(sid, d._visible)
        finally:
            w._chip_set.setChecked(False)
            w._clear_search()
            e.clear_value(key)
            sm.remove_setting("0x2089BF6C")
            w._set_dirty(False)

    def test_turkish_help_and_widget_chrome(self):
        from drstool_gui.cli import _cli_parse
        from drstool_gui.logs import LogViewerWidget
        from drstool_gui.winetricks_dialog import WinetricksDialog

        with mock.patch.dict(os.environ, {"DRSTOOL_LANG": "tr"}):
            dialog = WinetricksDialog(self.pfx, "Test Game")
            self.assertEqual(dialog.windowTitle(), "Windows kitaplıkları — Test Game")
            self.assertIn("Oyunlar için önerilenler", dialog._view.itemText(0))
            self.assertEqual(dialog._tree.headerItem().text(0), "Kitaplık")
            logs = LogViewerWidget()
            logs._scan_logs()
            self.assertEqual(logs._combo.itemText(0), "Günlük seç…")
            self.assertEqual(logs._rules.horizontalHeaderItem(2).text(), "İpucu")
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed), self.assertRaises(SystemExit) as stopped:
                _cli_parse(["--help"])
            self.assertEqual(stopped.exception.code, 0)
            self.assertIn("kullanım: drstool", printed.getvalue())
            self.assertIn("kayıtlı profilleri listele", printed.getvalue())
            self.assertIn("--list-profiles", printed.getvalue())

    def test_env_sidebar_filter_discards_deleted_items(self):
        from drstool_gui.env_widgets import EnvVarsWidget
        from PySide6.QtCore import Qt

        env = EnvVarsWidget(self.win.settings_manager)
        env.set_value("DXVK_LOG_LEVEL", "warn")
        env.setCurrentItem(env._visible["DXVK_LOG_LEVEL"][0])
        env.populate("DXVK_LOG_LEVEL")
        self.assertEqual(env.currentItem().data(Qt.UserRole), "DXVK_LOG_LEVEL")
        env.populate("no matching environment variable")
        self.assertIsNone(env.currentItem())
        env.clear_value("DXVK_LOG_LEVEL")
        env.set_gamescope_enabled(True)
        env.populate()
        self.assertNotEqual(env.count(), 0)

    def test_dxvk_config_combo_fills_and_preserves_current_value(self):
        from drstool_gui.env_widgets import _LazyCombo

        combo = _LazyCombo(["True", "False"], "False")
        combo._fill()
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ["", "True", "False"])
        self.assertEqual(combo.currentText(), "False")

    def test_sidebar_value_updates_only_changed_rows_and_counts(self):
        from drstool_gui.catalog_data import ALL_SETTINGS
        from drstool_gui.env_widgets import EnvVarsWidget
        from drstool_gui.settings_list import SettingsListWidget
        from drstool_gui.widgets import ROLE_COUNT, ROLE_SET, ROLE_VALUE

        settings = SettingsListWidget()
        rows = ALL_SETTINGS[:2]
        settings.populate(rows, {})
        sid = rows[0].id
        item, header = settings._visible[sid]
        changes = mock.Mock()
        settings.model().dataChanged.connect(changes)
        settings.refresh_colors({sid: "1"})
        self.assertTrue(item.data(ROLE_SET))
        self.assertEqual(header.data(ROLE_COUNT), 1)
        self.assertLessEqual(changes.call_count, 3)
        changes.reset_mock()
        settings.refresh_colors({sid: "1"})
        changes.assert_not_called()
        settings.refresh_colors({})
        self.assertEqual(header.data(ROLE_COUNT), 0)

        env = EnvVarsWidget(self.win.settings_manager)
        env.set_value("DXVK_LOG_LEVEL", "warn")
        env.populate("DXVK_LOG_LEVEL")
        item, header = env._visible["DXVK_LOG_LEVEL"]
        env.set_value("DXVK_LOG_LEVEL", "debug")
        self.assertEqual(item.data(ROLE_VALUE), "debug")
        self.assertEqual(header.data(ROLE_COUNT), 1)
        env.reset_all_values()
        self.assertFalse(item.data(ROLE_SET))
        self.assertEqual(header.data(ROLE_COUNT), 0)
        env.populate()
        item, header = env._visible[env.GAMESCOPE_KEY]
        env.set_gamescope_enabled(True)
        self.assertTrue(item.data(ROLE_SET))
        self.assertEqual(header.data(ROLE_COUNT), 1)
        env.set_gamescope_enabled(False)
        self.assertEqual(header.data(ROLE_COUNT), 0)

    def wait_for(self, cond, timeout=30):
        t0 = time.time()
        while not cond():
            self.pump(1)
            time.sleep(0.01)
            if time.time() - t0 > timeout:
                self.fail("timed out")

    def test_mangohud_custom_indicator_order_round_trips(self):
        from PySide6.QtCore import QModelIndex
        from drstool_gui import overlay_builders as overlays

        builder = overlays.MangoHudBuilder()
        self.addCleanup(builder.close)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "MangoHud.conf"
            source.write_text("legacy_layout=0 # custom\nframe_timing\ngpu_stats\ngpu_temp\n"
                              "fps\ncpu_stats=0\nio_write\nio_read\nfont_size=24\n")
            with mock.patch.object(overlays.QFileDialog, "getOpenFileName", return_value=(str(source), "")):
                builder._load_file()

        self.assertEqual(builder._indicator_keys(), ["frame_timing", "gpu_stats", "fps", "io_read / io_write"])
        model = builder._indicator_order.model()
        self.assertTrue(model.moveRow(QModelIndex(), 2, QModelIndex(), 0))
        builder._rows["ram"][0].setChecked(True)
        expected = ["legacy_layout=0", "fps", "frame_timing", "gpu_stats", "io_read", "io_write",
                    "ram", "cpu_stats=0", "gpu_temp", "font_size=24"]
        self.assertEqual(builder._prev.toPlainText().splitlines()[1:], expected)
        self.assertEqual(builder._envprev.toPlainText(), ",".join(expected))
        with mock.patch.object(overlays, "_set_env_on_window", return_value=True) as write_env:
            builder._to_env()
        write_env.assert_any_call(builder, "MANGOHUD_CONFIG", ",".join(expected))
        with mock.patch.object(overlays, "_save_text_dialog", return_value=None) as save_conf:
            builder._save()
        self.assertEqual(save_conf.call_args.args[-1].splitlines()[1:], expected)

        builder._load({"legacy_layout": "", "fps": ""})
        self.assertEqual(builder.values(), {"legacy_layout": "1", "fps": ""})
        builder._preset("Minimal FPS")
        self.assertEqual(builder.values(), overlays.MANGOHUD_PRESETS["Minimal FPS"])

    def test_launch_line_copies_a_live_line_for_the_saved_profile(self):
        w, ll = self.win, self.win._launch_line
        clip = self.m.QApplication.clipboard()
        clip.setText("untouched")
        with mock.patch.object(w.settings_manager, "get_current_profile", return_value=None):
            ll._copy_live()
        self.assertEqual(clip.text(), "untouched")           # no saved profile: nothing to point at
        self.assertIn("profile first", ll._status.text())
        with mock.patch.object(w.settings_manager, "get_current_profile", return_value="My Game's"):
            ll._copy_live()
        self.assertEqual(clip.text(), "drstool --run 'My Game'\"'\"'s' -- %command%")

    def test_main_nav_single_click_keeps_page_and_highlight_in_sync(self):
        w = self.win
        prior = w._sidebar_stack.currentIndex()
        try:
            for index in (w.TAB_TOOLS, w.TAB_DRS, w.TAB_GAMES, w.TAB_ENV, w.TAB_ARCH):
                w._nav_tabs[index].click()
                self.pump()
                self.assertEqual(w._sidebar_stack.currentIndex(), index)
                self.assertEqual([i for i, t in enumerate(w._nav_tabs) if t.isChecked()], [index])
                self.assertIs(w._nav_seg._group.checkedButton(), w._nav_tabs[index])
        finally:
            w._switch_tab(prior)
            self.pump()

    def test_nav_tabs_never_overlap_in_a_narrow_window(self):
        w = self.win
        try:
            for width in (980, 1150, 1700):
                w.resize(width, 900)
                self.pump()
                rects = [t.geometry() for t in w._nav_tabs]
                for a, b in zip(rects, rects[1:]):
                    self.assertLessEqual(a.right(), b.left(), f"tabs overlap at {width}px")
                self.assertLessEqual(w._nav_layout.minimumSize().width(), width)
            self.assertFalse(any(t._title.isHidden() for t in w._nav_tabs))     # wide: full titles
        finally:
            w.resize(1400, 900)
            self.pump()

    def test_toasts_stack_above_the_output_bar(self):
        w = self.win
        self.m.toast("first polish toast", "ok")
        self.m.toast("second polish toast", "warn")
        self.pump()
        import drstool_gui.toasts as toasts_mod
        host = toasts_mod.TOASTS
        mine = [t for t in host._toasts if "polish toast" in t.text]
        self.assertEqual(len(mine), 2)
        bar_top = w._output_bar.mapTo(w, w._output_bar.rect().topLeft()).y()
        self.assertLess(mine[0].geometry().bottom(), mine[1].geometry().top())   # newest lowest
        self.assertLess(mine[1].geometry().bottom(), bar_top)
        for t in mine:
            t.dismiss()

    def tearDown(self):
        self.pump()
        if self.errors:
            msg = "\n".join(self.errors)
            self.errors.clear()
            self.fail("uncaught exception in a Qt slot:\n" + msg)

    # ── whole window ────────────────────────────────────────────────────────
    def test_every_page_builds(self):
        et = self.win._extra_tools
        self.assertIn("DLL Manager", et.tab_titles())
        self.assertNotIn("Prefix Doctor", et.tab_titles())
        self.assertTrue(et.show_tab("Prefix Doctor"))          # old session / palette entries still work
        self.assertEqual(et._tabs.tabText(et._tabs.currentIndex()), "DLL Manager")
        for t in et.tab_titles():
            self.assertTrue(et.show_tab(t))
            self.pump()
        st = self.win._sync_tabs
        titles = [st.tabText(i) for i in range(st.count())]
        self.assertIn("Add to Steam", titles)
        for i in range(st.count()):
            st.setCurrentIndex(i)
            self.pump()

    # ── share codes ─────────────────────────────────────────────────────────
    def test_share_roundtrip_through_dialog(self):
        m, sm = self.m, self.win.settings_manager
        sm.import_profiles({"Orig": {"settings": {"0x10E41DF3": "0x1"}, "arch": None,
                                     "env_vars": {"PROTON_ENABLE_NVAPI": "1", "LD_PRELOAD": "/x.so"},
                                     "gamescope_enabled": False, "gamescope_flags": {}}})
        code = m.profile_share_code("Orig", sm.get_profiles()["Orig"])
        dlg = m.ShareImportDialog(sm, "see " + code + " bye")
        self.pump()
        self.assertIsNotNone(dlg._share)
        self.assertTrue(dlg._save.isEnabled())
        self.assertTrue(dlg._flag_box.isVisible() or dlg._flag_box.text())
        dlg._name.setText("Shared")
        dlg._accept(False)
        p = sm.get_profiles()["Shared"]
        self.assertNotIn("LD_PRELOAD", p["env_vars"])          # flagged var left out by default
        self.assertEqual(p["env_vars"]["PROTON_ENABLE_NVAPI"], "1")
        bad = m.ShareImportDialog(sm, "DRSTOOL1:garbage")
        self.pump()
        self.assertFalse(bad._save.isEnabled())
        self.assertIn("damaged", bad._state.text())
        # Ctrl+Shift+V routing: a share code opens the share dialog, not the launch-line one
        with mock.patch.object(m.ProfileManagerWidget, "open_share_import") as osi:
            self.win.open_import_dialog(code)
            osi.assert_called_once()

    # ── add to Steam ────────────────────────────────────────────────────────
    def test_add_to_steam(self):
        m = self.m
        w = self.win.sync_page("Add to Steam")
        w.rescan()
        self.pump()
        self.assertEqual(w._acct.count(), 1)
        w._src.setCurrentIndex(w.SRC_PROGRAM)
        w._name.setText("My Game")
        w._exe.setText(str(self.exe))
        gi = w._compat.findData("GE-Proton10-1")
        self.assertGreater(gi, 0)
        w._compat.setCurrentIndex(gi)
        self.win.set_env_var("PROTON_ENABLE_NVAPI", "1")
        self.pump()
        with patch_name(m, "_proc_running", return_value=False):
            w._apply()
        self.assertIn("Added", w._status.text(), w._status.text())
        vdf = HOME / ".local/share/Steam/userdata/12345/config/shortcuts.vdf"
        root = m.steam_shortcuts.load(vdf)
        sc = m.steam_shortcuts.list_shortcuts(root)
        self.assertEqual(len(sc), 1)
        self.assertEqual(sc[0].name, "My Game")
        self.assertIn("PROTON_ENABLE_NVAPI=1", sc[0].launch_options)
        self.assertTrue(sc[0].launch_options.endswith("%command%"))
        cfg = (HOME / ".local/share/Steam/config/config.vdf").read_text()
        self.assertIn(str(sc[0].appid), cfg)
        self.assertIn("GE-Proton10-1", cfg)
        # running Steam blocks the write
        with patch_name(m, "_proc_running", return_value=True), \
                mock.patch.object(m.QMessageBox, "warning") as warn:
            w._apply()
            warn.assert_called_once()
        # update in place, then remove
        w._args.setText("-dx12")
        with patch_name(m, "_proc_running", return_value=False):
            w._apply()
        sc = m.steam_shortcuts.list_shortcuts(m.steam_shortcuts.load(vdf))
        self.assertEqual(len(sc), 1)
        self.assertIn("%command% -dx12", sc[0].launch_options)
        self.assertEqual(w._existing.count(), 1)
        with patch_name(m, "_proc_running", return_value=False), \
                mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Yes):
            w._remove()
        self.assertEqual(m.steam_shortcuts.list_shortcuts(m.steam_shortcuts.load(vdf)), [])
        # a native script never gets a Proton mapping, even if one was picked for an .exe before
        w._exe.setText(str(self.exe))
        w._compat.setCurrentIndex(gi)
        w._exe.setText("/usr/bin/true")
        self.assertEqual(w._plan()["compat"], "")
        self.assertNotIn(str(sc[0].appid), (HOME / ".local/share/Steam/config/config.vdf").read_text())
        self.win.set_env_var("PROTON_ENABLE_NVAPI", "")

    # ── lutris-game-tune without setuid ─────────────────────────────────────
    def test_lgtune_status_uses_pkexec_only_in_polkit_mode(self):
        m = self.m
        lw = m.LgtuneWidget()
        try:
            for mode, prog in (("setuid", str(m.LGTUNE_WRAPPER)), ("polkit", "pkexec")):
                with patch_name(m, "lgtune_mode", return_value=mode), \
                        mock.patch.object(lw, "_is_installed", return_value=True), \
                        mock.patch.object(lw, "_run_proc") as run:
                    lw._on_run_status()
                self.assertEqual(run.call_args.args[0], prog, mode)
                self.assertEqual(run.call_args.args[1][-1], "STATUS")
        finally:
            lw.deleteLater()

    def test_lgtune_polkit_commands(self):
        m = self.m
        ls = self.win._lutris_sync_widget
        ls._chk_lgtune.setChecked(True)
        try:
            with patch_name(m, "lgtune_mode", return_value="polkit"):
                keys, _env, _warn = ls._split_gamescope({})
                self.assertNotIn("prelaunch_command", keys)
                self.assertNotIn("postexit_command", keys)
                self.assertTrue(keys["prefix_command"].startswith(f"{ls._LGTUNE_SESSION_PATH} --polkit --nice "))
                sc = self.win.sync_page("Shortcut")
                sc._lg.setEnabled(True)
                sc._lg.setChecked(True)
                script = sc.build_script()
                self.assertIn(f"exec {sc.LGTUNE_SESSION} --polkit --nice", script)
            with patch_name(m, "lgtune_mode", return_value="setuid"):
                keys, _env, _warn = ls._split_gamescope({})
                self.assertTrue(keys["prefix_command"].startswith(f"{ls._LGTUNE_SESSION_PATH} --nice "))
                self.assertNotIn("--polkit", keys["prefix_command"])
        finally:
            ls._chk_lgtune.setChecked(False)
            self.win.sync_page("Shortcut")._lg.setChecked(False)

    # ── DLL manager ─────────────────────────────────────────────────────────
    def test_dll_manager(self):
        m = self.m
        et = self.win._extra_tools
        et.show_tab("DLL Manager")
        w = et.dllmgr
        self.wait_for(lambda: w._scan_worker is not None and not w._scan_worker.isRunning()
                      and len(w._states) >= 2)
        names = {s.game.name: s for s in w._states.values()}
        self.assertIn("Cool Game", names)
        rpg = next(s for s in w._states.values() if s.game.launcher == "Lutris")
        self.assertEqual(self.m._vtuple(rpg.prefix["dxvk"]["version"]), (2, 3))
        self.assertTrue(rpg.dlls.anti_cheat)
        # what "Check for updates" would return, without the network
        builds = [m.NgxBuild("dlss", m.ngx_ver_pack("310.4.0"), m.ngx_universal_payload("dlss"), 100),
                  m.NgxBuild("dlssg", m.ngx_ver_pack("310.4.0"), m.ngx_universal_payload("dlssg"), 100),
                  m.NgxBuild("sl_sdk_0", m.ngx_ver_pack("2.9.0"), m.ngx_universal_payload("sl_sdk_0"), 100)]
        rels = {"dxvk": {"tag_name": "v2.6", "assets": [{
            "name": "dxvk-2.6.tar.gz",
            "size": (HOME / ".cache/drstool/prefix-doctor/v2.6/dxvk-2.6.tar.gz").stat().st_size,
            "browser_download_url": "https://invalid.example/never-used"}]}}
        w._on_online(builds, rels)
        self.pump()
        cool = names["Cool Game"]
        plan = m.dllm_plan(cool, w._targets())
        self.assertEqual(len(plan["files"]), 2)               # SR + Streamline
        self.assertEqual(plan["prefix"], [])                  # Proton prefix is left alone
        rplan = m.dllm_plan(rpg, w._targets())
        self.assertEqual(rplan["prefix"], ["dxvk"])
        w._select_outdated()
        self.assertEqual(w._items[cool.game.key].checkState(0), m.Qt.Checked)
        self.assertEqual(w._items[rpg.game.key].checkState(0), m.Qt.Unchecked)   # anti-cheat
        with mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Yes):
            w._items[rpg.game.key].setCheckState(0, m.Qt.Checked)
            self.pump()
            with patch_name(m, "_proc_running", return_value=False):
                w._update()
        self.wait_for(lambda: not w._busy())
        self.pump(20)
        self.wait_for(lambda: not w._busy())
        g = HOME / ".local/share/Steam/steamapps/common/Cool Game/bin"
        self.assertEqual(m.pe_version.read_version(g / "nvngx_dlss.dll"), (310, 4, 0, 0))
        self.assertEqual(m.pe_version.read_version(g / "sl.interposer.dll"), (2, 9, 0, 0))
        self.assertEqual(m.pe_version.read_version(g / "sl.old_plugin.dll"), (2, 7, 0, 0))
        self.assertEqual(m.pe_version.read_version(self.exe.parent / "nvngx_dlssg.dll"), (310, 4, 0, 0))
        self.assertEqual(m._vtuple(m.detect_installed(self.pfx, m._DLLM_PD["dxvk"])["version"]), (2, 6))
        log = w._log.toPlainText()
        self.assertIn("not part of Streamline", log)
        # after the rescan nothing is outdated any more
        self.wait_for(lambda: m.dllm_plan(w._states[cool.game.key], w._targets())["files"] == [])
        # restore puts the originals back
        bk = m.dll_ops.list_backups(cool.game.key)
        self.assertEqual(len(bk), 1)
        n, _notes = m.dll_ops.restore(bk[0][0])
        self.assertEqual(n, 3)
        self.assertEqual(m.pe_version.read_version(g / "nvngx_dlss.dll"), (310, 1, 0, 0))
        n, stamp = m.restore_prefix_backup(self.pfx)
        self.assertGreater(n, 0)
        self.assertEqual(m._vtuple(m.detect_installed(self.pfx, m._DLLM_PD["dxvk"])["version"]), (2, 3))
        dlg = m.DllRestoreDialog(w._states[cool.game.key])
        self.assertEqual(dlg._list.topLevelItemCount(), 1)

    def test_prefix_install_missing_is_undone_by_restore(self):
        """A component installed into a prefix that had none has no original to put back:
        Restore must delete what the update created, and put back what it replaced."""
        m = self.m
        root = Path(tempfile.mkdtemp(prefix="drs-pfx-"))
        self.addCleanup(shutil.rmtree, root, True)
        pfx = root / "pfx"
        for sub in ("system32", "syswow64"):
            (pfx / "drive_c/windows" / sub).mkdir(parents=True)
        src = root / "src/dxvk-nvapi-v9.9"
        for d, name in (("x64", "nvapi64.dll"), ("x32", "nvapi.dll")):
            (src / d).mkdir(parents=True)
            (src / d / name).write_bytes(pe_bytes(b'NVAPI\0v9.9\0', machine=0x8664 if d == 'x64' else 0x14c))
        arch = root / "dxvk-nvapi-v9.9.tar.gz"
        with tarfile.open(arch, "w:gz") as tf:
            tf.add(src, arcname="dxvk-nvapi-v9.9")
        cache = m._cache_dir() / "v9.9"
        cache.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, cache, True)
        shutil.copy2(arch, cache / arch.name)
        import hashlib
        (cache / (arch.name + '.drstool.json')).write_text(json.dumps({
            'url': 'https://invalid.example/never',
            'sha256': hashlib.sha256(arch.read_bytes()).hexdigest()}))
        rel = {"tag_name": "v9.9", "assets": [{"name": arch.name, "size": arch.stat().st_size,
                                                "browser_download_url": "https://invalid.example/never"}]}
        sys32 = pfx / "drive_c/windows/system32/nvapi64.dll"
        wow = pfx / "drive_c/windows/syswow64/nvapi.dll"
        n = m.apply_component_update(pfx, m._DLLM_PD["nvapi"], rel, pfx / ".drstool-backup/20260101-000000",
                                     lambda _m: None)
        self.assertEqual(n, 2)
        self.assertTrue(sys32.is_file() and wow.is_file())
        # a second update (newer release, 64-bit DLL only) replaces one of them: that one has an original now
        first = sys32.read_bytes()
        src2 = root / "src/dxvk-nvapi-v9.10"
        (src2 / "x64").mkdir(parents=True)
        (src2 / "x64/nvapi64.dll").write_bytes(pe_bytes(b'NVAPI\0v9.10\0', machine=0x8664))
        arch2 = root / "dxvk-nvapi-v9.10.tar.gz"
        with tarfile.open(arch2, "w:gz") as tf:
            tf.add(src2, arcname="dxvk-nvapi-v9.10")
        cache2 = m._cache_dir() / "v9.10"
        cache2.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, cache2, True)
        shutil.copy2(arch2, cache2 / arch2.name)
        (cache2 / (arch2.name + '.drstool.json')).write_text(json.dumps({
            'url': 'https://invalid.example/never2',
            'sha256': hashlib.sha256(arch2.read_bytes()).hexdigest()}))
        rel2 = {"tag_name": "v9.10", "assets": [{"name": arch2.name, "size": arch2.stat().st_size,
                                                 "browser_download_url": "https://invalid.example/never2"}]}
        m.apply_component_update(pfx, m._DLLM_PD["nvapi"], rel2, pfx / ".drstool-backup/20260102-000000",
                                 lambda _m: None)
        self.assertNotEqual(sys32.read_bytes(), first)
        n, stamp = m.restore_prefix_backup(pfx)
        self.assertEqual(stamp, "20260102-000000")
        self.assertEqual(sys32.read_bytes(), first)                         # original back
        self.assertTrue(wow.is_file())                                      # not created by this update
        n, stamp = m.restore_prefix_backup(pfx)                             # the first update created both
        self.assertEqual(stamp, "20260101-000000")
        self.assertFalse(sys32.exists() or wow.exists())

    def test_dll_manager_scan_button(self):
        # clicked(bool) must not reach scan(only=...) as only=False
        w = self.win._extra_tools.dllmgr
        self.win._extra_tools.show_tab("DLL Manager")
        self.wait_for(lambda: not w._busy())
        w._scan_btn.click()
        self.wait_for(lambda: w._scan_worker is not None and not w._scan_worker.isRunning())
        self.pump(10)
        self.assertGreaterEqual(len(w._states), 2)

    def test_launcher_apply_refuses_unreadable_config(self):
        # A config that does not parse must not be replaced by one holding only DRSTool's keys
        m = self.m
        payload = {"env": {"PROTON_ENABLE_NVAPI": "1"}, "gs_on": False, "gs_flags": {}, "mangohud": False}
        bottle = HOME / "bad-bottle/bottle.yml"
        bottle.parent.mkdir(parents=True, exist_ok=True)
        bottle.write_text("Name: x\nRunner: [unclosed\n")
        heroic = HOME / "bad-heroic/GamesConfig/abc.json"
        heroic.parent.mkdir(parents=True, exist_ok=True)
        heroic.write_text('{"abc": {"winePrefix": "/x", ')
        for backend, path in ((m.BottlesBackend(), bottle), (m.HeroicBackend(), heroic)):
            before = path.read_text()
            with self.assertRaises(Exception):
                backend.apply(m.LEntry("abc", "t", path), payload, {})
            self.assertEqual(path.read_text(), before, backend.name)

    def test_empty_xdg_vars_mean_default(self):
        # XDG spec: an empty variable counts as unset (not a path relative to the cwd)
        m = self.m
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "", "XDG_CACHE_HOME": "", "XDG_DATA_HOME": ""}):
            self.assertEqual(m.SettingsManager._profiles_path(), HOME / ".config/drstool/profiles.json")
            self.assertEqual(m.user_cache_dir(), HOME / ".cache/drstool")
            self.assertEqual(m._cache_dir(), HOME / ".cache/drstool/prefix-doctor")
            self.assertEqual(m.LutrisSyncWidget._default_games_dir(), HOME / ".local/share/lutris/games")
            self.assertTrue(all(Path(n["path"]).is_absolute()
                                for n in m.discover_cache_nodes({}, []) if n.get("path")))

    def test_tasks_wait_all_before_exit(self):
        # a worker still running when the window goes away aborts the process
        # ("QThread: Destroyed while thread is still running")
        m = self.m

        class Slow(m.QThread):
            cancelled = False

            def cancel(self):
                Slow.cancelled = True

            def run(self):
                t0 = time.time()
                while not Slow.cancelled and time.time() - t0 < 5:
                    time.sleep(0.01)
        th = Slow()
        m.TASKS.track(th, "slow")
        th.start()
        m.TASKS.wait_all()
        self.assertTrue(Slow.cancelled)
        self.assertFalse(th.isRunning())

    def test_dll_manager_streamline_plugins_on_target(self):
        # NGX's Streamline package has no interposer: plugins already on the target version
        # mean "up to date", whatever interposer the game ships.
        m = self.m
        game = HOME / "Games/SL Game"
        fake_dll(game / "sl.interposer.dll", (2, 14, 1, 0))
        fake_dll(game / "sl.common.dll", (2, 14, 16, 0))
        fake_dll(game / "sl.dlss.dll", (2, 14, 16, 0))
        entry = m.game_scan.GameEntry("Custom", "custom:sl", "SL Game", [game])
        st = m.DllGameState(entry, m.game_scan.find_dlls(entry))
        targets = {"sl_sdk_0": m.NgxBuild("sl_sdk_0", m.ngx_ver_pack("2.14.16"),
                                          m.ngx_universal_payload("sl_sdk_0"), 100)}
        self.assertEqual(m.dllm_plan(st, targets)["files"], [])
        self.assertEqual(m.dllm_cell(st, "sl_sdk_0", targets), ("2.14.16", "ok"))
        # plugins that really are older are still offered
        stale = HOME / "Games/Stale SL Game"
        fake_dll(stale / "sl.interposer.dll", (2, 8, 0, 0))
        fake_dll(stale / "sl.common.dll", (2, 8, 0, 0))
        entry = m.game_scan.GameEntry("Custom", "custom:stale", "Stale SL Game", [stale])
        st = m.DllGameState(entry, m.game_scan.find_dlls(entry))
        self.assertEqual(len(m.dllm_plan(st, targets)["files"]), 1)
        self.assertEqual(m.dllm_cell(st, "sl_sdk_0", targets), ("2.8.0", "old"))

    # ── logging ─────────────────────────────────────────────────────────────
    def test_log_profiles_match_var_options(self):
        m = self.m
        for prof in (m.LOG_ENV_ON, m.LOG_ENV_OFF):
            for k, v in prof.items():
                ev = m.env_def(k)
                self.assertIsNotNone(ev, k)
                if ev.vtype == "enum":
                    self.assertIn(v, ev.options, k)
                elif ev.vtype == "flags":
                    toks = v.split(",")
                    self.assertEqual([t for t in toks if t not in ev.options], [], k)
                    self.assertLessEqual(len(set(toks) & set(ev.exclusive)), 1, k)
        # ON must be verbose: no level left at error/err
        self.assertNotIn(m.LOG_ENV_ON["DXVK_LOG_LEVEL"], ("none", "error"))
        self.assertNotIn("-all", m.LOG_ENV_ON["WINEDEBUG"].split(","))

    def test_log_toggle_and_winedebug_exclusive(self):
        ew, ed = self.win._env_widget, self.win._env_editor
        ew.reset_all_values()
        ew.set_logging(True)
        self.assertEqual(ew.logging_state(), "on")
        ed.set_var(self.m.env_def("WINEDEBUG"))
        btns = ed._flag_btns
        self.assertTrue(btns["warn+all"].isChecked())
        btns["-all"].click()                        # base levels are exclusive
        self.pump()
        self.assertFalse(btns["warn+all"].isChecked())
        val = ew.get_value("WINEDEBUG").split(",")
        self.assertIn("-all", val)
        self.assertNotIn("warn+all", val)
        self.assertIn("+seh", val)                  # channel toggles untouched
        self.assertEqual(ew.logging_state(), "mixed")
        btns["+relay"].click()                      # non-group flags still combine
        self.pump()
        self.assertTrue(btns["-all"].isChecked())
        # unknown tokens stay visible/editable instead of hidden
        ew.set_value("WINEDEBUG", "-all,warn+dll")
        ed.set_var(self.m.env_def("WINEDEBUG"))
        self.assertEqual(ed._flag_extra_tokens, ["warn+dll"])
        ew.set_logging(False)
        self.assertEqual(ew.logging_state(), "off")
        self.assertEqual(ew.get_value("WINEDEBUG"), "-all")

    def test_log_viewer_enable_sets_full_profile(self):
        ew = self.win._env_widget
        ew.reset_all_values()
        ew.set_logging(False)                       # leftover WINEDEBUG=-all
        lv = self.m.LogViewerWidget()
        with mock.patch.object(lv, "window", return_value=self.win):
            lv._enable_logging()
        self.assertEqual(ew.logging_state(), "on")
        self.assertTrue(ew.get_value("PROTON_LOG_DIR"))
        lv.deleteLater()
        ew.reset_all_values()


    def test_vdf_unbalanced_block_is_rejected(self):
        m = self.m
        good = '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n'
        bad = good.rsplit("}", 2)[0]                       # truncated: outer blocks never closed
        self.assertIn('"7"', m.vdf_set_launch_options(good, "7", "x"))
        with self.assertRaises(ValueError):
            m.vdf_set_launch_options(bad, "7", "x")
        self.assertEqual(m.vdf_get_launch_options(bad, "7"), "")

    def test_vdf_keeps_edit_offsets_and_validates_skipped_blocks(self):
        from drstool_gui import steam_utils

        nested = '" unrelated" { "name" "wrong" }'
        app = '"7" { "NAME" "old"' + nested + ' }'
        text = '"ignored" { "7" { "name" "other" } }\n"Config" { "Apps" { ' + app + ' } }'
        path = ("config", "aPpS")
        changed = steam_utils.vdf_set_app_value(text, path, "7", "name", "new")
        self.assertEqual(changed, text.replace('"old"', '"new"'))
        self.assertEqual(steam_utils.vdf_get_app_value(changed, path, "7", "name"), "new")
        self.assertEqual(steam_utils.vdf_remove_app_block(text, path, "7"), text.replace(app, ''))
        with self.assertRaisesRegex(ValueError, 'unbalanced braces.*ignored'):
            steam_utils.vdf_set_app_value(text + '\n"ignored" { "name" "open"', path, "7", "name", "new")

    def test_preview_cache_replaces_old_file_versions_and_skips_large_files(self):
        from drstool_gui.launchers import SteamBackend

        backend = SteamBackend()
        backend._PREVIEW_CACHE_MAX_BYTES = 12
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "localconfig.vdf"
            for text in ("initial", "edited", "x" * 30):
                path.write_text(text)
                self.assertEqual(backend._preview_text(path), text)
                self.assertEqual(len(backend._preview_cache), int(len(text) <= 12))

    def test_load_frametimes_streams_both_formats(self):
        m = self.m
        with tempfile.TemporaryDirectory() as td:
            mh = Path(td) / "mh.csv"
            mh.write_text("os,cpu\nLinux,x\nfps,frametime,cpu_load\n"
                          + "".join(f"60,{16.6 + i % 3},5\n" for i in range(50)))
            d = m.load_frametimes(str(mh))
            self.assertEqual((d["kind"], len(d["ft"])), ("mangohud", 50))
            flm = Path(td) / "flm.csv"                       # frametime is the LAST column, CRLF endings
            flm.write_text("flip_ns,interval_ns,is_hitch\r\n"
                           + "".join(f"{i},16666666,{int(i == 3)}\r\n" for i in range(40)))
            d = m.load_frametimes(str(flm))
            self.assertEqual((d["kind"], len(d["ft"]), d["extra"]["FLM hitches"]), ("flm", 40, 1))
            junk = Path(td) / "junk.txt"
            junk.write_text("hello\nworld\n")
            with self.assertRaises(ValueError):
                m.load_frametimes(str(junk))

    def test_save_profiles_unique_tmp_and_mode(self):
        sm = self.win.settings_manager
        path = sm._profiles_path()
        before = path.stat().st_mode & 0o777 if path.exists() else None
        self.assertTrue(sm._save_profiles())
        self.assertEqual([p.name for p in path.parent.glob("*.tmp")], [])      # no leftovers
        if before is not None:
            self.assertEqual(path.stat().st_mode & 0o777, before)
        with mock.patch.object(sm, "_snapshot_old", side_effect=RuntimeError("boom")), \
                mock.patch.object(self.m.QMessageBox, "warning"):          # the error signal opens a modal box
            self.assertFalse(sm._save_profiles())
        self.assertEqual([p.name for p in path.parent.glob("*.tmp")], [])      # cleaned after a failure

    def test_log_search_is_debounced(self):
        lv = self.m.LogViewerWidget()
        with mock.patch.object(lv, "_render") as r:
            lv._find_timer.timeout.disconnect()
            lv._find_timer.timeout.connect(r)
            for ch in "abc":
                lv._find.setText(lv._find.text() + ch)
            self.assertEqual(r.call_count, 0)
            self.pump()
            time.sleep(0.25)
            self.pump()
            self.assertEqual(r.call_count, 1)
        lv.deleteLater()

    def test_arch_list_focus_never_changes_the_spoof(self):
        # Bug: with no current item, Qt makes the first selectable row (Kepler) current when the
        # list gets focus -> currentItemChanged -> set_arch(GK100) silently overwrote RTX 50.
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QFocusEvent, QKeyEvent
        win, sm = self.win, self.win.settings_manager
        before = sm.get_arch()
        self.addCleanup(sm.set_arch, before)
        sm.set_arch(self.m.arch_by_code("GB200"))
        win._populate_arch_list()
        lst = win._arch_list
        self.m.QApplication.sendEvent(lst, QFocusEvent(QEvent.FocusIn, self.m.Qt.TabFocusReason))
        self.pump()
        self.assertEqual(sm.get_arch().code, "GB200")
        self.assertEqual(lst.currentItem().data(self.m.Qt.UserRole).code, "GB200")  # focus starts on the spoof
        self.m.QApplication.sendEvent(lst, QKeyEvent(QEvent.KeyPress, self.m.Qt.Key_Down, self.m.Qt.NoModifier))
        self.pump()
        self.assertEqual(sm.get_arch().code, "GB200", "keyboard navigation must not apply a spoof")
        # an explicit click still selects
        item = next(lst.item(i) for i in range(lst.count())
                    if getattr(lst.item(i).data(self.m.Qt.UserRole), "code", None) == "AD100")
        lst.itemClicked.emit(item)
        self.assertEqual(sm.get_arch().code, "AD100")
        sm.set_arch(None)                         # no spoof: focus must not create one either
        win._populate_arch_list()
        lst.clearFocus()
        self.m.QApplication.sendEvent(lst, QFocusEvent(QEvent.FocusIn, self.m.Qt.TabFocusReason))
        self.pump()
        self.assertIsNone(sm.get_arch())

    def test_flm_root_step_only_copies_staged_files(self):
        # root must never run the user-writable cmake_install.cmake: stage as the user, copy as root
        w = self.m.FlmInstallWidget()
        w._build_dir, w._prefix_used, w._libdir_used = "/home/u/.cache/drstool/flm-build", "/usr/local", "lib64"
        calls = []
        with mock.patch.object(w, "_run_process", side_effect=lambda *a, **k: calls.append((a, k))):
            w._phase = "build"
            w._on_proc_finished(0, self.m.QProcess.NormalExit)
            w._on_proc_finished(0, self.m.QProcess.NormalExit)
        (stage_prog, stage_args), stage_kw = calls[0]
        self.assertEqual(stage_prog, "cmake")
        self.assertFalse(stage_kw["use_pkexec"])
        self.assertIn("--install", stage_args)
        (root_prog, root_args), root_kw = calls[1]
        self.assertTrue(root_kw["use_pkexec"])
        self.assertEqual(root_prog, "/bin/sh")
        self.assertNotIn("cmake", " ".join(root_args))
        self.assertIn("/usr/local/lib64/libvk_flip_meter.so", root_args)
        self.assertIn("/usr/local/share/vulkan/implicit_layer.d/VkLayer_cpu_flip_meter.json", root_args)
        w.deleteLater()

    def test_log_tail_appends_instead_of_rerendering(self):
        lv = self.m.LogViewerWidget()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "steam-1.log"
            p.write_text("err: first\ninfo: quiet\n")
            lv._path = p
            lines = p.read_text().splitlines()
            levels, hits = self.m._log_analyse(lines)
            lv._on_loaded(lv._gen, p.stat().st_size, lines, levels, hits)
            with p.open("a") as f:
                f.write("err: second\nwarn: third\ninfo: hidden\n")
            with mock.patch.object(lv._view, "setPlainText") as full:
                lv._tail()
                full.assert_not_called()
            self.assertEqual(lv._view.toPlainText().splitlines(), ["err: first", "err: second", "warn: third"])
            self.assertEqual(len(lv._lines), 5)
            lv._find.setText("third")                # a filter change still does a full render
            lv._render()
            self.assertEqual(lv._view.toPlainText(), "warn: third")
        lv.deleteLater()

    def test_log_tail_evicts_old_text_and_recounts_signatures(self):
        lv = self.m.LogViewerWidget()
        lv.MAX_READ = 128
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "steam-1.log"
            old = "err: VK_ERROR_DEVICE_LOST " + "x" * 60
            p.write_text(old + "\n")
            lv._path = p
            levels, hits = self.m._log_analyse([old])
            lv._on_loaded(lv._gen, p.stat().st_size, [old], levels, hits)
            self.assertEqual(lv._hits["device-lost"], 1)
            fresh = "warn: " + "y" * 60
            with p.open("a") as stream:
                stream.write(fresh + "\n")
            lv._tail()
            self.assertEqual(lv._lines, [fresh])
            self.assertEqual(lv._hits, {})
            self.assertEqual(lv._view.toPlainText(), fresh)
        lv.deleteLater()

    def test_share_code_flags_shell_env(self):
        from drstool_core import share_code
        for k in ("BASH_ENV", "ENV", "SHELLOPTS", "IFS"):
            self.assertIn(k, share_code.SENSITIVE_ENV)


    # ── Games tab: game card and profile ↔ game links ───────────────────────
    def test_games_tab_card_and_profile_links(self):
        m, win, sm = self.m, self.win, self.win.settings_manager
        (HOME / "steam-42.log").write_text("info: start\nerr:module:import_dll Library MSVCP140.dll not found\n")
        rows = "".join(f"{60 + i % 3},{16.0 + (i % 5)}\n" for i in range(200))
        (HOME / "CoolGame_2026-10-01_10-00-00.csv").write_text("fps,frametime\n" + rows)
        lcf = HOME / ".local/share/Steam/userdata/12345/config/localconfig.vdf"
        orig = lcf.read_text()
        self.addCleanup(lcf.write_text, orig)
        lcf.write_text(orig.replace('"Software"\n\t{\n\t}',
                                    '"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
                                    '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}'))
        win._switch_tab(win.TAB_GAMES)
        gl, card = win._games_list, win._game_card
        self.wait_for(lambda: gl.game("steam:42") is not None and gl.game("lutris:rpg-1") is not None)
        self.assertTrue(gl.select_key("steam:42"))
        card.set_game(gl.game("steam:42"))              # read the files written above, whatever was shown before
        self.wait_for(lambda: card.game is not None and card.game.key == "steam:42" and card._info)
        self.assertEqual(win._right_stack.currentIndex(), win.PAGE_GAMES)
        self.assertIn("DLSS 310.1.0", card.t_dlls.value.text())
        self.assertIn("2.7.0", card.t_dlls.detail.text())            # Streamline
        self.assertEqual(card.t_log.value.text(), "1 known problem")
        self.assertIn("FPS avg", card.t_ft.value.text())
        self.wait_for(lambda: card.t_pdb.value.text() == "Gold")        # looked up by itself, network stubbed
        self.assertEqual(card.t_profile.value.text(), "No profile")

        # profile → card → write to Steam: the link is recorded with the profile's fingerprint
        win.load_profile_by_name("GamesLinkP") if "GamesLinkP" in sm.get_profiles() else None
        win.set_env_var("PROTON_ENABLE_NVAPI", "1")
        sm.save_profile("GamesLinkP", win._env_widget.get_env_dict())
        self.pump()
        card._prof_combo.setCurrentIndex(card._prof_combo.findData("GamesLinkP"))
        card._assign_from_combo(0)
        self.assertIn("not written", card.t_profile.detail.text())
        with patch_name(m, "_proc_running", return_value=False), \
                mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Yes):
            card._write()
        ln = m.LINKS.get("steam:42")
        self.assertEqual(ln["profile"], "GamesLinkP")
        self.assertEqual(ln["fp"], m.profile_fp(sm.get_profiles()["GamesLinkP"]))
        self.assertEqual(ln["name"], "Cool Game")
        self.assertIn("PROTON_ENABLE_NVAPI=1", lcf.read_text())
        self.assertIn("up to date", card.t_profile.detail.text())

        # a write from the Lutris sync tab links that game as well
        ls = win._lutris_sync_widget
        i = next(i for i, g in enumerate(ls._games) if g.path.stem == "rpg-1")
        ls._game_combo.setCurrentIndex(i)
        self.assertTrue(ls._apply_to_game(confirm=False))
        self.assertEqual(m.LINKS.get("lutris:rpg-1")["profile"], "GamesLinkP")
        self.assertEqual(m.LINKS.games_for("GamesLinkP"), ["steam:42", "lutris:rpg-1"])
        self.assertIn("2 games", win._profiles_widget._profile_list.findItems(
            "GamesLinkP", m.Qt.MatchExactly)[0].data(m.ROLE_VALUE))

        # changing and saving the profile offers to update both games
        win.set_env_var("DXVK_ASYNC", "1")
        with mock.patch("drstool_gui.main_games.toast") as t:
            sm.save_profile("GamesLinkP", win._env_widget.get_env_dict())
        offers = [c for c in t.call_args_list if len(c.args) > 3 and c.args[3]]
        self.assertTrue(offers and "2 games" in offers[-1].args[0], t.call_args_list)
        dlg = m.LinkedGamesDialog("GamesLinkP", sm.get_profiles(), win)
        self.assertEqual(len(dlg._checked()), 2)
        dlg._accept()
        with patch_name(m, "_proc_running", return_value=False):
            res = win.write_profile_to_games("GamesLinkP", dlg.chosen, confirm=False)
        self.assertTrue(all(ok for _n, ok, _m in res), res)
        fp = m.profile_fp(sm.get_profiles()["GamesLinkP"])
        self.assertEqual(m.LINKS.outdated("GamesLinkP", fp), [])
        self.assertIn("DXVK_ASYNC", (HOME / ".local/share/lutris/games/rpg-1.yml").read_text())

        # rename keeps the links, delete drops them (the last write stays known)
        self.assertTrue(sm.rename_profile("GamesLinkP", "GamesLinkQ"))
        self.assertEqual(len(m.LINKS.games_for("GamesLinkQ")), 2)
        sm.delete_profile("GamesLinkQ")
        self.assertEqual(m.LINKS.games_for("GamesLinkQ"), [])
        self.assertIsNone(m.LINKS.get("steam:42")["profile"])
        self.assertIn("without a profile", card.t_profile.detail.text())
        for k in ("PROTON_ENABLE_NVAPI", "DXVK_ASYNC"):
            win.set_env_var(k, "")
        win._switch_tab(win.TAB_DRS)

    def test_game_hints_picks_the_game_and_finds_the_appid_itself(self):
        m, win = self.m, self.win
        import drstool_gui.game_hints as gh
        info = {"v": gh._HINT_CACHE_VER, "appid": "42", "ts": time.time(), "errors": [], "reports": None,
                "protondb": {"tier": "gold", "trendingTier": "platinum", "bestReportedTier": "platinum",
                             "total": 321, "confidence": "strong", "score": 0.7},
                "pcgw": {"title": "Cool Game", "url": "x", "engines": ["Unity"], "d3d": ["11"],
                         "vulkan": [], "opengl": []}}
        calls = []
        win._switch_tab(win.TAB_GAMES)
        gl = win._games_list
        self.wait_for(lambda: gl.game("steam:42") is not None and gl.game("lutris:rpg-1") is not None)
        win._extra_tools.show_tab("Game hints")
        hw = win._extra_tools.hints
        hw._fill_games()
        labels = [hw._games.itemText(i) for i in range(hw._games.count())]
        self.assertTrue(any("Cool Game" in x and "Steam" in x for x in labels), labels)
        self.assertTrue(any("Lutris" in x for x in labels), labels)           # not only Steam games
        self.addCleanup(win.set_env_var, "PROTON_ENABLE_NVAPI", "")
        win.set_env_var("PROTON_ENABLE_NVAPI", "")

        def fake_fetch(appid, use_cache=True):
            calls.append(appid)
            return dict(info, appid=str(appid))
        rows = [("PROTON_ENABLE_NVAPI", "1", "D3D11 title on NVIDIA", "heuristic", True),
                ("PROTON_USE_NTSYNC", "1", "/dev/ntsync exists", "system", False)]
        self.addCleanup(win.set_env_var, "PROTON_USE_NTSYNC", "")
        with mock.patch.object(gh, "fetch_game_hints", fake_fetch), \
                mock.patch.object(gh, "hint_suggestions", return_value=(rows, ["Try GE-Proton."])):
            # a Steam game: the appid is known, the lookup starts by itself
            self.assertTrue(hw.select_game("steam:42"))
            self.assertEqual(hw._appid.text(), "42")
            self.wait_for(lambda: hw._worker is not None and not hw._worker.isRunning() and not hw._verdict.isHidden())
            self.pump(5)
            self.assertTrue(calls and set(calls) == {"42"}, calls)   # the card may look it up too
            self.assertIn("GOLD", hw._verdict.text())
            self.assertIn("Try GE-Proton.", hw._verdict.text())
            self.assertEqual(hw._table.rowCount(), 2)
            self.assertEqual(hw._table.item(0, gh._C_USE).checkState(), m.Qt.Checked)    # preselected = ticked
            self.assertEqual(hw._table.item(1, gh._C_USE).checkState(), m.Qt.Unchecked)
            self.assertEqual(hw._apply.text(), "Apply 1 checked")
            hw._table.item(1, gh._C_USE).setCheckState(m.Qt.Checked)
            hw._table.item(0, gh._C_USE).setCheckState(m.Qt.Unchecked)               # only ticked rows are applied
            self.assertEqual(hw._apply.text(), "Apply 1 checked")
            hw._apply_selected()
            env = win.collect_launch_payload().get("env", {})
            self.assertEqual(env.get("PROTON_USE_NTSYNC"), "1")
            self.assertNotEqual(env.get("PROTON_ENABLE_NVAPI"), "1")

            # a Lutris game: its appid is searched by name and a clear winner is taken without asking
            found = [{"id": "777", "name": "RPG One", "score": 0.97}, {"id": "778", "name": "RPG Two", "score": 0.4}]
            with mock.patch.object(gh, "steam_appid_search", return_value=found):
                self.assertTrue(hw.select_game("lutris:rpg-1"))
                self.wait_for(lambda: hw._aw is not None and not hw._aw.isRunning())
                self.pump(10)
                self.wait_for(lambda: hw._worker is not None and not hw._worker.isRunning() and "777" in calls)
            self.assertEqual(hw._appid.text(), "777")
            self.assertEqual(m.LINKS.get("lutris:rpg-1")["appid"], "777")     # remembered for the Games tab
            self.assertTrue(hw._matches.isHidden())

            # an ambiguous name is not guessed: the user chooses
            close = [{"id": "1", "name": "Dark Quest", "score": 0.95}, {"id": "2", "name": "Dark Quest 2", "score": 0.93}]
            self.assertIsNone(gh.pick_appid(close))
            self.assertIsNone(gh.pick_appid([{"id": "1", "name": "x", "score": 0.5}]))
            self.assertEqual(gh.pick_appid(found)["id"], "777")
            hw._auto_pick = True
            hw._matches_ready(close, "")
            self.assertFalse(hw._matches.isHidden())
            self.assertEqual(hw._matches.count(), 2)
            hw._matches.setCurrentRow(1)
            hw._use_match(False)
            self.assertEqual(hw._appid.text(), "2")
            self.wait_for(lambda: hw._worker is not None and not hw._worker.isRunning() and "2" in calls)
            self.pump(5)
        m.LINKS.set_field("lutris:rpg-1", "appid", "")
        win._switch_tab(win.TAB_DRS)

    def test_games_card_protondb_is_automatic(self):
        """The rating is looked up by itself, the appid is found and remembered, and Fetch / Enter
        always fetch the appid that is shown in the field (never an older game's result)."""
        m, win = self.m, self.win
        import drstool_gui.game_hints as gh
        calls = []
        orig = _fake_hints

        def record(appid, use_cache=True):
            calls.append(str(appid))
            return orig(appid, use_cache)
        win._switch_tab(win.TAB_GAMES)
        gl, card = win._games_list, win._game_card
        self.wait_for(lambda: gl.game("lutris:rpg-1") is not None and gl.game("steam:42") is not None)
        m.LINKS.set_field("lutris:rpg-1", "appid", "")
        m.LINKS.set_field("lutris:rpg-1", "appid_miss", "")
        found = [{"id": "777", "name": "RPG One", "score": 0.97}, {"id": "778", "name": "RPG Two", "score": 0.4}]
        with mock.patch.object(gh, "fetch_game_hints", record), \
                mock.patch.object(gh, "steam_appid_search", return_value=found) as search:
            # no appid yet: searched once, the clear winner is taken and remembered
            self.assertTrue(gl.select_key("lutris:rpg-1"))
            self.wait_for(lambda: card.t_pdb.value.text() == "Silver")
            self.assertEqual(search.call_count, 1)
            self.assertEqual(m.LINKS.get("lutris:rpg-1")["appid"], "777")
            self.assertEqual(card._appid.text(), "777")
            self.assertEqual(calls, ["777"])

            # typed appid + Enter: that appid is fetched, not the previous game's result
            card._appid.setText("999")
            card._appid.returnPressed.emit()
            self.wait_for(lambda: card.t_pdb.value.text() == "Borked")
            self.assertEqual(calls[-1], "999")
            self.assertEqual(m.LINKS.get("lutris:rpg-1")["appid"], "999")

            # Fetch is never disabled, and it uses the typed appid
            self.assertTrue(card._pdb_btn.isEnabled())
            card._appid.setText("42")
            card._pdb_btn.click()
            self.wait_for(lambda: card.t_pdb.value.text() == "Gold")
            self.assertEqual(calls[-1], "42")

            # a game that matched no Steam app is not searched again for 30 days
            m.LINKS.set_field("lutris:rpg-1", "appid", "")
            m.LINKS.set_field("lutris:rpg-1", "appid_miss", "")
            search.reset_mock()
            search.return_value = []
            self.assertTrue(gl.select_key("steam:42"))
            self.assertTrue(gl.select_key("lutris:rpg-1"))
            self.wait_for(lambda: card.t_pdb.value.text() == "not on Steam")
            self.assertEqual(search.call_count, 1)
            self.assertIsNone(m.LINKS.get("lutris:rpg-1").get("appid") or None)
            gl.select_key("steam:42")
            self.wait_for(lambda: card.game is not None and card.game.key == "steam:42")
            gl.select_key("lutris:rpg-1")
            self.wait_for(lambda: card.game is not None and card.game.key == "lutris:rpg-1")
            self.assertEqual(search.call_count, 1)            # still the one search

        m.LINKS.set_field("lutris:rpg-1", "appid", "")
        m.LINKS.set_field("lutris:rpg-1", "appid_miss", "")
        win._switch_tab(win.TAB_DRS)

    def test_write_to_game_keeps_what_the_editor_holds(self):
        """Game B is linked to profile Q while the editor holds profile P: the user decides, and
        "write the editor" must not swap the editor for Q or write Q."""
        m, win, sm = self.m, self.win, self.win.settings_manager
        win._switch_tab(win.TAB_GAMES)
        gl, card = win._games_list, win._game_card
        self.wait_for(lambda: gl.game("lutris:rpg-1") is not None)
        win.set_env_var("DXVK_ASYNC", "1")
        sm.save_profile("WriteP", win._env_widget.get_env_dict())
        win.set_env_var("DXVK_ASYNC", "")
        win.set_env_var("PROTON_ENABLE_NVAPI", "1")
        sm.save_profile("WriteQ", win._env_widget.get_env_dict())
        self.pump()
        self.assertTrue(gl.select_key("lutris:rpg-1"))
        self.wait_for(lambda: card.game is not None and card.game.key == "lutris:rpg-1")
        card._prof_combo.setCurrentIndex(card._prof_combo.findData("WriteQ"))
        card._assign_from_combo(0)
        win.load_profile_by_name("WriteP")
        yml = HOME / ".local/share/lutris/games/rpg-1.yml"
        before = yml.read_text()
        self.addCleanup(yml.write_text, before)
        try:
            # 1) write the editor as it is: P goes in, the editor still holds P
            with patch_name(m, "_proc_running", return_value=False), \
                    mock.patch.object(win, "_ask_write_source", return_value="editor"):
                card._write()
            self.assertEqual(sm.get_current_profile(), "WriteP")
            txt = yml.read_text()
            self.assertIn("DXVK_ASYNC", txt)
            self.assertNotIn("PROTON_ENABLE_NVAPI", txt)
            self.assertEqual(m.LINKS.get("lutris:rpg-1")["profile"], "WriteP")   # what it now runs
            card._prof_combo.setCurrentIndex(card._prof_combo.findData("WriteQ"))
            card._assign_from_combo(0)
            # 2) cancel: nothing is written, nothing is loaded
            yml.write_text(before)
            with mock.patch.object(win, "_ask_write_source", return_value=None):
                card._write()
            self.assertEqual(yml.read_text(), before)
            self.assertEqual(sm.get_current_profile(), "WriteP")
            # 3) load the linked profile and write it
            with patch_name(m, "_proc_running", return_value=False), \
                    mock.patch.object(win, "_ask_write_source", return_value="profile"), \
                    mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Ok):
                card._write()
            self.assertEqual(sm.get_current_profile(), "WriteQ")
            self.assertIn("PROTON_ENABLE_NVAPI", yml.read_text())
            # 4) the editor already holds the linked profile: no question at all
            with patch_name(m, "_proc_running", return_value=False), \
                    mock.patch.object(win, "_ask_write_source", side_effect=AssertionError("asked")), \
                    mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Yes):
                card._write()
        finally:
            for k in ("DXVK_ASYNC", "PROTON_ENABLE_NVAPI"):
                win.set_env_var(k, "")
            for n in ("WriteP", "WriteQ"):        # no saved profile = nothing to ask about on close
                sm.delete_profile(n)
            win._set_dirty(False)
            win._switch_tab(win.TAB_DRS)

    def test_drift_add_to_user_catalog(self):
        m = self.m
        w = m.UpstreamDriftWidget()
        self.assertEqual(w._filter.itemText(1), "Fork-only")
        self.assertFalse(w._src_checks["dxvk-sarek"].isChecked())            # forks are opt-in
        self.assertTrue(w._src_checks["dxvk"].isChecked())
        row = {"src": "DXVK-Sarek", "kind": "dxvk.conf key", "name": "ddraw.guiKey", "status": "fork",
               "where": "src/ddraw/ddraw_options.cpp:3", "note": "", "base": "dxvk", "fork_cat": "DXVK Forks",
               "blob_url": "https://github.com/pythonlover02/DXVK-Sarek/blob/main/x#L3",
               "ctx": {"rel": "src/ddraw/ddraw_options.cpp", "line": 3,
                       "text": 'x = config.getOption<bool>("ddraw.guiKey", true);'}}
        w._rows = [row]
        w._filter.setCurrentIndex(1)
        self.assertEqual(w._table.rowCount(), 1)
        self.assertEqual(w._table.item(0, 3).text(), "FORK")
        self.assertFalse(w._btn_add.isEnabled())
        w._table.selectRow(0)
        self.pump()
        self.assertTrue(w._btn_add.isEnabled())
        seen = {}

        def run(dlg):                                    # what the user does: check the prefilled form, press Save
            seen.update(name=dlg._forms[0]["name"], type=dlg._type.currentText(), opts=dlg._opts.text(),
                        group=dlg._group.currentText(), desc=dlg._desc.toPlainText())
            dlg._desc.setPlainText("[DXVK-Sarek] edited")
            dlg._accept()
            return dlg.result()

        with mock.patch.object(m.DriftAddDialog, "exec", run):
            w._add_selected()
        self.assertEqual((seen["type"], seen["opts"], seen["group"]),
                         ("enum", "True, False", "🗿 DirectDraw (d7vk/Sarek)"))
        path = m.user_catalog_path()
        self.assertEqual(path, HOME / ".config/drstool/user_catalog.json")
        rec = json.loads(path.read_text())["dxvk_conf_keys"][0]
        self.assertEqual((rec["key"], rec["kind"], rec["opt"], rec["desc"]),
                         ("ddraw.guiKey", "enum", ["True", "False"], "[DXVK-Sarek] edited"))
        self.assertEqual(w._table.rowCount(), 0)                             # saved rows count as reviewed
        self.assertIn("restart", w._status.text())
        # manage dialog: lists it, 'Copy as JSON' works, delete removes it
        dlg = m.UserCatalogDialog()
        self.assertEqual(dlg._table.item(0, 1).text(), "ddraw.guiKey")
        dlg._table.selectRow(0)
        dlg._copy_json()
        self.assertIn('["ddraw.guiKey", "enum", ["True", "False"]', m.QApplication.clipboard().text())
        with mock.patch.object(m.QMessageBox, "question", return_value=m.QMessageBox.Yes):
            dlg._delete()
        self.assertEqual(json.loads(path.read_text())["dxvk_conf_keys"], [])
        # user-defined source: checkbox appears in the Forks row and the source is scannable
        with mock.patch.object(m.DriftSourceDialog, "exec", lambda self: (self._repo.setText("me/my-dxvk"),
                                                                           self._accept(), self.result())[2]):
            w._add_source()
        self.assertIn("user-me-my-dxvk", w._src_checks)
        self.assertEqual(json.loads(path.read_text())["sources"][0]["repo"], "me/my-dxvk")
        self.assertEqual(next(s for s in m.DRIFT_SOURCES if s["key"] == "user-me-my-dxvk")["base"], "dxvk")
        dlg.deleteLater()
        w.deleteLater()


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class UiPolishTests(unittest.TestCase):
    """Sliding nav pill + compact tabs, page cross-fade, list empty hint, empty-state cards."""

    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def pump(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            self.app.processEvents()
            if time.time() >= end:
                break
            time.sleep(0.01)

    def test_frametime_plot_caches_only_the_current_width(self):
        from drstool_gui.frametime import FrametimePlot

        plot = FrametimePlot()
        frames = [16.0] * 20
        plot.set_series([("A", frames, 16.0, 320.0), ("B", frames, 16.0, 320.0)])
        for width in (400, 620, 480):
            plot.resize(width, 200)
            plot.grab()
            self.assertEqual(len(plot._buckets), 2)
            self.assertTrue(all(len(buckets) == width - 54 for buckets in plot._buckets.values()))

    def test_frametime_load_serializes_captures_and_keeps_latest_per_slot(self):
        from threading import Event
        from drstool_gui import frametime

        widget = frametime.FrametimeWidget()
        self.addCleanup(widget.deleteLater)
        entered, release = Event(), Event()
        loaded = []
        real_load = frametime.load_plot_capture
        with tempfile.TemporaryDirectory() as td:
            paths = {name: str(Path(td) / f"{name}.csv")
                     for name in ("old_a", "superseded_a", "latest_a", "b")}
            for path in paths.values():
                Path(path).write_text("frametime\n" + "16.5\n" * 10)

            def load(path, *, cancelled):
                loaded.append(path)
                if path == paths["old_a"]:
                    entered.set()
                    release.wait(5)
                return real_load(path, cancelled=cancelled)

            with mock.patch.object(frametime, "load_plot_capture", side_effect=load):
                widget.load_file(0, paths["old_a"])
                try:
                    self.assertTrue(entered.wait(2))
                    widget.load_file(1, paths["b"])
                    widget.load_file(0, paths["superseded_a"])
                    widget.load_file(0, paths["latest_a"])
                    self.assertEqual(loaded, [paths["old_a"]])
                finally:
                    release.set()
                    while (worker := widget._capture_loader) is not None:
                        self.assertTrue(worker.wait(5000))
                        self.pump()
            self.assertEqual(loaded, [paths["old_a"], paths["b"], paths["latest_a"]])
            self.assertEqual([edit.text() for edit in widget._edits], [paths["latest_a"], paths["b"]])

    def test_frametime_clear_discards_result_already_waiting_for_delivery(self):
        from drstool_gui.frametime import FrametimeWidget

        widget = FrametimeWidget()
        self.addCleanup(widget.deleteLater)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "capture.csv"
            path.write_text("frametime\n" + "16.5\n" * 10)
            widget.load_file(0, str(path))
            self.assertTrue(widget._capture_loader.wait(5000))
            widget._clear_capture(0)
            self.pump()
            self.assertIsNone(widget._capture_loader)
            self.assertIsNone(widget._data[0])
            self.assertEqual(widget._edits[0].text(), "")

    def test_nav_pill_follows_the_checked_tab(self):
        from drstool_gui.widgets import NavSegment, NavTab
        seg = NavSegment()
        tabs = [NavTab(t, "\u25c8") for t in ("One", "Second tab", "Third")]
        for t in tabs:
            seg.add_tab(t)
        tabs[0].setChecked(True)
        seg.show()
        self.pump()
        self.assertEqual(seg._pill.geometry(), tabs[0].geometry())
        tabs[2].click()                             # one click is enough
        self.assertFalse(tabs[0].isChecked())
        self.assertTrue(tabs[2].isChecked())
        self.assertEqual(sum(t.isChecked() for t in tabs), 1)
        self.pump(0.4)                                   # the slide is 190 ms
        self.assertEqual(seg._pill.geometry(), tabs[2].geometry())
        tabs[0].click()                             # switching to the left must also work
        self.assertEqual(sum(t.isChecked() for t in tabs), 1)
        self.pump(0.4)
        self.assertEqual(seg._pill.geometry(), tabs[0].geometry())
        tabs[2].click()
        self.pump(0.4)
        tabs[2].set_badge("12")                          # the tab grows: the pill follows
        self.pump(0.05)
        self.assertEqual(seg._pill.geometry(), tabs[2].geometry())
        seg.close()

    def test_nav_selection_is_exclusive_in_both_directions(self):
        from drstool_gui.widgets import NavSegment, NavTab
        seg = NavSegment()
        tabs = [NavTab(t) for t in ("Settings", "Games", "Tools")]
        for tab in tabs:
            seg.add_tab(tab)
        seg.resize(360, 40)
        seg.show()
        tabs[0].setChecked(True)
        self.pump(0.02)
        for index in (2, 1, 0, 2, 0):
            tabs[index].click()
            self.assertIs(seg._group.checkedButton(), tabs[index])
            self.assertEqual([i for i, tab in enumerate(tabs) if tab.isChecked()], [index])
            self.pump(0.25)
            self.assertEqual(seg._pill.geometry(), tabs[index].geometry())
        # An active tab must not be toggled off by clicking it again.
        tabs[0].click()
        self.assertEqual([i for i, tab in enumerate(tabs) if tab.isChecked()], [0])
        seg.close()

    def test_nav_tabs_compact_levels(self):
        from drstool_gui.widgets import NavSegment, NavTab
        seg = NavSegment()
        tabs = [NavTab(t, "\u25c8") for t in ("One", "Second tab")]
        for t in tabs:
            seg.add_tab(t)
        tabs[1].setChecked(True)
        full = [t.minimumWidth() for t in tabs]
        seg.set_compact(1)                               # titles without glyphs
        self.assertTrue(all(t._glyph.isHidden() and not t._title.isHidden() for t in tabs))
        self.assertTrue(all(t.minimumWidth() < f for t, f in zip(tabs, full)))
        seg.set_compact(2)                               # only the checked tab keeps its title
        self.assertLess(tabs[0].minimumWidth(), full[0])
        self.assertEqual(tabs[1].minimumWidth(), full[1])
        tabs[0].click()                              # the title moves with the selection
        self.assertEqual(tabs[0].minimumWidth(), full[0])
        self.assertLess(tabs[1].minimumWidth(), full[1])
        seg.set_compact(3)                               # no titles at all
        self.assertTrue(all(t._title.isHidden() and not t._glyph.isHidden() for t in tabs))
        seg.set_compact(0)
        self.assertEqual([t.minimumWidth() for t in tabs], full)

    def test_fade_stack_switches_at_once_and_removes_its_veil(self):
        from PySide6.QtWidgets import QLabel
        from drstool_gui import theme
        from drstool_gui.motion import FadeStack
        st = FadeStack()
        for text in ("a", "b", "c"):
            st.addWidget(QLabel(text))
        st.resize(200, 100)
        st.setCurrentIndex(1)                            # hidden: plain switch
        self.assertIsNone(st._veil)
        st.show()
        self.pump()
        st.setCurrentIndex(2)
        self.assertEqual(st.currentIndex(), 2)           # the page itself changes synchronously
        self.assertIsNotNone(st._veil)
        st.setCurrentWidget(st.widget(0))                # a second switch mid-fade replaces the veil
        self.assertEqual(st.currentIndex(), 0)
        self.pump(0.4)
        self.assertIsNone(st._veil)
        with mock.patch.dict(theme.APPEARANCE, {"animations": False}):
            st.setCurrentIndex(1)
            self.assertIsNone(st._veil)
        self.assertEqual(st.count(), 3)                  # the veil never becomes a page
        st.close()

    def test_empty_list_shows_a_hint(self):
        from PySide6.QtWidgets import QListWidget
        from drstool_gui.widgets import make_list_item, setup_sidebar_list
        lw = QListWidget()
        setup_sidebar_list(lw)
        lw.resize(300, 400)
        lw.show()
        self.pump()
        self.assertTrue(lw.empty_hint.isVisible())
        lw.addItem(make_list_item("DLSS-SR Preset", "x"))
        self.assertFalse(lw.empty_hint.isVisible())
        lw.setProperty("filterText", "dlss")             # the delegate paints the match mark
        lw.grab()
        lw.clear()
        self.assertTrue(lw.empty_hint.isVisible())
        lw.empty_hint.set_text("No games found", "Rescan")
        self.assertEqual(lw.empty_hint._title.text(), "No games found")
        lw.close()

    def test_empty_state_cards_emit_their_action(self):
        from drstool_gui.widgets import EmptyState
        es = EmptyState()
        got = []
        es.action.connect(got.append)
        for key in ("palette", "filter", "import", "recipes"):
            es._cards[key].click()
        self.assertEqual(got, ["palette", "filter", "import", "recipes"])
        es.show()
        es.set_action_visible("filter", False)
        self.assertFalse(es._cards["filter"].isVisible())
        es.set_content("\u25c8", "Title", "Hint")
        self.assertEqual(es._title.text(), "Title")
        es.close()


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class DllVersionScanTests(unittest.TestCase):
    def test_marker_crossing_chunk_boundary_takes_precedence(self):
        from io import BytesIO
        from drstool_gui import dll_manager

        data = b"xxxxxABCDEFGHIJ"
        with mock.patch.object(dll_manager, "_DLL_SCAN_CHUNK", 8):
            self.assertEqual(dll_manager._find_dll_marker(BytesIO(data), len(data),
                                                        [b"BC", b"ABCDEFGHIJ"]), 5)

    def test_scan_recognizes_later_markers_and_markerless_shims(self):
        from drstool_gui import dll_manager

        comp = next(c for c in dll_manager.PD_COMPONENTS if c["id"] == "dxvk")
        rows = [
            ("d3d11.dll", b"\x00" * 31 + b"DXVK\x00v3.1.1\x00", "v3.1.1"),
            ("d3d11.dll", b"DXVK" + b"\x00" * 8192 + b"DXVK\x00v3.2.0\x00", "v3.2.0"),
            ("d3d11.dll", b"DXVK: \x003.2.1\x00", "3.2.1"),
            ("d3d10core.dll", b"\x00" * 31 + b"D3D11CoreCreateDevice\x00", ""),
            ("d3d10core.dll", b"Wine builtin DLL\x00D3D11CoreCreateDevice\x00", None),
        ]
        with tempfile.TemporaryDirectory() as td, mock.patch.object(dll_manager, "_DLL_SCAN_CHUNK", 32):
            for name, data, expected in rows:
                with self.subTest(expected=expected):
                    path = Path(td) / name
                    path.write_bytes(data)
                    self.assertEqual(dll_manager._scan_dll_version(path, comp), expected)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class DllManagerSelectionTests(unittest.TestCase):
    """A single tick must install to that game's prefix, not the previously active row."""

    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from types import SimpleNamespace
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTreeWidgetItem
        from drstool_gui.dll_manager import DllGameState, DllManagerWidget
        self.Qt = Qt
        self._tmp = tempfile.TemporaryDirectory(prefix="drstool-dll-target-")
        # No scan should run: the fixture provides the found games directly.
        with mock.patch("drstool_gui.dll_manager.QTimer.singleShot"):
            self.widget = DllManagerWidget()
        self.states = []
        self.items = []
        for i in range(3):
            pfx = Path(self._tmp.name) / f"game{i}" / "pfx"
            (pfx / "drive_c" / "windows").mkdir(parents=True)
            game = SimpleNamespace(key=f"game-{i}", name=f"Test game {i}",
                                   prefix=pfx, prefix_manager="Wine", launcher="Custom")
            st = DllGameState(game, SimpleNamespace(dlls=[], anti_cheat=[], truncated=False))
            it = QTreeWidgetItem([game.name])
            it.setData(0, Qt.UserRole, game.key)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked)
            self.widget._states[game.key] = st
            self.widget._items[game.key] = it
            self.widget._tree.addTopLevelItem(it)
            self.states.append(st)
            self.items.append(it)

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self._tmp.cleanup()

    def test_one_checked_game_wins_over_stale_current_row(self):
        self.widget._tree.setCurrentItem(self.items[0])
        self.items[2].setCheckState(0, self.Qt.Checked)
        self.assertIs(self.widget._tricks_target_state(), self.states[2])
        with mock.patch("drstool_gui.winetricks_dialog.WinetricksDialog") as cls, \
             mock.patch.object(self.widget, "scan") as scan:
            self.widget._open_tricks()
            cls.assert_called_once_with(self.states[2].game.prefix,
                                        self.states[2].game.name, self.widget, shared_with=[])
            cls.return_value.exec.assert_called_once()
            scan.assert_called_once_with(only=[self.states[2].game])

    def test_windows_libraries_names_games_sharing_the_prefix(self):
        self.states[0].game.prefix = self.states[2].game.prefix
        self.widget._tree.setCurrentItem(self.items[2])
        with mock.patch("drstool_gui.winetricks_dialog.WinetricksDialog") as cls, \
             mock.patch.object(self.widget, "scan"):
            self.widget._open_tricks()
            self.assertEqual(cls.call_args.kwargs["shared_with"], ["Test game 0"])

    def test_row_selection_without_ticks_is_sufficient(self):
        self.widget._tree.setCurrentItem(self.items[1])
        self.assertIs(self.widget._tricks_target_state(), self.states[1])

    def test_multi_checked_games_require_the_target_row_to_be_highlighted(self):
        self.items[0].setCheckState(0, self.Qt.Checked)
        self.items[2].setCheckState(0, self.Qt.Checked)
        self.widget._tree.setCurrentItem(self.items[1])
        self.assertIsNone(self.widget._tricks_target_state())
        self.widget._tree.setCurrentItem(self.items[2])
        self.assertIs(self.widget._tricks_target_state(), self.states[2])

    def test_prefix_without_dxvk_stays_visible_for_windows_libraries(self):
        self.widget._apply_filter_item(self.items[0])
        self.assertFalse(self.items[0].isHidden())
        self.states[0].game.prefix = None
        self.widget._apply_filter_item(self.items[0])
        self.assertTrue(self.items[0].isHidden())


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class WinetricksDialogTests(unittest.TestCase):
    """Runs the real worker against a fake winetricks on PATH (no network, no Wine)."""

    def setUp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory(prefix="drstool-wt-")
        self.root = Path(self._tmp.name)
        self.prefix = self.root / "game" / "pfx"
        (self.prefix / "drive_c" / "windows").mkdir(parents=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = self.bin / "winetricks"
        fake.write_text('#!/bin/sh\necho "WINEPREFIX=$WINEPREFIX args=$*"\n')
        fake.chmod(0o755)
        self._old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self._old_path}"

    def tearDown(self):
        os.environ["PATH"] = self._old_path
        self._tmp.cleanup()

    def test_install_runs_tool_with_prefix_and_selected_verbs(self):
        from drstool_gui.winetricks_dialog import WinetricksDialog
        dlg = WinetricksDialog(self.prefix, "Test Game")
        self.assertTrue(dlg._run_btn.isEnabled() is False)        # nothing selected yet
        self.assertTrue(dlg.set_checked("xact"))
        self.assertTrue(dlg.set_checked("vcrun2022"))
        self.assertTrue(dlg._run_btn.isEnabled())
        self.assertIn("-q vcrun2022 xact", dlg._cmd.text())       # the command is previewed
        dlg._run()
        dlg._worker.wait(10000)
        self.app.processEvents()
        text = dlg._log.toPlainText()
        self.assertIn(f"WINEPREFIX={self.prefix} args=-q vcrun2022 xact", text)
        self.assertIn("✓ done", text)
        dlg.close()

    def test_shared_prefix_asks_before_installing(self):
        from PySide6.QtWidgets import QMessageBox
        from drstool_gui.winetricks_dialog import WinetricksDialog
        dlg = WinetricksDialog(self.prefix, "Test Game", shared_with=["Other Game"])
        self.assertTrue(dlg.set_checked("vcrun2022"))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            dlg._run()
        self.assertIn("Other Game", ask.call_args.args[2])
        self.assertIsNone(dlg._worker)                           # declined: nothing started
        dlg.close()

    def test_every_winetricks_library_is_listed_searchable_and_selectable(self):
        from drstool_core import winetricks as wt
        from drstool_gui.winetricks_dialog import WinetricksDialog
        verbs = {e["verb"] for e in wt.catalog()}
        self.assertGreaterEqual(len(verbs), 300)
        for v in ("vcrun2022", "vcrun6", "d3dx9_43", "d3dcompiler_47", "dotnet48", "xact_x64", "mfc140",
                  "msxml6", "faudio", "physx", "dxvk", "vkd3d", "quartz", "gdiplus"):
            self.assertIn(v, verbs)
        (self.prefix / "winetricks.log").write_text("vcrun2022\nd3dx9\n")
        dlg = WinetricksDialog(self.prefix, "Test Game")
        dlg._view.setCurrentIndex(dlg._view.findData("__all"))
        self.assertEqual(len(dlg._items), len(verbs))             # nothing is dropped from the list
        self.assertEqual(dlg._items["vcrun2022"].text(2), "✓ installed")
        dlg._search.setText("d3dx9_4")
        self.assertEqual(sorted(dlg._items), ["d3dx9_40", "d3dx9_41", "d3dx9_42", "d3dx9_43"])
        dlg.set_checked("d3dx9_43")
        dlg._search.setText("")                                   # the selection survives the filter
        self.assertEqual(dlg._selected(), ["d3dx9_43"])
        dlg._view.setCurrentIndex(dlg._view.findData("__inst"))
        self.assertEqual(sorted(dlg._items), ["d3dx9", "vcrun2022"])
        dlg.close()

    def test_suggestions_from_a_log_preselect_the_right_library(self):
        from drstool_core import winetricks as wt
        found = dict(wt.suggest_from_text(
            "info: start\nerr:module:import_dll Library MSVCP140.dll (which is needed by x.exe) not found\n"
            "err:module: Library d3dx9_43.dll not found\nerr: all fine here\n"))
        self.assertEqual(sorted(found), ["d3dx9", "vcrun2022"])
        from drstool_gui.winetricks_dialog import WinetricksDialog
        dlg = WinetricksDialog(self.prefix, "Test Game", suggest=list(found.items()) + [("nonsense", "x")])
        self.assertEqual(dlg._selected(), ["d3dx9", "vcrun2022"])
        self.assertTrue(dlg._run_btn.isEnabled())
        dlg.close()

    def test_force_flag_and_unknown_verbs(self):
        from drstool_core import winetricks as wt
        with mock.patch.object(wt.shutil, "which", lambda n: f"/usr/bin/{n}"):
            p = wt.plan(self.prefix, ["vcrun2022"], force=True)
            self.assertEqual(p.argv, ["/usr/bin/winetricks", "-q", "--force", "vcrun2022"])
            with self.assertRaises(ValueError):
                wt.plan(self.prefix, ["--self-update"])


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class FieldCheckTests(unittest.TestCase):
    def test_live_warning_marks_invalid_hex(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication, QLabel, QLineEdit
        QApplication.instance() or QApplication([])
        from drstool_core.validate import check_hex
        from drstool_gui.field_check import watch
        edit, label = QLineEdit(), QLabel()
        check = watch(edit, check_hex, label)
        edit.setText("1F")
        self.assertTrue(check())
        self.assertNotIn("#d9534f", edit.styleSheet())
        self.assertFalse(label.isVisible())
        edit.setText("ZZ")
        self.assertFalse(check())
        self.assertIn("#d9534f", edit.styleSheet())
        self.assertIn("hex", label.text())
        edit.setText("")
        self.assertTrue(check())


if __name__ == "__main__":
    unittest.main()
