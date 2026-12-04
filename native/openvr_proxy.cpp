#include "openvr.h"
#include <cstddef>
#include <cstring>
#include <dlfcn.h>
#include <mutex>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "openvr_mixer.h"
#include "openvr_metadata.h"
#include "openvr_dispatch.h"
#include "openvr_011_026.h"
#include "openvr_log.h"
#include "feedback.h"

template<>
struct FgsDispatchResult<vr::EVRInputError> {
    static vr::EVRInputError inactive() { return vr::VRInputError_NoData; }
};

class Core {
public:
    virtual vr::EVRInitError Init(vr::EVRApplicationType, const char *) = 0;
    virtual void Cleanup() = 0;
    virtual vr::EVRInitError IsInterfaceVersionValid(const char *) = 0;
    virtual void *GetGenericInterface(const char *, vr::EVRInitError *) = 0;
    virtual bool BIsHmdPresent() = 0;
    virtual const char *GetEnglishStringForHmdError(vr::EVRInitError) = 0;
    virtual const char *GetIDForVRInitError(vr::EVRInitError) = 0;
};

using Fn = void (*)();
struct Session;
struct Proxy : FgsDispatchProxy {
    Session *session;
    Proxy(Fn *table, Session *owner, bool *active, std::recursive_mutex *lock)
        : FgsDispatchProxy{table, nullptr, active, lock}, session(owner) {}
};
static Fn input_table[26], system_table[47], input7_table[27], system20_table[46];
static Fn input11_table[34], system26_table[51];
static std::once_flag tables_once;
static std::recursive_mutex mutex;
struct Action {
    bool used = false, valid = false, identified = false, record_fresh = false;
    uint64_t handle = 0, device = 0, epoch = 0, origin = 0, last_ms = 0;
    uint32_t index = 0;
    char serial[128]{};
    FgsOpenvrMixer mixer;
    FgsOpenvrMixer mixer_y;
    float contribution = 0;
    float contribution_y = 0;
    unsigned component = 0;
    vr::InputAnalogActionData_t data{};
};
struct Legacy {
    bool identified = false, valid = false, modified = false;
    int axis = -1, trigger_axis = -1;
    char serial[128]{}, model[128]{};
    FgsOpenvrMixer mixer;
    FgsOpenvrMixer mixer_y;
    FgsOpenvrMixer trigger;
    void reset(uint64_t t) { mixer.reset(t); mixer_y.reset(t); trigger.reset(t); }
    uint32_t packet = 0, raw_packet = 0;
    vr::VRControllerState_t data{};
};
struct Session {
    bool live = false, synced = false;
    uint64_t epoch = 0, started_ms = 0;
    Proxy input{input_table, this, &live, &mutex}, system{system_table, this, &live, &mutex};
    Proxy input7{input7_table, this, &live, &mutex}, system20{system20_table, this, &live, &mutex};
    Proxy input11{input11_table, this, &live, &mutex}, system26{system26_table, this, &live, &mutex};
    void *metadata = nullptr;
    vr::IVRRenderModels *models = nullptr;
    unsigned char record[81]{};
    size_t record_size = 0;
    Action actions[256];
    Legacy legacy[vr::k_unMaxTrackedDeviceCount];
    FgsFeedback feedback{};
};
// Published proxies retain immutable downstream pointers even after Cleanup.
static Session sessions[8];
static size_t session_count;
static uint64_t now_ms() {
    timespec t{};
    return timespec_get(&t, TIME_UTC) == TIME_UTC && t.tv_sec >= 0 ?
        uint64_t(t.tv_sec) * 1000 + uint64_t(t.tv_nsec) / 1000000 : 0;
}
static size_t read_record(unsigned char (&bytes)[81]) {
    char path[4096];
    const char *name = std::getenv("FGS_OUTPUT_PATH");
    if (!name || !*name) {
        const char *home = std::getenv("HOME");
        if (!home || !*home) return 0;
        int n = std::snprintf(path, sizeof path, "%s/Documents/FrameGyroSteer/output.bin", home);
        if (n < 0 || size_t(n) >= sizeof path) return 0;
        name = path;
    }
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return 0;
    struct stat st{};
    ssize_t n = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && (st.st_size == 32 || st.st_size == 64 || st.st_size == 80) ? read(fd, bytes, sizeof bytes) : 0;
    close(fd);
    return n > 0 ? size_t(n) : 0;
}
static void *system_for(Proxy &p) {
    auto &s = *p.session;
    if (&p == &s.system || &p == &s.system20 || &p == &s.system26) return p.real;
    if (&p == &s.input11 && s.system26.real) return s.system26.real;
    if (&p == &s.input7 && s.system20.real) return s.system20.real;
    return s.system.real ? s.system.real : (s.system20.real ? s.system20.real : s.system26.real);
}
#define SYS(slot, method, ...) FgsSlot<slot, &vr::IVRSystem::method>::invoke(sys, __VA_ARGS__)
static bool focus(Proxy &p) {
    void *sys = system_for(p);
    if (!sys) return false;
    return sys == p.session->system26.real ? static_cast<fgs_latest::System *>(sys)->IsInputAvailable() :
        FgsSlot<39, &vr::IVRSystem::IsInputAvailable>::invoke(sys);
}
static bool property_text(void *sys, uint32_t device, vr::ETrackedDeviceProperty property, char (&text)[128]) {
    vr::ETrackedPropertyError error = vr::TrackedProp_Success;
    uint32_t n = SYS(28,GetStringTrackedDeviceProperty,device,property,text,sizeof text,&error);
    return error == vr::TrackedProp_Success && n > 1 && n <= sizeof text && text[n-1] == 0 &&
        std::memchr(text,0,n) == text+n-1;
}
static bool identity(void *sys, uint32_t device, char (&serial)[128], vr::ETrackedControllerRole expected=vr::TrackedControllerRole_LeftHand) {
    if (!sys || device >= vr::k_unMaxTrackedDeviceCount || !SYS(21,IsTrackedDeviceConnected,device) ||
        SYS(19,GetControllerRoleForTrackedDeviceIndex,device) != expected) return false;
    return property_text(sys,device,vr::Prop_SerialNumber_String,serial);
}
static Action *action_slot(Session &s, uint64_t handle, uint64_t device, bool create = false) {
    Action *empty = nullptr;
    for (auto &a : s.actions) {
        if (a.used && a.handle == handle && a.device == device) return &a;
        if (!a.used && !empty) empty = &a;
    }
    if (create && empty) {
        empty->used = true; empty->handle = handle; empty->device = device;
         empty->mixer.reset(s.started_ms); empty->mixer_y.reset(s.started_ms); return empty;
    }
    return nullptr;
}
static void clear_action(Action &a, uint64_t boundary) {
    a.mixer.reset(boundary); a.valid = false; a.identified = false;
    a.mixer_y.reset(boundary); a.contribution_y = 0;
    a.contribution = 0; a.record_fresh = false;
}
static void reset(Session &s) {
    s.synced = false;
    uint64_t boundary = now_ms();
    for (auto &a : s.actions) clear_action(a,boundary);
    for (auto &l : s.legacy) l.reset(boundary);
}
static bool bound_analog(Proxy &p, uint64_t action, uint64_t device, const vr::InputAnalogActionData_t &data,
                       vr::InputOriginInfo_t &origin, char (&serial)[128], unsigned &side) {
    auto &s = *p.session;
    if ((!s.metadata && !s.input11.real) || !data.bActive || !data.activeOrigin) {
        FGS_INPUT_STATUS(action,device,"inactive-action-or-no-origin",false,false,false); return false;
    }
    uint64_t left = 0;
    auto origin_error = &p == &s.input11 ?
        static_cast<fgs_latest::Input *>(p.real)->GetOriginTrackedDeviceInfo(data.activeOrigin,&origin,sizeof origin) :
        FgsSlot<22,&vr::IVRInput::GetOriginTrackedDeviceInfo>::invoke(p.real,data.activeOrigin,&origin,sizeof origin);
    if (origin_error != vr::VRInputError_None) return false;
    void *sys=system_for(p);
    if (!sys || origin.trackedDeviceIndex >= vr::k_unMaxTrackedDeviceCount) return false;
    auto role=FgsSlot<19,&vr::IVRSystem::GetControllerRoleForTrackedDeviceIndex>::invoke(sys,origin.trackedDeviceIndex);
    if (role!=vr::TrackedControllerRole_LeftHand && role!=vr::TrackedControllerRole_RightHand) return false;
    side=role==vr::TrackedControllerRole_RightHand ? 2u : 0u;
    const char *hand_path=side ? "/user/hand/right" : "/user/hand/left";
    bool named = std::memchr(origin.rchRenderModelComponentName,0,sizeof origin.rchRenderModelComponentName) != nullptr;
    bool trigger = named && !std::strcmp(origin.rchRenderModelComponentName,"trigger");
    if (FgsSlot<3,&vr::IVRInput::GetInputSourceHandle>::invoke(p.real,hand_path, &left) != vr::VRInputError_None || !left || (device && device != left) ||
        origin_error != vr::VRInputError_None ||
        origin.devicePath != left || !identity(sys, origin.trackedDeviceIndex, serial,role) ||
        !named || (!trigger && std::strcmp(origin.rchRenderModelComponentName,"thumbstick") &&
         std::strcmp(origin.rchRenderModelComponentName,"joystick"))) {
        if (FGS_INPUT_STATUS(action,device,"left-origin-or-component-rejected",false,false,false))
            FGS_LOG(input,"origin action={} error={} device_path={} left={} index={} component={}",action,int(origin_error),origin.devicePath,left,origin.trackedDeviceIndex,std::string_view(origin.rchRenderModelComponentName,strnlen(origin.rchRenderModelComponentName,128)));
        return false;
    }
    fgs_openvr_metadata::BindingInfo info[8]{};
    uint32_t count = 0;
    if (&p == &s.input11 || !s.metadata) {
        fgs_latest::InputBindingInfo modern[8]{};
        if (!s.input11.real || static_cast<fgs_latest::Input *>(s.input11.real)->GetActionBindingInfo(action,modern,sizeof modern[0],8,&count) != vr::VRInputError_None || !count || count>8) {
            if (FGS_INPUT_STATUS(action,device,"binding-count-or-query-rejected",false,false,false))
                FGS_LOG(input,"binding-count action={} count={}",action,count);
            return false;
        }
        for (uint32_t n=0;n<count;++n) std::memcpy(&info[n],&modern[n],sizeof info[n]);
    } else if (fgs_openvr_metadata::get_action_binding_info(s.metadata, action, info, 8, &count) != 0 || !count || count>8) {
        FGS_INPUT_STATUS(action,device,"binding-count-or-query-rejected",false,false,false); return false;
    }
    // Origin and optional restriction already resolve the physical left controller.
    // One left stick plus a right-hand binding is shared, not ambiguous for this read.
    uint32_t left_sources=0;
    for (uint32_t n=0;n<count;++n) {
        const auto &b=info[n];
        if (!std::memchr(b.device_path,0,128) || !std::memchr(b.input_path,0,128) ||
            !std::memchr(b.mode,0,128) || !std::memchr(b.slot,0,128) ||
            !b.device_path[0] || !b.input_path[0] || !b.mode[0] || !b.slot[0]) return false;
        if (std::strcmp(b.device_path,hand_path)) {
            if (trigger && (!device || std::strcmp(b.device_path,side ? "/user/hand/left" : "/user/hand/right"))) return false;
            continue;
        }
        if (trigger) {
            if ((std::strcmp(b.input_path,"/input/trigger") && std::strcmp(b.input_path,"/input/trigger/value")) ||
                std::strcmp(b.mode,"trigger") || (std::strcmp(b.slot,"pull") && std::strcmp(b.slot,"value"))) return false;
        } else if ((std::strcmp(b.input_path,"/input/thumbstick") && std::strcmp(b.input_path,"/input/joystick")) ||
            std::strcmp(b.mode,"joystick") || std::strcmp(b.slot,"position")) return false;
        ++left_sources;
    }
    const bool matched=left_sources==1;
    if (!matched) {
        if (FGS_INPUT_STATUS(action,device,"binding-fields-rejected",false,false,false))
            FGS_LOG(input,"binding action={} count={} matching_left_sources={}",action,count,left_sources);
    }
    if (trigger) side=4+side/2;
    return matched;
}
static void evaluate_action(Proxy &p, uint64_t action, uint64_t device, vr::InputAnalogActionData_t *data) {
    auto &s = *p.session;
    uint64_t now = now_ms();
    Action *a = action_slot(s,action,device);
    bool focused = focus(p);
    if (!focused) reset(s);
    vr::InputOriginInfo_t origin{}; char serial[128]{};
    unsigned side=0;
    bool eligible = focused && s.synced && std::isfinite(data->x) && std::isfinite(data->deltaX) &&
        std::isfinite(data->y) && std::isfinite(data->deltaY) && bound_analog(p, action, device, *data, origin, serial,side);
    if (!eligible) {
        if (!focused || !s.synced) FGS_INPUT_STATUS(action,device,focused ? "action-state-not-synced" : "no-scene-input-focus",false,false,false);
        if (a) clear_action(*a,now);
        return;
    }
    if (!a) a = action_slot(s,action,device,true);
    if (!a) return;
    bool same = a->identified && a->component == side && a->origin == data->activeOrigin && a->index == origin.trackedDeviceIndex &&
        !std::strcmp(a->serial, serial);
    if (now < a->last_ms || (a->identified && !same)) { clear_action(*a,now); return; }
    a->last_ms = now;
    a->identified = true; a->component = side; a->origin = data->activeOrigin; a->index = origin.trackedDeviceIndex;
    std::memcpy(a->serial, serial, sizeof serial);
    int active = 0; double gyro = 0;
    unsigned char rx[32]{}, ry[32]{};
    bool trigger=side>=4;
    size_t nx=fgs_project(s.record,s.record_size,side,rx), ny=trigger ? 0 : fgs_project(s.record,s.record_size,side+1,ry);
    bool fresh = fgs_record(rx,nx,2,now,&active,&gyro);
    if (a->valid && a->epoch == s.epoch && (fresh || !a->record_fresh)) { *data = a->data; return; }
    float baseline = data->x;
    float mixed = float(a->mixer.apply(baseline,rx,nx,now,true,trigger));
    float baseline_y=data->y, mixed_y=trigger ? baseline_y : float(a->mixer_y.apply(baseline_y,ry,ny,now,true));
    float contribution_y=mixed_y-baseline_y;
    float contribution = mixed - baseline;
    if (FGS_INPUT_STATUS(action,device,!fresh ? "record-missing-invalid-or-expired" : !active ? "inactive-record" : contribution!=0 ? "mixed" : "eligible-but-awaiting-rearm-or-zero",fresh,active!=0,contribution!=0))
        FGS_LOG(input,"analog action={} restriction={} baseline_x={} mixed_x={} y={} gyro={}",action,device,baseline,mixed,data->y,gyro);
    if (contribution != 0 || a->contribution != 0) data->deltaX += contribution - a->contribution;
    if (contribution != a->contribution) data->fUpdateTime = 0;
    if (contribution_y != 0 || a->contribution_y != 0) data->deltaY += contribution_y-a->contribution_y;
    if (contribution_y != a->contribution_y) data->fUpdateTime = 0;
    data->y=mixed_y; a->contribution_y=contribution_y;
    data->x = mixed; a->contribution = contribution;
    a->data = *data; a->epoch = s.epoch; a->valid = true; a->record_fresh = fresh;
}
static vr::EVRInputError update(Proxy *p, vr::VRActiveActionSet_t *sets, uint32_t size, uint32_t count) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return vr::VRInputError_NoData;
    auto err = FgsSlot<4, &vr::IVRInput::UpdateActionState>::invoke(p->real,sets,size,count);
    auto &s = *p->session;
    if (err != vr::VRInputError_None || !focus(*p)) {
        FGS_INPUT_STATUS(0,0,err!=vr::VRInputError_None ? "update-action-state-error" : "no-scene-input-focus",false,false,false);
        reset(s); return err;
    }
    ++s.epoch; s.synced = true; s.record_size = read_record(s.record);
    // Tracked actions advance on every sync, including epochs the game does not read.
    for (auto &a : s.actions) if (a.used) {
        vr::InputAnalogActionData_t raw{};
        auto result = FgsSlot<6, &vr::IVRInput::GetAnalogActionData>::invoke(p->real,a.handle,&raw,sizeof raw,a.device);
        if (result != vr::VRInputError_None) clear_action(a,now_ms());
        else evaluate_action(*p,a.handle,a.device,&raw);
    }
    return err;
}
static vr::EVRInputError analog(Proxy *p, vr::VRActionHandle_t action, vr::InputAnalogActionData_t *data, uint32_t size, vr::VRInputValueHandle_t device) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return vr::VRInputError_NoData;
    auto err = FgsSlot<6, &vr::IVRInput::GetAnalogActionData>::invoke(p->real,action,data,size,device);
    auto &s = *p->session;
    if (err != vr::VRInputError_None || !data || size != sizeof *data) {
        if (auto *a = action_slot(s,action,device)) clear_action(*a,now_ms());
        return err;
    }
    evaluate_action(*p,action,device,data);
    auto *slot=action_slot(s,action,device);
    if (slot && slot->valid && slot->epoch==s.epoch && data->bActive) {
        uint64_t now=now_ms();
        if (slot->component>=4) fgs_feedback_trigger(&s.feedback,slot->component-4,s.epoch,now,data->x);
        else fgs_feedback(&s.feedback,slot->component/2,now,data->x,data->y);
    }
    return err;
}
static int legacy_axis(Session &s, void *sys, uint32_t device, char (&model)[128], bool trigger=false) {
    if (!s.models || !property_text(sys,device,vr::Prop_RenderModelName_String,model)) return -1;
    int axis = -1;
    for (uint32_t i=0;i<vr::k_unControllerStateAxisCount;++i) {
        vr::ETrackedPropertyError error = vr::TrackedProp_Success;
        auto type = SYS(24,GetInt32TrackedDeviceProperty,device,vr::ETrackedDeviceProperty(vr::Prop_Axis0Type_Int32+i),&error);
        if (error != vr::TrackedProp_Success) return -1;
        if (type == (trigger ? vr::k_eControllerAxis_Trigger : vr::k_eControllerAxis_Joystick)) { if (axis >= 0) return -1; axis = int(i); }
    }
    if (axis < 0) return -1;
    uint32_t count = s.models->GetComponentCount(model);
    if (!count || count > 64) return -1;
    const uint64_t mask = uint64_t(1) << (vr::k_EButton_Axis0+axis);
    uint32_t matches = 0;
    for (uint32_t i=0;i<count;++i) {
        char component[128]{};
        uint32_t n = s.models->GetComponentName(model,i,component,sizeof component);
        if (n <= 1 || n > sizeof component || component[n-1] || std::memchr(component,0,n) != component+n-1) return -1;
        uint64_t associated = s.models->GetComponentButtonMask(model,component);
        if (!(associated & mask)) continue;
        if (associated != mask || (trigger ? std::strcmp(component,"trigger") != 0 :
            std::strcmp(component,"thumbstick") && std::strcmp(component,"joystick"))) return -1;
        ++matches;
    }
    return matches == 1 ? axis : -1;
}
static void legacy_packet(Legacy &l, vr::VRControllerState_t &data, bool modified) {
    if (!l.modified && !modified) { l.data = data; l.raw_packet = data.unPacketNum; l.valid = true; return; }
    bool changed = !l.valid || l.raw_packet != data.unPacketNum || l.data.ulButtonPressed != data.ulButtonPressed ||
        l.data.ulButtonTouched != data.ulButtonTouched;
    for (uint32_t i=0;i<vr::k_unControllerStateAxisCount;++i)
        changed = changed || data.rAxis[i].x != l.data.rAxis[i].x || data.rAxis[i].y != l.data.rAxis[i].y;
    if (!l.modified) l.packet = data.unPacketNum;
    if (changed) ++l.packet;
    l.raw_packet = data.unPacketNum; data.unPacketNum = l.packet;
    // Keep this identity's packet namespace after OFF to avoid counter collisions.
    l.data = data; l.valid = true; l.modified = true;
}
static void mix_legacy(Proxy *p, uint32_t device, vr::VRControllerState_t *data, uint32_t size, bool ok) {
    auto &s = *p->session;
    if (!s.live || device >= vr::k_unMaxTrackedDeviceCount) return;
    auto &l = s.legacy[device];
    uint64_t now = now_ms();
    if (!ok || !data || size != sizeof *data) { l.reset(now); return; }
    char serial[128]{};
    void *sys = system_for(*p);
    if (!sys) return;
    auto role=FgsSlot<19,&vr::IVRSystem::GetControllerRoleForTrackedDeviceIndex>::invoke(sys,device);
    unsigned side=role==vr::TrackedControllerRole_RightHand ? 2u : 0u;
    if ((role!=vr::TrackedControllerRole_LeftHand && role!=vr::TrackedControllerRole_RightHand) || !identity(sys,device,serial,role)) {
        FGS_INPUT_STATUS(0,device,"legacy-device-not-left-or-unidentified",false,false,false);
        l = Legacy{}; l.reset(now); return;
    }
    if (l.identified && std::strcmp(l.serial,serial)) { l = Legacy{}; l.reset(now); }
    if (!l.identified) { l.reset(s.started_ms); l.identified = true; std::memcpy(l.serial,serial,sizeof serial); }
    bool focused = focus(*p);
    if (!focused) reset(s);
    if (!focused) { legacy_packet(l,*data,false); return; }
    char model[128]{}, trigger_model[128]{};
    int axis = focused ? legacy_axis(s,sys,device,model) : -1;
    int t = legacy_axis(s,sys,device,trigger_model,true);
    if (l.axis >= 0 && (l.axis != axis || std::strcmp(l.model,model))) l.reset(now);
    l.axis = axis; std::memcpy(l.model,model,sizeof model);
    unsigned char raw[81]{}, bytes[32]{}, bytes_y[32]{}, bt[32]{}; size_t raw_n = read_record(raw);
    size_t n=fgs_project(raw,raw_n,side,bytes), n_y=fgs_project(raw,raw_n,side+1,bytes_y);
    bool modified=false;
    if (axis >= 0 && std::isfinite(data->rAxis[axis].x) && std::isfinite(data->rAxis[axis].y)) {
        float baseline = data->rAxis[axis].x, baseline_y=data->rAxis[axis].y;
        data->rAxis[axis].x = float(l.mixer.apply(baseline,bytes,n,now,true));
        data->rAxis[axis].y = float(l.mixer_y.apply(baseline_y,bytes_y,n_y,now,true));
        modified = data->rAxis[axis].x != baseline || data->rAxis[axis].y != baseline_y;
        fgs_feedback(&s.feedback,side/2,now,data->rAxis[axis].x,data->rAxis[axis].y);
    } else { l.mixer.reset(now); l.mixer_y.reset(now); }
    if (l.trigger_axis >= 0 && l.trigger_axis != t) l.trigger.reset(now);
    l.trigger_axis=t;
    if (t>=0 && std::isfinite(data->rAxis[t].x)) {
        size_t nt=fgs_project(raw,raw_n,4+side/2,bt);
        float baseline=data->rAxis[t].x;
        data->rAxis[t].x=float(l.trigger.apply(baseline,bt,nt,now,true,true));
        modified = modified || data->rAxis[t].x != baseline;
        if (nt) fgs_feedback_trigger(&s.feedback,side/2,fgs_u64(bt+16),now,data->rAxis[t].x);
    } else l.trigger.reset(now);
#ifdef FGS_OPENVR_LOGGING
    if (FGS_LOG_ON(input)) {
        int active=0; double gyro=0;
        bool fresh=fgs_record(bytes,n,2,now,&active,&gyro);
        FGS_INPUT_STATUS(0,device,!fresh ? "record-missing-invalid-or-expired" : !active ? "inactive-record" : modified ? "mixed" : "eligible-but-awaiting-rearm-or-zero",fresh,active!=0,modified);
    }
#endif
    legacy_packet(l,*data,modified);
}
static bool state(Proxy *p, uint32_t device, vr::VRControllerState_t *data, uint32_t size) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return false;
    bool ok = p == &p->session->system26 ? static_cast<fgs_latest::System *>(p->real)->GetControllerState(device,data,size) :
        FgsSlot<34, &vr::IVRSystem::GetControllerState>::invoke(p->real,device,data,size);
    mix_legacy(p,device,data,size,ok); return ok;
}
static bool pose(Proxy *p, vr::ETrackingUniverseOrigin origin, uint32_t device, vr::VRControllerState_t *data, uint32_t size, vr::TrackedDevicePose_t *out) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return false;
    bool ok = p == &p->session->system26 ? static_cast<fgs_latest::System *>(p->real)->GetControllerStateWithPose(origin,device,data,size,out) :
        FgsSlot<35, &vr::IVRSystem::GetControllerStateWithPose>::invoke(p->real,origin,device,data,size,out);
    mix_legacy(p,device,data,size,ok); return ok;
}
static vr::EVRInputError binding_info(Proxy *p, uint64_t action, fgs_openvr_metadata::BindingInfo *out,
                                     uint32_t size, uint32_t capacity, uint32_t *count) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return vr::VRInputError_NoData;
    using Method = vr::EVRInputError (*)(void *, uint64_t, fgs_openvr_metadata::BindingInfo *, uint32_t, uint32_t, uint32_t *);
    auto table = *static_cast<Fn **>(p->real);
    return reinterpret_cast<Method>(table[23])(p->real,action,out,size,capacity,count);
}
#ifdef FGS_OPENVR_LOGGING
// Observers only: preserve downstream results and payloads exactly.
static vr::EVRInputError action_handle(Proxy *p, const char *name, vr::VRActionHandle_t *out) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return vr::VRInputError_NoData;
    auto error=FgsSlot<2,&vr::IVRInput::GetActionHandle>::invoke(p->real,name,out);
    if (error==vr::VRInputError_None && out && FGS_LOG_ON(input)) fgs_log::action_name(*out,name);
    return error;
}
static vr::EVRInputError digital_data(Proxy *p, vr::VRActionHandle_t action, vr::InputDigitalActionData_t *out,
                                     uint32_t size, vr::VRInputValueHandle_t device) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if (!p->session->live) return vr::VRInputError_NoData;
    auto error=FgsSlot<5,&vr::IVRInput::GetDigitalActionData>::invoke(p->real,action,out,size,device);
    if (error==vr::VRInputError_None && out && size==sizeof *out && FGS_LOG_ON(input))
        fgs_log::digital(action,device,out->activeOrigin,out->bActive,out->bState,out->bChanged,out->fUpdateTime);
    return error;
}
#endif
static void setup_tables() {
#define INPUT(slot, method) FgsSlot<slot, &vr::IVRInput::method>::address()
    const Fn inputs[] = {
        INPUT(0,SetActionManifestPath), INPUT(1,GetActionSetHandle), INPUT(2,GetActionHandle), INPUT(3,GetInputSourceHandle),
        INPUT(4,UpdateActionState), INPUT(5,GetDigitalActionData), INPUT(6,GetAnalogActionData),
        INPUT(7,GetPoseActionDataRelativeToNow), INPUT(8,GetPoseActionDataForNextFrame), INPUT(9,GetSkeletalActionData),
        INPUT(10,GetBoneCount), INPUT(11,GetBoneHierarchy), INPUT(12,GetBoneName), INPUT(13,GetSkeletalReferenceTransforms),
        INPUT(14,GetSkeletalTrackingLevel), INPUT(15,GetSkeletalBoneData), INPUT(16,GetSkeletalSummaryData),
        INPUT(17,GetSkeletalBoneDataCompressed), INPUT(18,DecompressSkeletalBoneData), INPUT(19,TriggerHapticVibrationAction),
        INPUT(20,GetActionOrigins), INPUT(21,GetOriginLocalizedName), INPUT(22,GetOriginTrackedDeviceInfo),
        INPUT(23,ShowActionOrigins), INPUT(24,ShowBindingsForActionSet), INPUT(25,IsUsingLegacyInput)
    };
    input7_table[24] = INPUT(24,ShowActionOrigins);
    input7_table[25] = INPUT(25,ShowBindingsForActionSet);
    input7_table[26] = INPUT(26,IsUsingLegacyInput);
#undef INPUT
#define SYSTEM(slot, method) FgsSlot<slot, &vr::IVRSystem::method>::address()
    const Fn systems[] = {
        SYSTEM(0,GetRecommendedRenderTargetSize), SYSTEM(1,GetProjectionMatrix), SYSTEM(2,GetProjectionRaw),
        SYSTEM(3,ComputeDistortion), SYSTEM(4,GetEyeToHeadTransform), SYSTEM(5,GetTimeSinceLastVsync), SYSTEM(6,GetD3D9AdapterIndex),
        SYSTEM(7,GetDXGIOutputInfo), SYSTEM(8,GetOutputDevice), SYSTEM(9,IsDisplayOnDesktop), SYSTEM(10,SetDisplayVisibility),
        SYSTEM(11,GetDeviceToAbsoluteTrackingPose), SYSTEM(12,ResetSeatedZeroPose), SYSTEM(13,GetSeatedZeroPoseToStandingAbsoluteTrackingPose),
        SYSTEM(14,GetRawZeroPoseToStandingAbsoluteTrackingPose), SYSTEM(15,GetSortedTrackedDeviceIndicesOfClass),
        SYSTEM(16,GetTrackedDeviceActivityLevel), SYSTEM(17,ApplyTransform), SYSTEM(18,GetTrackedDeviceIndexForControllerRole),
        SYSTEM(19,GetControllerRoleForTrackedDeviceIndex), SYSTEM(20,GetTrackedDeviceClass), SYSTEM(21,IsTrackedDeviceConnected),
        SYSTEM(22,GetBoolTrackedDeviceProperty), SYSTEM(23,GetFloatTrackedDeviceProperty), SYSTEM(24,GetInt32TrackedDeviceProperty),
        SYSTEM(25,GetUint64TrackedDeviceProperty), SYSTEM(26,GetMatrix34TrackedDeviceProperty), SYSTEM(27,GetArrayTrackedDeviceProperty),
        SYSTEM(28,GetStringTrackedDeviceProperty), SYSTEM(29,GetPropErrorNameFromEnum), SYSTEM(30,PollNextEvent),
        SYSTEM(31,PollNextEventWithPose), SYSTEM(32,GetEventTypeNameFromEnum), SYSTEM(33,GetHiddenAreaMesh),
        SYSTEM(34,GetControllerState), SYSTEM(35,GetControllerStateWithPose), SYSTEM(36,TriggerHapticPulse),
        SYSTEM(37,GetButtonIdNameFromEnum), SYSTEM(38,GetControllerAxisTypeNameFromEnum), SYSTEM(39,IsInputAvailable),
        SYSTEM(40,IsSteamVRDrawingControllers), SYSTEM(41,ShouldApplicationPause), SYSTEM(42,ShouldApplicationReduceRenderingWork),
        SYSTEM(43,DriverDebugRequest), SYSTEM(44,PerformFirmwareUpdate), SYSTEM(45,AcknowledgeQuit_Exiting), SYSTEM(46,AcknowledgeQuit_UserPrompt)
    };
    system20_table[43] = SYSTEM(43,PerformFirmwareUpdate);
    system20_table[44] = SYSTEM(44,AcknowledgeQuit_Exiting);
    system20_table[45] = SYSTEM(45,AcknowledgeQuit_UserPrompt);
#undef SYSTEM
    static_assert(sizeof inputs == sizeof input_table && sizeof systems == sizeof system_table, "Pinned interface method counts");
    std::memcpy(input_table, inputs, sizeof inputs);
    std::memcpy(system_table, systems, sizeof systems);
    input_table[4] = reinterpret_cast<Fn>(update);
    input_table[6] = reinterpret_cast<Fn>(analog);
#ifdef FGS_OPENVR_LOGGING
    input_table[2] = reinterpret_cast<Fn>(action_handle);
    input_table[5] = reinterpret_cast<Fn>(digital_data);
#endif
    system_table[34] = reinterpret_cast<Fn>(state);
    system_table[35] = reinterpret_cast<Fn>(pose);
    std::memcpy(input7_table,input_table,23*sizeof(Fn));
    input7_table[23] = reinterpret_cast<Fn>(binding_info);
    std::memcpy(system20_table,system_table,43*sizeof(Fn));
#define LINPUT(method) FgsDispatch<&fgs_latest::Input::method>::address()
    const Fn latest_inputs[] = {
        LINPUT(SetActionManifestPath), LINPUT(GetActionSetHandle), LINPUT(GetActionHandle), LINPUT(GetInputSourceHandle),
        LINPUT(UpdateActionState), LINPUT(GetDigitalActionData), LINPUT(GetAnalogActionData),
        LINPUT(GetPoseActionDataRelativeToNow), LINPUT(GetPoseActionDataForNextFrame), LINPUT(GetSkeletalActionData),
        LINPUT(GetDominantHand), LINPUT(SetDominantHand), LINPUT(GetEyeTrackingDataRelativeToNow), LINPUT(GetEyeTrackingDataForNextFrame),
        LINPUT(GetBoneCount), LINPUT(GetBoneHierarchy), LINPUT(GetBoneName), LINPUT(GetSkeletalReferenceTransforms),
        LINPUT(GetSkeletalTrackingLevel), LINPUT(GetSkeletalBoneData), LINPUT(GetSkeletalSummaryData),
        LINPUT(GetSkeletalBoneDataCompressed), LINPUT(DecompressSkeletalBoneData), LINPUT(TriggerHapticVibrationAction),
        LINPUT(GetActionOrigins), LINPUT(GetOriginLocalizedName), LINPUT(GetOriginTrackedDeviceInfo), LINPUT(GetActionBindingInfo),
        LINPUT(ShowActionOrigins), LINPUT(ShowBindingsForActionSet), LINPUT(GetComponentStateForBinding), LINPUT(IsUsingLegacyInput),
        LINPUT(OpenBindingUI), LINPUT(GetBindingVariant)
    };
#undef LINPUT
#define LSYSTEM(method) FgsDispatch<&fgs_latest::System::method>::address()
    const Fn latest_systems[] = {
        LSYSTEM(GetRecommendedRenderTargetSize), LSYSTEM(GetProjectionMatrix), LSYSTEM(GetProjectionRaw),
        LSYSTEM(ComputeDistortion), LSYSTEM(ComputeDistortionSet), LSYSTEM(GetEyeToHeadTransform), LSYSTEM(GetTimeSinceLastVsync),
        LSYSTEM(GetD3D9AdapterIndex), LSYSTEM(GetDXGIOutputInfo), LSYSTEM(GetOutputDevice), LSYSTEM(IsDisplayOnDesktop),
        LSYSTEM(SetDisplayVisibility), LSYSTEM(GetDeviceToAbsoluteTrackingPose), LSYSTEM(GetSeatedZeroPoseToStandingAbsoluteTrackingPose),
        LSYSTEM(GetRawZeroPoseToStandingAbsoluteTrackingPose), LSYSTEM(GetSortedTrackedDeviceIndicesOfClass), LSYSTEM(GetTrackedDeviceActivityLevel),
        LSYSTEM(ApplyTransform), LSYSTEM(GetTrackedDeviceIndexForControllerRole), LSYSTEM(GetControllerRoleForTrackedDeviceIndex),
        LSYSTEM(GetTrackedDeviceClass), LSYSTEM(IsTrackedDeviceConnected), LSYSTEM(GetBoolTrackedDeviceProperty),
        LSYSTEM(GetFloatTrackedDeviceProperty), LSYSTEM(GetInt32TrackedDeviceProperty), LSYSTEM(GetUint64TrackedDeviceProperty),
        LSYSTEM(GetMatrix34TrackedDeviceProperty), LSYSTEM(GetArrayTrackedDeviceProperty), LSYSTEM(GetStringTrackedDeviceProperty),
        LSYSTEM(GetPropErrorNameFromEnum), LSYSTEM(PollNextEvent), LSYSTEM(PollNextEventWithPose), LSYSTEM(PollNextEventWithPoseAndOverlays),
        LSYSTEM(GetEventTypeNameFromEnum), LSYSTEM(GetHiddenAreaMesh), LSYSTEM(GetEyeTrackedFoveationCenter),
        LSYSTEM(GetEyeTrackedFoveationCenterForProjection), LSYSTEM(GetControllerState), LSYSTEM(GetControllerStateWithPose),
        LSYSTEM(TriggerHapticPulse), LSYSTEM(GetButtonIdNameFromEnum), LSYSTEM(GetControllerAxisTypeNameFromEnum),
        LSYSTEM(IsInputAvailable), LSYSTEM(IsSteamVRDrawingControllers), LSYSTEM(ShouldApplicationPause), LSYSTEM(ShouldApplicationReduceRenderingWork),
        LSYSTEM(PerformFirmwareUpdate), LSYSTEM(AcknowledgeQuit_Exiting), LSYSTEM(GetAppContainerFilePaths), LSYSTEM(GetRuntimeVersion), LSYSTEM(SetSDKVersion)
    };
#undef LSYSTEM
    static_assert(sizeof latest_inputs == sizeof input11_table && sizeof latest_systems == sizeof system26_table, "Input011/System026 method counts");
    std::memcpy(input11_table,latest_inputs,sizeof latest_inputs);
    std::memcpy(system26_table,latest_systems,sizeof latest_systems);
    input11_table[4] = reinterpret_cast<Fn>(update); input11_table[6] = reinterpret_cast<Fn>(analog);
#ifdef FGS_OPENVR_LOGGING
    input11_table[2] = reinterpret_cast<Fn>(action_handle);
    input11_table[5] = reinterpret_cast<Fn>(digital_data);
#endif
    system26_table[37] = reinterpret_cast<Fn>(state); system26_table[38] = reinterpret_cast<Fn>(pose);
}
class ProxyCore : public Core {
    Core *real_;
    Session *session_ = nullptr;
    void *get(const char *name) {
        vr::EVRInitError e = vr::VRInitError_None;
        if (real_->IsInterfaceVersionValid(name) != vr::VRInitError_None) return nullptr;
        void *p = real_->GetGenericInterface(name,&e); return e == vr::VRInitError_None ? p : nullptr;
    }
public:
    explicit ProxyCore(Core *real) : real_(real) {}
    bool wraps(void *p) const { return real_ == p; }
    vr::EVRInitError Init(vr::EVRApplicationType type, const char *s) override {
        std::lock_guard<std::recursive_mutex> lock(mutex);
        auto err = real_->Init(type, s);
        FGS_LOG(bridge,"Init type={} error={}",int(type),int(err));
        // Independent loaders share the backend core. A repeated successful Init is
        // not Cleanup: cached render proxies and subsequent input lookups stay live.
        if (session_ && session_->live && err == vr::VRInitError_None) {
            reset(*session_);
            session_->started_ms = now_ms();
            FGS_LOG(bridge,"repeated Init preserved live scene proxies; type={}",int(type));
            return err;
        }
        if (session_) { session_->live = false; reset(*session_); session_ = nullptr; }
        if (err == vr::VRInitError_None && type == vr::VRApplication_Scene && session_count < 8) {
            std::call_once(tables_once,setup_tables);
            session_ = &sessions[session_count++];
            session_->started_ms = now_ms();
            session_->input.real = get("IVRInput_006"); session_->system.real = get("IVRSystem_019");
            session_->input7.real = get("IVRInput_007"); session_->system20.real = get("IVRSystem_020");
            session_->input11.real = get("IVRInput_011"); session_->system26.real = get("IVRSystem_026");
            session_->metadata = session_->input7.real; session_->live = true;
            session_->models = static_cast<vr::IVRRenderModels *>(get("IVRRenderModels_006"));
            FGS_LOG(bridge,"scene interfaces input006={} input007={} input011={} system019={} system020={} system026={}",session_->input.real!=nullptr,session_->input7.real!=nullptr,session_->input11.real!=nullptr,session_->system.real!=nullptr,session_->system20.real!=nullptr,session_->system26.real!=nullptr);
        }
        return err;
    }
    void Cleanup() override {
        std::lock_guard<std::recursive_mutex> lock(mutex);
        if (session_) { session_->live = false; reset(*session_); session_ = nullptr; }
        real_->Cleanup();
    }
    vr::EVRInitError IsInterfaceVersionValid(const char *s) override {
        std::lock_guard<std::recursive_mutex> lock(mutex); return real_->IsInterfaceVersionValid(s);
    }
    void *GetGenericInterface(const char *s, vr::EVRInitError *e) override {
        std::lock_guard<std::recursive_mutex> lock(mutex);
        void *raw = real_->GetGenericInterface(s, e);
        FGS_LOG(bridge,"GetGenericInterface name={} raw={} session={}",s ? s : "(null)",raw,session_ && session_->live);
        if (!session_ || !session_->live || !raw || !s || (e && *e != vr::VRInitError_None)) return raw;
        Proxy *p = nullptr;
        if (!std::strcmp(s, "IVRInput_006")) p = &session_->input;
        else if (!std::strcmp(s, "IVRSystem_019")) p = &session_->system;
        else if (!std::strcmp(s, "IVRInput_007")) p = &session_->input7;
        else if (!std::strcmp(s, "IVRSystem_020")) p = &session_->system20;
        else if (!std::strcmp(s, "IVRInput_011")) p = &session_->input11;
        else if (!std::strcmp(s, "IVRSystem_026")) p = &session_->system26;
        if (!p) return raw;
        if (p->real != raw) { reset(*session_); return raw; }
        return p;
    }
    bool BIsHmdPresent() override {
        std::lock_guard<std::recursive_mutex> lock(mutex); return real_->BIsHmdPresent();
    }
    const char *GetEnglishStringForHmdError(vr::EVRInitError e) override {
        std::lock_guard<std::recursive_mutex> lock(mutex); return real_->GetEnglishStringForHmdError(e);
    }
    const char *GetIDForVRInitError(vr::EVRInitError e) override {
        std::lock_guard<std::recursive_mutex> lock(mutex); return real_->GetIDForVRInitError(e);
    }
};
#if defined(FGS_LINKED_FAKE_BACKEND) && !defined(FGS_FAKE_BACKEND)
#error FGS_LINKED_FAKE_BACKEND requires FGS_FAKE_BACKEND
#endif
#ifdef FGS_LINKED_FAKE_BACKEND
extern "C" void *fake_factory(const char *, int *);
extern "C" void *fake_legacy_factory(const char *, int *);
#endif
extern "C" __attribute__((visibility("default"))) void *HmdSystemFactory(const char *name, int *error) {
    using Factory = void *(*)(const char *, int *);
#ifdef FGS_LINKED_FAKE_BACKEND
    static Factory factory = &fake_legacy_factory;
#elif defined(FGS_FAKE_BACKEND)
    static Factory factory = reinterpret_cast<Factory>(dlsym(RTLD_DEFAULT, "fake_legacy_factory"));
#else
    static void *library = dlopen("/opt/steamvr/bin/linuxarm64/vrclient.so", RTLD_NOW | RTLD_LOCAL);
    static Factory factory = library ? reinterpret_cast<Factory>(dlsym(library, "HmdSystemFactory")) : nullptr;
#endif
    if (!factory) { if (error) *error = 105; return nullptr; }
    return factory(name, error);
}
extern "C" __attribute__((visibility("default"))) void *VRClientCoreFactory(const char *name, int *error) {
    FGS_LOG_INIT();
    FGS_LOG(bridge,"VRClientCoreFactory name={}",name ? name : "(null)");
    using Factory = void *(*)(const char *, int *);
#ifdef FGS_LINKED_FAKE_BACKEND
    static Factory factory = &fake_factory;
#elif defined(FGS_FAKE_BACKEND)
    static Factory factory = reinterpret_cast<Factory>(dlsym(RTLD_DEFAULT, "fake_factory"));
#else
    static void *library = dlopen("/opt/steamvr/bin/linuxarm64/vrclient.so", RTLD_NOW | RTLD_LOCAL);
    static Factory factory = library ? reinterpret_cast<Factory>(dlsym(library, "VRClientCoreFactory")) : nullptr;
#endif
    if (!factory) { if (error) *error = 105; return nullptr; }
    void *raw = factory(name, error);
    if (!raw || !name || std::strcmp(name, "IVRClientCore_003") || (error && *error)) return raw;
    static ProxyCore proxy(static_cast<Core *>(raw));
    return proxy.wraps(raw) ? &proxy : raw;
}
