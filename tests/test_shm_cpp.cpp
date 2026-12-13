#include "common/shm_ring.hpp"

#include <cassert>
#include <cstring>
#include <iostream>
#include <vector>

int main() {
    const std::string shm_name = "/mirrorglass_test_cpp_ring";
    mirrorglass::ShmRingBuffer::unlink(shm_name);

    {
        mirrorglass::ShmRingBuffer prod(shm_name, true, 4, 4, 2);
        mirrorglass::ShmRingBuffer cons(shm_name, false);

        assert(prod.capacity() == 4);
        assert(cons.capacity() == 4);

        const uint32_t w = 4, h = 2, stride = 16;
        std::vector<uint8_t> frame(stride * h, 0xAB);

        assert(prod.push_frame(frame.data(), w, h, stride, 1000, mirrorglass::FrameSource::REAL));
        assert(prod.write_seq() == 1);

        std::vector<uint8_t> out(stride * h, 0);
        mirrorglass::SlotHeader meta{};
        assert(cons.pop_frame(out.data(), out.size(), meta));
        assert(meta.seq == 0);
        assert(meta.pts_ns == 1000);
        assert(meta.source == static_cast<uint32_t>(mirrorglass::FrameSource::REAL));
        assert(std::memcmp(frame.data(), out.data(), out.size()) == 0);

        // Overrun test: push 6 frames into capacity=4 ring without popping.
        for (uint64_t i = 0; i < 6; ++i) {
            frame[0] = static_cast<uint8_t>(i + 1);
            assert(prod.push_frame(frame.data(), w, h, stride, 2000 + i, mirrorglass::FrameSource::GENERATED));
        }
        assert(prod.overrun_count() == 2);
        assert(cons.pop_frame(out.data(), out.size(), meta));
        assert(meta.seq == 3); // oldest retained after 2 overwrites (1,2 overwritten; wait: read_seq was 1, cap=4 -> 1+4=5 -> seq 3..6)
        assert(out[0] == 3);
    }

    mirrorglass::ShmRingBuffer::unlink(shm_name);
    std::cout << "test_shm_cpp PASSED\n";
    return 0;
}

