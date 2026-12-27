#include <windows.h>
#include <d3d11_4.h>
#include <dxgi1_6.h>

#include "../gpu_observer_core/gpu_color_observer_core.hpp"

#include <winrt/base.h>
#include <winrt/Windows.Data.Json.h>
#include <winrt/Windows.Foundation.Collections.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

using JsonArray = winrt::Windows::Data::Json::JsonArray;
using JsonObject = winrt::Windows::Data::Json::JsonObject;
using JsonValue = winrt::Windows::Data::Json::JsonValue;
using GpuColorObservation = automation_studio::gpu_observer::ColorObservation;
using GpuColorObserverRequest = automation_studio::gpu_observer::ColorObserverRequest;
using GpuColorObserverCore = automation_studio::gpu_observer::ColorObserverCore;

namespace {

constexpr wchar_t kProtocol[] = L"automation_capture_host_dxgi_gpu_protocol_v0_1";
constexpr wchar_t kPixelFormat[] = L"B8G8R8A8_UNORM";
using SteadyClock = std::chrono::steady_clock;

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
    return winrt::to_string(winrt::hstring(std::wstring(buffer, static_cast<size_t>(length - 1))));
}

std::string luid_string(LUID const& luid) {
    std::ostringstream stream;
    stream << std::hex << std::setfill('0')
           << std::setw(8) << static_cast<uint32_t>(luid.HighPart)
           << ':' << std::setw(8) << static_cast<uint32_t>(luid.LowPart);
    return stream.str();
}

std::string narrow_wide(wchar_t const* text) {
    return winrt::to_string(winrt::hstring(text ? text : L""));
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
    try { return utf8(object.GetNamedString(key)); } catch (...) { return fallback; }
}
double get_number(JsonObject const& object, wchar_t const* key, double fallback = 0.0) {
    try { return object.GetNamedNumber(key); } catch (...) { return fallback; }
}
bool get_bool(JsonObject const& object, wchar_t const* key, bool fallback = false) {
    try { return object.GetNamedBoolean(key); } catch (...) { return fallback; }
}

JsonObject base_response(std::string const& request_id, bool ok) {
    JsonObject result;
    insert_string(result, L"request_id", request_id);
    insert_bool(result, L"ok", ok);
    insert_string(result, L"protocol", kProtocol);
    return result;
}
JsonObject error_response(std::string const& request_id, std::string const& code, std::string const& detail) {
    auto result = base_response(request_id, false);
    insert_string(result, L"error_code", code);
    insert_string(result, L"error", detail);
    return result;
}
void write_response(JsonObject const& response) {
    std::cout << utf8(response.Stringify()) << '\n';
    std::cout.flush();
}

struct OutputInfo {
    uint32_t global_index{0};
    uint32_t adapter_index{0};
    uint32_t output_index{0};
    winrt::com_ptr<IDXGIAdapter1> adapter;
    winrt::com_ptr<IDXGIOutput> output;
    DXGI_ADAPTER_DESC1 adapter_desc{};
    DXGI_OUTPUT_DESC output_desc{};
};

std::vector<OutputInfo> enumerate_outputs() {
    winrt::com_ptr<IDXGIFactory1> factory;
    winrt::check_hresult(::CreateDXGIFactory1(__uuidof(IDXGIFactory1), factory.put_void()));
    std::vector<OutputInfo> result;
    uint32_t global_index = 0;
    for (UINT adapter_index = 0;; ++adapter_index) {
        winrt::com_ptr<IDXGIAdapter1> adapter;
        const HRESULT adapter_hr = factory->EnumAdapters1(adapter_index, adapter.put());
        if (adapter_hr == DXGI_ERROR_NOT_FOUND) break;
        winrt::check_hresult(adapter_hr);
        DXGI_ADAPTER_DESC1 adapter_desc{};
        winrt::check_hresult(adapter->GetDesc1(&adapter_desc));
        for (UINT output_index = 0;; ++output_index) {
            winrt::com_ptr<IDXGIOutput> output;
            const HRESULT output_hr = adapter->EnumOutputs(output_index, output.put());
            if (output_hr == DXGI_ERROR_NOT_FOUND) break;
            winrt::check_hresult(output_hr);
            DXGI_OUTPUT_DESC output_desc{};
            winrt::check_hresult(output->GetDesc(&output_desc));
            if (!output_desc.AttachedToDesktop) continue;
            result.push_back(OutputInfo{
                global_index++, adapter_index, output_index,
                adapter, output, adapter_desc, output_desc,
            });
        }
    }
    return result;
}

