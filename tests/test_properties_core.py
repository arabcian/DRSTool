"""Property tests (random input) for the Qt-free parsers that read and write the user's files.

A rule that finds a bug gets its smallest failing input as an @example, so it stays covered."""
import json
import sys
import unittest
import zlib
import base64
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _props  # noqa: E402,F401
import yaml  # noqa: E402
from hypothesis import example, given, strategies as st  # noqa: E402

from drstool_core import share_code, steam_shortcuts as ss, yaml_merge  # noqa: E402

# ── binary VDF ───────────────────────────────────────────────────────────────

_cbytes = st.binary(max_size=12).map(lambda b: b.replace(b"\0", b"x"))
_leaf = st.one_of(
    st.tuples(st.just(ss.T_STR), _cbytes.map(lambda b: b + b"\0")),
    st.tuples(st.sampled_from((ss.T_INT, ss.T_PTR, ss.T_COLOR, ss.T_FLOAT)), st.binary(min_size=4, max_size=4)),
    st.tuples(st.just(ss.T_U64), st.binary(min_size=8, max_size=8)))


def _map_bytes(children):
    return st.tuples(st.lists(children, max_size=4), st.sampled_from((ss.T_END, ss.T_END_ALT))).map(
        lambda t: b"".join(t[0]) + bytes([t[1]]))


_entry = st.recursive(
    st.tuples(_cbytes, _leaf).map(lambda t: bytes([t[1][0]]) + t[0] + b"\0" + t[1][1]),
    lambda kids: st.tuples(_cbytes, _map_bytes(kids)).map(lambda t: b"\0" + t[0] + b"\0" + t[1]),
    max_leaves=12)


class ShortcutsVdf(unittest.TestCase):
    @given(_map_bytes(_entry))
    @example(b"\x00shortcuts\x00\x0b\x08")              # a map closed with 0x0B came back closed with 0x08
    @example(b"\x03f\x00\x00\x00\xa0\x7f\x08")          # signalling NaN: float conversion set its quiet bit
    @example(b"\x08\x08")                               # extra end markers were dropped
    def test_parse_dump_is_byte_identical(self, data):
        self.assertEqual(ss.dump(ss.parse(data)), data)

    @given(st.binary(max_size=200))
    def test_garbage_only_raises_vdf_error(self, data):
        try:
            ss.parse(data)
        except ss.VdfError:
            pass

    @given(st.lists(st.text(st.characters(exclude_characters="\0", exclude_categories=("Cs",)), min_size=1)
                    .filter(lambda s: s.strip()), min_size=1, max_size=5, unique_by=str.strip),
           st.text(st.characters(exclude_characters="\0", exclude_categories=("Cs",))))
    def test_updating_one_shortcut_keeps_the_others(self, names, options):
        root = ss.KV([("shortcuts", ss.KV())])
        for n in names:
            ss.upsert_shortcut(root, n, "/games/x.exe", launch_options="old")
        before = {x.name: x for x in ss.list_shortcuts(root)}
        _id, created = ss.upsert_shortcut(root, names[0], "/games/x.exe", launch_options=options)
        self.assertFalse(created)
        after = {x.name: x for x in ss.list_shortcuts(ss.parse(ss.dump(root)))}
        self.assertEqual(after.pop(names[0].strip()).launch_options, options)
        before.pop(names[0].strip())
        self.assertEqual(after, before)


# ── share codes ──────────────────────────────────────────────────────────────

_env_name = st.from_regex(r"[A-Z_][A-Z0-9_]{0,12}", fullmatch=True)
_value = st.text(st.characters(exclude_characters="\0", exclude_categories=("Cs",)), max_size=30)
_flags = st.fixed_dictionaries({}, optional={
    "--output-width": st.integers(1, 9999).map(str), "--rt": st.just(""), "mangohud": st.just("mangohud --dlsym")})
_profile = st.fixed_dictionaries({
    "settings": st.dictionaries(st.from_regex(r"0x[0-9a-f]{8}", fullmatch=True),
                                st.integers(0, 2**32 - 1).map(hex), max_size=5),
    "arch": st.sampled_from((None, "AD100")),
    "env_vars": st.dictionaries(_env_name, _value, max_size=5),
    "gamescope_enabled": st.booleans(),
    "gamescope_flags": _flags,
}).filter(lambda p: any(p.values()))
_HOME = "/home/user"
_path_value = st.lists(st.sampled_from((_HOME, "/", ":", "/mnt", "games", '"', "-I", ",", " ", "=", "2", ";")),
                       max_size=6).map("".join)


def _code(raw: bytes) -> str:
    return share_code.PREFIX + base64.urlsafe_b64encode(zlib.compress(raw)).decode().rstrip("=")


