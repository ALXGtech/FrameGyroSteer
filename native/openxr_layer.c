#define _POSIX_C_SOURCE 200809L
#define XR_NO_PROTOTYPES
#include <openxr/openxr.h>
#include <openxr/openxr_loader_negotiation.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "mix.h"
#include "feedback.h"
#ifdef _WIN32
#include "windows_openxr_lease.h"
#endif

#define MAX_SETS 64
#define MAX_ACTIONS 512
#define MAX_SESSIONS 16
#define MAX_SNAPSHOTS 1024

typedef struct { XrActionSet handle; } Set;
typedef struct { XrAction handle; XrActionSet set; XrActionType type; int suggested; } Action;
typedef struct {
    XrSession handle; unsigned long generation; int focused, rearm; double gyro[6];
    XrTime frame_time; uint64_t stamp; FgsFeedback feedback;
#ifdef _WIN32
    uint64_t lease_stamp;
    wchar_t auto_path[4096];
    unsigned char auto_cookie[16];
#endif
} Session;
typedef struct {
    XrSession session; XrAction action; XrPath subaction;
    unsigned long generation; int valid, modified;
    XrActionStateVector2f state;
} Snapshot;
typedef struct {
    XrSession session; XrAction action; XrPath subaction;
    unsigned long generation; int valid, modified;
    XrActionStateFloat state;
} FloatSnapshot;

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static XrInstance instance;
static PFN_xrGetInstanceProcAddr next_gipa;
static Set sets[MAX_SETS];
static Action actions[MAX_ACTIONS];
static Session sessions[MAX_SESSIONS];
static Snapshot snapshots[MAX_SNAPSHOTS];
static FloatSnapshot floats[MAX_SNAPSHOTS];
static int matched_logged;
typedef struct ForwardInstance {
    XrInstance handle;
    PFN_xrGetInstanceProcAddr gipa;
    struct ForwardInstance *next;
} ForwardInstance;
static ForwardInstance *forward_instances;

#define LOAD(type, var, name) type var = NULL; if (next_gipa) next_gipa(instance, name, (PFN_xrVoidFunction *)&var)

