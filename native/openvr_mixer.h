#ifndef FGS_OPENVR_MIXER_H
#define FGS_OPENVR_MIXER_H

#include "mix.h"

class FgsOpenvrMixer {
    bool armed_ = false;
    bool bounded_ = false;
    bool rejected_ = false;
    uint64_t boundary_ = 0;
    uint64_t last_ms_ = 0;
    bool future_rejected_ = false;
    uint64_t future_first_ = 0, future_last_ = 0;
    unsigned char rejected_record_[32] = {};
public:
    void reset(uint64_t boundary_ms) {
        armed_ = false;
        if (boundary_ms < last_ms_) boundary_ms = last_ms_;
        if (!bounded_ || boundary_ms > boundary_) boundary_ = boundary_ms;
        bounded_ = true;
    }
    void reset() { reset(last_ms_); }
    double apply(double baseline, const unsigned char *record, size_t size,
                 uint64_t now_ms, bool focused, bool trigger = false, bool *applied = nullptr) {
        if (applied) *applied = false;
        int active = 0;
        double gyro = 0;
        if (now_ms < last_ms_) reset(last_ms_);
        else last_ms_ = now_ms;
        bool valid = fgs_record(record, size, 2, now_ms, &active, &gyro);
        if (!valid && record && size == 32) {
            uint64_t stamp = fgs_u64(record+16);
            int flag = 0; double value = 0;
            if (stamp > now_ms && fgs_record(record,size,2,stamp,&flag,&value)) {
                if (!future_rejected_) future_first_ = future_last_ = stamp;
                else {
                    if (stamp < future_first_) future_first_ = stamp;
                    if (stamp > future_last_) future_last_ = stamp;
                }
                future_rejected_ = true;
            }
        }
        if (!focused || !valid) {
            reset(now_ms);
            if (record && size == sizeof rejected_record_) {
                memcpy(rejected_record_, record, sizeof rejected_record_);
                rejected_ = true;
            }
            return baseline;
        }
        // shortcut: quarantine the whole rejected future-time span; add sequence IDs if finer clock-skew recovery is needed.
        uint64_t stamp = fgs_u64(record+16);
        if (future_rejected_ && stamp >= future_first_ && stamp <= future_last_) {
            reset(now_ms); return baseline;
        }
        if (rejected_) {
            if (!memcmp(rejected_record_, record, sizeof rejected_record_)) return baseline;
            rejected_ = false;
        }
        if (!active) {
            if (!bounded_ || fgs_u64(record + 16) > boundary_) armed_ = true;
            return baseline;
        }
        if (applied) *applied = armed_;
        return armed_ ? (trigger ? fgs_trigger_mix(baseline,gyro) : fgs_mix(baseline,gyro)) : baseline;
    }
};
#endif