struct SurfaceRecord {
    uint64_t frame_id{0};
    std::string surface_token;
    std::string sync_token;
    int width{0};
    int height{0};
    SteadyClock::time_point captured_at{};
    SteadyClock::time_point expires_at{};
    double acquire_wait_ms{0.0};
    double gpu_copy_submit_ms{0.0};
    uint32_t dirty_rect_count{0};
    uint32_t move_rect_count{0};
    uint32_t dirty_rect_bytes{0};
    uint32_t move_rect_bytes{0};
    uint64_t accumulated_frames{0};
    uint64_t last_present_time{0};
    uint64_t last_mouse_update_time{0};
    winrt::com_ptr<ID3D11Texture2D> texture;
    winrt::com_ptr<IDXGIKeyedMutex> keyed_mutex;
    HANDLE shared_handle{nullptr};

    SurfaceRecord() = default;
    SurfaceRecord(SurfaceRecord const&) = delete;
    SurfaceRecord& operator=(SurfaceRecord const&) = delete;
    SurfaceRecord(SurfaceRecord&& other) noexcept
        : frame_id(other.frame_id),
          surface_token(std::move(other.surface_token)),
          sync_token(std::move(other.sync_token)),
          width(other.width), height(other.height),
          captured_at(other.captured_at), expires_at(other.expires_at),
          acquire_wait_ms(other.acquire_wait_ms),
          gpu_copy_submit_ms(other.gpu_copy_submit_ms),
          dirty_rect_count(other.dirty_rect_count), move_rect_count(other.move_rect_count),
          dirty_rect_bytes(other.dirty_rect_bytes), move_rect_bytes(other.move_rect_bytes),
          accumulated_frames(other.accumulated_frames),
          last_present_time(other.last_present_time),
          last_mouse_update_time(other.last_mouse_update_time),
          texture(std::move(other.texture)), keyed_mutex(std::move(other.keyed_mutex)),
          shared_handle(std::exchange(other.shared_handle, nullptr)) {}
    SurfaceRecord& operator=(SurfaceRecord&& other) noexcept {
        if (this != &other) {
            if (shared_handle) ::CloseHandle(shared_handle);
            frame_id = other.frame_id;
            surface_token = std::move(other.surface_token);
            sync_token = std::move(other.sync_token);
            width = other.width;
            height = other.height;
            captured_at = other.captured_at;
            expires_at = other.expires_at;
            acquire_wait_ms = other.acquire_wait_ms;
            gpu_copy_submit_ms = other.gpu_copy_submit_ms;
            dirty_rect_count = other.dirty_rect_count;
            move_rect_count = other.move_rect_count;
            dirty_rect_bytes = other.dirty_rect_bytes;
            move_rect_bytes = other.move_rect_bytes;
            accumulated_frames = other.accumulated_frames;
            last_present_time = other.last_present_time;
            last_mouse_update_time = other.last_mouse_update_time;
            texture = std::move(other.texture);
            keyed_mutex = std::move(other.keyed_mutex);
            shared_handle = std::exchange(other.shared_handle, nullptr);
        }
        return *this;
    }
    ~SurfaceRecord() { if (shared_handle) ::CloseHandle(shared_handle); }
};

struct AcquiredFrameGuard {
    IDXGIOutputDuplication* duplication{nullptr};
    bool acquired{false};
    ~AcquiredFrameGuard() noexcept {
        if (duplication && acquired) (void)duplication->ReleaseFrame();
    }
};

class DxgiError final : public std::runtime_error {
public:
    DxgiError(std::string code, std::string detail)
        : std::runtime_error(detail), code_(std::move(code)) {}
    std::string const& code() const noexcept { return code_; }
private:
    std::string code_;
};

class DxgiGpuSession {
public:
    DxgiGpuSession(uint32_t global_output_index, double surface_ttl_ms, size_t max_surfaces)
        : m_output_index(global_output_index),
          m_surface_ttl_ms(std::max(50.0, surface_ttl_ms)),
          m_max_surfaces(std::clamp<size_t>(max_surfaces, 2, 64)),
          m_session_id(guid_string()) {
        auto outputs = enumerate_outputs();
        auto found = std::find_if(outputs.begin(), outputs.end(), [global_output_index](OutputInfo const& item) {
            return item.global_index == global_output_index;
        });
        if (found == outputs.end()) {
            throw DxgiError("NATIVE_DXGI_OUTPUT_NOT_FOUND", "requested output_index is not attached to the desktop");
        }
        m_output = *found;
        create_device_and_duplication();
        m_gpu_observer = std::make_unique<GpuColorObserverCore>(
            m_device.get(), m_context.get());
        m_gpu_observer->initialize();
    }