static Action *find_action(XrAction a) {
    size_t i; for (i = 0; i < MAX_ACTIONS; ++i) if (actions[i].handle == a && a) return &actions[i];
    return NULL;
}
static Session *find_session(XrSession s) {
    size_t i; for (i = 0; i < MAX_SESSIONS; ++i) if (sessions[i].handle == s && s) return &sessions[i];
    return NULL;
}
static void clear_action(XrAction a) {
    size_t i; for (i = 0; i < MAX_SNAPSHOTS; ++i) if (snapshots[i].action == a) memset(&snapshots[i], 0, sizeof snapshots[i]);
    for (i=0;i<MAX_SNAPSHOTS;++i) if (floats[i].action==a) memset(&floats[i],0,sizeof floats[i]);
}
static void clear_session(XrSession s) {
    size_t i; for (i = 0; i < MAX_SNAPSHOTS; ++i) if (snapshots[i].session == s) memset(&snapshots[i], 0, sizeof snapshots[i]);
    for (i=0;i<MAX_SNAPSHOTS;++i) if (floats[i].session==s) memset(&floats[i],0,sizeof floats[i]);
}
static uint64_t wall_ms(void) {
    struct timespec now;
    return timespec_get(&now,TIME_UTC)==TIME_UTC && now.tv_sec>=0 ?
        (uint64_t)now.tv_sec*1000+(uint64_t)now.tv_nsec/1000000 : 0;
}
static void read_gyro(Session *s) {
    memset(s->gyro,0,sizeof s->gyro);
    s->stamp=0;
#ifdef _WIN32
    s->lease_stamp=0;
    s->auto_path[0]=0;
    unsigned char envelope[FGS_WIN_LEASE_MAX+1], cookie[16];
    const char *path=getenv("FGS_WINDOWS_LEASE_FILE");
    DWORD count=0;
    wchar_t lookup[4096];
    if (path && *path) {
        if (path[1]!=':' || (path[2]!='\\' && path[2]!='/') ||
            !fgs_win_cookie(getenv("FGS_WINDOWS_LEASE_COOKIE"),cookie) ||
            !MultiByteToWideChar(CP_ACP,0,path,-1,lookup,4096)) { s->rearm=63; return; }
        count=fgs_win_read_frame(lookup,envelope);
    } else if (fgs_win_auto_openxr_path(lookup,4096)) {
        count=fgs_win_read_frame(lookup,envelope);
        if (count>=FGS_WIN_LEASE_HEADER) memcpy(cookie,envelope+32,16);
    }
    const unsigned char *data=count ? fgs_win_lease_unwrap(envelope,count,GetCurrentProcessId(),
        fgs_win_creation(),GetTickCount64(),cookie) : NULL;
    if (!data) { s->rearm=63; return; }
    const size_t n=count-FGS_WIN_LEASE_HEADER;
    s->lease_stamp=fgs_u64(envelope+24);
    if (!path || !*path) {
        wcscpy(s->auto_path,lookup);
        memcpy(s->auto_cookie,cookie,16);
    }
#else
    unsigned char data[81]; char host_path[4096]; size_t n; FILE *f;
    const char *path = getenv("FGS_OUTPUT_PATH");
    if (!path || !*path) {
#ifdef __ANDROID__
        path = "/sdcard/Documents/FrameGyroSteer/output.bin";
        (void)host_path;
#else
        const char *home = getenv("HOME");
        if (!home || !*home) { s->rearm=63; return; }
        int count = snprintf(host_path, sizeof host_path, "%s/Documents/FrameGyroSteer/output.bin", home);
        if (count < 0 || (size_t)count >= sizeof host_path) { s->rearm=63; return; }
        path = host_path;
#endif
    }
    f = fopen(path, "rb"); if (!f) { s->rearm=63; return; }
    n = fread(data, 1, sizeof data, f); if (ferror(f)) n = 0; fclose(f);
#endif
    uint64_t ms=wall_ms(); if (!ms) { s->rearm=63; return; }
    for (unsigned i=0;i<6;++i) {
        unsigned char projected[32]; double value=0; int flag=0;
        size_t size=fgs_project(data,n,i,projected);
        if (!fgs_record(projected,size,2,ms,&flag,&value)) s->rearm |= 1 << i;
        else {
            s->stamp=fgs_u64(projected+16);
            if (!flag) s->rearm &= ~(1 << i);
            else if (!(s->rearm & (1 << i))) s->gyro[i]=value;
        }
    }
}

#ifdef _WIN32
static void expire_windows_lease(Session *s) {
    const uint64_t now=GetTickCount64();
    if (s->lease_stamp && (now<s->lease_stamp || now-s->lease_stamp>150)) {
        s->lease_stamp=0;
        s->stamp=0;
        s->rearm=63;
        memset(s->gyro,0,sizeof s->gyro);
        ++s->generation; /* Read passes through after expiry even without a new xrSyncActions. */
    }
}
#endif

static void report_axes(Session *s, unsigned channel, float x, float y) {
#ifdef _WIN32
    if (s->auto_path[0]) fgs_win_auto_receipt(s->auto_path,s->auto_cookie,channel,s->lease_stamp,
                                            &s->feedback.last[channel],x,y);
    else fgs_win_write_receipt(channel,s->lease_stamp,&s->feedback.last[channel],x,y);
#else
    fgs_feedback(&s->feedback,channel,wall_ms(),x,y);
#endif
}

