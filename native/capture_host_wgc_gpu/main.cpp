#include <windows.h>
#include <d3d11_4.h>
#include <dxgi1_6.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>

#include "../gpu_observer_core/gpu_color_observer_core.hpp"

#include <winrt/base.h>
#include <winrt/Windows.Data.Json.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Graphics.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

// The Windows SDK interop headers declare ABI namespaces such as ::Windows,
// while C++/WinRT projects the same APIs under winrt::Windows.  Broad
// `using namespace winrt` / `using namespace Windows` directives therefore
// become ambiguous on current SDKs (for example 10.0.26100).  Keep every
// projected WinRT type explicitly rooted at winrt::Windows instead.
using JsonObject = winrt::Windows::Data::Json::JsonObject;
using JsonArray = winrt::Windows::Data::Json::JsonArray;
using JsonValue = winrt::Windows::Data::Json::JsonValue;
using WinrtInspectable = winrt::Windows::Foundation::IInspectable;
using SizeInt32 = winrt::Windows::Graphics::SizeInt32;
using GraphicsCaptureItem = winrt::Windows::Graphics::Capture::GraphicsCaptureItem;
using Direct3D11CaptureFramePool =
    winrt::Windows::Graphics::Capture::Direct3D11CaptureFramePool;
using GraphicsCaptureSession =
    winrt::Windows::Graphics::Capture::GraphicsCaptureSession;
using DirectXPixelFormat = winrt::Windows::Graphics::DirectX::DirectXPixelFormat;
using IDirect3DDevice =
    winrt::Windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
using IDirect3DSurface =
    winrt::Windows::Graphics::DirectX::Direct3D11::IDirect3DSurface;
using Direct3DDxgiInterfaceAccess =
    ::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess;
using GpuColorObservation = automation_studio::gpu_observer::ColorObservation;
using GpuColorObserverRequest = automation_studio::gpu_observer::ColorObserverRequest;
using GpuColorObserverCore = automation_studio::gpu_observer::ColorObserverCore;

namespace {

constexpr wchar_t kProtocol[] = L"automation_capture_host_wgc_gpu_protocol_v0_1";
constexpr wchar_t kPixelFormat[] = L"B8G8R8A8_UNORM";

using SteadyClock = std::chrono::steady_clock;
using SystemClock = std::chrono::system_clock;

uint64_t duration_us(SteadyClock::duration value) noexcept {
    return static_cast<uint64_t>(std::max<int64_t>(
        0, std::chrono::duration_cast<std::chrono::microseconds>(value).count()));
}

double micros_to_ms(uint64_t value) noexcept {
    return static_cast<double>(value) / 1000.0;
}

void atomic_store_max(std::atomic<uint64_t>& target, uint64_t value) noexcept {
    auto current = target.load(std::memory_order_relaxed);
    while (current < value && !target.compare_exchange_weak(
               current, value, std::memory_order_relaxed, std::memory_order_relaxed)) {
    }
}

struct ProducerAccounting {
    std::atomic<uint64_t> frame_arrived_count{0};
    std::atomic<uint64_t> frame_acquired_count{0};
    std::atomic<uint64_t> frame_publish_count{0};
    std::atomic<uint64_t> frame_acquire_failed_count{0};
    std::atomic<int64_t> last_frame_arrived_steady_ns{0};

    std::atomic<uint64_t> frame_callback_lock_wait_us{0};
    std::atomic<uint64_t> frame_callback_lock_wait_max_us{0};
    std::atomic<uint64_t> frame_callback_lock_hold_us{0};
    std::atomic<uint64_t> frame_callback_lock_hold_max_us{0};
    std::atomic<uint64_t> observer_capture_lock_wait_us{0};
    std::atomic<uint64_t> observer_capture_lock_wait_max_us{0};
    std::atomic<uint64_t> observer_capture_lock_hold_us{0};
    std::atomic<uint64_t> observer_capture_lock_hold_max_us{0};

    std::atomic<uint64_t> surface_build_total_us{0};
    std::atomic<uint64_t> surface_build_total_max_us{0};
    std::atomic<uint64_t> create_texture_us{0};
    std::atomic<uint64_t> create_texture_max_us{0};
    std::atomic<uint64_t> acquire_keyed_mutex_us{0};
    std::atomic<uint64_t> acquire_keyed_mutex_max_us{0};
    std::atomic<uint64_t> copy_resource_submit_us{0};
    std::atomic<uint64_t> copy_resource_submit_max_us{0};
    std::atomic<uint64_t> create_shared_handle_us{0};
    std::atomic<uint64_t> create_shared_handle_max_us{0};
    std::atomic<uint64_t> registry_insert_us{0};
    std::atomic<uint64_t> registry_insert_max_us{0};

    std::atomic<uint64_t> surface_created_count{0};
    std::atomic<uint64_t> surface_destroyed_count{0};
    std::atomic<uint64_t> peak_surface_registry_size{0};
    std::atomic<uint64_t> release_requested_count{0};
    std::atomic<uint64_t> release_completed_count{0};
    std::atomic<uint64_t> release_not_found_count{0};
    std::atomic<uint64_t> release_failed_count{0};
    std::atomic<uint64_t> release_already_released_count{0};
    std::atomic<uint64_t> release_already_expired_count{0};
    std::atomic<uint64_t> release_already_evicted_count{0};
    std::atomic<uint64_t> shared_handle_created_count{0};
    std::atomic<uint64_t> shared_handle_closed_count{0};
    std::atomic<uint64_t> shared_handle_outstanding_peak{0};
    std::atomic<uint64_t> framepool_recreate_count{0};
    std::atomic<int64_t> device_removed_hresult{0};
};

class AtomicDurationRecorder {
public:
    AtomicDurationRecorder(
        std::atomic<uint64_t>& latest,
        std::atomic<uint64_t>& maximum,
        SteadyClock::time_point started = SteadyClock::now()) noexcept
        : m_latest(latest), m_maximum(maximum), m_started(started) {}

