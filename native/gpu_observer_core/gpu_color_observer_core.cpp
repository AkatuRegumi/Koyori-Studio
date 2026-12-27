#include "gpu_color_observer_core.hpp"

#include <d3dcompiler.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <limits>
#include <stdexcept>

namespace automation_studio::gpu_observer {
namespace {

using SteadyClock = std::chrono::steady_clock;

struct alignas(16) GpuColorConstants {
    uint32_t region_x{0};
    uint32_t region_y{0};
    uint32_t region_width{0};
    uint32_t region_height{0};
    uint32_t target_r{0};
    uint32_t target_g{0};
    uint32_t target_b{0};
    uint32_t tolerance{0};
    uint32_t texture_width{0};
    uint32_t texture_height{0};
    uint32_t reserved0{0};
    uint32_t reserved1{0};
};
static_assert(sizeof(GpuColorConstants) == 48);

constexpr char kGpuColorObserverShader[] = R"ASG5(
Texture2D<float4> SourceTexture : register(t0);
RWStructuredBuffer<uint> Reduction : register(u0);

cbuffer ColorObserverConstants : register(b0)
{
    uint4 Region;
    uint4 TargetTolerance;
    uint4 TextureSizeReserved;
};

void AddUint64(uint low_index, uint high_index, uint value)
{
    uint old_value = 0;
    InterlockedAdd(Reduction[low_index], value, old_value);
    if (old_value > (0xffffffffu - value))
    {
        InterlockedAdd(Reduction[high_index], 1u);
    }
}

[numthreads(16, 16, 1)]
void main(uint3 dispatch_id : SV_DispatchThreadID)
{
    if (dispatch_id.x >= Region.z || dispatch_id.y >= Region.w)
    {
        return;
    }
    uint x = Region.x + dispatch_id.x;
    uint y = Region.y + dispatch_id.y;
    if (x >= TextureSizeReserved.x || y >= TextureSizeReserved.y)
    {
        return;
    }

    float4 sampled = saturate(SourceTexture.Load(int3(x, y, 0)));
    uint3 rgb = (uint3)round(sampled.rgb * 255.0f);
    int3 delta = abs(int3(rgb) - int3(TargetTolerance.rgb));
    if (delta.x > int(TargetTolerance.a) ||
        delta.y > int(TargetTolerance.a) ||
        delta.z > int(TargetTolerance.a))
    {
        return;
    }

    InterlockedAdd(Reduction[0], 1u);
    AddUint64(1u, 2u, x);
    AddUint64(3u, 4u, y);
    InterlockedMin(Reduction[5], x);
    InterlockedMin(Reduction[6], y);
    InterlockedMax(Reduction[7], x);
    InterlockedMax(Reduction[8], y);
}
)ASG5";

class KeyedMutexLease final {
public:
    KeyedMutexLease(IDXGIKeyedMutex* mutex, uint64_t release_value) noexcept
        : m_mutex(mutex), m_release_value(release_value) {}
    KeyedMutexLease(KeyedMutexLease const&) = delete;
    KeyedMutexLease& operator=(KeyedMutexLease const&) = delete;
    ~KeyedMutexLease() noexcept {
        if (m_mutex) {
            (void)m_mutex->ReleaseSync(m_release_value);
        }
    }
private:
    IDXGIKeyedMutex* m_mutex{nullptr};
    uint64_t m_release_value{0};
};

}  // namespace

ColorObserverCore::ColorObserverCore(ID3D11Device* device, ID3D11DeviceContext* context) {
    if (!device || !context) {
        throw std::invalid_argument("native GPU observer core requires a D3D11 device and immediate context");
    }
    m_device.copy_from(device);
    m_context.copy_from(context);
}

