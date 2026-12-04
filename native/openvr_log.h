#pragma once
inline bool fgs_log_disabled() { return false; }
#define FGS_LOG_INIT() do {} while (false)
#define FGS_LOG_ON(category) false
#define FGS_LOG(category, ...) do {} while (false)
#define FGS_INPUT_STATUS(...) fgs_log_disabled()
