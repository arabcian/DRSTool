# ⚠️ DISCLAIMER

This layer is part of a project developed with AI assistance. Use at your own risk. By using FLM, you accept responsibility for any system instability, GPU hangs, or display corruption that may result. See DISCLAIMER.md in the parent project directory for full details.

---

# FLM — Vulkan Flip Meter / Frame Pacing Layer (v3.1 — "auto")

A Vulkan layer that evens out frame delivery on VRR panels, especially with
frame generation (DLSS-FG / FSR-FG / MFG), and doubles as a precise FPS cap.

The default mode detects frame pacing settings automatically. Enable the layer from Steam launch options:

```bash
ENABLE_LAYER_cpu_flip_meter=1 %command%
```

## What it does

| Situation | What FLM does |
|---|---|
| `FLM_TARGET_FPS` > 0 | **Limiter**: absolute-timeline FPS cap. Works without a measurement backend. |
| VRR, MAILBOX/IMMEDIATE | **Floor pacer**: short arrivals may be held to smooth delivery. Ambiguous cadence is handled conservatively; frame origin is not known. |
| FIFO (vsync on) | Cadence is measured. Continuous intervals = VRR → paced. Intervals locked to refresh multiples = fixed refresh → left alone. |
| Tiny swapchains (<640×480) | Ignored (launchers, overlays). |

Estimated automatically: a burst-pattern multiplier (1–4x), the floor
ratio (closed loop, per multiplier), the sleep/spin margin, hitch threshold
and recovery, fixed-refresh vs VRR on FIFO. A live Vulkan present-mode
change clears the previous cadence estimate so the new mode can be measured.

## Configuration

FLM automatically reads `$XDG_CONFIG_HOME/drstool/flm.conf`, usually
`~/.config/drstool/flm.conf`. The DRSTool **FLM Configuration** panel can
export the FLM settings selected in **Env Vars** to this file. Each line is
`KEY=VALUE`. Lines beginning with `#` are comments.

```ini
FLM_TARGET_FPS=120
```

The default file applies to every process that loads FLM. To use a separate
file for one game, set its launch options to:

```bash
ENABLE_LAYER_cpu_flip_meter=1 FLM_CONFIG=/path/to/game-flm.conf %command%
```

Existing `FLM_*` environment variables and aliases still work. Precedence
is built-in defaults, then environment, then the selected file. FLM checks
for file changes once per second while the game is presenting. Removing a
live key restores the value from the environment or built-in defaults.
Startup keys apply when the game starts again.

| Key | Effect |
|---|---|
| `FLM_MODE` | Live. `auto` (default), `latency` (looser floor and faster hitch recovery), `present` (also pace fixed-refresh FIFO), `cap` (limiter only) or `off` (A/B baseline). |
| `FLM_TARGET_FPS` | Live. `0` uses natural cadence. `1`–`1000` selects the limiter. |
| `FLM_FLOOR_RATIO` | Live. Optional base floor override, 500–1000. The controller continues to adjust around it. |
| `FLM_LOG_LEVEL` | Live. `DEBUG`, `INFO`, `WARN` or `ERROR`. The default is `WARN`, or `INFO` when stats are enabled. |
| `FLM_STATS` | Startup. `1` logs average, nearest-rank p99, maximum, estimated generation, confidence, hitches, measurement source and sample-loss counters every five seconds. |
| `FLM_CSV` / `FLM_LOG_FILE` | Startup. Paths for per-flip CSV and diagnostic logs. Logs go to stderr by default. Each launch starts `FLM_CSV` over and carries a unique session ID in every row; `%p` in the path becomes the process id (one file per launch). A path another running process is writing gets `<path>.2` etc., and the log names the file actually written. |
| `FLM_MFG_MULTIPLIER` | Startup. `0` conservatively estimates a burst pattern. `1`–`4` configures a multiplier; neither verifies individual frame origin. |
| `FLM_RT_PRIORITY` / `FLM_MEASURE_CPU` | Startup. Advanced overrides for the measurement thread's SCHED_FIFO priority and CPU list (e.g. `0-3,8`). Defaults inherit the application's scheduling and affinity. |