void ColorObserverCore::initialize() {
    if (m_shader) {
        return;
    }
    winrt::com_ptr<ID3DBlob> bytecode;
    winrt::com_ptr<ID3DBlob> errors;
    const HRESULT compile_hr = ::D3DCompile(
        kGpuColorObserverShader,
        sizeof(kGpuColorObserverShader) - 1,
        "automation_studio_backend_neutral_gpu_color_observer.hlsl",
        nullptr,
        nullptr,
        "main",
        "cs_5_0",
        D3DCOMPILE_ENABLE_STRICTNESS | D3DCOMPILE_OPTIMIZATION_LEVEL3,
        0,
        bytecode.put(),
        errors.put());
    if (FAILED(compile_hr)) {
        std::string detail = "D3DCompile failed";
        if (errors && errors->GetBufferPointer() && errors->GetBufferSize()) {
            detail.assign(
                static_cast<char const*>(errors->GetBufferPointer()),
                errors->GetBufferSize());
        }
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SHADER_COMPILE_FAILED: " + detail);
    }
    winrt::check_hresult(m_device->CreateComputeShader(
        bytecode->GetBufferPointer(),
        bytecode->GetBufferSize(),
        nullptr,
        m_shader.put()));
}

ColorObservation ColorObserverCore::observe(
    ID3D11Texture2D* texture,
    IDXGIKeyedMutex* keyed_mutex,
    uint64_t frame_id,
    uint64_t source_generation,
    ColorObserverRequest const& request) {
    if (!texture || !keyed_mutex) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_INVALID");
    }
    const HRESULT acquire_hr = keyed_mutex->AcquireSync(
        request.sync_acquire_value,
        std::max<uint32_t>(1u, request.sync_wait_ms));
    if (acquire_hr == static_cast<HRESULT>(WAIT_TIMEOUT)) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SYNC_TIMEOUT");
    }
    winrt::check_hresult(acquire_hr);
    KeyedMutexLease keyed_lease{keyed_mutex, request.sync_release_value};
    return observe_unlocked(texture, frame_id, source_generation, request);
}