    ~DxgiGpuSession() { stop(); }

    std::string const& session_id() const noexcept { return m_session_id; }
    std::string const& adapter_luid() const noexcept { return m_adapter_luid; }
    uint64_t backend_generation() const noexcept { return m_backend_generation; }
    uint64_t device_generation() const noexcept { return m_device_generation; }
    uint32_t output_index() const noexcept { return m_output_index; }
    RECT desktop_rect() const noexcept { return m_output.output_desc.DesktopCoordinates; }

    SurfaceRecord snapshot(double wait_timeout_ms) {
        std::scoped_lock lock(m_mutex);
        if (m_stopped || !m_duplication) {
            throw DxgiError("NATIVE_DXGI_SESSION_CLOSED", "DXGI output session is closed");
        }
        cleanup_expired_locked();

        DXGI_OUTDUPL_FRAME_INFO info{};
        winrt::com_ptr<IDXGIResource> desktop_resource;
        const auto acquire_started = SteadyClock::now();
        const UINT wait_ms = static_cast<UINT>(std::clamp(wait_timeout_ms, 1.0, 60000.0));
        const HRESULT acquire_hr = m_duplication->AcquireNextFrame(wait_ms, &info, desktop_resource.put());
        const double acquire_wait_ms = std::chrono::duration<double, std::milli>(
            SteadyClock::now() - acquire_started).count();
        if (acquire_hr == DXGI_ERROR_WAIT_TIMEOUT) {
            throw DxgiError("NATIVE_DXGI_ACQUIRE_TIMEOUT", "AcquireNextFrame timed out without a desktop update");
        }
        if (acquire_hr == DXGI_ERROR_ACCESS_LOST) {
            ++m_backend_generation;
            throw DxgiError("NATIVE_DXGI_ACCESS_LOST", "DXGI output duplication access was lost");
        }
        if (acquire_hr == DXGI_ERROR_DEVICE_REMOVED || acquire_hr == DXGI_ERROR_DEVICE_RESET || acquire_hr == DXGI_ERROR_DEVICE_HUNG) {
            ++m_device_generation;
            throw DxgiError("NATIVE_DXGI_DEVICE_LOST", "D3D11 device was removed, reset, or hung");
        }
        winrt::check_hresult(acquire_hr);
        AcquiredFrameGuard frame_guard{m_duplication.get(), true};

        auto source_texture = desktop_resource.as<ID3D11Texture2D>();
        D3D11_TEXTURE2D_DESC source_desc{};
        source_texture->GetDesc(&source_desc);
        if (source_desc.Width == 0 || source_desc.Height == 0) {
            throw DxgiError("NATIVE_DXGI_FRAME_SIZE_INVALID", "duplicated desktop texture has invalid dimensions");
        }

        SurfaceRecord record;
        record.frame_id = ++m_latest_frame_id;
        record.surface_token = guid_string();
        record.sync_token = guid_string();
        record.width = static_cast<int>(source_desc.Width);
        record.height = static_cast<int>(source_desc.Height);
        record.captured_at = SteadyClock::now();
        record.expires_at = record.captured_at + std::chrono::duration_cast<SteadyClock::duration>(
            std::chrono::duration<double, std::milli>(m_surface_ttl_ms));
        record.acquire_wait_ms = acquire_wait_ms;
        record.accumulated_frames = info.AccumulatedFrames;
        record.last_present_time = static_cast<uint64_t>(info.LastPresentTime.QuadPart);
        record.last_mouse_update_time = static_cast<uint64_t>(info.LastMouseUpdateTime.QuadPart);

        collect_frame_metadata(record, info.TotalMetadataBufferSize);

        D3D11_TEXTURE2D_DESC target_desc{};
        target_desc.Width = source_desc.Width;
        target_desc.Height = source_desc.Height;
        target_desc.MipLevels = 1;
        target_desc.ArraySize = 1;
        target_desc.Format = source_desc.Format;
        target_desc.SampleDesc.Count = 1;
        target_desc.Usage = D3D11_USAGE_DEFAULT;
        target_desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
        target_desc.CPUAccessFlags = 0;
        target_desc.MiscFlags = D3D11_RESOURCE_MISC_SHARED_NTHANDLE |
            D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX;
        winrt::check_hresult(m_device->CreateTexture2D(&target_desc, nullptr, record.texture.put()));
        record.keyed_mutex = record.texture.as<IDXGIKeyedMutex>();
        winrt::check_hresult(record.keyed_mutex->AcquireSync(0, 25));
        const auto copy_started = SteadyClock::now();
        m_context->CopyResource(record.texture.get(), source_texture.get());
        m_context->Flush();
        record.gpu_copy_submit_ms = std::chrono::duration<double, std::milli>(
            SteadyClock::now() - copy_started).count();
        winrt::check_hresult(record.keyed_mutex->ReleaseSync(1));

        auto resource = record.texture.as<IDXGIResource1>();
        winrt::check_hresult(resource->CreateSharedHandle(
            nullptr,
            DXGI_SHARED_RESOURCE_READ,
            nullptr,
            &record.shared_handle));

        const std::string token = record.surface_token;
        m_surfaces.emplace(token, std::move(record));
        m_latest_token = token;
        trim_locked();
        return surface_view_locked(token);
    }

