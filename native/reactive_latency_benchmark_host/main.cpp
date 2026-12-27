#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <dwmapi.h>
#include <shellapi.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cwchar>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>
#include <cstring>
#include "published_snapshot.h"

extern "C" __declspec(dllexport) PublishedJsonSnapshot KoyoriReadOnlyObservation;
PublishedJsonSnapshot KoyoriReadOnlyObservation;

namespace {

constexpr wchar_t kWindowClass[] = L"AutomationStudioLayer6MReactiveLatencyHost";
constexpr wchar_t kWindowTitle[] = L"Automation Studio Layer 6M External Reactive Latency Benchmark";
constexpr UINT_PTR kTimerId = 1;
constexpr UINT kTimerPeriodMs = 16;

struct Config {
    bool calibration = false;
    bool click_memory = false;
    bool readonly_fixture = false;
    bool wait_for_start = false;
    bool freeze_snapshot = false;
    bool arm_on_movement_input = false;
    int warmup_count = 5;
    int sample_count = 50;
    int initial_delay_ms = 1200;
    int inter_sample_delay_ms = 240;
    int response_timeout_ms = 2500;
    int linger_ms = 5000;
    std::wstring output_path = L"runs\\latest\\layer6m_external_latency_host.json";
};

struct Sample {
    int ordinal = 0;
    bool warmup = false;
    bool responded = false;
    long long stimulus_qpc = 0;
    long long input_qpc = 0;
    double latency_ms = 0.0;
    RECT click_rect{};
    POINT click_point{};
};

struct State {
    Config config;
    HWND hwnd = nullptr;
    LARGE_INTEGER qpc_frequency{};
    std::vector<Sample> samples;
    bool stimulus_active = false;
    bool completed = false;
    bool report_written = false;
    bool heartbeat_phase = false;
    bool measurement_armed = true;
    long long measurement_armed_qpc = 0;
    long long first_movement_input_qpc = 0;
    long long stimulus_qpc = 0;
    long long next_stimulus_qpc = 0;
    long long finish_due_qpc = 0;
    int response_count = 0;
    int timeout_count = 0;
    int spurious_space_count = 0;
    int duplicate_space_count = 0;
    int calibration_sendinput_failures = 0;
    int dwmflush_failure_count = 0;
    int movement_input_count = 0;
    int wm_keydown_count = 0;
    int wm_keyup_count = 0;
    int wm_setfocus_count = 0;
    int wm_killfocus_count = 0;
    int wm_activate_count = 0;
    unsigned int last_keydown_vk = 0;
    unsigned int last_keyup_vk = 0;
    unsigned int last_keydown_scan_code = 0;
    unsigned int last_effective_keydown_vk = 0;
    int process_keydown_count = 0;
    int player_x = 180;
    RECT click_rect{100,100,180,160};
    int wrong_clicks = 0;
    int duplicate_clicks = 0;
    int mouse_down_count = 0;
    int mouse_up_count = 0;
    bool mouse_button_down = false;
    POINT last_click{};
    unsigned long long snapshot_sequence = 0;
    unsigned long long process_instance = 0;
    HDC backbuffer_dc = nullptr;
    HBITMAP backbuffer_bitmap = nullptr;
    HGDIOBJ backbuffer_previous_bitmap = nullptr;
    int backbuffer_width = 0;
    int backbuffer_height = 0;
};

State g_state;

long long qpc_now() {
    LARGE_INTEGER value{};
    QueryPerformanceCounter(&value);
    return value.QuadPart;
}

double qpc_to_ms(long long ticks) {
    if (g_state.qpc_frequency.QuadPart <= 0) {
        return 0.0;
    }
    return static_cast<double>(ticks) * 1000.0 /
           static_cast<double>(g_state.qpc_frequency.QuadPart);
}

long long ms_to_qpc(int milliseconds) {
    return static_cast<long long>(
        (static_cast<long double>(milliseconds) *
         static_cast<long double>(g_state.qpc_frequency.QuadPart)) /
        1000.0L);
}

std::string narrow_ascii(const std::wstring& value) {
    std::string out;
    out.reserve(value.size());
    for (wchar_t ch : value) {
        out.push_back(ch >= 0 && ch <= 0x7f ? static_cast<char>(ch) : '?');
    }
    return out;
}

std::string json_escape(const std::string& value) {
    std::ostringstream out;
    for (unsigned char ch : value) {
        switch (ch) {
        case '\\': out << "\\\\"; break;
        case '"': out << "\\\""; break;
        case '\n': out << "\\n"; break;
        case '\r': out << "\\r"; break;
        case '\t': out << "\\t"; break;
        default:
            if (ch < 0x20) {
                out << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                    << static_cast<int>(ch) << std::dec;
            } else {
                out << static_cast<char>(ch);
            }
        }
    }
    return out.str();
}

bool parse_int_arg(int argc, wchar_t** argv, const wchar_t* name, int& target) {
    for (int index = 1; index + 1 < argc; ++index) {
        if (_wcsicmp(argv[index], name) == 0) {
            wchar_t* end = nullptr;
            const long value = std::wcstol(argv[index + 1], &end, 10);
            if (end == argv[index + 1] || *end != L'\0') {
                return false;
            }
            target = static_cast<int>(value);
            return true;
        }
    }
    return true;
}

Config parse_config(int argc, wchar_t** argv) {
    Config config;
    for (int index = 1; index < argc; ++index) {
        if (_wcsicmp(argv[index], L"--click-memory-benchmark") == 0) {
            config.click_memory = true;
        } else if (_wcsicmp(argv[index], L"--wait-for-start") == 0) {
            config.wait_for_start = true;
        } else if (_wcsicmp(argv[index], L"--freeze-snapshot") == 0) {
            config.freeze_snapshot = true;
        } else if (_wcsicmp(argv[index], L"--readonly-fixture") == 0) {
            config.readonly_fixture = true;
        } else if (_wcsicmp(argv[index], L"--calibration") == 0) {
            config.calibration = true;
        } else if (_wcsicmp(argv[index], L"--measure") == 0) {
            config.calibration = false;
        } else if (_wcsicmp(argv[index], L"--arm-on-movement-input") == 0) {
            config.arm_on_movement_input = true;
        } else if (_wcsicmp(argv[index], L"--output") == 0 && index + 1 < argc) {
            config.output_path = argv[++index];
        }
    }
    parse_int_arg(argc, argv, L"--warmup", config.warmup_count);
    parse_int_arg(argc, argv, L"--samples", config.sample_count);
    parse_int_arg(argc, argv, L"--initial-delay-ms", config.initial_delay_ms);
    parse_int_arg(argc, argv, L"--interval-ms", config.inter_sample_delay_ms);
    parse_int_arg(argc, argv, L"--response-timeout-ms", config.response_timeout_ms);
    parse_int_arg(argc, argv, L"--linger-ms", config.linger_ms);
    config.warmup_count = std::clamp(config.warmup_count, 0, 1000);
    config.sample_count = std::clamp(config.sample_count, 1, 100000);
    config.initial_delay_ms = std::clamp(config.initial_delay_ms, 100, 60000);
    config.inter_sample_delay_ms = std::clamp(config.inter_sample_delay_ms, 20, 60000);
    config.response_timeout_ms = std::clamp(config.response_timeout_ms, 100, 60000);
    config.linger_ms = std::clamp(config.linger_ms, 250, 60000);
    return config;
}

int total_samples() {
    return g_state.config.warmup_count + g_state.config.sample_count;
}

void ensure_parent_directory(const std::wstring& path) {
    const auto separator = path.find_last_of(L"\\/");
    if (separator == std::wstring::npos) {
        return;
    }
    std::wstring current;
    const std::wstring parent = path.substr(0, separator);
    for (std::size_t index = 0; index < parent.size(); ++index) {
        current.push_back(parent[index]);
        if ((parent[index] == L'\\' || parent[index] == L'/') && current.size() > 1) {
            CreateDirectoryW(current.c_str(), nullptr);
        }
    }
    if (!parent.empty()) {
        CreateDirectoryW(parent.c_str(), nullptr);
    }
}

void write_report() {
    if (g_state.report_written) {
        return;
    }
    g_state.report_written = true;
    ensure_parent_directory(g_state.config.output_path);
    std::ofstream out(std::filesystem::path(g_state.config.output_path), std::ios::binary | std::ios::trunc);
    if (!out) {
        return;
    }
    out << std::fixed << std::setprecision(6);
    out << "{\n";
    out << "  \"schema\": \"layer6m_external_reactive_latency_host_v0_1\",\n";
    out << "  \"contract\": \"external_stimulus_qpc_to_wm_input_qpc_v0_1\",\n";
    out << "  \"mode\": \"" << (g_state.config.calibration ? "calibration" : "measure") << "\",\n";
    out << "  \"window_title\": \"" << json_escape(narrow_ascii(kWindowTitle)) << "\",\n";
    out << "  \"measurement_start_policy\": \""
        << (g_state.config.arm_on_movement_input
                ? "first_normal_movement_input_then_delay"
                : "fixed_delay_after_window_create")
        << "\",\n";
    out << "  \"arm_on_movement_input\": " << (g_state.config.arm_on_movement_input ? "true" : "false") << ",\n";
    out << "  \"measurement_armed\": " << (g_state.measurement_armed ? "true" : "false") << ",\n";
    out << "  \"measurement_armed_qpc\": " << g_state.measurement_armed_qpc << ",\n";
    out << "  \"first_movement_input_qpc\": " << g_state.first_movement_input_qpc << ",\n";
    out << "  \"movement_input_count\": " << g_state.movement_input_count << ",\n";
    out << "  \"wm_keydown_count\": " << g_state.wm_keydown_count << ",\n";
    out << "  \"wm_keyup_count\": " << g_state.wm_keyup_count << ",\n";
    out << "  \"wm_setfocus_count\": " << g_state.wm_setfocus_count << ",\n";
    out << "  \"wm_killfocus_count\": " << g_state.wm_killfocus_count << ",\n";
    out << "  \"wm_activate_count\": " << g_state.wm_activate_count << ",\n";
    out << "  \"last_keydown_vk\": " << g_state.last_keydown_vk << ",\n";
    out << "  \"last_keyup_vk\": " << g_state.last_keyup_vk << ",\n";
    out << "  \"last_keydown_scan_code\": " << g_state.last_keydown_scan_code << ",\n";
    out << "  \"last_effective_keydown_vk\": " << g_state.last_effective_keydown_vk << ",\n";
    out << "  \"process_keydown_count\": " << g_state.process_keydown_count << ",\n";
    out << "  \"qpc_frequency\": " << g_state.qpc_frequency.QuadPart << ",\n";
    out << "  \"present_boundary\": \"wm_paint_updatewindow_dwmflush_then_queryperformancecounter\",\n";
    out << "  \"input_boundary\": \"" << (g_state.config.click_memory ? "wm_lbuttondown_queryperformancecounter_on_host_message_thread" : "wm_keydown_queryperformancecounter_on_host_message_thread") << "\",\n";
    out << "  \"hot_path_disk_writes\": 0,\n";
    out << "  \"warmup_count\": " << g_state.config.warmup_count << ",\n";
    out << "  \"sample_count\": " << g_state.config.sample_count << ",\n";
    out << "  \"response_count\": " << g_state.response_count << ",\n";
    out << "  \"timeout_count\": " << g_state.timeout_count << ",\n";
    out << "  \"spurious_space_count\": " << g_state.spurious_space_count << ",\n";
    out << "  \"duplicate_space_count\": " << g_state.duplicate_space_count << ",\n";
    out << "  \"calibration_sendinput_failures\": " << g_state.calibration_sendinput_failures << ",\n";
    out << "  \"dwmflush_failure_count\": " << g_state.dwmflush_failure_count << ",\n";
    out << "  \"click_memory_mode\": " << (g_state.config.click_memory ? "true" : "false") << ",\n";
    out << "  \"wrong_click_count\": " << g_state.wrong_clicks << ",\n";
    out << "  \"duplicate_click_count\": " << g_state.duplicate_clicks << ",\n";
    if (g_state.config.click_memory) {
        out << "  \"mouse_down_count\": " << g_state.mouse_down_count << ",\n";
        out << "  \"mouse_up_count\": " << g_state.mouse_up_count << ",\n";
        out << "  \"mouse_button_down\": " << (g_state.mouse_button_down ? "true" : "false") << ",\n";
    }
    out << "  \"samples\": [\n";
    for (std::size_t index = 0; index < g_state.samples.size(); ++index) {
        const Sample& sample = g_state.samples[index];
        out << "    {\"ordinal\": " << sample.ordinal
            << ", \"warmup\": " << (sample.warmup ? "true" : "false")
            << ", \"responded\": " << (sample.responded ? "true" : "false")
            << ", \"stimulus_qpc\": " << sample.stimulus_qpc
            << ", \"input_qpc\": " << sample.input_qpc
            << ", \"latency_ms\": " << sample.latency_ms;
        if (g_state.config.click_memory) {
            out << ", \"target_rect\": [" << sample.click_rect.left << ',' << sample.click_rect.top << ',' << sample.click_rect.right << ',' << sample.click_rect.bottom << ']'
                << ", \"click_point\": [" << sample.click_point.x << ',' << sample.click_point.y << ']';
        }
        out << "}";
        if (index + 1 < g_state.samples.size()) {
            out << ',';
        }
        out << "\n";
    }
    out << "  ]\n";
    out << "}\n";
}

void publish_readonly_state() {
    if (!g_state.config.click_memory || !g_state.hwnd) return;
    if (g_state.config.freeze_snapshot && g_state.stimulus_active && g_state.snapshot_sequence > 0 && KoyoriReadOnlyObservation.length > 0) {
        const std::string previous(KoyoriReadOnlyObservation.payload, KoyoriReadOnlyObservation.length);
        if (previous.find("\"available\":true") != std::string::npos) return;
    }
    RECT client{}; GetClientRect(g_state.hwnd, &client);
    FILETIME ft{}; GetSystemTimePreciseAsFileTime(&ft);
    const auto ticks = (static_cast<unsigned long long>(ft.dwHighDateTime) << 32) | ft.dwLowDateTime;
    const auto unix_ms = (ticks - 116444736000000000ULL) / 10000;
    const int ordinal = static_cast<int>(g_state.samples.size());
    std::ostringstream data;
    data << "{\"schema\":\"structured_state_snapshot_v1\",\"provider_id\":\"benchmark.click\",\"provider_version\":\"1\","
         << "\"generation\":" << g_state.process_instance << ",\"sequence\":" << ++g_state.snapshot_sequence
         << ",\"produced_at_unix_ms\":" << unix_ms << ",\"valid_for_ms\":500,\"coordinate_space\":\"window_client\","
         << "\"window_hwnd\":" << reinterpret_cast<std::uintptr_t>(g_state.hwnd)
         << ",\"capture_region\":[0,0," << client.right << "," << client.bottom << "],\"content_size\":[" << client.right << "," << client.bottom << "],"
         << "\"target\":{\"id\":\"target." << ordinal << "\",\"available\":" << (g_state.stimulus_active && !g_state.completed ? "true" : "false")
         << ",\"x\":" << (g_state.click_rect.left + g_state.click_rect.right) / 2
         << ",\"y\":" << (g_state.click_rect.top + g_state.click_rect.bottom) / 2 << ",\"confidence\":1}}";
    const auto text = data.str();
    InterlockedIncrement64(&KoyoriReadOnlyObservation.sequence); MemoryBarrier();
    std::memcpy(KoyoriReadOnlyObservation.payload, text.data(), text.size());
    KoyoriReadOnlyObservation.length = static_cast<std::uint32_t>(text.size());
    MemoryBarrier(); InterlockedIncrement64(&KoyoriReadOnlyObservation.sequence);
}

void request_repaint(bool sync_compositor) {
    InvalidateRect(g_state.hwnd, nullptr, FALSE);
    UpdateWindow(g_state.hwnd);
    if (sync_compositor) {
        const HRESULT hr = DwmFlush();
        if (FAILED(hr)) {
            ++g_state.dwmflush_failure_count;
        }
    }
}

void calibration_send_space() {
    if (GetForegroundWindow() != g_state.hwnd) {
        SetForegroundWindow(g_state.hwnd);
        if (GetForegroundWindow() != g_state.hwnd) {
            ++g_state.calibration_sendinput_failures;
            return;
        }
    }
    INPUT inputs[2]{};
    inputs[0].type = INPUT_KEYBOARD;
    inputs[0].ki.wVk = VK_SPACE;
    inputs[1].type = INPUT_KEYBOARD;
    inputs[1].ki.wVk = VK_SPACE;
    inputs[1].ki.dwFlags = KEYEVENTF_KEYUP;
    if (SendInput(2, inputs, sizeof(INPUT)) != 2) {
        ++g_state.calibration_sendinput_failures;
    }
}

void schedule_next(long long now) {
    g_state.next_stimulus_qpc = now + ms_to_qpc(g_state.config.inter_sample_delay_ms);
}

void finish_run(long long now) {
    g_state.completed = true;
    g_state.stimulus_active = false;
    g_state.finish_due_qpc = now + ms_to_qpc(g_state.config.linger_ms);
    request_repaint(true);
}

void record_timeout(long long now) {
    Sample sample;
    sample.ordinal = static_cast<int>(g_state.samples.size());
    sample.warmup = sample.ordinal < g_state.config.warmup_count;
    sample.responded = false;
    sample.stimulus_qpc = g_state.stimulus_qpc;
    sample.input_qpc = 0;
    sample.click_rect = g_state.click_rect;
    sample.latency_ms = 0.0;
    g_state.samples.push_back(sample);
    ++g_state.timeout_count;
    g_state.stimulus_active = false;
    if (static_cast<int>(g_state.samples.size()) >= total_samples()) {
        finish_run(now);
    } else {
        schedule_next(now);
        request_repaint(false);
    }
}

void record_response(long long input_qpc) {
    if (!g_state.stimulus_active) {
        ++g_state.spurious_space_count;
        return;
    }
    if (input_qpc <= g_state.stimulus_qpc) {
        ++g_state.duplicate_space_count;
        return;
    }
    Sample sample;
    sample.ordinal = static_cast<int>(g_state.samples.size());
    sample.warmup = sample.ordinal < g_state.config.warmup_count;
    sample.responded = true;
    sample.stimulus_qpc = g_state.stimulus_qpc;
    sample.input_qpc = input_qpc;
    sample.click_rect = g_state.click_rect;
    sample.click_point = g_state.last_click;
    sample.latency_ms = qpc_to_ms(input_qpc - g_state.stimulus_qpc);
    g_state.samples.push_back(sample);
    ++g_state.response_count;
    g_state.stimulus_active = false;
    // Each successful trial returns the visible route marker to the same
    // deterministic start position.  This keeps trials independent and avoids
    // cumulative geometry/clamp failures without changing authoritative T1,
    // which was already recorded above from the ordinary WM_KEYDOWN(SPACE).
    g_state.player_x = 180;
    if (static_cast<int>(g_state.samples.size()) >= total_samples()) {
        finish_run(input_qpc);
    } else {
        schedule_next(input_qpc);
        request_repaint(false);
    }
}

void present_stimulus() {
    if (g_state.completed || g_state.stimulus_active ||
        static_cast<int>(g_state.samples.size()) >= total_samples()) {
        return;
    }
    if (g_state.config.click_memory) {
        RECT client{}; GetClientRect(g_state.hwnd, &client);
        const int n = static_cast<int>(g_state.samples.size());
        const int x = 30 + ((n * 173 + 67) % std::max(1, static_cast<int>(client.right) - 150));
        const int y = 70 + ((n * 97 + 43) % std::max(1, static_cast<int>(client.bottom) - 180));
        g_state.click_rect = RECT{x,y,x+80,y+60};
    }
    g_state.stimulus_active = true;
    request_repaint(true);
    // Authoritative external T0 is recorded only after the stimulus paint has
    // been submitted and the desktop compositor flush boundary has returned.
    g_state.stimulus_qpc = qpc_now();
    publish_readonly_state();
    if (g_state.config.calibration && !g_state.config.click_memory) {
        calibration_send_space();
    }
}

void draw_filled(HDC dc, RECT rect, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

void release_backbuffer() {
    if (g_state.backbuffer_dc != nullptr) {
        if (g_state.backbuffer_previous_bitmap != nullptr) {
            SelectObject(g_state.backbuffer_dc, g_state.backbuffer_previous_bitmap);
            g_state.backbuffer_previous_bitmap = nullptr;
        }
        if (g_state.backbuffer_bitmap != nullptr) {
            DeleteObject(g_state.backbuffer_bitmap);
            g_state.backbuffer_bitmap = nullptr;
        }
        DeleteDC(g_state.backbuffer_dc);
        g_state.backbuffer_dc = nullptr;
    }
    g_state.backbuffer_width = 0;
    g_state.backbuffer_height = 0;
}

bool ensure_backbuffer(HDC target_dc, int width, int height) {
    if (g_state.backbuffer_dc != nullptr &&
        g_state.backbuffer_bitmap != nullptr &&
        g_state.backbuffer_width == width &&
        g_state.backbuffer_height == height) {
        return true;
    }

    release_backbuffer();
    HDC buffer_dc = CreateCompatibleDC(target_dc);
    if (buffer_dc == nullptr) {
        return false;
    }
    HBITMAP bitmap = CreateCompatibleBitmap(target_dc, width, height);
    if (bitmap == nullptr) {
        DeleteDC(buffer_dc);
        return false;
    }
    HGDIOBJ previous = SelectObject(buffer_dc, bitmap);
    if (previous == nullptr || previous == HGDI_ERROR) {
        DeleteObject(bitmap);
        DeleteDC(buffer_dc);
        return false;
    }
    g_state.backbuffer_dc = buffer_dc;
    g_state.backbuffer_bitmap = bitmap;
    g_state.backbuffer_previous_bitmap = previous;
    g_state.backbuffer_width = width;
    g_state.backbuffer_height = height;
    return true;
}

void paint(HWND hwnd) {
    PAINTSTRUCT ps{};
    HDC dc = BeginPaint(hwnd, &ps);
    RECT client{};
    GetClientRect(hwnd, &client);

    // RECT members are LONG on Win32. Normalize geometry to int before using
    // std::max/std::clamp so MSVC does not have to deduce between LONG and int.
    const int height = std::max(1, static_cast<int>(client.bottom - client.top));
    const int width = std::max(1, static_cast<int>(client.right - client.left));
    const int center_y = height / 2;

    // WGC observes the composed window surface independently from this UI thread.
    // Painting background/player/target/stimulus directly to the window DC exposes
    // short-lived intermediate GDI states (for example: background already cleared
    // but the cyan player not drawn yet). A single such fresh-but-incomplete frame
    // is correctly fail-closed by ContinuousMoveTo as PLAYER_MISSING. Compose the
    // entire benchmark frame off-screen and publish it with one final BitBlt so the
    // external examiner presents a coherent visual state without weakening any
    // Koyori perception and safety contracts.
    HDC draw_dc = dc;
    const bool buffered = ensure_backbuffer(dc, width, height);
    if (buffered) {
        draw_dc = g_state.backbuffer_dc;
    }

    RECT full{0, 0, width, height};
    draw_filled(draw_dc, full, RGB(20, 24, 30));
    if (g_state.config.click_memory) {
        if (g_state.stimulus_active) draw_filled(draw_dc, g_state.click_rect, RGB(230,70,70));
        draw_filled(draw_dc, RECT{0,0,4,4}, g_state.heartbeat_phase ? RGB(50,50,50) : RGB(70,70,70));
        if (buffered) BitBlt(dc,0,0,width,height,draw_dc,0,0,SRCCOPY);
        EndPaint(hwnd, &ps);
        return;
    }

    RECT player{g_state.player_x, center_y - 32, g_state.player_x + 64, center_y + 32};
    draw_filled(draw_dc, player, RGB(0, 220, 255));

    RECT route_target{std::max(120, width - 210), center_y - 32, std::max(184, width - 146), center_y + 32};
    draw_filled(draw_dc, route_target, RGB(255, 210, 0));

    if (g_state.stimulus_active) {
        RECT danger{width / 2 - 90, 64, width / 2 + 90, 188};
        draw_filled(draw_dc, danger, RGB(255, 40, 40));
    }

    if (g_state.completed) {
        RECT complete{width / 2 - 130, height - 154, width / 2 + 130, height - 74};
        draw_filled(draw_dc, complete, RGB(40, 255, 120));
    }

    const COLORREF heartbeat_color = g_state.heartbeat_phase ? RGB(58, 64, 74) : RGB(44, 50, 60);
    RECT heartbeat{12, 12, 24, 24};
    draw_filled(draw_dc, heartbeat, heartbeat_color);

    SetBkMode(draw_dc, TRANSPARENT);
    SetTextColor(draw_dc, RGB(220, 226, 234));
    std::wstringstream label;
    label << L"Layer 6M external black-box latency host   "
          << (g_state.config.calibration ? L"CALIBRATION" : L"MEASURE")
          << L"   sample " << g_state.samples.size() << L"/" << total_samples();
    const std::wstring text = label.str();
    TextOutW(draw_dc, 40, 18, text.c_str(), static_cast<int>(text.size()));

    if (buffered) {
        BitBlt(dc, 0, 0, width, height, draw_dc, 0, 0, SRCCOPY);
    }

    EndPaint(hwnd, &ps);
}


unsigned int effective_keydown_vk(WPARAM wparam, LPARAM lparam) {
    const unsigned int raw_vk = static_cast<unsigned int>(wparam);
    if (raw_vk != VK_PROCESSKEY) {
        return raw_vk;
    }

    // On systems with an active IME (notably Japanese Windows), character-key
    // SendInput can arrive at a normal Win32 window as VK_PROCESSKEY even though
    // the physical scan code still identifies A/D.  The benchmark host must
    // interpret the ordinary OS message it actually receives without requiring
    // any hidden product-side IPC or special input path.
    unsigned int scan_code = (static_cast<unsigned long long>(lparam) >> 16) & 0xFFU;
    if ((static_cast<unsigned long long>(lparam) & (1ULL << 24)) != 0) {
        scan_code |= 0xE000U;
    }
    const unsigned int mapped = MapVirtualKeyW(scan_code, MAPVK_VSC_TO_VK_EX);
    return mapped != 0U ? mapped : raw_vk;
}

LRESULT CALLBACK window_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam) {
    switch (message) {
    case WM_CREATE: {
        g_state.hwnd = hwnd;
        QueryPerformanceFrequency(&g_state.qpc_frequency);
        FILETIME creation{}, exit{}, kernel{}, user{};
        GetProcessTimes(GetCurrentProcess(), &creation, &exit, &kernel, &user);
        g_state.process_instance = (static_cast<unsigned long long>(creation.dwHighDateTime) << 32) | creation.dwLowDateTime;
        if (g_state.config.click_memory) SetPropW(hwnd, L"Koyori.ReadOnly.JsonSnapshot.v1", &KoyoriReadOnlyObservation);
        const long long now = qpc_now();
        g_state.measurement_armed = !g_state.config.arm_on_movement_input && !g_state.config.wait_for_start;
        g_state.measurement_armed_qpc = g_state.measurement_armed ? now : 0;
        g_state.next_stimulus_qpc =
            g_state.measurement_armed
                ? now + ms_to_qpc(g_state.config.initial_delay_ms)
                : 0;
        SetTimer(hwnd, kTimerId, kTimerPeriodMs, nullptr);
        return 0;
    }
    case WM_TIMER: {
        if (wparam != kTimerId) {
            break;
        }
        const long long now = qpc_now();
        g_state.heartbeat_phase = !g_state.heartbeat_phase;
        publish_readonly_state();
        if (g_state.completed) {
            request_repaint(false);
            if (g_state.finish_due_qpc > 0 && now >= g_state.finish_due_qpc) {
                write_report();
                DestroyWindow(hwnd);
            }
            return 0;
        }
        if (!g_state.measurement_armed) {
            request_repaint(false);
            return 0;
        }
        if (g_state.stimulus_active) {
            if (now - g_state.stimulus_qpc >= ms_to_qpc(g_state.config.response_timeout_ms)) {
                record_timeout(now);
            } else {
                request_repaint(false);
            }
            return 0;
        }
        if (now >= g_state.next_stimulus_qpc) {
            present_stimulus();
        } else {
            request_repaint(false);
        }
        return 0;
    }
    case WM_SETFOCUS:
        ++g_state.wm_setfocus_count;
        return DefWindowProcW(hwnd, message, wparam, lparam);
    case WM_KILLFOCUS:
        ++g_state.wm_killfocus_count;
        return DefWindowProcW(hwnd, message, wparam, lparam);
    case WM_ACTIVATE:
        ++g_state.wm_activate_count;
        return DefWindowProcW(hwnd, message, wparam, lparam);
    case WM_APP + 1:
        if (g_state.config.click_memory && !g_state.measurement_armed) {
            g_state.measurement_armed=true; g_state.measurement_armed_qpc=qpc_now();
            g_state.next_stimulus_qpc=g_state.measurement_armed_qpc+ms_to_qpc(g_state.config.initial_delay_ms);
        }
        return 0;
    case WM_LBUTTONDOWN: {
        if (!g_state.config.click_memory) break;
        const long long received = qpc_now();
        POINT pt{static_cast<short>(LOWORD(lparam)), static_cast<short>(HIWORD(lparam))};
        ++g_state.mouse_down_count; g_state.mouse_button_down=true; g_state.last_click=pt;
        if (!g_state.stimulus_active) ++g_state.duplicate_clicks;
        else if (!PtInRect(&g_state.click_rect, pt)) ++g_state.wrong_clicks;
        else record_response(received);
        publish_readonly_state();
        return 0;
    }
    case WM_LBUTTONUP:
        if (g_state.config.click_memory) {
            ++g_state.mouse_up_count; g_state.mouse_button_down=false; return 0;
        }
        return DefWindowProcW(hwnd, message, wparam, lparam);
    case WM_KEYDOWN: {
        if (g_state.config.click_memory) return DefWindowProcW(hwnd, message, wparam, lparam);
        ++g_state.wm_keydown_count;
        const unsigned int raw_vk = static_cast<unsigned int>(wparam);
        const unsigned int scan_code =
            (static_cast<unsigned long long>(lparam) >> 16) & 0xFFU;
        const unsigned int effective_vk = effective_keydown_vk(wparam, lparam);
        g_state.last_keydown_vk = raw_vk;
        g_state.last_keydown_scan_code = scan_code;
        g_state.last_effective_keydown_vk = effective_vk;
        if (raw_vk == VK_PROCESSKEY) {
            ++g_state.process_keydown_count;
        }
        const bool repeated = (static_cast<unsigned long long>(lparam) & (1ULL << 30)) != 0;
        if (effective_vk == VK_SPACE) {
            if (repeated) {
                ++g_state.duplicate_space_count;
            } else {
                record_response(qpc_now());
            }
            return 0;
        }
        if (effective_vk == 'A' || effective_vk == 'D') {
            const long long movement_qpc = qpc_now();
            ++g_state.movement_input_count;
            if (g_state.first_movement_input_qpc <= 0) {
                g_state.first_movement_input_qpc = movement_qpc;
            }
            if (g_state.config.arm_on_movement_input && !g_state.measurement_armed) {
                // Tier C black-box synchronization: wait until Koyori has actually
                // entered the ordinary route-control loop, as proven only by a
                // normal A/D input reaching this external window.  VK_PROCESSKEY
                // is normalized from the Win32 scan code so active IMEs do not
                // hide a real movement key from the benchmark host.
                g_state.measurement_armed = true;
                g_state.measurement_armed_qpc = movement_qpc;
                g_state.next_stimulus_qpc =
                    movement_qpc + ms_to_qpc(g_state.config.initial_delay_ms);
            }
            // Keep each route step comfortably above the Blueprint's
            // minimum_progress=2 px.  Successful SPACE responses reset the
            // marker to the same visible start position so the full benchmark
            // window does not depend on cumulative travel distance.
            const int delta = (effective_vk == 'A') ? -12 : 12;
            RECT client{};
            GetClientRect(hwnd, &client);
            // Keep the route alive for Tier C until the benchmark itself ends;
            // the host accepts normal input but does not reveal hidden target state.
            const int client_width = static_cast<int>(client.right - client.left);
            const int max_x = std::max(220, client_width - 360);
            g_state.player_x = std::clamp(g_state.player_x + delta, 80, max_x);
            request_repaint(false);
            return 0;
        }
        break;
    }
    case WM_KEYUP:
        ++g_state.wm_keyup_count;
        g_state.last_keyup_vk = static_cast<unsigned int>(wparam);
        return DefWindowProcW(hwnd, message, wparam, lparam);
    case WM_PAINT:
        paint(hwnd);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_DESTROY:
        RemovePropW(hwnd, L"Koyori.ReadOnly.JsonSnapshot.v1");
        KillTimer(hwnd, kTimerId);
        write_report();
        release_backbuffer();
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcW(hwnd, message, wparam, lparam);
}

}  // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show_command) {
    int argc = 0;
    wchar_t** argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argv != nullptr) {
        g_state.config = parse_config(argc, argv);
        LocalFree(argv);
    }

    if (g_state.config.click_memory) SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc = window_proc;
    wc.hInstance = instance;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hbrBackground = nullptr;
    wc.lpszClassName = kWindowClass;
    if (!RegisterClassExW(&wc)) {
        return 2;
    }

    HWND hwnd = CreateWindowExW(
        0,
        kWindowClass,
        kWindowTitle,
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT,
        CW_USEDEFAULT,
        960,
        600,
        nullptr,
        nullptr,
        instance,
        nullptr);
    if (!hwnd) {
        return 3;
    }
    ShowWindow(hwnd, g_state.config.readonly_fixture ? SW_HIDE : (show_command == SW_HIDE ? SW_SHOWNORMAL : show_command));
    UpdateWindow(hwnd);
    if (!g_state.config.readonly_fixture) SetForegroundWindow(hwnd);

    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    return static_cast<int>(message.wParam);
}
