#pragma once

/**
 * MIRRORGLASS Lock-Free SPSC Shared Memory Ring Buffer (D19).
 *
 * Layout in /dev/shm/mirrorcam_frames (or named shm):
 * - 64-byte cache-aligned RingHeader:
 *   magic (0x4D43414D "MCAM"), version (1), capacity (8), width, height, stride,
 *   atomic<uint64_t> write_seq, atomic<uint64_t> read_seq, atomic<uint64_t> overrun_count,
 *   reserved padding to 64 bytes.
 * - `capacity` slots, each:
 *   - 64-byte SlotHeader (seq, pts_ns, source_tag, width, height, stride, payload_bytes, reserved)
 *   - MAX_FRAME_BYTES (1920 * 1080 * 4 = 8294400 bytes)
 */

#include <atomic>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <string>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

namespace mirrorglass {

constexpr uint32_t SHM_MAGIC = 0x4D43414Du; // 'MCAM'
constexpr uint32_t SHM_VERSION = 1u;
constexpr uint32_t DEFAULT_RING_CAPACITY = 8u;
constexpr uint32_t MAX_FRAME_WIDTH = 1920u;
constexpr uint32_t MAX_FRAME_HEIGHT = 1080u;
constexpr uint32_t MAX_FRAME_CHANNELS = 4u; // BGRA
constexpr size_t MAX_FRAME_BYTES =
    static_cast<size_t>(MAX_FRAME_WIDTH) * MAX_FRAME_HEIGHT * MAX_FRAME_CHANNELS;

enum class FrameSource : uint32_t {
    REAL = 0,
    GENERATED = 1,
    CROSSFADE = 2,
};

struct alignas(64) RingHeader {
    uint32_t magic;
    uint32_t version;
    uint32_t capacity;
    uint32_t default_width;
    uint32_t default_height;
    uint32_t default_stride;
    std::atomic<uint64_t> write_seq;
    std::atomic<uint64_t> read_seq;
    std::atomic<uint64_t> overrun_count;
    uint8_t reserved[16];
};
static_assert(sizeof(RingHeader) == 64, "RingHeader must be 64 bytes");

struct alignas(64) SlotHeader {
    uint64_t seq;
    uint64_t pts_ns;
    uint32_t source;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t payload_bytes;
    uint32_t flags;
    uint8_t reserved[24];
};
static_assert(sizeof(SlotHeader) == 64, "SlotHeader must be 64 bytes");

struct alignas(64) RingSlot {
    SlotHeader header;
    uint8_t data[MAX_FRAME_BYTES];
};

class ShmRingBuffer {
public:
    static constexpr const char* DEFAULT_SHM_NAME = "/mirrorcam_frames";

    static size_t required_size(uint32_t capacity = DEFAULT_RING_CAPACITY) {
        return sizeof(RingHeader) + static_cast<size_t>(capacity) * sizeof(RingSlot);
    }

    ShmRingBuffer(const std::string& shm_name, bool create,
                  uint32_t capacity = DEFAULT_RING_CAPACITY,
                  uint32_t width = 1280, uint32_t height = 720)
        : shm_name_(shm_name), is_creator_(create) {
        if (capacity == 0 || (capacity & (capacity - 1)) != 0) {
            throw std::invalid_argument("Ring capacity must be a power of 2");
        }
        int flags = create ? (O_CREAT | O_RDWR) : O_RDWR;
        fd_ = shm_open(shm_name_.c_str(), flags, 0660);
        if (fd_ < 0) {
            throw std::runtime_error("shm_open failed for " + shm_name_);
        }
        if (create) {
            size_ = required_size(capacity);
            if (ftruncate(fd_, static_cast<off_t>(size_)) != 0) {
                close(fd_);
                throw std::runtime_error("ftruncate failed");
            }
        } else {
            struct stat st{};
            if (fstat(fd_, &st) != 0 || st.st_size < static_cast<off_t>(sizeof(RingHeader))) {
                close(fd_);
                throw std::runtime_error("fstat failed or SHM too small");
            }
            size_ = static_cast<size_t>(st.st_size);
        }
        void* ptr = mmap(nullptr, size_, PROT_READ | PROT_WRITE, MAP_SHARED, fd_, 0);
        if (ptr == MAP_FAILED) {
            close(fd_);
            throw std::runtime_error("mmap failed");
        }
        base_ = static_cast<uint8_t*>(ptr);
        header_ = reinterpret_cast<RingHeader*>(base_);
        slots_ = reinterpret_cast<RingSlot*>(base_ + sizeof(RingHeader));

        if (create) {
            std::memset(header_, 0, sizeof(RingHeader));
            header_->magic = SHM_MAGIC;
            header_->version = SHM_VERSION;
            header_->capacity = capacity;
            header_->default_width = width;
            header_->default_height = height;
            header_->default_stride = width * MAX_FRAME_CHANNELS;
            header_->write_seq.store(0, std::memory_order_relaxed);
            header_->read_seq.store(0, std::memory_order_relaxed);
            header_->overrun_count.store(0, std::memory_order_relaxed);
        } else {
            if (header_->magic != SHM_MAGIC || header_->version != SHM_VERSION) {
                munmap(base_, size_);
                close(fd_);
                throw std::runtime_error("Invalid SHM ring magic/version");
            }
        }
    }

