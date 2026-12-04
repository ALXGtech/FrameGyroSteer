#pragma once
#ifndef _OPENVR_DRIVER_API
#include <openvr_driver.h>
#endif
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <optional>

namespace fgs {
// Order for this adapter only. A source must resolve physical values by name.
inline constexpr const char* paths[] = {
    "/input/a/click", "/input/b/click", "/input/x/click", "/input/y/click", "/input/menu/click",
    "/input/a/touch", "/input/b/touch", "/input/x/touch", "/input/y/touch", "/input/menu/touch",
    "/input/grip/click", "/input/bumper/click", "/input/thumbstick/click", "/input/trigger/click", "/input/system/click",
    "/input/grip/touch", "/input/bumper/touch", "/input/thumbstick/touch", "/input/trigger/touch", "/input/system/touch",
    "/input/thumbrest/touch", "/input/handgrip1/touch", "/input/handgrip2/touch",
    "/input/thumbstick/x", "/input/thumbstick/y", "/input/trigger/value", "/input/grip/value",
    "/input/capsense/ring", "/input/capsense/thumbstick", "/input/capsense/bumper", "/input/capsense/menu",
    "/input/capsense/system", "/input/capsense/grip", "/input/capsense/trigger", "/input/capsense/pinky",
    "/input/capsense/thumbrest", "/input/capsense/a", "/input/capsense/b", "/input/capsense/x", "/input/capsense/y"
};
inline constexpr size_t rx=23, ry=24, trigger_value=25, left_path_count=37;
using Controls = std::array<float,std::size(paths)>;

inline constexpr const char* left_path(size_t i) {
    constexpr const char* buttons[] = {
        "/input/dpad_down/click", "/input/dpad_right/click", "/input/dpad_left/click", "/input/dpad_up/click", "/input/view/click",
        "/input/dpad_down/touch", "/input/dpad_right/touch", "/input/dpad_left/touch", "/input/dpad_up/touch", "/input/view/touch"
    };
    return i<10 ? buttons[i] : i<36 ? paths[i] : "/input/capsense/dpad";
}

inline bool valid_controls(const Controls& stock, bool left=false) {
    for (size_t i=0;i<stock.size();++i) {
        float v=stock[i];
        if (!std::isfinite(v) || v>1 || v<((i==rx || i==ry) ? -1 : 0) ||
            (i<rx && v!=0 && v!=1) || (left && i>=left_path_count && v!=0)) return false;
    }
    return true;
}

inline constexpr uint32_t channel_x=1, channel_y=2, channel_trigger=4;

// Digital controls and touch are never synthesized. Both axes use the same
// centered-stick decision, made before either contribution is applied.
inline bool mix_pair_controls(Controls& stock, bool left, uint32_t mask, float x, float y, float trigger) {
    if (!valid_controls(stock,left) || (mask&~(channel_x|channel_y|channel_trigger)) ||
        !std::isfinite(x) || std::abs(x)>1 || !std::isfinite(y) || std::abs(y)>1 ||
        !std::isfinite(trigger) || trigger<0 || trigger>1) return false;
    if (stock[rx]==0 && stock[ry]==0) {
        if (mask&channel_x) stock[rx]=x;
        if (mask&channel_y) stock[ry]=y;
    }
    if (mask&channel_trigger) stock[trigger_value]=std::max(stock[trigger_value],trigger);
    return true;
}

template<class DriverInput, bool Left=false> class HandInputs {
    std::array<vr::VRInputComponentHandle_t,Left ? left_path_count : std::size(paths)> handles{};
    bool ready=false;
    auto update(DriverInput& api, size_t i, float v) {
        return i<rx ? api.UpdateBooleanComponent(handles[i],v!=0,0.) :
                      api.UpdateScalarComponent(handles[i],v,0.);
    }
public:
    // Call from Activate, using only the new tracked device's own container.
    bool activate(DriverInput& api, vr::PropertyContainerHandle_t own) {
        ready=false;
        if (!own) return false;
        for (size_t i=0;i<handles.size();++i) {
            handles[i]=0;
            const char* path=Left ? left_path(i) : paths[i];
            auto err = i<rx ? api.CreateBooleanComponent(own, path, &handles[i]) :
                api.CreateScalarComponent(own, path, &handles[i], vr::VRScalarType_Absolute,
                    i<=ry ? vr::VRScalarUnits_NormalizedTwoSided : vr::VRScalarUnits_NormalizedOneSided);
            if (err!=vr::VRInputError_None || !handles[i]) return false;
        }
        return ready=true;
    }

    // Caller supplies a fresh physical snapshot and an already-qualified FGS
    // contribution. On failure the device owner must withdraw the logical hand.
    bool publish(DriverInput& api, const Controls& physical, std::optional<float> permitted_rx,
                 bool keep_ready_on_error=false) {
        if (!ready || !valid_controls(physical,Left)) return false;
        for (size_t i=0;i<handles.size();++i) {
            float v=physical[i];
            if (i==rx && physical[rx]==0 && physical[ry]==0 && permitted_rx &&
                    std::abs(*permitted_rx)<=1) v=*permitted_rx;
            if (update(api,i,v)!=vr::VRInputError_None) {
                if (!keep_ready_on_error) ready=false;
                return false;
            }
        }
        return true;
    }

    void neutralize(DriverInput& api) {
        if (!ready) return;
        // Best effort: one failed component must not prevent other releases.
        for (size_t i=0;i<handles.size();++i) update(api,i,0.f);
    }
};
}
