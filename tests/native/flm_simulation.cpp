// Deterministic cadence regression; Linux/GNU ld --wrap, no Vulkan driver.
#include "../../src/flip_meter.cpp"
#include <cassert>
#include <numeric>

using ns = int64_t;
constexpr ns ms = 1'000'000;
thread_local ns virtual_time = 0;
extern "C" int __real_clock_gettime(clockid_t, timespec*);
extern "C" int __wrap_clock_gettime(clockid_t id, timespec* t) {
    if (!virtual_time || id != CLOCK_MONOTONIC) return __real_clock_gettime(id, t);
    t->tv_sec = virtual_time / 1'000'000'000;
    t->tv_nsec = virtual_time % 1'000'000'000;
    virtual_time += 100;
    return 0;
}
extern "C" int __wrap_clock_nanosleep(clockid_t id, int flags, const timespec* t, timespec*) {
    assert(virtual_time && id == CLOCK_MONOTONIC && flags == TIMER_ABSTIME);
    virtual_time = std::max<ns>(virtual_time, t->tv_sec * 1'000'000'000LL + t->tv_nsec);
    return 0;
}

struct Result { int multiplier, fake, held, verified, recovery; double sigma, p99, wait; };

static Result run(const std::vector<ns>& intervals, PaceMode mode, int forced = 0,
                  bool transition = false) {
    DynCfg cfg; cfg.mode = int(mode); publish_config(cfg);
    g_config.mfg_mult_env = forced;
    char path[] = "/tmp/flm-cadence-XXXXXX";
    int fd = mkstemp(path); assert(fd >= 0); close(fd);
    g_config.csv_path = path;
    SwapchainState state(nullptr, nullptr, nullptr);
    csv_open_lazy(&state);
    state.present_mode = VK_PRESENT_MODE_MAILBOX_KHR;
    spin_estimator = SpinEstimator{};
    ns ready = 5'000'000'000, last = ready, previous_arrival = 0, previous_wait = 0;
    virtual_time = ready;
    double wait = 0;
    int held = 0, recovery = -1;
    std::vector<double> samples;
    for (int i = 0; i < 2400; ++i) {
        const ns input = transition && i >= 1200 ? 8 * ms : intervals[i % intervals.size()];
        ready += input;
        virtual_time = std::max(ready, last);
        const ns arrival = virtual_time;
        if (i >= 30) apply_gate(&state, pacing_config(), true);
        const ns out = virtual_time;
        Submission sub{};
        sub.id = sub.sequence = i + 1;
        sub.arrival_ns = arrival;
        sub.input_interval_ns = previous_arrival ? arrival - previous_arrival : 0;
        sub.wait_ns = state.gate_wait_ns;
        sub.previous_wait_ns = previous_wait;
        sub.pacing = state.gate_enabled;
        previous_wait = sub.wait_ns; previous_arrival = arrival;
        state.last_flip_ns = out;
        process_interval(&state, out, out - last, out, sub, "simulation");
        if (transition && i >= 1200 && recovery < 0 && state.eff_mfg.load() == 1) recovery = i - 1200;
        if (i >= 240) {
            samples.push_back((out - last) / double(ms));
            wait += (out - ready) / double(ms);
            held += sub.wait_ns > 0;
        }
        last = out;
    }
    virtual_time = 0;
    state.csv_close();
    auto* file = fopen(path, "r"); assert(file);
    char line[2048]; assert(fgets(line, sizeof line, file));
    int fake = 0, verified = 0, index = 0;
    while (fgets(line, sizeof line, file)) {
        if (++index <= 240) continue;
        std::vector<std::string> fields;
        for (char* item = strtok(line, ",\n"); item; item = strtok(nullptr, ",\n")) fields.emplace_back(item);
        assert(fields.size() == 20);
        fake += fields[14] == "1";
        verified += fields[2] != "-1";
    }
    fclose(file); unlink(path);
    assert(index == 2400);
    std::sort(samples.begin(), samples.end());
    const double mean = std::accumulate(samples.begin(), samples.end(), 0.) / samples.size();
    double var = 0.; for (double v : samples) var += (v - mean) * (v - mean);
    g_config.csv_path.clear();
    return {state.eff_mfg.load(), fake, held, verified, recovery,
            std::sqrt(var / samples.size()), samples[percentile99_index(samples.size())], wait / samples.size()};
}

int main() {
    auto stable = run({8*ms}, PaceMode::AUTO);
    assert(stable.held == 0 && stable.verified == 0 && stable.multiplier == 1);
    for (int m = 2; m <= 4; ++m) {
        std::vector<ns> intervals(m, ms); intervals[0] = (7*m + 1)*ms;
        auto off = run(intervals, PaceMode::OFF);
        auto on = run(intervals, PaceMode::AUTO);
        assert(off.multiplier == m && on.multiplier == m);
        assert(off.fake == 2160 * (m-1)/m && on.fake == off.fake);
        assert(off.verified == 0 && on.verified == 0);
        assert(on.sigma < off.sigma / 3 && on.p99 < off.p99);
        printf("%dx: estimated OFF/AUTO=%d/%d sigma %.3f -> %.3fms p99 %.3f -> %.3fms, wait %.3fms\n",
               m, off.fake, on.fake, off.sigma, on.sigma, off.p99, on.p99, on.wait);
    }
    const auto ambiguous = run({12*ms, 4*ms}, PaceMode::AUTO);
    assert(ambiguous.multiplier == 1 && ambiguous.fake == 0 && ambiguous.held == 0);
    const auto mild = run({10*ms, 6*ms}, PaceMode::AUTO);
    assert(mild.multiplier == 1 && mild.fake == 0);
    const auto profile = run({10*ms, 6*ms}, PaceMode::AUTO, 2);
    assert(profile.multiplier == 2 && profile.verified == 0);
    const auto transition = run({29*ms, ms, ms, ms}, PaceMode::AUTO, 0, true);
    assert(transition.recovery >= 0 && transition.recovery < 128 && transition.multiplier == 1);
    printf("4x -> 1x: recovery in %d presents\n", transition.recovery);
}
