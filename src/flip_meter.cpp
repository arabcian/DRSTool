// ============================================================================
// FLM — Vulkan Flip Meter / Frame Pacing Layer  (v3.1 — "auto")
//
// DESIGN SUMMARY
// --------------
// One decision per present, made automatically:
//
//   FLM_TARGET_FPS > 0  → LIMITER. Absolute-timeline FPS cap at QueuePresent.
//                         No presentWait needed, works on every driver.
//   FLM_TARGET_FPS = 0  → FLOOR PACER (needs presentWait). A measurement
//                         thread reads real flip timestamps, estimates the
//                         real-frame period T and the frame-generation
//                         multiplier m, and publishes slot = T/m. The present
//                         gate then refuses to let a present leave sooner than
//                         floor = slot * ratio after the previous one. Early
//                         (generated / runt) frames are held, late frames pass
//                         untouched, a variable VRR rate is never braked.
//
// v2.x had grown ~30 environment variables whose interactions silently
// no-op'd each other (TARGET_FPS killed the floor family, FIFO killed the
// pacer, a forced multiplier killed the re-anchor probe, PACE_POINT=both
// halved the frame rate). v3.0 keeps the parts that were proven in the field
// (cycle-sum T estimate, m-scaled relaxation, closed-loop ratio, ratchet
// guard, re-anchor probe) and turns every tuning constant back into an
// internal, self-adjusting value. The v2.x per-fix history lives in git.
//
// v3.0 changes
// ------------
//  [V3-1] CONFIG SURFACE 32 → 11. User-facing: FLM_MODE, FLM_TARGET_FPS,
//         FLM_FLOOR_RATIO (optional). Diagnostics/system: FLM_MFG_MULTIPLIER,
//         FLM_RT_PRIORITY, FLM_MEASURE_CPU, FLM_LOG_LEVEL, FLM_LOG_FILE,
//         FLM_STATS, FLM_CSV, FLM_CONFIG. Removed keys are reported ONCE in the
//         log as ignored, so stale launcher configs are easy to clean up.
//         FLM_PROFILE and FLM_MODE=limiter keep working as aliases.
//  [V3-2] FIFO ≠ FIXED REFRESH. v2 never paced FIFO swapchains, on the
//         assumption FIFO is vsync-locked. On a VRR panel FIFO is the NORMAL
//         mode (G-Sync/FreeSync + vsync-on is the recommended setup and what
//         DXVK uses whenever the game's vsync is on) and frames are shown when
//         ready — the layer was silently a no-op for exactly those users. The
//         measurement thread now classifies FIFO cadence: flip intervals
//         quantised to integer multiples of one refresh period = fixed
//         refresh (don't pace); continuous intervals = VRR (pace). The VRR
//         verdict latches for the swapchain's lifetime (pacing makes the
//         cadence uniform, which must not flip the verdict back). Replaces
//         FLM_PACE_FIFO; FLM_MODE=present still forces pacing on FIFO.
//  [V3-3] PHANTOM FLIPS. WaitForPresentKHR returning without blocking means
//         that id flipped before we started waiting: MAILBOX replaced the
//         image (its id completes together with the next one) or the thread
//         fell behind. v2 recorded those as ~0 ns intervals → counted as
//         generated frames → false MFG detection on MAILBOX above refresh,
//         slot halved, pacer braking a game that has no frame generation.
//         A non-blocking return is now skipped; two in a row mark a backlog
//         and break the interval chain instead.
//  [V3-4] FAST-FORWARD FIRED ON NORMAL QUEUE DEPTH. "wait_id + 2 < latest"
//         compares against SUBMITTED ids; with DXVK's usual 2–3 frames in
//         flight it tripped routinely, discarding samples and mixing
//         non-adjacent intervals into the cycle sum. Real backlog is now
//         detected by [V3-3]; the fast-forward is only a safety net (gap > 8).
//  [V3-5] LEARNED RATIO LEAKED ACROSS MULTIPLIERS. ratio_auto learned at m=4
//         (up to +400 to cancel the -240 static relaxation) was applied as-is
//         after a switch to m=1 → ratio clamped to 1000 → floor pinned to the
//         ratchet cap → every frame held until the loop unwound (~100
//         frames). The learned delta now resets on every m change.
//  [V3-6] m=1 IS NOT MFG. With no frame generation the floor only has one
//         job: stop runt frames. A ratio climbing to ~0.95 of the median
//         turned the pacer into a soft limiter that slowed every FPS rise
//         (~8 % per 4 frames). At m=1 the ratio is capped at 850 (or the
//         user's explicit FLM_FLOOR_RATIO) and a single held frame already
//         counts as a brake sign (v2 required two).
//  [V3-7] HITCH THRESHOLD TOO TIGHT. max(1.5T, T+2ms) sat inside the normal
//         p99 at 150–250 FPS (field data: ~7 ms threshold vs 6.7–11.6 ms
//         p99) → ordinary tail frames were "hitches", each one switching the
//         pacer off for 8 flips (~20 % of frames unpaced). Now max(1.5T,
//         T+6ms) (cap T+30ms). Recovery length scales with m (in flips).
//  [V3-8] LIVE RELOAD REVERT. Deleting a line from FLM_CONFIG and sending
//         SIGUSR1 kept the old value unless the same key was in the env.
//         Every reload now starts from built-in defaults → env → file.
//  [V3-9] SINGLE PRESENT-POINT GATE. PACE_POINT=acquire/both removed: in
//         DXVK/vkd3d acquire and present run on the same presenter thread, so
//         acquire gating bought no latency, and on engines that acquire from
//         another thread it raced the non-atomic gate state. The acquire hooks
//         are gone (two fewer intercepted calls per frame).
//  [V3-10] CLASSIC GRID PACER + GPU-BOUND GUARD REMOVED. The fps>0 pacer path
//         was the limiter with a lead offset; the fps=0 grid pacer braked VRR
//         (the reason the floor pacer exists). One limiter, one pacer.
//  [V3-11] HOT PATH. Queue → dispatch lookup cached thread-locally (was a
//         shared_mutex + hash per present). Default log level WARN (was
//         ERROR, which hid every warning including CSV open failures).
//  [V3-12] CSV LIFECYCLE. The file is opened on the first real flip and
//         closed when the measurement thread exits. v2 opened it at swapchain
//         creation — while the OLD swapchain (oldSwapchain recreate order) and
//         a thread_local cache still held the previous state — which is how
//         recreated swapchains ended up writing to "<path>.2".
//  [V3-13] STATS line reports the effective floor ratio and the FIFO/VRR
//         verdict, so the auto-configuration is observable without CSV.
//
// v3.1 changes (review pass — no new configuration)
// ------------------------------------------------------------------------------
//  [V31-1] FLOOR WATCHED ITS OWN OUTPUT ON A CADENCE RISE. The slot is derived
//          from measured flips, and a held frame's flip is the floor itself, so
//          after any slow phase the pacer kept the old cadence: a 10 FPS
//          loading screen followed by 200 FPS gameplay held every frame ~85 ms
//          for ~2 s (simulated: 72 vs 194 FPS in the 3 s after the load); a
//          60→250 FPS rise ran at ~195 FPS with 15 ms spikes for a second.
//          Three fixes: (a) a single hold is capped at MAX_PACE_WAIT_NS;
//          (b) a SUSTAINED STALE HOLD (m=1: 3 presents in a row arriving before
//          half the floor; m>1: more than two cycles of holds the cap had to
//          clip) means the natural cadence is faster
//          than anything
//          the floor can measure → the frame is released, the
//          next REAL_WINDOW+2m presents pass unpaced (m=1) or at the probe's
//          half floor (m>1, keeps generated frames spaced) and the measurement
//          thread restarts its T/slot windows from them (re-anchor);
//          (c) see V31-2.
//  [V31-2] INTEGRATOR WIND-UP. ratio_auto kept climbing while the ratio sat on
//          its ceiling (m=1: +400 above the 850 cap), so the "one held frame
//          = brake" response (-4) needed ~100 held frames before the effective
//          ratio moved at all. ratio_auto is now clamped to the range that can
//          actually change the clamped ratio.
//  [V31-3] LIMITER: the first frame scheduled the NEXT deadline and the second
//          call added another interval on top (second frame waited 2×iv);
//          after a stall > 2 intervals the re-anchor added a full interval of
//          wait to a frame that was already late. Deadline now means "this
//          present"; a stall re-anchors to now with no wait.
//  [V31-4] VK_SUBOPTIMAL_KHR from vkWaitForPresentKHR is a SUCCESS code (the
//          present completed). It was handled as an error: 50 ms sleep, id not
//          advanced → on a swapchain that stays suboptimal (common when the
//          app ignores SUBOPTIMAL) measurement — and with it the pacer — was
//          dead for the session while the thread woke 20×/s.
//  [V31-5] SWAPCHAIN DESTROY STALL. The measurement thread waited in the driver
//          for the NEXT id, which after the app's last present never comes:
//          vkDestroySwapchainKHR / vkDestroyDevice blocked up to 50 ms on the
//          join (+50 ms on the OUT_OF_DATE sleep) — on every alt-tab/resize
//          recreate. The thread now enters the driver only for ids already
//          handed to QueuePresent and otherwise sleeps on a futex
//          (submit_seq) that the next present or the stop request wakes.
//          Side effect: zero wake-ups while the game isn't presenting.
//  [V31-6] EXIT SAFETY. The measurement thread owned a shared_ptr to its own
//          state; when static destructors ran at exit (Wine calls exit())
//          the maps, config strings and the CSV registry were destroyed under
//          a still-running thread (use-after-free), and if that thread then
//          dropped the last reference, ~jthread joined itself → terminate.
//          The thread now gets a raw pointer (state lifetime ⊇ thread
//          lifetime: ~SwapchainState stops+joins first), and the global
//          tables are intentionally leaked so exit never frees them.
//  [V31-7] CONFIG RELOAD RACE. Reload reset the live atomics to defaults and
//          then re-applied env/file, so the present thread could observe
//          target_fps=0 for one frame (limiter timeline reset → one uncapped
//          frame + re-anchor). Values are now built off-line and published
//          once. Mode/log-level values are case-insensitive; an over-long
//          config line is skipped instead of being re-parsed as a new line.
//  [V31-8] LESS SPIN. The present thread's timer slack (default 50 µs) was
//          most of the measured oversleep, i.e. most of the spin margin burnt
//          with _mm_pause. precise_wait sets it to 1 µs once per thread, which
//          cuts the per-hold busy-wait to roughly a third.
//  [V31-9] STATS ratio=0 whenever the floor is not pacing right now (it kept
//          the last value after mode=off/cap, hitch, FIFO-fixed).
// ============================================================================


#include <vulkan/vulkan.h>
#include <vulkan/vk_layer.h>

#ifndef VK_LAYER_EXPORT
#  define VK_LAYER_EXPORT __attribute__((visibility("default")))
#endif

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cerrno>
#include <fcntl.h>
#include <memory>
#include <optional>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <cstdint>
#include <vector>
#include <time.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/prctl.h>
#include <strings.h>
#include <unistd.h>

#if defined(__x86_64__) || defined(__i386__)
#  include <immintrin.h>
#  define FLM_CPU_PAUSE() _mm_pause()
#else
#  define FLM_CPU_PAUSE() std::this_thread::yield()
#endif

// ============================================================================
// LOGGING
// ============================================================================
enum class LogLevel { DEBUG = 0, INFO, WARN, ERR };
static std::atomic<int> g_log_level{(int)LogLevel::WARN};  // [V3-11] was ERR
static FILE*            g_log_file = stderr;

// [FIX-29] fflush only at INFO+ — DEBUG spam stays buffered (stderr is already
// unbuffered; this only matters for FLM_LOG_FILE).
#define FLM_LOG(level, ...) do { \
    if ((int)(level) >= g_log_level.load(std::memory_order_relaxed)) { \
        fprintf(g_log_file, "[FLM] " __VA_ARGS__); \
        fputc('\n', g_log_file); \
        if ((int)(level) >= (int)LogLevel::INFO) fflush(g_log_file); \
    } \
} while (0)

// ============================================================================
// CONSTANTS — everything that used to be an env knob is here now.
// ============================================================================
namespace FlmConst {
    constexpr int64_t  DEFAULT_INTERVAL_NS = 16'666'666LL;
    constexpr uint64_t WAIT_TIMEOUT_NS     = 50'000'000ULL;
    constexpr int64_t  MAX_PACE_WAIT_NS    = 20'000'000LL;
    constexpr uint32_t STACK_PRESENT_IDS   = 8;
    constexpr int      WARMUP_FRAMES       = 30;
    constexpr int      SLOT_WINDOW         = 12;   // lcm(1..4): full cycle for every m
    constexpr int      REAL_WINDOW         = 8;    // cycle-sum T estimates (median)
    constexpr int      CYC_RING            = 4;    // raw intervals, max multiplier
    constexpr int64_t  MIN_FLOOR_NS        = 500'000LL;
    constexpr int64_t  RATCHET_MARGIN_NS   = 50'000LL;
    constexpr int      MFG_DETECT_WINDOW   = 32;
    constexpr int64_t  PROBE_PERIOD_NS     = 10'000'000'000LL;
    constexpr int      PROBE_FLIPS         = 12;
    constexpr int      MIN_SC_WIDTH        = 640;
    constexpr int      MIN_SC_HEIGHT       = 480;
    constexpr int      CSV_BUFFER          = 256;
    constexpr int64_t  CSV_SYNC_NS         = 5'000'000'000LL;
    constexpr int64_t  STATS_INTERVAL_NS   = 5'000'000'000LL;
    constexpr int      STAT_RING           = 8192;
    constexpr int64_t  MEAS_FRESH_NS       = 250'000'000LL;
    constexpr size_t   CSV_STDIO_BUF       = 1u << 20;
    constexpr size_t   LOG_STDIO_BUF       = 64u << 10;
    // [V3-3] A WaitForPresentKHR that returns faster than this never blocked.
    constexpr int64_t  IMMEDIATE_NS        = 20'000LL;
    // [V3-7] Hitch = interval > max(1.5T, T + HITCH_ABS_NS), capped T + 30ms.
    constexpr int64_t  HITCH_ABS_NS        = 6'000'000LL;
    constexpr int64_t  HITCH_CAP_NS        = 30'000'000LL;
    // [V3-2] FIFO cadence classifier.
    constexpr int      FIFO_WIN            = 64;
    constexpr int      FIFO_QUANT_TOL_PCT  = 6;     // |iv/R - k| < 6 %
    constexpr int      FIFO_VRR_MAX_PCT    = 60;    // quantised share below this → VRR
    constexpr int      FIFO_VRR_CONFIRM    = 2;     // consecutive windows to latch
    constexpr int64_t  FIFO_MIN_REFRESH_NS = 1'800'000LL;   // > any real panel's refresh
    // [V31-8] Present-thread timer slack (ns) used while FLM sleeps on it.
    constexpr unsigned long TIMER_SLACK_NS = 1'000UL;
}

// Floor-pacer tuning. Base ratio and the autotune ceiling depend on the mode;
// everything else is shared. Ratio units: 1000 = one full slot.
namespace FlmTune {
    constexpr int RATIO_AUTO     = 850;
    constexpr int RATIO_LATENCY  = 780;
    constexpr int AUTO_MAX       = 400;   // autotune may climb this far above base
    constexpr int AUTO_MAX_LAT   = 200;
    constexpr int AUTO_MIN       = -150;
    constexpr int MFG_STEP       = 40;    // relax by step*(m-1)*m/2 → 40/120/240
    constexpr int RATIO_CAP_M1   = 850;   // [V3-6]
}

enum class PaceMode { AUTO = 0, PRESENT, LATENCY, CAP, OFF };

// ============================================================================
// CONFIG
// ============================================================================
struct FLMConfig {
    // Load-time (read once at vkCreateInstance from env and config)
    int         mfg_mult_env = 0;   // 0 = auto-detect; 1..4 = force
    int         rt_priority  = 0;
    std::string measure_cpu;
    bool        stats        = false;
    std::string csv_path;
    std::string config_path;

    // mode (3 bits), target FPS (10 bits), and floor ratio (10 bits).
    std::atomic<uint32_t> pacing{0};

    bool telemetry_enabled() const { return stats || !csv_path.empty(); }
};

// [V31-6] Leaked on purpose: a still-running measurement thread must never see
// these destroyed by static destructors at exit.
static FLMConfig&     g_config = *new FLMConfig;
static std::once_flag g_config_flag;

static const char* mode_name(int m) {
    switch ((PaceMode)m) {
        case PaceMode::AUTO:    return "auto";
        case PaceMode::PRESENT: return "present";
        case PaceMode::LATENCY: return "latency";
        case PaceMode::CAP:     return "cap";
        case PaceMode::OFF:     return "off";
    }
    return "?";
}

// FLM_MODE and the legacy FLM_PROFILE share one vocabulary. [V31-7] any case.
static PaceMode parse_mode(const char* s) {
    if (!strcasecmp(s, "auto") || !strcasecmp(s, "vrr") || !strcasecmp(s, "mfg"))
                                                              return PaceMode::AUTO;
    if (!strcasecmp(s, "present"))                            return PaceMode::PRESENT;
    if (!strcasecmp(s, "latency"))                            return PaceMode::LATENCY;
    if (!strcasecmp(s, "cap") || !strcasecmp(s, "limiter"))   return PaceMode::CAP;
    if (!strcasecmp(s, "off"))                                return PaceMode::OFF;
    FLM_LOG(LogLevel::WARN, "FLM_MODE='%s' unknown — expected auto|present|latency|cap|off; "
            "using auto", s);
    return PaceMode::AUTO;
}

