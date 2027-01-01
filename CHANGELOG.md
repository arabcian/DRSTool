# Changelog

Versions are release dates (`YYYY.M.D`, with `.N` for another release on the same day).
A release is made by pushing the tag `v<version>`; its text comes from this file.

## 2027.1.1

### Changed
- Tool Manager: each installed major version of a tool is updated on its own. With Proton-CachyOS 10 and 11 both installed, a new 10.x release shows on the 10 build and a new 11.x release on the 11 build. A major that is not installed is named next to the status and in the update notice, but is not offered as an update.
- Horizon: softer, balanced colours for every accent, without neon tones. Text, buttons and outlines keep a readable contrast, also with a colour of your own.

## 2026.12.26

### Changed
- Loading another profile while the current one has unsaved changes asks first: save them, discard them, or stay. A save that fails or is cancelled keeps the editor as it is.
- The *set*, *favourite* and *new* filters and the search follow each edit at once, and the lists keep their scroll position.
- Fewer list and editor rebuilds on clicks, tab switches and filter changes.

### Fixed
- Text still being typed into a variable now counts for undo, redo, the history menu, the unsaved changes window, share codes and writing to a game. Before, it could be left out.
- A value typed just before another profile was loaded is no longer dropped without a question.

## 2026.12.25.1

### Changed
- The application icon has NVIDIA's colours: a green D and a white frame time trace on black.

## 2026.12.25

### Added
- Two new themes next to dark and light: *Horizon* (lit blue horizon, glass panels) and *Titanium* (light metal frame, black dot-matrix display). Switch in *Menu › Theme* or *Appearance*; they apply after a restart and bring their own fonts. The accent colour can be changed there too: the light of Horizon and the display of Titanium take it; *The theme's own* is the default. Dark stays the default.
- *Appearance › Accent colour › Pick a colour…*: any colour as the accent, in all four themes. One that would be hard to read is made lighter or darker as far as needed.

### Changed
- New application icon: a blue D with a frame time trace as its stem.

### Fixed
- Titanium: the large value did not appear, or kept the old value, after choosing another option or typing a number.
- Horizon and Titanium keep their own font on desktops that set the application font after the start (KDE Plasma).
- Titanium: questions and dialogs opened from the side list or the launch string bar were hard to read.
- Loading a profile keeps the open setting or variable on screen with the profile's value. Before, the entry stayed selected but its page closed, and the search could not open it again.
- The GPU Arch page follows a change made elsewhere (undo, profile, lint fix).
- A number that is not valid is no longer shown as the variable's value.
- One-click values of a number setting follow the typed number.
- Two option names that stand for the same driver value share one button; the highlight used to jump to the other one.

## 2026.12.24

First numbered release. It sums up the work since November 2026.

### Added
- Driver check and *modernize*: which settings the installed driver and current releases no longer read.
- Session recording, performance history, crash triage, setting search and Xid analysis.
- Restore preview, prefix map, trial profiles, archive health and storage budget.
- Turkish interface.
- `drstool --version`, and the version in the menu.
- `profiles.json` carries a format number. The first save keeps the old file as `profiles.v1.json`.
- Frametime page and game card: one sentence on what limits the frame rate, with the measurements behind it.
- Optional check for new versions of DRSTool and of the installed Proton, Wine, DXVK and DLSS builds. Off by default.
- *What changed?* page in the Games tab: new driver, other Proton / Wine builds, replaced DLLs, games behind their profile, outdated settings and new versions, each with one fix button.
- Full backup in one file (`--backup`, `--restore-backup`, *Menu › Full backup…*), and an optional folder with one file per profile for git or Syncthing.
- AppImage with Python and Qt inside. Games and other programs started from it get a clean environment.
- *Move games…* in the Tool Manager and `drstool --migrate-runner`: switch many games to another Proton / Wine build in one step, with undo.
- `--record … --telemetry`: GPU temperature, power, clocks, VRAM and slowdown reasons for a recorded session.
- System page: connected displays with refresh rate, VRR range and HDR, read from the desktop and the EDID.
- Games card: *OptiScaler…* turns OptiScaler on or off through Proton, shows what stands in the way, and stays off for games with anti-cheat.
- Games card, *OptiScaler… › Files in the game folder…*: installs the newest OptiScaler release next to the game program for Proton and Wine builds that cannot add it themselves. Checked download, preview, nothing of the game is replaced, complete removal, and interrupted installations can be undone in the Recovery Center.
- Catalog updates: a signed catalog package from the latest release, with preview and rollback, on the Upstream drift page and as `--catalog-status`, `--catalog-update`, `--catalog-rollback`.
- Recipes of your own can be edited, duplicated, deleted, exported and shared as a `DRSTOOLR1:` code, and can carry conditions (GPU generation, driver range and others). Variables that the catalog does not know are named instead of being dropped silently.
- Pacing dialog, `--pacing-report --detect-display` and the Gamescope page take their display values from the connected display; the pacing dialog can put a matching FPS limit into the linked profile.

- `drstool --run @game`: one launch line for every game that uses the profile linked to it, and a *Live line* option on the sync pages.
- After ▶ Play, DRSTool checks whether the written profile reached the game and says so once.
- `--run @game --guard`: after two crashes at start the game gets the last settings that worked.
- A badge next to each set variable or DRS setting says whether something is known to stop it, and why.

### Changed
- Faster start, page switches, library scans and game starts.
- Unsaved edits are kept, and profiles are saved in one step.

### Fixed
- Share codes keep paths that only contain the home folder, and quoted or listed paths.
- Text such as `NO` in a Lutris system key is quoted, so Lutris does not read it as *false*.
- `shortcuts.vdf` end markers and odd float values are written back unchanged.
