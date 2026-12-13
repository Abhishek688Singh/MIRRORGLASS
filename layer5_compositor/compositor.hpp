#pragma once

#include "common/shm_ring.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace mirrorglass {

/**
 * BT.709 color normalization (D16):
 * - Full-range RGB/BGRA <-> Limited-range [16..235] scaling helpers (zero OpenCV in hot path).
 * - When libswscale is available, sws_scale() can be used for YUV420P/YUYV -> BGRA.
 */
inline uint8_t clamp_u8(int v) {
    return static_cast<uint8_t>(std::max(0, std::min(255, v)));
}

inline void normalize_bt709_full_to_limited_bgra(const uint8_t* src_bgra, uint8_t* dst_bgra, size_t pixel_count) {
    for (size_t i = 0; i < pixel_count; ++i) {
        const size_t idx = i * 4;
        for (int c = 0; c < 3; ++c) {
            // Map [0..255] -> [16..235]
            dst_bgra[idx + c] = clamp_u8(16 + (static_cast<int>(src_bgra[idx + c]) * 219 + 127) / 255);
        }
        dst_bgra[idx + 3] = src_bgra[idx + 3];
    }
}

inline void crossfade_bgra(const uint8_t* a, const uint8_t* b, uint8_t* out, size_t byte_count, float alpha) {
    const float inv = 1.0f - alpha;
    for (size_t i = 0; i < byte_count; ++i) {
        out[i] = clamp_u8(static_cast<int>(std::lround(inv * a[i] + alpha * b[i])));
    }
}

enum class SwitchDecision {
    PROCEED = 0,
    FRAME_HELD = 1,
    SWITCH_REJECTED = 2,
};

/**
 * Phase alignment gate (D17):
 * - If |phase_diff_frames| <= 1, hold outgoing frame <= 1 frame (FRAME_HELD) or PROCEED if 0.
 * - Else return SWITCH_REJECTED so caller retries on next aligned boundary.
 */
inline SwitchDecision evaluate_phase_alignment(int phase_diff_frames) {
    const int abs_diff = std::abs(phase_diff_frames);
    if (abs_diff == 0) {
        return SwitchDecision::PROCEED;
    }
    if (abs_diff == 1) {
        return SwitchDecision::FRAME_HELD;
    }
    return SwitchDecision::SWITCH_REJECTED;
}

} // namespace mirrorglass

