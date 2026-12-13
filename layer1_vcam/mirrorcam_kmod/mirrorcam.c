// SPDX-License-Identifier: GPL-2.0-only
/*
 * mirrorcam.c - MIRRORGLASS Custom V4L2 Virtual Camera Kernel Module (Layer 1)
 *
 * Supports:
 * - descriptor_set=0 (Variant A "fresh" synthetic descriptors) or
 *   descriptor_set=1 (Variant B "copied" built-in camera descriptors) per D3.
 * - Custom module parameters: card_name, driver_name, bus_info, fw_version, serial_str.
 * - MIRRORCAM_SWITCH_SOURCE ioctl to switch active source tag (0=real, 1=generated).
 * - V4L2 capture interface (VIDIOC_QUERYCAP, ENUM_FMT, ENUM_FRAMESIZES,
 *   ENUM_FRAMEINTERVALS, G_FMT, S_FMT, TRY_FMT, G_PARM, S_PARM,
 *   REQBUFS, QUERYBUF, QBUF, DQBUF, STREAMON, STREAMOFF) via videobuf2-vmalloc.
 * - Standard V4L2 controls (brightness, contrast, saturation, hue, gamma,
 *   white balance, power line frequency, sharpness, backlight, exposure, privacy).
 */

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/version.h>
#include <linux/errno.h>
#include <linux/mutex.h>
#include <linux/slab.h>
#include <linux/timer.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/jiffies.h>
#include <linux/videodev2.h>
#include <media/v4l2-device.h>
#include <media/v4l2-ioctl.h>
#include <media/v4l2-fh.h>
#include <media/v4l2-ctrls.h>
#include <media/videobuf2-v4l2.h>
#include <media/videobuf2-vmalloc.h>

#define MIRRORCAM_MODULE_NAME "mirrorcam"
#define MIRRORCAM_DEFAULT_WIDTH 1280
#define MIRRORCAM_DEFAULT_HEIGHT 720
#define MIRRORCAM_MAX_FRAME_SIZE (1920 * 1080 * 2)

#define MIRRORCAM_IOC_MAGIC 'M'
#define MIRRORCAM_SWITCH_SOURCE _IOW(MIRRORCAM_IOC_MAGIC, 1, __u32)

static int descriptor_set = 0; /* 0 = Variant A (fresh), 1 = Variant B (copied) */
module_param(descriptor_set, int, 0444);
MODULE_PARM_DESC(descriptor_set, "Descriptor variant: 0=fresh (Variant A), 1=copied (Variant B)");

static int video_nr = -1;
module_param(video_nr, int, 0444);
MODULE_PARM_DESC(video_nr, "V4L2 video device minor number (-1 for auto)");

static char *card_name = "MirrorCam Virtual Camera";
module_param(card_name, charp, 0444);
MODULE_PARM_DESC(card_name, "V4L2 capability.card string");

static char *driver_name = "mirrorcam";
module_param(driver_name, charp, 0444);
MODULE_PARM_DESC(driver_name, "V4L2 capability.driver string");

static char *bus_info = "platform:mirrorcam-0";
module_param(bus_info, charp, 0444);
MODULE_PARM_DESC(bus_info, "V4L2 capability.bus_info string");

static unsigned int fw_version = LINUX_VERSION_CODE;
module_param(fw_version, uint, 0444);
MODULE_PARM_DESC(fw_version, "V4L2 capability.version");

static char *serial_str = "MG-0001-FRESH";
module_param(serial_str, charp, 0444);
MODULE_PARM_DESC(serial_str, "Device serial metadata");

struct mirrorcam_size {
    u32 width;
    u32 height;
    u32 fps;
};

static const struct mirrorcam_size mirrorcam_sizes[] = {
    { 1280, 720, 30 },
    {  960, 540, 30 },
    {  640, 480, 30 },
    {  640, 360, 30 },
    {  320, 240, 30 },
    {  320, 180, 30 },
};

struct mirrorcam_buf {
    struct vb2_v4l2_buffer vb;
    struct list_head list;
};

struct mirrorcam_dev {
    struct v4l2_device v4l2_dev;
    struct video_device vdev;
    struct vb2_queue vb_queue;
    struct v4l2_ctrl_handler ctrl_handler;
    struct mutex lock;
    spinlock_t qlock;
    struct list_head buf_list;
    struct timer_list frame_timer;
    struct v4l2_pix_format fmt;
    u32 fps;
    u8 *frame_buf;
    size_t frame_buf_size;
    spinlock_t frame_lock;
    bool has_frame;
    u32 sequence;
    u32 active_source;
    bool streaming;
    s32 brightness;
};

