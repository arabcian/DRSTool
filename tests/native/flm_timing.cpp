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
    const std::string header = "flip_ns,interval_ns,is_fake,is_hitch,slot,mfg,slot_mean_ns,pacing\n";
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

} // namespace

int main() {
    check_device_creation();
    check_present_timing();
    check_display_worker();
    check_cpu_list();
    check_csv_open();
}
