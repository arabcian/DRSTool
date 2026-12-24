"""Property tests (random input) for the parsers that still live in drstool_gui."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _home  # noqa: E402,F401
import _props  # noqa: E402,F401
from hypothesis import example, given, strategies as st  # noqa: E402

try:
    from drstool_gui import steam_utils as su
    from drstool_gui.launch_import import apply_ops, ops_from_parsed, parse_launch_text
    from drstool_gui.launch_line import build_launch_line
    from drstool_gui.nip_import import decode_nip_bytes, parse_nip
    from drstool_gui.state import (
        canon_flat, empty_state, layer_diff, resolve_layers, state_from_profile, state_payload)
except ImportError as ex:
    raise unittest.SkipTest(f"PySide6 not available: {ex}")

_text = st.text(st.characters(exclude_characters="\0\r", exclude_categories=("Cs",)), max_size=25)
_line = st.text(st.characters(exclude_categories=("Cs", "Cc", "Zl", "Zp")), max_size=25)
_PATH = su.STEAM_COMPAT_PATH


def _vdf(path, apps, key):
    """A Steam text VDF with one block per app; {appid: value or None (block without the key)}."""
    out, blocks, ind = [], {}, ""
    for part in path:
        out.append(f'{ind}"{part}"\n{ind}{{\n')
        ind += "\t"
    for appid, value in apps.items():
        body = f'{ind}"{appid}"\n{ind}{{\n{ind}\t"LastPlayed"\t\t"17"\n'
        if value is not None:
            body += f'{ind}\t"{key}"\t\t"{su._vdf_esc(value)}"\n'
        blocks[appid] = body + f'{ind}\t"cloud"\n{ind}\t{{\n{ind}\t\t"{key}"\t\t"nested"\n{ind}\t}}\n{ind}}}\n'
        out.append(blocks[appid])
    while ind:
        ind = ind[:-1]
        out.append(f"{ind}}}\n")
    return "".join(out), blocks


_apps = st.dictionaries(st.integers(1, 10**7).map(str), st.none() | _text, min_size=1, max_size=5)


class SteamTextVdf(unittest.TestCase):
    @given(_apps, _text, st.booleans())
    def test_setting_one_game_leaves_the_others_alone(self, apps, value, new_app):
        target = "99999999" if new_app else next(iter(apps))
        for path, key, getter, setter in (
                (su._LOCALCONFIG_APPS, "LaunchOptions", su.vdf_get_launch_options, su.vdf_set_launch_options),
                (_PATH, "name", lambda t, a: su.vdf_get_app_value(t, _PATH, a, "name"),
                 lambda t, a, v: su.vdf_set_app_value(t, _PATH, a, "name", v))):
            text, blocks = _vdf(path, apps, key)
            out = setter(text, target, value)
            self.assertEqual(getter(out, target), value)
            for appid, block in blocks.items():
                if appid != target:
                    self.assertIn(block, out)
                    self.assertEqual(getter(out, appid), apps[appid] or "")
            if apps.get(target) is not None:            # writing the old value back: the original file
                self.assertEqual(setter(out, target, apps[target]), text)
            elif new_app:
                self.assertEqual(su.vdf_remove_app_block(out, path, target), text)


_env = st.dictionaries(st.from_regex(r"X_[A-Z0-9_]{1,8}", fullmatch=True), _line, max_size=5)
_drs = st.dictionaries(st.integers(1, 2**32 - 1).map(lambda n: f"0x{n:08x}"),
                       st.integers(0, 2**32 - 1).map(hex), max_size=4)
_gs = st.fixed_dictionaries({}, optional={
    "--output-width": st.integers(1, 9999).map(str), "--rt": st.just(""),
    "--prefer-output": st.from_regex(r"[A-Za-z][A-Za-z0-9 ,'\"$-]{0,10}", fullmatch=True),
    "mangohud": st.just("mangohud --dlsym")})
_profile = st.builds(
    lambda s, a, e, on, f: {"settings": s, "arch": a, "env_vars": e, "gamescope_enabled": on,
                            "gamescope_flags": f if on else {}},
    _drs, st.sampled_from((None, "AD100", "GA100")), _env, st.booleans(), _gs)


class LaunchLines(unittest.TestCase):
    @given(_profile)
    def test_a_built_line_reads_back_as_the_same_settings(self, profile):
        state = state_from_profile(profile)
        parsed = parse_launch_text(build_launch_line(state_payload(state)))
        self.assertEqual(apply_ops(empty_state(), ops_from_parsed(parsed), True, True), state)

    @given(st.text(max_size=60) | st.lists(st.sampled_from(
        ("env", "-u", "A=1", "gamescope", "-W", "--", "taskset", "nice", "-n", "chrt", "ionice", "-c",
         "mangohud", "%command%", "strangle", "60", "'", "DXVK_NVAPI_DRS_SETTINGS=1=,=2,,x"))).map(" ".join))
    def test_any_text_is_parsed_without_a_crash(self, text):
        parse_launch_text(text)


class Layers(unittest.TestCase):
    @given(_profile, _profile)
    def test_a_layer_resolves_to_the_profile_it_was_made_from(self, base, full):
        layer = dict(layer_diff(base, full), base="base")
        got = resolve_layers({"base": base, "layer": layer}, "layer")
        self.assertEqual(canon_flat(got), canon_flat(full))

    @given(_profile, _profile, _profile)
    def test_three_layers(self, a, b, c):
        profs = {"a": a, "b": dict(layer_diff(a, b), base="a")}
        profs["c"] = dict(layer_diff(resolve_layers(profs, "b"), c), base="b")
        self.assertEqual(canon_flat(resolve_layers(profs, "c")), canon_flat(c))


class NipFiles(unittest.TestCase):
    @given(st.binary(max_size=80) | st.binary(max_size=80).map(lambda b: b"\xff\xfe" + b))
    @example(b"\xff\xfe\x00")
    def test_garbage_gives_a_readable_error(self, data):
        try:
            parse_nip(decode_nip_bytes(data))
        except ValueError as ex:
            self.assertIn("not a valid .nip", str(ex))

    @given(_line, _line, st.sampled_from(("Dword", "String", "")))
    def test_odd_field_values_do_not_crash(self, sid, value, vtype):
        from xml.sax.saxutils import escape
        text = ("<ArrayOfProfile><Profile><ProfileName>p</ProfileName><Settings><ProfileSetting>"
                f"<SettingID>{escape(sid)}</SettingID><SettingValue>{escape(value)}</SettingValue>"
                f"<ValueType>{vtype}</ValueType></ProfileSetting></Settings></Profile></ArrayOfProfile>")
        try:
            self.assertEqual(len(parse_nip(text)), 1)
        except ValueError as ex:                        # characters XML does not allow
            self.assertIn("not a valid .nip", str(ex))


if __name__ == "__main__":
    unittest.main()