std::vector<ColorObservation> ColorObserverCore::observe_batch(
    ID3D11Texture2D* texture,
    IDXGIKeyedMutex* keyed_mutex,
    uint64_t frame_id,
    uint64_t source_generation,
    std::vector<ColorObserverRequest> const& requests) {
    if (!texture || !keyed_mutex) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_INVALID");
    }
    if (requests.empty()) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_BATCH_EMPTY");
    }
    auto const& first = requests.front();
    for (auto const& request : requests) {
        if (request.sync_acquire_value != first.sync_acquire_value ||
            request.sync_release_value != first.sync_release_value) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_BATCH_SYNC_CONTRACT_MISMATCH");
        }
    }
    const HRESULT acquire_hr = keyed_mutex->AcquireSync(
        first.sync_acquire_value,
        std::max<uint32_t>(1u, first.sync_wait_ms));
    if (acquire_hr == static_cast<HRESULT>(WAIT_TIMEOUT)) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SYNC_TIMEOUT");
    }
    winrt::check_hresult(acquire_hr);
    KeyedMutexLease keyed_lease{keyed_mutex, first.sync_release_value};

    // Batch means one GPU submission/readback barrier, not merely one keyed
    // mutex lease around N synchronous observer calls.  The old implementation
    // invoked the single-observer path for every request; each invocation performed
    // CopyResource + Flush + Map and therefore serialized CPU/GPU progress N
    // times while the capture mutex was held.  Prepare and dispatch every
    // independent reduction first, issue every tiny readback copy, flush once,
    // then map the already-submitted staging buffers.
    D3D11_TEXTURE2D_DESC texture_desc{};
    texture->GetDesc(&texture_desc);
    if (texture_desc.Width == 0 || texture_desc.Height == 0) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_SIZE_INVALID");
    }
    if (texture_desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM &&
        texture_desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM_SRGB) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_PIXEL_FORMAT_UNSUPPORTED");
    }
    initialize();

    D3D11_SHADER_RESOURCE_VIEW_DESC srv_desc{};
    srv_desc.Format = texture_desc.Format;
    srv_desc.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
    srv_desc.Texture2D.MostDetailedMip = 0;
    srv_desc.Texture2D.MipLevels = 1;
    winrt::com_ptr<ID3D11ShaderResourceView> source_srv;
    winrt::check_hresult(m_device->CreateShaderResourceView(
        texture, &srv_desc, source_srv.put()));

    struct PendingBatchObservation {
        ColorObserverRequest request;
        bool coverage_mode{false};
        int left{0};
        int top{0};
        int width{0};
        int height{0};
        uint32_t sample_count{0};
        winrt::com_ptr<ID3D11Buffer> reduction_buffer;
        winrt::com_ptr<ID3D11UnorderedAccessView> reduction_uav;
        winrt::com_ptr<ID3D11Buffer> constants_buffer;
        winrt::com_ptr<ID3D11Buffer> result_staging_buffer;
        double setup_ms{0.0};
        double dispatch_ms{0.0};
        double readback_ms{0.0};
    };

    const int texture_width = static_cast<int>(texture_desc.Width);
    const int texture_height = static_cast<int>(texture_desc.Height);
    std::vector<PendingBatchObservation> pending;
    pending.reserve(requests.size());

    for (auto const& request : requests) {
        const auto setup_start = request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
        const bool coverage_mode = request.observer_type == "rgb_region_coverage";
        if (!coverage_mode && request.observer_type != "rgb_color_region") {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_TYPE_UNSUPPORTED");
        }
        const int64_t requested_right = static_cast<int64_t>(request.region_x) +
            std::max(0, request.region_width);
        const int64_t requested_bottom = static_cast<int64_t>(request.region_y) +
            std::max(0, request.region_height);
        const int left = std::max(0, std::min(texture_width, request.region_x));
        const int top = std::max(0, std::min(texture_height, request.region_y));
        const int right = static_cast<int>(std::max<int64_t>(
            static_cast<int64_t>(left),
            std::min<int64_t>(static_cast<int64_t>(texture_width), requested_right)));
        const int bottom = static_cast<int>(std::max<int64_t>(
            static_cast<int64_t>(top),
            std::min<int64_t>(static_cast<int64_t>(texture_height), requested_bottom)));
        const int width = right - left;
        const int height = bottom - top;
        if (width <= 0 || height <= 0) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_REGION_EMPTY");
        }
        const uint64_t sample_count_64 = static_cast<uint64_t>(width) *
            static_cast<uint64_t>(height);
        if (sample_count_64 > std::numeric_limits<uint32_t>::max()) {
            throw std::runtime_error("NATIVE_GPU_OBSERVER_REGION_TOO_LARGE");
        }

        PendingBatchObservation item;
        item.request = request;
        item.coverage_mode = coverage_mode;
        item.left = left;
        item.top = top;
        item.width = width;
        item.height = height;
        item.sample_count = static_cast<uint32_t>(sample_count_64);

        const std::array<uint32_t, kReductionElementCount> initial_values{
            0u, 0u, 0u, 0u, 0u,
            std::numeric_limits<uint32_t>::max(),
            std::numeric_limits<uint32_t>::max(),
            0u, 0u,
        };
        D3D11_BUFFER_DESC reduction_desc{};
        reduction_desc.ByteWidth = kReductionReadbackBytes;
        reduction_desc.Usage = D3D11_USAGE_DEFAULT;
        reduction_desc.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
        reduction_desc.CPUAccessFlags = 0;
        reduction_desc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
        reduction_desc.StructureByteStride = sizeof(uint32_t);
        D3D11_SUBRESOURCE_DATA reduction_initial{};
        reduction_initial.pSysMem = initial_values.data();
        winrt::check_hresult(m_device->CreateBuffer(
            &reduction_desc, &reduction_initial, item.reduction_buffer.put()));

        D3D11_UNORDERED_ACCESS_VIEW_DESC uav_desc{};
        uav_desc.Format = DXGI_FORMAT_UNKNOWN;
        uav_desc.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
        uav_desc.Buffer.FirstElement = 0;
        uav_desc.Buffer.NumElements = kReductionElementCount;
        winrt::check_hresult(m_device->CreateUnorderedAccessView(
            item.reduction_buffer.get(), &uav_desc, item.reduction_uav.put()));

        const GpuColorConstants constants{
            static_cast<uint32_t>(left),
            static_cast<uint32_t>(top),
            static_cast<uint32_t>(width),
            static_cast<uint32_t>(height),
            std::min<uint32_t>(255u, request.target_r),
            std::min<uint32_t>(255u, request.target_g),
            std::min<uint32_t>(255u, request.target_b),
            std::min<uint32_t>(255u, request.tolerance),
            static_cast<uint32_t>(texture_width),
            static_cast<uint32_t>(texture_height),
            0u,
            0u,
        };
        D3D11_BUFFER_DESC constants_desc{};
        constants_desc.ByteWidth = sizeof(GpuColorConstants);
        constants_desc.Usage = D3D11_USAGE_DEFAULT;
        constants_desc.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        D3D11_SUBRESOURCE_DATA constants_initial{};
        constants_initial.pSysMem = &constants;
        winrt::check_hresult(m_device->CreateBuffer(
            &constants_desc, &constants_initial, item.constants_buffer.put()));

        D3D11_BUFFER_DESC result_staging_desc{};
        result_staging_desc.ByteWidth = kReductionReadbackBytes;
        result_staging_desc.Usage = D3D11_USAGE_STAGING;
        result_staging_desc.BindFlags = 0;
        result_staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        result_staging_desc.MiscFlags = 0;
        result_staging_desc.StructureByteStride = 0;
        winrt::check_hresult(m_device->CreateBuffer(
            &result_staging_desc, nullptr, item.result_staging_buffer.put()));

        item.setup_ms = request.collect_timing
            ? std::chrono::duration<double, std::milli>(SteadyClock::now() - setup_start).count()
            : 0.0;
        pending.push_back(std::move(item));
    }

    // Queue all reductions and all tiny result copies before synchronizing.
    for (auto& item : pending) {
        const auto dispatch_start = item.request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
        ID3D11ShaderResourceView* srvs[] = {source_srv.get()};
        ID3D11UnorderedAccessView* uavs[] = {item.reduction_uav.get()};
        ID3D11Buffer* constant_buffers[] = {item.constants_buffer.get()};
        m_context->CSSetShader(m_shader.get(), nullptr, 0);
        m_context->CSSetShaderResources(0, 1, srvs);
        m_context->CSSetUnorderedAccessViews(0, 1, uavs, nullptr);
        m_context->CSSetConstantBuffers(0, 1, constant_buffers);
        m_context->Dispatch(
            (static_cast<UINT>(item.width) + 15u) / 16u,
            (static_cast<UINT>(item.height) + 15u) / 16u,
            1u);
        ID3D11ShaderResourceView* null_srvs[] = {nullptr};
        ID3D11UnorderedAccessView* null_uavs[] = {nullptr};
        ID3D11Buffer* null_buffers[] = {nullptr};
        m_context->CSSetShaderResources(0, 1, null_srvs);
        m_context->CSSetUnorderedAccessViews(0, 1, null_uavs, nullptr);
        m_context->CSSetConstantBuffers(0, 1, null_buffers);
        m_context->CSSetShader(nullptr, nullptr, 0);
        m_context->CopyResource(item.result_staging_buffer.get(), item.reduction_buffer.get());
        item.dispatch_ms = item.request.collect_timing
            ? std::chrono::duration<double, std::milli>(SteadyClock::now() - dispatch_start).count()
            : 0.0;
    }
    m_context->Flush();

    std::vector<ColorObservation> results;
    results.reserve(pending.size());
    for (auto& item : pending) {
        const auto readback_start = item.request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
        D3D11_MAPPED_SUBRESOURCE mapped{};
        winrt::check_hresult(m_context->Map(
            item.result_staging_buffer.get(), 0, D3D11_MAP_READ, 0, &mapped));
        std::array<uint32_t, kReductionElementCount> reduced{};
        std::copy_n(
            static_cast<uint32_t const*>(mapped.pData),
            kReductionElementCount,
            reduced.begin());
        m_context->Unmap(item.result_staging_buffer.get(), 0);
        item.readback_ms = item.request.collect_timing
            ? std::chrono::duration<double, std::milli>(SteadyClock::now() - readback_start).count()
            : 0.0;

        ColorObservation observation;
        observation.frame_id = frame_id;
        observation.source_generation = source_generation;
        observation.match_count = reduced[0];
        observation.sample_count = item.sample_count;
        observation.gpu_setup_ms = item.setup_ms;
        observation.gpu_dispatch_ms = item.dispatch_ms;
        observation.gpu_result_readback_ms = item.readback_ms;
        observation.gpu_dispatch_and_readback_ms = item.dispatch_ms + item.readback_ms;
        observation.result_readback_bytes = kReductionReadbackBytes;

        if (observation.match_count > 0) {
            const uint64_t sum_x = (static_cast<uint64_t>(reduced[2]) << 32u) | reduced[1];
            const uint64_t sum_y = (static_cast<uint64_t>(reduced[4]) << 32u) | reduced[3];
            observation.point_x = static_cast<double>(sum_x) / observation.match_count;
            observation.point_y = static_cast<double>(sum_y) / observation.match_count;
            observation.bbox_x = reduced[5];
            observation.bbox_y = reduced[6];
            observation.bbox_width = reduced[7] - reduced[5] + 1u;
            observation.bbox_height = reduced[8] - reduced[6] + 1u;
        }

        if (item.coverage_mode) {
            observation.matched = true;
            observation.point_present = observation.match_count > 0;
            observation.bbox_present = observation.match_count > 0;
            observation.scalar_present = true;
            observation.scalar_value = static_cast<double>(observation.match_count) /
                static_cast<double>(observation.sample_count);
            observation.confidence = 1.0;
            observation.reason = "gpu_measured";
        } else if (observation.match_count >= std::max<uint32_t>(1u, item.request.min_pixels)) {
            observation.matched = true;
            observation.point_present = true;
            observation.bbox_present = true;
            const uint64_t bbox_area = static_cast<uint64_t>(observation.bbox_width) *
                static_cast<uint64_t>(observation.bbox_height);
            observation.confidence = std::clamp(
                static_cast<double>(observation.match_count) /
                    static_cast<double>(std::max<uint64_t>(1u, bbox_area)),
                0.01,
                1.0);
            observation.reason = "gpu_matched";
        } else {
            observation.matched = false;
            observation.point_present = false;
            observation.bbox_present = false;
            observation.confidence = 0.0;
            observation.reason = "gpu_color_target_missing_or_below_min_pixels";
        }
        results.push_back(std::move(observation));
    }
    return results;
}

