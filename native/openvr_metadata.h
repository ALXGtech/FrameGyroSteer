#pragma once

#include <cstddef>
#include <cstdint>

namespace fgs_openvr_metadata {

using ActionHandle = uint64_t;
enum InputError : int32_t {};

struct BindingInfo {
    char device_path[128];
    char input_path[128];
    char mode[128];
    char slot[128];
};

static_assert(sizeof(BindingInfo) == 512 && alignof(BindingInfo) == 1, "OpenVR binding ABI");
static_assert(offsetof(BindingInfo, device_path) == 0 && offsetof(BindingInfo, input_path) == 128 &&
              offsetof(BindingInfo, mode) == 256 && offsetof(BindingInfo, slot) == 384, "OpenVR binding offsets");
static_assert(sizeof(ActionHandle) == 8 && sizeof(InputError) == 4, "OpenVR scalar ABI");

// input007 must be separately obtained using IVRInput_007, never an IVRInput_006 pointer.
inline InputError get_action_binding_info(void *input007, ActionHandle action, BindingInfo *out,
                                          uint32_t capacity, uint32_t *count) {
    using Method = InputError (*)(void *, ActionHandle, BindingInfo *, uint32_t, uint32_t, uint32_t *);
    auto table = *static_cast<void (***)()>(input007);
    auto method = reinterpret_cast<Method>(table[23]);
    return method(input007, action, out, sizeof(BindingInfo), capacity, count);
}

} // namespace fgs_openvr_metadata
