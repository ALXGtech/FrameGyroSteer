#ifndef FGS_FEEDBACK_H
#define FGS_FEEDBACK_H

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    uint64_t last[3];
    uint64_t trigger_epoch;
    float trigger[2];
    unsigned trigger_seen;
} FgsFeedback;

/* Optional bounded observations. Neither failure nor an absent consumer affects input. */
static inline void fgs_feedback(FgsFeedback *fb, unsigned channel, uint64_t ms, float x, float y) {
    if (channel>2 || !ms || !isfinite(x) || !isfinite(y) ||
        x < (channel==2 ? 0 : -1) || y < (channel==2 ? 0 : -1) || x>1 || y>1 ||
        (ms>=fb->last[channel] && ms-fb->last[channel]<100)) return;
    fb->last[channel]=ms;
    char dir[4096], path[4096], temp[4096], data[96];
    const char *source=getenv("FGS_OUTPUT_PATH");
    if (source && *source) {
        const char *slash=strrchr(source,'/');
        if (!slash || slash==source || (size_t)(slash-source)>=sizeof dir) return;
        memcpy(dir,source,(size_t)(slash-source)); dir[slash-source]=0;
    } else {
#ifdef __ANDROID__
        strcpy(dir,"/sdcard/Documents/FrameGyroSteer");
#else
        const char *home=getenv("HOME");
        if (!home || !*home) return;
        int len=snprintf(dir,sizeof dir,"%s/Documents/FrameGyroSteer",home);
        if (len<0 || (size_t)len>=sizeof dir) return;
#endif
    }
    const long pid=(long)getpid();
    int n=snprintf(path,sizeof path,"%s/feedback-%ld-%u.txt",dir,pid,channel);
    if (n<0 || (size_t)n>=sizeof path) return;
    n=snprintf(temp,sizeof temp,"%s.tmp",path);
    if (n<0 || (size_t)n>=sizeof temp) return;
    n=snprintf(data,sizeof data,"FGF1 %ld %llu %.8g %.8g\n",pid,(unsigned long long)ms,(double)x,(double)y);
    if (n<0 || (size_t)n>=sizeof data) return;
    FILE *f=fopen(temp,"wbx");
    if (!f) return;
    int ok=fwrite(data,1,(size_t)n,f)==(size_t)n;
    if (fclose(f)!=0) ok=0;
    if (!ok || rename(temp,path)!=0) remove(temp);
}

static inline void fgs_feedback_trigger(FgsFeedback *fb, unsigned side, uint64_t epoch, uint64_t ms, float value) {
    if (side>1 || !epoch || !isfinite(value) || value<0 || value>1) return;
    if (fb->trigger_epoch!=epoch) { fb->trigger_epoch=epoch; fb->trigger_seen=0; }
    fb->trigger[side]=value;
    fb->trigger_seen|=1u<<side;
    if (fb->trigger_seen==3) fgs_feedback(fb,2,ms,fb->trigger[0],fb->trigger[1]);
}

#endif