// [V3-1] v2.x keys that are now internal. Reported once, never applied.
static const char* const k_legacy_keys[] = {
    "FLM_PACE_POINT", "FLM_PACE_FIFO", "FLM_PRESENT_LEAD_NS", "FLM_SPIN_NS",
    "FLM_SPIN_ADAPT", "FLM_DRIFT_TOLERANCE_NS", "FLM_FLOOR_PACING",
    "FLM_FLOOR_MFG_ADAPT", "FLM_FLOOR_MFG_STEP", "FLM_FLOOR_AUTOTUNE",
    "FLM_FLOOR_AUTOTUNE_MAX", "FLM_WARMUP_FRAMES", "FLM_HITCH_RECOVERY",
    "FLM_HITCH_THRESHOLD_MS", "FLM_PROBE_PERIOD_S", "FLM_PROBE_FLIPS",
    "FLM_STATS_INTERVAL", "FLM_CSV_SYNC_S", "FLM_VERBOSE",
};
static const char* const k_loadtime_keys[] = {
    "FLM_MFG_MULTIPLIER", "FLM_RT_PRIORITY", "FLM_MEASURE_CPU", "FLM_STATS",
    "FLM_CSV", "FLM_CONFIG", "FLM_LOG_FILE",
};
template <size_t N>
static bool in_list(const char* k, const char* const (&list)[N]) {
    for (const char* s : list) if (!strcmp(k, s)) return true;
    return false;
}

// Keys already reported, so a SIGUSR1 loop doesn't spam the log.
static std::mutex               g_warned_lock;
static std::vector<std::string>& g_warned_keys = *new std::vector<std::string>;   // [V31-6]
static void warn_key_once(const char* key, const char* why) {
    std::lock_guard lk(g_warned_lock);
    for (const auto& k : g_warned_keys) if (k == key) return;
    g_warned_keys.emplace_back(key);
    FLM_LOG(LogLevel::WARN, "%s: %s", key, why);
}

// [V31-7] Hot-reloadable values are assembled here and published in one go,
// so the present thread never sees the transient built-in defaults.
struct DynCfg {
    int mode        = (int)PaceMode::AUTO;
    int target_fps  = 0;
    int floor_ratio = 0;
    int log_level   = -1; // unspecified: INFO with stats, WARN otherwise

    uint32_t pacing_bits() const {
        return (uint32_t)mode | ((uint32_t)target_fps << 3) | ((uint32_t)floor_ratio << 13);
    }
};

struct PacingConfig {
    PaceMode mode;
    int fps;
    int floor_ratio;

    bool floor_enabled() const {
        return mode != PaceMode::OFF && mode != PaceMode::CAP && fps == 0;
    }
};

static PacingConfig pacing_config() {
    const uint32_t bits = g_config.pacing.load(std::memory_order_relaxed);
    return {(PaceMode)(bits & 7), (int)((bits >> 3) & 1023), (int)(bits >> 13)};
}

static std::optional<long> parse_integer(const char* key, const char* value) {
    char* end;
    errno = 0;
    const long number = strtol(value, &end, 10);
    if (end != value && *end == '\0' && errno != ERANGE) return number;
    warn_key_once(key, "invalid integer — ignored");
    return std::nullopt;
}

// Returns true for a recognized hot-reloadable key.
static bool apply_dynamic_kv(DynCfg& c, const char* key, const char* val) {
    if (!strcmp(key, "FLM_MODE") || !strcmp(key, "FLM_PROFILE")) {
        if (*val) c.mode = (int)parse_mode(val);
    } else if (!strcmp(key, "FLM_TARGET_FPS")) {
        if (*val)
            if (auto n = parse_integer(key, val)) c.target_fps = (int)std::clamp(*n, 0L, 1000L);
    } else if (!strcmp(key, "FLM_FLOOR_RATIO")) {
        if (*val)
            if (auto n = parse_integer(key, val))
                c.floor_ratio = *n <= 0 ? 0 : (int)std::clamp(*n, 500L, 1000L);
    } else if (!strcmp(key, "FLM_LOG_LEVEL")) {
        if      (!strcasecmp(val, "DEBUG")) c.log_level = (int)LogLevel::DEBUG;
        else if (!strcasecmp(val, "INFO"))  c.log_level = (int)LogLevel::INFO;
        else if (!strcasecmp(val, "WARN"))  c.log_level = (int)LogLevel::WARN;
        else if (!strcasecmp(val, "ERROR")) c.log_level = (int)LogLevel::ERR;
        else if (*val) warn_key_once(key, "invalid log level — ignored");
    } else {
        return false;
    }
    return true;
}

static void apply_startup_kv(const std::string& key, const std::string& value,
                             std::string& log_path) {
    if (key == "FLM_MEASURE_CPU") g_config.measure_cpu = value;
    else if (key == "FLM_CSV") g_config.csv_path = value;
    else if (key == "FLM_LOG_FILE") log_path = value;
    else if (key != "FLM_CONFIG" && !value.empty()) {
        auto number = parse_integer(key.c_str(), value.c_str());
        if (!number) return;
        if (key == "FLM_MFG_MULTIPLIER") g_config.mfg_mult_env = (int)std::clamp(*number, 0L, 4L);
        else if (key == "FLM_RT_PRIORITY") g_config.rt_priority = (int)std::clamp(*number, 0L, 99L);
        else if (key == "FLM_STATS") g_config.stats = *number != 0;
    }
}

using KvList = std::vector<std::pair<std::string, std::string>>;

// FLM_PROFILE first, so an explicit FLM_MODE in the same source wins.
static void apply_kv_list(DynCfg& c, const KvList& kv, bool from_file,
                          std::string* startup_log_path = nullptr) {
    for (const auto& [k, v] : kv)
        if (k == "FLM_PROFILE") apply_dynamic_kv(c, k.c_str(), v.c_str());
    for (const auto& [k, v] : kv) {
        if (k == "FLM_PROFILE") continue;
        if (apply_dynamic_kv(c, k.c_str(), v.c_str())) continue;
        if (in_list(k.c_str(), k_legacy_keys))
            warn_key_once(k.c_str(), "removed in v3 (auto-tuned now) — ignored");
        else if (k == "FLM_CONFIG" && from_file)
            warn_key_once(k.c_str(), "choose the config path in the launch environment");
        else if (in_list(k.c_str(), k_loadtime_keys)) {
            if (startup_log_path) apply_startup_kv(k, v, *startup_log_path);
        } else {
            warn_key_once(k.c_str(), "unknown FLM key — ignored");
        }
    }
}

// '#' comments, KEY=VALUE lines, surrounding whitespace trimmed.
static std::optional<KvList> read_config_file(const std::string& path) {
    KvList out;
    if (path.empty()) return out;
    const int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT || errno == ENOTDIR) return out;
        return std::nullopt;
    }
    struct stat info{};
    if (fstat(fd, &info) != 0 || !S_ISREG(info.st_mode)) {
        close(fd);
        return std::nullopt;
    }
    FILE* f = fdopen(fd, "r");
    if (!f) {
        close(fd);
        return std::nullopt;
    }
    char line[512];
    while (fgets(line, sizeof line, f)) {
        // [V31-7] Over-long line: drop the rest instead of parsing it as a new line.
        const size_t len = strlen(line);
        if (len && line[len - 1] != '\n' && !feof(f)) {
            int ch;
            while ((ch = fgetc(f)) != EOF && ch != '\n') {}
            continue;
        }
        char* p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '#' || *p == '\n' || *p == '\0') continue;
        char* eq = strchr(p, '=');
        if (!eq) continue;
        *eq = '\0';
        char* ke = eq;
        while (ke > p && (ke[-1] == ' ' || ke[-1] == '\t')) *--ke = '\0';
        char* val = eq + 1;
        while (*val == ' ' || *val == '\t') val++;
        size_t n = strlen(val);
        while (n && (val[n-1] == '\n' || val[n-1] == '\r' ||
                     val[n-1] == ' '  || val[n-1] == '\t')) val[--n] = '\0';
        out.emplace_back(p, val);
    }
    const bool failed = ferror(f);
    fclose(f);
    if (failed) return std::nullopt;
    return out;
}

// Snapshotted once at init (getenv is not reload-thread safe, and a running
// process's env can't change from outside anyway). Every FLM_* var is kept so
// unknown/legacy names can be reported.
extern char** environ;
static KvList& g_env_snapshot = *new KvList;   // [V31-6] leaked

static void snapshot_env() {
    for (char** e = environ; e && *e; ++e) {
        if (strncmp(*e, "FLM_", 4) != 0) continue;
        const char* eq = strchr(*e, '=');
        if (!eq) continue;
        g_env_snapshot.emplace_back(std::string(*e, (size_t)(eq - *e)), eq + 1);
    }
}

static std::string config_path() {
    const char* explicit_path = getenv("FLM_CONFIG");
    if (explicit_path && *explicit_path) return explicit_path;
    const char* xdg = getenv("XDG_CONFIG_HOME");
    if (xdg && *xdg == '/') return std::string(xdg) + "/drstool/flm.conf";
    const char* home = getenv("HOME");
    if (home && *home == '/') return std::string(home) + "/.config/drstool/flm.conf";
    return {};
}

static void publish_config(const DynCfg& config) {
    g_config.pacing.store(config.pacing_bits(), std::memory_order_relaxed);
    const int level = config.log_level < 0
        ? (int)(g_config.stats ? LogLevel::INFO : LogLevel::WARN) : config.log_level;
    g_log_level.store(level, std::memory_order_relaxed);
}

static std::atomic<bool> g_reload_flag{false};
static void sigusr1_handler(int) { g_reload_flag.store(true, std::memory_order_relaxed); }

// Serialize file I/O across present queues. Snapshot the file identity as well
// as its timestamps, since the GUI saves by atomic rename.
struct ConfigStamp {
    dev_t device = 0;
    ino_t inode = 0;
    time_t modified_s = 0, changed_s = 0;
    long modified_ns = 0, changed_ns = 0;
    bool operator==(const ConfigStamp&) const = default;
};
static std::optional<ConfigStamp> config_stamp() {
    struct stat sb{};
    if (stat(g_config.config_path.c_str(), &sb) == 0)
        return ConfigStamp{sb.st_dev, sb.st_ino, sb.st_mtim.tv_sec, sb.st_ctim.tv_sec,
                           sb.st_mtim.tv_nsec, sb.st_ctim.tv_nsec};
    if (errno == ENOENT || errno == ENOTDIR) return ConfigStamp{};
    return std::nullopt;
}

static std::mutex g_cfg_reload_lock;
static std::optional<ConfigStamp> g_cfg_stamp;
static std::atomic<int64_t> g_cfg_next_poll_ns{0};

static void maybe_reload() {
    if (g_config.config_path.empty()) return;
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC_COARSE, &ts);
    const int64_t t = (int64_t)ts.tv_sec * 1'000'000'000LL + ts.tv_nsec;
    if (t < g_cfg_next_poll_ns.load(std::memory_order_relaxed) &&
        !g_reload_flag.load(std::memory_order_relaxed))
        return;
    std::unique_lock lock(g_cfg_reload_lock, std::try_to_lock);
    if (!lock.owns_lock()) return;
    const bool forced = g_reload_flag.exchange(false, std::memory_order_relaxed);
    if (t < g_cfg_next_poll_ns.load(std::memory_order_relaxed) && !forced) return;
    g_cfg_next_poll_ns.store(t + 1'000'000'000LL, std::memory_order_relaxed);

    const auto stamp = config_stamp();
    if (!stamp || (!forced && stamp == g_cfg_stamp)) return;
    auto values = read_config_file(g_config.config_path);
    if (!values) {
        warn_key_once("FLM_CONFIG", "cannot read config file — keeping active settings");
        return;
    }

    DynCfg config;
    apply_kv_list(config, g_env_snapshot, false);
    apply_kv_list(config, *values, true);
    publish_config(config);
    g_cfg_stamp = stamp;
    FLM_LOG(LogLevel::INFO, "Config reload: mode=%s fps=%d floor_ratio=%d",
            mode_name(config.mode), config.target_fps, config.floor_ratio);
}

static void reserve_global_maps();

#ifdef FLM_PGO_INSTRUMENTED
static void sigusr2_handler(int);
#endif

static void init_config() {
    std::call_once(g_config_flag, []() {
        snapshot_env();
        g_config.config_path = config_path();
        DynCfg config;
        std::string log_path;
        apply_kv_list(config, g_env_snapshot, false, &log_path);
        if (!g_config.config_path.empty()) {
            const auto stamp = config_stamp();
            if (auto values = read_config_file(g_config.config_path)) {
                apply_kv_list(config, *values, true, &log_path);
                g_cfg_stamp = stamp;
            } else {
                warn_key_once("FLM_CONFIG", "cannot read config file — keeping environment settings");
            }
        }
        if (!log_path.empty()) {
            if (FILE* f = fopen(log_path.c_str(), "a")) {
                setvbuf(f, nullptr, _IOFBF, FlmConst::LOG_STDIO_BUF);
                g_log_file = f;
            } else {
                FLM_LOG(LogLevel::WARN, "Cannot open log file '%s': %s", log_path.c_str(), strerror(errno));
            }
        }
        publish_config(config);

        struct sigaction old{};
        if (sigaction(SIGUSR1, nullptr, &old) == 0 && old.sa_handler == SIG_DFL) {
            struct sigaction sa{};
            sa.sa_handler = sigusr1_handler;
            sigemptyset(&sa.sa_mask);
            sigaction(SIGUSR1, &sa, nullptr);
        }

#ifdef FLM_PGO_INSTRUMENTED
        if (sigaction(SIGUSR2, nullptr, &old) == 0 && old.sa_handler == SIG_DFL) {
            struct sigaction sa{};
            sa.sa_handler = sigusr2_handler;
            sigemptyset(&sa.sa_mask);
            sigaction(SIGUSR2, &sa, nullptr);
        }
        FLM_LOG(LogLevel::WARN,
                "PGO INSTRUMENTED build active — periodic (60s) + SIGUSR2 .gcda flush");
#endif

        reserve_global_maps();

        FLM_LOG(LogLevel::INFO,
                "Config: mode=%s fps=%d floor_ratio=%d mfg_env=%d rt=%d csv=%s config=%s",
                mode_name(config.mode), config.target_fps, config.floor_ratio,
                g_config.mfg_mult_env, g_config.rt_priority,
                g_config.csv_path.empty()    ? "(none)" : g_config.csv_path.c_str(),
                g_config.config_path.empty() ? "(none)" : g_config.config_path.c_str());
    });
}


// [FIX-34] atexit() is unreliable in PGO instrumented builds: Steam/Proton
// usually kills the process with _exit()/exit_group, so atexit handlers never
// run → .gcda is never written. This block is only active when built with
// -DFLM_PGO_INSTRUMENTED during the ebuild PGO "generate" phase; absent in
// normal and PGO-use builds.
#ifdef FLM_PGO_INSTRUMENTED
extern "C" void __gcov_dump(void);
extern "C" void __gcov_reset(void);
static std::atomic<int64_t> g_last_gcov_dump_ns{0};
static std::atomic<bool>    g_gcov_dump_flag{false};
// SIGUSR2: on-demand immediate dump (for profiling without closing the game).
static void sigusr2_handler(int) { g_gcov_dump_flag.store(true, std::memory_order_relaxed); }
#endif


static inline int64_t now_ns() {
    timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1'000'000'000LL + ts.tv_nsec;
}

#ifdef FLM_PGO_INSTRUMENTED
// Defined here because it depends on now_ns() (declared above).
static inline void flm_gcov_periodic_dump() {
    int64_t t = now_ns();
    int64_t last = g_last_gcov_dump_ns.load(std::memory_order_relaxed);
    bool due = g_gcov_dump_flag.exchange(false, std::memory_order_relaxed);
    if (!due && (t - last) < 60'000'000'000LL) return;   // 60s period
    if (g_last_gcov_dump_ns.compare_exchange_strong(last, t, std::memory_order_relaxed)) {
        __gcov_dump();
        FLM_LOG(LogLevel::INFO, "PGO: gcov profile written to disk (.gcda)");
    }
}
#endif

// Bulk ABSTIME kernel sleep (signal-interrupt-resistant), spin for the last
// adaptive spin margin (p75 of measured oversleep, 30–500µs).
//
// [FIX-39] ADAPTIVE SPIN. The actual wakeup latency of clock_nanosleep
// (oversleep = wakeup time - requested time; timer slack + scheduler queue)
// is tracked and used to size the spin margin. The fixed 150µs margin had two
// failure modes:
//   * Loaded system: oversleep > 150µs → gate MISSES its target → late present
//     → the gate itself produces the jitter that floor/limiter tries to fix.
//   * Idle/RT system: oversleep ≈5-30µs → ~120µs of wasted spin every frame
//     (≈3% of core time at 240 FPS goes to heat).
// [FIX-46] The v2.4 damped maximum (est = max(os, est - est/256)) was OUTLIER-
// STICKY: a single 2ms oversleep (page fault, P-state transition, SMI) pinned
// the margin near ~3ms for ≈256 samples — at 240 FPS that is >1s of ~3ms spin
// per frame (≈70% of a core burned as heat, boost-clock backpressure feeding
// straight back into frametime). Estimator is now a 16-sample ring + p75:
// robust to isolated spikes (one outlier can never move p75 of 16), still
// converges to a genuinely loaded system within 4-5 samples. Margin cap
// lowered 2ms → 500µs: beyond that, missing by a little beats burning a core.
namespace FlmSpin {
    constexpr int     RING           = 16;
    constexpr int64_t MARGIN_MIN     = 30'000LL;
    constexpr int64_t MARGIN_MAX     = 500'000LL;   // [FIX-46] was 2ms
    constexpr int64_t DEFAULT_MARGIN = 100'000LL;   // [FIX-73] warm-start blend base
    // [FIX-67] Hard bound on the final busy-spin. The loop condition already
    // guarantees at most one margin's worth of spinning, but only if the
    // monotonic clock behaves; under a VM clocksource glitch or a
    // CLOCK_MONOTONIC discontinuity the spin would run inside the game's
    // present call with nothing to stop it. Cheap insurance.
    constexpr int64_t SPIN_CAP_NS    = 2'000'000LL;
}
struct SpinEstimator {
    int64_t samples[FlmSpin::RING]{};
    int next = 0;
    int count = 0;
    int64_t margin = FlmSpin::DEFAULT_MARGIN;
};

static thread_local SpinEstimator spin_estimator;

// Refresh on every warm-up sample, then once per four successful sleeps.
// Each presenting thread learns the oversleep from its own scheduling.
static void spin_margin_update(int64_t oversleep) {
    auto& estimator = spin_estimator;
    estimator.samples[estimator.next] = oversleep;
    estimator.next = (estimator.next + 1) % FlmSpin::RING;
    if (estimator.count < FlmSpin::RING) {
        ++estimator.count;
    } else if (estimator.next % 4 != 0) {
        return;
    }

    int64_t tmp[FlmSpin::RING];
    const int n = estimator.count;
    std::copy_n(estimator.samples, n, tmp);
    const int k = (n * 3) / 4;          // p75
    std::nth_element(tmp, tmp + k, tmp + n);
    int64_t p75 = tmp[k];
    int64_t want = p75 + p75 / 2 + 20'000;
    // [FIX-73] Warm start. Until the ring is full the p75 is computed over a
    // handful of samples and the margin used to snap from the 100µs default to
    // that estimate in a single step — a one-frame timing discontinuity right
    // at the moment the gate starts working, i.e. exactly where a stutter is
    // most noticeable (level load, alt-tab back in). Blend from the default
    // toward the estimate in proportion to how much evidence we actually have.
    if (n < FlmSpin::RING)
        want = (want * n + FlmSpin::DEFAULT_MARGIN * (FlmSpin::RING - n)) / FlmSpin::RING;
    estimator.margin = std::clamp(want, FlmSpin::MARGIN_MIN, FlmSpin::MARGIN_MAX);
}

static void precise_wait_absolute(int64_t target) {
    if (target <= 0) return;
    // [V31-8] Default timer slack (50 µs) was most of the measured oversleep —
    // and therefore most of the busy-spin margin. Once per thread; RT threads
    // ignore slack anyway.
    thread_local bool slack_set = false;
    if (!slack_set) {
        slack_set = true;
        prctl(PR_SET_TIMERSLACK, FlmConst::TIMER_SLACK_NS, 0UL, 0UL, 0UL);
    }
    const int64_t spin = spin_estimator.margin;   // p75-derived, always adaptive
    for (;;) {
        int64_t left = target - now_ns();
        if (left <= spin) break;
        int64_t wake = target - spin;
        timespec ts;
        ts.tv_sec  = wake / 1'000'000'000LL;
        ts.tv_nsec = wake % 1'000'000'000LL;
        // [FIX-67] clock_nanosleep returns the error directly (it does NOT set
        // errno). EINTR means a signal arrived and we simply re-arm — that is
        // the normal, intended path. Any OTHER error is persistent by nature
        // (EINVAL from a malformed timespec after a clock anomaly, ENOTSUP
        // from an exotic kernel), and retrying it in a loop would hang the
        // game's present call outright rather than merely stutter. Bail to the
        // bounded spin and let the frame through.
        int rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, nullptr);
        if (rc != 0 && rc != EINTR) {
            FLM_LOG(LogLevel::DEBUG, "clock_nanosleep failed (%d) — spin fallback", rc);
            break;
        }
        if (rc == 0) spin_margin_update(std::max<int64_t>(0, now_ns() - wake));
    }
    // [FIX-67] Bounded busy-wait.
    const int64_t spin_deadline = now_ns() + FlmSpin::SPIN_CAP_NS;
    for (;;) {
        int64_t n = now_ns();
        if (n >= target || n >= spin_deadline) break;
        FLM_CPU_PAUSE();
    }
}