static struct mirrorcam_dev *g_dev;

static int mirrorcam_s_ctrl(struct v4l2_ctrl *ctrl)
{
    struct mirrorcam_dev *dev = container_of(ctrl->handler, struct mirrorcam_dev, ctrl_handler);

    if (ctrl->id == V4L2_CID_BRIGHTNESS)
        dev->brightness = ctrl->val;
    return 0;
}

static const struct v4l2_ctrl_ops mirrorcam_ctrl_ops = {
    .s_ctrl = mirrorcam_s_ctrl,
};

static int mirrorcam_init_controls(struct mirrorcam_dev *dev)
{
    struct v4l2_ctrl_handler *hdl = &dev->ctrl_handler;
    struct v4l2_ctrl *privacy;

    v4l2_ctrl_handler_init(hdl, 14);

    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_BRIGHTNESS, 0, 255, 1, 128);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_CONTRAST, 0, 255, 1, 32);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_SATURATION, 0, 100, 1, 64);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_HUE, -180, 180, 1, 0);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_AUTO_WHITE_BALANCE, 0, 1, 1, 1);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_GAMMA, 90, 150, 1, 120);
    v4l2_ctrl_new_std_menu(hdl, &mirrorcam_ctrl_ops, V4L2_CID_POWER_LINE_FREQUENCY,
                           V4L2_CID_POWER_LINE_FREQUENCY_60HZ, 0,
                           V4L2_CID_POWER_LINE_FREQUENCY_50HZ);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_WHITE_BALANCE_TEMPERATURE, 2800, 6500, 1, 4600);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_SHARPNESS, 0, 7, 1, 3);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_BACKLIGHT_COMPENSATION, 0, 2, 1, 1);
    v4l2_ctrl_new_std_menu(hdl, &mirrorcam_ctrl_ops, V4L2_CID_EXPOSURE_AUTO,
                           V4L2_EXPOSURE_APERTURE_PRIORITY,
                           ~((1 << V4L2_EXPOSURE_MANUAL) | (1 << V4L2_EXPOSURE_APERTURE_PRIORITY)),
                           V4L2_EXPOSURE_APERTURE_PRIORITY);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_EXPOSURE_ABSOLUTE, 4, 1250, 1, 157);
    v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_EXPOSURE_AUTO_PRIORITY, 0, 1, 1, 1);
    privacy = v4l2_ctrl_new_std(hdl, &mirrorcam_ctrl_ops, V4L2_CID_PRIVACY, 0, 1, 1, 0);
    if (privacy)
        privacy->flags |= V4L2_CTRL_FLAG_READ_ONLY;

    if (hdl->error) {
        int err = hdl->error;
        v4l2_ctrl_handler_free(hdl);
        return err;
    }

    dev->v4l2_dev.ctrl_handler = hdl;
    return 0;
}

static void mirrorcam_fill_frame(struct mirrorcam_dev *dev, struct mirrorcam_buf *buf)
{
    void *vaddr = vb2_plane_vaddr(&buf->vb.vb2_buf, 0);
    size_t size = dev->fmt.sizeimage;
    u8 fill_byte = (dev->active_source == 0) ? 0x20 : 0x60;
    unsigned long flags;
    s32 y_delta = dev->brightness - 128;

    if (vaddr && size > 0) {
        spin_lock_irqsave(&dev->frame_lock, flags);
        if (dev->has_frame && dev->frame_buf && dev->frame_buf_size >= size) {
            memcpy(vaddr, dev->frame_buf, size);
        } else {
            memset(vaddr, fill_byte, size);
        }
        spin_unlock_irqrestore(&dev->frame_lock, flags);

        if (y_delta != 0) {
            u8 *p = (u8 *)vaddr;
            size_t i;
            for (i = 0; i < size; i += 2) {
                int y = (int)p[i] + y_delta;
                p[i] = (u8)clamp_t(int, y, 16, 235);
            }
        }
    }
    buf->vb.vb2_buf.timestamp = ktime_get_ns();
    buf->vb.sequence = dev->sequence++;
    buf->vb.field = V4L2_FIELD_NONE;
}

static void mirrorcam_timer_cb(struct timer_list *t)
{
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 16, 0)
    struct mirrorcam_dev *dev = timer_container_of(dev, t, frame_timer);
