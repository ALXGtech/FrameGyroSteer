#ifndef FGS_OPENVR_DISPATCH_H
#define FGS_OPENVR_DISPATCH_H

#include <mutex>
#include <cstddef>
#include <type_traits>
#include <utility>

struct FgsDispatchProxy {
    void (**vtable)();
    void *real;
    bool *live;
    std::recursive_mutex *mutex;
};

template<typename R>
struct FgsDispatchResult {
    static R inactive() { return R{}; }
};

template<auto Method, typename = decltype(Method)>
struct FgsDispatch;

template<auto Method, typename R, typename C, typename... Args>
struct FgsDispatch<Method, R (C::*)(Args...)> {
    static R call(FgsDispatchProxy *proxy, Args... args) {
        std::lock_guard<std::recursive_mutex> lock(*proxy->mutex);
        if (!*proxy->live) return FgsDispatchResult<R>::inactive();
        return (static_cast<C *>(proxy->real)->*Method)(std::forward<Args>(args)...);
    }

    static void (*address())() {
        return reinterpret_cast<void (*)()>(&call);
    }
};

// Method supplies the verified signature; Slot belongs to the requested ABI.
template<size_t Slot, auto Method, typename = decltype(Method)>
struct FgsSlot;

template<size_t Slot, auto Method, typename R, typename C, typename... Args>
struct FgsSlot<Slot, Method, R (C::*)(Args...)> {
    static R invoke(void *real, Args... args) {
#if defined(_WIN32) && !defined(FGS_HOST_COMPAT_TEST)
        static_assert(std::is_void_v<R> || std::is_scalar_v<R>, "Windows aggregate returns require a member-call ABI");
#endif
        using Function = R (*)(void *, Args...);
        auto table = *static_cast<void (***)()>(real);
        return reinterpret_cast<Function>(table[Slot])(real, std::forward<Args>(args)...);
    }
    static R call(FgsDispatchProxy *proxy, Args... args) {
        std::lock_guard<std::recursive_mutex> lock(*proxy->mutex);
        if (!*proxy->live) return FgsDispatchResult<R>::inactive();
        return invoke(proxy->real, std::forward<Args>(args)...);
    }
    static void (*address())() { return reinterpret_cast<void (*)()>(&call); }
};

#endif