`FLM_PROFILE=vrr|mfg|latency|cap|off` and `FLM_MODE=limiter` remain aliases.

## Checking it works

Put `FLM_STATS=1` and optionally `FLM_LOG_FILE=/tmp/flm.log` in the config
file and launch the game. The `STATS` line shows the estimated MFG multiplier,
effective floor ratio and FIFO verdict. A floor ratio of zero indicates that
the floor pacer is inactive for the swapchain. The `Measurement backend`
log line identifies the source. FLM prefers driver display timestamps from
`VK_GOOGLE_display_timing` when FLM owns the timing stream. It can fall back
to `VK_KHR_present_wait` when timing is unavailable. This fallback estimates
presentation time from completion of the wait. The FPS limiter works without
either backend.

For A/B comparisons, use two config files with different `FLM_CSV` paths.
Set `FLM_MODE=off` in the baseline file and use the same scene in both runs.
Compare the p99 and standard deviation of `interval_ns` for `event=frame` rows after shader warm-up.
CSV capture continues in off and cap modes when explicitly configured.

The original eight CSV columns are retained, with extra submission and quality
fields. `slot` is the successful submission sequence, `present_id` its Vulkan
ID. `arrival_ns` and `input_interval_ns` record pre-gate entry time/cadence.
`pacing=1` means a gate was active, not that a frame was delayed; `held` and
`wait_ns` record actual FLM waiting, not input-to-display latency.
`previous_wait_ns` permits a conservative correction for serial presenters.
`is_fake=-1` means unknown origin: neither backend supplies a generated-frame
marker. `estimated_fake` is a separate heuristic (-1 unknown, 0 likely natural,
1 likely generated). `mfg_confidence` is 0 uncertain, 40 hold-adjusted estimate,
70 strong burst-pattern estimate, 100 profile-configured multiplier (not a
verified origin). `session_id` identifies the process launch across recreations.

`event=long_gap` preserves intervals >250 ms whose cause may be an application
pause or genuine stall; they are excluded from the controller and ordinary
frame statistics. Other discontinuity rows identify unknown intervals, such as
immediate waits, timeouts and lost batches. Final `loss_total` and `summary`
rows report dropped records and successful captured submissions. Inspect the
valid-interval/submission ratio and `source` before trusting a comparison:
MAILBOX may naturally replace submissions, and GOOGLE timestamps differ from
present-wait estimates. A killed process may not write its final summary.
The analyzer reads both schemas, distinguishes changed-prefix rewrites from
appends, and flags incomplete comparisons. Legacy byte-identical-prefix
rewrites remain ambiguous; new session IDs solve this for FLM captures.

AUTO/LATENCY apply a conservative runt-only floor to ambiguous input. Two
windows of strong burst evidence are required before aggressive pacing.
Pre-gate observations replace regular disruptive half-floor probes; when
necessary, a short, gentle relaxation is used. FIFO's latched verdict is
reassessed after swapchain/present-mode or reported refresh-period changes;
the pacer's own uniform output is not evidence of fixed refresh.

## Migrating from v2.x

| v2.x | v3.0 |
|---|---|
| `FLM_PROFILE=mfg` / `vrr` | nothing (default) |
| `FLM_MODE=limiter FLM_TARGET_FPS=N` | `FLM_TARGET_FPS=N` |
| `FLM_PACE_FIFO=1` | automatic (VRR cadence detection); `FLM_MODE=present` to force |
| `FLM_FLOOR_*`, `FLM_SPIN_*`, `FLM_HITCH_*`, `FLM_PROBE_*`, `FLM_WARMUP_FRAMES`, `FLM_PRESENT_LEAD_NS`, `FLM_DRIFT_TOLERANCE_NS`, `FLM_PACE_POINT`, `FLM_STATS_INTERVAL`, `FLM_CSV_SYNC_S` | delete — internal now |
