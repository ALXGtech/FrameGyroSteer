// Linux OpenVR server driver. The publisher owns the files; this driver only reads.
#include "stream_hand_device.h"
#include <algorithm>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <limits>
#include <linux/openat2.h>
#include <mutex>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <utility>

namespace {
constexpr uint64_t ms = 1000000, trial_ns = 25000 * ms;
struct Header { char magic[4]; uint32_t version; uint64_t session, stamp; };
struct HandRecord {
    Header h;
    fgs::Controls physical;
    float tilt;
    uint32_t active;
    double position[3], wxyz[4], velocity[3], angular[3];
};
struct PairHandRecord {
    fgs::Controls stock;
    float x,y,trigger;
    uint32_t channels;
    double position[3], wxyz[4], velocity[3], angular[3];
};
struct PairRecord {
    Header h;
    uint32_t hands,reserved;
    PairHandRecord left,right;
};
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);
static_assert(std::numeric_limits<float>::is_iec559 && std::numeric_limits<double>::is_iec559);
static_assert(sizeof(Header)==24 && sizeof(HandRecord)==296 && offsetof(HandRecord,position)==192);
static_assert(sizeof(PairHandRecord)==280 && offsetof(PairHandRecord,channels)==172 &&
              offsetof(PairHandRecord,position)==176);
static_assert(sizeof(PairRecord)==592 && offsetof(PairRecord,left)==32 && offsetof(PairRecord,right)==312);

enum class Mode : uint32_t { trial=1, manual_desktop=2, streaming_pair=3 };
constexpr uint32_t left_bit=1, right_bit=2, both_hands=left_bit|right_bit;

struct Frame {
    Mode mode;
    uint64_t session,source_ms,permit_ms;
    uint32_t mask;
    fgs::HandFrame left,right;
};

struct Fd {
    int n;
    explicit Fd(int fd=-1):n(fd) {}
    Fd(const Fd&) = delete;
    void operator=(const Fd&) = delete;
    ~Fd() { if (n>=0) close(n); }
};

bool private_directory(int fd) {
    struct stat s;
    return fd>=0 && fstat(fd,&s)==0 && S_ISDIR(s.st_mode) &&
        s.st_uid==geteuid() && (s.st_mode&07777)==0700;
}

bool unchanged(const struct stat& a,const struct stat& b) {
    return a.st_ctim.tv_sec==b.st_ctim.tv_sec && a.st_ctim.tv_nsec==b.st_ctim.tv_nsec &&
        a.st_mtim.tv_sec==b.st_mtim.tv_sec && a.st_mtim.tv_nsec==b.st_mtim.tv_nsec &&
        a.st_nlink==b.st_nlink && a.st_size==b.st_size;
}

// Pin the previous inode (so its number cannot be recycled) and reject edits
// to an observed record. A repeated read of the same immutable file is fine.
template<size_t Capacity> class RecordFile {
    Fd previous;
    struct stat saved{};
    unsigned char saved_bytes[Capacity]{};
public:
    template<class T> bool read_at(int dir,const char* name,T& result) {
        static_assert(sizeof(T)<=Capacity);
        for (int attempt=0;attempt<2;++attempt) {
            Fd file(openat(dir,name,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW|O_NOCTTY));
            struct stat a,b;
            if (file.n<0 || fstat(file.n,&a) || !S_ISREG(a.st_mode) || a.st_uid!=geteuid() ||
                ((a.st_mode&07777)!=0600 && (a.st_mode&07777)!=0400) || a.st_size!=sizeof(T)) return false;
            if (!a.st_nlink) continue; // Publisher replaced this inode after open.
            if (a.st_nlink!=1 || pread(file.n,&result,sizeof(T),0)!=sizeof(T) || fstat(file.n,&b)) return false;
            if (!b.st_nlink) continue;
            if (!unchanged(a,b)) return false;
            if (previous.n>=0 && a.st_dev==saved.st_dev && a.st_ino==saved.st_ino)
                return unchanged(saved,a) && memcmp(saved_bytes,&result,sizeof(T))==0;
            std::swap(file.n,previous.n);
            saved=a;
            memcpy(saved_bytes,&result,sizeof(T));
            return true;
        }
        return false;
    }
};