ColorObservation ColorObserverCore::observe_unlocked(
    ID3D11Texture2D* texture,
    uint64_t frame_id,
    uint64_t source_generation,
    ColorObserverRequest const& request) {

    const bool coverage_mode = request.observer_type == "rgb_region_coverage";
    if (!coverage_mode && request.observer_type != "rgb_color_region") {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_TYPE_UNSUPPORTED");
    }
    if (!texture) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_INVALID");
    }

    D3D11_TEXTURE2D_DESC texture_desc{};
    texture->GetDesc(&texture_desc);
    if (texture_desc.Width == 0 || texture_desc.Height == 0) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_SURFACE_SIZE_INVALID");
    }
    if (texture_desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM &&
        texture_desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM_SRGB) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_PIXEL_FORMAT_UNSUPPORTED");
    }

    const int texture_width = static_cast<int>(texture_desc.Width);
    const int texture_height = static_cast<int>(texture_desc.Height);
    const int64_t requested_right = static_cast<int64_t>(request.region_x) +
        std::max(0, request.region_width);
    const int64_t requested_bottom = static_cast<int64_t>(request.region_y) +
        std::max(0, request.region_height);
    const int left = std::max(0, std::min(texture_width, request.region_x));
    const int top = std::max(0, std::min(texture_height, request.region_y));
    const int right = static_cast<int>(std::max<int64_t>(
        static_cast<int64_t>(left),
        std::min<int64_t>(static_cast<int64_t>(texture_width), requested_right)));
    const int bottom = static_cast<int>(std::max<int64_t>(
        static_cast<int64_t>(top),
        std::min<int64_t>(static_cast<int64_t>(texture_height), requested_bottom)));
    const int width = right - left;
    const int height = bottom - top;
    if (width <= 0 || height <= 0) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_REGION_EMPTY");
    }
    const uint64_t sample_count_64 = static_cast<uint64_t>(width) *
        static_cast<uint64_t>(height);
    if (sample_count_64 > std::numeric_limits<uint32_t>::max()) {
        throw std::runtime_error("NATIVE_GPU_OBSERVER_REGION_TOO_LARGE");
    }

    const auto setup_start = request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
    initialize();

    D3D11_SHADER_RESOURCE_VIEW_DESC srv_desc{};
    srv_desc.Format = texture_desc.Format;
    srv_desc.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
    srv_desc.Texture2D.MostDetailedMip = 0;
    srv_desc.Texture2D.MipLevels = 1;
    winrt::com_ptr<ID3D11ShaderResourceView> source_srv;
    winrt::check_hresult(m_device->CreateShaderResourceView(
        texture, &srv_desc, source_srv.put()));

    const std::array<uint32_t, kReductionElementCount> initial_values{
        0u, 0u, 0u, 0u, 0u,
        std::numeric_limits<uint32_t>::max(),
        std::numeric_limits<uint32_t>::max(),
        0u, 0u,
    };
    D3D11_BUFFER_DESC reduction_desc{};
    reduction_desc.ByteWidth = kReductionReadbackBytes;
    reduction_desc.Usage = D3D11_USAGE_DEFAULT;
    reduction_desc.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    reduction_desc.CPUAccessFlags = 0;
    reduction_desc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
    reduction_desc.StructureByteStride = sizeof(uint32_t);
    D3D11_SUBRESOURCE_DATA reduction_initial{};
    reduction_initial.pSysMem = initial_values.data();
    winrt::com_ptr<ID3D11Buffer> reduction_buffer;
    winrt::check_hresult(m_device->CreateBuffer(
        &reduction_desc, &reduction_initial, reduction_buffer.put()));

    D3D11_UNORDERED_ACCESS_VIEW_DESC uav_desc{};
    uav_desc.Format = DXGI_FORMAT_UNKNOWN;
    uav_desc.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    uav_desc.Buffer.FirstElement = 0;
    uav_desc.Buffer.NumElements = kReductionElementCount;
    winrt::com_ptr<ID3D11UnorderedAccessView> reduction_uav;
    winrt::check_hresult(m_device->CreateUnorderedAccessView(
        reduction_buffer.get(), &uav_desc, reduction_uav.put()));

    const GpuColorConstants constants{
        static_cast<uint32_t>(left),
        static_cast<uint32_t>(top),
        static_cast<uint32_t>(width),
        static_cast<uint32_t>(height),
        std::min<uint32_t>(255u, request.target_r),
        std::min<uint32_t>(255u, request.target_g),
        std::min<uint32_t>(255u, request.target_b),
        std::min<uint32_t>(255u, request.tolerance),
        static_cast<uint32_t>(texture_width),
        static_cast<uint32_t>(texture_height),
        0u,
        0u,
    };
    D3D11_BUFFER_DESC constants_desc{};
    constants_desc.ByteWidth = sizeof(GpuColorConstants);
    constants_desc.Usage = D3D11_USAGE_DEFAULT;
    constants_desc.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    D3D11_SUBRESOURCE_DATA constants_initial{};
    constants_initial.pSysMem = &constants;
    winrt::com_ptr<ID3D11Buffer> constants_buffer;
    winrt::check_hresult(m_device->CreateBuffer(
        &constants_desc, &constants_initial, constants_buffer.put()));

    D3D11_BUFFER_DESC result_staging_desc{};
    result_staging_desc.ByteWidth = kReductionReadbackBytes;
    result_staging_desc.Usage = D3D11_USAGE_STAGING;
    result_staging_desc.BindFlags = 0;
    result_staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    result_staging_desc.MiscFlags = 0;
    result_staging_desc.StructureByteStride = 0;
    winrt::com_ptr<ID3D11Buffer> result_staging_buffer;
    winrt::check_hresult(m_device->CreateBuffer(
        &result_staging_desc, nullptr, result_staging_buffer.put()));
    const double setup_ms = request.collect_timing
        ? std::chrono::duration<double, std::milli>(SteadyClock::now() - setup_start).count()
        : 0.0;

    const auto dispatch_start = request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
    ID3D11ShaderResourceView* srvs[] = {source_srv.get()};
    ID3D11UnorderedAccessView* uavs[] = {reduction_uav.get()};
    ID3D11Buffer* constant_buffers[] = {constants_buffer.get()};
    m_context->CSSetShader(m_shader.get(), nullptr, 0);
    m_context->CSSetShaderResources(0, 1, srvs);
    m_context->CSSetUnorderedAccessViews(0, 1, uavs, nullptr);
    m_context->CSSetConstantBuffers(0, 1, constant_buffers);
    m_context->Dispatch(
        (static_cast<UINT>(width) + 15u) / 16u,
        (static_cast<UINT>(height) + 15u) / 16u,
        1u);
    ID3D11ShaderResourceView* null_srvs[] = {nullptr};
    ID3D11UnorderedAccessView* null_uavs[] = {nullptr};
    ID3D11Buffer* null_buffers[] = {nullptr};
    m_context->CSSetShaderResources(0, 1, null_srvs);
    m_context->CSSetUnorderedAccessViews(0, 1, null_uavs, nullptr);
    m_context->CSSetConstantBuffers(0, 1, null_buffers);
    m_context->CSSetShader(nullptr, nullptr, 0);
    const double dispatch_ms = request.collect_timing
        ? std::chrono::duration<double, std::milli>(SteadyClock::now() - dispatch_start).count()
        : 0.0;

    const auto readback_start = request.collect_timing ? SteadyClock::now() : SteadyClock::time_point{};
    m_context->CopyResource(result_staging_buffer.get(), reduction_buffer.get());
    m_context->Flush();
    D3D11_MAPPED_SUBRESOURCE mapped{};
    winrt::check_hresult(m_context->Map(
        result_staging_buffer.get(), 0, D3D11_MAP_READ, 0, &mapped));
    std::array<uint32_t, kReductionElementCount> reduced{};
    std::copy_n(
        static_cast<uint32_t const*>(mapped.pData),
        kReductionElementCount,
        reduced.begin());
    m_context->Unmap(result_staging_buffer.get(), 0);
    const double readback_ms = request.collect_timing
        ? std::chrono::duration<double, std::milli>(SteadyClock::now() - readback_start).count()
        : 0.0;

    ColorObservation observation;
    observation.frame_id = frame_id;
    observation.source_generation = source_generation;
    observation.match_count = reduced[0];
    observation.sample_count = static_cast<uint32_t>(sample_count_64);
    observation.gpu_setup_ms = setup_ms;
    observation.gpu_dispatch_ms = dispatch_ms;
    observation.gpu_result_readback_ms = readback_ms;
    observation.gpu_dispatch_and_readback_ms = dispatch_ms + readback_ms;
    observation.result_readback_bytes = kReductionReadbackBytes;

    if (observation.match_count > 0) {
        const uint64_t sum_x = (static_cast<uint64_t>(reduced[2]) << 32u) | reduced[1];
        const uint64_t sum_y = (static_cast<uint64_t>(reduced[4]) << 32u) | reduced[3];
        observation.point_x = static_cast<double>(sum_x) / observation.match_count;
        observation.point_y = static_cast<double>(sum_y) / observation.match_count;
        observation.bbox_x = reduced[5];
        observation.bbox_y = reduced[6];
        observation.bbox_width = reduced[7] - reduced[5] + 1u;
        observation.bbox_height = reduced[8] - reduced[6] + 1u;
    }

    if (coverage_mode) {
        observation.matched = true;
        observation.point_present = observation.match_count > 0;
        observation.bbox_present = observation.match_count > 0;
        observation.scalar_present = true;
        observation.scalar_value = static_cast<double>(observation.match_count) /
            static_cast<double>(observation.sample_count);
        observation.confidence = 1.0;
        observation.reason = "gpu_measured";
    } else if (observation.match_count >= std::max<uint32_t>(1u, request.min_pixels)) {
        observation.matched = true;
        observation.point_present = true;
        observation.bbox_present = true;
        const uint64_t bbox_area = static_cast<uint64_t>(observation.bbox_width) *
            static_cast<uint64_t>(observation.bbox_height);
        observation.confidence = std::clamp(
            static_cast<double>(observation.match_count) /
                static_cast<double>(std::max<uint64_t>(1u, bbox_area)),
            0.01,
            1.0);
        observation.reason = "gpu_matched";
    } else {
        observation.matched = false;
        observation.point_present = false;
        observation.bbox_present = false;
        observation.confidence = 0.0;
        observation.reason = "gpu_color_target_missing_or_below_min_pixels";
    }
    return observation;
}

}  // namespace automation_studio::gpu_observer