    ~AtomicDurationRecorder() noexcept {
        const auto elapsed = duration_us(SteadyClock::now() - m_started);
        m_latest.store(elapsed, std::memory_order_relaxed);
        atomic_store_max(m_maximum, elapsed);
    }

private:
    std::atomic<uint64_t>& m_latest;
    std::atomic<uint64_t>& m_maximum;
    SteadyClock::time_point m_started;
};

std::string utf8(winrt::hstring const& value) { return winrt::to_string(value); }
winrt::hstring hstr(std::string const& value) { return winrt::to_hstring(value); }

std::string guid_string() {
    GUID value{};
    winrt::check_hresult(::CoCreateGuid(&value));
    wchar_t buffer[64]{};
    const int length = ::StringFromGUID2(value, buffer, static_cast<int>(std::size(buffer)));
    if (length <= 1) {
        throw std::runtime_error("StringFromGUID2 failed");
    }
    std::wstring wide(buffer, static_cast<size_t>(length - 1));
    return winrt::to_string(winrt::hstring(wide));
}

std::string luid_string(LUID const& luid) {
    std::ostringstream stream;
    stream << std::hex << std::setfill('0')
           << std::setw(8) << static_cast<uint32_t>(luid.HighPart)
           << ':' << std::setw(8) << static_cast<uint32_t>(luid.LowPart);
    return stream.str();
}

void insert_string(JsonObject& object, wchar_t const* key, std::string const& value) {
    object.Insert(key, JsonValue::CreateStringValue(hstr(value)));
}

void insert_string(JsonObject& object, wchar_t const* key, wchar_t const* value) {
    object.Insert(key, JsonValue::CreateStringValue(value));
}

void insert_number(JsonObject& object, wchar_t const* key, double value) {
    object.Insert(key, JsonValue::CreateNumberValue(value));
}

void insert_bool(JsonObject& object, wchar_t const* key, bool value) {
    object.Insert(key, JsonValue::CreateBooleanValue(value));
}

std::string get_string(JsonObject const& object, wchar_t const* key, std::string const& fallback = {}) {
    try {
        return utf8(object.GetNamedString(key));
    } catch (...) {
        return fallback;
    }
}

double get_number(JsonObject const& object, wchar_t const* key, double fallback = 0.0) {
    try {
        return object.GetNamedNumber(key);
    } catch (...) {
        return fallback;
    }
}

bool get_bool(JsonObject const& object, wchar_t const* key, bool fallback = false) {
    try {
        return object.GetNamedBoolean(key);
    } catch (...) {
        return fallback;
    }
}

JsonObject base_response(std::string const& request_id, bool ok) {
    JsonObject result;
    insert_string(result, L"request_id", request_id);
    insert_bool(result, L"ok", ok);
    insert_string(result, L"protocol", kProtocol);
    return result;
}

JsonObject error_response(
    std::string const& request_id,
    std::string const& code,
    std::string const& detail) {
    auto result = base_response(request_id, false);
    insert_string(result, L"error_code", code);
    insert_string(result, L"error", detail);
    return result;
}

void write_response(JsonObject const& response) {
    std::cout << utf8(response.Stringify()) << '\n';
    std::cout.flush();
}

struct D3DState {
    winrt::com_ptr<ID3D11Device> device;
    winrt::com_ptr<ID3D11DeviceContext> context;
    IDirect3DDevice direct3d_device{nullptr};
    std::string adapter_luid;
};

D3DState create_d3d_state() {
    UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
#if defined(_DEBUG)
    flags |= D3D11_CREATE_DEVICE_DEBUG;
#endif
    D3D_FEATURE_LEVEL requested[] = {
        D3D_FEATURE_LEVEL_11_1,
        D3D_FEATURE_LEVEL_11_0,
    };
    D3D_FEATURE_LEVEL actual{};
    winrt::com_ptr<ID3D11Device> device;
    winrt::com_ptr<ID3D11DeviceContext> context;
    HRESULT hr = ::D3D11CreateDevice(
        nullptr,
        D3D_DRIVER_TYPE_HARDWARE,
        nullptr,
        flags,
        requested,
        static_cast<UINT>(std::size(requested)),
        D3D11_SDK_VERSION,
        device.put(),
        &actual,
        context.put());
    if (FAILED(hr)) {
        hr = ::D3D11CreateDevice(
            nullptr,
            D3D_DRIVER_TYPE_WARP,
            nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            requested,
            static_cast<UINT>(std::size(requested)),
            D3D11_SDK_VERSION,
            device.put(),
            &actual,
            context.put());
    }
    winrt::check_hresult(hr);

    auto dxgi_device = device.as<IDXGIDevice>();
    winrt::com_ptr<IDXGIAdapter> adapter;
    winrt::check_hresult(dxgi_device->GetAdapter(adapter.put()));
    DXGI_ADAPTER_DESC adapter_desc{};
    winrt::check_hresult(adapter->GetDesc(&adapter_desc));

    winrt::com_ptr<::IInspectable> inspectable;
    winrt::check_hresult(::CreateDirect3D11DeviceFromDXGIDevice(dxgi_device.get(), inspectable.put()));

    return D3DState{
        std::move(device),
        std::move(context),
        inspectable.as<IDirect3DDevice>(),
        luid_string(adapter_desc.AdapterLuid),
    };
}

GraphicsCaptureItem create_item_for_window(HWND hwnd) {
    auto interop = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
    GraphicsCaptureItem item{nullptr};
    winrt::check_hresult(interop->CreateForWindow(
        hwnd,
        winrt::guid_of<GraphicsCaptureItem>(),
        winrt::put_abi(item)));
    return item;
}

winrt::com_ptr<ID3D11Texture2D> surface_texture(IDirect3DSurface const& surface) {
    auto access = surface.as<Direct3DDxgiInterfaceAccess>();
    winrt::com_ptr<ID3D11Texture2D> texture;
    winrt::check_hresult(access->GetInterface(__uuidof(ID3D11Texture2D), texture.put_void()));
    return texture;
}

struct SurfaceRecord {
    uint64_t frame_id{0};
    std::string surface_token;
    std::string sync_token;
    int width{0};
    int height{0};
    uint64_t window_generation{1};
    SteadyClock::time_point captured_at{};
    double captured_at_monotonic{0.0};
    SteadyClock::time_point expires_at{};
    double frame_arrived_to_publish_ms{0.0};
    double gpu_copy_submit_ms{0.0};
    uint32_t client_lease_count{0};
    winrt::com_ptr<ID3D11Texture2D> texture;
    winrt::com_ptr<IDXGIKeyedMutex> keyed_mutex;
    HANDLE shared_handle{nullptr};
    std::shared_ptr<ProducerAccounting> accounting;
    bool counted_surface{false};
    bool counted_shared_handle{false};

    SurfaceRecord() = default;
    SurfaceRecord(SurfaceRecord const&) = delete;
    SurfaceRecord& operator=(SurfaceRecord const&) = delete;
    SurfaceRecord(SurfaceRecord&& other) noexcept { move_from(std::move(other)); }
    SurfaceRecord& operator=(SurfaceRecord&& other) noexcept {
        if (this != &other) {
            release_accounted_resources();
            move_from(std::move(other));
        }
        return *this;
    }
    ~SurfaceRecord() { release_accounted_resources(); }

private:
    void move_from(SurfaceRecord&& other) noexcept {
        frame_id = other.frame_id;
        surface_token = std::move(other.surface_token);
        sync_token = std::move(other.sync_token);
        width = other.width;
        height = other.height;
        window_generation = other.window_generation;
        captured_at = other.captured_at;
        captured_at_monotonic = other.captured_at_monotonic;
        expires_at = other.expires_at;
        frame_arrived_to_publish_ms = other.frame_arrived_to_publish_ms;
        gpu_copy_submit_ms = other.gpu_copy_submit_ms;
        client_lease_count = other.client_lease_count;
        texture = std::move(other.texture);
        keyed_mutex = std::move(other.keyed_mutex);
        shared_handle = std::exchange(other.shared_handle, nullptr);
        accounting = std::move(other.accounting);
        counted_surface = std::exchange(other.counted_surface, false);
        counted_shared_handle = std::exchange(other.counted_shared_handle, false);
    }

    void release_accounted_resources() noexcept {
        if (shared_handle) {
            ::CloseHandle(shared_handle);
            shared_handle = nullptr;
            if (accounting && counted_shared_handle) {
                accounting->shared_handle_closed_count.fetch_add(1, std::memory_order_relaxed);
            }
        }
        counted_shared_handle = false;
        keyed_mutex = nullptr;
        texture = nullptr;
        if (accounting && counted_surface) {
            accounting->surface_destroyed_count.fetch_add(1, std::memory_order_relaxed);
        }
        counted_surface = false;
        accounting.reset();
    }
};

struct SurfaceReleaseResult {
    bool released{false};
    bool terminal{false};
    std::string reason{"surface_not_found"};
};

struct SurfaceTerminalRecord {
    std::string reason;
    SteadyClock::time_point recorded_at{};
};

class WgcGpuSession : public std::enable_shared_from_this<WgcGpuSession> {
public:
    WgcGpuSession(
        HWND hwnd,
        bool cursor_capture,
        bool draw_border,
        double surface_ttl_ms,
        size_t max_surfaces)
        : m_hwnd(hwnd),
          m_cursor_capture(cursor_capture),
          m_draw_border(draw_border),
          m_surface_ttl_ms(std::max(50.0, surface_ttl_ms)),
          m_max_surfaces(std::clamp<size_t>(max_surfaces, 2, 64)),
          m_session_id(guid_string()),
          m_accounting(std::make_shared<ProducerAccounting>()),
          m_d3d(create_d3d_state()),
          m_gpu_observer(std::make_unique<GpuColorObserverCore>(
              m_d3d.device.get(), m_d3d.context.get())) {}

    ~WgcGpuSession() { stop(); }

    void start() {
        std::scoped_lock lock(m_mutex);
        if (m_started) {
            return;
        }
        if (!::IsWindow(m_hwnd)) {
            throw std::runtime_error("target HWND is not a live window");
        }
        // Compile the generic color-reduction compute shader before capture starts.
        // This keeps first-observation shader compilation outside the leased
        // surface TTL and makes any shader/toolchain incompatibility fail closed
        // during session admission rather than after a frame is published.
        m_gpu_observer->initialize();
        m_item = create_item_for_window(m_hwnd);
        const auto size = m_item.Size();
        if (size.Width <= 0 || size.Height <= 0) {
            throw std::runtime_error("target window has an invalid capture size");
        }
        m_current_size = size;
        const auto weak_self = weak_from_this();
        m_item_closed_token = m_item.Closed([weak_self](GraphicsCaptureItem const&, WinrtInspectable const&) {
            if (auto self = weak_self.lock()) {
                std::scoped_lock closed_lock(self->m_mutex);
                self->m_closed = true;
                self->m_error_code = "NATIVE_WGC_CAPTURE_ITEM_CLOSED";
                self->m_error_detail = "GraphicsCaptureItem closed";
                self->m_condition.notify_all();
            }
        });
        m_started = true;
    }

