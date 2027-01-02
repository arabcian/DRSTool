# DRSTool

> ⚠️ **Use at your own risk.** DRSTool changes GPU driver settings and, optionally, system tuning parameters. Read [DISCLAIMER.md](DISCLAIMER.md) before using it.

**DRSTool** is a PySide6 (Qt6) GUI for configuring [dxvk-nvapi](https://github.com/jp7677/dxvk-nvapi) and the NVIDIA DRS (Driver Registry Settings) profile, plus a set of environment-variable builders for Wine, Proton, DXVK, VKD3D-Proton, Gamescope and NVIDIA-specific tuning. It can write the result straight into a Lutris, Steam, Heroic or Bottles game config, a `dxvk.conf` or a standalone launcher, and includes diagnostics (linter, live process check, log viewer, frametime analysis) to verify that the settings actually work.

Turkish version: [README.tr.md](README.tr.md)

![DRSTool](assets/drstool.png)

## Launch advisor: preflight, VRR/MFG pacing and version compatibility (F02/F04/F09)

The Games card now includes a **Launch advisor** tile with three read-only tools.
Checks are deliberately conservative: an unknown runtime is not reported as an
unsupported configuration, and no settings are written automatically. Reports
also work from the CLI as JSON:

```bash
drstool --preflight "Gaming" -- /path/to/game-launcher
drstool --pacing-report "Gaming" --base-fps 65 --refresh 240 --vrr-min 72 --vrr-max 240
drstool --pacing-report "Gaming" --base-fps 65 --detect-display        # refresh rate and VRR range from the connected display
drstool --compat-check "Gaming" --dxvk-version 3.0 --dxvk-build upstream
```

`--preflight` exits 1 for confirmed blocking issues, or for warnings with
`--strict`. `--compat-check` exits 1 when a setting is explicitly incompatible
with the supplied upstream/fork metadata. `--pacing-report` never changes FLM or
GPU configuration. For conservative reasoning, MFG and display FPS are not
assumed to match an FPS cap.

## Components

| Component | Path | Description |
|---|---|---|
| DRSTool GUI | `DRSTool.py`, `drstool_gui/` | Main application (entry script + PySide6 package, one module per page / feature): DRS settings, environment variables, Gamescope flags, profiles, launcher sync, diagnostics |
| drstool_core | `drstool_core/` | Qt-free code used by the GUI and the CLI: the catalog (DRS settings, env vars, gamescope flags … as JSON in `drstool_core/data/`), share codes, Steam `shortcuts.vdf`, game / DLL discovery, DLL swapping with backups (unit-tested in `tests/`) |
| vk_flip_meter (FLM) | `vk-flip-meter-main/` | Vulkan implicit layer for frame pacing on VRR panels and a precise FPS limiter. See its [README](vk-flip-meter-main/README.md) |
| lutris-game-tune | `lutris-game-tune-main/` | Pre/post-game system tuning for Lutris, CCD/CCX core isolation, and lower-nice game startup (C wrapper — setuid or polkit, see below — + Bash) |
| Packaging | `drstool-9999.ebuild`, `packaging/arch/PKGBUILD`, `pyproject.toml`, `scripts/build-appimage.sh` | Gentoo live ebuild (`games-util/drstool`), Arch `drstool-git` PKGBUILD, pip / pipx install, AppImage |

## Features

### DRS Settings
- NVIDIA DRS settings with descriptions, grouped by category
- GPU architecture selector (sets `DXVK_NVAPI_GPU_ARCH`)
- Preview of the resulting command/environment before applying

### Environment Variables
The Environment tab covers 405 variables in these groups:

- **DXVK** (incl. `DXVK_HUD` flag grid and the `DXVK_CONFIG` key picker)
- **DXVK forks**: d7vk, dxvk-low-latency, dxvk-gplasync-lowlatency, DXVK-Sarek (each labelled with the Proton fork it belongs to)
- **VKD3D-Proton** (`VKD3D_CONFIG` checkbox grid, plus debug/profile variables)
- **DXVK-NVAPI** (DRS settings, Vulkan Reflex layer, logging, NGX debug options)
- **Proton** and **Wine**, including Proton-GE, Proton-EM, Proton-CachyOS and Proton-DW specific flags
- **NVIDIA** `__GL_*` and `__NV_*` variables, PRIME / hybrid-GPU settings
- **NVIDIA Smooth Motion** (NVPresent layer) and **lsfg-vk** frame generation
- **Wayland input** flags and non-AMD game-optimization flags

Variables that take a fixed set of values are shown as checkboxes or dropdowns; free-form values are text fields.

### Gamescope
Builds `gamescope` command lines from a flag catalog (upscaling, frame pacing, input, session options). *Fill from display* enters the resolution and refresh rate of a connected display.

### Navigation and everyday helpers
- **Ctrl+K** searches every DRS setting, environment variable, GPU architecture, game, profile and tool page; **Ctrl+F** filters the current list; **Ctrl+1…7** switches the top tabs; **Ctrl+D** toggles a favorite or pins a game to the top of its list
- Every search takes the words in any order and ignores case and accents (`golge` finds *Gölge*). In the filter box **Enter** opens the first match and **↓** goes into the list
- **Ctrl+S** saves the current profile at once; the message that follows has *Undo*. Without a profile, and with **Ctrl+Shift+S**, it asks for a name. To see the changes before each save, turn that on in *Appearance*
- **Unsaved edits** survive a crash, a logout or closing the program without a profile: they are back at the next start, with a *Discard* button
- **Right-click** an entry of the DRS or Environment list to copy, pause or remove it; **Del** removes the selected one. Where the open entry differs from the saved profile, *↺ Saved: …* next to it brings the saved value back
- **Active settings** (Ctrl+E, or click the counts next to *Launch string*) lists everything in the launch string on one page: open an entry, remove it, or untick it to **pause** it. A paused entry leaves the launch string but keeps its value until you resume it, load another profile or close the program
- **Effect badge**: next to a set variable or DRS setting, and in a column of *Active settings*: *No effect*, *Overridden*, *Not supported here*, *Driver note*, *Depends* or *No known obstacle*. It merges the dependency rules, the system probe and the driver notes; a click lists the reasons and their source and can add the missing variable after a preview. Settings without a rule get no badge, and no badge proves that the game uses a setting
- **Ctrl+P** or a click on the profile name in the top bar switches profiles from any page
- **F8** folds the launch string and **F9** hides the side list when the page needs the room
- **F1** (or Ctrl+/) opens the keyboard-shortcut sheet; **Ctrl+,** opens *Appearance*. Ctrl+K also lists the last things you picked first, so the empty palette doubles as "recent"
- **Toasts**: every status message (saved, copied, applied, undone, errors) also pops up in the bottom-right corner, above the launch string, and waits while the pointer is on it. After a write to a Lutris YAML, Steam, Heroic, Bottles or `dxvk.conf` the toast carries an **Undo** button that puts the backup taken for that write back (it refuses if the file changed again in the meantime)
- **Background tasks**: the DLL Manager, Upstream drift, Cache scan, Game hints and the ProtonDB download are listed in the menu (⚙ › Background tasks) with their last progress line; the top bar shows a counter while something runs or after a failure; click an entry to jump to its page. Tasks that take a few seconds or fail raise a toast, and a desktop notification (`notify-send`, or `gdbus` as a fallback) when the window is not in front
- **Session restore**: the last profile, the *Only set* / *Favorites* chips, the selected DRS setting / variable and the open tool or sync tab come back on start (switch off in Appearance)
- **Appearance** (⚙ › Appearance, Ctrl+,): dark, light, Horizon or Titanium theme (also in *Menu › Theme*), accent colour (green, blue, cyan, violet, orange, red, pink; Horizon and Titanium start with their own and remember their choice separately), list density (compact / default / spacious) and UI scale 70–200 %. They are read at start-up; *Save & restart* relaunches after offering to save unsaved changes. The accent also colours "ok" states, which are green by default
- **Keyboard and screen readers**: Tab / Shift+Tab reach the top bar as well, a focus ring shows the focused control, and controls get accessible names (from their text, placeholder, label or tooltip) the first time they are shown
- "Only set" and "Favorites" chips narrow the lists to what is configured or starred; "New" shows the variables the latest catalog update added
- The **Lint** button checks the whole configuration for combinations that contradict each other (see Linter below). It also knows DRS: Multi-Frame Generation on a pre-RTX 50 card, Frame Generation before RTX 40, DLSS on a GTX, a GPU-arch spoof that is newer than / identical to the real card, DLSS-SR Scaling without Custom mode, DLSSG Dynamic-only settings, Smooth Motion stacked on Frame Generation
- **Undo / redo** (Ctrl+Z, Ctrl+Shift+Z / Ctrl+Y, buttons in the top bar): every change to DRS settings, arch, env vars and gamescope is one step — profile loads, imports, recipes, lint fixes and *Reset* included. Typing in one field collapses into a single step. The arrow next to Undo lists the last 30 steps; click one to jump there
- **Unsaved-changes marker is exact**: it compares the editor with the saved profile, so undoing back to the saved state clears it. Click the profile name in the top bar to see the diff and *Revert to saved*
- **Import a launch line** (Ctrl+Shift+V, the Copy-all ▾ menu, or drop text on the window): paste Steam launch options, a shell snippet, `export` lines or a bare `DXVK_NVAPI_DRS_SETTINGS` value. It decodes DRS pairs (any number spelling), the GPU arch, `env -u`, gamescope flags and `mangohud`; converts `prime-run` and `strangle N` to their env equivalents; reports wrappers and game arguments it leaves out. A checkable preview shows +new / ~change / =same per item, Merge or Replace, and a **lint forecast** of the result before you apply
- **Explain the launch line** (Copy-all ▾ menu, Ctrl+K): the current output decoded token by token with catalog descriptions; *Copy explanation* gives a Markdown list to paste into a forum post
- **✦ Recipes** (Ctrl+R): curated bundles — DLSS newest models, force DLAA, Multi-Frame 4x, DLSS indicator, Reflex for Vulkan, Smooth Motion, HDR via Wayland or gamescope, fewer shader stutters, hybrid-laptop dGPU, NTSync, low-latency DXVK. Each shows whether this machine meets its requirement and how much of it is already applied, and opens the same preview + lint forecast. Values are validated against the catalog, and what does not match is named. *Duplicate*, *Edit* and *Save editor changes as recipe* give you recipes of your own (`~/.config/drstool/recipes.json`), with conditions such as the oldest GPU generation or a driver range; share them as a `DRSTOOLR1:` code or a file. An imported recipe gets the same review as a profile code: variables that decide which code is loaded stay out unless you tick them
- Variables and DRS IDs outside the catalog (from imports or hand-edited profiles) get their own sidebar groups — *Custom (not in catalog)* / *Custom IDs* — so they stay editable and removable
- GPU Arch: the card in this machine is marked **◆ your GPU**, and the detail page says whether the chosen spoof is older, newer or identical

### Profiles
- Save and load full profiles (DRS settings + environment variables)
- Right-click a profile (or *More ▾*): Rename, Duplicate, Compare with editor, Export to file, Import from file (single-profile export or a whole `profiles.json`; name clashes get a suffix)
- **Share codes**: *Copy share code* (profile menu, or *Copy all ▾* for the current editor state) puts the whole profile on the clipboard as one line of text, `DRSTOOL1:…`, to paste into a chat or forum post. Your home folder is written as `~` and becomes the receiver's home on import. *Import share code…* (profile menu, Ctrl+K, or simply Ctrl+Shift+V / drag & drop — a share code is recognised automatically, also inside surrounding text or wrapped over several lines) shows the content, the linter result for *this* machine and asks for a name. Variables that change which libraries or layers are loaded (`LD_PRELOAD`, Vulkan layer / ICD paths, …) or values with shell syntax are flagged and left out unless you tick them
- XDG-compliant storage: `$XDG_CONFIG_HOME/drstool/` (default `~/.config/drstool/`), written atomically
- **History** (Profiles → History): every overwrite or delete of `profiles.json` keeps a snapshot (last 60) in `drstool/history/`. Browse snapshots, diff a profile against its live version, restore one profile or the whole file. A second sub-tab browses the `.bak` files written next to Lutris YAMLs (and Steam / Heroic / Bottles files) with a diff and one-click restore; a third compares any two profiles (or the current editor state)
- **Import .nip** (Profiles → Import .nip): converts an NVIDIA Profile Inspector export into `DXVK_NVAPI_DRS_SETTINGS` pairs and applies them to the editor (DWORD values only); known settings are recognised by name and their values are stored in the catalog spelling so the editor buttons light up
- **External changes**: if `profiles.json` or the selected Lutris YAML is modified outside DRSTool (another instance, a script, Lutris itself), a banner offers *Reload / Merge* (profiles) or *Refresh preview / Load into DRSTool* (Lutris). Detection is content-based, so DRSTool's own writes and a plain `touch` never raise it

### Games
The **Games** tab (Ctrl+4) lists every game DRSTool finds — Steam, Lutris, Heroic, Bottles and the folders added in the DLL Manager — grouped by launcher, with the linked profile on the right (⟳ = the game has an older version of it). The filter box searches names and profile names. Selecting a game opens its **card**, which puts together what is otherwise spread over several pages: **OptiScaler…** on the card turns OptiScaler on or off through Proton (Proton-GE, Proton-CachyOS 11): it says what stands in the way, then sets `PROTON_USE_OPTISCALER` in the linked profile after a preview. Proton downloads OptiScaler itself and no file in the game folder changes. For builds that cannot do that, *Files in the game folder…* in the same dialog downloads the newest OptiScaler release from GitHub, checks its SHA-256, shows what it would add and copies it next to the game program. Files of the game are never replaced, the needed `WINEDLLOVERRIDES` entry goes into the linked profile after a preview, and *Remove…* leaves the folder as it was, also after an interrupted installation. Neither way is offered for a game in which anti-cheat was found.

| Tile | Shows |
|---|---|
| **Profile** | the linked profile, whether the game is up to date with it, when it was last written and to which file; link / unlink a profile, *Write to game* (writes through the game's sync tab, with the usual backup; when the editor holds something other than the game's linked profile it asks — *write the editor as it is* or *load the linked profile and write it* — so work in the editor is never replaced silently), *Load in editor* |
| **Proton / Wine** | the build set in the launcher (Steam `CompatToolMapping`, Lutris `wine.version`, Heroic `wineVersion`, the bottle's runner) and, for Proton prefixes, the build that last ran it |
| **DLSS / DXVK** | DLSS SR / RR / FG and Streamline versions in the game folder, DXVK / vkd3d-proton / dxvk-nvapi in the Wine prefix ("from Proton" when Proton supplies them), an anti-cheat warning |
| **Last frametime capture** | average FPS, 1% / 0.1% lows, p99 frametime and stutters of the newest MangoHud capture named after one of the game's executables (MangoHud `output_folder`, from `MANGOHUD_CONFIG` or `MangoHud.conf`), or of a file picked for the game; *Open in Frametime* |
| **Last log errors** | the known problems (same rules as the Logs page) and the last error lines of the newest `steam-<appid>.log` / DXVK / vkd3d log of the game; *Open in Logs* |
| **ProtonDB** | tier, trending and best-reported tier, looked up when the game is opened (cached for a week). A game that is not on Steam is searched by name; a clear match is taken and remembered, otherwise the tile asks you to type the appid. *Fetch* always works; Enter in the appid box fetches the typed appid |

The card only reads files; nothing is downloaded unless you press *Fetch*.

**▶ Play** (F5 on this tab) starts a Steam, Lutris or Heroic game through its launcher. If its profile has changes that the game does not have yet, DRSTool offers to write them first.

**Steam has to be closed** while its files are written. DRSTool offers to close it, waits until it has saved its own files, writes, and offers to start it again. It never does so while a Steam game is running.

**Profile ↔ game links.** Every write from the Lutris, Steam, Heroic or Bottles sync tab (or from a card) remembers which profile went to which game, together with a fingerprint of what was written. Saving a profile then checks its games: if some of them have an older version, a toast offers **Update N games…**, which lists them (tick the ones to update) and writes the saved profile to each. The same list is in the profile's right-click menu (*Linked games…*), and the profile list shows how many games use each profile. Renaming a profile keeps its links; deleting one unlinks its games (their last write stays recorded). Writes to Steam need Steam to be closed, as in the Steam tab.

**What changed?** A page in the Games tab for "it worked yesterday": a new NVIDIA driver with its known problems, games that now run with another Proton / Wine build, DLLs that DRSTool installed and something replaced, games behind their profile, profiles with outdated settings, and new versions found by the update check. Each row says when it was noticed and has one button that fixes it or opens the right place. *Got it* removes a row; *⋯* hides a whole kind. The first run only records the starting point. The comparison runs in the background after the start and after a library scan; the `Δ` button on the top bar shows the count.

**Full backup.** *Menu › Full backup…* or `drstool --backup FILE` saves everything you made in DRSTool in one zip: profiles, which game uses which profile, personal catalog, recipes, `dxvk/` files, `flm.conf`, favorites and appearance. The dialog lists what stays out (caches, DLL backups, sessions, the draft, `/etc/lutris-game-tune.conf`). Paths of your home folder are written as `~`, and file paths of games are left out, so the file fits another computer; there, games show as *linked, not written yet*. The file can hold tokens from your environment variables, so only you can read it. Restoring shows what changes and lets you add, replace or skip each part; variables that load libraries or programs are listed first. The state before is kept under `~/.local/state/drstool/full-backups/`. A damaged file is refused before anything changes.

In the same dialog you can choose a folder that always holds one file per profile, for git or Syncthing. DRSTool never sends it anywhere. When a file there changes, a banner offers to take the change or to keep yours.

### Launchers and sync
The sync tabs write the current configuration to wherever the game is started from. Every write keeps a timestamped backup.

| Tab | What it does |
|---|---|
| **Launch line** | A runnable `env … gamescope … -- <command>` line. Optional **umu-launcher** mode wraps the command as `umu-run <exe>` and adds `PROTONPATH` (GE-Proton / UMU-Latest / an installed Proton), `GAMEID`, `STORE` and `WINEPREFIX`. Can be saved as a shell script. *Copy live line* gives `drstool --run PROFILE -- %command%` instead (see Command line) |
| **Lutris** | Reads and writes a game's YAML (`system.*` keys, env vars, Gamescope options, Lutris Game Tune commands) and imports it back ("Load from selected game"). Only keys DRSTool manages are changed; hand-written keys are preserved and the confirmation dialog lists everything that will be removed |
| **Steam** | Writes the launch options of an installed game into `localconfig.vdf` and, optionally, the **per-game Proton build** (`CompatToolMapping` in `config.vdf`): GE-Proton, Proton-CachyOS and official Valve builds are listed, "Steam default" removes the override. Steam must be closed; a read-back check runs before anything is written |
| **Heroic / Bottles** | Writes env vars and wrappers into the launcher's own per-game config |
| **dxvk.conf** | Turns the `DXVK_CONFIG` key picker into a real `dxvk.conf` in the game folder, or into `~/.config/drstool/dxvk/<name>.conf` plus `DXVK_CONFIG_FILE`. Hand-written lines are kept, DRSTool's keys live in one marked block, a diff is shown first. (vkd3d-proton has no config file; `VKD3D_CONFIG` stays an environment variable.) |
| **Add to Steam** | Adds a non-Steam game to the Steam library (`shortcuts.vdf`): a program or script with the current configuration in its launch options (a Windows `.exe` gets a Proton build pre-selected), a DRSTool launcher from the Shortcut tab, or a Lutris / Heroic game started through its launcher. Shortcuts made by DRSTool are tagged and can be edited or removed again. Steam must be closed; the file is parsed back before it is written and a `.bak` is kept |
| **Shortcut** | Creates a standalone launcher script (`~/.local/share/drstool/launchers/`) and a `.desktop` entry, optionally through lutris-game-tune (PRE → RUN → POST). The script is a snapshot of the configuration at creation time |
| **History / Import .nip** | See Profiles |

### Extra Tools
**Build and tune**
- **vk_flip_meter**: export FLM settings to `flm.conf` with automatic live reload
- **lutris-game-tune**: edit the tuner config and the per-game Lutris settings
- **DLL Manager** (replaces the former DLSS Updater and Prefix Doctor): finds the games on this system — Steam, Lutris, Heroic (Epic / GOG / Amazon / side-loaded), Bottles and folders you add — and shows, per game, the DLSS SR / RR / FG and Streamline versions it ships and the DXVK / vkd3d-proton / dxvk-nvapi versions in its Wine prefix. *Check for updates* lists every build on NVIDIA's NGX servers (staged drops included, SHA-256 checked) and the newest GitHub releases; pick a target version per component, tick games (or *select games with updates*) and *Update selected*. Only files a game already has are replaced (a Streamline install is updated as a set), symlinks are never written through, each file is swapped atomically and backed up under `~/.local/share/drstool/dll-backups/`; *Restore…* puts the originals back unless the game has replaced them since. Proton prefixes are left to Proton; games with anti-cheat are never selected automatically. *Download only…* saves the chosen DLSS / Streamline versions into a folder The **⊞ Windows libraries…** button on the top row installs **all 327 libraries of winetricks' *dlls* category** into the selected game's Wine prefix (winetricks, or protontricks for Steam/Proton games): Visual C++, DirectX / D3DX, .NET, codecs …; searchable and grouped, with the ones already in the prefix marked (from `winetricks.log`), the ★ ones games ask for most on top, and the command shown before it runs. The same window opens from the Games card (*Windows libraries…*); when the game's log says `MSVCP140.dll not found` or similar, the card offers *Fix: install vcrun2022…* with the right library already ticked. *Restore…* also removes DLLs that “install missing” added to a prefix.
- **MangoHud** and **vkBasalt**: option builders for the overlay / post-processing config
- **Tool Manager** (Extra Tools › Build & install): downloads Proton forks (GE-Proton, Proton-CachyOS, Proton-Wineland, Proton-EM, dwproton, Proton-Tkg, Luxtorpeda, Boxtron, Roberta, Steam-Play-None, SteamTinkerLaunch), Wine builds (Lutris-Wine, Kron4ek, Wine-Tkg), DXVK (release / Async / nightly) and vkd3d (proton / lutris) into Steam's `compatibilitytools.d`, Lutris, Heroic, Bottles, the umu folder or any folder you pick — the same catalogue and folder layout as [protondl](https://davidotek.github.io/protondl/), so tools installed by either program are recognised by both. Archives are SHA-512-verified where the project publishes a checksum, unpacked into a staging folder first (a failed or cancelled install leaves nothing behind) and can be updated (each installed major version on its own; optionally removing the old version), removed, or set as Steam's global default Proton. Proton-CachyOS picks the best x86-64 level your CPU supports. Set `GITHUB_TOKEN` before starting DRSTool to lift GitHub's 60 requests/hour API limit. *Move games…* switches every game that uses the selected build to another installed one, in Steam, Lutris, Heroic and Bottles at once: tick the games, read the diff, undo with one click. Either all files change or none; the Wine prefix is not touched

**Check and diagnose**
- **Linter**: finds combinations that contradict each other or cannot work on this system (e.g. `PROTON_NVIDIA_LIBS` with WoW64, FSR4 on NVIDIA, double latency stacks); many findings have a one-click fix
- **System**: NVIDIA driver, Vulkan devices, ntsync, session type and installed tools, probed once and shared with the Linter and the availability greying. Lists the connected displays too: active mode, refresh rate, VRR range and HDR, each with its source (the KDE desktop through `kscreen-doctor`, or the display's EDID in `/sys/class/drm`). What neither reports is shown as unknown. The VRR range is the display's own limit and does not prove that VRR is on
- **Cache**: sizes of the NVIDIA GL/compute, Mesa, DXVK and vkd3d-proton caches (driver caches, Steam `shadercache/<appid>` in every library, Lutris per-game caches, paths from the Env Vars tab, folders you add), with open / clear actions. When the NVIDIA driver version changes the driver-bound caches are flagged as invalid
- **Upstream drift**: downloads the current DXVK, vkd3d-proton, dxvk-nvapi, gamescope sources and `NvApiDriverSettings.h` and lists env vars, `dxvk.conf` keys, `VKD3D_CONFIG` flags, gamescope CLI flags and DRS IDs that are new upstream or gone; rows can be marked as reviewed. Env var rows marked "gone" can also mean "removed in a newer version, still valid for forks or older builds". *Catalog update…* gets a newer setting catalog (descriptions, translations, rules, recipes) from the latest DRSTool release without updating DRSTool, shows what it changes and can go back. Only a package with DRSTool's signature is used (needs `ssh-keygen`), see [docs/CATALOG_SIGNING.md](docs/CATALOG_SIGNING.md)
- **Frametime**: MangoHud CSV logs and `FLM_CSV` dumps: average FPS, 1% / 0.1% lows, percentiles, stutter and hitch counts and a frametime graph. Load a second run to compare two configurations side by side (B vs A in %)
  One sentence under the graph says what held the frame rate back: the GPU, an FPS limiter, VRAM pressure, or a GPU that is not fully used. It lists the measurements behind it and how sure it is, and links to the related setting. The game card shows the same sentence. It needs a MangoHud log with GPU load; FLM captures and logs without sensors give *Unclear*. An average CPU load hides a single busy core, so DRSTool never claims a CPU limit. The VRAM verdict needs `nvidia-smi` for the card's capacity
- **Live process**: pick the running game and compare the environment DRSTool is configured to set with what the process really received (`/proc/<pid>/environ`: ✔ match / ≠ differs / ✗ missing). Also lists the DXVK, vkd3d-proton, dxvk-nvapi, NGX / Streamline DLLs and Vulkan layers mapped into it and warns when DRS settings are configured but no NVAPI DLL is loaded
- **Check after Play**: when a game is started with ▶ Play, DRSTool looks for its process for up to 3 minutes, compares its environment with the profile written to it and shows one message; the result stays on the game card and *Show* opens the Live process page on that process. A game that is not found is reported as *could not be verified*, not as a missing setting. Games with anti-cheat are left alone unless you allow them; both switches are in *Appearance*
- **Logs**: Proton (`steam-<appid>.log`), DXVK and vkd3d-proton log viewer with severity filters, search and follow mode. Recognises common failures (NVAPI missing, nvcuda, GPU device lost, out of memory, ntsync, esync file-descriptor limit, Vulkan device/extension errors, NGX, missing DLL imports) with a hint and, where it is safe, a one-click fix. "Enable logging vars" sets `PROTON_LOG`, `PROTON_LOG_DIR` and `DXVK_LOG_PATH`
- **Game hints**: pick your game from the list (Steam, Lutris, Heroic, Bottles …; type to search) — its Steam appid is found automatically (non-Steam games are searched by name; a clear winner is taken, an ambiguous match is left to you, and the appid is remembered for that game) — and you get ProtonDB's verdict, “what to try” notes and settings you tick and apply to the Environment tab. A game that is not in the list: type its appid or name into the box. Suggestions come from three sources, each labelled in the *Source* column:
  1. *heuristic*: simple rules on the game's graphics API (e.g. `PROTON_ENABLE_NVAPI=1` for Direct3D 11/12 on NVIDIA)
  2. *system*: derived from this machine (ntsync device present, hybrid NVIDIA + iGPU → PRIME offload variables, Wayland session)
  3. engine and **ProtonDB tier** notes: Unreal / Unity / native-Vulkan / D3D9-era remarks, and which Proton build to try (stock Proton for gold/platinum, Experimental or GE-Proton for silver, GE-Proton / Proton-CachyOS or an older Valve build for bronze/borked, regression and improvement hints from the trending tier, plus the builds you already have installed)

  Only variables that exist in DRSTool's catalog are ever suggested, values already set are skipped, and results are cached for a week.

  **Games that are not on Steam** (Lutris, Heroic, Bottles, manual): type the game's name, or pick it from your launchers, and *Find appid* searches the Steam store and lists matches with a similarity score. *Use selected appid* runs the lookup; *Use + set as umu GAMEID* also fills the Launch line tab's `GAMEID` with `umu-<appid>`. A game that is not sold on Steam simply has no match (use `umu-0`).
- **Community tips ⚠**: the environment settings that ProtonDB *user reports* mention, kept on their own tab on purpose. Every mention is listed, even if only one report has it, together with the reporter's GPU and driver, Proton build, OS and kernel, verdict and report date (hover a row for CPU and RAM). Filters: NVIDIA reports only, last 6 / 12 months, and "only variables DRSTool can set"; a *Seen* column shows how many reports use the same setting. The data comes from ProtonDB's public monthly report dump (github.com/bdefore/protondb-data, ODbL): press *Download / update ProtonDB report data* once (~70 MB, indexed locally in a few seconds, last 12 months kept) and every game is then searched offline. Compare the reporter's setup with yours before trying anything. **Use at your own risk**: these are individual experiences that DRSTool has not verified; they can behave differently on other hardware, drivers, kernels, Proton builds and Linux setups and may cause crashes or lower performance. Nothing is preselected, the Apply button stays disabled until you tick an acknowledgement, and a confirmation dialog repeats the warning. Variables that are not in DRSTool's catalog are shown for information only

### Command line

Without options `drstool` starts the GUI. These options run headless (offscreen Qt, the same code as the GUI), print to stdout and exit; profile names match case-insensitively and by unique substring.

| Command | What it does |
|---|---|
| `drstool --list-profiles` | one line per profile: DRS / env counts, GPU arch, gamescope |
| `drstool --print-env PROFILE [--format steam\|shell\|export\|json]` | the launch line (`steam`: `env … -- %command%`, `shell`: `… "$@"`), `export` lines, or the full payload as JSON |
| `drstool --lint PROFILE [--strict]` | the consistency linter on that machine; exit status 1 on errors (and on warnings with `--strict`) |
| `drstool --apply PROFILE --lutris GAME [--lutris-dir DIR] [--dry-run] [-y]` | merge a profile into a Lutris game YAML exactly like the Lutris tab (backup first, hand-written keys kept). `--dry-run` prints the diff; without `-y` it asks, and without a terminal it refuses |
| `drstool --import-nip FILE [--nip-profile NAME] [--into PROFILE \| --save-as NAME]` | convert a Profile Inspector `.nip` to `DXVK_NVAPI_DRS_SETTINGS`; optionally merge it into a saved profile or store it as a new one |
| `drstool --share PROFILE` | print the profile's share code (`DRSTOOL1:…`) |
| `drstool --import-share CODE\|- [--save-as NAME] [--include-flagged]` | decode a share code (`-` reads stdin), print its content and the lint result for this machine; `--save-as` stores it |
| `drstool --run PROFILE -- COMMAND [ARG…]` | run COMMAND with the saved profile applied: its environment, and its gamescope / MangoHud wrapper in front. The profile is read at every start, so set it once (Steam launch options: `drstool --run NAME -- %command%`; Lutris: command prefix `drstool --run NAME --`) and later edits saved in DRSTool apply on the next launch without syncing again — for Steam that also means without closing it. `--run` must be the first option; the launcher needs `drstool` on its `PATH`. If the profile is missing the command is not started (exit status 2) |
| `drstool --run @game [--game-key KEY] [--strict] -- COMMAND` | the same, with the profile *linked to the game that is being started*, so one line fits every game and renaming the profile does not break it. The game is found by `--game-key`, then `SteamAppId`, then `HEROIC_APP_NAME`; for Lutris the key is needed (`lutris:<config file name>`). Tick **Live line** on a Steam / Heroic / Lutris sync page (or in Add to Steam) and DRSTool writes the line for you and removes the settings it wrote before. Without a linked profile the game starts without settings and a notification says so; with `--strict` it does not start. Not available for Flatpak / Snap launchers |
| `drstool --run @game --guard -- COMMAND` | **safe launch**: DRSTool stays in the background, records how the game ended and, after the same settings crashed it twice in a row in the first 60 seconds, starts it with the last settings that worked (a session of at least 5 minutes that ended normally), or with none when there is no such copy. A notification says so, and the game card shows the difference, a button for the Crash Lab and *Try the profile again*. Changing the profile resets the count. `DRSTOOL_NO_GUARD=1` skips it for one start. The copy is private to you in `~/.local/state/drstool/known-good/`. Also a checkbox below **Live line**. Limit: Proton ends some crashed games with exit code 0; those are not noticed |
| `drstool --profile PROFILE` | start the GUI with that profile loaded |

To try an environment value for one invocation, run
`drstool --run "My Game" --env DXVK_HUD=fps -- /path/to/launcher`.
Each `--env NAME=VALUE` before `--` overrides the profile for that launch.
Repeat the option for multiple variables. The last value for a name wins, and
`NAME=` passes an empty value. Run the command without `--env` to use the saved profile values.

`drstool --run "My Game" --with "HDR" -- COMMAND` puts a second saved profile on top of the
first for that launch: whatever it sets replaces the value of the first, everything else stays.
Repeat `--with` for more layers. `DXVK_CONFIG` and `VKD3D_CONFIG` are replaced as a whole.

Exit status: 0 ok, 1 lint errors / failed write, 2 bad arguments or not found.

#### Maintenance and safety reports

These print JSON. Only `--restore-preview --apply`, `--archive-health --remove`,
`--trial-end`, `--trial-run` and `--modernize --apply` change files.

| Command | What it does |
|---|---|
| `drstool --restore-preview BACKUP_DIR [--journal NAME] [--folder DIR]` | restore dry-run for a DLL backup (`manifest.json`, or `prefix-*.json` for prefix backups): per file the current state, the backup, the target and the action (`restore`, `remove-added`, `already-original`, `conflict`, `missing-backup`, …). Add `--apply --expect TOKEN` with the preview's token to restore; if any file changed since the preview nothing is written. Conflicts are skipped unless `--include-conflicts` (the changed file is copied aside first) |
| `drstool --prefix-map [--prefix DIR]` | games (Lutris, Bottles, Heroic, custom folders …) that share one real Wine prefix. The Winetricks window also warns when its prefix is shared |
| `drstool --record PROFILE --session-folder -- COMMAND` | logs the launch already enables (FLM CSV/log, Proton, DXVK, vkd3d, dxvk-nvapi, MangoHud `output_folder`, …) go to a folder of that session; nothing new is switched on. `drstool --session-files ID [--open]` lists or opens it |
| `drstool --apply PROFILE --lutris/--heroic/--bottles/--steam X --trial -y` | write for the next launch only: the launcher file is kept, `drstool --trial-run ID [--keep] -- COMMAND` starts the game and restores the original afterwards (or keeps the trial with `--keep`). A file changed by something else in between is left alone (`conflict`). `drstool --trials`, `drstool --trial-end ID [--keep]` |
| `drstool --migrate-runner OLD NEW [--dry-run] [-y]` | move all games from one Proton / Wine build to another, in every launcher that has the new build installed. `--migrate-runner --undo` puts the files of the last move back. Steam must be closed; the prefix is not touched |
| `drstool --tool-usage TOOL_DIR [--alternative NAME]` | games whose launcher uses a Proton / Wine build and profiles that point at it, with a write-nothing preview of moving them to another build. Removing a build in the Tool Manager lists those games too |
| `drstool --archive-health [--verify] [--remove DIR…]` | checks every saved offline archive on its own (metadata types, size, SHA-512 with `--verify`, publisher verification, last install date); deletes only the folders you name |
| `drstool --explain-setting NAME [--profile P] [--env NAME=VALUE]` | what a variable needs (layer, switch, version note), what overrides it, and the expected effect with those values: `active`, `inactive`, `overridden`, `unknown` or `not-set` |
| `drstool --storage-budget [--game-key KEY]` | space used per game by DLL / prefix backups, session folders, captures and Proton logs, plus saved archives, and how much could be cleaned. The oldest and newest sound backups and unfinished transactions are never counted as reclaimable |
| `drstool --driver-check [PROFILE] [--driver-version X]` | what the installed NVIDIA driver version means for the profiles: variables it does not read yet, and known problems a later version fixes, with that version (from NVIDIA's release notes). The linter shows the same notes for the settings in use |
| `drstool --modernize [PROFILE] [--apply]` | settings that current DXVK, vkd3d-proton and Proton releases no longer read, with their replacement (e.g. `DXVK_FRAME_RATE` → `dxvk.maxFrameRate`). Settings a fork chosen in the profile still reads are left alone. Without `--apply` nothing is written; the linter offers the same steps as one-click fixes |
| `drstool --whats-new` | what the last catalog update added and changed. The *New* chip in the Environment tab lists the new variables |
| `drstool --backup FILE` | save profiles, game links, catalog, recipes and settings in one file; an existing file is only replaced if it is such a backup |
| `drstool --restore-backup FILE [--dry-run] [-y] [--mode merge\|replace] [--part NAME=MODE]… [--drop-flagged]` | restore it. `merge` (default) adds what is missing. Parts: `profiles`, `links`, `catalog`, `recipes`, `dxvk`, `flm`, `favorites`, `appearance`; the mode of a part can also be `skip` |
| `drstool --catalog-status` / `--catalog-update [--dry-run]` / `--catalog-rollback` | which setting catalog is in use; install the newest signed one (used from the next start); remove it again. `DRSTOOL_BUILTIN_CATALOG=1` ignores installed catalogs |

### Lutris notes
Lutris writes to its own config as well; if you edit a game in both places, use the external-change banner (above) and *Load from selected game* to bring DRSTool back in sync.

### Network access
Most of DRSTool works offline. These features contact the internet only when you press their button: **Upstream drift** (GitHub raw files; *Catalog update* asks GitHub releases), **DLL Manager** › *Check for updates* / *Update* (NVIDIA NGX servers and GitHub releases), **Tool Manager** (GitHub / GitLab / Codeberg releases and the tool archives), **OptiScaler…** › *Files in the game folder…* on a game card (OptiScaler releases on GitHub), **Game hints** (ProtonDB summary and PCGamingWiki), the **Games** card's *Fetch* (ProtonDB summary), **Community tips** (the ProtonDB report dump from GitHub raw files, ~70 MB, only when you press its download button).

One check can run by itself, and only if you switch it on: *Menu › Appearance › Look for new versions* (default: never; or once a week, or only from the menu). It asks GitHub, GitLab, Codeberg and NVIDIA's NGX server for the newest version of the components installed here (DRSTool, Tool Manager builds, DLSS / Streamline files, DXVK, vkd3d-proton and dxvk-nvapi in Wine prefixes). It sends no information about you, downloads nothing, shows one notice per new version, and a version can be skipped.

### Where DRSTool keeps its files
| Path | Content |
|---|---|
| `~/.config/drstool/profiles.json`, `history/` | profiles and their snapshots; `profiles.json` carries a format number (`"$drstool": {"schema": 2}`). A file from a newer DRSTool opens read-only, and `profiles.v1.json` is the copy made before the first upgrade |
| `~/.config/drstool/game_links.json` | which profile was written to which game (Games tab) |
| `~/.config/drstool/dxvk/` | `dxvk.conf` files created in "config dir" mode |
| `~/.local/share/drstool/launchers/` | scripts created by the Shortcut tab (the `.desktop` files go to `~/.local/share/applications/drstool-*.desktop`) |
| `~/.local/state/drstool/draft.json` | unsaved edits, until they are saved or discarded |
| `~/.local/state/drstool/updates.json` | last update check, announced and skipped versions |
| `~/.local/state/drstool/last_seen.json` | what the *What changed?* page compares with |
| `~/.local/state/drstool/full-backups/` | the state before each restore |
| `~/.local/state/drstool/mirror.json` | what was written to the profile folder last |
| `~/.local/state/drstool/runner-migrations/` | launcher files before and during a *Move games* run (last 20) |
| `~/.cache/drstool/hints/`, `~/.cache/drstool/logs/` | Game hints cache; logs written when "Enable logging vars" is used |
| `~/.local/share/drstool/dll-backups/` | originals of DLLs replaced by the DLL Manager (last 10 per game) |
| `~/.local/share/drstool/catalog/` | installed catalog updates (last 3); delete the folder to use the built-in catalog |
| `~/.local/state/drstool/optiscaler/`, `~/.local/share/drstool/optiscaler/` | which OptiScaler files were added to which game; settings kept for the next installation |
| `~/.cache/drstool/optiscaler/` | the last downloaded OptiScaler release |
| `~/.cache/drstool/dll-manager/` | downloaded DLSS / Streamline builds |
| next to edited files | timestamped `.bak` copies |

(`XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME` are honoured.)

## Requirements

- Linux with an NVIDIA GPU and the proprietary driver (for DRS settings)
- Python 3.12+
- PySide6
- Optional, for specific features: `bsdtar` (libarchive) or 7-Zip (OptiScaler files), Lutris, Gamescope, Proton/Wine, a Vulkan SDK + CMake (to build FLM)

## Quick install (any distribution)

```bash
./install.sh      # interactive; run as your normal user
./uninstall.sh    # removes it again (your profiles and DLL backups are kept unless you say otherwise)
```

The installer asks where to install (just you in `~/.local`, or all users in `/usr/local`), how to get PySide6 / PyYAML if they are missing (your distribution's packages, or a private Python environment via pip), and whether to build vk_flip_meter and install lutris-game-tune (setuid or polkit). It shows a summary before changing anything, uses `sudo` only for the parts that need root, installs missing build tools with apt / dnf / pacman / zypper when you agree, and can be re-run to update. `./install.sh --help` lists the options for a non-interactive install (`--yes --user --no-flm …`). Messages are in Turkish when your locale is Turkish.

## Running from source

```bash
pip install PySide6 pyyaml
python3 DRSTool.py
```

Keep `drstool_gui/` and `drstool_core/` next to `DRSTool.py` — the GUI package and the catalog data live there.

## AppImage

One file with Python and Qt inside, for x86-64 and glibc 2.35 or newer (Ubuntu 22.04 and later). It is part of each release, next to `SHA256SUMS`:

```bash
chmod +x DRSTool-*-x86_64.AppImage && ./DRSTool-*-x86_64.AppImage
```

Launch lines that DRSTool writes name the AppImage file itself, so keep it in a fixed place and keep the `.AppImage` ending. If you move it, the game card says that the game starts a file that is gone; *Write to game* fixes it. Nothing of the AppImage's environment reaches games, Steam, `pkexec` or `nvidia-smi`. vk_flip_meter and lutris-game-tune are still built and installed separately from *Extra Tools*; their sources are copied to `~/.cache/drstool/appimage/` first, because root cannot read the mounted image. Tools such as `zstd`, `cmake` and `notify-send` are taken from your system.

To build it yourself: `python -m build --wheel`, then `scripts/build-appimage.sh dist/drstool-*.whl` on a system no newer than Ubuntu 22.04 (or in its container, as in `ci.yml`). `scripts/appimage-smoke.sh FILE` checks the result.

## Installing with pip / pipx

```bash
pipx install git+https://github.com/arabcian/DRSTool   # or: pip install --user .
drstool
```

The vk_flip_meter and lutris-game-tune sources are installed under `<prefix>/share/drstool/`, so the GUI can still build and install them.

## Distribution packages

Releases carry a package for each of these; each one is installed and started in a clean container before it is published. Download the file from the [releases page](https://github.com/arabcian/DRSTool/releases) and run:

| Distribution | Install |
| --- | --- |
| Debian 13, Ubuntu 26.04 | `sudo apt install ./drstool_*_amd64.deb` |
| Fedora 44 / 45 | `sudo dnf install ./drstool-*.fc44.x86_64.rpm` (or `fc45`) |
| openSUSE Tumbleweed | `sudo zypper install --allow-unsigned-rpm ./drstool-*.opensuse.tumbleweed.x86_64.rpm` |
| Arch Linux and derivatives | `sudo pacman -U ./drstool-*-x86_64.pkg.tar.zst` |

The packages are not signed. They contain the same parts as the Arch `drstool-git` package below; lutris-game-tune is installed from the GUI. Debian 12 and Ubuntu 24.04 do not ship PySide6: use the AppImage there.

## Installing on Arch Linux

```bash
cd packaging/arch && makepkg -si
```

Installs the GUI, the vk_flip_meter layer, the desktop entry and the icon. lutris-game-tune lives under `/usr/local` and is installed from the GUI (Extra Tools › lutris-game-tune).

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_core.py' -v     # drstool_core, no Qt needed
QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_gui -v  # GUI end-to-end, fake home folder
bash lutris-game-tune-main/tests/run-tests.sh                   # lutris-game-tune (as a normal user)
scripts/test-flm-runtime.sh                                     # FLM under the real Vulkan loader (lavapipe, vkcube, Xvfb)
```

`tests/test_properties_*.py` need `pip install hypothesis` and are skipped without it. `DRSTOOL_HYPOTHESIS=deep` runs them with many more examples.

### Releases

`drstool --version` and the bottom of the *Menu* show the version (from a git checkout also the commit). To publish one: set `VERSION` in `drstool_core/version.py`, add its entry to `CHANGELOG.md`, and push the tag `v<version>`. The release workflow stops if the three differ, runs the whole CI, and publishes the wheel, the source package, the AppImage, the distribution packages and `SHA256SUMS`.

## Installing on Gentoo

The included ebuild (`drstool-9999.ebuild`) is a live ebuild that pulls from git.

USE flags:

| Flag | Default | Effect |
|---|---|---|
| `flip-meter` | on | Build and install the vk_flip_meter Vulkan layer (C++) |
| `lto` | off | Build the layer with `-flto` (requires `flip-meter`) |
| `pgo` | off | Two-pass profile-guided optimization for the layer (requires `flip-meter`) |
| `lutris-tune` | on | Install the lutris-game-tune wrapper, script and default config |
| `polkit` | off | Install the lutris-game-tune wrapper **without setuid**: PRE/POST through `pkexec` (polkit action), RUN with only the `cap_sys_nice` file capability |

```bash
emerge --oneshot games-util/drstool
```

Note: lutris-game-tune needs a privileged wrapper — setuid root by default, or `USE=polkit` for pkexec + a file capability. The ebuild sets it up; check it with `lutris-game-tune-wrapper STATUS` (through `pkexec` in polkit mode).

## Usage notes

- Changes are applied to the selected game's configuration. Read the preview before writing.
- Settings are written to disk; they take effect on the next game launch. lutris-game-tune changes apply on the next PRE run.
- Before every write to a Lutris config, DRSTool creates a timestamped `.bak` copy next to it and keeps the most recent 5.

## Project layout

```
DRSTool.py                 entry script (starts drstool_gui.app.main)
drstool_gui/               PySide6 GUI, one module per page / feature (see below)
install.sh / uninstall.sh  interactive installer for any distribution
drstool_core/              Qt-free code: catalog (models, loader, data/*.json), share codes, Steam shortcuts, game / DLL scan, DLL swap, game info and profile ↔ game links
tests/                     unit tests (core) and offscreen GUI tests
assets/drstool.png         application icon
assets/drstool-256.png     the same icon at window size, loaded at start
assets/drstool.svg         source of the icon
data/drstool.desktop       desktop entry (pip / Arch)
drstool-9999.ebuild        Gentoo ebuild
packaging/arch/PKGBUILD    Arch Linux package (drstool-git)
pyproject.toml             pip / pipx install
CHANGELOG.md               changes per release
vk-flip-meter-main/        FLM Vulkan layer (C++, CMake)
lutris-game-tune-main/     Lutris tuner (Bash + C wrapper: setuid or polkit)
DISCLAIMER.md              risk notice
LICENSE                    MIT
```

### Catalog data

DRS settings, GPU architectures, environment variables, Gamescope flags, `dxvk.conf` keys and `VKD3D_CONFIG` flags are data, not code: `drstool_core/data/*.json` (dataclasses in `drstool_core/models.py`, loader in `drstool_core/catalog.py`). Adding a variable or a DRS setting is a JSON entry; fields that equal their default (empty description, no options …) can be left out. `CatalogTests` in `tests/test_core.py` catches duplicates and enums without options.

### GUI package layout

`drstool_gui/` has one module per page or feature, and modules only import downwards: `base`, `theme` and `widgets` at the bottom; then what the app knows about (`catalog_data`, `lookup`, `sysinfo`, `state`, `lint`, `launch_import`); then the pages (`settings_manager`, `setting_editor`, `env_widgets`, `profiles`, `launchers`, the Extra Tools pages …); `main_window`, `cli` and `app` on top. Each module starts with a docstring saying what it holds. A few functions (`lookup.env_def`, `state._gs_flag_name`, `launch_import.parse_launch_text` / `op_label`, `steam_utils.steam_compat_tools` / `steam_install_dirs`) import a page class inside the function body, where a top-level import would be circular.

### Game session recording / benchmark history (F01/F03/F05)

Opt-in foreground recording: `drstool --record PROFILE -- COMMAND` or Steam launch options
`drstool --run PROFILE --record -- %command%`.
Add `--telemetry` before `--` to log GPU temperature, power, clocks, load, VRAM and the reasons
that hold the clocks down, once a second, through the NVIDIA driver's NVML library. The readings go to
`<session id>.telemetry.csv` next to the session record and a summary into the record itself. They
are taken in a separate process, so the game runs on when the library is missing or fails. *Kernel
events…* shows the 30 seconds around an Xid, and `drstool --game-report KEY --include-telemetry`
adds the CSV to the diagnosis ZIP. View recent sessions with `drstool --sessions`,
and compare tagged capture histories with `drstool --perf-report steam:APPID` or the **Games**
card’s **Compare runs…** button. The Live process check shows a provenance column for
active editor/profile variables and the actual process environment. Normal `--run` stays
unchanged.

## License

MIT. See [LICENSE](LICENSE).

## Disclaimer

This project was developed with AI assistance. It is provided without warranty. See [DISCLAIMER.md](DISCLAIMER.md) for the full text.

## DRSTool 2026.11.19.3 — Game diagnostics and recovery

- `drstool --kernel-events steam:1091500`: read-only Xid/AER/OOM kernel events correlated with a recorded game session (temporal correlation only).
- `drstool --recovery-list`: inspect existing DRSTool profile, DLL, prefix and tool recovery records; this does **not** restore or mutate files.
- `drstool --game-report steam:1091500 --out ~/game-diagnosis.zip`: create a private, local diagnostic ZIP. Journal entries and optional game logs require explicit `--include-kernel` / `--log` flags.
- GUI: **Games → Recorded sessions** for kernel events and diagnostic export; **Extra Tools → Recovery Center** for inventory.