    bool release_surface(std::string const& token) {
        std::scoped_lock lock(m_mutex);
        if (token.empty()) return false;
        const auto erased = m_surfaces.erase(token);
        if (m_latest_token == token) m_latest_token.clear();
        return erased > 0;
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
        std::scoped_lock lock(m_mutex);
        if (m_stopped || !m_gpu_observer) {
            throw DxgiError("NATIVE_DXGI_SESSION_CLOSED", "DXGI output session is closed");
        }
        cleanup_expired_locked();
        if (token.empty()) {
            throw DxgiError(
                "NATIVE_GPU_OBSERVER_SURFACE_TOKEN_MISSING",
                "surface_token is required");
        }
        if (token != m_latest_token) {
            throw DxgiError(
                "NATIVE_GPU_OBSERVER_SURFACE_NOT_CURRENT",
                "only the latest leased DXGI surface may be observed");
        }
        auto found = m_surfaces.find(token);
        if (found == m_surfaces.end()) {
            throw DxgiError(
                "NATIVE_GPU_OBSERVER_SURFACE_NOT_FOUND_OR_EXPIRED",
                "surface token is missing or expired");
        }
        auto& record = found->second;
        if (record.expires_at <= SteadyClock::now()) {
            throw DxgiError(
                "NATIVE_GPU_OBSERVER_SURFACE_EXPIRED",
                "surface token expired before observation");
        }
        if (!record.texture || !record.keyed_mutex) {
            throw DxgiError(
                "NATIVE_GPU_OBSERVER_SURFACE_INVALID",
                "DXGI surface does not own a valid D3D11 texture and keyed mutex");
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

        auto observation = m_gpu_observer->observe(
            record.texture.get(),
            record.keyed_mutex.get(),
            record.frame_id,
            1,
            request);
        ++m_gpu_observer_dispatch_count;
        m_gpu_observer_result_readback_bytes += observation.result_readback_bytes;
        return observation;
    }

    JsonObject status() {
        std::scoped_lock lock(m_mutex);
        cleanup_expired_locked();
        JsonObject result;
        insert_string(result, L"host_session_id", m_session_id);
        insert_bool(result, L"started", !m_stopped);
        insert_bool(result, L"closed", m_stopped);
        insert_number(result, L"backend_generation", static_cast<double>(m_backend_generation));
        insert_number(result, L"device_generation", static_cast<double>(m_device_generation));
        insert_number(result, L"latest_frame_id", static_cast<double>(m_latest_frame_id));
        insert_number(result, L"surface_count", static_cast<double>(m_surfaces.size()));
        insert_number(result, L"dropped_surface_count", static_cast<double>(m_dropped_surface_count));
        insert_number(result, L"expired_surface_count", static_cast<double>(m_expired_surface_count));
        insert_number(result, L"acquire_timeout_count", static_cast<double>(m_acquire_timeout_count));
        insert_number(result, L"access_lost_count", static_cast<double>(m_access_lost_count));
        insert_number(result, L"output_index", static_cast<double>(m_output_index));
        insert_string(result, L"adapter_luid", m_adapter_luid);
        insert_bool(result, L"whole_frame_cpu_readback", false);
        insert_bool(result, L"gpu_to_gpu_copy_only", true);
        insert_bool(result, L"gpu_color_observer", true);
        insert_number(result, L"gpu_observer_dispatch_count", static_cast<double>(m_gpu_observer_dispatch_count));
        insert_number(result, L"gpu_observer_result_readback_bytes", static_cast<double>(m_gpu_observer_result_readback_bytes));
        insert_bool(result, L"dirty_rects_available", true);
        insert_bool(result, L"move_rects_available", true);
        return result;
    }

    void note_error(std::string const& code) noexcept {
        if (code == "NATIVE_DXGI_ACQUIRE_TIMEOUT") ++m_acquire_timeout_count;
        if (code == "NATIVE_DXGI_ACCESS_LOST") ++m_access_lost_count;
    }

    void stop() noexcept {
        std::scoped_lock lock(m_mutex);
        if (m_stopped) return;
        m_stopped = true;
        m_surfaces.clear();
        m_latest_token.clear();
        m_duplication = nullptr;
        m_gpu_observer.reset();
        m_context = nullptr;
        m_device = nullptr;
    }

private:
    void create_device_and_duplication() {
        UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
        D3D_FEATURE_LEVEL requested[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
        D3D_FEATURE_LEVEL actual{};
        winrt::check_hresult(::D3D11CreateDevice(
            m_output.adapter.get(),
            D3D_DRIVER_TYPE_UNKNOWN,
            nullptr,
            flags,
            requested,
            static_cast<UINT>(std::size(requested)),
            D3D11_SDK_VERSION,
            m_device.put(),
            &actual,
            m_context.put()));
        auto output1 = m_output.output.as<IDXGIOutput1>();
        const HRESULT duplicate_hr = output1->DuplicateOutput(m_device.get(), m_duplication.put());
        if (duplicate_hr == DXGI_ERROR_NOT_CURRENTLY_AVAILABLE) {
            throw DxgiError("NATIVE_DXGI_DUPLICATION_LIMIT_REACHED", "maximum concurrent desktop duplication sessions reached");
        }
        if (duplicate_hr == E_ACCESSDENIED) {
            throw DxgiError("NATIVE_DXGI_ACCESS_DENIED", "desktop duplication is unavailable on the secure desktop");
        }
        winrt::check_hresult(duplicate_hr);
        m_adapter_luid = luid_string(m_output.adapter_desc.AdapterLuid);
    }

    void collect_frame_metadata(SurfaceRecord& record, UINT total_metadata_buffer_size) {
        if (total_metadata_buffer_size == 0) {
            return;
        }

        // DXGI_OUTDUPL_FRAME_INFO::TotalMetadataBufferSize is the authoritative
        // upper bound for dirty-rect and move-rect metadata belonging to the
        // currently acquired frame.  Some drivers reject the size-probe pattern
        // (buffer size 0 + nullptr) with E_INVALIDARG, so always provide a real
        // buffer when metadata is present.
        std::vector<uint8_t> metadata(total_metadata_buffer_size);

        UINT dirty_bytes = 0;
        HRESULT hr = m_duplication->GetFrameDirtyRects(
            total_metadata_buffer_size,
            reinterpret_cast<RECT*>(metadata.data()),
            &dirty_bytes);
        winrt::check_hresult(hr);
        if (dirty_bytes > total_metadata_buffer_size || dirty_bytes % sizeof(RECT) != 0) {
            throw DxgiError(
                "NATIVE_DXGI_DIRTY_METADATA_INVALID",
                "dirty-rect metadata exceeded the acquired frame metadata buffer");
        }
        record.dirty_rect_bytes = dirty_bytes;
        record.dirty_rect_count = dirty_bytes / static_cast<uint32_t>(sizeof(RECT));

        const UINT remaining_bytes = total_metadata_buffer_size - dirty_bytes;
        if (remaining_bytes == 0) {
            return;
        }

        UINT move_bytes = 0;
        auto* move_buffer = reinterpret_cast<DXGI_OUTDUPL_MOVE_RECT*>(
            metadata.data() + dirty_bytes);
        hr = m_duplication->GetFrameMoveRects(remaining_bytes, move_buffer, &move_bytes);
        winrt::check_hresult(hr);
        if (move_bytes > remaining_bytes || move_bytes % sizeof(DXGI_OUTDUPL_MOVE_RECT) != 0) {
            throw DxgiError(
                "NATIVE_DXGI_MOVE_METADATA_INVALID",
                "move-rect metadata exceeded the remaining acquired frame metadata buffer");
        }
        record.move_rect_bytes = move_bytes;
        record.move_rect_count = move_bytes / static_cast<uint32_t>(sizeof(DXGI_OUTDUPL_MOVE_RECT));
    }

    SurfaceRecord surface_view_locked(std::string const& token) const {
        auto const& source = m_surfaces.at(token);
        SurfaceRecord view;
        view.frame_id = source.frame_id;
        view.surface_token = source.surface_token;
        view.sync_token = source.sync_token;
        view.width = source.width;
        view.height = source.height;
        view.captured_at = source.captured_at;
        view.expires_at = source.expires_at;
        view.acquire_wait_ms = source.acquire_wait_ms;
        view.gpu_copy_submit_ms = source.gpu_copy_submit_ms;
        view.dirty_rect_count = source.dirty_rect_count;
        view.move_rect_count = source.move_rect_count;
        view.dirty_rect_bytes = source.dirty_rect_bytes;
        view.move_rect_bytes = source.move_rect_bytes;
        view.accumulated_frames = source.accumulated_frames;
        view.last_present_time = source.last_present_time;
        view.last_mouse_update_time = source.last_mouse_update_time;
        return view;
    }

    void cleanup_expired_locked() {
        const auto now = SteadyClock::now();
        for (auto it = m_surfaces.begin(); it != m_surfaces.end();) {
            if (it->second.expires_at <= now) {
                if (m_latest_token == it->first) m_latest_token.clear();
                it = m_surfaces.erase(it);
                ++m_expired_surface_count;
            } else {
                ++it;
            }
        }
    }

    void trim_locked() {
        cleanup_expired_locked();
        while (m_surfaces.size() > m_max_surfaces) {
            auto oldest = std::min_element(m_surfaces.begin(), m_surfaces.end(), [](auto const& left, auto const& right) {
                return left.second.frame_id < right.second.frame_id;
            });
            if (oldest == m_surfaces.end()) break;
            if (m_latest_token == oldest->first) m_latest_token.clear();
            m_surfaces.erase(oldest);
            ++m_dropped_surface_count;
        }
    }

    mutable std::mutex m_mutex;
    uint32_t m_output_index{0};
    double m_surface_ttl_ms{1500.0};
    size_t m_max_surfaces{4};
    std::string m_session_id;
    OutputInfo m_output;
    winrt::com_ptr<ID3D11Device> m_device;
    winrt::com_ptr<ID3D11DeviceContext> m_context;
    winrt::com_ptr<IDXGIOutputDuplication> m_duplication;
    std::unique_ptr<GpuColorObserverCore> m_gpu_observer;
    std::string m_adapter_luid;
    bool m_stopped{false};
    uint64_t m_backend_generation{1};
    uint64_t m_device_generation{1};
    uint64_t m_latest_frame_id{0};
    std::map<std::string, SurfaceRecord> m_surfaces;
    std::string m_latest_token;
    uint64_t m_dropped_surface_count{0};
    uint64_t m_expired_surface_count{0};
    uint64_t m_acquire_timeout_count{0};
    uint64_t m_access_lost_count{0};
    uint64_t m_gpu_observer_dispatch_count{0};
    uint64_t m_gpu_observer_result_readback_bytes{0};
};

class HostRuntime {
public:
    JsonObject handle(JsonObject const& request) {
        const std::string request_id = get_string(request, L"request_id");
        const std::string command = get_string(request, L"command");
        const std::string protocol = get_string(request, L"protocol");
        if (request_id.empty()) return error_response("", "NATIVE_CAPTURE_HOST_REQUEST_ID_MISSING", "request_id is required");
        if (command.empty()) return error_response(request_id, "NATIVE_CAPTURE_HOST_COMMAND_MISSING", "command is required");
        if (protocol != utf8(kProtocol)) return error_response(request_id, "NATIVE_CAPTURE_HOST_PROTOCOL_MISMATCH", "protocol mismatch");
        try {
            if (command == "hello") {
                auto result = base_response(request_id, true);
                JsonObject capabilities;
                insert_bool(capabilities, L"dxgi_output_duplication", true);
                insert_bool(capabilities, L"gpu_surface", true);
                insert_bool(capabilities, L"whole_frame_cpu_readback", false);
                insert_bool(capabilities, L"opaque_surface_tokens", true);
                insert_bool(capabilities, L"gpu_to_gpu_copy_only", true);
                insert_bool(capabilities, L"python_owns_gpu_resource", false);
                insert_bool(capabilities, L"dirty_rects", true);
                insert_bool(capabilities, L"move_rects", true);
                insert_bool(capabilities, L"access_lost_fail_closed", true);
                insert_bool(capabilities, L"gpu_color_region_observer", true);
                insert_bool(capabilities, L"gpu_region_coverage_observer", true);
                insert_bool(capabilities, L"gpu_observer_timing_opt_in", true);
                insert_bool(capabilities, L"gpu_roi_preprocess", true);
                insert_bool(capabilities, L"scalar_reduction_readback_only", true);
                insert_bool(capabilities, L"backend_neutral_gpu_observer", true);
                insert_string(capabilities, L"gpu_observer_core_contract", automation_studio::gpu_observer::kCoreContract);
                result.Insert(L"capabilities", capabilities);
                insert_string(result, L"host_build", "g5-native-dxgi-backend-neutral-gpu-observer-v0_1");
                return result;
            }
            if (command == "list_outputs") {
                auto result = base_response(request_id, true);
                JsonArray outputs_json;
                for (auto const& item : enumerate_outputs()) {
                    JsonObject output;
                    insert_number(output, L"output_index", item.global_index);
                    insert_number(output, L"adapter_index", item.adapter_index);
                    insert_number(output, L"adapter_output_index", item.output_index);
                    insert_string(output, L"adapter_luid", luid_string(item.adapter_desc.AdapterLuid));
                    insert_string(output, L"adapter_name", narrow_wide(item.adapter_desc.Description));
                    insert_string(output, L"device_name", narrow_wide(item.output_desc.DeviceName));
                    insert_number(output, L"left", item.output_desc.DesktopCoordinates.left);
                    insert_number(output, L"top", item.output_desc.DesktopCoordinates.top);
                    insert_number(output, L"right", item.output_desc.DesktopCoordinates.right);
                    insert_number(output, L"bottom", item.output_desc.DesktopCoordinates.bottom);
                    insert_bool(output, L"attached_to_desktop", item.output_desc.AttachedToDesktop == TRUE);
                    insert_number(output, L"rotation", static_cast<double>(item.output_desc.Rotation));
                    outputs_json.Append(output);
                }
                result.Insert(L"outputs", outputs_json);
                return result;
            }
            if (command == "start_output") {
                const auto output_index = static_cast<uint32_t>(std::max(0.0, get_number(request, L"output_index", 0.0)));
                auto next = std::make_unique<DxgiGpuSession>(
                    output_index,
                    get_number(request, L"surface_ttl_ms", 1500.0),
                    static_cast<size_t>(get_number(request, L"max_host_surfaces", 4.0)));
                if (m_session) m_session->stop();
                m_session = std::move(next);
                auto result = base_response(request_id, true);
                insert_string(result, L"host_session_id", m_session->session_id());
                insert_number(result, L"backend_generation", static_cast<double>(m_session->backend_generation()));
                insert_number(result, L"device_generation", static_cast<double>(m_session->device_generation()));
                insert_number(result, L"source_generation", 1.0);
                insert_number(result, L"window_generation", 1.0);
                insert_number(result, L"output_index", static_cast<double>(m_session->output_index()));
                insert_string(result, L"adapter_luid", m_session->adapter_luid());
                const RECT rect = m_session->desktop_rect();
                insert_number(result, L"desktop_left", rect.left);
                insert_number(result, L"desktop_top", rect.top);
                insert_number(result, L"desktop_right", rect.right);
                insert_number(result, L"desktop_bottom", rect.bottom);
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_to_gpu_copy_only", true);
                return result;
            }
            if (command == "next_frame") {
                auto* session = require_session(request);
                SurfaceRecord frame;
                try {
                    frame = session->snapshot(get_number(request, L"wait_timeout_ms", 500.0));
                } catch (DxgiError const& error) {
                    session->note_error(error.code());
                    return error_response(request_id, error.code(), error.what());
                }
                const auto now = SteadyClock::now();
                const double age_ms = std::max(0.0, std::chrono::duration<double, std::milli>(now - frame.captured_at).count());
                const double remaining_ms = std::max(0.0, std::chrono::duration<double, std::milli>(frame.expires_at - now).count());
                const RECT rect = session->desktop_rect();
                auto result = base_response(request_id, true);
                insert_string(result, L"host_session_id", session->session_id());
                insert_number(result, L"frame_id", static_cast<double>(frame.frame_id));
                insert_string(result, L"surface_token", frame.surface_token);
                insert_string(result, L"sync_token", frame.sync_token);
                insert_string(result, L"sync_kind", "keyed_mutex");
                insert_number(result, L"producer_sync_value", 1.0);
                insert_number(result, L"consumer_sync_value", 1.0);
                insert_number(result, L"sync_max_wait_ms", 25.0);
                insert_number(result, L"width", frame.width);
                insert_number(result, L"height", frame.height);
                insert_string(result, L"pixel_format", kPixelFormat);
                insert_string(result, L"coordinate_space", "screen");
                insert_number(result, L"desktop_left", rect.left);
                insert_number(result, L"desktop_top", rect.top);
                insert_number(result, L"frame_age_ms", age_ms);
                insert_number(result, L"remaining_ttl_ms", remaining_ms);
                insert_number(result, L"backend_generation", static_cast<double>(session->backend_generation()));
                insert_number(result, L"source_generation", 1.0);
                insert_number(result, L"device_generation", static_cast<double>(session->device_generation()));
                insert_number(result, L"window_generation", 1.0);
                insert_string(result, L"adapter_luid", session->adapter_luid());
                insert_bool(result, L"cpu_payload_present", false);
                insert_bool(result, L"whole_frame_cpu_readback", false);
                insert_bool(result, L"gpu_to_gpu_copy_only", true);
                insert_number(result, L"acquire_wait_ms", frame.acquire_wait_ms);
                insert_number(result, L"gpu_copy_submit_ms", frame.gpu_copy_submit_ms);
                insert_number(result, L"dirty_rect_count", frame.dirty_rect_count);
                insert_number(result, L"move_rect_count", frame.move_rect_count);
                insert_number(result, L"dirty_rect_bytes", frame.dirty_rect_bytes);
                insert_number(result, L"move_rect_bytes", frame.move_rect_bytes);
                insert_number(result, L"accumulated_frames", static_cast<double>(frame.accumulated_frames));
                insert_number(result, L"last_present_time", static_cast<double>(frame.last_present_time));
                insert_number(result, L"last_mouse_update_time", static_cast<double>(frame.last_mouse_update_time));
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
                insert_number(result, L"source_generation", static_cast<double>(observation.source_generation));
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
                auto result = base_response(request_id, true);
                insert_bool(result, L"released", session->release_surface(get_string(request, L"surface_token")));
                return result;
            }
            if (command == "status") {
                auto* session = require_session(request);
                auto result = base_response(request_id, true);
                result.Insert(L"session", session->status());
                return result;
            }
            if (command == "stop") {
                if (m_session) m_session->stop();
                m_session.reset();
                auto result = base_response(request_id, true);
                insert_bool(result, L"stopped", true);
                return result;
            }
            if (command == "shutdown") {
                if (m_session) m_session->stop();
                m_session.reset();
                m_shutdown = true;
                auto result = base_response(request_id, true);
                insert_bool(result, L"shutdown", true);
                return result;
            }
            return error_response(request_id, "NATIVE_CAPTURE_HOST_COMMAND_UNSUPPORTED", command);
        } catch (DxgiError const& error) {
            return error_response(request_id, error.code(), error.what());
        } catch (winrt::hresult_error const& error) {
            std::ostringstream detail;
            detail << "HRESULT=0x" << std::hex << static_cast<uint32_t>(error.code().value)
                   << "; " << utf8(error.message());
            return error_response(request_id, "NATIVE_DXGI_HRESULT_FAILURE", detail.str());
        } catch (std::exception const& error) {
            return error_response(request_id, "NATIVE_DXGI_HOST_FAILURE", error.what());
        }
    }

    bool shutdown_requested() const noexcept { return m_shutdown; }

private:
    DxgiGpuSession* require_session(JsonObject const& request) {
        if (!m_session) throw DxgiError("NATIVE_DXGI_SESSION_MISSING", "start_output has not completed");
        const std::string requested = get_string(request, L"host_session_id");
        if (requested != m_session->session_id()) {
            throw DxgiError("NATIVE_DXGI_SESSION_ID_MISMATCH", "host_session_id does not match active output session");
        }
        return m_session.get();
    }

    std::unique_ptr<DxgiGpuSession> m_session;
    bool m_shutdown{false};
};

int run_stdio_json() {
    winrt::init_apartment(winrt::apartment_type::multi_threaded);
    HostRuntime runtime;
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        try {
            JsonObject request = JsonObject::Parse(hstr(line));
            write_response(runtime.handle(request));
        } catch (std::exception const& error) {
            write_response(error_response("", "NATIVE_CAPTURE_HOST_REQUEST_PARSE_FAILED", error.what()));
        }
        if (runtime.shutdown_requested()) break;
    }
    return 0;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    try {
        if (argc == 2 && std::wstring_view(argv[1]) == L"--stdio-json") {
            return run_stdio_json();
        }
        std::wcerr << L"usage: automation_capture_host_dxgi_gpu.exe --stdio-json\n";
        return 2;
    } catch (std::exception const& error) {
        std::cerr << "fatal: " << error.what() << '\n';
        return 1;
    }
}