    void stop() noexcept {
        std::unique_lock lock(m_mutex);
        if (m_stopped) {
            return;
        }
        m_stopped = true;
        m_closed = true;
        auto frame_pool = std::exchange(m_frame_pool, nullptr);
        auto session = std::exchange(m_session, nullptr);
        auto item = std::exchange(m_item, nullptr);
        m_surfaces.clear();
        m_latest_token.clear();
        m_condition.notify_all();
        lock.unlock();
        try {
            if (frame_pool) {
                frame_pool.FrameArrived(m_frame_arrived_token);
            }
        } catch (...) {
        }
        try {
            if (item) {
                item.Closed(m_item_closed_token);
            }
        } catch (...) {
        }
        try {
            if (session) {
                session.Close();
            }
        } catch (...) {
        }
        try {
            if (frame_pool) {
                frame_pool.Close();
            }
        } catch (...) {
        }
    }

    std::string const& session_id() const noexcept { return m_session_id; }
    std::string const& adapter_luid() const noexcept { return m_d3d.adapter_luid; }
    uint64_t backend_generation() const noexcept { return m_backend_generation; }
    uint64_t device_generation() const noexcept { return m_device_generation; }
    uint64_t window_generation() const noexcept { return m_window_generation; }

    SurfaceRecord snapshot_after(uint64_t after_frame_id, double wait_timeout_ms) {
        const auto deadline = SteadyClock::now() + std::chrono::milliseconds(
            static_cast<int64_t>(std::max(1.0, wait_timeout_ms)));
        {
            std::scoped_lock lock(m_mutex);
            if (!m_error_code.empty()) {
                throw std::runtime_error(m_error_code + ": " + m_error_detail);
            }
            if (m_closed || m_stopped) {
                throw std::runtime_error("NATIVE_WGC_GPU_SESSION_CLOSED");
            }
        }
        // A passive WGC stream does not deliver updates for static windows.
        // Each explicit observation starts one capture on the same bound item
        // and device. This is demand acquisition, not timeout recovery/retry.
        // Old surfaces stay leased; they are never republished or re-timestamped.
        if (m_frame_pool) m_frame_pool.FrameArrived(m_frame_arrived_token);
        if (m_session) m_session.Close();
        if (m_frame_pool) m_frame_pool.Close();
        m_frame_pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            m_d3d.direct3d_device, DirectXPixelFormat::B8G8R8A8UIntNormalized,
            2, m_item.Size());
        const auto weak_self = weak_from_this();
        m_frame_arrived_token = m_frame_pool.FrameArrived(
            [weak_self](Direct3D11CaptureFramePool const& sender, WinrtInspectable const&) {
                if (auto self = weak_self.lock()) self->on_frame_arrived(sender);
            });
        m_session = m_frame_pool.CreateCaptureSession(m_item);
        try { m_session.IsCursorCaptureEnabled(m_cursor_capture); } catch (...) {}
        try { m_session.IsBorderRequired(m_draw_border); } catch (...) {}
        LARGE_INTEGER request_qpc{}, frequency{};
        ::QueryPerformanceCounter(&request_qpc);
        ::QueryPerformanceFrequency(&frequency);
        const double requested_at = static_cast<double>(request_qpc.QuadPart) / frequency.QuadPart;
        m_session.StartCapture();
        std::unique_lock lock(m_mutex);
        const auto fresh_frame = [&] {
            auto found = m_surfaces.find(m_latest_token);
            return m_latest_frame_id > after_frame_id && found != m_surfaces.end()
                && found->second.captured_at_monotonic > requested_at;
        };
        m_condition.wait_until(lock, deadline, [&] {
            return m_closed || m_stopped || fresh_frame() || !m_error_code.empty();
        });
        cleanup_expired_locked();
        if (!m_error_code.empty()) {
            throw std::runtime_error(m_error_code + ": " + m_error_detail);
        }
        if (m_closed || m_stopped) {
            throw std::runtime_error("NATIVE_WGC_GPU_SESSION_CLOSED");
        }
        if (!fresh_frame()) {
            throw std::runtime_error("NATIVE_WGC_GPU_FRAME_TIMEOUT");
        }
        auto found = m_surfaces.find(m_latest_token);
        if (found == m_surfaces.end()) {
            throw std::runtime_error("NATIVE_WGC_GPU_LATEST_SURFACE_MISSING");
        }
        // Pin the exact surface handed to the caller until release_surface or
        // TTL expiry.  Without this lease, a 60/120 Hz WGC producer can evict
        // the token from a four-surface cache during ordinary window identity
        // validation or IPC latency, producing a false
        // SURFACE_NOT_FOUND_OR_EXPIRED failure on the very next observer call.
        ++found->second.client_lease_count;
        auto const& source = found->second;
        SurfaceRecord view;
        view.frame_id = source.frame_id;
        view.surface_token = source.surface_token;
        view.sync_token = source.sync_token;
        view.width = source.width;
        view.height = source.height;
        view.window_generation = source.window_generation;
        view.captured_at = source.captured_at;
        view.captured_at_monotonic = source.captured_at_monotonic;
        view.expires_at = source.expires_at;
        view.frame_arrived_to_publish_ms = source.frame_arrived_to_publish_ms;
        view.gpu_copy_submit_ms = source.gpu_copy_submit_ms;
        return view;
    }

    SurfaceReleaseResult release_surface(std::string const& token) {
        m_accounting->release_requested_count.fetch_add(1, std::memory_order_relaxed);
        try {
            std::scoped_lock lock(m_mutex);
            auto found = m_surfaces.find(token);
            if (found == m_surfaces.end()) {
                auto terminal = m_surface_terminal_records.find(token);
                if (terminal != m_surface_terminal_records.end()) {
                    m_accounting->release_completed_count.fetch_add(1, std::memory_order_relaxed);
                    if (terminal->second.reason == "already_released") {
                        m_accounting->release_already_released_count.fetch_add(1, std::memory_order_relaxed);
                    } else if (terminal->second.reason == "already_expired") {
                        m_accounting->release_already_expired_count.fetch_add(1, std::memory_order_relaxed);
                    } else if (terminal->second.reason == "already_evicted") {
                        m_accounting->release_already_evicted_count.fetch_add(1, std::memory_order_relaxed);
                    }
                    return SurfaceReleaseResult{false, true, terminal->second.reason};
                }
                m_accounting->release_not_found_count.fetch_add(1, std::memory_order_relaxed);
                return SurfaceReleaseResult{false, false, "surface_not_found"};
            }
            if (found->second.client_lease_count > 1) {
                --found->second.client_lease_count;
                m_accounting->release_completed_count.fetch_add(1, std::memory_order_relaxed);
                return SurfaceReleaseResult{true, true, "lease_released_surface_retained"};
            }
            if (m_latest_token == token) {
                m_latest_token.clear();
            }
            m_surfaces.erase(found);
            remember_surface_terminal_locked(token, "already_released");
            m_accounting->release_completed_count.fetch_add(1, std::memory_order_relaxed);
            return SurfaceReleaseResult{true, true, "released"};
        } catch (...) {
            m_accounting->release_failed_count.fetch_add(1, std::memory_order_relaxed);
            throw;
        }
    }