// ============================================================================
// DISPATCH
// ============================================================================
struct InstanceDispatch {
    PFN_vkGetInstanceProcAddr                     GetInstanceProcAddr      = nullptr;
    PFN_vkDestroyInstance                         DestroyInstance          = nullptr;
    PFN_vkGetPhysicalDeviceFeatures2              GetPhysicalDeviceFeatures2 = nullptr;
    PFN_vkEnumerateDeviceExtensionProperties      EnumerateDeviceExtensionProperties = nullptr;
};

struct DeviceDispatch {
    PFN_vkGetDeviceProcAddr           GetDeviceProcAddr           = nullptr;
    PFN_vkDestroyDevice               DestroyDevice               = nullptr;
    PFN_vkQueuePresentKHR             QueuePresentKHR             = nullptr;
    PFN_vkWaitForPresentKHR           WaitForPresentKHR           = nullptr;
    PFN_vkGetPastPresentationTimingGOOGLE GetPastPresentationTiming = nullptr;
    PFN_vkGetRefreshCycleDurationGOOGLE GetRefreshCycleDuration = nullptr;
    PFN_vkCreateSwapchainKHR          CreateSwapchainKHR          = nullptr;
    PFN_vkDestroySwapchainKHR         DestroySwapchainKHR         = nullptr;
    PFN_vkGetDeviceQueue              GetDeviceQueue              = nullptr;
    PFN_vkGetDeviceQueue2             GetDeviceQueue2             = nullptr;
    bool                              has_present_wait            = false;
    bool                              app_owns_present_ids       = false;
};

// [FIX-57] fwd decl — registry lives below, near the measurement thread.
static void csv_release_registered(const std::string& reg_key);

// ============================================================================
// SWAPCHAIN STATE
// ============================================================================
// A bounded SPSC queue holds completed display timestamps. Vulkan already
// serializes the producer's access to each swapchain via vkQueuePresentKHR's
// host synchronization rule. The measurement thread consumes batches and
// never calls the GOOGLE timing API, which shares that rule.
// Per successful submission, not a snapshot of the most recent gate.
struct Submission {
    uint64_t id = 0, epoch = 0, sequence = 0;
    int64_t arrival_ns = 0, input_interval_ns = 0, wait_ns = 0, previous_wait_ns = 0;
    bool pacing = false;
};

// The present call is the single producer, the measurement worker the single
// consumer. Never block the rendering thread; a sequence gap breaks cadence.
struct WaitQueue {
    static constexpr uint32_t capacity = 256;
    std::array<Submission, capacity> entries{};
    std::atomic<uint32_t> read{0}, written{0};
    bool push(const Submission& entry) {
        auto w = written.load(std::memory_order_relaxed);
        if (w - read.load(std::memory_order_acquire) >= capacity) return false;
        entries[w % capacity] = entry;
        written.store(w + 1, std::memory_order_release);
        return true;
    }
    bool pop(Submission& entry) {
        auto r = read.load(std::memory_order_relaxed);
        if (r == written.load(std::memory_order_acquire)) return false;
        entry = entries[r % capacity];
        read.store(r + 1, std::memory_order_release);
        return true;
    }
};

struct DisplayTiming {
    static constexpr uint32_t batch_size = 16;
    static constexpr uint32_t capacity = 4;
    static constexpr uint32_t history_limit = 4096;
    static constexpr int64_t fallback_ns = 2'000'000'000LL;
    struct Batch {
        std::array<int64_t, batch_size> timestamps{};
        std::array<Submission, batch_size> submissions{};
        uint32_t count = 0;
        uint64_t epoch = 0;
        uint64_t sequence = 0;
    };

    std::array<Batch, capacity> queue;
    std::atomic<uint32_t> read{0};
    std::atomic<uint32_t> written{0};

    uint32_t next_id = 1;
    uint32_t recent_ids = 0;
    // Producer-owned lookup; copied into batches before publishing to worker.
    std::array<Submission, history_limit> history{};
    int64_t next_query_ns = 0;
    uint32_t empty_streak = 0;
    uint64_t refresh_duration = 0;
    int64_t next_refresh_query_ns = 0;
    int64_t no_records_since_ns = 0;
    uint32_t missed_queries = 0;
    std::atomic<bool> use_present_wait{false};
    uint64_t sequence = 0;

    bool push(Batch& batch) {
        batch.sequence = ++sequence;  // gaps tell the estimator that data was dropped
        const auto w = written.load(std::memory_order_relaxed);
        if (w - read.load(std::memory_order_acquire) == capacity) return false;
        queue[w % capacity] = batch;
        written.store(w + 1, std::memory_order_release);
        return true;
    }

    bool pop(Batch& batch) {
        const auto r = read.load(std::memory_order_relaxed);
        if (r == written.load(std::memory_order_acquire)) return false;
        batch = queue[r % capacity];
        read.store(r + 1, std::memory_order_release);
        return true;
    }
};

struct SwapchainState {
    VkDevice        device    = VK_NULL_HANDLE;
    VkSwapchainKHR  swapchain = VK_NULL_HANDLE;
    DeviceDispatch* disp      = nullptr;

    uint32_t         width  = 0;
    uint32_t         height = 0;
    bool             pace_allowed = true;
    std::atomic<VkPresentModeKHR> present_mode{VK_PRESENT_MODE_FIFO_KHR};
    bool             retired      = false;

    std::jthread    measure_thread;
    std::unique_ptr<DisplayTiming> display_timing;
    WaitQueue wait_queue;
    Submission pending;
    int64_t previous_arrival_ns = 0;
    int64_t previous_wait_ns = 0;
    int64_t gate_wait_ns = 0;
    bool gate_enabled = false;
    std::atomic<uint64_t> dropped{0}, immediate{0}, valid{0}, gaps{0};
    std::atomic<bool> degraded{false};
    std::atomic<int> mfg_confidence{0};
    int recovery_samples = 0;
    uint64_t recovery_drop_snapshot = 0;
    int64_t input_win[FlmConst::SLOT_WINDOW] = {};
    int input_idx = 0, input_count = 0;
    int64_t input_sum = 0;
    int64_t input_mean_ns = 0;
    int mfg_candidate = 1, mfg_votes = 0;

    bool uses_display_timing() const {
        return display_timing && !display_timing->use_present_wait.load(std::memory_order_relaxed);
    }

    // Atomics grouped by WRITER thread (a reader never dirties a line).
    //
    // Line P — written by the present thread.
    alignas(64) uint64_t next_present_id = 1;
                std::atomic<uint64_t> previous_present_id{0};
                std::atomic<uint64_t> submitted_present_id{0}; // successful driver submission only
                std::atomic<uint64_t> measurement_epoch{0};
                std::atomic<bool>     measuring{false};
                std::atomic<uint64_t> present_seq{0};
                std::atomic<int>      frame_count{0};
                std::atomic<int>      eff_ratio{0};           // [V3-13] observability
                int64_t limiter_next_ns = 0;
                int limiter_fps = 0;
                int64_t last_present_ns = 0;

                std::atomic<uint32_t> submit_seq{0};          // [V31-5] futex: id handed to the driver / stop
                std::atomic<bool>     reanchor_req{false};    // [V31-1] restart T/slot windows
                int     ratio_auto      = 0;
                int     ratio_m         = 1;                  // [V3-5] m the delta was learned at
                int     held_run        = 0;
                int     hold_streak     = 0;                  // [V31-1] consecutive DEEP holds
                int     pass_left       = 0;                  // [V31-1] unpaced presents left (re-anchor)
    //
    // Line M — written by the measurement thread.
    alignas(64) std::atomic<int64_t>  slot_interval_ns{FlmConst::DEFAULT_INTERVAL_NS};
                std::atomic<int64_t>  last_flip_ns{0};
                std::atomic<int>      eff_mfg{1};
                std::atomic<int>      hitch_left{0};          // flips of suspended pacing
                std::atomic<bool>     probe_active{false};
                std::atomic<bool>     fifo_vrr{false};        // [V3-2] latched verdict
                std::atomic<bool>     detect_ready{false};    // [V3-14] first m estimate done

    // Measurement-thread-only state (no atomics needed).
    alignas(64) int64_t cyc_win[FlmConst::CYC_RING] = {};
    int     cyc_idx         = 0;
    int     cyc_count       = 0;
    int     cyc_since_hitch = 0;
    int64_t real_win[FlmConst::REAL_WINDOW] = {};
    int     real_idx        = 0;
    int     real_count      = 0;
    int64_t real_median_cache = FlmConst::DEFAULT_INTERVAL_NS;
    int64_t probe_last_ns   = 0;
    int     probe_left      = 0;
    int64_t slot_win[FlmConst::SLOT_WINDOW] = {};
    int     slot_idx        = 0;
    int     slot_count      = 0;
    int64_t slot_sum        = 0;
    int64_t slot_mean_ns    = FlmConst::DEFAULT_INTERVAL_NS;
    int     mfg_small_cnt   = 0;
    int     mfg_total_cnt   = 0;
    // FIFO classifier
    int64_t fifo_win[FlmConst::FIFO_WIN] = {};
    int     fifo_n          = 0;
    int     fifo_vrr_votes  = 0;
    // stats
    int64_t stat_last_ns    = 0;
    int64_t stat_sum_ns     = 0;
    int64_t stat_max_ns     = 0;
    int     stat_frames     = 0;
    int     stat_fake       = 0;  // estimated generated frames, not verified
    int     stat_unknown    = 0;
    int     stat_hitch      = 0;
    std::unique_ptr<int64_t[]> stat_ring;
    int     stat_ring_n     = 0;
    // CSV — owned by the measurement thread [V3-12]
    FILE*   csv_fp = nullptr;
    bool    csv_open_attempted = false;
    std::string csv_reg_key;
    struct CsvRow {
        int64_t  flip_ns, interval_ns;
        int      is_fake, is_hitch;
        uint64_t slot;
        int      mfg;
        int64_t  slot_mean_ns;
        int      pacing;
        uint64_t present_id;
        int64_t arrival_ns, input_interval_ns, wait_ns, previous_wait_ns;
        int estimated_fake, confidence;
        const char* source;
        const char* event;
        uint64_t lost;
    };
    std::unique_ptr<CsvRow[]> csv_buf;
    int     csv_n = 0;
    int64_t csv_last_sync_ns = 0;

    SwapchainState(VkDevice dev, VkSwapchainKHR sc, DeviceDispatch* d)
        : device(dev), swapchain(sc), disp(d) {}

    // [V31-5/6] Stop the measurement thread: request_stop alone can't reach a
    // thread asleep on submit_seq, so bump + notify it as well.
    void stop_measurement() {
        if (!measure_thread.joinable()) return;
        measure_thread.request_stop();
        submit_seq.fetch_add(1, std::memory_order_seq_cst);
        submit_seq.notify_all();
        measure_thread.join();
    }

    // [V31-6] Join BEFORE touching the CSV: the thread owns it while it runs.
    ~SwapchainState() { stop_measurement(); csv_close(); }

    bool is_fifo() const {
        const auto mode = present_mode.load(std::memory_order_relaxed);
        return mode == VK_PRESENT_MODE_FIFO_KHR || mode == VK_PRESENT_MODE_FIFO_RELAXED_KHR
#ifdef VK_KHR_present_mode_fifo_latest_ready
            || mode == VK_PRESENT_MODE_FIFO_LATEST_READY_KHR
#elif defined(VK_EXT_present_mode_fifo_latest_ready)
            || mode == VK_PRESENT_MODE_FIFO_LATEST_READY_EXT
#endif
            ;
    }

    // [V3-7]
    static int64_t hitch_threshold(int64_t T) {
        int64_t thr = std::max<int64_t>((T * 3) / 2, T + FlmConst::HITCH_ABS_NS);
        return std::min<int64_t>(thr, T + FlmConst::HITCH_CAP_NS);
    }
    static int hitch_recovery(int m, bool latency) {
        return latency ? std::max(2, m + 1) : std::max(4, 2 * m + 2);
    }

    void real_median_recompute() {
        int n = std::min(real_count, FlmConst::REAL_WINDOW);
        if (n == 0) { real_median_cache = FlmConst::DEFAULT_INTERVAL_NS; return; }
        int64_t tmp[FlmConst::REAL_WINDOW];
        std::copy(real_win, real_win + n, tmp);
        std::nth_element(tmp, tmp + n / 2, tmp + n);
        real_median_cache = tmp[n / 2];
    }

    static const std::string& csv_session_id() {
        // Stable across recreations, different across process launches even on PID reuse.
        static const auto* id = new std::string(std::to_string(getpid()) + "-" +
            std::to_string(std::chrono::system_clock::now().time_since_epoch().count()) + "-" +
            std::to_string(now_ns()));
        return *id;
    }
    void csv_flush() {
        if (!csv_fp) return;
        for (int i = 0; i < csv_n; i++) {
            const auto& r = csv_buf[i];
            fprintf(csv_fp, "%lld,%lld,%d,%d,%llu,%d,%lld,%d,%llu,%lld,%lld,%d,%lld,%lld,%d,%d,%s,%s,%llu,%s\n",
                    (long long)r.flip_ns, (long long)r.interval_ns, r.is_fake, r.is_hitch,
                    (unsigned long long)r.slot, r.mfg, (long long)r.slot_mean_ns, r.pacing,
                    (unsigned long long)r.present_id, (long long)r.arrival_ns,
                    (long long)r.input_interval_ns, r.wait_ns > 0, (long long)r.wait_ns,
                    (long long)r.previous_wait_ns, r.estimated_fake, r.confidence, r.source, r.event,
                    (unsigned long long)r.lost, csv_session_id().c_str());
        }
        csv_n = 0;
    }
    // Periodic fflush: small writes every 5s instead of one 1 MB burst, and
    // the file is never more than 5s behind if the game is killed.
    void csv_sync(int64_t t) {
        if (!csv_fp) return;
        if (csv_last_sync_ns == 0) { csv_last_sync_ns = t; return; }
        if (t - csv_last_sync_ns < FlmConst::CSV_SYNC_NS) return;
        if (csv_n) csv_flush();
        fflush(csv_fp);
        csv_last_sync_ns = t;
    }
    void csv_push(int64_t flip, int64_t interval, bool hitch, const Submission& sub,
                  int mfg, int estimated, int confidence, const char* source,
                  const char* event = "frame", uint64_t lost = 0) {
        if (!csv_fp) return;
        // Vulkan supplies no origin marker for individual generated frames.
        csv_buf[csv_n++] = {flip, interval, -1, hitch ? 1 : 0, sub.sequence,
                            mfg, slot_mean_ns, sub.pacing ? 1 : 0, sub.id,
                            sub.arrival_ns, sub.input_interval_ns, sub.wait_ns, sub.previous_wait_ns,
                            estimated, confidence, source, event, lost};
        if (csv_n >= FlmConst::CSV_BUFFER) csv_flush();
    }
    void csv_close() {
        if (csv_fp) {
            if (csv_n) csv_flush();
            fclose(csv_fp);
            csv_fp = nullptr;
        }
        csv_release_registered(csv_reg_key);
        csv_reg_key.clear();
    }
};


// ============================================================================
// GLOBAL MAPS
// ============================================================================
// [V31-6] All tables are leaked on purpose (never destroyed at exit).
static std::shared_mutex g_inst_lock;
static std::unordered_map<VkInstance, InstanceDispatch>& g_inst_map =
    *new std::unordered_map<VkInstance, InstanceDispatch>;
