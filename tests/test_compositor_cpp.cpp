#include "layer5_compositor/compositor.hpp"

#include <cassert>
#include <iostream>
#include <vector>

int main() {
    // 1. BT.709 full -> limited range check
    std::vector<uint8_t> src = {0, 255, 128, 255};
    std::vector<uint8_t> dst(4, 0);
    mirrorglass::normalize_bt709_full_to_limited_bgra(src.data(), dst.data(), 1);
    assert(dst[0] == 16);
    assert(dst[1] == 235);
    assert(dst[2] >= 125 && dst[2] <= 127);
    assert(dst[3] == 255);

    // 2. Crossfade midpoint math
    std::vector<uint8_t> a = {0, 0, 0, 255};
    std::vector<uint8_t> b = {200, 100, 50, 255};
    std::vector<uint8_t> mix(4, 0);
    mirrorglass::crossfade_bgra(a.data(), b.data(), mix.data(), 4, 0.5f);
    assert(mix[0] == 100);
    assert(mix[1] == 50);
    assert(mix[2] == 25);

    // 3. Phase alignment D17
    assert(mirrorglass::evaluate_phase_alignment(0) == mirrorglass::SwitchDecision::PROCEED);
    assert(mirrorglass::evaluate_phase_alignment(1) == mirrorglass::SwitchDecision::FRAME_HELD);
    assert(mirrorglass::evaluate_phase_alignment(-1) == mirrorglass::SwitchDecision::FRAME_HELD);
    assert(mirrorglass::evaluate_phase_alignment(3) == mirrorglass::SwitchDecision::SWITCH_REJECTED);

    std::cout << "test_compositor_cpp PASSED\n";
    return 0;
}