    GpuColorObservation observe_color_region(
        std::string const& token,
        std::string const& observer_type,
        int region_x,
        int region_y,
        int region_width,
        int region_height,
        uint32_t target_r,
        uint32_t target_g,
        uint32_t target_b,
        uint32_t tolerance,
        uint32_t min_pixels,
        bool collect_timing) {
        if (token.empty()) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_TOKEN_MISSING");
        }
        winrt::com_ptr<ID3D11Texture2D> texture;
        winrt::com_ptr<IDXGIKeyedMutex> keyed_mutex;
        uint64_t frame_id = 0;
        uint64_t source_generation = 0;
        {
            std::scoped_lock lock(m_mutex);
            cleanup_expired_locked();
            auto found = m_surfaces.find(token);
            if (found == m_surfaces.end()) {
                throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_NOT_FOUND_OR_EXPIRED");
            }
            auto const& record = found->second;
            if (record.expires_at <= SteadyClock::now()) {
                throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_EXPIRED");
            }
            texture = record.texture;
            keyed_mutex = record.keyed_mutex;
            frame_id = record.frame_id;
            source_generation = record.window_generation;
        }
        if (!texture || !keyed_mutex || !m_gpu_observer) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_INVALID");
        }

        GpuColorObserverRequest request;
        request.observer_type = observer_type;
        request.region_x = region_x;
        request.region_y = region_y;
        request.region_width = region_width;
        request.region_height = region_height;
        request.target_r = target_r;
        request.target_g = target_g;
        request.target_b = target_b;
        request.tolerance = tolerance;
        request.min_pixels = min_pixels;
        request.sync_wait_ms = 25;
        request.sync_acquire_value = 1;
        request.sync_release_value = 1;
        request.collect_timing = collect_timing;

        const auto observer_wait_started = SteadyClock::now();
        std::unique_lock capture_lock(m_capture_mutex);
        const auto observer_wait_us = duration_us(SteadyClock::now() - observer_wait_started);
        m_accounting->observer_capture_lock_wait_us.store(observer_wait_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->observer_capture_lock_wait_max_us, observer_wait_us);
        AtomicDurationRecorder observer_hold(
            m_accounting->observer_capture_lock_hold_us,
            m_accounting->observer_capture_lock_hold_max_us);
        auto observation = m_gpu_observer->observe(
            texture.get(),
            keyed_mutex.get(),
            frame_id,
            source_generation,
            request);
        {
            std::scoped_lock lock(m_mutex);
            ++m_gpu_observer_dispatch_count;
            m_gpu_observer_result_readback_bytes += observation.result_readback_bytes;
        }
        return observation;
    }

    std::vector<GpuColorObservation> observe_color_regions_batch(
        std::string const& token,
        std::vector<GpuColorObserverRequest> const& requests) {
        if (token.empty()) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_TOKEN_MISSING");
        }
        if (requests.empty()) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_BATCH_EMPTY");
        }
        winrt::com_ptr<ID3D11Texture2D> texture;
        winrt::com_ptr<IDXGIKeyedMutex> keyed_mutex;
        uint64_t frame_id = 0;
        uint64_t source_generation = 0;
        {
            std::scoped_lock lock(m_mutex);
            cleanup_expired_locked();
            auto found = m_surfaces.find(token);
            if (found == m_surfaces.end()) {
                throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_NOT_FOUND_OR_EXPIRED");
            }
            auto const& record = found->second;
            if (record.expires_at <= SteadyClock::now()) {
                throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_EXPIRED");
            }
            texture = record.texture;
            keyed_mutex = record.keyed_mutex;
            frame_id = record.frame_id;
            source_generation = record.window_generation;
        }
        if (!texture || !keyed_mutex || !m_gpu_observer) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_INVALID");
        }

        const auto observer_wait_started = SteadyClock::now();
        std::unique_lock capture_lock(m_capture_mutex);
        const auto observer_wait_us = duration_us(SteadyClock::now() - observer_wait_started);
        m_accounting->observer_capture_lock_wait_us.store(observer_wait_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->observer_capture_lock_wait_max_us, observer_wait_us);
        AtomicDurationRecorder observer_hold(
            m_accounting->observer_capture_lock_hold_us,
            m_accounting->observer_capture_lock_hold_max_us);
        auto observations = m_gpu_observer->observe_batch(
            texture.get(), keyed_mutex.get(), frame_id, source_generation, requests);
        uint64_t readback_bytes = 0;
        for (auto const& observation : observations) {
            readback_bytes += observation.result_readback_bytes;
        }
        {
            std::scoped_lock lock(m_mutex);
            m_gpu_observer_dispatch_count += observations.size();
            m_gpu_observer_result_readback_bytes += readback_bytes;
        }
        return observations;
    }

    JsonObject producer_accounting() {
        std::scoped_lock lock(m_mutex);
        return producer_accounting_locked();
    }

    JsonObject status() {
        std::scoped_lock lock(m_mutex);
        cleanup_expired_locked();
        JsonObject result;
        insert_string(result, L"host_session_id", m_session_id);
        insert_bool(result, L"started", m_started);
        insert_bool(result, L"closed", m_closed);
        insert_number(result, L"backend_generation", static_cast<double>(m_backend_generation));
        insert_number(result, L"device_generation", static_cast<double>(m_device_generation));
        insert_number(result, L"window_generation", static_cast<double>(m_window_generation));
        insert_number(result, L"latest_frame_id", static_cast<double>(m_latest_frame_id));
        insert_number(result, L"surface_count", static_cast<double>(m_surfaces.size()));
        size_t leased_surface_count = 0;
        for (auto const& entry : m_surfaces) {
            if (entry.second.client_lease_count > 0) {
                ++leased_surface_count;
            }
        }
        insert_number(result, L"leased_surface_count", static_cast<double>(leased_surface_count));
        insert_number(result, L"dropped_surface_count", static_cast<double>(m_dropped_surface_count));
        insert_number(result, L"expired_surface_count", static_cast<double>(m_expired_surface_count));
        insert_string(result, L"adapter_luid", m_d3d.adapter_luid);
        insert_string(result, L"error_code", m_error_code);
        insert_string(result, L"error_detail", m_error_detail);
        insert_bool(result, L"whole_frame_cpu_readback", false);
        insert_bool(result, L"gpu_to_gpu_copy_only", true);
        insert_bool(result, L"gpu_color_observer", true);
        insert_number(result, L"gpu_observer_dispatch_count", static_cast<double>(m_gpu_observer_dispatch_count));
        insert_number(result, L"gpu_observer_result_readback_bytes", static_cast<double>(m_gpu_observer_result_readback_bytes));
        result.Insert(L"producer_accounting", producer_accounting_locked());
        return result;
    }