// [item 2] dispatch_key(gpu/instance) → locate InstanceDispatch
static std::unordered_map<void*, VkInstance>& g_instkey_map =
    *new std::unordered_map<void*, VkInstance>;

static std::shared_mutex g_dev_lock;
static std::unordered_map<VkDevice, DeviceDispatch>& g_dev_map =
    *new std::unordered_map<VkDevice, DeviceDispatch>;

struct QueueData {
    VkDevice        device = VK_NULL_HANDLE;
    DeviceDispatch* disp   = nullptr;
};
static std::shared_mutex g_queue_lock;
static std::unordered_map<VkQueue, QueueData>& g_queue_map =
    *new std::unordered_map<VkQueue, QueueData>;
static std::atomic<uint64_t> g_queue_gen{0};   // [V3-11] bumps invalidate find_queue caches

static std::shared_mutex g_sc_lock;
static std::unordered_map<VkSwapchainKHR, std::shared_ptr<SwapchainState>>& g_sc_map =
    *new std::unordered_map<VkSwapchainKHR, std::shared_ptr<SwapchainState>>;

static inline void* dispatch_key(void* handle) { return *(void**)handle; }

// [FIX-33] Reserve once at init to avoid rehash on first inserts.
static void reserve_global_maps() {
    { std::unique_lock lk(g_inst_lock);  g_inst_map.reserve(4);  g_instkey_map.reserve(4); }
    { std::unique_lock lk(g_dev_lock);   g_dev_map.reserve(4); }
    { std::unique_lock lk(g_queue_lock); g_queue_map.reserve(16); }
    { std::unique_lock lk(g_sc_lock);    g_sc_map.reserve(8); }
}

static DeviceDispatch* find_device_dispatch(VkDevice device) {
    std::shared_lock lk(g_dev_lock);
    auto it = g_dev_map.find(device);
    return (it != g_dev_map.end()) ? &it->second : nullptr;
}

// [FIX-50] Hot-path swapchain lookup cache. Games overwhelmingly present one
// swapchain, yet v2.4 paid shared_mutex + hash + shared_ptr copy TWICE per
// frame (acquire + present). thread_local {handle, state} pair short-circuits
// that. Correctness: g_sc_gen bumps on EVERY g_sc_map mutation (create /
// destroy / device destroy); a stale generation forces the slow path, so
// handle reuse after destroy+recreate can never serve the old state.
static std::atomic<uint64_t> g_sc_gen{0};

static std::shared_ptr<SwapchainState> find_sc_state(VkSwapchainKHR sc) {
    thread_local VkSwapchainKHR                 c_sc  = VK_NULL_HANDLE;
    thread_local uint64_t                       c_gen = ~0ULL;
    thread_local std::shared_ptr<SwapchainState> c_st;

    uint64_t gen = g_sc_gen.load(std::memory_order_acquire);
    if (sc == c_sc && gen == c_gen && c_st)
        return c_st;                       // fast path: no lock, no hash

    std::shared_ptr<SwapchainState> st;
    {
        std::shared_lock lk(g_sc_lock);
        auto it = g_sc_map.find(sc);
        if (it != g_sc_map.end()) st = it->second;   // [FIX-1] copy
    }
    c_sc = sc; c_gen = gen; c_st = st;
    return st;
}

static void stop_and_join(std::shared_ptr<SwapchainState>& st) {
    if (st) st->stop_measurement();
}

// ============================================================================
// [FIX-57] CSV PATH REGISTRY. Each SwapchainState fopen()'d FLM_CSV with "w":
// every swapchain RECREATION (resolution change, fullscreen toggle, the
// OUT_OF_DATE loop after alt-tab) silently TRUNCATED the CSV mid-session —
// exactly the runs used for A/B hitch analysis lost everything before the
// recreate. The registry remembers which paths this process has already
// written: first open truncates + writes the header, later opens append
// without a header (one continuous file across recreations). If a SECOND
// swapchain opens the same path while the first is still live (rare:
// multi-swapchain engines), it gets "<path>.2" etc. instead — two FILE*
// streams appending to one file would interleave torn rows.
// Function-local static avoids init-order issues; leaked at exit by design
// (games routinely _exit()).
// ============================================================================
struct CsvPathInfo { int active = 0; bool seen = false; };
static std::mutex& csv_registry_lock() { static std::mutex& m = *new std::mutex; return m; }
static std::unordered_map<std::string, CsvPathInfo>& csv_registry() {
    static auto& r = *new std::unordered_map<std::string, CsvPathInfo>; return r;   // [V31-6]
}

// Open `path` for this process's measurement: the first open in the process
// starts the file over (header included), later ones append. The exclusive
// flock is held for as long as the FILE* is open, so a second PROCESS asking
// for the same path is refused here and writes to "<path>.N" instead of
// truncating a file another game is still writing.
static FILE* csv_open_locked(const std::string& path, bool append) {
    int fd = open(path.c_str(), O_WRONLY | O_CREAT | O_CLOEXEC | (append ? O_APPEND : 0), 0644);
    if (fd < 0) return nullptr;
    if (flock(fd, LOCK_EX | LOCK_NB) != 0 || (!append && ftruncate(fd, 0) != 0)) {
        const int err = errno;
        close(fd);
        errno = err;
        return nullptr;
    }
    FILE* f = fdopen(fd, append ? "a" : "w");
    if (!f) close(fd);
    return f;
}

// "%p" in FLM_CSV becomes the process id: one file per launch, never shared.
static std::string csv_expand_path(std::string path) {
    const std::string pid = std::to_string(getpid());
    for (size_t at = path.find("%p"); at != std::string::npos; at = path.find("%p", at + pid.size()))
        path.replace(at, 2, pid);
    return path;
}

// Returns the FILE* (nullptr on failure) and stores the registry key the
// state must release in its destructor.
static FILE* csv_open_registered(const std::string& requested, std::string& reg_key_out) {
    std::lock_guard lk(csv_registry_lock());
    const std::string base_path = csv_expand_path(requested);
    std::string path = base_path;
    FILE* f = nullptr;
    bool append = false;
    for (size_t suffix = 2; suffix < 100; ++suffix) {
        if (csv_registry()[path].active == 0) {         // not used by a live swapchain here
            append = csv_registry()[path].seen;
            if ((f = csv_open_locked(path, append))) break;
            if (errno != EWOULDBLOCK) return nullptr;    // a real error, not another process
        }
        path = base_path + "." + std::to_string(suffix);
    }
    if (!f) return nullptr;
    setvbuf(f, nullptr, _IOFBF, FlmConst::CSV_STDIO_BUF);   // [FIX-30]
    CsvPathInfo& info = csv_registry()[path];
    if (!append)
        fprintf(f, "flip_ns,interval_ns,is_fake,is_hitch,slot,mfg,slot_mean_ns,pacing,present_id,arrival_ns,input_interval_ns,held,wait_ns,previous_wait_ns,estimated_fake,mfg_confidence,source,event,lost,session_id\n");
    info.active++;
    info.seen = true;
    reg_key_out = path;
    if (path != base_path)
        FLM_LOG(LogLevel::WARN, "FLM_CSV '%s' already in use by a live swapchain or another "
                "process — writing to '%s' instead", base_path.c_str(), path.c_str());
    else if (append)
        FLM_LOG(LogLevel::INFO, "FLM_CSV '%s': swapchain recreated — appending "
                "(no header repeat)", base_path.c_str());
    else
        FLM_LOG(LogLevel::INFO, "FLM_CSV writing to '%s'", path.c_str());
    return f;
}

static void csv_release_registered(const std::string& reg_key) {
    if (reg_key.empty()) return;
    std::lock_guard lk(csv_registry_lock());
    auto it = csv_registry().find(reg_key);
    if (it != csv_registry().end() && it->second.active > 0) it->second.active--;
}

// [FIX-59] Parse a cpu list: comma-separated ranges/cores ("0-3", "5",
// "4,5,6", "0-3,8,10-11"). Returns true and fills `set` only if the WHOLE
// spec is valid and selects at least one cpu. Split out of
// apply_thread_policies so the accept/reject behaviour is unit-testable.
static bool parse_cpu_number(const std::string& tok, int& out) {
    if (tok.empty() || tok.size() > 5) return false;
    int v = 0;
    for (char ch : tok) {
        if (ch < '0' || ch > '9') return false;      // "2foo", "+1", " 3" are not cpu numbers
        v = v * 10 + (ch - '0');
    }
    if (v >= CPU_SETSIZE) return false;
    out = v;
    return true;
}

static bool parse_cpu_list(const std::string& s, cpu_set_t& set) {
    cpu_set_t parsed;
    CPU_ZERO(&parsed);
    CPU_ZERO(&set);
    size_t pos = 0;
    while (pos <= s.size()) {
        size_t comma = s.find(',', pos);
        std::string tok = s.substr(pos, (comma == std::string::npos)
                                        ? std::string::npos : comma - pos);
        pos = (comma == std::string::npos) ? s.size() + 1 : comma + 1;
        if (tok.empty()) return false;   // ",," / trailing ","
        size_t dash = tok.find('-');
        int a = 0, b = 0;
        if (dash == std::string::npos) {
            if (!parse_cpu_number(tok, a)) return false;
            b = a;
        } else if (tok.find('-', dash + 1) != std::string::npos   // "0-2-4"
                   || !parse_cpu_number(tok.substr(0, dash), a)
                   || !parse_cpu_number(tok.substr(dash + 1), b) || b < a) {
            return false;
        }
        for (int c = a; c <= b; c++) CPU_SET(c, &parsed);
    }
    set = parsed;                        // only a wholly valid list is used
    return true;
}

static void apply_thread_policies() {
    if (g_config.rt_priority > 0) {
        sched_param sp{};
        sp.sched_priority = g_config.rt_priority;
        if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) != 0)
            FLM_LOG(LogLevel::WARN, "SCHED_FIFO failed (CAP_SYS_NICE?)");
    }
    // [item 13][FIX-59] measurement thread affinity. The old parser only
    // understood ONE range or ONE core — the documented (and DRSTool-
    // suggested) list form "4,5,6" was silently a parse error, so CCD-
    // isolation setups that pin to a non-contiguous core set (e.g. CCD1
    // minus its SMT siblings) could not be expressed at all.
    if (!g_config.measure_cpu.empty()) {
        cpu_set_t set;
        if (parse_cpu_list(g_config.measure_cpu, set)) {
            if (pthread_setaffinity_np(pthread_self(), sizeof(set), &set) != 0)
                FLM_LOG(LogLevel::WARN, "FLM_MEASURE_CPU affinity failed");
        } else {
            FLM_LOG(LogLevel::WARN, "FLM_MEASURE_CPU parse error: %s",
                    g_config.measure_cpu.c_str());
        }
    }
    pthread_setname_np(pthread_self(), "flm-measure");
}

// ============================================================================
// MEASUREMENT THREAD
// ----------------------------------------------------------------------------
// Reads real flip timestamps via presentWait and publishes:
//   slot_interval_ns = median(T) / m   (T = cycle sum of the last m intervals)
//   eff_mfg          = frame-generation multiplier (detected or forced)
//   hitch_left       = flips of suspended pacing after a hitch
//   fifo_vrr         = FIFO swapchain shows a continuous (VRR) cadence
// No gating happens here; the gate runs in the present thread.
// ============================================================================

// [V3-2] FIFO cadence classifier. R = the fastest-flip cluster (p5). On a
// fixed-refresh panel every interval is ~k*R; on VRR below the ceiling the
// intervals are continuous. Only ever latches towards VRR: once pacing starts
// the cadence becomes uniform, which on its own would look "quantised".
static void fifo_classify(SwapchainState* st, int64_t interval_ns) {
    st->fifo_win[st->fifo_n++] = interval_ns;
    if (st->fifo_n < FlmConst::FIFO_WIN) return;
    st->fifo_n = 0;

    int64_t tmp[FlmConst::FIFO_WIN];
    std::copy(st->fifo_win, st->fifo_win + FlmConst::FIFO_WIN, tmp);
    const int k5 = FlmConst::FIFO_WIN / 20;
    std::nth_element(tmp, tmp + k5, tmp + FlmConst::FIFO_WIN);
    const int64_t R = tmp[k5];

    // FIFO on a fixed-refresh panel can only flip on vblank, so no interval
    // is shorter than one refresh period. A cluster faster than any real
    // panel (540 Hz ≈ 1.85 ms) proves the display is not fixed-rate — this
    // also keeps a bimodal MFG pattern whose long interval happens to be an
    // integer multiple of the short one from passing as "quantised".
    int quant = 0;
    if (R >= FlmConst::FIFO_MIN_REFRESH_NS) {
        for (int i = 0; i < FlmConst::FIFO_WIN; i++) {
            const int64_t iv  = st->fifo_win[i];
            const int64_t k   = std::max<int64_t>(1, (iv + R / 2) / R);
            const int64_t err = std::llabs(iv - k * R);
            if (err * 100 < R * FlmConst::FIFO_QUANT_TOL_PCT) quant++;
        }
    }
    const int pct = quant * 100 / FlmConst::FIFO_WIN;
    if (pct < FlmConst::FIFO_VRR_MAX_PCT) {
        if (++st->fifo_vrr_votes >= FlmConst::FIFO_VRR_CONFIRM) {
            st->fifo_vrr.store(true, std::memory_order_relaxed);
            FLM_LOG(LogLevel::INFO, "FIFO swapchain shows a VRR cadence "
                    "(%d%% quantised to %.2f ms) — pacing enabled", pct, (double)R / 1e6);
        }
    } else {
        st->fifo_vrr_votes = 0;
    }
}

static void mfg_publish_estimate(SwapchainState* st, int m, const char* tag) {
    const double p = (double)st->mfg_small_cnt / st->mfg_total_cnt;
    int mhat = std::clamp(p < 0.99 ? (int)std::lround(1.0 / (1.0 - p)) : 4, 1, 4);
    const bool strong = mhat > 1 && p < 0.90 &&
        std::abs(p - (1.0 - 1.0 / mhat)) <= 0.10;
    if (!strong) mhat = 1;
    if (mhat != st->mfg_candidate) { st->mfg_candidate = mhat; st->mfg_votes = 0; }
    st->mfg_votes = std::min(st->mfg_votes + 1, 2);
    // Two windows to promote a burst pattern; one to drop an unsupported estimate.
    if (mhat > 1 && st->mfg_votes < 2) mhat = 1;
    st->mfg_confidence.store(mhat > 1 ? 70 : 0, std::memory_order_relaxed);
    if (mhat != m) {
        FLM_LOG(LogLevel::INFO, "MFG multiplier%s: %d -> %d", tag, m, mhat);
        st->eff_mfg.store(mhat, std::memory_order_relaxed);
        // [V3-16] The T window holds sums of m_old intervals; under m_new they
        // are wrong by an unknown factor (was the multiplier wrong, or did
        // the game change it?). v2 kept them: after 4x→1x the slot stayed at
        // 4T and the floor held every frame (~18 FPS for a second, simulated).
        // Re-bootstrap from the pattern-insensitive slot mean instead.
        st->real_count = st->real_idx = 0;
        st->cyc_since_hitch = 0;
        st->real_median_cache = st->slot_mean_ns * mhat;
    }
    st->mfg_small_cnt = 0;
    st->mfg_total_cnt = 0;
    st->detect_ready.store(true, std::memory_order_relaxed);
}

static void probe_schedule(SwapchainState* st, int64_t tnow) {
    if (st->probe_last_ns == 0) { st->probe_last_ns = tnow; return; }
    if (tnow - st->probe_last_ns >= FlmConst::PROBE_PERIOD_NS) {
        st->probe_left = FlmConst::PROBE_FLIPS;
        st->probe_active.store(true, std::memory_order_relaxed);
        FLM_LOG(LogLevel::DEBUG, "MFG probe: gently relaxed floor for %d flips", FlmConst::PROBE_FLIPS);
    }
}
static void probe_end(SwapchainState* st, int64_t tnow) {
    st->probe_last_ns = tnow;
    st->probe_active.store(false, std::memory_order_relaxed);
}

static void csv_open_lazy(SwapchainState* st) {
    if (g_config.csv_path.empty() || st->csv_open_attempted) return;
    st->csv_open_attempted = true;
    st->csv_fp = csv_open_registered(g_config.csv_path, st->csv_reg_key);
    if (st->csv_fp) {
        st->csv_buf = std::make_unique_for_overwrite<SwapchainState::CsvRow[]>(FlmConst::CSV_BUFFER);
    } else {
        FLM_LOG(LogLevel::WARN, "FLM_CSV fopen('%s') failed: %s",
                g_config.csv_path.c_str(), strerror(errno));
    }
}

// One real flip interval. All of this used to be inline in the thread loop.
static void measurement_gap(SwapchainState* st, int64_t tnow, int64_t duration,
                            int64_t flip, const Submission& sub, const char* source,
                            const char* reason, uint64_t lost = 0) {
    st->gaps.fetch_add(1, std::memory_order_relaxed);
    if (!st->degraded.exchange(true, std::memory_order_relaxed))
        FLM_LOG(LogLevel::WARN, "Measurement discontinuity (%s/%s); floor suspended until reliable samples return", source, reason);
    st->recovery_samples = 0;
    st->recovery_drop_snapshot = st->dropped.load(std::memory_order_relaxed);
    st->last_flip_ns.store(0, std::memory_order_relaxed);
    st->detect_ready.store(false, std::memory_order_relaxed);
    st->reanchor_req.store(true, std::memory_order_release);
    st->mfg_confidence.store(0, std::memory_order_relaxed);
    csv_open_lazy(st);
    st->csv_push(flip, duration, false, sub, st->eff_mfg.load(), -1, 0, source, reason, lost);
    st->csv_sync(tnow);
}

static int percentile99_index(int n) { return (99 * n - 1) / 100; }