static void report_trigger(Session *s, unsigned side, uint64_t now, float value) {
#ifdef _WIN32
    (void)now;
    FgsFeedback *fb=&s->feedback;
    if (fb->trigger_epoch!=s->generation) {
        fb->trigger_epoch=s->generation; fb->trigger_seen=0;
    }
    fb->trigger[side]=value;
    fb->trigger_seen|=1u<<side;
    if (fb->trigger_seen==3) report_axes(s,2,fb->trigger[0],fb->trigger[1]);
#else
    fgs_feedback_trigger(&s->feedback,side,s->generation,now,value);
#endif
}

static int path_is_left_thumbstick(XrPath path) {
    char text[XR_MAX_PATH_LENGTH]; uint32_t n = 0;
    LOAD(PFN_xrPathToString, fn, "xrPathToString");
    if (!fn || XR_FAILED(fn(instance, path, sizeof text, &n, text))) return 0;
    if (!strcmp(text,"/user/hand/right/input/thumbstick") || !strcmp(text,"/user/hand/right/input/thumbstick/x") ||
        !strcmp(text,"/user/hand/right/input/thumbstick/y")) return 2;
    return !strcmp(text, "/user/hand/left/input/thumbstick") ||
        !strcmp(text, "/user/hand/left/input/thumbstick/x") ||
        !strcmp(text, "/user/hand/left/input/thumbstick/y");
}

static int path_is_trigger(XrPath path) {
    char text[XR_MAX_PATH_LENGTH]; uint32_t n=0;
    LOAD(PFN_xrPathToString, fn, "xrPathToString");
    if (!fn || XR_FAILED(fn(instance,path,sizeof text,&n,text))) return 0;
    if (!strcmp(text,"/user/hand/left/input/trigger/value")) return 1;
    return !strcmp(text,"/user/hand/right/input/trigger/value") ? 2 : 0;
}

static int bound_side(XrSession session, XrAction action, XrPath subaction, int trigger) {
    XrBoundSourcesForActionEnumerateInfo info = {XR_TYPE_BOUND_SOURCES_FOR_ACTION_ENUMERATE_INFO, NULL, action};
    XrPath paths[64]; uint32_t count = 0, i;
    LOAD(PFN_xrEnumerateBoundSourcesForAction, fn, "xrEnumerateBoundSourcesForAction");
    if (!fn || XR_FAILED(fn(session, &info, 64, &count, paths)) || count > 64) return 0;
    if (!count) return 0;
    int found = 0, requested=0, matches=0;
    if (subaction) {
        char text[XR_MAX_PATH_LENGTH]; uint32_t n=0;
        LOAD(PFN_xrPathToString, path_string, "xrPathToString");
        if (!path_string || XR_FAILED(path_string(instance,subaction,sizeof text,&n,text))) return 0;
        requested=!strcmp(text,"/user/hand/left") ? 1 : !strcmp(text,"/user/hand/right") ? 2 : 0;
        if (!requested) return 0;
    }
    for (i = 0; i < count; ++i) {
        int side=trigger ? path_is_trigger(paths[i]) : path_is_left_thumbstick(paths[i]);
        if (side) { found |= side; if (!requested || side==requested) ++matches; continue; }
        if (!subaction) return 0;
        char text[XR_MAX_PATH_LENGTH]; uint32_t n = 0;
        LOAD(PFN_xrPathToString, path_string, "xrPathToString");
        if (!path_string || XR_FAILED(path_string(instance, paths[i], sizeof text, &n, text)) ||
            strncmp(text, requested==1 ? "/user/hand/right/" : "/user/hand/left/", requested==1 ? 17 : 16)) return 0;
    }
    if (trigger && matches != 1) return 0;
    return requested ? ((found & requested) ? requested : 0) : (found==1 || found==2 ? found : 0);
}