private:
    JsonObject producer_accounting_locked() const {
        JsonObject result;
        auto load = [](std::atomic<uint64_t> const& value) {
            return value.load(std::memory_order_relaxed);
        };
        const auto created = load(m_accounting->surface_created_count);
        const auto destroyed = load(m_accounting->surface_destroyed_count);
        const auto handles_created = load(m_accounting->shared_handle_created_count);
        const auto handles_closed = load(m_accounting->shared_handle_closed_count);
        const auto last_arrived_ns = m_accounting->last_frame_arrived_steady_ns.load(std::memory_order_relaxed);
        double last_arrived_age_ms = 0.0;
        if (last_arrived_ns > 0) {
            const auto now_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                SteadyClock::now().time_since_epoch()).count();
            last_arrived_age_ms = std::max(0.0, static_cast<double>(now_ns - last_arrived_ns) / 1'000'000.0);
        }

        insert_number(result, L"frame_arrived_count", static_cast<double>(load(m_accounting->frame_arrived_count)));
        insert_number(result, L"frame_acquired_count", static_cast<double>(load(m_accounting->frame_acquired_count)));
        insert_number(result, L"frame_publish_count", static_cast<double>(load(m_accounting->frame_publish_count)));
        insert_number(result, L"frame_acquire_failed_count", static_cast<double>(load(m_accounting->frame_acquire_failed_count)));
        insert_number(result, L"last_frame_arrived_age_ms", last_arrived_age_ms);

        insert_number(result, L"frame_callback_lock_wait_ms", micros_to_ms(load(m_accounting->frame_callback_lock_wait_us)));
        insert_number(result, L"frame_callback_lock_wait_max_ms", micros_to_ms(load(m_accounting->frame_callback_lock_wait_max_us)));
        insert_number(result, L"frame_callback_lock_hold_ms", micros_to_ms(load(m_accounting->frame_callback_lock_hold_us)));
        insert_number(result, L"frame_callback_lock_hold_max_ms", micros_to_ms(load(m_accounting->frame_callback_lock_hold_max_us)));
        insert_number(result, L"observer_capture_lock_wait_ms", micros_to_ms(load(m_accounting->observer_capture_lock_wait_us)));
        insert_number(result, L"observer_capture_lock_wait_max_ms", micros_to_ms(load(m_accounting->observer_capture_lock_wait_max_us)));
        insert_number(result, L"observer_capture_lock_hold_ms", micros_to_ms(load(m_accounting->observer_capture_lock_hold_us)));
        insert_number(result, L"observer_capture_lock_hold_max_ms", micros_to_ms(load(m_accounting->observer_capture_lock_hold_max_us)));

        insert_number(result, L"surface_build_total_ms", micros_to_ms(load(m_accounting->surface_build_total_us)));
        insert_number(result, L"surface_build_total_max_ms", micros_to_ms(load(m_accounting->surface_build_total_max_us)));
        insert_number(result, L"create_texture_ms", micros_to_ms(load(m_accounting->create_texture_us)));
        insert_number(result, L"create_texture_max_ms", micros_to_ms(load(m_accounting->create_texture_max_us)));
        insert_number(result, L"acquire_keyed_mutex_ms", micros_to_ms(load(m_accounting->acquire_keyed_mutex_us)));
        insert_number(result, L"acquire_keyed_mutex_max_ms", micros_to_ms(load(m_accounting->acquire_keyed_mutex_max_us)));
        insert_number(result, L"copy_resource_submit_ms", micros_to_ms(load(m_accounting->copy_resource_submit_us)));
        insert_number(result, L"copy_resource_submit_max_ms", micros_to_ms(load(m_accounting->copy_resource_submit_max_us)));
        insert_number(result, L"create_shared_handle_ms", micros_to_ms(load(m_accounting->create_shared_handle_us)));
        insert_number(result, L"create_shared_handle_max_ms", micros_to_ms(load(m_accounting->create_shared_handle_max_us)));
        insert_number(result, L"registry_insert_ms", micros_to_ms(load(m_accounting->registry_insert_us)));
        insert_number(result, L"registry_insert_max_ms", micros_to_ms(load(m_accounting->registry_insert_max_us)));

        insert_number(result, L"surface_created_count", static_cast<double>(created));
        insert_number(result, L"surface_destroyed_count", static_cast<double>(destroyed));
        insert_number(result, L"active_surface_registry_size", static_cast<double>(m_surfaces.size()));
        insert_number(result, L"peak_surface_registry_size", static_cast<double>(load(m_accounting->peak_surface_registry_size)));
        insert_number(result, L"release_requested_count", static_cast<double>(load(m_accounting->release_requested_count)));
        insert_number(result, L"release_completed_count", static_cast<double>(load(m_accounting->release_completed_count)));
        insert_number(result, L"release_not_found_count", static_cast<double>(load(m_accounting->release_not_found_count)));
        insert_number(result, L"release_failed_count", static_cast<double>(load(m_accounting->release_failed_count)));
        insert_number(result, L"release_already_released_count", static_cast<double>(load(m_accounting->release_already_released_count)));
        insert_number(result, L"release_already_expired_count", static_cast<double>(load(m_accounting->release_already_expired_count)));
        insert_number(result, L"release_already_evicted_count", static_cast<double>(load(m_accounting->release_already_evicted_count)));
        insert_number(result, L"shared_handle_created_count", static_cast<double>(handles_created));
        insert_number(result, L"shared_handle_closed_count", static_cast<double>(handles_closed));
        insert_number(result, L"shared_handle_outstanding_count", static_cast<double>(handles_created - std::min(handles_created, handles_closed)));
        insert_number(result, L"shared_handle_outstanding_peak", static_cast<double>(load(m_accounting->shared_handle_outstanding_peak)));
        insert_number(result, L"framepool_recreate_count", static_cast<double>(load(m_accounting->framepool_recreate_count)));

        const auto device_removed = m_accounting->device_removed_hresult.load(std::memory_order_relaxed);
        std::ostringstream device_removed_text;
        device_removed_text << "0x" << std::hex << static_cast<uint32_t>(device_removed);
        insert_string(result, L"device_removed_hresult", device_removed_text.str());
        insert_string(result, L"last_native_error", m_error_code.empty() ? m_error_detail : (m_error_code + ": " + m_error_detail));
        insert_bool(result, L"accounting_bounded", true);
        insert_bool(result, L"background_polling", false);
        insert_string(result, L"surface_release_contract", "framelease_bound_idempotent_native_surface_release_v0_1");
        insert_bool(result, L"surface_release_semantics_changed", true);
        return result;
    }

    void remember_surface_terminal_locked(
        std::string const& token,
        std::string const& reason) {
        if (token.empty()) {
            return;
        }
        m_surface_terminal_records[token] = SurfaceTerminalRecord{reason, SteadyClock::now()};
        while (m_surface_terminal_records.size() > m_max_terminal_surface_records) {
            auto oldest = m_surface_terminal_records.end();
            for (auto it = m_surface_terminal_records.begin(); it != m_surface_terminal_records.end(); ++it) {
                if (oldest == m_surface_terminal_records.end() ||
                    it->second.recorded_at < oldest->second.recorded_at) {
                    oldest = it;
                }
            }
            if (oldest == m_surface_terminal_records.end()) {
                break;
            }
            m_surface_terminal_records.erase(oldest);
        }
    }

    void cleanup_expired_locked() {
        const auto now = SteadyClock::now();
        for (auto it = m_surfaces.begin(); it != m_surfaces.end();) {
            if (it->second.expires_at <= now) {
                const auto token = it->first;
                if (m_latest_token == it->first) {
                    m_latest_token.clear();
                }
                it = m_surfaces.erase(it);
                remember_surface_terminal_locked(token, "already_expired");
                ++m_expired_surface_count;
            } else {
                ++it;
            }
        }
    }

    void trim_locked() {
        cleanup_expired_locked();
        while (m_surfaces.size() > m_max_surfaces) {
            auto oldest = m_surfaces.end();
            for (auto it = m_surfaces.begin(); it != m_surfaces.end(); ++it) {
                if (it->second.client_lease_count > 0 || it->first == m_latest_token) {
                    continue;
                }
                if (oldest == m_surfaces.end() ||
                    it->second.frame_id < oldest->second.frame_id) {
                    oldest = it;
                }
            }
            if (oldest == m_surfaces.end()) {
                // All remaining surfaces are either the latest producer frame
                // or explicitly leased by a client.  Do not violate the lease
                // contract to satisfy the soft cache target; TTL expiry is the
                // bounded fail-closed backstop for abandoned leases.
                break;
            }
            const auto token = oldest->first;
            m_surfaces.erase(oldest);
            remember_surface_terminal_locked(token, "already_evicted");
            ++m_dropped_surface_count;
        }
    }

    SurfaceRecord copy_gpu_surface(ID3D11Texture2D* source, SizeInt32 size) {
        const auto build_started = SteadyClock::now();
        D3D11_TEXTURE2D_DESC source_desc{};
        source->GetDesc(&source_desc);
        D3D11_TEXTURE2D_DESC target_desc = source_desc;
        target_desc.Width = static_cast<UINT>(size.Width);
        target_desc.Height = static_cast<UINT>(size.Height);
        target_desc.MipLevels = 1;
        target_desc.ArraySize = 1;
        target_desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        target_desc.SampleDesc.Count = 1;
        target_desc.SampleDesc.Quality = 0;
        target_desc.Usage = D3D11_USAGE_DEFAULT;
        target_desc.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
        target_desc.CPUAccessFlags = 0;
        target_desc.MiscFlags = D3D11_RESOURCE_MISC_SHARED_NTHANDLE | D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX;

        SurfaceRecord record;
        record.accounting = m_accounting;

        auto stage_started = SteadyClock::now();
        winrt::check_hresult(m_d3d.device->CreateTexture2D(&target_desc, nullptr, record.texture.put()));
        auto stage_us = duration_us(SteadyClock::now() - stage_started);
        m_accounting->create_texture_us.store(stage_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->create_texture_max_us, stage_us);
        record.counted_surface = true;
        m_accounting->surface_created_count.fetch_add(1, std::memory_order_relaxed);

        record.keyed_mutex = record.texture.as<IDXGIKeyedMutex>();
        stage_started = SteadyClock::now();
        winrt::check_hresult(record.keyed_mutex->AcquireSync(0, 25));
        stage_us = duration_us(SteadyClock::now() - stage_started);
        m_accounting->acquire_keyed_mutex_us.store(stage_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->acquire_keyed_mutex_max_us, stage_us);

        stage_started = SteadyClock::now();
        m_d3d.context->CopyResource(record.texture.get(), source);
        m_d3d.context->Flush();
        winrt::check_hresult(record.keyed_mutex->ReleaseSync(1));
        stage_us = duration_us(SteadyClock::now() - stage_started);
        m_accounting->copy_resource_submit_us.store(stage_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->copy_resource_submit_max_us, stage_us);
        record.gpu_copy_submit_ms = micros_to_ms(stage_us);

        auto resource = record.texture.as<IDXGIResource1>();
        stage_started = SteadyClock::now();
        winrt::check_hresult(resource->CreateSharedHandle(
            nullptr,
            DXGI_SHARED_RESOURCE_READ,
            nullptr,
            &record.shared_handle));
        stage_us = duration_us(SteadyClock::now() - stage_started);
        m_accounting->create_shared_handle_us.store(stage_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->create_shared_handle_max_us, stage_us);
        record.counted_shared_handle = true;
        const auto handles_created = m_accounting->shared_handle_created_count.fetch_add(
            1, std::memory_order_relaxed) + 1;
        const auto handles_closed = m_accounting->shared_handle_closed_count.load(std::memory_order_relaxed);
        atomic_store_max(
            m_accounting->shared_handle_outstanding_peak,
            handles_created - std::min(handles_created, handles_closed));

        const auto build_us = duration_us(SteadyClock::now() - build_started);
        m_accounting->surface_build_total_us.store(build_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->surface_build_total_max_us, build_us);
        return record;
    }

    void on_frame_arrived(Direct3D11CaptureFramePool const& sender) noexcept {
        const auto callback_arrived = SteadyClock::now();
        m_accounting->frame_arrived_count.fetch_add(1, std::memory_order_relaxed);
        m_accounting->last_frame_arrived_steady_ns.store(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                callback_arrived.time_since_epoch()).count(),
            std::memory_order_relaxed);

        std::unique_lock capture_lock(m_capture_mutex);
        const auto lock_wait_us = duration_us(SteadyClock::now() - callback_arrived);
        m_accounting->frame_callback_lock_wait_us.store(lock_wait_us, std::memory_order_relaxed);
        atomic_store_max(m_accounting->frame_callback_lock_wait_max_us, lock_wait_us);
        AtomicDurationRecorder callback_hold(
            m_accounting->frame_callback_lock_hold_us,
            m_accounting->frame_callback_lock_hold_max_us);
        try {
            auto frame = sender.TryGetNextFrame();
            if (!frame) {
                m_accounting->frame_acquire_failed_count.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            m_accounting->frame_acquired_count.fetch_add(1, std::memory_order_relaxed);
            const auto size = frame.ContentSize();
            if (size.Width <= 0 || size.Height <= 0) {
                m_accounting->frame_acquire_failed_count.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            auto source = surface_texture(frame.Surface());
            auto record = copy_gpu_surface(source.get(), size);
            // SystemRelativeTime is the WGC sample's QPC time, not callback or
            // GPU-copy completion time. Preserve it across IPC and FrameBus.
            record.captured_at_monotonic = frame.SystemRelativeTime().count() / 10000000.0;
            LARGE_INTEGER now_qpc{}, frequency{};
            ::QueryPerformanceCounter(&now_qpc);
            ::QueryPerformanceFrequency(&frequency);
            const auto sample_age = std::chrono::duration<double>(
                static_cast<double>(now_qpc.QuadPart) / frequency.QuadPart - record.captured_at_monotonic);
            record.captured_at = SteadyClock::now()
                - std::chrono::duration_cast<SteadyClock::duration>(sample_age);
            record.expires_at = record.captured_at + std::chrono::milliseconds(
                static_cast<int64_t>(m_surface_ttl_ms));
            record.width = size.Width;
            record.height = size.Height;
            record.surface_token = m_session_id + ":surface:" + std::to_string(m_next_frame_id);
            record.sync_token = m_session_id + ":sync:" + std::to_string(m_next_frame_id);
            record.frame_id = m_next_frame_id++;

            bool recreate = false;
            const auto registry_started = SteadyClock::now();
            {
                std::scoped_lock lock(m_mutex);
                if (m_closed || m_stopped) {
                    return;
                }
                if (size.Width != m_current_size.Width || size.Height != m_current_size.Height) {
                    ++m_window_generation;
                    m_current_size = size;
                    recreate = true;
                }
                record.window_generation = m_window_generation;
                record.frame_arrived_to_publish_ms = std::chrono::duration<double, std::milli>(
                    SteadyClock::now() - callback_arrived).count();
                m_latest_frame_id = record.frame_id;
                const auto surface_token = record.surface_token;
                m_latest_token = surface_token;
                m_surfaces.insert_or_assign(surface_token, std::move(record));
                trim_locked();
                atomic_store_max(m_accounting->peak_surface_registry_size, static_cast<std::uint64_t>(m_surfaces.size()));
                m_accounting->frame_publish_count.fetch_add(1, std::memory_order_relaxed);
                m_condition.notify_all();
            }
            const auto registry_us = duration_us(SteadyClock::now() - registry_started);
            m_accounting->registry_insert_us.store(registry_us, std::memory_order_relaxed);
            atomic_store_max(m_accounting->registry_insert_max_us, registry_us);
            if (recreate) {
                sender.Recreate(
                    m_d3d.direct3d_device,
                    DirectXPixelFormat::B8G8R8A8UIntNormalized,
                    2,
                    size);
                m_accounting->framepool_recreate_count.fetch_add(1, std::memory_order_relaxed);
            }
        } catch (winrt::hresult_error const& exc) {
            m_accounting->frame_acquire_failed_count.fetch_add(1, std::memory_order_relaxed);
            std::scoped_lock lock(m_mutex);
            const HRESULT removed = m_d3d.device->GetDeviceRemovedReason();
            m_accounting->device_removed_hresult.store(removed, std::memory_order_relaxed);
            if (FAILED(removed)) {
                ++m_device_generation;
                ++m_backend_generation;
                m_error_code = "NATIVE_WGC_GPU_DEVICE_LOST";
            } else {
                m_error_code = "NATIVE_WGC_GPU_FRAME_CALLBACK_FAILED";
            }
            m_error_detail = utf8(exc.message());
            m_condition.notify_all();
        } catch (std::exception const& exc) {
            m_accounting->frame_acquire_failed_count.fetch_add(1, std::memory_order_relaxed);
            std::scoped_lock lock(m_mutex);
            m_error_code = "NATIVE_WGC_GPU_FRAME_CALLBACK_FAILED";
            m_error_detail = exc.what();
            m_condition.notify_all();
        } catch (...) {
            m_accounting->frame_acquire_failed_count.fetch_add(1, std::memory_order_relaxed);
            std::scoped_lock lock(m_mutex);
            m_error_code = "NATIVE_WGC_GPU_FRAME_CALLBACK_FAILED";
            m_error_detail = "unknown exception";
            m_condition.notify_all();
        }
    }

    HWND m_hwnd{};
    bool m_cursor_capture{false};
    bool m_draw_border{false};
    double m_surface_ttl_ms{1500.0};
    size_t m_max_surfaces{4};
    std::string m_session_id;
    std::shared_ptr<ProducerAccounting> m_accounting;
    D3DState m_d3d;

    mutable std::mutex m_mutex;
    std::mutex m_capture_mutex;
    std::condition_variable m_condition;
    GraphicsCaptureItem m_item{nullptr};
    Direct3D11CaptureFramePool m_frame_pool{nullptr};
    GraphicsCaptureSession m_session{nullptr};
    winrt::event_token m_frame_arrived_token{};
    winrt::event_token m_item_closed_token{};
    SizeInt32 m_current_size{};
    bool m_started{false};
    bool m_closed{false};
    bool m_stopped{false};
    uint64_t m_next_frame_id{1};
    uint64_t m_latest_frame_id{0};
    uint64_t m_backend_generation{1};
    uint64_t m_device_generation{1};
    uint64_t m_window_generation{1};
    uint64_t m_dropped_surface_count{0};
    uint64_t m_expired_surface_count{0};
    std::string m_latest_token;
    std::map<std::string, SurfaceRecord> m_surfaces;
    size_t m_max_terminal_surface_records{256};
    std::map<std::string, SurfaceTerminalRecord> m_surface_terminal_records;
    std::unique_ptr<GpuColorObserverCore> m_gpu_observer;
    uint64_t m_gpu_observer_dispatch_count{0};
    uint64_t m_gpu_observer_result_readback_bytes{0};
    std::string m_error_code;
    std::string m_error_detail;
};