template<class Record> bool read_pose(const Record& r,vr::DriverPose_t& pose,bool required=true) {
    pose={}; pose.deviceIsConnected=pose.poseIsValid=true; pose.result=vr::TrackingResult_Running_OK;
    pose.qWorldFromDriverRotation.w=pose.qDriverFromHeadRotation.w=1.;
    pose.qRotation={r.wxyz[0],r.wxyz[1],r.wxyz[2],r.wxyz[3]};
    std::copy_n(r.position,3,pose.vecPosition);
    std::copy_n(r.velocity,3,pose.vecVelocity);
    std::copy_n(r.angular,3,pose.vecAngularVelocity);
    if (fgs::valid_pose(pose)) return true;
    if (required) return false;
    // A missing hand may have an all-zero pose placeholder, never published.
    const auto zero=[](double v){ return v==0; };
    return std::all_of(r.wxyz,r.wxyz+4,zero) && std::all_of(r.position,r.position+3,zero) &&
           std::all_of(r.velocity,r.velocity+3,zero) && std::all_of(r.angular,r.angular+3,zero);
}

class Ingress {
    // Keep the same inode history across protocol versions.
    RecordFile<sizeof(PairRecord)> hand;
    RecordFile<sizeof(Header)> permit;

    static bool matches(const Header& p,const Header& h,const char* magic) {
        return h.version==p.version && h.session==p.session && !memcmp(h.magic,magic,4);
    }
    static bool read_pair_hand(const PairHandRecord& r,fgs::HandFrame& f,bool left,bool required) {
        f.controls=r.stock;
        return fgs::mix_pair_controls(f.controls,left,r.channels,r.x,r.y,r.trigger) &&
               read_pose(r,f.pose,required);
    }
public:
    bool read(Frame& f) {
        const char* root=getenv("XDG_RUNTIME_DIR");
        if (!root || root[0]!='/') return false;
        open_how how{};
        how.flags=O_RDONLY|O_CLOEXEC|O_DIRECTORY;
        how.resolve=RESOLVE_NO_SYMLINKS;
        Fd runtime(syscall(SYS_openat2,AT_FDCWD,root,&how,sizeof how));
        if (!private_directory(runtime.n)) return false;
        Fd dir(openat(runtime.n,"fgs-stream-hand",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC));
        if (!private_directory(dir.n)) return false;
        Header p;
        if (!permit.read_at(dir.n,"permit",p)) return false;
        f.mode=static_cast<Mode>(p.version);
        f.session=p.session; f.permit_ms=p.stamp;
        if (f.mode==Mode::streaming_pair) {
            PairRecord r;
            if (memcmp(p.magic,"FGM3",4) || !hand.read_at(dir.n,"hand",r) ||
                !matches(p,r.h,"FGD3") || r.reserved || !r.hands || (r.hands&~both_hands)) return false;
            // One signed Z contribution may feed only one trigger at a time.
            // Both physical trigger values may still be positive.
            const auto drives_trigger=[](const PairHandRecord& h){
                return (h.channels&fgs::channel_trigger) && h.trigger>0;
            };
            if (drives_trigger(r.left) && drives_trigger(r.right)) return false;
            f.mask=r.hands; f.source_ms=r.h.stamp;
            return read_pair_hand(r.left,f.left,true,r.hands&left_bit) &&
                   read_pair_hand(r.right,f.right,false,r.hands&right_bit);
        }
        HandRecord r;
        if (!hand.read_at(dir.n,"hand",r) || r.active>1 || !std::isfinite(r.tilt) || std::abs(r.tilt)>1)
            return false;
        switch (f.mode) {
        case Mode::trial:
            if (!matches(p,r.h,"FGH1") || memcmp(p.magic,"FGP1",4)) return false;
            break;
        case Mode::manual_desktop:
            if (!matches(p,r.h,"FGD2") || memcmp(p.magic,"FGM2",4)) return false;
            break;
        default: return false;
        }
        f.mask=right_bit; f.source_ms=r.h.stamp;
        f.right.controls=r.physical;
        f.right.rx_contribution=r.active ? std::optional<float>(r.tilt) : std::nullopt;
        return fgs::valid_controls(r.physical) && read_pose(r,f.right.pose);
    }
};