/* All dispatch and table access is serialized by lock. */
static void update_snapshot(Snapshot *slot, Session *s, XrActionStateVector2f *state) {
    float baseline = state->currentState.x;
    float baseline_y=state->currentState.y;
    int was_modified = slot->valid && slot->modified;
    int side=bound_side(s->handle,slot->action,slot->subaction,0);
    int eligible = state->isActive && s->frame_time > 0 && side && isfinite(baseline) && isfinite(baseline_y);
    unsigned offset=side==2 ? 2 : 0;
    float mixed = eligible ? (float)fgs_mix(baseline, s->gyro[offset]) : baseline;
    float mixed_y=eligible ? (float)fgs_mix(baseline_y,s->gyro[offset+1]) : baseline_y;
    int modified = mixed != baseline || mixed_y != baseline_y;
    if (eligible && !matched_logged) {
        fprintf(stderr, "FGS: native thumbstick action matched; four-axis mix ready\n");
        matched_logged = 1;
    }
    if (!state->isActive) {
        slot->state = *state; slot->state.next = NULL;
        slot->modified = 0; slot->valid = 1; slot->generation = s->generation;
        return;
    }
    if (modified || was_modified) {
        int changed = slot->valid ? (mixed != slot->state.currentState.x ||
            mixed_y != slot->state.currentState.y) :
            (modified || state->changedSinceLastSync);
        state->changedSinceLastSync = changed ? XR_TRUE : XR_FALSE;
        if (changed) {
            if (s->frame_time > 0) state->lastChangeTime = s->frame_time;
        }
        if (slot->valid && state->lastChangeTime < slot->state.lastChangeTime)
            state->lastChangeTime = slot->state.lastChangeTime;
    }
    state->currentState.x = mixed;
    state->currentState.y = mixed_y;
    slot->state = *state; slot->state.next = NULL;
    slot->modified = modified || was_modified; slot->valid = 1; slot->generation = s->generation;
}

static void update_float(FloatSnapshot *slot, Session *s, XrActionStateFloat *state) {
    int side=bound_side(s->handle,slot->action,slot->subaction,1);
    int eligible=state->isActive && s->frame_time>0 && side && isfinite(state->currentState);
    float baseline=state->currentState;
    float value=eligible ? (float)fgs_trigger_mix(baseline,s->gyro[3+side]) : baseline;
    int modified=eligible && value!=baseline;
    if (eligible && (modified || slot->modified)) {
        int changed=slot->valid ? value!=slot->state.currentState : modified || state->changedSinceLastSync;
        state->currentState=value;
        state->changedSinceLastSync=changed ? XR_TRUE : XR_FALSE;
        if (changed && s->frame_time>state->lastChangeTime) state->lastChangeTime=s->frame_time;
        if (slot->valid && slot->state.lastChangeTime>state->lastChangeTime)
            state->lastChangeTime=slot->state.lastChangeTime;
    }
    slot->state=*state; slot->state.next=NULL;
    slot->valid=eligible; slot->modified=eligible && (modified || slot->modified);
    slot->generation=s->generation;
}