class HostApplication {
public:
    HostApplication() : m_host_instance_id(guid_string()) {}

    JsonObject handle(JsonObject const& request, bool& shutdown_requested) {
        const auto request_id = get_string(request, L"request_id");
        const auto command = get_string(request, L"command");
        const auto protocol = get_string(request, L"protocol");
        if (request_id.empty()) {
            return error_response("", "NATIVE_CAPTURE_HOST_REQUEST_ID_MISSING", "request_id is required");
        }
        if (command.empty()) {
            return error_response(request_id, "NATIVE_CAPTURE_HOST_COMMAND_MISSING", "command is required");
        }
        if (protocol != utf8(kProtocol)) {
            return error_response(request_id, "NATIVE_CAPTURE_HOST_PROTOCOL_MISMATCH", "protocol mismatch");
        }
        try {
            if (command == "hello") {
                auto result = base_response(request_id, true);
                JsonObject capabilities;
                insert_bool(capabilities, L"wgc_window", true);
                insert_bool(capabilities, L"gpu_surface", true);
                insert_bool(capabilities, L"whole_frame_cpu_readback", false);
                insert_bool(capabilities, L"opaque_surface_tokens", true);
                insert_bool(capabilities, L"producer_accounting_status_only", true);
                insert_bool(capabilities, L"gpu_to_gpu_copy_only", true);
                insert_bool(capabilities, L"python_owns_gpu_resource", false);
                insert_bool(capabilities, L"gpu_color_region_observer", true);
                insert_bool(capabilities, L"gpu_region_coverage_observer", true);
                insert_bool(capabilities, L"gpu_color_observer_batch", true);
                insert_bool(capabilities, L"gpu_observer_timing_opt_in", true);
                insert_bool(capabilities, L"gpu_roi_preprocess", true);
                insert_bool(capabilities, L"scalar_reduction_readback_only", true);
                insert_bool(capabilities, L"backend_neutral_gpu_observer", true);
                insert_string(capabilities, L"gpu_observer_core_contract", automation_studio::gpu_observer::kCoreContract);
                result.Insert(L"capabilities", capabilities);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_string(result, L"host_build", "g5-native-wgc-accounting-status-only-v0_2");
                return result;
            }
            if (command == "start_window") {
                const auto hwnd_value = static_cast<uint64_t>(get_number(request, L"hwnd", 0));
                if (hwnd_value == 0) {
                    return error_response(request_id, "NATIVE_WGC_GPU_HWND_INVALID", "positive HWND required");
                }
                auto next = std::make_shared<WgcGpuSession>(
                    reinterpret_cast<HWND>(static_cast<uintptr_t>(hwnd_value)),
                    get_bool(request, L"cursor_capture", false),
                    get_bool(request, L"draw_border", false),
                    get_number(request, L"surface_ttl_ms", 1500.0),
                    static_cast<size_t>(get_number(request, L"max_host_surfaces", 4.0)));
                next->start();
                if (m_session) {
                    m_session->stop();
                }
                m_session = std::move(next);
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_string(result, L"host_session_id", m_session->session_id());
                insert_number(result, L"backend_generation", static_cast<double>(m_session->backend_generation()));
                insert_number(result, L"device_generation", static_cast<double>(m_session->device_generation()));
                insert_number(result, L"window_generation", static_cast<double>(m_session->window_generation()));
                insert_string(result, L"adapter_luid", m_session->adapter_luid());
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_to_gpu_copy_only", true);
                return result;
            }
            if (command == "next_frame") {
                auto* session = require_session(request);
                const auto after = static_cast<uint64_t>(get_number(request, L"after_frame_id", 0.0));
                const auto wait_ms = get_number(request, L"wait_timeout_ms", 500.0);
                auto frame = session->snapshot_after(after, wait_ms);
                const auto now = SteadyClock::now();
                const double age_ms = std::max(0.0, std::chrono::duration<double, std::milli>(
                    now - frame.captured_at).count());
                const double remaining_ms = std::max(0.0, std::chrono::duration<double, std::milli>(
                    frame.expires_at - now).count());
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_string(result, L"host_session_id", session->session_id());
                insert_number(result, L"frame_id", static_cast<double>(frame.frame_id));
                insert_string(result, L"surface_token", frame.surface_token);
                insert_string(result, L"sync_token", frame.sync_token);
                insert_string(result, L"sync_kind", "keyed_mutex");
                insert_number(result, L"producer_sync_value", 1.0);
                insert_number(result, L"consumer_sync_value", 1.0);
                insert_number(result, L"sync_max_wait_ms", 25.0);
                insert_number(result, L"width", static_cast<double>(frame.width));
                insert_number(result, L"height", static_cast<double>(frame.height));
                insert_string(result, L"pixel_format", kPixelFormat);
                insert_string(result, L"coordinate_space", "window_client");
                insert_number(result, L"frame_age_ms", age_ms);
                insert_number(result, L"captured_at_monotonic", frame.captured_at_monotonic);
                insert_number(result, L"remaining_ttl_ms", remaining_ms);
                insert_number(result, L"backend_generation", static_cast<double>(session->backend_generation()));
                insert_number(result, L"source_generation", 1.0);
                insert_number(result, L"device_generation", static_cast<double>(session->device_generation()));
                insert_number(result, L"window_generation", static_cast<double>(frame.window_generation));
                insert_string(result, L"adapter_luid", session->adapter_luid());
                insert_bool(result, L"cpu_payload_present", false);
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_to_gpu_copy_only", true);
                insert_number(result, L"frame_arrived_to_publish_ms", frame.frame_arrived_to_publish_ms);
                insert_number(result, L"gpu_copy_submit_ms", frame.gpu_copy_submit_ms);
                // Detailed producer accounting is intentionally omitted from the
                // per-frame hot response. Explicit status/stop_session remains the
                // only accounting snapshot boundary.
                return result;
            }
            if (command == "observe_color_regions_batch") {
                auto* session = require_session(request);
                const auto surface_token = get_string(request, L"surface_token");
                JsonArray raw_requests;
                try {
                    raw_requests = request.GetNamedArray(L"requests");
                } catch (...) {
                    throw std::runtime_error("NATIVE_GPU_OBSERVER_BATCH_REQUESTS_REQUIRED");
                }
                if (raw_requests.Size() == 0 || raw_requests.Size() > 512) {
                    throw std::runtime_error("NATIVE_GPU_OBSERVER_BATCH_SIZE_INVALID");
                }
                const bool collect_timing = get_bool(request, L"collect_timing", false);
                std::vector<GpuColorObserverRequest> requests;
                requests.reserve(raw_requests.Size());
                for (uint32_t index = 0; index < raw_requests.Size(); ++index) {
                    auto item = raw_requests.GetObjectAt(index);
                    GpuColorObserverRequest observer_request;
                    observer_request.observer_type = get_string(item, L"observer_type");
                    observer_request.region_x = static_cast<int>(get_number(item, L"region_x", 0.0));
                    observer_request.region_y = static_cast<int>(get_number(item, L"region_y", 0.0));
                    observer_request.region_width = static_cast<int>(get_number(item, L"region_width", 0.0));
                    observer_request.region_height = static_cast<int>(get_number(item, L"region_height", 0.0));
                    observer_request.target_r = static_cast<uint32_t>(std::clamp(get_number(item, L"target_r", 0.0), 0.0, 255.0));
                    observer_request.target_g = static_cast<uint32_t>(std::clamp(get_number(item, L"target_g", 0.0), 0.0, 255.0));
                    observer_request.target_b = static_cast<uint32_t>(std::clamp(get_number(item, L"target_b", 0.0), 0.0, 255.0));
                    observer_request.tolerance = static_cast<uint32_t>(std::clamp(get_number(item, L"tolerance", 12.0), 0.0, 255.0));
                    observer_request.min_pixels = static_cast<uint32_t>(std::max(1.0, get_number(item, L"min_pixels", 1.0)));
                    observer_request.sync_wait_ms = 25;
                    observer_request.sync_acquire_value = 1;
                    observer_request.sync_release_value = 1;
                    observer_request.collect_timing = collect_timing;
                    requests.push_back(observer_request);
                }
                auto observations = session->observe_color_regions_batch(surface_token, requests);
                auto result = base_response(request_id, true);
                insert_string(result, L"host_session_id", session->session_id());
                insert_string(result, L"surface_token", surface_token);
                insert_number(result, L"batch_size", static_cast<double>(observations.size()));
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_roi_executed", true);
                insert_bool(result, L"native_pointer_exposed", false);
                insert_bool(result, L"single_surface_sync_lease", true);
                JsonArray results;
                uint64_t readback_bytes = 0;
                for (size_t index = 0; index < observations.size(); ++index) {
                    auto const& observation = observations[index];
                    JsonObject item;
                    insert_number(item, L"request_index", static_cast<double>(index));
                    insert_string(item, L"observer_type", requests[index].observer_type);
                    insert_number(item, L"frame_id", static_cast<double>(observation.frame_id));
                    insert_number(item, L"window_generation", static_cast<double>(observation.source_generation));
                    insert_bool(item, L"matched", observation.matched);
                    insert_bool(item, L"point_present", observation.point_present);
                    insert_bool(item, L"bbox_present", observation.bbox_present);
                    insert_number(item, L"match_count", static_cast<double>(observation.match_count));
                    insert_number(item, L"sample_count", static_cast<double>(observation.sample_count));
                    if (observation.point_present) {
                        insert_number(item, L"point_x", observation.point_x);
                        insert_number(item, L"point_y", observation.point_y);
                    }
                    if (observation.bbox_present) {
                        insert_number(item, L"bbox_x", static_cast<double>(observation.bbox_x));
                        insert_number(item, L"bbox_y", static_cast<double>(observation.bbox_y));
                        insert_number(item, L"bbox_width", static_cast<double>(observation.bbox_width));
                        insert_number(item, L"bbox_height", static_cast<double>(observation.bbox_height));
                    }
                    insert_number(item, L"confidence", observation.confidence);
                    if (observation.scalar_present) {
                        insert_number(item, L"scalar_value", observation.scalar_value);
                    }
                    insert_string(item, L"reason", observation.reason);
                    insert_number(item, L"result_readback_bytes", static_cast<double>(observation.result_readback_bytes));
                    if (collect_timing) {
                        JsonObject timing;
                        insert_number(timing, L"gpu_setup_ms", observation.gpu_setup_ms);
                        insert_number(timing, L"gpu_dispatch_ms", observation.gpu_dispatch_ms);
                        insert_number(timing, L"gpu_result_readback_ms", observation.gpu_result_readback_ms);
                        insert_number(timing, L"gpu_dispatch_and_readback_ms", observation.gpu_dispatch_and_readback_ms);
                        item.Insert(L"timing_ms", timing);
                    }
                    results.Append(item);
                    readback_bytes += observation.result_readback_bytes;
                }
                result.Insert(L"results", results);
                insert_number(result, L"result_readback_bytes", static_cast<double>(readback_bytes));
                return result;
            }
            if (command == "observe_color_region") {
                auto* session = require_session(request);
                const auto surface_token = get_string(request, L"surface_token");
                const auto observer_type = get_string(request, L"observer_type");
                const bool collect_timing = get_bool(request, L"collect_timing", false);
                auto observation = session->observe_color_region(
                    surface_token,
                    observer_type,
                    static_cast<int>(get_number(request, L"region_x", 0.0)),
                    static_cast<int>(get_number(request, L"region_y", 0.0)),
                    static_cast<int>(get_number(request, L"region_width", 0.0)),
                    static_cast<int>(get_number(request, L"region_height", 0.0)),
                    static_cast<uint32_t>(std::clamp(get_number(request, L"target_r", 0.0), 0.0, 255.0)),
                    static_cast<uint32_t>(std::clamp(get_number(request, L"target_g", 0.0), 0.0, 255.0)),
                    static_cast<uint32_t>(std::clamp(get_number(request, L"target_b", 0.0), 0.0, 255.0)),
                    static_cast<uint32_t>(std::clamp(get_number(request, L"tolerance", 12.0), 0.0, 255.0)),
                    static_cast<uint32_t>(std::max(1.0, get_number(request, L"min_pixels", 1.0))),
                    collect_timing);
                auto result = base_response(request_id, true);
                insert_string(result, L"host_session_id", session->session_id());
                insert_string(result, L"surface_token", surface_token);
                insert_string(result, L"observer_type", observer_type);
                insert_number(result, L"frame_id", static_cast<double>(observation.frame_id));
                insert_number(result, L"window_generation", static_cast<double>(observation.source_generation));
                insert_bool(result, L"matched", observation.matched);
                insert_bool(result, L"point_present", observation.point_present);
                insert_bool(result, L"bbox_present", observation.bbox_present);
                insert_number(result, L"match_count", static_cast<double>(observation.match_count));
                insert_number(result, L"sample_count", static_cast<double>(observation.sample_count));
                if (observation.point_present) {
                    insert_number(result, L"point_x", observation.point_x);
                    insert_number(result, L"point_y", observation.point_y);
                }
                if (observation.bbox_present) {
                    insert_number(result, L"bbox_x", static_cast<double>(observation.bbox_x));
                    insert_number(result, L"bbox_y", static_cast<double>(observation.bbox_y));
                    insert_number(result, L"bbox_width", static_cast<double>(observation.bbox_width));
                    insert_number(result, L"bbox_height", static_cast<double>(observation.bbox_height));
                }
                insert_number(result, L"confidence", observation.confidence);
                if (observation.scalar_present) {
                    insert_number(result, L"scalar_value", observation.scalar_value);
                }
                insert_string(result, L"reason", observation.reason);
                insert_number(result, L"result_readback_bytes", static_cast<double>(observation.result_readback_bytes));
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_roi_executed", true);
                insert_bool(result, L"native_pointer_exposed", false);
                if (collect_timing) {
                    JsonObject timing;
                    insert_number(timing, L"gpu_setup_ms", observation.gpu_setup_ms);
                    insert_number(timing, L"gpu_dispatch_ms", observation.gpu_dispatch_ms);
                    insert_number(timing, L"gpu_result_readback_ms", observation.gpu_result_readback_ms);
                    insert_number(timing, L"gpu_dispatch_and_readback_ms", observation.gpu_dispatch_and_readback_ms);
                    result.Insert(L"timing_ms", timing);
                }
                return result;
            }
            if (command == "release_surface") {
                auto* session = require_session(request);
                const auto token = get_string(request, L"surface_token");
                const auto release = token.empty()
                    ? SurfaceReleaseResult{false, false, "surface_token_missing"}
                    : session->release_surface(token);
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_string(result, L"host_session_id", session->session_id());
                insert_bool(result, L"released", release.released);
                insert_bool(result, L"terminal", release.terminal);
                insert_string(result, L"reason", release.reason);
                // Keep release acknowledgement minimal. Full producer accounting
                // is available only from explicit status/stop_session snapshots.
                return result;
            }
            if (command == "status") {
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                if (m_session) {
                    result.Insert(L"session", m_session->status());
                } else {
                    insert_bool(result, L"session_active", false);
                }
                return result;
            }
            if (command == "stop_session") {
                JsonObject final_session;
                bool final_session_present = false;
                if (m_session) {
                    validate_session_id(request, *m_session);
                    m_session->stop();
                    final_session = m_session->status();
                    final_session_present = true;
                    m_session.reset();
                }
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_bool(result, L"stopped", true);
                if (final_session_present) {
                    result.Insert(L"final_session", final_session);
                }
                return result;
            }
            if (command == "shutdown") {
                JsonObject final_session;
                bool final_session_present = false;
                if (m_session) {
                    m_session->stop();
                    final_session = m_session->status();
                    final_session_present = true;
                    m_session.reset();
                }
                shutdown_requested = true;
                auto result = base_response(request_id, true);
                insert_string(result, L"host_instance_id", m_host_instance_id);
                insert_bool(result, L"shutdown", true);
                if (final_session_present) {
                    result.Insert(L"final_session", final_session);
                }
                return result;
            }
            return error_response(request_id, "NATIVE_CAPTURE_HOST_COMMAND_UNKNOWN", command);
        } catch (winrt::hresult_error const& exc) {
            std::ostringstream detail;
            detail << "HRESULT=0x" << std::hex << static_cast<uint32_t>(exc.code().value)
                   << "; " << utf8(exc.message());
            return error_response(request_id, "NATIVE_CAPTURE_HOST_HRESULT", detail.str());
        } catch (std::exception const& exc) {
            return error_response(request_id, classify_error(exc.what()), exc.what());
        } catch (...) {
            return error_response(request_id, "NATIVE_CAPTURE_HOST_UNKNOWN_FAILURE", "unknown exception");
        }
    }

private:
    static std::string classify_error(std::string const& detail) {
        if (detail.find("TIMEOUT") != std::string::npos) {
            return "NATIVE_WGC_GPU_FRAME_TIMEOUT";
        }
        if (detail.find("DEVICE_LOST") != std::string::npos) {
            return "NATIVE_WGC_GPU_DEVICE_LOST";
        }
        if (detail.find("SESSION_CLOSED") != std::string::npos || detail.find("CAPTURE_ITEM_CLOSED") != std::string::npos) {
            return "NATIVE_WGC_GPU_SESSION_CLOSED";
        }
        if (detail.find("GPU_OBSERVER") != std::string::npos) {
            return "NATIVE_GPU_OBSERVER_FAILED";
        }
        return "NATIVE_CAPTURE_HOST_COMMAND_FAILED";
    }