class ShareCodes(unittest.TestCase):
    @given(_profile, st.text(max_size=20))
    @example({"settings": {"0x1": "0x1"}}, "\ud800")    # lone surrogate in the name: UnicodeEncodeError
    def test_round_trip(self, profile, name):
        got = share_code.decode("see: " + share_code.wrap(share_code.encode(name, profile)) + "\n")
        self.assertNotIn("\ud800", got.name)
        self.assertEqual(got.profile, share_code.sanitize_profile(profile)[0])
        self.assertFalse(got.dropped)

    @given(_path_value)
    @example("/mnt/home/user/games")                    # became "/mnt~/games"
    @example('"/home/user/games"')                      # came back as '"~/games"'
    @example("-I/home/user/")
    @example("/home/user:/home/user/x")                 # the first entry kept the user's name
    def test_home_folder_survives_the_round_trip(self, value):
        code = share_code.encode("p", {"env_vars": {"A": value, "B": "1"}}, home=_HOME)
        self.assertEqual(share_code.decode(code, home=_HOME).profile["env_vars"]["A"], value)

    @given(st.text(share_code.PREFIX + "abcXYZ019-_= \n", max_size=60), st.booleans())
    def test_damaged_code_only_raises_share_code_error(self, text, prefixed):
        with self.assertRaises(share_code.ShareCodeError):
            share_code.decode((share_code.PREFIX if prefixed else "") + text)

    @given(st.recursive(st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=5),
                        lambda kids: st.lists(kids, max_size=3) | st.dictionaries(
                            st.sampled_from(("v", "name", "profile", "settings", "arch", "env_vars", "tags",
                                             "gamescope_flags", "gamescope_enabled", "A", "--rt")), kids), max_leaves=15))
    def test_any_json_decodes_or_raises_share_code_error(self, doc):
        for d in (doc, {"v": 1, "profile": doc}):
            try:
                share_code.decode(_code(json.dumps(d).encode()))
            except share_code.ShareCodeError:
                pass

    def test_deeply_nested_json_is_a_share_code_error(self):     # was a RecursionError
        with self.assertRaises(share_code.ShareCodeError):
            share_code.decode(_code(b"[" * 200_000))


# ── Lutris YAML ──────────────────────────────────────────────────────────────

_word = st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True)
_plain = st.text(st.characters(min_codepoint=32, max_codepoint=0x17f, exclude_characters="\x7f",
                               exclude_categories=("Cc",)), max_size=20)
_scalar = st.one_of(_plain, st.sampled_from(("on", "off", "yes", "1", "0x10", "1e3", "~", "null", "12:30", "# x", "a: b")))


@st.composite
def _lutris_doc(draw):
    """(text, comments) of a Lutris-like config: DRSTool's `system` plus sections it never touches."""
    q = lambda s: json.dumps(s, ensure_ascii=False)  # noqa: E731  JSON strings are YAML strings
    comments, lines = [], []

    def comment():
        comments.append(f"# keep-{len(comments)}")
        return comments[-1]

    lines.append(comment())
    lines.append("game:")
    lines.append(f"  exe: {q(draw(_scalar))}  {comment()}")
    for i, v in enumerate(draw(st.lists(_scalar, max_size=3))):
        lines.append(f"  own{i}: {q(v)}")
    lines.append("wine:")
    lines += ["  overrides:", f"    d3d11: n,b  {comment()}", "  dxvk: false"]
    lines.append("system:")
    lines.append(f"  gamemode: true  {comment()}")
    env = draw(st.dictionaries(_word.map(lambda w: "USER_" + w.upper()), _scalar, max_size=3))
    if env:
        lines.append("  env:")
        lines += [f"    {k}: {q(v)}  {comment()}" for k, v in env.items()]
    return "\n".join(lines) + "\n", comments


class LutrisYaml(unittest.TestCase):
    @given(_lutris_doc(), st.dictionaries(_env_name.map(lambda n: "DX_" + n), _scalar, max_size=4),
           st.dictionaries(st.sampled_from(("gamescope", "mangohud", "gamescope_flags")),
                           st.booleans() | _scalar, max_size=3))
    def test_merge_keeps_foreign_keys_and_comments(self, doc, env, system):
        text, comments = doc
        out = yaml_merge.merge_lutris_yaml(text, system, env)[0]
        for c in comments:
            self.assertIn(c, out)
        before, after = yaml.safe_load(text), yaml.safe_load(out)
        for key, value in system.items():
            self.assertEqual(after["system"].pop(key), value)
        for key, value in env.items():                  # what Lutris will read: always the same string
            self.assertEqual(after["system"]["env"].pop(key), value)
        if not after["system"].get("env"):
            after["system"].pop("env", None)
        self.assertEqual(after, before)
        # a second write of the same profile changes nothing
        self.assertEqual(yaml_merge.merge_lutris_yaml(out, system, env)[0], out)
        # and taking DRSTool's own keys out again leaves the user's configuration
        gone = yaml_merge.merge_lutris_yaml(out, {}, {}, owned={"system": system, "env": env})[0]
        self.assertEqual(yaml.safe_load(gone), before)
        for c in comments:
            self.assertIn(c, gone)


if __name__ == "__main__":
    unittest.main()
