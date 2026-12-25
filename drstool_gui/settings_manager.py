"""SettingsManager: the editor state (DRS values, arch, env vars, gamescope) and profile
persistence.
"""

import logging
import json
import hashlib
from drstool_core.file_transactions import file_lock
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, Signal

from drstool_core import profile_store
from drstool_core.fsutil import atomic_write
from drstool_core.models import GPUArch

from .base import _as_dict
from .catalog_data import GPU_ARCHS
from .gamescope import normalize_gs_flags
from .i18n import tr
from .links import LINKS
from .lookup import canonical_drs_key, canonical_drs_value, drs_lookup
from .profile_io import unique_profile_name
from .state import base_chain, layer_diff, resolve_layers

_log = logging.getLogger(__name__)


# ============================================================================
# Settings Manager
# ============================================================================

class SettingsManager(QObject):
    settings_changed = Signal()
    arch_changed = Signal()
    profile_loaded = Signal(str)
    # Fired only when the profile *list itself* (names/current) changes —
    # save/load/delete. Previously ProfileManagerWidget rebuilt its whole
    # list on every settings_changed, i.e. on every single DRS setting edit,
    # even though the set of saved profiles hadn't changed at all.
    profiles_changed = Signal()
    profile_save_error = Signal(str)
    # Fired after profiles.json was (re)written or (re)read by us; the external-change watcher uses it.
    disk_written = Signal()
    # Emitted after a profile was written successfully (drives the
    # "unsaved changes" indicator back to clean).
    profile_saved = Signal(str)

    def __init__(self, *, read_only: bool = False):
        super().__init__()
        self._settings: Dict[str, str] = {}
        self._arch: Optional[GPUArch] = None
        self._profiles: Dict[str, Dict] = {}
        self._last_disk_sha = None
        self._file = profile_store.ProfileFile({})     # format of the file on disk
        self._current_profile: Optional[str] = None
        self._loaded_env_vars: Dict[str, str] = {}
        self._loaded_gamescope_enabled = False
        self._loaded_gamescope_flags: Dict[str, str] = {}
        self.load_warnings: List[str] = []
        # profile_save_error fires from the constructor before MainWindow has
        # connected it, so the message would be lost; MainWindow re-emits this.
        self.startup_notice: str = ""
        self._load_profiles(read_only=read_only)

    def get_setting(self, setting_id: str) -> Optional[str]:
        return self._settings.get(setting_id)

    def get_settings_list(self) -> Dict[str, str]:
        return self._settings.copy()

    def set_setting(self, setting_id: str, value: str):
        self._settings[setting_id] = value
        self.settings_changed.emit()

    def remove_setting(self, setting_id: str):
        if setting_id in self._settings:
            del self._settings[setting_id]
            self.settings_changed.emit()


    def reset_everything(self):
        """Clear DRS settings, GPU arch, and the active-profile marker in one
        go. Used by the 'Reset All' button. Replaces the previous pattern of
        clearing the settings + set_arch(None) separately (which fired
        settings_changed twice) and reaching into the private
        self._current_profile field directly from OutputBarWidget."""
        self._settings.clear()
        self._arch = None
        self._current_profile = None
        self.arch_changed.emit()
        self.settings_changed.emit()
        self.profiles_changed.emit()  # "current profile" highlight must clear too

    def get_arch(self) -> Optional[GPUArch]:
        return self._arch

    def replace_state(self, settings: Dict[str, str], arch_code: Optional[str]):
        """Swap DRS settings + arch in one go (undo/redo, imports): one signal each."""
        self._settings = dict(settings)
        self._arch = next((a for a in GPU_ARCHS if a.code == arch_code), None) if arch_code else None
        self.arch_changed.emit()
        self.settings_changed.emit()

    def set_arch(self, arch: Optional[GPUArch]):
        self._arch = arch
        self.arch_changed.emit()
        self.settings_changed.emit()

    def get_settings_string(self) -> str:
        pairs = [f"{k}={v}" for k, v in self._settings.items() if v is not None]
        return ",".join(pairs)

    def get_full_env_string(self) -> str:
        parts = []
        if self._arch:
            parts.append(f"DXVK_NVAPI_GPU_ARCH={self._arch.code}")
        settings_str = self.get_settings_string()
        if settings_str:
            parts.append(f"DXVK_NVAPI_DRS_SETTINGS={settings_str}")
        return " ".join(parts)

    def _has_profile_layers(self) -> bool:
        return any(isinstance(p, dict) and p.get("base") for p in self._profiles.values())

    def get_profile(self, name: str):
        """Resolve one profile using the same rules as the full profile list."""
        profile = self._profiles.get(name)
        if isinstance(profile, dict) and self._has_profile_layers():
            return resolve_layers(self._profiles, name)
        return profile

    def get_profiles(self) -> Dict[str, Dict]:
        """Profiles as they apply (a layered profile merged with its base chain)."""
        if not self._has_profile_layers():
            return self._profiles
        return {n: resolve_layers(self._profiles, n) if isinstance(p, dict) else p
                for n, p in self._profiles.items()}

    def get_raw_profiles(self) -> Dict[str, Dict]:
        """Original (unmerged) layers for tracing per-key provenance."""
        return json.loads(json.dumps(self._profiles))

    def get_base(self, name: str) -> Optional[str]:
        p = self._profiles.get(name)
        return p.get("base") if isinstance(p, dict) else None

    def children_of(self, name: str) -> List[str]:
        """Profiles that build on `name`, directly or through another layer."""
        return [n for n in self._profiles if n != name and name in base_chain(self._profiles, n)]

    def set_base(self, name: str, base: Optional[str]) -> bool:
        """Make `name` a layer on `base` (stores only its differences), or None to flatten it.
        The profile's resulting settings do not change."""
        if name not in self._profiles or (base and (base not in self._profiles
                                                    or name in base_chain(self._profiles, base))):
            return False
        snapshot = self._checkpoint_profiles()
        self._profiles[name] = self._layered(name, resolve_layers(self._profiles, name), base)
        return self._commit_profiles(snapshot)

    def set_env(self, name: str, env_vars: Dict[str, str]) -> bool:
        """Replace the environment variables a profile results in; a layer keeps storing only
        what differs from its base."""
        if not isinstance(self._profiles.get(name), dict):
            return False
        snapshot = self._checkpoint_profiles()
        full = dict(resolve_layers(self._profiles, name), env_vars=dict(env_vars))
        self._profiles[name] = self._layered(name, full, self.get_base(name))
        return self._commit_profiles(snapshot)

    def set_meta(self, name: str, notes: str, tags: List[str]) -> bool:
        """Free-text notes ("why these settings") and tags of a profile."""
        if not isinstance(self._profiles.get(name), dict):
            return False
        snapshot = self._checkpoint_profiles()
        p = self._profiles[name]
        for k, v in (("notes", notes.strip()), ("tags", [t.strip() for t in tags if t.strip()])):
            if v:
                p[k] = v
            else:
                p.pop(k, None)
        return self._commit_profiles(snapshot)

    def _layered(self, name: str, full: dict, base: Optional[str]) -> dict:
        meta = {k: v for k, v in (self._profiles.get(name) or {}).items() if k in ("notes", "tags")}
        full = {k: v for k, v in full.items() if k not in ("base", "unset", "notes", "tags")}
        if not base:
            return dict(full, **meta)
        return dict(layer_diff(resolve_layers(self._profiles, base), full), base=base, **meta)

    def get_current_profile(self) -> Optional[str]:
        return self._current_profile

    def _checkpoint_profiles(self):
        """Snapshot memory before an operation that may lose a save race."""
        return (json.loads(json.dumps(self._profiles)), self._current_profile)

    def _commit_profiles(self, snapshot) -> bool:
        if not self._save_profiles():
            self._profiles, self._current_profile = snapshot
            return False
        self.profiles_changed.emit()
        return True

    def save_profile(self, name: str, env_vars: Optional[Dict] = None,
                     gamescope_enabled: bool = False,
                     gamescope_flags: Optional[Dict[str, str]] = None):
        snapshot = self._checkpoint_profiles()
        self._profiles[name] = self._layered(name, {
            "settings": self._settings.copy(),
            "arch": self._arch.code if self._arch else None,
            "env_vars": env_vars.copy() if env_vars else {},
            "gamescope_enabled": gamescope_enabled,
            "gamescope_flags": gamescope_flags.copy() if gamescope_flags else {},
        }, self.get_base(name))
        self._current_profile = name
        if self._commit_profiles(snapshot):
            self.profile_saved.emit(name)
            return True
        return False

    def load_profile(self, name: str) -> bool:
        if name not in self._profiles:
            return False
        profile = self.get_profile(name)
        if not isinstance(profile, dict):
            # Hand-edited/corrupt entry — refuse to load rather than crash
            # on profile.get(...) below.
            self.profile_save_error.emit(
                f'Profile "{name}" is malformed in profiles.json and cannot be loaded.'
            )
            return False
        # One spelling per ID (catalog form) so the sidebar dot and the enum
        # button highlight match even for hand-written / .nip-derived profiles.
        # Values too: a .nip/hand-written "0x00000001" must match the catalog's
        # "0x1" or the enum/preset button never lights up and a click on it
        # sets instead of toggling off. JSON null entries are dropped (they
        # used to become the literal string "None" in the launch line).
        self._settings = {canonical_drs_key(k): canonical_drs_value(drs_lookup(k), v)
                          for k, v in _as_dict(profile.get("settings")).items()
                          if v is not None and str(v).strip()}
        self.load_warnings: List[str] = []
        arch_code = profile.get("arch")
        if arch_code:
            self._arch = next((a for a in GPU_ARCHS if a.code == str(arch_code).strip().upper()), None)
            if self._arch is None:
                self.load_warnings.append(f"unknown GPU arch “{arch_code}” ignored")
        else:
            self._arch = None
        self._current_profile = name
        self._loaded_env_vars = _as_dict(profile.get("env_vars"))
        self._loaded_gamescope_enabled = bool(profile.get("gamescope_enabled", False))
        self._loaded_gamescope_flags, bad = normalize_gs_flags(profile.get("gamescope_flags"))
        if bad:
            self.load_warnings.append("unknown gamescope flag(s) ignored: " + ", ".join(bad))
        self.profile_loaded.emit(name)
        self.settings_changed.emit()
        self.arch_changed.emit()
        return True

    def get_loaded_env_vars(self) -> Dict:
        """Returns env vars from the last loaded profile."""
        return self._loaded_env_vars

    def get_loaded_gamescope_enabled(self) -> bool:
        """Returns gamescope enabled state from the last loaded profile."""
        return self._loaded_gamescope_enabled

    def get_loaded_gamescope_flags(self) -> Dict[str, str]:
        """Returns gamescope flag values from the last loaded profile."""
        return self._loaded_gamescope_flags

    def rename_profile(self, old: str, new: str) -> bool:
        new = new.strip()
        if not new or old not in self._profiles or (new in self._profiles and new != old):
            return False
        if new == old:
            return True
        snapshot = self._checkpoint_profiles()
        # keep the visual order stable: rebuild the dict with the key swapped
        self._profiles = {(new if k == old else k): v for k, v in self._profiles.items()}
        for p in self._profiles.values():
            if isinstance(p, dict) and p.get("base") == old:
                p["base"] = new
        if self._current_profile == old:
            self._current_profile = new
        if not self._commit_profiles(snapshot):
            return False
        LINKS.rename_profile(old, new)        # the games written from it follow the new name
        return True

    def duplicate_profile(self, name: str) -> Optional[str]:
        if name not in self._profiles:
            return None
        new = unique_profile_name(f"{name} copy", self._profiles)
        snapshot = self._checkpoint_profiles()
        self._profiles[new] = json.loads(json.dumps(self._profiles[name]))
        return new if self._commit_profiles(snapshot) else None

    def import_profiles(self, profiles: Dict[str, dict]) -> List[str]:
        """Add profiles, renaming on name clashes. Returns the names used."""
        snapshot = self._checkpoint_profiles()
        added = []
        for name, prof in profiles.items():
            nm = unique_profile_name(name, self._profiles)
            self._profiles[nm] = json.loads(json.dumps(prof))
            added.append(nm)
        if added and not self._commit_profiles(snapshot):
            return []
        return added

    def delete_profile(self, name: str):
        if name in self._profiles:
            snapshot = self._checkpoint_profiles()
            for child in self._profiles:               # layers on it keep their settings, flattened
                if child != name and self.get_base(child) == name:
                    self._profiles[child] = self._layered(child, resolve_layers(self._profiles, child), None)
            del self._profiles[name]
            if self._current_profile == name:
                self._current_profile = None
            if self._commit_profiles(snapshot):
                LINKS.drop_profile(name)

    # ── Profile file location ────────────────────────────────────────────────
    # Moved to XDG_CONFIG_HOME to match the other tools in this toolbox
    # (ryzenadj_gui.py etc. all use ~/.config/<tool>/...), instead of a
    # dotfile directly in $HOME. Old installs are migrated once, in-place.
    _OLD_PROFILES_PATH = Path.home() / ".drs_configurator_profiles.json"

    @staticmethod
    def _profiles_path() -> Path:
        config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "drstool"
        return config_dir / "profiles.json"

    @staticmethod
    def _file_sha(path: Path) -> Optional[str]:
        try:
            with path.open("rb") as f:
                return hashlib.file_digest(f, "sha256").hexdigest()
        except FileNotFoundError:
            return None

    def _load_profiles(self, *, read_only: bool = False):
        data_file = self._profiles_path()
        try:
            if not data_file.exists() and self._OLD_PROFILES_PATH.exists():
                # One-time migration from the old ~/.drs_configurator_profiles.json
                with open(self._OLD_PROFILES_PATH, "r", encoding="utf-8") as f:
                    legacy = profile_store.parse(f.read())
                self._profiles = legacy.profiles
                if not read_only:
                    self._save_profiles()
                return
            if data_file.exists():
                raw = data_file.read_bytes()
                self._file = profile_store.parse(raw)
                self._profiles = self._file.profiles
                self._last_disk_sha = hashlib.sha256(raw).hexdigest()
                if self._file.newer:
                    self.startup_notice = self._newer_text()
                    self.profile_save_error.emit(self.startup_notice)
        except Exception:
            _log.debug("ignored error", exc_info=True)
            # Corrupt or unreadable file. Starting with an empty in-memory set
            # is fine, but the very next save_profile() would rewrite the file
            # and destroy whatever was recoverable in it — so move it aside
            # first instead of merely leaving it "untouched".
            moved = ""
            try:
                if not read_only and data_file.exists():
                    bad = data_file.with_name(
                        f"profiles.json.corrupt-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
                    os.replace(data_file, bad)
                    moved = " " + tr("The unreadable file was kept as {value_1}.").format(value_1=bad.name)
            except OSError:
                pass
            self._profiles = {}
            msg = tr("Could not read profiles from {value_1} — starting with no profiles this session.").format(
                value_1=data_file) + moved
            self.startup_notice = msg
            self.profile_save_error.emit(msg)

    def _newer_text(self) -> str:
        return tr("profiles.json was written by a newer DRSTool (format {value_1}, this one knows {value_2}). "
                  "Profiles can be used but not changed; update DRSTool to edit them.").format(
            value_1=self._file.schema, value_2=profile_store.SCHEMA)

    # ── Profile history (snapshots of the state each save replaces) ──────────
    _HISTORY_KEEP = 60

    @staticmethod
    def _history_dir() -> Path:
        return SettingsManager._profiles_path().parent / "history"

    def list_snapshots(self) -> List[Path]:
        try:
            return sorted(self._history_dir().glob("profiles-*.json"), reverse=True)
        except OSError:
            return []

    def _snapshot_old(self, data_file: Path, new_text: str):
        """Keep the file we are about to overwrite, unless nothing actually changes."""
        try:
            if not data_file.exists():
                return
            old = data_file.read_bytes()
            if not old.strip() or old == new_text.encode("utf-8"):
                return
            hd = self._history_dir()
            hd.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            (hd / f"profiles-{stamp}.json").write_bytes(old)
            for p in sorted(hd.glob("profiles-*.json"))[:-self._HISTORY_KEEP]:
                p.unlink(missing_ok=True)
        except OSError:
            pass

    def restore_profile(self, name: str, data) -> bool:
        if not isinstance(data, dict):
            return False
        snapshot = self._checkpoint_profiles()
        self._profiles[name] = json.loads(json.dumps(data))
        return self._commit_profiles(snapshot)

    def restore_all_profiles(self, profiles: Dict) -> bool:
        if not isinstance(profiles, dict):
            return False
        snapshot = self._checkpoint_profiles()
        self._profiles = json.loads(json.dumps(profiles))
        if self._current_profile not in self._profiles:
            self._current_profile = None
        return self._commit_profiles(snapshot)

    def disk_differs(self) -> bool:
        """profiles.json was written by something else and not reloaded yet."""
        return self._file_sha(self._profiles_path()) != self._last_disk_sha

    def reload_from_disk(self, merge: bool) -> str:
        """Adopt an externally modified profiles.json. merge=True keeps our profiles on
        name conflicts and only adds the ones that exist solely on disk."""
        data_file = self._profiles_path()
        try:
            raw = data_file.read_bytes()
            disk_file = profile_store.parse(raw)
            disk = disk_file.profiles
            disk_sha = hashlib.sha256(raw).hexdigest()
        except Exception as ex:
            self.disk_written.emit()
            return tr("profiles.json on disk is unreadable ({value_1}) — kept the in-memory profiles.").format(
                value_1=ex)
        if merge and not disk_file.newer:
            snapshot = self._checkpoint_profiles()
            previous_sha, previous_file = self._last_disk_sha, self._file
            self._file = disk_file
            added = [n for n in disk if n not in self._profiles]
            clash = [n for n in disk if n in self._profiles and disk[n] != self._profiles[n]]
            for n in added:
                self._profiles[n] = disk[n]
            self._last_disk_sha = disk_sha  # explicit user-approved merge
            ok = self._commit_profiles(snapshot)
            if not ok:
                self._last_disk_sha, self._file = previous_sha, previous_file
            return (tr("Merged: {value_1} profile(s) added from disk, {value_2} differing one(s) kept as in DRSTool.").format(
                        value_1=len(added), value_2=len(clash)) + ("" if ok else " " + tr("(save failed)")))
        self._profiles = disk
        self._file = disk_file
        self._last_disk_sha = disk_sha
        if self._current_profile not in self._profiles:
            self._current_profile = None
        self.disk_written.emit()
        self.profiles_changed.emit()
        if disk_file.newer:
            return self._newer_text()
        return tr("Reloaded {value_1} profile(s) from disk.").format(value_1=len(disk))

    def _save_profiles(self) -> bool:
        """Write atomically, but reject stale saves from another DRSTool window."""
        data_file = self._profiles_path()
        if self._file.newer:
            self.profile_save_error.emit(self._newer_text())
            return False
        try:
            data_file.parent.mkdir(parents=True, exist_ok=True)
            text = profile_store.dump(profile_store.ProfileFile(self._profiles, meta=self._file.meta))
            with file_lock(data_file):
                current = self._file_sha(data_file)
                if current != self._last_disk_sha:
                    raise RuntimeError('profiles.json was modified by another process; '
                                       'reload or merge it before saving')
                profile_store.keep_old_copy(data_file, self._file.schema)
                self._snapshot_old(data_file, text)
                atomic_write(data_file, text)
                self._file.schema = profile_store.SCHEMA
                self._last_disk_sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
            self.disk_written.emit()
            return True
        except Exception as e:
            self.profile_save_error.emit(f'Failed to save profiles to {data_file}: {e}')
            return False
