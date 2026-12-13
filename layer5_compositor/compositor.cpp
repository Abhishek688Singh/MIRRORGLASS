#include "layer5_compositor/compositor.hpp"

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#ifdef HAVE_LIBSWSCALE
extern "C" {
#include <libswscale/swscale.h>
}
#endif

static uint64_t monotonic_ns() {
    using namespace std::chrono;
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}

int main(int argc, char** argv) {
    std::string shm_name = mirrorglass::ShmRingBuffer::DEFAULT_SHM_NAME;
    uint32_t width = 1280;
    uint32_t height = 720;
    uint64_t max_frames = 30;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--shm" && i + 1 < argc) {
            shm_name = argv[++i];
        } else if (arg == "--frames" && i + 1 < argc) {
            max_frames = std::stoull(argv[++i]);
        }
    }

    mirrorglass::ShmRingBuffer ring(shm_name, true, mirrorglass::DEFAULT_RING_CAPACITY, width, height);
    const uint32_t stride = width * 4;
    std::vector<uint8_t> real_buf(stride * height, 0x30);
    std::vector<uint8_t> gen_buf(stride * height, 0x90);
    std::vector<uint8_t> out_buf(stride * height, 0);

    for (uint64_t f = 0; f < max_frames; ++f) {
        const bool use_gen = (f >= max_frames / 2);
        const uint8_t* src = use_gen ? gen_buf.data() : real_buf.data();
        mirrorglass::normalize_bt709_full_to_limited_bgra(src, out_buf.data(), static_cast<size_t>(width) * height);
        const auto tag = use_gen ? mirrorglass::FrameSource::GENERATED : mirrorglass::FrameSource::REAL;
        ring.push_frame(out_buf.data(), width, height, stride, monotonic_ns(), tag);
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }

    std::cout << "mirrorglass_compositor wrote " << max_frames << " frames to " << shm_name << "\n";
    return 0;
}

