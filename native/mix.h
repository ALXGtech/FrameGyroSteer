#ifndef FGS_MIX_H
#define FGS_MIX_H

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

static inline uint32_t fgs_u32(const unsigned char *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static inline uint64_t fgs_u64(const unsigned char *p) {
    return (uint64_t)fgs_u32(p) | (uint64_t)fgs_u32(p + 4) << 32;
}
/* Project an atomic four-stick-axis record with optional LT/RT into the scalar ABI.
 * Freshness/future-time quarantine remains the mixer's responsibility. */
static inline size_t fgs_project(const unsigned char *p, size_t n, unsigned axis, unsigned char out[32]) {
    if (!p || n < 4 || axis > 5 || memcmp(p,"FGS1",4)) return 0;
    if (n == 32 && fgs_u32(p+4) == 1 && fgs_u32(p+12) <= 1) {
        memcpy(out,p,32);
        if (axis) { memset(out+12,0,4); memset(out+24,0,8); }
        return 32;
    }
    unsigned count;
    uint32_t mask;
    if (n == 64 && fgs_u32(p+4) == 2 && fgs_u32(p+12) <= 15) count=4;
    else if (n == 80 && fgs_u32(p+4) == 3 && fgs_u32(p+12) >= 48 && fgs_u32(p+12) <= 63) count=6;
    else return 0;
    mask=fgs_u32(p+12);
    unsigned pressed=0;
    for (unsigned i=0;i<count;++i) {
        double v; uint64_t bits=fgs_u64(p+32+8*i); memcpy(&v,&bits,8);
        if (!isfinite(v) || v < -1 || v > 1) return 0;
        if (i>=4 && (v<0 || (v>0 && ++pressed>1))) return 0;
    }
    memcpy(out,p,24); memset(out+4,0,4); out[4]=1;
    memset(out+12,0,4); out[12]=(unsigned char)((mask>>axis)&1);
    if (axis<count) memcpy(out+24,p+32+8*axis,8); else memset(out+24,0,8);
    return 32;
}
static inline int fgs_record(const unsigned char *p, size_t n, uint32_t mode, uint64_t now_ms, int *active, double *out) {
    uint64_t timestamp, bits;
    double value;
    if (!p || n != 32 || memcmp(p, "FGS1", 4) || fgs_u32(p + 4) != 1 ||
        (mode != 1 && mode != 2) || fgs_u32(p + 8) != mode || fgs_u32(p + 12) > 1)
        return 0;
    timestamp = fgs_u64(p + 16);
    if (timestamp > now_ms || now_ms - timestamp > 250) return 0;
    bits = fgs_u64(p + 24);
    memcpy(&value, &bits, sizeof value);
    if (!isfinite(value) || value < -1 || value > 1) return 0;
    *out = value;
    *active = (int)fgs_u32(p + 12);
    return 1;
}
static inline double fgs_parse(const unsigned char *p, size_t n, uint32_t mode, uint64_t now_ms) {
    double value = 0;
    int active = 0;
    return fgs_record(p, n, mode, now_ms, &active, &value) && active ? value : 0;
}
static inline double fgs_mix(double baseline, double gyro) {
    if (gyro == 0) return baseline;
    double value = baseline + gyro;
    return value > 1 ? 1 : value < -1 ? -1 : value;
}
static inline double fgs_trigger_mix(double baseline, double gyro) {
    return baseline >= 0 && baseline <= 1 && gyro > baseline && gyro <= 1 ? gyro : baseline;
}
#endif