    ~ShmRingBuffer() {
        if (base_ != nullptr && base_ != MAP_FAILED) {
            munmap(base_, size_);
        }
        if (fd_ >= 0) {
            close(fd_);
        }
    }

    ShmRingBuffer(const ShmRingBuffer&) = delete;
    ShmRingBuffer& operator=(const ShmRingBuffer&) = delete;

    bool push_frame(const uint8_t* data, uint32_t width, uint32_t height,
                    uint32_t stride, uint64_t pts_ns, FrameSource source) {
        const size_t payload_bytes = static_cast<size_t>(stride) * height;
        if (payload_bytes > MAX_FRAME_BYTES) {
            return false;
        }
        const uint32_t cap = header_->capacity;
        uint64_t w = header_->write_seq.load(std::memory_order_relaxed);
        uint64_t r = header_->read_seq.load(std::memory_order_acquire);

        // Overwrite oldest if full (real-time ring semantics) and record overrun.
        if (w - r >= cap) {
            header_->overrun_count.fetch_add(1, std::memory_order_relaxed);
            header_->read_seq.store(w - cap + 1, std::memory_order_release);
        }

        RingSlot& slot = slots_[w & (cap - 1)];
        slot.header.seq = w;
        slot.header.pts_ns = pts_ns;
        slot.header.source = static_cast<uint32_t>(source);
        slot.header.width = width;
        slot.header.height = height;
        slot.header.stride = stride;
        slot.header.payload_bytes = static_cast<uint32_t>(payload_bytes);
        slot.header.flags = 0;
        std::memcpy(slot.data, data, payload_bytes);

        header_->write_seq.store(w + 1, std::memory_order_release);
        return true;
    }

    bool pop_frame(uint8_t* out_buf, size_t out_buf_size, SlotHeader& out_meta) {
        const uint32_t cap = header_->capacity;
        uint64_t r = header_->read_seq.load(std::memory_order_relaxed);
        uint64_t w = header_->write_seq.load(std::memory_order_acquire);
        if (r >= w) {
            return false;
        }
        // If producer lapped consumer, jump to oldest valid slot.
        if (w - r > cap) {
            r = w - cap;
        }
        const RingSlot& slot = slots_[r & (cap - 1)];
        if (slot.header.payload_bytes > out_buf_size) {
            return false;
        }
        out_meta = slot.header;
        std::memcpy(out_buf, slot.data, slot.header.payload_bytes);
        header_->read_seq.store(r + 1, std::memory_order_release);
        return true;
    }

    uint64_t write_seq() const { return header_->write_seq.load(std::memory_order_acquire); }
    uint64_t read_seq() const { return header_->read_seq.load(std::memory_order_acquire); }
    uint64_t overrun_count() const { return header_->overrun_count.load(std::memory_order_acquire); }
    uint32_t capacity() const { return header_->capacity; }

    static void unlink(const std::string& shm_name = DEFAULT_SHM_NAME) {
        shm_unlink(shm_name.c_str());
    }

private:
    std::string shm_name_;
    bool is_creator_;
    int fd_{-1};
    size_t size_{0};
    uint8_t* base_{nullptr};
    RingHeader* header_{nullptr};
    RingSlot* slots_{nullptr};
};

} // namespace mirrorglass

