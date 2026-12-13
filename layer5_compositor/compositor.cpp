#include "layer5_compositor/compositor.hpp"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>
#include <unistd.h>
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

static void bgra_to_yuyv_bt709(const uint8_t* bgra, uint8_t* yuyv, uint32_t width, uint32_t height) {
    for (uint32_t row = 0; row < height; ++row) {
        const uint8_t* p = bgra + static_cast<size_t>(row) * width * 4;
        uint8_t* out = yuyv + static_cast<size_t>(row) * width * 2;
        for (uint32_t col = 0; col < width; col += 2) {
            const float b0 = p[col * 4 + 0], g0 = p[col * 4 + 1], r0 = p[col * 4 + 2];
            const float b1 = p[(col + 1) * 4 + 0], g1 = p[(col + 1) * 4 + 1], r1 = p[(col + 1) * 4 + 2];
            const uint8_t y0 = mirrorglass::clamp_u8(static_cast<int>(16.0f + 0.182586f * r0 + 0.614231f * g0 + 0.062007f * b0));
            const uint8_t y1 = mirrorglass::clamp_u8(static_cast<int>(16.0f + 0.182586f * r1 + 0.614231f * g1 + 0.062007f * b1));
            const float r = 0.5f * (r0 + r1), g = 0.5f * (g0 + g1), b = 0.5f * (b0 + b1);
            const uint8_t u = mirrorglass::clamp_u8(static_cast<int>(128.0f - 0.100644f * r - 0.338572f * g + 0.439216f * b));
            const uint8_t v = mirrorglass::clamp_u8(static_cast<int>(128.0f + 0.439216f * r - 0.398942f * g - 0.040274f * b));
            out[col * 2 + 0] = y0;
            out[col * 2 + 1] = u;
            out[col * 2 + 2] = y1;
            out[col * 2 + 3] = v;
        }
    }
}

int main(int argc, char** argv) {
    std::string shm_name = mirrorglass::ShmRingBuffer::DEFAULT_SHM_NAME;
    std::string gen_shm_name;
    std::string camera_dev;
    std::string vcam_dev;
    std::string events_path;
    uint32_t width = 1280;
    uint32_t height = 720;
    uint32_t fps = 30;
    uint64_t max_frames = 30;
    uint64_t switch_at = 15;
    int crossfade_ms = 150;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--shm" && i + 1 < argc) shm_name = argv[++i];
        else if (arg == "--gen-shm" && i + 1 < argc) gen_shm_name = argv[++i];
        else if (arg == "--camera" && i + 1 < argc) camera_dev = argv[++i];
        else if (arg == "--vcam" && i + 1 < argc) vcam_dev = argv[++i];
        else if (arg == "--events" && i + 1 < argc) events_path = argv[++i];
        else if (arg == "--frames" && i + 1 < argc) max_frames = std::stoull(argv[++i]);
        else if (arg == "--switch-at" && i + 1 < argc) switch_at = std::stoull(argv[++i]);
        else if (arg == "--crossfade-ms" && i + 1 < argc) crossfade_ms = std::stoi(argv[++i]);
        else if (arg == "--fps" && i + 1 < argc) fps = static_cast<uint32_t>(std::stoul(argv[++i]));
    }

    mirrorglass::ShmRingBuffer ring(shm_name, true, mirrorglass::DEFAULT_RING_CAPACITY, width, height);
    std::unique_ptr<mirrorglass::ShmRingBuffer> gen_ring;
    if (!gen_shm_name.empty()) {
        gen_ring = std::make_unique<mirrorglass::ShmRingBuffer>(gen_shm_name, false, mirrorglass::DEFAULT_RING_CAPACITY, width, height);
    }

    FILE* cam_pipe = nullptr;
    if (!camera_dev.empty()) {
        std::string cmd = "ffmpeg -loglevel error -f v4l2 -framerate " + std::to_string(fps) +
                          " -video_size " + std::to_string(width) + "x" + std::to_string(height) +
                          " -i " + camera_dev + " -f rawvideo -pix_fmt bgra -";
        cam_pipe = popen(cmd.c_str(), "r");
    }

    int vcam_fd = -1;
    if (!vcam_dev.empty()) {
        vcam_fd = ::open(vcam_dev.c_str(), O_WRONLY);
    }

    std::ofstream ev_out;
    if (!events_path.empty()) {
        ev_out.open(events_path, std::ios::app);
    }

#ifdef HAVE_LIBSWSCALE
    SwsContext* sws = sws_getContext(
        static_cast<int>(width), static_cast<int>(height), AV_PIX_FMT_BGRA,
        static_cast<int>(width), static_cast<int>(height), AV_PIX_FMT_BGRA,
        SWS_BILINEAR, nullptr, nullptr, nullptr);
