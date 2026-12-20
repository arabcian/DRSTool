#include "../../src/flip_meter.cpp"

#include <cassert>

namespace {

VkResult present_result = VK_SUCCESS;
uint64_t forwarded_id = 0;
uint32_t forwarded_timing_id = 0;
const VkPresentInfoKHR* forwarded_info = nullptr;
VkPastPresentationTimingGOOGLE returned_timing{};
int timing_queries = 0;
std::atomic<uint64_t> waited_id{0};

VkResult fake_present(VkQueue, const VkPresentInfoKHR* info) {
    forwarded_info = info;
    forwarded_id = 0;
    forwarded_timing_id = 0;
    for (auto* node = (const VkBaseInStructure*)info->pNext; node; node = node->pNext) {
        if (node->sType == VK_STRUCTURE_TYPE_PRESENT_ID_KHR)
            forwarded_id = ((const VkPresentIdKHR*)node)->pPresentIds[0];
        if (node->sType == VK_STRUCTURE_TYPE_PRESENT_TIMES_INFO_GOOGLE) {
            const auto* timing = (const VkPresentTimesInfoGOOGLE*)node;
            assert(timing->pTimes[0].desiredPresentTime == 0);
            forwarded_timing_id = timing->pTimes[0].presentID;
        }
    }
    return present_result;
}

VkResult fake_timing(VkDevice, VkSwapchainKHR, uint32_t* count,
                     VkPastPresentationTimingGOOGLE* timings) {
    ++timing_queries;
    assert(forwarded_timing_id != 0);
    assert(*count > 1);
    timings[0] = returned_timing;
    timings[1] = {forwarded_timing_id, 0, 0, 0, 0}; // MAILBOX replacement
    *count = 2;
    return VK_INCOMPLETE;
}

VkLayerDeviceCreateInfo* active_link = nullptr;
VkLayerDeviceLink* expected_link = nullptr;
bool reject_timing = false;
bool latest_create_requested_timing = false;
int create_attempts = 0;
const auto mock_device = reinterpret_cast<VkDevice>(0x400);

VkResult fake_enumerate(VkPhysicalDevice, const char*, uint32_t* count,
                        VkExtensionProperties* properties) {
    assert(*count == 1 || !properties);
    *count = 1;
    if (properties) strcpy(properties[0].extensionName, VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME);
    return VK_SUCCESS;
}

void fake_features(VkPhysicalDevice, VkPhysicalDeviceFeatures2* features) {
    auto* wait = (VkPhysicalDevicePresentWaitFeaturesKHR*)features->pNext;
    wait->presentWait = VK_TRUE;
    auto* id = (VkPhysicalDevicePresentIdFeaturesKHR*)wait->pNext;
    id->presentId = VK_TRUE;
}

VkResult fake_wait(VkDevice, VkSwapchainKHR, uint64_t id, uint64_t) {
    waited_id.store(id);
    return VK_SUCCESS;
}

VkResult fake_create(VkPhysicalDevice, const VkDeviceCreateInfo* info,
                     const VkAllocationCallbacks*, VkDevice* device) {
    assert(active_link->u.pLayerInfo == expected_link);
    active_link->u.pLayerInfo = nullptr;
    ++create_attempts;
    latest_create_requested_timing = false;
    for (uint32_t i = 0; i < info->enabledExtensionCount; ++i) {
        if (!strcmp(info->ppEnabledExtensionNames[i], VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME))
            latest_create_requested_timing = true;
    }
    if (reject_timing && latest_create_requested_timing) return VK_ERROR_EXTENSION_NOT_PRESENT;
    *device = mock_device;
    return VK_SUCCESS;
}

PFN_vkVoidFunction fake_gipa(VkInstance, const char* name) {
    assert(!strcmp(name, "vkCreateDevice"));
    return (PFN_vkVoidFunction)fake_create;
}

PFN_vkVoidFunction fake_gdpa(VkDevice, const char* name) {
    if (!strcmp(name, "vkGetPastPresentationTimingGOOGLE")) return (PFN_vkVoidFunction)fake_timing;
    if (!strcmp(name, "vkWaitForPresentKHR")) return (PFN_vkVoidFunction)fake_wait;
    return nullptr;
}

void check_device_creation() {
    void* gpu_dispatch = &gpu_dispatch;
    auto gpu = reinterpret_cast<VkPhysicalDevice>(&gpu_dispatch);
    const auto instance = reinterpret_cast<VkInstance>(0x500);
    g_instkey_map[gpu_dispatch] = instance;
    g_inst_map[instance].EnumerateDeviceExtensionProperties = fake_enumerate;
    g_inst_map[instance].GetPhysicalDeviceFeatures2 = fake_features;

    VkLayerDeviceLink lower{};
    VkLayerDeviceLink link{&lower, fake_gipa, fake_gdpa};
    VkLayerDeviceCreateInfo layer_info{};
    layer_info.sType = VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO;
    layer_info.function = VK_LAYER_LINK_INFO;
    active_link = &layer_info;
    expected_link = &lower;
    const char* extensions[] = {VK_KHR_SWAPCHAIN_EXTENSION_NAME, VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME};
    VkDeviceCreateInfo info{};
    info.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    info.pNext = &layer_info;
    info.ppEnabledExtensionNames = extensions;
    VkDevice device;
    const auto create = [&] {
        create_attempts = 0;
        layer_info.u.pLayerInfo = &link;
        assert(FLM_vkCreateDevice(gpu, &info, nullptr, &device) == VK_SUCCESS);
        assert(device == mock_device);
        return *find_device_dispatch(device);
    };

    info.enabledExtensionCount = 1;
    auto dispatch = create();
    assert(latest_create_requested_timing && dispatch.GetPastPresentationTiming && dispatch.has_present_wait);
    assert(create_attempts == 1);

    reject_timing = true;
    dispatch = create();
    assert(!latest_create_requested_timing && !dispatch.GetPastPresentationTiming && dispatch.has_present_wait);
    assert(create_attempts == 2);

    reject_timing = false;
    info.enabledExtensionCount = 2;
    dispatch = create();
    assert(latest_create_requested_timing && !dispatch.GetPastPresentationTiming && dispatch.has_present_wait);
    assert(create_attempts == 1);

    info.enabledExtensionCount = 0;
    dispatch = create();
    assert(!latest_create_requested_timing && !dispatch.GetPastPresentationTiming && !dispatch.has_present_wait);
    assert(create_attempts == 1);

    g_dev_map.erase(mock_device);
    g_inst_map.erase(instance);
    g_instkey_map.erase(gpu_dispatch);
}

void check_present_timing() {
    const auto queue = reinterpret_cast<VkQueue>(0x100);
    const auto device = reinterpret_cast<VkDevice>(0x200);
    const auto swapchain = reinterpret_cast<VkSwapchainKHR>(0x300);
    DeviceDispatch dispatch{};
    dispatch.QueuePresentKHR = fake_present;
    dispatch.WaitForPresentKHR = fake_wait;
    dispatch.GetPastPresentationTiming = fake_timing;
    dispatch.has_present_wait = true;

    auto state = std::make_shared<SwapchainState>(device, swapchain, &dispatch);
    state->width = 1920;
    state->height = 1080;
    state->display_timing = std::make_unique<DisplayTiming>();
    g_sc_map[swapchain] = state;
    const QueueData qdata{device, &dispatch};
    VkPresentInfoKHR info{};
    info.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    info.swapchainCount = 1;
    info.pSwapchains = &swapchain;
    std::shared_ptr<SwapchainState> reference;
    const auto present = [&] { return present_swapchains<true>(queue, &info, qdata, &reference); };

    auto& timing = *state->display_timing;
    timing.next_id = UINT32_MAX;
    returned_timing = {UINT32_MAX, 0, 17'000'000, 0, 0};
    assert(present() == VK_SUCCESS);
    assert(forwarded_id == 0 && forwarded_timing_id == UINT32_MAX && timing.next_id == 1);
    DisplayTiming::Batch batch;
    assert(timing.pop(batch));
    assert(batch.count == 1 && batch.timestamps[0] == 17'000'000);
    assert(batch.submissions[0].id == UINT32_MAX && batch.submissions[0].sequence == 1);
    assert(batch.submissions[0].wait_ns == 0);

    VkPresentModeKHR mode = VK_PRESENT_MODE_MAILBOX_KHR;
    const VkSwapchainPresentModeInfoEXT modes{
        VK_STRUCTURE_TYPE_SWAPCHAIN_PRESENT_MODE_INFO_EXT, nullptr, 1, &mode};
    info.pNext = &modes;
    present_result = VK_ERROR_OUT_OF_DATE_KHR;
    assert(present() == present_result);
    assert(state->is_fifo());
    assert(timing_queries == 1); // no query against the out-of-date swapchain
    present_result = VK_SUCCESS;
    state->fifo_vrr.store(true);
    assert(present() == VK_SUCCESS);
    assert(!state->is_fifo() && !state->fifo_vrr);
    assert(!timing.pop(batch)); // timing from before the mode change

    info.pNext = nullptr;
    returned_timing = {};
    timing.no_records_since_ns = now_ns() - DisplayTiming::fallback_ns;
    assert(present() == VK_SUCCESS);
    assert(state->uses_display_timing()); // a pause alone cannot force fallback
    timing.missed_queries = FlmConst::WARMUP_FRAMES - 1;
    timing.no_records_since_ns = now_ns() - DisplayTiming::fallback_ns;
    assert(present() == VK_SUCCESS);
    assert(!state->uses_display_timing());
    assert(present() == VK_SUCCESS);
    assert(forwarded_id == 1 && forwarded_timing_id == 0);
    state->measure_thread = std::jthread(measurement_thread_fn, state.get());
    const int64_t deadline = now_ns() + 2'000'000'000;
    while (waited_id.load() == 0 && now_ns() < deadline)
        std::this_thread::yield();
    state->stop_measurement();
    assert(waited_id.load() == 1);

    dispatch.app_owns_present_ids = true;
    assert(present() == VK_SUCCESS);
    assert(forwarded_info == &info && forwarded_id == 0);
    uint64_t app_id = 25;
    const VkPresentIdKHR ids{VK_STRUCTURE_TYPE_PRESENT_ID_KHR, nullptr, 1, &app_id};
    info.pNext = &ids;
    assert(present() == VK_SUCCESS);
    assert(forwarded_info == &info && state->submitted_present_id.load() == 25);
    app_id = 100;
    assert(present() == VK_SUCCESS);
    assert(state->previous_present_id.load() == 25 && state->submitted_present_id.load() == 100);

    DynCfg config;
    config.mode = (int)PaceMode::OFF;
    publish_config(config);
    assert(present() == VK_SUCCESS);
    assert(!state->measuring && forwarded_info == &info);
    publish_config(DynCfg{});

    g_sc_map.erase(swapchain);
    g_sc_gen.fetch_add(1, std::memory_order_release);
}

void check_display_worker() {
    SwapchainState state(nullptr, nullptr, nullptr);
    state.display_timing = std::make_unique<DisplayTiming>();
    state.present_mode.store(VK_PRESENT_MODE_MAILBOX_KHR);
    state.measurement_epoch.store(2);
    auto& timing = *state.display_timing;
    DisplayTiming::Batch batch;
    batch.epoch = 1;
    batch.timestamps[0] = 1'000'000;
    batch.count = 1;
    assert(timing.push(batch));
    batch.epoch = 2;
    batch.timestamps[0] = 30'000'000;
    batch.timestamps[1] = 10'000'000;
    batch.timestamps[2] = 20'000'000;
    batch.count = 3;
    batch.submissions[0].id = 30;
    batch.submissions[1].id = 10;
    batch.submissions[2].id = 20;
    assert(timing.push(batch));
    state.measure_thread = std::jthread(measure_display_timing, &state);
    const int64_t deadline = now_ns() + 2'000'000'000;
    while (state.last_flip_ns.load() == 0 && now_ns() < deadline)
        std::this_thread::yield();
    state.stop_measurement();
    assert(state.last_flip_ns.load() != 0);
    assert(state.slot_mean_ns == 10'000'000 && state.slot_count == 2);
}

void check_cpu_list() {
    cpu_set_t set;
    assert(parse_cpu_list("0-3,5", set));
    assert(CPU_COUNT(&set) == 5 && CPU_ISSET(5, &set) && !CPU_ISSET(4, &set));
    for (const char* bad : {"2foo", "0-2-4", "3-1", "1,", ",1", "1,,2", "", "-1", "1-", " 1", "+1", "99999"}) {
        CPU_ZERO(&set);
        CPU_SET(7, &set);
        assert(!parse_cpu_list(bad, set));
        assert(CPU_COUNT(&set) == 0);      // nothing from a rejected list is applied
    }
}

std::string read_file(const std::string& path) {
    std::string out;
    if (FILE* f = fopen(path.c_str(), "r")) {
        char buf[512];
        size_t n;
        while ((n = fread(buf, 1, sizeof buf, f)) > 0) out.append(buf, n);
        fclose(f);
    }
    return out;
}

void check_csv_open() {
    char dir_template[] = "/tmp/flm-csv-XXXXXX";
    const std::string dir = mkdtemp(dir_template);
    const std::string path = dir + "/run.csv";
    const std::string header = "flip_ns,interval_ns,is_fake,is_hitch,slot,mfg,slot_mean_ns,pacing,present_id,arrival_ns,input_interval_ns,held,wait_ns,previous_wait_ns,estimated_fake,mfg_confidence,source,event,lost,session_id\n";
    // Another process is writing this path: it holds the flock (a separate open
    // file description conflicts just like another process would).
    int other = open(path.c_str(), O_WRONLY | O_CREAT, 0644);
    assert(other >= 0 && flock(other, LOCK_EX) == 0);
    assert(write(other, "theirs\n", 7) == 7);
    std::string key;
    FILE* f = csv_open_registered(path, key);
    assert(f && key == path + ".2");
    fputs("1\n", f);
    fclose(f);
    csv_release_registered(key);
    assert(read_file(path) == "theirs\n");                 // never truncated
    // A swapchain recreated in this process appends without a second header.
    f = csv_open_registered(path, key);
    assert(f && key == path + ".2");
    fputs("2\n", f);
    fclose(f);
    csv_release_registered(key);
    assert(read_file(path + ".2") == header + "1\n2\n");
    close(other);
    // %p gives one file per process.
    f = csv_open_registered(dir + "/pid-%p.csv", key);
    assert(f && key == dir + "/pid-" + std::to_string(getpid()) + ".csv");
    fclose(f);
    csv_release_registered(key);
}


SwapchainState* queued_state = nullptr;
std::stop_source queued_stop;
uint64_t queued_next = 1;
int queued_calls = 0, queued_stride = 1;
VkResult queued_wait(VkDevice, VkSwapchainKHR, uint64_t id, uint64_t) {
    // Every successfully submitted ID must be waited in order, even if two
    // newer ones are already submitted before the current call returns.
    assert(id == uint64_t(queued_calls + 1) * 5);
    std::this_thread::sleep_for(std::chrono::microseconds(100));
    for (int i = 0; i < queued_stride; ++i) {
        ++queued_next;
        Submission sub{};
        sub.id = queued_next * 5; // sparse application IDs are not missing frames
        sub.sequence = queued_next;
        assert(queued_state->wait_queue.push(sub));
    }
    if (++queued_calls == 160) queued_stop.request_stop();
    return VK_SUCCESS;
}

void check_wait_queue() {
    WaitQueue queue;
    for (uint32_t i = 0; i < WaitQueue::capacity; ++i) {
        Submission sub{}; sub.id = i + 1; assert(queue.push(sub));
    }
    assert(!queue.push({}));
    for (uint32_t i = 0; i < WaitQueue::capacity; ++i) {
        Submission sub{}; assert(queue.pop(sub) && sub.id == i + 1);
    }
    Submission sub{}; assert(!queue.pop(sub));
    for (int stride : {1, 2}) {
        DeviceDispatch dispatch{}; dispatch.WaitForPresentKHR = queued_wait;
        SwapchainState state(nullptr, nullptr, &dispatch);
        state.present_mode = VK_PRESENT_MODE_MAILBOX_KHR;
        queued_state = &state; queued_next = 1; queued_calls = 0; queued_stride = stride;
        queued_stop = std::stop_source{};
        state.measuring = true;
        Submission first{}; first.id = 5; first.sequence = 1;
        assert(state.wait_queue.push(first));
        measure_present_wait(queued_stop.get_token(), &state);
        assert(queued_calls == 160 && state.valid.load() == 159);
        assert(state.immediate.load() == 0 && state.gaps.load() == 0);
    }
}

void check_measurement_quality() {
    char dir_template[] = "/tmp/flm-quality-XXXXXX";
    const std::string dir = mkdtemp(dir_template);
    g_config.csv_path = dir + "/capture.csv";
    SwapchainState state(nullptr, nullptr, nullptr);
    state.present_mode = VK_PRESENT_MODE_MAILBOX_KHR;
    csv_open_lazy(&state);
    Submission sub{}; sub.id = 777; sub.sequence = 15; sub.wait_ns = 12345;
    sub.pacing = true; sub.arrival_ns = 100; sub.input_interval_ns = 8000000;
    process_interval(&state, 10'000'000, 8'000'000, 10'000'000, sub, "display_timing");
    sub.id++; sub.sequence++; sub.wait_ns = 0;
    process_interval(&state, 310'000'000, 300'000'000, 310'000'000, sub, "display_timing");
    assert(state.valid.load() == 1 && state.gaps.load() == 1 && state.degraded.load());
    assert(state.slot_count == 1); // never feed the gap to the controller
    assert(state.csv_buf[0].present_id == 777 && state.csv_buf[0].wait_ns == 12345);
    assert(state.csv_buf[1].interval_ns == 300'000'000 && !strcmp(state.csv_buf[1].event, "long_gap"));
    for (int i = 0; i < 32; ++i) {
        ++sub.id; ++sub.sequence;
        process_interval(&state, 318'000'000 + i*8'000'000LL, 8'000'000,
                         318'000'000 + i*8'000'000LL, sub, "display_timing");
    }
    assert(!state.degraded.load());
    state.csv_close();
    const auto content = read_file(g_config.csv_path);
    assert(content.find("long_gap") != std::string::npos && content.find("777,100,8000000,1,12345") != std::string::npos);
    g_config.csv_path.clear();
    assert(percentile99_index(99) == 98 && percentile99_index(100) == 98 &&
           percentile99_index(101) == 99 && percentile99_index(200) == 197);
}

void check_arrival_estimate() {
    for (int m : {1, 2, 3, 4}) {
        SwapchainState state(nullptr, nullptr, nullptr);
        state.present_mode = VK_PRESENT_MODE_MAILBOX_KHR;
        int64_t t = 1'000'000'000;
        for (int i = 0; i < 480; ++i) {
            const auto iv = m == 1 ? (i % 2 ? 4'000'000LL : 12'000'000LL)
                                    : (i % m ? 1'000'000LL : (7*m+1)*1'000'000LL);
            t += iv;
            process_interval(&state, t, iv, t);
        }
        assert(state.eff_mfg.load() == m);
        assert(state.mfg_confidence.load() == (m == 1 ? 0 : 70));
        // Strong -> steady 1x (also exercises dropping a stale estimate).
        for (int i = 0; i < 128; ++i) { t += 8'000'000; process_interval(&state, t, 8'000'000, t); }
        assert(state.eff_mfg.load() == 1 && state.mfg_confidence.load() == 0);
    }
}

int empty_queries = 0;
VkResult empty_timing(VkDevice, VkSwapchainKHR, uint32_t* count, VkPastPresentationTimingGOOGLE*) {
    ++empty_queries; *count = 0; return VK_SUCCESS;
}
uint64_t refresh_ns = 8'333'333;
VkResult mock_refresh(VkDevice, VkSwapchainKHR, VkRefreshCycleDurationGOOGLE* refresh) {
    refresh->refreshDuration = refresh_ns; return VK_SUCCESS;
}
void check_query_backoff_and_refresh() {
    DeviceDispatch dispatch{}; dispatch.GetPastPresentationTiming = empty_timing;
    dispatch.GetRefreshCycleDuration = mock_refresh;
    SwapchainState state(nullptr, nullptr, &dispatch);
    state.display_timing = std::make_unique<DisplayTiming>();
    for (int i = 0; i < 100; ++i) collect_display_timing(&state, false);
    assert(empty_queries >= 8 && empty_queries < 20);
    state.fifo_vrr.store(true);
    refresh_ns = 16'666'666;
    state.display_timing->next_refresh_query_ns = 0;
    assert(!collect_display_timing(&state, false) && !state.fifo_vrr.load());
}

void check_immediate_cap() {
    DynCfg cfg{}; cfg.target_fps = 10; cfg.mode = int(PaceMode::CAP);
    publish_config(cfg);
    DeviceDispatch dispatch{}; dispatch.QueuePresentKHR = fake_present;
    const auto device = reinterpret_cast<VkDevice>(0x800);
    const auto sc = reinterpret_cast<VkSwapchainKHR>(0x900);
    auto state = std::make_shared<SwapchainState>(device, sc, &dispatch);
    state->width = 1920; state->height = 1080;
    g_sc_map[sc] = state; g_sc_gen.fetch_add(1);
    VkPresentInfoKHR info{}; info.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    info.swapchainCount = 1; info.pSwapchains = &sc;
    std::shared_ptr<SwapchainState> ref;
    const QueueData qd{device, &dispatch};
    assert(present_swapchains<true>(nullptr, &info, qd, &ref) == VK_SUCCESS);
    assert(state->limiter_next_ns > 0 && state->frame_count.load() == 1);
    assert(present_swapchains<true>(nullptr, &info, qd, &ref) == VK_SUCCESS);
    assert(state->gate_wait_ns > 0 && state->frame_count.load() == 2);
    g_sc_map.erase(sc); g_sc_gen.fetch_add(1); publish_config(DynCfg{});
}

} // namespace

int main() {
    check_device_creation();
    check_present_timing();
    check_display_worker();
    check_cpu_list();
    check_csv_open();
    check_wait_queue();
    check_measurement_quality();
    check_arrival_estimate();
    check_query_backoff_and_refresh();
    check_immediate_cap();
}