static void process_interval(SwapchainState* st, int64_t tnow, int64_t interval_ns,
                             int64_t flip_ns, const Submission& sub = {},
                             const char* source = "unknown") {
    if (interval_ns <= 0) return;
    if (interval_ns > FlmConst::MEAS_FRESH_NS) {
        measurement_gap(st, tnow, interval_ns, flip_ns, sub, source, "long_gap");
        return;
    }
    st->valid.fetch_add(1, std::memory_order_relaxed);
    const auto dropped = st->dropped.load(std::memory_order_relaxed);
    if (dropped != st->recovery_drop_snapshot) {
        st->recovery_drop_snapshot = dropped;
        st->recovery_samples = 0;
        st->degraded.store(true, std::memory_order_relaxed);
        st->reanchor_req.store(true, std::memory_order_release);
        st->detect_ready.store(false, std::memory_order_relaxed);
    }
    if (st->degraded.load(std::memory_order_relaxed) && ++st->recovery_samples >= FlmConst::MFG_DETECT_WINDOW) {
        st->degraded.store(false, std::memory_order_relaxed);
        if (st->dropped.load(std::memory_order_relaxed) != dropped)
            st->degraded.store(true, std::memory_order_relaxed);
        else FLM_LOG(LogLevel::INFO, "Measurement recovered (%s)", source);
    }
    // [V31-1] The gate saw a sustained hold and is letting frames through
    // unpaced: drop everything the floor shaped and rebuild T and the slot
    // mean from the natural cadence (warm=false → no clamp against old T).
    if (st->reanchor_req.load(std::memory_order_relaxed) &&
        st->reanchor_req.exchange(false, std::memory_order_acquire)) {
        st->real_count = st->real_idx = 0;
        st->cyc_since_hitch = 0;
        st->slot_count = st->slot_idx = 0;
        st->slot_sum = 0;
        std::fill(st->slot_win, st->slot_win + FlmConst::SLOT_WINDOW, 0);
        st->mfg_small_cnt = st->mfg_total_cnt = 0;
        st->input_idx = st->input_count = 0;
        st->input_sum = st->input_mean_ns = 0;
        std::fill(std::begin(st->input_win), std::end(st->input_win), 0);
        st->mfg_votes = 0;
    }
    const int     m      = st->eff_mfg.load(std::memory_order_relaxed);
    const int64_t T_prev = st->real_median_cache;
    const bool    warm   = st->real_count >= 4;
    // [V3-15] Reference period for hitch/clamp decisions. The cycle-sum median
    // can be far too small: before m is known (m=1) it is the median of RAW
    // intervals, i.e. ε at 4x. v2 then flagged every real frame as a hitch,
    // a hitch blocks the cycle sums, so T could never recover — the pacer was
    // dead for the whole session. slot_mean*m is pattern-insensitive (mean of
    // a full lcm(1..4) window = T/m) and bounds it from below.
    const int64_t T_ref  = std::max<int64_t>(T_prev, st->slot_mean_ns * std::max(1, m));
    const bool    lat    = pacing_config().mode == PaceMode::LATENCY;

    // ── Hitch first, from the raw interval ─────────────────────────────────
    const bool is_hitch = warm && interval_ns > SwapchainState::hitch_threshold(T_ref);
    if (is_hitch) {
        st->hitch_left.store(SwapchainState::hitch_recovery(m, lat), std::memory_order_relaxed);
        st->cyc_since_hitch = 0;   // keep the ring, only suppress sums spanning the hitch
    } else {
        int hl = st->hitch_left.load(std::memory_order_relaxed);
        if (hl > 0) st->hitch_left.store(hl - 1, std::memory_order_relaxed);

        // Cycle sum: the last m raw intervals add up to T regardless of how
        // the pacer distributed them (ε+(T-ε) = floor+(T-floor) = m*T/m = T).
        st->cyc_win[st->cyc_idx] = interval_ns;
        st->cyc_idx = (st->cyc_idx + 1) % FlmConst::CYC_RING;
        if (st->cyc_count < FlmConst::CYC_RING) st->cyc_count++;
        if (st->cyc_since_hitch < FlmConst::CYC_RING) st->cyc_since_hitch++;

        const int mm = std::clamp(m, 1, FlmConst::CYC_RING);
        if (st->cyc_count >= mm && st->cyc_since_hitch >= mm) {
            int64_t T_est = 0;
            for (int k = 0; k < mm; k++)
                T_est += st->cyc_win[(st->cyc_idx - 1 - k + FlmConst::CYC_RING) %
                                     FlmConst::CYC_RING];
            if (warm) T_est = std::clamp(T_est, T_ref / 4, T_ref * 2);
            st->real_win[st->real_idx] = T_est;
            st->real_idx = (st->real_idx + 1) % FlmConst::REAL_WINDOW;
            if (st->real_count < FlmConst::REAL_WINDOW) st->real_count++;
            st->real_median_recompute();
        }
        if (st->is_fifo() && !st->fifo_vrr.load(std::memory_order_relaxed))
            fifo_classify(st, interval_ns);
    }

    // Slot mean over display intervals (= T/m), separate from input cadence.
    {
        int64_t safe_iv = std::clamp<int64_t>(interval_ns, 100'000LL,
                                              std::max<int64_t>(st->slot_mean_ns * 4, 100'000LL));
        st->slot_sum += safe_iv - st->slot_win[st->slot_idx];
        st->slot_win[st->slot_idx] = safe_iv;
        st->slot_idx = (st->slot_idx + 1) % FlmConst::SLOT_WINDOW;
        if (st->slot_count < FlmConst::SLOT_WINDOW) st->slot_count++;
        st->slot_mean_ns = st->slot_sum / st->slot_count;
    }

    // Detect strong burst patterns from pre-gate arrivals, not shaped flip intervals.
    // Even these timings are only circumstantial (a game can alternate render costs).
    // A profile multiplier is used for control, never treated as an origin marker.
    const int64_t arrival_interval = sub.sequence ? sub.input_interval_ns : interval_ns;
    // For serial presenters the previous artificial hold is part of the
    // next call's entry interval. Discount it only once burst evidence exists;
    // this is still an approximation, not an independent GPU timestamp.
    const int64_t raw = arrival_interval > 0 && m > 1 && sub.previous_wait_ns > 0
        ? std::max<int64_t>(100'000, arrival_interval - sub.previous_wait_ns) : arrival_interval;
    bool small = false;
    if (raw > 0 && raw <= FlmConst::MEAS_FRESH_NS) {
        st->input_sum += raw - st->input_win[st->input_idx];
        st->input_win[st->input_idx] = raw;
        st->input_idx = (st->input_idx + 1) % FlmConst::SLOT_WINDOW;
        if (st->input_count < FlmConst::SLOT_WINDOW) ++st->input_count;
        st->input_mean_ns = st->input_sum / st->input_count;
        small = raw * 100 < st->input_mean_ns * 45;
        if (st->input_count == FlmConst::SLOT_WINDOW && g_config.mfg_mult_env == 0) {
            st->mfg_small_cnt += small;
            if (++st->mfg_total_cnt >= FlmConst::MFG_DETECT_WINDOW)
                mfg_publish_estimate(st, m, " (arrival estimate)");
        }
    }
    if (g_config.mfg_mult_env > 0) {
        if (m != g_config.mfg_mult_env) {
            st->eff_mfg.store(g_config.mfg_mult_env, std::memory_order_relaxed);
            st->real_count = st->real_idx = st->cyc_since_hitch = 0;
            st->real_median_cache = st->slot_mean_ns * g_config.mfg_mult_env;
        }
        st->mfg_confidence.store(100, std::memory_order_relaxed); // profile, not verification
        st->detect_ready.store(true, std::memory_order_relaxed);
    }
    // Only probe when a raw estimate is unavailable. Keep the transition short
    // and gently relax the floor; normal input evidence needs no periodic disruption.
    if (st->probe_left > 0) {
        if (--st->probe_left == 0) probe_end(st, tnow);
    } else if (raw <= 0 && m > 1) probe_schedule(st, tnow);

    // ── Publish slot = T/m for the floor gate ───────────────────────────────
    {
        const int mm = std::max(1, st->eff_mfg.load(std::memory_order_relaxed));
        st->slot_interval_ns.store(std::max<int64_t>(st->real_median_cache / mm,
                                                     FlmConst::MIN_FLOOR_NS),
                                   std::memory_order_relaxed);
    }

    // Telemetry is optional. All three summary metrics cover flip intervals,
    // including generated frames, and fake/hitch counts annotate that sample set.
    if (!g_config.telemetry_enabled()) return;
    const int confidence = st->mfg_confidence.load(std::memory_order_relaxed);
    const int multiplier = st->eff_mfg.load(std::memory_order_relaxed);
    bool estimate_supported = confidence == 70;
    if (confidence == 100 && multiplier > 1 && st->input_count == FlmConst::SLOT_WINDOW) {
        int short_count = 0;
        for (auto iv : st->input_win) short_count += iv * 100 < st->input_mean_ns * 45;
        const int expected = FlmConst::SLOT_WINDOW * (multiplier - 1) / multiplier;
        estimate_supported = std::abs(short_count - expected) <= 1;
    }
    const int estimated_fake = raw > 0 && st->input_count == FlmConst::SLOT_WINDOW &&
        estimate_supported && multiplier > 1 && !is_hitch ? (small ? 1 : 0) : -1;
    if (st->csv_fp) {
        st->csv_push(flip_ns, interval_ns, is_hitch, sub, st->eff_mfg.load(),
                     estimated_fake, sub.previous_wait_ns > 0 && confidence == 70 ? 40 : confidence, source);
        st->csv_sync(tnow);
    }
    if (!g_config.stats) return;
    st->stat_sum_ns += interval_ns;
    st->stat_max_ns = std::max(st->stat_max_ns, interval_ns);
    st->stat_frames++;
    st->stat_fake += estimated_fake == 1;
    st->stat_unknown += estimated_fake < 0;
    st->stat_hitch += is_hitch;
    if (st->stat_ring_n < FlmConst::STAT_RING)
        st->stat_ring[st->stat_ring_n++] = interval_ns;

    if (tnow - st->stat_last_ns >= FlmConst::STATS_INTERVAL_NS) {
        double avg_ms = ((double)st->stat_sum_ns / (double)st->stat_frames) / 1e6;
        double max_ms = (double)st->stat_max_ns / 1e6;
        double p99_ms = 0.0;
        if (st->stat_ring && st->stat_ring_n > 0) {
            int64_t* ring = st->stat_ring.get();
            const int n = st->stat_ring_n;
            const int k = percentile99_index(n);
            std::nth_element(ring, ring + k, ring + n);
            p99_ms = (double)ring[k] / 1e6;
        }
        FLM_LOG(LogLevel::INFO,
            "STATS 5s: n=%d avg=%.2fms p99=%.2fms max=%.2fms estimated_fake=%d unestimated=%d hitch=%d "
            "mfg=%d confidence=%d ratio=%d slot=%.2fms%s source=%s valid=%llu dropped=%llu immediate=%llu gaps=%llu",
            st->stat_frames, avg_ms, p99_ms, max_ms, st->stat_fake, st->stat_unknown, st->stat_hitch,
            st->eff_mfg.load(), st->mfg_confidence.load(), st->eff_ratio.load(),
            (double)st->slot_interval_ns.load() / 1e6,
            !st->is_fifo() ? "" : (st->fifo_vrr.load() ? " fifo=vrr" : " fifo=fixed"), source,
            (unsigned long long)st->valid.load(), (unsigned long long)st->dropped.load(),
            (unsigned long long)st->immediate.load(), (unsigned long long)st->gaps.load());
        st->stat_sum_ns = st->stat_max_ns = 0;
        st->stat_frames = st->stat_fake = st->stat_unknown = st->stat_hitch = 0;
        st->stat_ring_n = 0;
        st->stat_last_ns = tnow;
    }
}

static void reset_measurement_history(SwapchainState* st) {
    st->fifo_n = st->fifo_vrr_votes = 0;
    st->fifo_vrr.store(false, std::memory_order_relaxed);
    st->detect_ready.store(false, std::memory_order_relaxed);
    st->mfg_confidence.store(0, std::memory_order_relaxed);
    st->hitch_left.store(0, std::memory_order_relaxed);
    st->probe_left = 0;
    probe_end(st, 0);
}

static void measure_display_timing(std::stop_token stop, SwapchainState* st) {
    DisplayTiming& timing = *st->display_timing;
    uint64_t epoch = 0, sequence = 0;
    int64_t last_timestamp = 0;
    for (;;) {
        const uint32_t seq = st->submit_seq.load(std::memory_order_acquire);
        if (timing.use_present_wait.load(std::memory_order_acquire)) break;
        DisplayTiming::Batch batch;
        if (!timing.pop(batch)) {
            if (stop.stop_requested()) break; // queued timestamps need no further driver calls
            st->submit_seq.wait(seq, std::memory_order_acquire);
            continue;
        }
        if (batch.epoch != st->measurement_epoch.load(std::memory_order_acquire)) continue;
        const int64_t observed = now_ns();
        if (batch.epoch != epoch) {
            epoch = batch.epoch;
            last_timestamp = 0;
            st->reanchor_req.store(true, std::memory_order_release);
            reset_measurement_history(st);
        } else if (batch.sequence != sequence + 1) {
            measurement_gap(st, observed, 0, 0, {}, "display_timing", "batch_loss", batch.sequence - sequence - 1);
            last_timestamp = 0;
        }
        sequence = batch.sequence;
        // Sort indices, preserving the identity and gate decision of each timestamp.
        std::array<uint32_t, DisplayTiming::batch_size> order{};
        for (uint32_t i = 0; i < batch.count; ++i) order[i] = i;
        std::sort(order.begin(), order.begin() + batch.count, [&batch](auto a, auto b) {
            return batch.timestamps[a] < batch.timestamps[b];
        });
        csv_open_lazy(st);
        for (uint32_t i = 0; i < batch.count; ++i) {
            if (epoch != st->measurement_epoch.load(std::memory_order_acquire)) break;
            const auto index = order[i];
            const int64_t timestamp = batch.timestamps[index];
            const auto& sub = batch.submissions[index];
            if (timestamp <= last_timestamp) {
                if (timestamp < last_timestamp) {
                    st->dropped.fetch_add(1, std::memory_order_relaxed);
                    measurement_gap(st, observed, 0, timestamp, sub, "display_timing", "late_record", 1);
                    last_timestamp = 0;
                }
                continue;
            }
            if (last_timestamp != 0)
                process_interval(st, observed, timestamp - last_timestamp, timestamp, sub, "display_timing");
            last_timestamp = timestamp;
            st->last_flip_ns.store(observed, std::memory_order_relaxed);
        }
    }
}

static void measure_present_wait(std::stop_token stop, SwapchainState* st) {
    Submission pending{};
    uint64_t epoch = 0, last_sequence = 0;
    int64_t last_display_ns = 0;
    bool last_valid = false;
    for (;;) {
        const uint32_t seq = st->submit_seq.load(std::memory_order_acquire);
        if (stop.stop_requested()) break;
#ifdef FLM_PGO_INSTRUMENTED
        flm_gcov_periodic_dump();
#endif
        const auto current_epoch = st->measurement_epoch.load(std::memory_order_acquire);
        if (current_epoch != epoch) {
            epoch = current_epoch;
            if (pending.epoch != epoch) pending = {};
            last_sequence = 0;
            last_valid = false;
            reset_measurement_history(st);
        }
        if (!pending.id && !st->wait_queue.pop(pending)) {
            st->submit_seq.wait(seq, std::memory_order_acquire);
            continue;
        }
        if (pending.epoch != epoch && pending.epoch == st->measurement_epoch.load(std::memory_order_acquire)) {
            epoch = pending.epoch;
            last_sequence = 0;
            last_valid = false;
            reset_measurement_history(st);
        }
        if (pending.epoch != epoch || !st->measuring.load(std::memory_order_acquire)) {
            pending = {};
            last_valid = false;
            continue;
        }
        const int64_t t0 = now_ns();
        const VkResult r = st->disp->WaitForPresentKHR(st->device, st->swapchain,
                                                       pending.id, FlmConst::WAIT_TIMEOUT_NS);
        if (r == VK_TIMEOUT) {
            // Retry the same successful ID. The exact intervening display time is unknown.
            if (last_valid) measurement_gap(st, now_ns(), 0, 0, pending, "present_wait", "timeout");
            last_valid = false;
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
            continue;
        }
        if (r == VK_ERROR_OUT_OF_DATE_KHR || r == VK_ERROR_SURFACE_LOST_KHR) {
            measurement_gap(st, now_ns(), 0, 0, pending, "present_wait", "surface_lost", 1);
            pending = {};
            last_valid = false;
            st->submit_seq.wait(seq, std::memory_order_acquire);
            continue;
        }
        if (r != VK_SUCCESS && r != VK_SUBOPTIMAL_KHR) {
            measurement_gap(st, now_ns(), 0, 0, pending, "present_wait", "driver_error", 1);
            break;
        }
        const Submission sub = pending;
        pending = {};
        if (st->measurement_epoch.load(std::memory_order_acquire) != epoch) {
            last_valid = false;
            continue;
        }
        const int64_t tnow = now_ns();
        if (last_sequence && sub.sequence != last_sequence + 1) {
            measurement_gap(st, tnow, 0, 0, sub, "present_wait", "submission_loss",
                            sub.sequence - last_sequence - 1);
            last_valid = false;
        }
        last_sequence = sub.sequence;
        if (tnow - t0 < FlmConst::IMMEDIATE_NS) {
            // No timestamp can be inferred: this ID might have been replaced or
            // already displayed. Never bridge over even one such completion.
            st->immediate.fetch_add(1, std::memory_order_relaxed);
            measurement_gap(st, tnow, 0, 0, sub, "present_wait", "immediate", 1);
            last_valid = false;
            continue;
        }
        csv_open_lazy(st);
        if (last_valid) process_interval(st, tnow, tnow - last_display_ns, tnow, sub, "present_wait");
        last_display_ns = tnow;
        last_valid = true;
        st->last_flip_ns.store(tnow, std::memory_order_relaxed);
    }
}

// The state outlives the worker. Teardown joins before releasing the swapchain.
static void measurement_thread_fn(std::stop_token stop, SwapchainState* st) {
    apply_thread_policies();
    if (g_config.stats)
        st->stat_ring = std::make_unique_for_overwrite<int64_t[]>(FlmConst::STAT_RING);
    st->stat_last_ns = now_ns();
    if (st->display_timing) measure_display_timing(stop, st);
    if (!stop.stop_requested() && st->disp->has_present_wait) measure_present_wait(stop, st);

    const auto lost = st->dropped.load(std::memory_order_relaxed);
    if (lost || st->immediate.load() || st->gaps.load() || g_config.telemetry_enabled()) {
        FLM_LOG(lost || st->immediate.load() ? LogLevel::WARN : LogLevel::INFO,
                "Measurement ended: submitted=%llu valid=%llu dropped=%llu immediate=%llu gaps=%llu",
                (unsigned long long)st->present_seq.load(), (unsigned long long)st->valid.load(), (unsigned long long)lost,
                (unsigned long long)st->immediate.load(), (unsigned long long)st->gaps.load());
    }
    if (st->present_seq.load() || lost) {
        csv_open_lazy(st);
        const char* source = st->uses_display_timing() ? "display_timing" : "present_wait";
        if (lost) // includes losses at the end with no successor to expose the gap
            st->csv_push(0, 0, false, {}, st->eff_mfg.load(), -1, 0, source, "loss_total", lost);
        Submission summary{};
        summary.sequence = st->present_seq.load();
        st->csv_push(0, 0, false, summary, st->eff_mfg.load(), -1, 0, source, "summary");
    }
    st->csv_close();   // [V3-12] flush + close + registry release on the owner thread
    FLM_LOG(LogLevel::DEBUG, "Measurement thread stopped");
}


// ============================================================================
// LAYER HOOKS
// ============================================================================
extern "C" {

// Forward
VK_LAYER_EXPORT PFN_vkVoidFunction VKAPI_CALL FLM_vkGetInstanceProcAddr(VkInstance, const char*);
VK_LAYER_EXPORT PFN_vkVoidFunction VKAPI_CALL FLM_vkGetDeviceProcAddr(VkDevice, const char*);

VK_LAYER_EXPORT VkResult VKAPI_CALL FLM_vkCreateInstance(
    const VkInstanceCreateInfo* pCreateInfo,
    const VkAllocationCallbacks* pAllocator, VkInstance* pInstance)
{
    init_config();

    auto* chain = (VkLayerInstanceCreateInfo*)pCreateInfo->pNext;
    while (chain && !(chain->sType == VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO &&
                      chain->function == VK_LAYER_LINK_INFO))
        chain = (VkLayerInstanceCreateInfo*)chain->pNext;
    if (!chain) return VK_ERROR_INITIALIZATION_FAILED;

    PFN_vkGetInstanceProcAddr gipa = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    chain->u.pLayerInfo = chain->u.pLayerInfo->pNext;

    auto fn = (PFN_vkCreateInstance)gipa(VK_NULL_HANDLE, "vkCreateInstance");
    if (!fn) return VK_ERROR_INITIALIZATION_FAILED;
    VkResult res = fn(pCreateInfo, pAllocator, pInstance);
    if (res != VK_SUCCESS) return res;

    InstanceDispatch d{};
    d.GetInstanceProcAddr        = (PFN_vkGetInstanceProcAddr)gipa(*pInstance, "vkGetInstanceProcAddr");
    d.DestroyInstance            = (PFN_vkDestroyInstance)gipa(*pInstance, "vkDestroyInstance");
    // [item 2] core 1.1 function; fall back to KHR variant if absent.
    d.GetPhysicalDeviceFeatures2 = (PFN_vkGetPhysicalDeviceFeatures2)gipa(*pInstance, "vkGetPhysicalDeviceFeatures2");
    if (!d.GetPhysicalDeviceFeatures2)
        d.GetPhysicalDeviceFeatures2 = (PFN_vkGetPhysicalDeviceFeatures2)gipa(*pInstance, "vkGetPhysicalDeviceFeatures2KHR");

    d.EnumerateDeviceExtensionProperties = (PFN_vkEnumerateDeviceExtensionProperties)
        gipa(*pInstance, "vkEnumerateDeviceExtensionProperties");

    std::unique_lock lk(g_inst_lock);
    g_inst_map[*pInstance]                       = d;
    g_instkey_map[dispatch_key((void*)*pInstance)] = *pInstance;  // [item 2]
    return VK_SUCCESS;
}

VK_LAYER_EXPORT void VKAPI_CALL FLM_vkDestroyInstance(
    VkInstance instance, const VkAllocationCallbacks* pAllocator)
{
    InstanceDispatch d{};
    {
        std::unique_lock lk(g_inst_lock);
        auto it = g_inst_map.find(instance);
        if (it != g_inst_map.end()) { d = it->second; g_inst_map.erase(it); }
        g_instkey_map.erase(dispatch_key((void*)instance));
    }
    if (d.DestroyInstance) d.DestroyInstance(instance, pAllocator);
}

static InstanceDispatch instance_dispatch_for(VkPhysicalDevice gpu) {
    InstanceDispatch inst{};
    std::shared_lock lk(g_inst_lock);
    auto kit = g_instkey_map.find(dispatch_key((void*)gpu));
    if (kit != g_instkey_map.end()) {
        auto it = g_inst_map.find(kit->second);
        if (it != g_inst_map.end()) inst = it->second;
    }
    return inst;
}

static bool supports_display_timing(VkPhysicalDevice gpu, const InstanceDispatch& inst) {
    const auto enumerate = inst.EnumerateDeviceExtensionProperties;
    if (!enumerate) return false;
    uint32_t count = 0;
    if (enumerate(gpu, nullptr, &count, nullptr) != VK_SUCCESS || count == 0) return false;
    std::vector<VkExtensionProperties> extensions(count);
    const auto result = enumerate(gpu, nullptr, &count, extensions.data());
    if (result != VK_SUCCESS && result != VK_INCOMPLETE) return false;
    return std::any_of(extensions.begin(), extensions.begin() + count, [](const auto& extension) {
        return !strcmp(extension.extensionName, VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME);
    });
}

static bool query_present_features(VkPhysicalDevice gpu, const InstanceDispatch& inst) {
    if (!inst.GetPhysicalDeviceFeatures2) return false;

    VkPhysicalDevicePresentIdFeaturesKHR   id_f{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_ID_FEATURES_KHR, nullptr, VK_FALSE};
    VkPhysicalDevicePresentWaitFeaturesKHR wait_f{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_WAIT_FEATURES_KHR, &id_f, VK_FALSE};
    VkPhysicalDeviceFeatures2 f2{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, &wait_f, {}};
    inst.GetPhysicalDeviceFeatures2(gpu, &f2);
    return id_f.presentId && wait_f.presentWait;
}

VK_LAYER_EXPORT VkResult VKAPI_CALL FLM_vkCreateDevice(
    VkPhysicalDevice gpu, const VkDeviceCreateInfo* pCreateInfo,
    const VkAllocationCallbacks* pAllocator, VkDevice* pDevice)
{
    auto* chain = (VkLayerDeviceCreateInfo*)pCreateInfo->pNext;
    while (chain && !(chain->sType == VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO &&
                      chain->function == VK_LAYER_LINK_INFO))
        chain = (VkLayerDeviceCreateInfo*)chain->pNext;
    if (!chain) return VK_ERROR_INITIALIZATION_FAILED;

    PFN_vkGetInstanceProcAddr gipa = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    PFN_vkGetDeviceProcAddr   gdpa = chain->u.pLayerInfo->pfnNextGetDeviceProcAddr;
    chain->u.pLayerInfo = chain->u.pLayerInfo->pNext;

    // [FIX-13] SAVE the chain position for retry (loader's shared mutable
    // struct; sub-layers also advance it — without restoring, a 2nd call
    // crashes).
    VkLayerDeviceLink* next_link = chain->u.pLayerInfo;

    const auto fn = (PFN_vkCreateDevice)gipa(VK_NULL_HANDLE, "vkCreateDevice");
    if (!fn) return VK_ERROR_INITIALIZATION_FAILED;

    std::vector<const char*> exts;
    if (pCreateInfo->enabledExtensionCount > 0) {
        exts.assign(pCreateInfo->ppEnabledExtensionNames, pCreateInfo->ppEnabledExtensionNames +
                    pCreateInfo->enabledExtensionCount);
    }
    const auto enabled = [&exts](const char* name) {
        return std::any_of(exts.begin(), exts.end(),
                           [name](const char* extension) { return !strcmp(extension, name); });
    };
    const bool app_has_id = enabled(VK_KHR_PRESENT_ID_EXTENSION_NAME);
    const bool app_has_wait = enabled(VK_KHR_PRESENT_WAIT_EXTENSION_NAME);
    const bool app_uses_swapchain = enabled(VK_KHR_SWAPCHAIN_EXTENSION_NAME);
    const auto inst = instance_dispatch_for(gpu);

    // GOOGLE timing records are consumed by a query. Collect only from a
    // private stream on devices where the application did not enable it.
    const bool want_timing = app_uses_swapchain && !enabled(VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME) &&
        !enabled("VK_EXT_present_timing") && supports_display_timing(gpu, inst);

    // [FIX-14] Don't re-inject feature structs already present in pNext.
    // [V3-19] Also capture the VALUES the app set: a struct present with
    // VK_FALSE leaves the feature off even though the extension name is enabled.
    bool chain_id_feat = false, chain_wait_feat = false;
    bool app_id_on = false, app_wait_on = false;
    for (const VkBaseInStructure* p = (const VkBaseInStructure*)pCreateInfo->pNext;
         p; p = p->pNext) {
        if (p->sType == VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_ID_FEATURES_KHR) {
            chain_id_feat = true;
            app_id_on = ((const VkPhysicalDevicePresentIdFeaturesKHR*)p)->presentId == VK_TRUE;
        }
        if (p->sType == VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_WAIT_FEATURES_KHR) {
            chain_wait_feat = true;
            app_wait_on = ((const VkPhysicalDevicePresentWaitFeaturesKHR*)p)->presentWait == VK_TRUE;
        }
    }

    const bool want_inject = app_uses_swapchain &&
        (!chain_id_feat || app_id_on) && (!chain_wait_feat || app_wait_on) &&
        query_present_features(gpu, inst);
    if (want_inject) {
        if (!app_has_id) exts.push_back(VK_KHR_PRESENT_ID_EXTENSION_NAME);
        if (!app_has_wait) exts.push_back(VK_KHR_PRESENT_WAIT_EXTENSION_NAME);
    }

    VkPhysicalDevicePresentIdFeaturesKHR   id_feat{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_ID_FEATURES_KHR, nullptr, VK_TRUE};
    VkPhysicalDevicePresentWaitFeaturesKHR wait_feat{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRESENT_WAIT_FEATURES_KHR, nullptr, VK_TRUE};

    VkDeviceCreateInfo ci = *pCreateInfo;
    const void* tail = ci.pNext;
    if (want_inject && !chain_wait_feat) { wait_feat.pNext = (void*)tail; tail = &wait_feat; }
    if (want_inject && !chain_id_feat)   { id_feat.pNext   = (void*)tail; tail = &id_feat; }
    ci.pNext = tail;

    const bool changed_wait = want_inject && (!app_has_id || !app_has_wait ||
                                               !chain_id_feat || !chain_wait_feat);
    const auto retryable = [](VkResult result) {
        return result == VK_ERROR_EXTENSION_NOT_PRESENT || result == VK_ERROR_FEATURE_NOT_PRESENT ||
               result == VK_ERROR_INITIALIZATION_FAILED;
    };
    VkResult res = VK_ERROR_EXTENSION_NOT_PRESENT;
    bool created_with_display_timing = false;
    bool created_with_wait = false;
    if (want_timing) {
        exts.push_back(VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME);
        ci.ppEnabledExtensionNames = exts.data();
        ci.enabledExtensionCount = (uint32_t)exts.size();
        res = fn(gpu, &ci, pAllocator, pDevice);
        created_with_display_timing = res == VK_SUCCESS;
        created_with_wait = created_with_display_timing && changed_wait;
        exts.pop_back();
        if (!created_with_display_timing) {
            if (!retryable(res)) return res;
            chain->u.pLayerInfo = next_link;
        }
    }
    if (!created_with_display_timing) {
        ci.ppEnabledExtensionNames = exts.data();
        ci.enabledExtensionCount = (uint32_t)exts.size();
        res = fn(gpu, changed_wait ? &ci : pCreateInfo, pAllocator, pDevice);
        created_with_wait = changed_wait && res == VK_SUCCESS;
        if (changed_wait && retryable(res)) {
            FLM_LOG(LogLevel::WARN, "CreateDevice with presentWait failed (%d), falling back", (int)res);
            chain->u.pLayerInfo = next_link;
            res = fn(gpu, pCreateInfo, pAllocator, pDevice);
        }
    }
    if (res != VK_SUCCESS) return res;

    DeviceDispatch d{};
    d.GetDeviceProcAddr   = (PFN_vkGetDeviceProcAddr)gdpa(*pDevice, "vkGetDeviceProcAddr");
    d.DestroyDevice       = (PFN_vkDestroyDevice)gdpa(*pDevice, "vkDestroyDevice");
    d.QueuePresentKHR     = (PFN_vkQueuePresentKHR)gdpa(*pDevice, "vkQueuePresentKHR");
    d.WaitForPresentKHR   = (PFN_vkWaitForPresentKHR)gdpa(*pDevice, "vkWaitForPresentKHR");
    if (created_with_display_timing) {
        d.GetPastPresentationTiming = (PFN_vkGetPastPresentationTimingGOOGLE)
            gdpa(*pDevice, "vkGetPastPresentationTimingGOOGLE");
        d.GetRefreshCycleDuration = (PFN_vkGetRefreshCycleDurationGOOGLE)
            gdpa(*pDevice, "vkGetRefreshCycleDurationGOOGLE");
    }
    d.CreateSwapchainKHR  = (PFN_vkCreateSwapchainKHR)gdpa(*pDevice, "vkCreateSwapchainKHR");
    d.DestroySwapchainKHR = (PFN_vkDestroySwapchainKHR)gdpa(*pDevice, "vkDestroySwapchainKHR");
    d.GetDeviceQueue      = (PFN_vkGetDeviceQueue)gdpa(*pDevice, "vkGetDeviceQueue");
    d.GetDeviceQueue2     = (PFN_vkGetDeviceQueue2)gdpa(*pDevice, "vkGetDeviceQueue2");

    // A non-null dispatch pointer does not prove the extensions and features
    // were enabled. Respect explicitly supplied app feature values.
    const bool id_on   = chain_id_feat   ? app_id_on   : created_with_wait;
    const bool wait_on = chain_wait_feat ? app_wait_on : created_with_wait;
    const bool ext_ok  = created_with_wait || (app_has_id && app_has_wait);
    d.has_present_wait = d.WaitForPresentKHR && ext_ok && id_on && wait_on;
    d.app_owns_present_ids = app_has_id && app_id_on;
    if (app_uses_swapchain) {
        FLM_LOG(LogLevel::INFO, "Measurement backend: %s",
                d.GetPastPresentationTiming ? "VK_GOOGLE_display_timing" :
                d.has_present_wait ? "VK_KHR_present_wait" : "none (limiter available)");
    }

    std::unique_lock lk(g_dev_lock);
    g_dev_map[*pDevice] = d;
    return VK_SUCCESS;
}

VK_LAYER_EXPORT void VKAPI_CALL FLM_vkDestroyDevice(
    VkDevice device, const VkAllocationCallbacks* pAllocator)
{
    // [FIX-2] Stop+join all swapchain states belonging to this device.
    std::vector<std::shared_ptr<SwapchainState>> orphans;
    {
        std::unique_lock lk(g_sc_lock);
        for (auto it = g_sc_map.begin(); it != g_sc_map.end();) {
            if (it->second->device == device) {
                orphans.push_back(std::move(it->second));
                it = g_sc_map.erase(it);
            } else ++it;
        }
    }
    g_sc_gen.fetch_add(1, std::memory_order_release);   // [FIX-50] invalidate caches
    for (auto& st : orphans) stop_and_join(st);

    {
        std::unique_lock qlk(g_queue_lock);
        std::erase_if(g_queue_map, [device](const auto& kv) {
            return kv.second.device == device;
        });
    }
    g_queue_gen.fetch_add(1, std::memory_order_release);   // [V3-11]

    DeviceDispatch d{};
    {
        std::unique_lock lk(g_dev_lock);
        auto it = g_dev_map.find(device);
        if (it != g_dev_map.end()) { d = it->second; g_dev_map.erase(it); }
    }
    if (d.DestroyDevice) d.DestroyDevice(device, pAllocator);
}

// [FIX-9] Populate queue map at create time.
VK_LAYER_EXPORT void VKAPI_CALL FLM_vkGetDeviceQueue(
    VkDevice device, uint32_t qf, uint32_t qi, VkQueue* pQueue)
{
    DeviceDispatch* disp = find_device_dispatch(device);
    if (!disp || !disp->GetDeviceQueue) { if (pQueue) *pQueue = VK_NULL_HANDLE; return; }
    disp->GetDeviceQueue(device, qf, qi, pQueue);
    if (pQueue && *pQueue != VK_NULL_HANDLE) {
        std::unique_lock lk(g_queue_lock);
        g_queue_map[*pQueue] = QueueData{device, disp};
    }
}

VK_LAYER_EXPORT void VKAPI_CALL FLM_vkGetDeviceQueue2(
    VkDevice device, const VkDeviceQueueInfo2* pInfo, VkQueue* pQueue)
{
    DeviceDispatch* disp = find_device_dispatch(device);
    if (!disp || !disp->GetDeviceQueue2) { if (pQueue) *pQueue = VK_NULL_HANDLE; return; }
    disp->GetDeviceQueue2(device, pInfo, pQueue);
    if (pQueue && *pQueue != VK_NULL_HANDLE) {
        std::unique_lock lk(g_queue_lock);
        g_queue_map[*pQueue] = QueueData{device, disp};
    }
}

VK_LAYER_EXPORT VkResult VKAPI_CALL FLM_vkCreateSwapchainKHR(
    VkDevice device, const VkSwapchainCreateInfoKHR* pCreateInfo,
    const VkAllocationCallbacks* pAllocator, VkSwapchainKHR* pSwapchain)
{
    DeviceDispatch* disp = find_device_dispatch(device);
    if (!disp || !disp->CreateSwapchainKHR) return VK_ERROR_INITIALIZATION_FAILED;

    // Vulkan retires oldSwapchain even if replacement creation fails.
    // WaitForPresentKHR requires a non-retired swapchain (VUID 04997).
    if (pCreateInfo->oldSwapchain != VK_NULL_HANDLE) {
        auto old = find_sc_state(pCreateInfo->oldSwapchain);
        if (old && old->device == device) {
            old->stop_measurement();
            old->retired = true;
        }
    }
    VkResult res = disp->CreateSwapchainKHR(device, pCreateInfo, pAllocator, pSwapchain);
    if (res != VK_SUCCESS) return res;

    const auto [width, height] = pCreateInfo->imageExtent;
    auto st = std::make_shared<SwapchainState>(device, *pSwapchain, disp);
    st->width = width;
    st->height = height;
    st->pace_allowed = width >= FlmConst::MIN_SC_WIDTH && height >= FlmConst::MIN_SC_HEIGHT;
    st->present_mode.store(pCreateInfo->presentMode, std::memory_order_relaxed);

    if (!st->pace_allowed) {
        FLM_LOG(LogLevel::DEBUG, "Small swapchain %ux%u — pacing skipped", width, height);
    } else if (disp->GetPastPresentationTiming || disp->has_present_wait) {
        if (disp->GetPastPresentationTiming) st->display_timing = std::make_unique<DisplayTiming>();
        st->measure_thread = std::jthread(measurement_thread_fn, st.get());
    }

    std::shared_ptr<SwapchainState> stale;
    {
        std::unique_lock lk(g_sc_lock);
        auto it = g_sc_map.find(*pSwapchain);
        if (it != g_sc_map.end()) stale = std::move(it->second);
        g_sc_map[*pSwapchain] = std::move(st);
    }
    g_sc_gen.fetch_add(1, std::memory_order_release);   // [FIX-50] invalidate caches
    stop_and_join(stale);
    return res;
}

VK_LAYER_EXPORT void VKAPI_CALL FLM_vkDestroySwapchainKHR(
    VkDevice device, VkSwapchainKHR swapchain, const VkAllocationCallbacks* pAllocator)
{
    DeviceDispatch* disp = find_device_dispatch(device);

    if (swapchain != VK_NULL_HANDLE) {
        std::shared_ptr<SwapchainState> st;
        {
            std::unique_lock lk(g_sc_lock);
            auto it = g_sc_map.find(swapchain);
            if (it != g_sc_map.end()) { st = std::move(it->second); g_sc_map.erase(it); }
        }
        g_sc_gen.fetch_add(1, std::memory_order_release);   // [FIX-50] invalidate caches
        stop_and_join(st);
    }
    if (disp && disp->DestroySwapchainKHR)
        disp->DestroySwapchainKHR(device, swapchain, pAllocator);
}

// ============================================================================
// GATE — runs in the present thread. It can only DELAY a present, never
// accelerate one: a target in the past means no wait at all.
// ============================================================================

// LIMITER: absolute timeline, soft slew on small debt, rebase on stalls.
// limiter_next_ns is the deadline of THIS present (0 = not started).
static void gate_limiter(SwapchainState* st, int fps, int64_t t) {
    const int64_t iv = 1'000'000'000LL / fps;
    // [V31-3] First present: it IS the anchor (v3.0 stored t+iv here and the
    // next call added another iv → the second frame waited two intervals).
    if (st->limiter_next_ns == 0 || st->limiter_fps != fps) {
        st->limiter_fps = fps; st->limiter_next_ns = t; return;
    }
    st->limiter_next_ns += iv;
    const int64_t drift = st->limiter_next_ns - t;
    const int64_t tol   = std::clamp<int64_t>(iv / 4, 1'000'000LL, 4'000'000LL);
    // [V31-3] Stall / rate change: re-anchor to NOW. v3.0 re-anchored to
    // now+iv, adding a full interval of wait to a frame that was already late.
    if (drift < -2 * iv || drift > 4 * iv) { st->limiter_next_ns = t; return; }
    if (drift < -tol) st->limiter_next_ns = t; // avoid catch-up bursts after a late frame

    const int64_t left     = st->limiter_next_ns - t;
    const int64_t max_wait = std::max<int64_t>(FlmConst::MAX_PACE_WAIT_NS, iv + iv / 2);
    if (left > 0 && left < max_wait) {
        const auto begin = now_ns();
        precise_wait_absolute(st->limiter_next_ns);
        st->gate_wait_ns = std::max<int64_t>(0, now_ns() - begin);
    }
}

// FLOOR PACER: a present may not leave sooner than `floor` after the previous
// one. floor = slot * ratio, slot = T/m from the measurement thread.
static void gate_floor(SwapchainState* st, const PacingConfig& config, int64_t t) {
    const bool latency = config.mode == PaceMode::LATENCY;
    auto reset = [st] { st->last_present_ns = 0; st->held_run = 0; st->hold_streak = 0; };

    if (st->degraded.load(std::memory_order_relaxed) ||
        st->hitch_left.load(std::memory_order_relaxed) > 0) { reset(); return; }
    // No fresh measurement (id=0 presents, alt-tab, OUT_OF_DATE loop): the
    // slot is stale and would brake the game to an old cadence.
    const int64_t lf = st->last_flip_ns.load(std::memory_order_relaxed);
    if (lf == 0 || t - lf > FlmConst::MEAS_FRESH_NS) { reset(); return; }

    // [V3-14] Don't shape the cadence before the first unpaced m estimate:
    // pacing with the wrong m poisons the very samples detection needs.
    if (!st->detect_ready.load(std::memory_order_relaxed)) return;
    const int64_t slot = st->slot_interval_ns.load(std::memory_order_relaxed);
    if (slot <= 0) return;
    const int  m       = st->eff_mfg.load(std::memory_order_relaxed);
    // Unknown generation status must not cause an aggressive floor. Explicit
    // user overrides and PRESENT mode retain their intentional pacing behavior.
    const bool uncertain = st->mfg_confidence.load(std::memory_order_relaxed) == 0 &&
        config.floor_ratio == 0 && config.mode != PaceMode::PRESENT;
    // [V31-1] Re-anchor window: the measurement thread is rebuilding T from
    // these presents. m=1: unpaced (any floor would be measured back as T).
    // m>1: a gently relaxed floor — generated frames stay spaced, real frames
    // are no longer braked, and the cycle sum yields the new T regardless.
    const bool reanchoring = st->pass_left > 0;
    if (reanchoring) {
        st->pass_left--;
        if (m == 1) { reset(); return; }
    }
    const bool probing = reanchoring || st->probe_active.load(std::memory_order_relaxed);

    // [V3-5] A delta learned for another multiplier is meaningless here.
    if (m != st->ratio_m) { st->ratio_m = m; st->ratio_auto = 0; st->held_run = 0; }

    const int user = config.floor_ratio;
    const int base = user > 0 ? user : (latency ? FlmTune::RATIO_LATENCY : FlmTune::RATIO_AUTO);
    const int amax = latency ? FlmTune::AUTO_MAX_LAT : FlmTune::AUTO_MAX;

    // Relax faster than linearly with m: interpolated frames at m=3/4 share
    // one optical-flow pass and their cost variance stacks (field data: 4x
    // hitch rate 5.5 % → 0.01 % after this change).
    const int fixed = base - ((m > 1) ? FlmTune::MFG_STEP * (m - 1) * m / 2 : 0);
    // [V3-6] No frame generation → only runt frames are the target.
    const int ceil  = (m == 1) ? std::max(FlmTune::RATIO_CAP_M1, user) : 1000;
    // [V31-2] Anti-windup: ratio_auto may only span the range in which it
    // still moves the clamped ratio; anything beyond is invisible credit the
    // brake path would first have to burn off.
    const int a_lo = std::max(FlmTune::AUTO_MIN, 500 - fixed);
    const int a_hi = std::max(a_lo, std::min(amax, ceil - fixed));
    st->ratio_auto = std::clamp(st->ratio_auto, a_lo, a_hi);

    int ratio = fixed + (probing ? 0 : st->ratio_auto);
    ratio = std::clamp(ratio, 500, ceil);
    if (probing) {   // short, gentle relaxation rather than a half-floor burst
        ratio = std::max(450, ratio - 100);
        st->held_run = 0;
    }
    if (uncertain) ratio = std::min(ratio, 330); // runt-only, never a soft limiter
    int64_t floor = std::max<int64_t>((slot * ratio) / 1000, FlmConst::MIN_FLOOR_NS);

    // RATCHET GUARD (hard invariant): floor + overshoot must stay below the
    // slot, otherwise floor → measured interval → slot → floor ratchets the
    // frame rate down one overshoot per cycle (Alan Wake 2: stuck at 45 FPS).
    {
        const int64_t delta = spin_estimator.margin +
                              FlmConst::RATCHET_MARGIN_NS;
        const int64_t cap = std::max<int64_t>(slot - delta, slot / 2);
        if (floor > cap) {
            floor = cap;
            if (!probing && st->ratio_auto > 0) st->ratio_auto -= 1;
        }
    }
    st->gate_enabled = true;
    if (g_config.telemetry_enabled())
        st->eff_ratio.store((int)((floor * 1000) / slot), std::memory_order_relaxed);

    if (st->last_present_ns == 0) { st->last_present_ns = t; return; }
    const int64_t since = t - st->last_present_ns;
    const bool    hold  = since < floor;

    // [V31-1] SUSTAINED HOLD → RE-ANCHOR. The slot comes from measured flips
    // and a held frame's flip is the floor itself, so once the game speeds up
    // the floor keeps reproducing the old cadence (loading screen → gameplay:
    // every frame held for most of the old frame time).
    //  m=1: a DEEP hold (arrived before half the floor) has no legitimate
    //       cause but a lone runt; 3 in a row = real frames queueing behind
    //       the floor.
    //  m>1: generated frames are deep holds by design, and the relaxed ratio
    //       (<1) follows moderate rises by itself within a few cycles (a
    //       re-anchor there only drains the queue in a burst — simulated).
    //       Only holds the MAX_PACE_WAIT_NS cap had to clip count: the slot
    //       is then stale by more than 20 ms. More than two cycles of them.
    // Release, and let the measurement re-learn T from unshaped presents.
    const bool stale_hold = (m == 1) ? since < floor / 2
                                     : floor - since > FlmConst::MAX_PACE_WAIT_NS;
    if (hold && !probing && stale_hold) {
        if (++st->hold_streak > 2 * m) {
            reset();
            st->pass_left = FlmConst::REAL_WINDOW + 2 * m;
            st->reanchor_req.store(true, std::memory_order_release);
            st->eff_ratio.store(0, std::memory_order_relaxed);
            FLM_LOG(LogLevel::DEBUG, "Floor re-anchor: cadence faster than slot %.2f ms (m=%d)",
                    (double)slot / 1e6, m);
            return;
        }
    } else {
        st->hold_streak = 0;
    }

    // CLOSED LOOP. Per cycle m-1 generated frames are legitimately held; the
    // m-th consecutive hold is the real frame being braked → loosen fast.
    // A pass with plenty of headroom means intervals are still uneven →
    // tighten slowly; a pass that barely clears the floor → loosen.
    if (!probing && !uncertain) {
        if (hold) {
            if (++st->held_run >= m) {
                st->ratio_auto -= 4 * std::max(1, m - 1);
                st->held_run = 0;
            }
        } else {
            st->held_run = 0;
            const int64_t head = since - floor;
            // One pass per cycle at m>1 (vs one per frame at m=1): scale the
            // tightening step so convergence time doesn't grow with m.
            if      (head > slot / 12) st->ratio_auto += std::max(1, m / 2);
            else if (head < slot / 50) st->ratio_auto -= 2;
        }
        st->ratio_auto = std::clamp(st->ratio_auto, a_lo, a_hi);   // [V31-2]
    }

    // Anchor to the actual post-wait time, not to the target: target
    // anchoring doubles per-interval variance (difference of two noise
    // samples) and a relative pacer has no grid to drift from.
    if (hold) {
        // [V31-1] One hold never exceeds MAX_PACE_WAIT_NS, whatever the slot.
        const int64_t target = std::min(st->last_present_ns + floor,
                                        t + FlmConst::MAX_PACE_WAIT_NS);
        if (target > t) {
            const auto begin = now_ns();
            precise_wait_absolute(target);
            t = now_ns();
            st->gate_wait_ns = std::max<int64_t>(0, t - begin);
        }
    }
    st->last_present_ns = t;
}

static void apply_gate(SwapchainState* st, const PacingConfig& config, bool has_wait) {
    st->gate_wait_ns = 0;
    st->gate_enabled = false;
    if (g_config.telemetry_enabled())
        st->eff_ratio.store(0, std::memory_order_relaxed);
    if (config.mode != PaceMode::OFF && config.fps > 0) {
        st->last_present_ns = 0;
        st->gate_enabled = true;
        gate_limiter(st, config.fps, now_ns());
        return;
    }
    st->limiter_next_ns = 0;
    if (!has_wait || !config.floor_enabled() ||
        (st->is_fifo() && config.mode != PaceMode::PRESENT &&
         !st->fifo_vrr.load(std::memory_order_relaxed))) {
        st->last_present_ns = 0;
        return;
    }
    gate_floor(st, config, now_ns());
}

// [V3-11] Present-thread queue lookup cache (same generation scheme as the
// swapchain cache). Engines present from one queue on one thread.

static bool find_queue(VkQueue queue, QueueData& out) {
    thread_local VkQueue   c_q   = VK_NULL_HANDLE;
    thread_local uint64_t  c_gen = ~0ULL;
    thread_local QueueData c_qd{};
    const uint64_t gen = g_queue_gen.load(std::memory_order_acquire);
    if (queue == c_q && gen == c_gen && c_qd.disp) { out = c_qd; return true; }

    QueueData qd{};
    {
        std::shared_lock qlk(g_queue_lock);
        auto qit = g_queue_map.find(queue);
        if (qit != g_queue_map.end()) qd = qit->second;
    }
    if (!qd.disp) {   // queue obtained through a path we didn't see: resolve by dispatch key
        {
            std::shared_lock lk(g_dev_lock);
            void* key = dispatch_key((void*)queue);
            for (auto& [d, dd] : g_dev_map) {
                if (dispatch_key((void*)d) != key) continue;
                if (qd.disp) { qd = {}; break; } // ambiguous dispatch key
                qd.disp = &dd; qd.device = d;
            }
        }
        if (qd.disp) {
            std::unique_lock qlk(g_queue_lock);
            g_queue_map[queue] = qd;
        }
    }
    if (!qd.disp) return false;
    c_q = queue; c_gen = gen; c_qd = qd;
    out = qd;
    return true;
}

static void invalidate_measurement(SwapchainState* st) {
    st->measurement_epoch.fetch_add(1, std::memory_order_release);
    st->previous_arrival_ns = 0;
    st->previous_wait_ns = 0;
    st->reanchor_req.store(true, std::memory_order_release);
    st->last_flip_ns.store(0, std::memory_order_relaxed);
    st->detect_ready.store(false, std::memory_order_relaxed);
    st->mfg_confidence.store(0, std::memory_order_relaxed);
    st->fifo_vrr.store(false, std::memory_order_relaxed);
    if (st->uses_display_timing()) {
        st->display_timing->recent_ids = 0;
        st->display_timing->no_records_since_ns = 0;
        st->display_timing->missed_queries = 0;
        st->display_timing->next_query_ns = 0;
        st->display_timing->empty_streak = 0;
    }
}

static bool collect_display_timing(SwapchainState* st, bool can_fallback) {
    DisplayTiming& timing = *st->display_timing;
    const auto query_time = now_ns();
    if (st->is_fifo() && st->disp->GetRefreshCycleDuration && query_time >= timing.next_refresh_query_ns) {
        timing.next_refresh_query_ns = query_time + FlmConst::PROBE_PERIOD_NS;
        VkRefreshCycleDurationGOOGLE refresh{};
        if (st->disp->GetRefreshCycleDuration(st->device, st->swapchain, &refresh) == VK_SUCCESS &&
            refresh.refreshDuration > 0 && refresh.refreshDuration < 1'000'000'000) {
            const auto old = timing.refresh_duration;
            timing.refresh_duration = refresh.refreshDuration;
            if (old && (old > refresh.refreshDuration ? old - refresh.refreshDuration : refresh.refreshDuration - old) > old / 50) {
                invalidate_measurement(st);
                FLM_LOG(LogLevel::INFO, "Refresh period changed; re-evaluating FIFO cadence");
                return false;
            }
        }
    }
    if (query_time < timing.next_query_ns) return false;
    VkPastPresentationTimingGOOGLE results[DisplayTiming::batch_size];
    uint32_t count = DisplayTiming::batch_size;
    const VkResult result = st->disp->GetPastPresentationTiming(st->device, st->swapchain,
                                                                &count, results);
    DisplayTiming::Batch batch;
    if (result == VK_SUCCESS || result == VK_INCOMPLETE) {
        for (uint32_t i = 0; i < std::min(count, DisplayTiming::batch_size); ++i) {
            const auto& record = results[i];
            // Distance is modulo 2^32. The sequence skips the reserved zero.
            const uint32_t distance = timing.next_id - record.presentID -
                (record.presentID > timing.next_id ? 1u : 0u);
            if (record.presentID == 0 || distance == 0 || distance > timing.recent_ids ||
                record.actualPresentTime == 0 || record.actualPresentTime > INT64_MAX) continue;
            const auto& sub = timing.history[record.presentID % DisplayTiming::history_limit];
            if (sub.id != record.presentID || sub.epoch != st->measurement_epoch.load(std::memory_order_relaxed)) continue;
            batch.submissions[batch.count] = sub;
            batch.timestamps[batch.count++] = (int64_t)record.actualPresentTime;
        }
    }
    // Require both elapsed time and repeated empty queries. A single empty
    // query after alt-tab or a paused game should not switch backends.
    if (batch.count > 0) {
        if (timing.empty_streak >= 8) {
            // Keep real timestamps (a gap may be present in them), but stale
            // periods must not immediately re-enable an old floor estimate.
            st->reanchor_req.store(true, std::memory_order_release);
            st->detect_ready.store(false, std::memory_order_relaxed);
            FLM_LOG(LogLevel::INFO, "Display timestamps available again");
        }
        timing.no_records_since_ns = 0;
        timing.missed_queries = 0;
        timing.empty_streak = 0;
        timing.next_query_ns = 0;
    } else if (can_fallback) {
        const int64_t t = now_ns();
        if (timing.missed_queries == 0) timing.no_records_since_ns = t;
        if (timing.missed_queries < FlmConst::WARMUP_FRAMES) ++timing.missed_queries;
        if (timing.missed_queries == FlmConst::WARMUP_FRAMES &&
            t - timing.no_records_since_ns >= DisplayTiming::fallback_ns) {
            invalidate_measurement(st);
            timing.use_present_wait.store(true, std::memory_order_release);
            FLM_LOG(LogLevel::INFO, "No display timestamps; switching swapchain to VK_KHR_present_wait");
            return true;
        }
    } else {
        if (timing.empty_streak < 32) ++timing.empty_streak;
        if (timing.empty_streak >= 8) {
            const auto backoff = std::min<int64_t>(1'000'000'000LL,
                20'000'000LL << std::min(timing.empty_streak - 8, 6u));
            timing.next_query_ns = query_time + backoff;
            if (timing.empty_streak == 8)
                FLM_LOG(LogLevel::WARN, "No display timestamps and no fallback; backing off timing queries (floor suspended while stale)");
        }
    }
    batch.epoch = st->measurement_epoch.load(std::memory_order_relaxed);
    if (!batch.count) return false;
    if (timing.push(batch)) return true;
    st->dropped.fetch_add(batch.count, std::memory_order_relaxed);
    if (!st->degraded.exchange(true, std::memory_order_relaxed))
        FLM_LOG(LogLevel::WARN, "Display timing queue full; records dropped, floor suspended");
    return false;
}

extern "C++" {
template<bool SingleSwapchain = false>
static VkResult present_swapchains(VkQueue queue, const VkPresentInfoKHR* pPresentInfo,
                                   const QueueData& qdata, std::shared_ptr<SwapchainState>* states)
{
    const uint32_t sc_count = SingleSwapchain ? 1 : pPresentInfo->swapchainCount;
    const bool has_wait = qdata.disp->has_present_wait;
    const bool has_timing = qdata.disp->GetPastPresentationTiming != nullptr;
    const auto config = pacing_config();
    const bool can_measure = has_wait || has_timing;
    const bool capture = can_measure && (config.floor_enabled() || g_config.telemetry_enabled());

    const VkPresentIdKHR* app_ids = nullptr;
    const VkSwapchainPresentModeInfoEXT* present_modes = nullptr;
    for (auto* p = can_measure ? (const VkBaseInStructure*)pPresentInfo->pNext : nullptr;
         p; p = p->pNext) {
        if (p->sType == VK_STRUCTURE_TYPE_PRESENT_ID_KHR)
            app_ids = (const VkPresentIdKHR*)p;
        if (p->sType == VK_STRUCTURE_TYPE_SWAPCHAIN_PRESENT_MODE_INFO_EXT)
            present_modes = (const VkSwapchainPresentModeInfoEXT*)p;
    }

    bool attach_ids = false;
    bool attach_times = false;
    bool needs_ids = false;
    bool needs_times = false;
    uint32_t primary = sc_count;
    uint64_t area = 0;
    for (uint32_t i = 0; i < sc_count; ++i) {
        auto st = find_sc_state(pPresentInfo->pSwapchains[i]);
        if (!st || !st->pace_allowed || st->device != qdata.device) continue;
        const uint64_t size = uint64_t(st->width) * st->height;
        if (size > area) { area = size; primary = i; }
        if (capture && !st->retired) {
            if (st->uses_display_timing()) needs_times = true;
            else if (!app_ids && !qdata.disp->app_owns_present_ids) needs_ids = true;
        }
        states[i] = std::move(st);
    }

    uint64_t ids_stack[FlmConst::STACK_PRESENT_IDS];
    VkPresentTimeGOOGLE times_stack[FlmConst::STACK_PRESENT_IDS];
    std::vector<uint64_t> ids_heap;
    std::vector<VkPresentTimeGOOGLE> times_heap;
    uint64_t* ids = nullptr;
    VkPresentTimeGOOGLE* times = nullptr;
    if (needs_times) {
        if (sc_count > FlmConst::STACK_PRESENT_IDS) {
            times_heap.resize(sc_count);
            times = times_heap.data();
        } else {
            std::fill_n(times_stack, sc_count, VkPresentTimeGOOGLE{});
            times = times_stack;
        }
    }
    if (needs_ids) {
        if (sc_count > FlmConst::STACK_PRESENT_IDS) {
            ids_heap.resize(sc_count);
            ids = ids_heap.data();
        } else {
            std::fill_n(ids_stack, sc_count, 0ULL);
            ids = ids_stack;
        }
    }

    const int64_t arrival = capture ? now_ns() : 0;
    for (uint32_t i = 0; i < sc_count; ++i) {
        const auto& st = states[i];
        if (!st) continue;

        const bool measure = capture && !st->retired;
        const bool mode_changed = present_modes && present_modes->pPresentModes &&
            i < present_modes->swapchainCount &&
            present_modes->pPresentModes[i] != st->present_mode.load(std::memory_order_relaxed);
        if (mode_changed || st->measuring.load(std::memory_order_relaxed) != measure) {
            invalidate_measurement(st.get());
            st->last_present_ns = 0;
            st->measuring.store(measure, std::memory_order_release);
        }

        st->gate_wait_ns = 0;
        st->gate_enabled = false;
        if (i == primary) {
            const int fc = st->frame_count.load(std::memory_order_relaxed);
            if (config.fps > 0 || fc >= FlmConst::WARMUP_FRAMES)
                apply_gate(st.get(), config, can_measure && !st->retired && !mode_changed);
        }
        if (measure) {
            st->pending = {};
            st->pending.epoch = st->measurement_epoch.load(std::memory_order_relaxed);
            st->pending.arrival_ns = arrival;
            st->pending.input_interval_ns = st->previous_arrival_ns ? arrival - st->previous_arrival_ns : 0;
            st->pending.wait_ns = st->gate_wait_ns;
            st->pending.previous_wait_ns = st->previous_wait_ns;
            st->pending.pacing = st->gate_enabled;
        }

        if (measure && st->uses_display_timing()) {
            auto& timing = *st->display_timing;
            times[i].presentID = timing.next_id++;
            if (timing.next_id == 0) timing.next_id = 1;
            if (timing.recent_ids < DisplayTiming::history_limit) ++timing.recent_ids;
            attach_times = true;
        } else if (measure && ids) {
            ids[i] = st->next_present_id++;
            attach_ids = true;
        }
    }

    // One gate delays the complete vkQueuePresentKHR call, including any
    // secondary swapchains submitted alongside the primary.
    if (capture && primary < sc_count) {
        const auto& main = states[primary];
        for (uint32_t i = 0; i < sc_count; ++i) {
            if (i == primary || !states[i] || states[i]->retired) continue;
            states[i]->pending.wait_ns = main->gate_wait_ns;
            states[i]->pending.pacing = main->gate_enabled;
        }
    }
    VkPresentIdKHR present_id_info{VK_STRUCTURE_TYPE_PRESENT_ID_KHR, pPresentInfo->pNext,
                                  sc_count, ids};
    VkPresentTimesInfoGOOGLE present_times_info{VK_STRUCTURE_TYPE_PRESENT_TIMES_INFO_GOOGLE,
        attach_ids ? (const void*)&present_id_info : pPresentInfo->pNext, sc_count, times};
    VkPresentInfoKHR modified;
    const VkPresentInfoKHR* downstream = pPresentInfo;
    if (attach_ids || attach_times) {
        modified = *pPresentInfo;
        modified.pNext = attach_times ? (const void*)&present_times_info : &present_id_info;
        downstream = &modified;
    }
    VkResult result = qdata.disp->QueuePresentKHR(queue, downstream);
    const bool per_results_valid = result == VK_SUCCESS || result == VK_SUBOPTIMAL_KHR ||
        result == VK_ERROR_OUT_OF_DATE_KHR || result == VK_ERROR_SURFACE_LOST_KHR;
    for (uint32_t i = 0; i < sc_count; ++i) {
        const auto& st = states[i];
        if (!st) continue;
        const VkResult per = (pPresentInfo->pResults && per_results_valid)
            ? pPresentInfo->pResults[i] : result;
        if (per == VK_SUCCESS || per == VK_SUBOPTIMAL_KHR) {
            if (present_modes && present_modes->pPresentModes && i < present_modes->swapchainCount)
                st->present_mode.store(present_modes->pPresentModes[i], std::memory_order_relaxed);
            if (capture && !st->retired) {
                st->pending.sequence = st->present_seq.fetch_add(1, std::memory_order_relaxed) + 1ULL;
                st->previous_arrival_ns = st->pending.arrival_ns;
                st->previous_wait_ns = st->pending.wait_ns;
            }
            if (i == primary) {
                const int fc = st->frame_count.load(std::memory_order_relaxed);
                if (fc < FlmConst::WARMUP_FRAMES) st->frame_count.store(fc + 1, std::memory_order_relaxed);
            }
            if (!capture || st->retired) continue;
            const uint64_t app_id = app_ids && app_ids->pPresentIds && i < app_ids->swapchainCount
                ? app_ids->pPresentIds[i] : 0;
            if (st->uses_display_timing()) {
                st->pending.id = times[i].presentID;
                st->display_timing->history[st->pending.id % DisplayTiming::history_limit] = st->pending;
                const bool can_fallback = has_wait && (app_id != 0 || !qdata.disp->app_owns_present_ids);
                if (collect_display_timing(st.get(), can_fallback)) {
                    st->submit_seq.fetch_add(1, std::memory_order_release);
                    st->submit_seq.notify_one();
                }
                continue;
            }
            const uint64_t id = ids ? ids[i] : app_id;
            const uint64_t last = st->submitted_present_id.load(std::memory_order_relaxed);
            if (id <= last) {
                st->dropped.fetch_add(1, std::memory_order_relaxed);
                if (!st->degraded.exchange(true, std::memory_order_relaxed))
                    FLM_LOG(LogLevel::WARN, "No new valid present ID; floor suspended");
                continue;
            }
            st->previous_present_id.store(last, std::memory_order_relaxed);
            st->submitted_present_id.store(id, std::memory_order_release);
            st->pending.id = id;
            if (!st->wait_queue.push(st->pending)) {
                st->dropped.fetch_add(1, std::memory_order_relaxed);
                if (!st->degraded.exchange(true, std::memory_order_relaxed))
                    FLM_LOG(LogLevel::WARN, "Present wait queue full; submissions dropped, floor suspended");
            }
        } else {
            invalidate_measurement(st.get());
            st->limiter_next_ns = 0;
            st->last_present_ns = 0;
        }
        if (capture && !st->retired && !st->uses_display_timing()) {
            st->submit_seq.fetch_add(1, std::memory_order_release);
            st->submit_seq.notify_one();
        }
    }
    return result;
}
} // extern "C++"

VK_LAYER_EXPORT VkResult VKAPI_CALL FLM_vkQueuePresentKHR(
    VkQueue queue, const VkPresentInfoKHR* pPresentInfo)
{
    maybe_reload();   // also covers the no-measurement-thread (limiter) case
#ifdef FLM_PGO_INSTRUMENTED
    flm_gcov_periodic_dump();
#endif

    QueueData qdata{};
    if (!find_queue(queue, qdata)) {
        // A present carries a swapchain owned by the queue's logical device.
        // Recover dispatch from that verified ownership rather than guessing.
        for (uint32_t i = 0; i < pPresentInfo->swapchainCount; ++i) {
            auto st = find_sc_state(pPresentInfo->pSwapchains[i]);
            if (!st) continue;
            if (dispatch_key((void*)st->device) != dispatch_key((void*)queue) ||
                (qdata.disp && qdata.device != st->device)) {
                qdata = {}; break;
            }
            qdata.device = st->device; qdata.disp = st->disp;
        }
        if (!qdata.disp || !qdata.disp->QueuePresentKHR) {
            FLM_LOG(LogLevel::ERR, "Unable to resolve queue dispatch safely");
            return VK_ERROR_DEVICE_LOST; // no safe downstream dispatch exists
        }
    }

    // Keep one owning reference per swapchain through the downstream call.
    // The single-swapchain path needs only one slot, with no allocation.
    const uint32_t sc_count = pPresentInfo->swapchainCount;
    if (sc_count == 1) {
        std::shared_ptr<SwapchainState> state;
        return present_swapchains<true>(queue, pPresentInfo, qdata, &state);
    }
    if (sc_count <= FlmConst::STACK_PRESENT_IDS) {
        std::shared_ptr<SwapchainState> states[FlmConst::STACK_PRESENT_IDS];
        return present_swapchains(queue, pPresentInfo, qdata, states);
    }
    std::vector<std::shared_ptr<SwapchainState>> states(sc_count);
    return present_swapchains(queue, pPresentInfo, qdata, states.data());
}

// ============================================================================
// PROC ADDR
// ============================================================================
#define INTERCEPT(fn) if (strcmp(pName, "vk" #fn) == 0) return (PFN_vkVoidFunction)FLM_vk##fn

// [FIX-72] One list, two consumers. The device-level entries were spelled out
// in both GetDeviceProcAddr and GetInstanceProcAddr; adding a hook meant
// editing both, and forgetting the second is a silent failure (the layer is
// simply bypassed for engines that resolve through that entry point).
#define FLM_DEVICE_INTERCEPTS()      \
    INTERCEPT(GetDeviceProcAddr);    \
    INTERCEPT(DestroyDevice);        \
    INTERCEPT(QueuePresentKHR);      \
    INTERCEPT(CreateSwapchainKHR);   \
    INTERCEPT(DestroySwapchainKHR);  \
    INTERCEPT(GetDeviceQueue);       \
    INTERCEPT(GetDeviceQueue2)

VK_LAYER_EXPORT PFN_vkVoidFunction VKAPI_CALL FLM_vkGetDeviceProcAddr(VkDevice device, const char* pName)
{
    FLM_DEVICE_INTERCEPTS();

    std::shared_lock lk(g_dev_lock);
    auto it = g_dev_map.find(device);
    if (it == g_dev_map.end() || !it->second.GetDeviceProcAddr) return nullptr;
    return it->second.GetDeviceProcAddr(device, pName);
}

VK_LAYER_EXPORT PFN_vkVoidFunction VKAPI_CALL FLM_vkGetInstanceProcAddr(VkInstance instance, const char* pName)
{
    INTERCEPT(GetInstanceProcAddr);
    INTERCEPT(CreateInstance);
    INTERCEPT(DestroyInstance);
    INTERCEPT(CreateDevice);
    // [FIX-11] Device-level functions requested via GIPA must also go through
    // the layer. [FIX-72] Same list as GetDeviceProcAddr, defined once.
    FLM_DEVICE_INTERCEPTS();

    if (instance == VK_NULL_HANDLE) return nullptr;
    std::shared_lock lk(g_inst_lock);
    auto it = g_inst_map.find(instance);
    if (it == g_inst_map.end() || !it->second.GetInstanceProcAddr) return nullptr;
    return it->second.GetInstanceProcAddr(instance, pName);
}

#undef FLM_DEVICE_INTERCEPTS
#undef INTERCEPT

// ============================================================================
// [item 14] LOADER INTERFACE v2 NEGOTIATION
// ============================================================================
VK_LAYER_EXPORT VkResult VKAPI_CALL vkNegotiateLoaderLayerInterfaceVersion(
    VkNegotiateLayerInterface* pVersionStruct)
{
    if (!pVersionStruct ||
        pVersionStruct->sType != LAYER_NEGOTIATE_INTERFACE_STRUCT)
        return VK_ERROR_INITIALIZATION_FAILED;

    if (pVersionStruct->loaderLayerInterfaceVersion > CURRENT_LOADER_LAYER_INTERFACE_VERSION)
        pVersionStruct->loaderLayerInterfaceVersion = CURRENT_LOADER_LAYER_INTERFACE_VERSION;

    pVersionStruct->pfnGetInstanceProcAddr       = FLM_vkGetInstanceProcAddr;
    pVersionStruct->pfnGetDeviceProcAddr         = FLM_vkGetDeviceProcAddr;
    pVersionStruct->pfnGetPhysicalDeviceProcAddr = nullptr;
    return VK_SUCCESS;
}

} // extern "C"

// ============================================================================
// CONFIGURATION (environment variables and KEY=VALUE file)
// ----------------------------------------------------------------------------
//  ENABLE_LAYER_cpu_flip_meter=1   load the implicit layer
//  FLM_MODE=auto|latency|present|cap|off   (default auto; hot-reloadable)
//     auto    : FPS cap if FLM_TARGET_FPS>0, else floor pacer where it helps
//               (timing backend + MAILBOX/IMMEDIATE, or FIFO with a VRR cadence)
//     latency : like auto, looser floor + shorter hitch recovery
//     present : like auto, but also paces FIFO swapchains classified fixed-rate
//     cap     : limiter only (needs FLM_TARGET_FPS)   [alias: limiter]
//     off     : do nothing (A/B baseline)
//     (FLM_PROFILE=vrr|mfg|latency|cap|off still accepted)
//  FLM_TARGET_FPS=<n>     >0 = FPS cap (limiter). 0 = natural cadence.
//  FLM_FLOOR_RATIO=<n>    optional 500-1000: override the base floor ratio
//                         (auto 850, latency 780). Autotune still runs on top.
//  FLM_MFG_MULTIPLIER=0   0 = auto-detect, 1-4 = force        (load-time)
//  FLM_RT_PRIORITY=0      measurement thread SCHED_FIFO prio  (load-time)
//  FLM_MEASURE_CPU=0-3    measurement thread affinity, lists ok (load-time)
//  FLM_LOG_LEVEL=DEBUG|INFO|WARN|ERROR   (default WARN; hot-reloadable)
//  FLM_LOG_FILE=/path     (load-time; default stderr)
//  FLM_STATS=1            5 s summary at INFO: avg/p99/max, fake/hitch,
//                         mfg, effective ratio, FIFO verdict (load-time)
//  FLM_CSV=/path          per-flip dump (load-time): flip_ns,interval_ns,
//                         is_fake,is_hitch,slot,mfg,slot_mean_ns,pacing
//  FLM_CONFIG=/path       override the default $XDG_CONFIG_HOME/drstool/flm.conf
//                         (default XDG_CONFIG_HOME: $HOME/.config). File changes
//                         reload hot keys on the next poll while presenting.
// ============================================================================