    static void validate_session_id(JsonObject const& request, WgcGpuSession const& session) {
        const auto supplied = get_string(request, L"host_session_id");
        if (supplied != session.session_id()) {
            throw std::runtime_error("NATIVE_WGC_GPU_SESSION_ID_MISMATCH");
        }
    }

    WgcGpuSession* require_session(JsonObject const& request) {
        if (!m_session) {
            throw std::runtime_error("NATIVE_WGC_GPU_SESSION_MISSING");
        }
        validate_session_id(request, *m_session);
        return m_session.get();
    }

    std::string m_host_instance_id;
    std::shared_ptr<WgcGpuSession> m_session;
};

} // namespace

int wmain(int argc, wchar_t** argv) {
    bool stdio_json = false;
    for (int index = 1; index < argc; ++index) {
        if (std::wstring_view(argv[index]) == L"--stdio-json") {
            stdio_json = true;
        }
    }
    if (!stdio_json) {
        std::cerr << "usage: automation_capture_host_wgc_gpu.exe --stdio-json\n";
        return 2;
    }

    try {
        winrt::init_apartment(winrt::apartment_type::multi_threaded);
        struct ApartmentGuard {
            ~ApartmentGuard() noexcept { winrt::uninit_apartment(); }
        } apartment_guard;
        HostApplication application;
        bool shutdown_requested = false;
        std::string line;
        while (!shutdown_requested && std::getline(std::cin, line)) {
            if (line.empty()) {
                continue;
            }
            try {
                auto request = JsonObject::Parse(hstr(line));
                write_response(application.handle(request, shutdown_requested));
            } catch (winrt::hresult_error const& exc) {
                write_response(error_response(
                    "",
                    "NATIVE_CAPTURE_HOST_PROTOCOL_INVALID_JSON",
                    utf8(exc.message())));
            } catch (std::exception const& exc) {
                write_response(error_response(
                    "",
                    "NATIVE_CAPTURE_HOST_PROTOCOL_FAILURE",
                    exc.what()));
            }
        }
        return 0;
    } catch (winrt::hresult_error const& exc) {
        std::cerr << "fatal HRESULT: " << utf8(exc.message()) << '\n';
        return 3;
    } catch (std::exception const& exc) {
        std::cerr << "fatal: " << exc.what() << '\n';
        return 4;
    }
}