struct OpenVR : fgs::ServerBackend {
    static uint64_t clock_ns() {
        timespec t;
        return clock_gettime(CLOCK_MONOTONIC,&t)==0 ? uint64_t(t.tv_sec)*1000000000+t.tv_nsec : 0;
    }
    static vr::EVRInitError init(vr::IVRDriverContext* ctx) {
        if (!ctx) return vr::VRInitError_Init_InterfaceNotFound;
        auto e=vr::InitServerDriverContext(ctx);
        if (e==vr::VRInitError_None && (!vr::VRPropertiesRaw() || !vr::VRDriverInput()))
            e=vr::VRInitError_Init_InterfaceNotFound;
        if (e!=vr::VRInitError_None) vr::CleanupDriverContext();
        return e;
    }
    static void cleanup() { vr::CleanupDriverContext(); }
    static bool add(vr::ITrackedDeviceServerDriver* d) {
        return vr::VRServerDriverHost()->TrackedDeviceAdded("fgsstream-right",vr::TrackedDeviceClass_Controller,d);
    }
    static bool add_left(vr::ITrackedDeviceServerDriver* d) {
        return vr::VRServerDriverHost()->TrackedDeviceAdded("fgsstream-left",vr::TrackedDeviceClass_Controller,d);
    }
};

