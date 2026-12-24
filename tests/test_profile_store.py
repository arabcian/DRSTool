"""profiles.json format: schema number, upgrade, newer and broken files (no Qt needed)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drstool_core import profile_store as ps  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "profiles"


class ProfileStoreTests(unittest.TestCase):
    def test_every_stored_schema_reads_as_the_same_profiles(self):
        want = json.loads((DATA / "v1.json").read_text())
        for number in range(1, ps.SCHEMA + 1):          # a new schema needs its example file
            doc = ps.parse((DATA / f"v{number}.json").read_bytes())
            self.assertEqual((doc.profiles, doc.schema, doc.newer), (want, number, False))

    def test_upgrade_happens_once(self):
        first = ps.dump(ps.parse((DATA / "v1.json").read_bytes()))
        self.assertEqual(json.loads(first)[ps.RESERVED], {"schema": ps.SCHEMA})
        self.assertEqual(ps.dump(ps.parse(first)), first)

    def test_an_older_drstool_still_finds_the_profiles_at_the_top_level(self):
        data = json.loads(ps.dump(ps.ProfileFile({"P": {"settings": {}}})))
        self.assertIsInstance(data[ps.RESERVED], dict)
        self.assertEqual(data["P"], {"settings": {}})

    def test_newer_file_is_readable_but_never_written(self):
        doc = ps.parse((DATA / "future.json").read_bytes())
        self.assertTrue(doc.newer)
        self.assertEqual(set(doc.profiles), {"Base", "Layer"})
        with self.assertRaises(ps.NewerSchemaError):
            ps.dump(doc)

    def test_unknown_fields_of_the_reserved_key_survive(self):
        doc = ps.from_data({ps.RESERVED: {"schema": 2, "x": 1}, "P": {}})
        self.assertEqual(json.loads(ps.dump(doc))[ps.RESERVED], {"schema": 2, "x": 1})

    def test_a_profile_with_the_reserved_name(self):
        doc = ps.from_data({ps.RESERVED: {"settings": {"0x1": "0x1"}}, "drstool": {}})
        self.assertEqual(doc.profiles, {"drstool (2)": {"settings": {"0x1": "0x1"}}, "drstool": {}})
        with self.assertRaises(ValueError):
            ps.dump(ps.ProfileFile({ps.RESERVED: {}}))

    def test_broken_files(self):
        for raw in ((DATA / "corrupt.json").read_bytes(), b"[]", b"\xff\xfe", b""):
            with self.assertRaises(ValueError):
                ps.parse(raw)

    def test_old_copy_is_made_once(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "profiles.json"
            path.write_text("one")
            ps.keep_old_copy(path, 1)
            path.write_text("two")
            ps.keep_old_copy(path, 1)
            ps.keep_old_copy(path, ps.SCHEMA)
            self.assertEqual([p.name for p in Path(td).glob("*.v*")], ["profiles.v1.json"])
            self.assertEqual((Path(td) / "profiles.v1.json").read_text(), "one")


if __name__ == "__main__":
    unittest.main()