#endif

    const uint32_t stride = width * 4;
    const size_t bgra_bytes = static_cast<size_t>(stride) * height;
    std::vector<uint8_t> real_buf(bgra_bytes, 0x30);
    std::vector<uint8_t> gen_buf(bgra_bytes, 0x90);
    std::vector<uint8_t> blend_buf(bgra_bytes, 0);
    std::vector<uint8_t> out_buf(bgra_bytes, 0);
    std::vector<uint8_t> yuyv_buf(static_cast<size_t>(width) * height * 2, 0);

    const int crossfade_frames = std::max(0, (crossfade_ms * static_cast<int>(fps)) / 1000);
    int crossfade_pos = 0;
    bool in_generated = false;
    bool switching = false;

    for (uint64_t f = 0; f < max_frames; ++f) {
        if (cam_pipe != nullptr) {
            if (std::fread(real_buf.data(), 1, bgra_bytes, cam_pipe) < bgra_bytes) {
                break;
            }
        }
        if (gen_ring) {
            mirrorglass::SlotHeader meta{};
            gen_ring->pop_frame(gen_buf.data(), gen_buf.size(), meta);
        }

        if (!in_generated && !switching && f >= switch_at) {
            const auto decision = mirrorglass::evaluate_phase_alignment(0);
            if (decision == mirrorglass::SwitchDecision::PROCEED || decision == mirrorglass::SwitchDecision::FRAME_HELD) {
                switching = (crossfade_frames > 0);
                in_generated = !switching;
                crossfade_pos = 0;
                if (ev_out.is_open()) {
                    ev_out << "{\"event_type\":\"source_switch\",\"payload\":{\"frame_idx\":" << f << ",\"to\":\"generated\"}}\n";
                }
            }
        }

        const uint8_t* src_ptr = real_buf.data();
        auto tag = mirrorglass::FrameSource::REAL;
        if (switching) {
            const float alpha = static_cast<float>(crossfade_pos + 1) / static_cast<float>(crossfade_frames);
            mirrorglass::crossfade_bgra(real_buf.data(), gen_buf.data(), blend_buf.data(), bgra_bytes, alpha);
            src_ptr = blend_buf.data();
            tag = mirrorglass::FrameSource::CROSSFADE;
            if (++crossfade_pos >= crossfade_frames) {
                switching = false;
                in_generated = true;
            }
        } else if (in_generated) {
            src_ptr = gen_buf.data();
            tag = mirrorglass::FrameSource::GENERATED;
        }

#ifdef HAVE_LIBSWSCALE
        if (sws != nullptr) {
            const uint8_t* in_slices[1] = {src_ptr};
            uint8_t* out_slices[1] = {out_buf.data()};
            const int in_stride[1] = {static_cast<int>(stride)};
            const int out_stride[1] = {static_cast<int>(stride)};
            sws_scale(sws, in_slices, in_stride, 0, static_cast<int>(height), out_slices, out_stride);
            mirrorglass::normalize_bt709_full_to_limited_bgra(out_buf.data(), out_buf.data(), static_cast<size_t>(width) * height);
        } else {
            mirrorglass::normalize_bt709_full_to_limited_bgra(src_ptr, out_buf.data(), static_cast<size_t>(width) * height);
        }
#else
        mirrorglass::normalize_bt709_full_to_limited_bgra(src_ptr, out_buf.data(), static_cast<size_t>(width) * height);
#endif

        const uint64_t pts = monotonic_ns();
        ring.push_frame(out_buf.data(), width, height, stride, pts, tag);

        if (vcam_fd >= 0) {
            bgra_to_yuyv_bt709(out_buf.data(), yuyv_buf.data(), width, height);
            if (::write(vcam_fd, yuyv_buf.data(), yuyv_buf.size()) < 0) {
                ::close(vcam_fd);
                vcam_fd = -1;
            }
        }
        if (ev_out.is_open()) {
            ev_out << "{\"event_type\":\"output_frame\",\"payload\":{\"frame_idx\":" << f
                   << ",\"pts_ns\":" << pts << ",\"source\":\""
                   << (tag == mirrorglass::FrameSource::REAL ? "real" : "generated") << "\"}}\n";
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(cam_pipe ? 0 : 1));
    }

#ifdef HAVE_LIBSWSCALE
    if (sws != nullptr) sws_freeContext(sws);
#endif
    if (vcam_fd >= 0) ::close(vcam_fd);
    if (cam_pipe != nullptr) pclose(cam_pipe);

    std::cout << "mirrorglass_compositor wrote " << max_frames << " frames to " << shm_name << "\n";
    return 0;
}