template<class Host> class Provider final : public vr::IServerTrackedDeviceProvider {
    // run serializes registration and RunFrame with Cleanup. state protects all
    // internal hand fields, and is NEVER held across TrackedDeviceAdded,
    // TrackedDevicePoseUpdated, or CleanupDriverContext to avoid re-entrant deadlocks.
    std::mutex run, state;
    std::condition_variable flush_cv;
    Host host;
    std::optional<Ingress> ingress;
    bool ready=false, standby=false, cleanup_waiting=false;
    uint64_t epoch=0, revoked=0, source=0, permit=0, state_gen=0;
    uint32_t active_flushes=0;
    Mode epoch_mode=Mode::trial;
    uint32_t hand_mask=0;

    void flush_with_lock(std::unique_lock<std::mutex>& lock, const fgs::PendingPoses& poses) {
        if (poses.empty()) return;
        ++active_flushes;
        struct Guard {
            std::unique_lock<std::mutex>& l;
            uint32_t& count;
            bool& waiting;
            std::condition_variable& cv;
            ~Guard() {
                if (!l.owns_lock()) l.lock();
                if (--count == 0 && waiting) cv.notify_all();
            }
        } guard{lock, active_flushes, cleanup_waiting, flush_cv};
        lock.unlock();
        poses.flush(host);
    }

    void revoke(fgs::PendingPoses* out) {
        revoked=std::max(revoked,epoch);
        epoch=0;
        hand_mask=0;
        ++state_gen;
        left.hand.enter_standby(out);
        right.hand.enter_standby(out);
    }
    void barrier(fgs::PendingPoses* out) {
        revoke(out);
        const auto now=Host::clock_ns();
        revoked=std::max(revoked,now ? now : UINT64_MAX);
    }
    static bool timely(uint64_t now,uint64_t id,uint64_t stamp,Mode mode) {
        return id && id<=now && (mode!=Mode::trial || now-id<trial_ns) && stamp && stamp>=id/ms &&
            stamp<=now/ms && now/ms-stamp<120;
    }
    bool accept(uint64_t now,const Frame& f,fgs::PendingPoses* out) {
        if (f.session<=revoked || !timely(now,f.session,f.source_ms,f.mode) || !timely(now,f.session,f.permit_ms,f.mode)) return false;
        if (epoch==f.session) {
            if (f.mode!=epoch_mode) return false;
            // Neither channel may roll back or bridge a gap in its lease.
            if (f.source_ms<source || f.permit_ms<permit || f.source_ms-source>=120 || f.permit_ms-permit>=120) return false;
        } else if (epoch) {
            if (f.session<epoch) return false;
            revoke(out);
        }
        epoch=f.session; epoch_mode=f.mode; source=f.source_ms; permit=f.permit_ms; hand_mask=f.mask;
        return true;
    }

    template<bool Left> class Device final : public vr::ITrackedDeviceServerDriver {
        Provider& p;
        bool affects_lease() const {
            // Ignore callbacks from an offered but omitted hand. Keep the
            // legacy right-hand barrier when there is no current lease.
            return p.epoch ? (p.hand_mask&(Left ? left_bit : right_bit))!=0 : !Left;
        }
    public:
        fgs::HandDevice<Host,Left> hand;
        bool offered=false,active=false;
        explicit Device(Provider& owner):p(owner),hand(owner.host) {}
        vr::EVRInitError Activate(uint32_t index) override {
            fgs::PendingPoses poses;
            std::unique_lock lock(p.state);
            if (!p.ready || !offered || active) return vr::VRInitError_Driver_Failed;
            // Activation creates components only. It never consumes the frame
            // used for registration or grants a lease to this callback thread.
            auto e=hand.Activate(index);
            active=(e==vr::VRInitError_None);
            if (!active && affects_lease()) p.revoke(&poses);
            p.flush_with_lock(lock, poses);
            return e;
        }
        void Deactivate() override {
            fgs::PendingPoses poses;
            std::unique_lock lock(p.state);
            if (p.ready) {
                if (affects_lease()) p.barrier(&poses);
                hand.deactivate(&poses); active=false;
                ++p.state_gen;
                p.flush_with_lock(lock, poses);
            }
        }
        void EnterStandby() override {
            fgs::PendingPoses poses;
            std::unique_lock lock(p.state);
            if (p.ready && affects_lease()) {
                p.barrier(&poses);
                p.flush_with_lock(lock, poses);
            }
        }
        void* GetComponent(const char*) override { return nullptr; }
        void DebugRequest(const char*,char* out,uint32_t n) override { if (out && n) *out=0; }
        vr::DriverPose_t GetPose() override {
            std::unique_lock lock(p.state);
            auto now=Host::clock_ns();
            if (!timely(now,p.epoch,p.source,p.epoch_mode) || !timely(now,p.epoch,p.permit,p.epoch_mode)) {
                if (p.epoch) {
                    fgs::PendingPoses poses;
                    p.revoke(&poses);
                    p.flush_with_lock(lock, poses);
                }
                return {};
            }
            return hand.GetPose();
        }
        void reset(fgs::PendingPoses* out) { hand.deactivate(out); active=offered=false; }
    };
    Device<true> left{*this};
    Device<false> right{*this};

    template<bool Left> bool offer(Device<Left>& d,std::unique_lock<std::mutex>& lock) {
        if (d.offered) return true;
        d.offered=true;
        lock.unlock();
        bool added;
        if constexpr (Left) added=Host::add_left(&d);
        else added=Host::add(&d);
        lock.lock();
        if (!added) {
            fgs::PendingPoses poses;
            d.offered=false;
            revoke(&poses);
            flush_with_lock(lock, poses);
        }
        return added && epoch;
    }
public:
    vr::EVRInitError Init(vr::IVRDriverContext* ctx) override {
        std::lock_guard lock(state);
        if (ready) return vr::VRInitError_Driver_Failed;
        auto e=Host::init(ctx);
        ready=e==vr::VRInitError_None;
        if (ready) {
            standby=false;
            ingress.emplace();
        }
        return e;
    }
    void Cleanup() override {
        std::lock_guard frame(run);
        fgs::PendingPoses poses;
        vr::TrackedDeviceIndex_t left_id = vr::k_unTrackedDeviceIndexInvalid;
        vr::TrackedDeviceIndex_t right_id = vr::k_unTrackedDeviceIndexInvalid;
        {
            std::unique_lock lock(state);
            if (!ready) return;
            left_id = left.hand.device_index();
            right_id = right.hand.device_index();
            barrier(&poses); left.reset(&poses); right.reset(&poses);
            ingress.reset();
            ready=standby=false;
            flush_with_lock(lock, poses);
            cleanup_waiting=true;
            flush_cv.wait(lock, [&]{ return active_flushes == 0; });
            cleanup_waiting=false;
        }
        // Final defensive disconnect after all concurrent callback flushes drain,
        // ensuring no out-of-order connected pose survives CleanupDriverContext().
        fgs::PendingPoses final_disc;
        final_disc.push(left_id, fgs::disconnected_pose());
        final_disc.push(right_id, fgs::disconnected_pose());
        final_disc.flush(host);
        Host::cleanup();
    }
    const char* const* GetInterfaceVersions() override { return vr::k_InterfaceVersions; }
    void RunFrame() override {
        std::lock_guard frame(run);
        std::unique_lock lock(state);
        if (!ready || standby) return;
        Frame f{};
        fgs::PendingPoses pre_poses;
        if (!ingress->read(f)) { revoke(&pre_poses); flush_with_lock(lock, pre_poses); return; }
        auto now=Host::clock_ns();
        if (!accept(now,f,&pre_poses)) { revoke(&pre_poses); flush_with_lock(lock, pre_poses); return; }
        const bool need_left=f.mask&left_bit, need_right=f.mask&right_bit;
        if (!need_left) left.hand.disconnect(&pre_poses);
        if (!need_right) right.hand.disconnect(&pre_poses);
        if ((need_left && !left.active) || (need_right && !right.active)) {
            left.hand.disconnect(&pre_poses); right.hand.disconnect(&pre_poses);
            const uint64_t gen=state_gen;
            flush_with_lock(lock, pre_poses);
            if (!ready || standby || epoch!=f.session || state_gen!=gen) return;
            if (need_left && !offer(left,lock)) return;
            if (need_right && ready && !standby && epoch==f.session) offer(right,lock);
            return; // Even synchronous Activate must wait for another verified pair.
        }
        if (!pre_poses.empty()) {
            const uint64_t gen=state_gen;
            flush_with_lock(lock, pre_poses);
            if (!ready || standby || epoch!=f.session || state_gen!=gen) return;
        }
        const bool pair=f.mode==Mode::streaming_pair;
        auto abort_publish=[&](fgs::PendingPoses& err_poses) {
            if (pair) {
                // Updates are sequential. Clear both required roles, retaining
                // their handles so a later epoch can publish a fresh snapshot.
                if (need_left) left.hand.neutralize_inputs();
                if (need_right) right.hand.neutralize_inputs();
            }
            revoke(&err_poses);
            flush_with_lock(lock, err_poses);
        };
        auto emit_hand=[&](auto& d,fgs::HandFrame& h,bool& aborted,fgs::PendingPoses& err_poses) {
            fgs::PendingPoses hp;
            const auto dev_id=d.hand.device_index();
            h.session=f.session; h.source_ms=f.source_ms; h.permit_ms=f.permit_ms;
            h.pose.poseTimeOffset=-double(now-f.source_ms*ms)/1e9;
            if (!d.hand.tick(now/ms,epoch,&h,pair,&err_poses)) {
                return false;
            }
            hp = err_poses;
            err_poses = {};
            const uint64_t gen=state_gen;
            flush_with_lock(lock, hp);
            if (!ready || standby || epoch!=f.session || state_gen!=gen) {
                // Repair out-of-order race where a concurrent barrier flushed
                // disconnected before our stalled connected pose reached vrserver.
                if (ready && !d.hand.GetPose().deviceIsConnected) {
                    fgs::PendingPoses repair;
                    repair.push(dev_id, fgs::disconnected_pose());
                    flush_with_lock(lock, repair);
                }
                aborted=true;
            }
            return true;
        };
        bool aborted=false;
        if (need_left) {
            fgs::PendingPoses err_poses;
            if (!emit_hand(left,f.left,aborted,err_poses)) { abort_publish(err_poses); return; }
            if (aborted) return;
        }
        if (need_right) {
            fgs::PendingPoses err_poses;
            if (!emit_hand(right,f.right,aborted,err_poses)) { abort_publish(err_poses); return; }
        }
    }
    bool ShouldBlockStandbyMode() override { return false; }
    void EnterStandby() override {
        fgs::PendingPoses poses;
        std::unique_lock lock(state);
        standby=true;
        if (!ready) return;
        barrier(&poses);
        flush_with_lock(lock, poses);
    }
    void LeaveStandby() override {
        fgs::PendingPoses poses;
        std::unique_lock lock(state);
        if (!ready) { standby=false; return; }
        barrier(&poses);
        standby=false;
        flush_with_lock(lock, poses);
    }
};
}

extern "C" __attribute__((visibility("default"))) void* HmdDriverFactory(const char* version,int* error) {
    static Provider<OpenVR> provider;
    const bool match=version && strcmp(version,vr::IServerTrackedDeviceProvider_Version)==0;
    if (error) *error=match ? vr::VRInitError_None : vr::VRInitError_Init_InterfaceNotFound;
    return match ? static_cast<vr::IServerTrackedDeviceProvider*>(&provider) : nullptr;
}
