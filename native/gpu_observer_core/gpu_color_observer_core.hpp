#pragma once

#include <d3d11_4.h>
#include <dxgi1_6.h>
#include <winrt/base.h>

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace automation_studio::gpu_observer {

inline constexpr char kCoreContract[] = "native_gpu_color_observer_core_v0_2";
inline constexpr uint32_t kReductionElementCount = 9;
inline constexpr uint32_t kReductionReadbackBytes =
    kReductionElementCount * static_cast<uint32_t>(sizeof(uint32_t));

struct ColorObserverRequest {
    std::string observer_type;
    int region_x{0};
    int region_y{0};
    int region_width{0};
    int region_height{0};
    uint32_t target_r{0};
    uint32_t target_g{0};
    uint32_t target_b{0};
    uint32_t tolerance{0};
    uint32_t min_pixels{1};
    uint32_t sync_wait_ms{25};
    uint64_t sync_acquire_value{1};
    uint64_t sync_release_value{1};
    bool collect_timing{false};
};

struct ColorObservation {
    uint64_t frame_id{0};
    uint64_t source_generation{0};
    bool matched{false};
    bool point_present{false};
    bool bbox_present{false};
    uint32_t match_count{0};
    uint32_t sample_count{0};
    double point_x{0.0};
    double point_y{0.0};
    uint32_t bbox_x{0};
    uint32_t bbox_y{0};
    uint32_t bbox_width{0};
    uint32_t bbox_height{0};
    double confidence{0.0};
    double scalar_value{0.0};
    bool scalar_present{false};
    std::string reason;
    double gpu_setup_ms{0.0};
    double gpu_dispatch_ms{0.0};
    double gpu_result_readback_ms{0.0};
    double gpu_dispatch_and_readback_ms{0.0};
    uint32_t result_readback_bytes{0};
};

class ColorObserverCore final {
public:
    ColorObserverCore(ID3D11Device* device, ID3D11DeviceContext* context);
    ~ColorObserverCore() = default;

    ColorObserverCore(ColorObserverCore const&) = delete;
    ColorObserverCore& operator=(ColorObserverCore const&) = delete;

    void initialize();

    ColorObservation observe(
        ID3D11Texture2D* texture,
        IDXGIKeyedMutex* keyed_mutex,
        uint64_t frame_id,
        uint64_t source_generation,
        ColorObserverRequest const& request);

    std::vector<ColorObservation> observe_batch(
        ID3D11Texture2D* texture,
        IDXGIKeyedMutex* keyed_mutex,
        uint64_t frame_id,
        uint64_t source_generation,
        std::vector<ColorObserverRequest> const& requests);

private:
    ColorObservation observe_unlocked(
        ID3D11Texture2D* texture,
        uint64_t frame_id,
        uint64_t source_generation,
        ColorObserverRequest const& request);

    winrt::com_ptr<ID3D11Device> m_device;
    winrt::com_ptr<ID3D11DeviceContext> m_context;
    winrt::com_ptr<ID3D11ComputeShader> m_shader;
};

}  // namespace automation_studio::gpu_observer