#else
    struct mirrorcam_dev *dev = from_timer(dev, t, frame_timer);
#endif
    struct mirrorcam_buf *buf = NULL;
    unsigned long flags;
    unsigned int interval_ms = dev->fps ? max(10U, 1000U / dev->fps) : 33U;

    spin_lock_irqsave(&dev->qlock, flags);
    if (!list_empty(&dev->buf_list)) {
        buf = list_first_entry(&dev->buf_list, struct mirrorcam_buf, list);
        list_del(&buf->list);
    }
    spin_unlock_irqrestore(&dev->qlock, flags);

    if (buf) {
        mirrorcam_fill_frame(dev, buf);
        vb2_buffer_done(&buf->vb.vb2_buf, VB2_BUF_STATE_DONE);
    }

    if (dev->streaming) {
        mod_timer(&dev->frame_timer, jiffies + msecs_to_jiffies(interval_ms));
    }
}

static int mirrorcam_queue_setup(struct vb2_queue *vq, unsigned int *nbuffers,
                                 unsigned int *nplanes, unsigned int sizes[],
                                 struct device *alloc_devs[])
{
    struct mirrorcam_dev *dev = vb2_get_drv_priv(vq);
    unsigned int size = dev->fmt.sizeimage;

    if (*nplanes)
        return sizes[0] < size ? -EINVAL : 0;

    *nplanes = 1;
    sizes[0] = size;
    if (*nbuffers < 2)
        *nbuffers = 2;
    return 0;
}

static int mirrorcam_buf_prepare(struct vb2_buffer *vb)
{
    struct mirrorcam_dev *dev = vb2_get_drv_priv(vb->vb2_queue);
    if (vb2_plane_size(vb, 0) < dev->fmt.sizeimage)
        return -EINVAL;
    vb2_set_plane_payload(vb, 0, dev->fmt.sizeimage);
    return 0;
}

static void mirrorcam_buf_queue(struct vb2_buffer *vb)
{
    struct mirrorcam_dev *dev = vb2_get_drv_priv(vb->vb2_queue);
    struct vb2_v4l2_buffer *vbuf = to_vb2_v4l2_buffer(vb);
    struct mirrorcam_buf *buf = container_of(vbuf, struct mirrorcam_buf, vb);
    unsigned long flags;

    spin_lock_irqsave(&dev->qlock, flags);
    list_add_tail(&buf->list, &dev->buf_list);
    spin_unlock_irqrestore(&dev->qlock, flags);
}

static int mirrorcam_start_streaming(struct vb2_queue *vq, unsigned int count)
{
    struct mirrorcam_dev *dev = vb2_get_drv_priv(vq);
    unsigned int interval_ms = dev->fps ? max(10U, 1000U / dev->fps) : 33U;
    dev->sequence = 0;
    dev->streaming = true;
    mod_timer(&dev->frame_timer, jiffies + msecs_to_jiffies(interval_ms));
    return 0;
}

static void mirrorcam_stop_streaming(struct vb2_queue *vq)
{
    struct mirrorcam_dev *dev = vb2_get_drv_priv(vq);
    struct mirrorcam_buf *buf, *tmp;
    unsigned long flags;

    dev->streaming = false;
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 15, 0)
    timer_delete_sync(&dev->frame_timer);
#else
    del_timer_sync(&dev->frame_timer);
#endif

    spin_lock_irqsave(&dev->qlock, flags);
    list_for_each_entry_safe(buf, tmp, &dev->buf_list, list) {
        list_del(&buf->list);
        vb2_buffer_done(&buf->vb.vb2_buf, VB2_BUF_STATE_ERROR);
    }
    spin_unlock_irqrestore(&dev->qlock, flags);
}

static const struct vb2_ops mirrorcam_vb2_ops = {
    .queue_setup     = mirrorcam_queue_setup,
    .buf_prepare     = mirrorcam_buf_prepare,
    .buf_queue       = mirrorcam_buf_queue,
    .start_streaming = mirrorcam_start_streaming,
    .stop_streaming  = mirrorcam_stop_streaming,
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 13, 0)
    .wait_prepare    = vb2_ops_wait_prepare,
    .wait_finish     = vb2_ops_wait_finish,
#endif
};