static XrResult XRAPI_CALL layer_destroy_instance(XrInstance h) {
    XrResult r; pthread_mutex_lock(&lock);
    ForwardInstance **link = &forward_instances;
    while (*link && (*link)->handle != h) link = &(*link)->next;
    if (*link) {
        ForwardInstance *entry = *link;
        PFN_xrDestroyInstance destroy = NULL;
        r = entry->gipa(h, "xrDestroyInstance", (PFN_xrVoidFunction *)&destroy);
        if (XR_SUCCEEDED(r) && destroy) {
            r = destroy(h);
            if (XR_SUCCEEDED(r)) { *link = entry->next; free(entry); }
        }
        pthread_mutex_unlock(&lock); return r;
    }
    LOAD(PFN_xrDestroyInstance, fn, "xrDestroyInstance");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h);
    if (XR_SUCCEEDED(r) && h == instance) {
        memset(sets, 0, sizeof sets); memset(actions, 0, sizeof actions);
        memset(sessions, 0, sizeof sessions); memset(snapshots, 0, sizeof snapshots); memset(floats,0,sizeof floats);
        instance = XR_NULL_HANDLE; next_gipa = NULL;
        matched_logged = 0;
    }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_create_set(XrInstance h, const XrActionSetCreateInfo *info, XrActionSet *out) {
    size_t i; XrResult r; pthread_mutex_lock(&lock); LOAD(PFN_xrCreateActionSet, fn, "xrCreateActionSet");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    for (i = 0; i < MAX_SETS && sets[i].handle; ++i) {}
    r = fn(h, info, out); if (XR_SUCCEEDED(r) && i < MAX_SETS) sets[i].handle = *out;
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_destroy_set(XrActionSet h) {
    size_t i; XrResult r; pthread_mutex_lock(&lock); LOAD(PFN_xrDestroyActionSet, fn, "xrDestroyActionSet");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h);
    if (XR_SUCCEEDED(r)) {
        for (i = 0; i < MAX_ACTIONS; ++i) if (actions[i].set == h) { clear_action(actions[i].handle); memset(&actions[i], 0, sizeof actions[i]); }
        for (i = 0; i < MAX_SETS; ++i) if (sets[i].handle == h) memset(&sets[i], 0, sizeof sets[i]);
    }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_create_action(XrActionSet h, const XrActionCreateInfo *info, XrAction *out) {
    size_t i; XrResult r; pthread_mutex_lock(&lock); LOAD(PFN_xrCreateAction, fn, "xrCreateAction");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    for (i = 0; i < MAX_ACTIONS && actions[i].handle; ++i) {}
    r = fn(h, info, out); if (XR_SUCCEEDED(r) && i < MAX_ACTIONS) { actions[i].handle = *out; actions[i].set = h; actions[i].type = info->actionType; }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_destroy_action(XrAction h) {
    XrResult r; Action *a; pthread_mutex_lock(&lock); LOAD(PFN_xrDestroyAction, fn, "xrDestroyAction");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h);
    if (XR_SUCCEEDED(r)) { a = find_action(h); if (a) memset(a, 0, sizeof *a); clear_action(h); }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_suggest(XrInstance h, const XrInteractionProfileSuggestedBinding *info) {
    uint32_t i; XrResult r; pthread_mutex_lock(&lock); LOAD(PFN_xrSuggestInteractionProfileBindings, fn, "xrSuggestInteractionProfileBindings");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h, info);
    if (XR_SUCCEEDED(r)) for (i = 0; i < info->countSuggestedBindings; ++i) {
        Action *a = find_action(info->suggestedBindings[i].action);
        if (a && a->type == XR_ACTION_TYPE_VECTOR2F_INPUT) a->suggested |= path_is_left_thumbstick(info->suggestedBindings[i].binding);
    }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_create_session(XrInstance h, const XrSessionCreateInfo *info, XrSession *out) {
    size_t i; XrResult r; pthread_mutex_lock(&lock); LOAD(PFN_xrCreateSession, fn, "xrCreateSession");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    for (i = 0; i < MAX_SESSIONS && sessions[i].handle; ++i) {}
    r = fn(h, info, out); if (XR_SUCCEEDED(r) && i < MAX_SESSIONS) { sessions[i].handle = *out; sessions[i].rearm = 63; }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_destroy_session(XrSession h) {
    XrResult r; Session *s; pthread_mutex_lock(&lock); LOAD(PFN_xrDestroySession, fn, "xrDestroySession");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h);
    if (XR_SUCCEEDED(r)) { s = find_session(h); if (s) memset(s, 0, sizeof *s); clear_session(h); }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_end_session(XrSession h) {
    XrResult r; Session *s; pthread_mutex_lock(&lock); LOAD(PFN_xrEndSession, fn, "xrEndSession");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h); s = find_session(h);
    if (XR_SUCCEEDED(r) && s) { s->focused = 0; s->rearm = 63; memset(s->gyro,0,sizeof s->gyro); s->frame_time = 0; clear_session(h); }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_sync(XrSession h, const XrActionsSyncInfo *info) {
    XrResult r; Session *s; size_t i;
    pthread_mutex_lock(&lock); LOAD(PFN_xrSyncActions, fn, "xrSyncActions");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h, info); s = find_session(h);
    if (s) {
        s->focused = (r == XR_SUCCESS);
        if (r == XR_SUCCESS) {
            LOAD(PFN_xrGetActionStateVector2f, get, "xrGetActionStateVector2f");
            LOAD(PFN_xrGetActionStateFloat, get_float, "xrGetActionStateFloat");
            ++s->generation; read_gyro(s);
            for (i = 0; i < MAX_SNAPSHOTS; ++i) if (snapshots[i].session == h) {
                Snapshot *slot = &snapshots[i];
                XrActionStateGetInfo gi = {XR_TYPE_ACTION_STATE_GET_INFO, NULL, slot->action, slot->subaction};
                XrActionStateVector2f state = {XR_TYPE_ACTION_STATE_VECTOR2F, NULL, {0, 0}, 0, 0, 0};
                if (get && XR_SUCCEEDED(get(h, &gi, &state))) update_snapshot(slot, s, &state);
                else slot->valid = 0;
            }
            for (i=0;i<MAX_SNAPSHOTS;++i) if (floats[i].session==h) {
                FloatSnapshot *slot=&floats[i];
                XrActionStateGetInfo gi={XR_TYPE_ACTION_STATE_GET_INFO,NULL,slot->action,slot->subaction};
                XrActionStateFloat state={XR_TYPE_ACTION_STATE_FLOAT,NULL,0,0,0,0};
                if (get_float && XR_SUCCEEDED(get_float(h,&gi,&state))) update_float(slot,s,&state);
                else slot->valid=0;
            }
        } else { memset(s->gyro,0,sizeof s->gyro); s->rearm = 63; s->frame_time = 0; clear_session(h); }
    }
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_wait_frame(XrSession h, const XrFrameWaitInfo *info, XrFrameState *state) {
    XrResult r; Session *s; pthread_mutex_lock(&lock); LOAD(PFN_xrWaitFrame, fn, "xrWaitFrame");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    /* xrWaitFrame may wait for another thread's xrBeginFrame. */
    pthread_mutex_unlock(&lock);
    r = fn(h, info, state);
    pthread_mutex_lock(&lock); s = find_session(h);
    if (s) s->frame_time = XR_SUCCEEDED(r) && state->predictedDisplayTime > 0 ? state->predictedDisplayTime : 0;
    pthread_mutex_unlock(&lock); return r;
}
static XrResult XRAPI_CALL layer_vector(XrSession h, const XrActionStateGetInfo *info, XrActionStateVector2f *state) {
    XrResult r; Session *s; Action *a; Snapshot *slot = NULL; size_t i;
    pthread_mutex_lock(&lock);
    LOAD(PFN_xrGetActionStateVector2f, fn, "xrGetActionStateVector2f");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_HANDLE_INVALID; }
    r = fn(h, info, state); if (XR_FAILED(r)) { pthread_mutex_unlock(&lock); return r; }
    s = find_session(h); a = find_action(info->action);
    if (!s || !s->focused || !a || !a->suggested) { pthread_mutex_unlock(&lock); return r; }
#ifdef _WIN32
    expire_windows_lease(s);
#endif
    if (info->subactionPath != XR_NULL_PATH) {
        char text[XR_MAX_PATH_LENGTH]; uint32_t n; LOAD(PFN_xrPathToString, p, "xrPathToString");
        if (!p || XR_FAILED(p(instance, info->subactionPath, sizeof text, &n, text)) ||
            (strcmp(text, "/user/hand/left") && strcmp(text,"/user/hand/right"))) { pthread_mutex_unlock(&lock); return r; }
    }
    for (i = 0; i < MAX_SNAPSHOTS; ++i) {
        Snapshot *v = &snapshots[i];
        if (v->session == h && v->action == info->action && v->subaction == info->subactionPath) { slot = v; break; }
        if (!v->session && !slot) slot = v;
    }
    if (!slot) { pthread_mutex_unlock(&lock); return r; }
    if (slot->valid && slot->generation == s->generation) { XrStructureType type = state->type; void *next = state->next; *state = slot->state; state->type = type; state->next = next; }
    else {
        slot->session = h; slot->action = info->action; slot->subaction = info->subactionPath;
        update_snapshot(slot, s, state);
    }
    if (slot->valid && state->isActive) {
        int side=bound_side(h,info->action,info->subactionPath,0);
        if (side) report_axes(s,side-1,state->currentState.x,state->currentState.y);
    }
    pthread_mutex_unlock(&lock); return r;
}

static XrResult XRAPI_CALL layer_float(XrSession h, const XrActionStateGetInfo *info, XrActionStateFloat *state) {
    pthread_mutex_lock(&lock);
    LOAD(PFN_xrGetActionStateFloat, fn, "xrGetActionStateFloat");
    if (!fn) { pthread_mutex_unlock(&lock); return XR_ERROR_FUNCTION_UNSUPPORTED; }
    XrResult r=fn(h,info,state);
    Session *s=find_session(h); Action *a=info ? find_action(info->action) : NULL;
    if (XR_SUCCEEDED(r) && s && s->focused && a && a->type==XR_ACTION_TYPE_FLOAT_INPUT) {
#ifdef _WIN32
        expire_windows_lease(s);
#endif
        FloatSnapshot *slot=NULL;
        for (size_t i=0;i<MAX_SNAPSHOTS;++i) {
            FloatSnapshot *p=&floats[i];
            if (p->session==h && p->action==info->action && p->subaction==info->subactionPath) { slot=p; break; }
            if (!p->session && !slot) slot=p;
        }
        if (slot) {
            uint64_t now=wall_ms();
            if (!s->stamp || now<s->stamp || now-s->stamp>250) {
                s->gyro[4]=s->gyro[5]=0; s->rearm|=48;
                if (slot->modified) slot->valid=0;
            }
            if (slot->valid && slot->generation==s->generation) {
                XrStructureType type=state->type; void *next=state->next;
                *state=slot->state; state->type=type; state->next=next;
            } else if (slot->session || bound_side(h,info->action,info->subactionPath,1)) {
                slot->session=h; slot->action=info->action; slot->subaction=info->subactionPath;
                update_float(slot,s,state);
            }
            if (slot->valid && state->isActive && s->stamp && now>=s->stamp && now-s->stamp<=250) {
                int side=bound_side(h,info->action,info->subactionPath,1);
                if (side) report_trigger(s,side-1,now,state->currentState);
            }
        }
    }
    pthread_mutex_unlock(&lock); return r;
}

static XrResult XRAPI_CALL layer_gipa(XrInstance h, const char *name, PFN_xrVoidFunction *out) {
    if (!name || !out) return XR_ERROR_VALIDATION_FAILURE;
    pthread_mutex_lock(&lock);
    for (ForwardInstance *entry = forward_instances; entry; entry = entry->next) if (entry->handle == h) {
        XrResult result;
        if (!strcmp(name, "xrDestroyInstance")) { *out = (PFN_xrVoidFunction)layer_destroy_instance; result = XR_SUCCESS; }
        else result = entry->gipa(h, name, out);
        pthread_mutex_unlock(&lock); return result;
    }
    pthread_mutex_unlock(&lock);
#define MAP(n, f) if (!strcmp(name, n)) { *out = (PFN_xrVoidFunction)f; return XR_SUCCESS; }
    MAP("xrGetInstanceProcAddr", layer_gipa)
    MAP("xrDestroyInstance", layer_destroy_instance)
    MAP("xrCreateActionSet", layer_create_set) MAP("xrDestroyActionSet", layer_destroy_set)
    MAP("xrCreateAction", layer_create_action) MAP("xrDestroyAction", layer_destroy_action)
    MAP("xrSuggestInteractionProfileBindings", layer_suggest)
    MAP("xrCreateSession", layer_create_session) MAP("xrDestroySession", layer_destroy_session)
    MAP("xrEndSession", layer_end_session)
    MAP("xrWaitFrame", layer_wait_frame)
    MAP("xrSyncActions", layer_sync) MAP("xrGetActionStateVector2f", layer_vector)
    if (!strcmp(name,"xrGetActionStateFloat")) {
        pthread_mutex_lock(&lock);
        XrResult r=next_gipa ? next_gipa(h,name,out) : XR_ERROR_HANDLE_INVALID;
        if (XR_SUCCEEDED(r) && *out) *out=(PFN_xrVoidFunction)layer_float;
        pthread_mutex_unlock(&lock); return r;
    }
#undef MAP
    { XrResult r; pthread_mutex_lock(&lock); r = next_gipa ? next_gipa(h, name, out) : XR_ERROR_HANDLE_INVALID; pthread_mutex_unlock(&lock); return r; }
}
static XrResult XRAPI_CALL layer_create_instance(const XrInstanceCreateInfo *info, const XrApiLayerCreateInfo *li, XrInstance *out) {
    XrApiLayerCreateInfo next; XrResult r;
    if (!info || !li || !li->nextInfo || !out || !li->nextInfo->nextCreateApiLayerInstance || !li->nextInfo->nextGetInstanceProcAddr) return XR_ERROR_VALIDATION_FAILURE;
    pthread_mutex_lock(&lock);
    next = *li; next.nextInfo = li->nextInfo->next;
    if (instance) {
        /* shortcut: additional instances pass through; extend mixing only if a real client needs it. */
        ForwardInstance *entry = malloc(sizeof *entry);
        if (!entry) { pthread_mutex_unlock(&lock); return XR_ERROR_OUT_OF_MEMORY; }
        r = li->nextInfo->nextCreateApiLayerInstance(info, &next, out);
        if (XR_SUCCEEDED(r)) {
            entry->handle = *out; entry->gipa = li->nextInfo->nextGetInstanceProcAddr;
            entry->next = forward_instances; forward_instances = entry;
        } else free(entry);
        pthread_mutex_unlock(&lock); return r;
    }
    r = li->nextInfo->nextCreateApiLayerInstance(info, &next, out);
    if (XR_SUCCEEDED(r)) { instance = *out; next_gipa = li->nextInfo->nextGetInstanceProcAddr; }
    pthread_mutex_unlock(&lock); return r;
}
#if defined(_WIN32)
__declspec(dllexport)
#else
__attribute__((visibility("default")))
#endif
XRAPI_ATTR XrResult XRAPI_CALL xrNegotiateLoaderApiLayerInterface(const XrNegotiateLoaderInfo *l, const char *name, XrNegotiateApiLayerRequest *r) {
    if (!l || !name || !r || l->structType != XR_LOADER_INTERFACE_STRUCT_LOADER_INFO ||
        l->structVersion != XR_LOADER_INFO_STRUCT_VERSION || l->structSize < sizeof *l ||
        r->structType != XR_LOADER_INTERFACE_STRUCT_API_LAYER_REQUEST || r->structVersion != XR_API_LAYER_INFO_STRUCT_VERSION || r->structSize < sizeof *r ||
        l->minInterfaceVersion > 1 || l->maxInterfaceVersion < 1 || l->minApiVersion > XR_CURRENT_API_VERSION || l->maxApiVersion < XR_MAKE_VERSION(1,0,0)) return XR_ERROR_INITIALIZATION_FAILED;
    r->layerInterfaceVersion = 1; r->layerApiVersion = XR_MAKE_VERSION(1,0,0);
    r->getInstanceProcAddr = layer_gipa; r->createApiLayerInstance = layer_create_instance; return XR_SUCCESS;
}
