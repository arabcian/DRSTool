"""Signed catalog packages: build, check, install, fall back. No Qt required; needs ssh-keygen."""
import copy
import hashlib
import io
import json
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

from drstool_core import catalog, catalog_package as cp, driver_advisor, i18n  # noqa: E402

NEW = "2099.1.2"


def keygen(folder: Path, name: str) -> str:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(folder / name)], check=True)
    return " ".join((folder / f"{name}.pub").read_text().split()[:2])


def sign(raw: bytes, key: Path, namespace: str = cp.NAMESPACE) -> bytes:
    return subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace],
                          input=raw, capture_output=True, check=True).stdout


def edited(raw: bytes, name: str, change) -> bytes:
    """The package with one file changed and its hash made right again."""
    doc = json.loads(raw)
    data = json.loads(doc["files"][name]["text"])
    data = change(data) or data
    text = json.dumps(data)
    doc["files"][name] = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "text": text}
    return json.dumps(doc).encode()


def add_variable(data):
    new = copy.deepcopy(data["PROTON_ENV_VARS"][0])
    new["name"] = "PROTON_FROM_PACKAGE"
    data["PROTON_ENV_VARS"].append(new)


@unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen is not installed")
class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._keys = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._keys.cleanup)
        cls.keys = Path(cls._keys.name)
        cls.public, cls.other = keygen(cls.keys, "key"), keygen(cls.keys, "other")
        cls.raw = edited(cp.build(NEW), "env_vars.json", add_variable)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("DRSTOOL_BUILTIN_CATALOG", None)
        signers = mock.patch.object(cp, "SIGNERS", (self.public,))
        signers.start()
        self.addCleanup(signers.stop)
        self.forget()
        self.addCleanup(self.forget)

    @staticmethod
    def forget():
        """What a restart does."""
        for cached in (catalog.package, i18n._turkish_catalog, driver_advisor.notes):
            cached.cache_clear()

    def put(self, date=NEW, raw=None, signature=None):
        raw = self.raw if raw is None else raw
        folder = cp.folder() / date
        folder.mkdir(parents=True)
        (folder / cp.NAME).write_bytes(raw)
        (folder / f"{cp.NAME}.sig").write_bytes(sign(raw, self.keys / "key") if signature is None else signature)

    def names(self):
        self.forget()
        return {v.name for group in catalog.env_var_groups().values() for v in group}

    def served(self, raw, signature):
        def open_url(url, **_kw):
            return io.BytesIO(signature if url.endswith(".sig") else raw)
        return open_url

    # -- signature ---------------------------------------------------------------
    def test_signature(self):
        good = sign(self.raw, self.keys / "key")
        cp.verify(self.raw, good)
        cp.verify(self.raw, good, (self.other, self.public))
        for raw, signature, signers in ((self.raw + b" ", good, None), (self.raw, good, (self.other,)),
                                        (self.raw, sign(self.raw, self.keys / "other"), None),
                                        (self.raw, sign(self.raw, self.keys / "key", "file"), None),
                                        (self.raw, b"", None), (self.raw, b"junk", None), (self.raw, good, ())):
            with self.assertRaises(cp.CatalogError):
                cp.verify(raw, signature, signers)

    def test_no_ssh_keygen(self):
        with mock.patch.dict(os.environ, {"PATH": str(self.data)}), self.assertRaisesRegex(cp.CatalogError, "OpenSSH"):
            cp.verify(self.raw, b"x")

    # -- content -----------------------------------------------------------------
    def test_a_package_passes_the_checks_of_the_built_in_catalog(self):
        self.assertEqual(catalog.problems(catalog.builtin), [])
        package = cp.parse(self.raw)
        self.assertEqual(catalog.problems(package.read), [])
        for name in cp.FILES:
            if name != "env_vars.json":
                self.assertEqual(package.read(name), catalog.builtin(name), name)

    def test_rules_with_regular_expressions_are_never_part_of_it(self):
        for name in ("log_rules.json", "crash_signatures.json", "tm_tools.json"):
            self.assertNotIn(name, cp.FILES)
            self.assertNotIn(name, json.loads(self.raw)["files"])

    def test_damaged_or_unsuitable_content(self):
        doc = json.loads(self.raw)

        def without(key):
            return json.dumps({k: v for k, v in doc.items() if k != key}).encode()

        def twice(data):
            data["PROTON_ENV_VARS"].append(data["PROTON_ENV_VARS"][0])
        bad = {
            "not json": b"{", "not utf-8": b"\xff", "list": b"[]", "deep": b"[" * 200000, "no date": without("date"),
            "no files": without("files"), "no minimum": without("min_version"),
            "other format": json.dumps({**doc, "drstool_catalog": 2}).encode(),
            "path as date": json.dumps({**doc, "date": "../../x"}).encode(),
            "newer program": json.dumps({**doc, "min_version": "2099.1.1"}).encode(),
            "wrong hash": self.raw.replace(b"PROTON_FROM_PACKAGE", b"PROTON_FROM_ATTACKR"),
            "duplicate": edited(self.raw, "env_vars.json", twice),
            "lost group": edited(self.raw, "env_vars.json", lambda d: {k: v for k, v in d.items() if k != "FLM_ENV_VARS"}),
            "lost generation": edited(self.raw, "gpu_archs.json", lambda d: d[1:]),
            "unknown field": edited(self.raw, "gamescope_flags.json", lambda d: [{**d[0], "future": 1}, *d[1:]]),
            "wrong type": edited(self.raw, "drs_settings.json", lambda d: {"a": 1}),
            "text not a string": edited(self.raw, "translations_tr.json", lambda d: {"a": 1}),
            "empty news": edited(self.raw, "whats_new.json", lambda d: {"releases": []}),
        }
        for what, raw in bad.items():
            with self.subTest(what), self.assertRaises(cp.CatalogError):
                cp.parse(raw)

    # -- installed ---------------------------------------------------------------
    def test_a_package_is_used_and_gone_when_deleted(self):
        before = self.names()
        self.put()
        self.assertEqual(self.names(), before | {"PROTON_FROM_PACKAGE"})
        self.assertEqual(cp.status()["in_use"], NEW)
        with mock.patch.dict(os.environ, {"DRSTOOL_BUILTIN_CATALOG": "1"}):
            self.assertEqual(self.names(), before)
        shutil.rmtree(cp.folder())
        self.assertEqual(self.names(), before)

    def test_every_reader_goes_through_the_package(self):
        raw = edited(self.raw, "driver_notes.json", lambda d: d["notes"].clear())
        raw = edited(raw, "translations_tr.json", lambda d: {"Only in the package": "Yalnızca pakette"})
        self.put(raw=raw)
        self.forget()
        self.assertEqual(driver_advisor.notes(), [])
        self.assertEqual(i18n.translate("Only in the package", "tr"), "Yalnızca pakette")
        self.assertEqual(i18n.translate("Catalog update", "tr"), "Katalog güncelleme")     # the program's own text

    def test_bad_packages_leave_the_built_in_catalog_in_use(self):
        before = self.names()
        cases = {"unsigned": dict(signature=b""), "someone else's": dict(signature=sign(self.raw, self.keys / "other")),
                 "damaged": dict(raw=self.raw[:5000]), "too old": dict(raw=cp.build("2020.1.1")),
                 "as old as the program": dict(raw=cp.build())}
        for what, kw in cases.items():
            with self.subTest(what):
                self.put(**kw)
                self.assertEqual(self.names(), before)
                self.assertEqual(list(cp.status()["not_used"]), [NEW])
                shutil.rmtree(cp.folder())
        (cp.folder() / NEW).mkdir(parents=True)                     # an empty folder
        self.assertEqual(self.names(), before)

    def test_a_bad_newest_package_falls_back_to_the_one_before(self):
        self.put()
        self.put("2099.1.3", signature=b"")
        self.assertIn("PROTON_FROM_PACKAGE", self.names())
        self.assertEqual(cp.rollback(), "2099.1.3")
        self.assertEqual(cp.rollback(), NEW)
        self.assertIsNone(cp.rollback())

    # -- update ------------------------------------------------------------------
    def test_fetch_compare_install(self):
        signature = sign(self.raw, self.keys / "key")
        package = cp.fetch(self.served(self.raw, signature))
        self.assertTrue(cp.is_newer(package, None))
        self.assertEqual(cp.compare(catalog.builtin, package.read), {"env": {"added": ["PROTON_FROM_PACKAGE"]}})
        self.assertFalse(cp.folder().exists())                       # nothing is written by looking
        cp.install(package)
        cp.install(package)                                          # again is fine
        self.assertEqual([p.name for p in cp.folder().iterdir()], [NEW])
        self.assertIn("PROTON_FROM_PACKAGE", self.names())
        self.assertFalse(cp.is_newer(package, cp.newest()))

    def test_only_the_last_packages_stay(self):
        for day in range(1, 6):
            raw = cp.build(f"2099.1.{day}")
            cp.install(cp.fetch(self.served(raw, sign(raw, self.keys / "key"))))
        self.assertEqual(cp.status()["installed"], ["2099.1.5", "2099.1.4", "2099.1.3"])

    def test_fetch_refuses_what_is_unsigned_or_too_large(self):
        for raw, signature in ((self.raw, b"x"), (b"x" * (cp.MAX_BYTES + 1), b"x"), (self.raw, b"x" * (cp.MAX_SIGNATURE + 1))):
            with self.assertRaises(cp.CatalogError):
                cp.fetch(self.served(raw, signature))

    def test_without_a_key_nothing_is_asked_or_used(self):
        self.put()
        with mock.patch.object(cp, "SIGNERS", ()):
            self.assertNotIn("PROTON_FROM_PACKAGE", self.names())
            with self.assertRaises(cp.CatalogError):
                cp.fetch(mock.Mock(side_effect=AssertionError("asked the network")))

    # -- release -----------------------------------------------------------------
    def test_release_script(self):
        def run(key):
            env = {**os.environ, "CATALOG_SIGNING_KEY": key, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}
            return subprocess.run(["bash", str(ROOT / "scripts/build-catalog.sh"), str(self.data)],
                                  capture_output=True, text=True, env=env)
        self.assertEqual(run("").returncode, 0)
        self.assertEqual(list(self.data.iterdir()), [])
        result = run((self.keys / "key").read_text())               # a key the source does not list
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("PRIVATE KEY", result.stdout + result.stderr)
        raw = (self.data / cp.NAME).read_bytes()
        cp.verify(raw, (self.data / f"{cp.NAME}.sig").read_bytes())
        self.assertEqual(raw, cp.build())


if __name__ == "__main__":
    unittest.main()