static int mirrorcam_querycap(struct file *file, void *priv, struct v4l2_capability *cap)
{
    strscpy(cap->driver, driver_name, sizeof(cap->driver));
    strscpy(cap->card, card_name, sizeof(cap->card));
    strscpy(cap->bus_info, bus_info, sizeof(cap->bus_info));
    cap->version = fw_version;
    cap->capabilities = V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_STREAMING |
                        V4L2_CAP_READWRITE | V4L2_CAP_EXT_PIX_FORMAT |
                        V4L2_CAP_DEVICE_CAPS;
    cap->device_caps = V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_STREAMING |
                       V4L2_CAP_READWRITE | V4L2_CAP_EXT_PIX_FORMAT;
    return 0;
}

static int mirrorcam_enum_fmt_vid_cap(struct file *file, void *priv, struct v4l2_fmtdesc *f)
{
    if (f->index > 0)
        return -EINVAL;
    f->pixelformat = V4L2_PIX_FMT_YUYV;
    strscpy(f->description, "YUYV 4:2:2", sizeof(f->description));
    return 0;
}

static int mirrorcam_enum_framesizes(struct file *file, void *priv, struct v4l2_frmsizeenum *fsize)
{
    if (fsize->pixel_format != V4L2_PIX_FMT_YUYV)
        return -EINVAL;
    if (fsize->index >= ARRAY_SIZE(mirrorcam_sizes))
        return -EINVAL;

    fsize->type = V4L2_FRMSIZE_TYPE_DISCRETE;
    fsize->discrete.width = mirrorcam_sizes[fsize->index].width;
    fsize->discrete.height = mirrorcam_sizes[fsize->index].height;
    return 0;
}

static int mirrorcam_enum_frameintervals(struct file *file, void *priv, struct v4l2_frmivalenum *fival)
{
    size_t i;

    if (fival->pixel_format != V4L2_PIX_FMT_YUYV || fival->index > 0)
        return -EINVAL;

    for (i = 0; i < ARRAY_SIZE(mirrorcam_sizes); ++i) {
        if (mirrorcam_sizes[i].width == fival->width && mirrorcam_sizes[i].height == fival->height) {
            fival->type = V4L2_FRMIVAL_TYPE_DISCRETE;
            fival->discrete.numerator = 1;
            fival->discrete.denominator = mirrorcam_sizes[i].fps;
            return 0;
        }
    }
    return -EINVAL;
}

static int mirrorcam_g_fmt_vid_cap(struct file *file, void *priv, struct v4l2_format *f)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    f->fmt.pix = dev->fmt;
    return 0;
}

static int mirrorcam_try_fmt_vid_cap(struct file *file, void *priv, struct v4l2_format *f)
{
    f->fmt.pix.pixelformat = V4L2_PIX_FMT_YUYV;
    if (f->fmt.pix.width < 160)
        f->fmt.pix.width = MIRRORCAM_DEFAULT_WIDTH;
    if (f->fmt.pix.width > 1920)
        f->fmt.pix.width = 1920;
    if (f->fmt.pix.height < 120)
        f->fmt.pix.height = MIRRORCAM_DEFAULT_HEIGHT;
    if (f->fmt.pix.height > 1080)
        f->fmt.pix.height = 1080;
    f->fmt.pix.field = V4L2_FIELD_NONE;
    f->fmt.pix.bytesperline = f->fmt.pix.width * 2;
    f->fmt.pix.sizeimage = f->fmt.pix.bytesperline * f->fmt.pix.height;
    f->fmt.pix.colorspace = V4L2_COLORSPACE_SRGB;
    f->fmt.pix.xfer_func = V4L2_XFER_FUNC_709;
    f->fmt.pix.ycbcr_enc = V4L2_YCBCR_ENC_601;
    f->fmt.pix.quantization = V4L2_QUANTIZATION_DEFAULT;
    return 0;
}

static int mirrorcam_s_fmt_vid_cap(struct file *file, void *priv, struct v4l2_format *f)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    int ret = mirrorcam_try_fmt_vid_cap(file, priv, f);
    if (ret)
        return ret;
    if (vb2_is_busy(&dev->vb_queue))
        return -EBUSY;
    dev->fmt = f->fmt.pix;
    return 0;
}

static int mirrorcam_g_parm(struct file *file, void *priv, struct v4l2_streamparm *parm)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    if (parm->type != V4L2_BUF_TYPE_VIDEO_CAPTURE)
        return -EINVAL;
    parm->parm.capture.capability = V4L2_CAP_TIMEPERFRAME;
    parm->parm.capture.timeperframe.numerator = 1;
    parm->parm.capture.timeperframe.denominator = dev->fps ? dev->fps : 30;
    return 0;
}

