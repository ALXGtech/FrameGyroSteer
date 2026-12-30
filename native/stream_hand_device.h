#pragma once
#include "stream_hand_inputs.h"
#include <array>
#include <cstdint>
#include <cstdlib>

namespace fgs {
inline vr::DriverPose_t disconnected_pose() {
    vr::DriverPose_t p{};
    p.result = vr::TrackingResult_Uninitialized;
    p.qRotation.w = p.qWorldFromDriverRotation.w = p.qDriverFromHeadRotation.w = 1.;
    return p;
}

struct PendingPose {
    vr::TrackedDeviceIndex_t index;
    vr::DriverPose_t pose;
};

struct PendingPoses {
    std::array<PendingPose, 4> items{};
    size_t count = 0;
    void push(vr::TrackedDeviceIndex_t id, const vr::DriverPose_t& p) {
        if (id == vr::k_unTrackedDeviceIndexInvalid) return;
        if (count >= items.size()) std::abort();
        items[count++] = {id, p};
    }
    template<class Backend> void flush(Backend& b) const {
        for (size_t i = 0; i < count; ++i) b.pose(items[i].index, items[i].pose);
    }
    bool empty() const { return count == 0; }
};

struct HandFrame {
    uint64_t session, source_ms, permit_ms;
    vr::DriverPose_t pose;
    Controls controls;
    std::optional<float> rx_contribution;
};

inline bool valid_orientation(const vr::HmdQuaternion_t& q) {
    const double n=q.w*q.w+q.x*q.x+q.y*q.y+q.z*q.z;
    return std::abs(1.-n)<.01;
}

inline bool valid_pose(const vr::DriverPose_t& p) {
    if (!p.deviceIsConnected || !p.poseIsValid || p.result!=vr::TrackingResult_Running_OK ||
        !std::isfinite(p.poseTimeOffset) || !valid_orientation(p.qRotation) ||
        !valid_orientation(p.qWorldFromDriverRotation) || !valid_orientation(p.qDriverFromHeadRotation)) return false;
    for (const auto* vector : {p.vecPosition,p.vecVelocity,p.vecAngularVelocity,p.vecAcceleration,
                               p.vecAngularAcceleration,p.vecWorldFromDriverTranslation,p.vecDriverFromHeadTranslation})
        for (int i=0;i<3;++i) if(!std::isfinite(vector[i])) return false;
    return true;
}

// Called on the provider's RunFrame thread. The caller, not the device, verifies
// the remote focus and session. Preview records cannot themselves grant a lease.
template<class Backend, bool Left> class HandDevice : public vr::ITrackedDeviceServerDriver {
    Backend& backend;
    HandInputs<typename Backend::Input,Left> controls;
    vr::TrackedDeviceIndex_t index=vr::k_unTrackedDeviceIndexInvalid;
    uint64_t epoch=0, revoked=0, last_source=0;
    vr::DriverPose_t pose{};
    void withdraw(PendingPoses* out = nullptr) {
        if (epoch>revoked) revoked=epoch;
        disconnect(out);
    }
public:
    vr::TrackedDeviceIndex_t device_index() const { return index; }
    // A valid pair may omit a hand temporarily without revoking the shared lease.
    void disconnect(PendingPoses* out = nullptr) {
        if (pose.deviceIsConnected) {
            pose = disconnected_pose();
            if (out) out->push(index, pose);
            else backend.pose(index, pose);
        }
    }
    explicit HandDevice(Backend& b):backend(b) {}
    vr::EVRInitError Activate(uint32_t id) override {
        if (index!=vr::k_unTrackedDeviceIndexInvalid || id>=vr::k_unMaxTrackedDeviceCount) return vr::VRInitError_Driver_Failed;
        auto own=backend.container(id);
        if (!own) return vr::VRInitError_Driver_Failed;
        const bool configured=[&]{
            if constexpr (Left) return backend.configure_left(own);
            else return backend.configure(own);
        }();
        if (!configured || !controls.activate(backend.input(),own)) return vr::VRInitError_Driver_Failed;
        index=id;
        return vr::VRInitError_None;
    }
    void deactivate(PendingPoses* out) { withdraw(out); index=vr::k_unTrackedDeviceIndexInvalid; }
    void enter_standby(PendingPoses* out) { withdraw(out); }
    void Deactivate() override { deactivate(nullptr); }
    void EnterStandby() override { enter_standby(nullptr); }
    void* GetComponent(const char*) override { return nullptr; }
    void DebugRequest(const char*,char* dest,uint32_t size) override { if(dest && size) *dest=0; }
    vr::DriverPose_t GetPose() override { return pose; }

    // IVRDriverInput::Update* is one-way IPC and never re-enters Provider callbacks.
    void neutralize_inputs() { controls.neutralize(backend.input()); }

    bool tick(uint64_t now, uint64_t verified_session, const HandFrame* f, bool pair=false, PendingPoses* out=nullptr) {
        if(index==vr::k_unTrackedDeviceIndexInvalid) return false;
        auto fresh=[now](uint64_t t){return t>0 && t<=now && now-t<120;};
        if(!f || !verified_session || verified_session!=f->session || f->session<=revoked ||
           f->session<epoch || !fresh(f->source_ms) || !fresh(f->permit_ms) || !valid_pose(f->pose) ||
           (f->session==epoch && f->source_ms<last_source)) {withdraw(out); return false;}
        if(epoch && epoch!=f->session) withdraw(out);
        epoch=f->session; last_source=f->source_ms;
        if(!controls.publish(backend.input(),f->controls,f->rx_contribution,pair)) {
            if (!pair) withdraw(out); // The pair owner clears both roles before withdrawing them.
            return false;
        }
        pose=f->pose;
        if (out) out->push(index, pose);
        else backend.pose(index, pose);
        return true;
    }
};

template<class Backend> class RightHand : public HandDevice<Backend,false> {
public:
    explicit RightHand(Backend& b):HandDevice<Backend,false>(b) {}
};

// Only used inside an OpenVR driver context. All changes target the container
// supplied to this instance by its own Activate callback.
struct ServerBackend {
    using Input=vr::IVRDriverInput;
    Input& input() {return *vr::VRDriverInput();}
    auto container(uint32_t index) {return vr::VRProperties()->TrackedDeviceToPropertyContainer(index);}
    bool configure(vr::PropertyContainerHandle_t c) { return configure_hand(c,false); }
    bool configure_left(vr::PropertyContainerHandle_t c) { return configure_hand(c,true); }
    void pose(uint32_t index,const vr::DriverPose_t& p) {vr::VRServerDriverHost()->TrackedDevicePoseUpdated(index,p,sizeof p);}
private:
    bool configure_hand(vr::PropertyContainerHandle_t c,bool left) {
        auto p=vr::VRProperties();
        return p->SetStringProperty(c,vr::Prop_ControllerType_String,"frame_controller")==vr::TrackedProp_Success &&
               p->SetStringProperty(c,vr::Prop_RenderModelName_String,left ? "{frame_controller}frame_controller_left" : "{frame_controller}frame_controller_right")==vr::TrackedProp_Success &&
               p->SetStringProperty(c,vr::Prop_ModelNumber_String,left ? "Roy_Left" : "Roy_Right")==vr::TrackedProp_Success &&
               p->SetStringProperty(c,vr::Prop_InputProfilePath_String,"{frame_controller}/input/frame_controller_profile.json")==vr::TrackedProp_Success &&
               p->SetInt32Property(c,vr::Prop_ControllerRoleHint_Int32,left ? vr::TrackedControllerRole_LeftHand : vr::TrackedControllerRole_RightHand)==vr::TrackedProp_Success &&
               p->SetInt32Property(c,vr::Prop_ControllerHandSelectionPriority_Int32,1)==vr::TrackedProp_Success;
    }
};
}