static int mirrorcam_s_parm(struct file *file, void *priv, struct v4l2_streamparm *parm)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    if (parm->type != V4L2_BUF_TYPE_VIDEO_CAPTURE)
        return -EINVAL;
    if (parm->parm.capture.timeperframe.numerator > 0 &&
        parm->parm.capture.timeperframe.denominator > 0) {
        u32 req = parm->parm.capture.timeperframe.denominator / parm->parm.capture.timeperframe.numerator;
        dev->fps = clamp_t(u32, req, 1, 60);
    }
    return mirrorcam_g_parm(file, priv, parm);
}

static long mirrorcam_default_ioctl(struct file *file, void *fh, bool valid_prio,
                                    unsigned int cmd, void *arg)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    if (cmd == MIRRORCAM_SWITCH_SOURCE && arg) {
        u32 src = *(u32 *)arg;
        dev->active_source = src;
        pr_info("mirrorcam: switched active_source=%u\n", src);
        return 0;
    }
    return -ENOTTY;
}

static const struct v4l2_ioctl_ops mirrorcam_ioctl_ops = {
    .vidioc_querycap              = mirrorcam_querycap,
    .vidioc_enum_fmt_vid_cap      = mirrorcam_enum_fmt_vid_cap,
    .vidioc_enum_framesizes       = mirrorcam_enum_framesizes,
    .vidioc_enum_frameintervals   = mirrorcam_enum_frameintervals,
    .vidioc_g_fmt_vid_cap         = mirrorcam_g_fmt_vid_cap,
    .vidioc_try_fmt_vid_cap       = mirrorcam_try_fmt_vid_cap,
    .vidioc_s_fmt_vid_cap         = mirrorcam_s_fmt_vid_cap,
    .vidioc_g_parm                = mirrorcam_g_parm,
    .vidioc_s_parm                = mirrorcam_s_parm,
    .vidioc_reqbufs               = vb2_ioctl_reqbufs,
    .vidioc_querybuf              = vb2_ioctl_querybuf,
    .vidioc_qbuf                  = vb2_ioctl_qbuf,
    .vidioc_dqbuf                 = vb2_ioctl_dqbuf,
    .vidioc_streamon              = vb2_ioctl_streamon,
    .vidioc_streamoff             = vb2_ioctl_streamoff,
    .vidioc_default               = mirrorcam_default_ioctl,
};

static ssize_t mirrorcam_fop_write(struct file *file, const char __user *buf,
                                   size_t count, loff_t *ppos)
{
    struct mirrorcam_dev *dev = video_drvdata(file);
    size_t to_copy;
    unsigned long flags;
    u8 *staging;

    if (!dev || !dev->frame_buf || dev->frame_buf_size == 0)
        return -EINVAL;

    to_copy = min(count, dev->frame_buf_size);
    staging = kvmalloc(to_copy, GFP_KERNEL);
    if (!staging)
        return -ENOMEM;

    if (copy_from_user(staging, buf, to_copy)) {
        kvfree(staging);
        return -EFAULT;
    }

    spin_lock_irqsave(&dev->frame_lock, flags);
    memcpy(dev->frame_buf, staging, to_copy);
    dev->has_frame = true;
    spin_unlock_irqrestore(&dev->frame_lock, flags);

    kvfree(staging);
    return (ssize_t)to_copy;
}

static const struct v4l2_file_operations mirrorcam_fops = {
    .owner          = THIS_MODULE,
    .open           = v4l2_fh_open,
    .release        = vb2_fop_release,
    .read           = vb2_fop_read,
    .write          = mirrorcam_fop_write,
    .poll           = vb2_fop_poll,
    .unlocked_ioctl = video_ioctl2,
    .mmap           = vb2_fop_mmap,
};

static int __init mirrorcam_init(void)
{
    int ret;
    struct vb2_queue *q;

    g_dev = kzalloc(sizeof(*g_dev), GFP_KERNEL);
    if (!g_dev)
        return -ENOMEM;

    mutex_init(&g_dev->lock);
    spin_lock_init(&g_dev->qlock);
    spin_lock_init(&g_dev->frame_lock);
    INIT_LIST_HEAD(&g_dev->buf_list);
    timer_setup(&g_dev->frame_timer, mirrorcam_timer_cb, 0);

    g_dev->fps = 30;
    g_dev->brightness = 128;
    g_dev->fmt.width = MIRRORCAM_DEFAULT_WIDTH;
    g_dev->fmt.height = MIRRORCAM_DEFAULT_HEIGHT;
    g_dev->fmt.pixelformat = V4L2_PIX_FMT_YUYV;
    g_dev->fmt.field = V4L2_FIELD_NONE;
    g_dev->fmt.bytesperline = MIRRORCAM_DEFAULT_WIDTH * 2;
    g_dev->fmt.sizeimage = g_dev->fmt.bytesperline * MIRRORCAM_DEFAULT_HEIGHT;
    g_dev->fmt.colorspace = V4L2_COLORSPACE_SRGB;
    g_dev->fmt.xfer_func = V4L2_XFER_FUNC_709;
    g_dev->fmt.ycbcr_enc = V4L2_YCBCR_ENC_601;
    g_dev->fmt.quantization = V4L2_QUANTIZATION_DEFAULT;
    g_dev->frame_buf_size = MIRRORCAM_MAX_FRAME_SIZE;
    g_dev->frame_buf = vzalloc(g_dev->frame_buf_size);
    if (!g_dev->frame_buf) {
        ret = -ENOMEM;
        goto err_free;
    }

    strscpy(g_dev->v4l2_dev.name, driver_name, sizeof(g_dev->v4l2_dev.name));
    ret = v4l2_device_register(NULL, &g_dev->v4l2_dev);
    if (ret)
        goto err_free;

    ret = mirrorcam_init_controls(g_dev);
    if (ret)
        goto err_v4l2;

    q = &g_dev->vb_queue;
    q->type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    q->io_modes = VB2_MMAP | VB2_USERPTR | VB2_READ;
    q->drv_priv = g_dev;
    q->buf_struct_size = sizeof(struct mirrorcam_buf);
    q->ops = &mirrorcam_vb2_ops;
    q->mem_ops = &vb2_vmalloc_memops;
    q->timestamp_flags = V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC;
    q->lock = &g_dev->lock;

    ret = vb2_queue_init(q);
    if (ret)
        goto err_ctrls;

    strscpy(g_dev->vdev.name, card_name, sizeof(g_dev->vdev.name));
    g_dev->vdev.v4l2_dev = &g_dev->v4l2_dev;
    g_dev->vdev.ctrl_handler = &g_dev->ctrl_handler;
    g_dev->vdev.fops = &mirrorcam_fops;
    g_dev->vdev.ioctl_ops = &mirrorcam_ioctl_ops;
    g_dev->vdev.release = video_device_release_empty;
    g_dev->vdev.lock = &g_dev->lock;
    g_dev->vdev.queue = q;
    g_dev->vdev.device_caps = V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_STREAMING |
                              V4L2_CAP_READWRITE | V4L2_CAP_EXT_PIX_FORMAT;
    video_set_drvdata(&g_dev->vdev, g_dev);

    ret = video_register_device(&g_dev->vdev, VFL_TYPE_VIDEO, video_nr);
    if (ret)
        goto err_vb2;

    pr_info("mirrorcam: registered /dev/video%d (descriptor_set=%d card='%s' driver='%s' serial='%s')\n",
            g_dev->vdev.num, descriptor_set, card_name, driver_name, serial_str);
    return 0;

err_vb2:
    vb2_queue_release(q);
err_ctrls:
    v4l2_ctrl_handler_free(&g_dev->ctrl_handler);
err_v4l2:
    v4l2_device_unregister(&g_dev->v4l2_dev);
err_free:
    vfree(g_dev->frame_buf);
    kfree(g_dev);
    g_dev = NULL;
    return ret;
}

static void __exit mirrorcam_exit(void)
{
    if (!g_dev)
        return;
    video_unregister_device(&g_dev->vdev);
    vb2_queue_release(&g_dev->vb_queue);
    v4l2_ctrl_handler_free(&g_dev->ctrl_handler);
    v4l2_device_unregister(&g_dev->v4l2_dev);
    vfree(g_dev->frame_buf);
    kfree(g_dev);
    g_dev = NULL;
    pr_info("mirrorcam: unloaded cleanly\n");
}

module_init(mirrorcam_init);
module_exit(mirrorcam_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("MIRRORGLASS Research");
MODULE_DESCRIPTION("MIRRORGLASS V4L2 virtual camera driver with configurable descriptors");
