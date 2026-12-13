#include <linux/module.h>
#include <linux/export-internal.h>
#include <linux/compiler.h>

MODULE_INFO(name, KBUILD_MODNAME);

__visible struct module __this_module
__section(".gnu.linkonce.this_module") = {
	.name = KBUILD_MODNAME,
	.init = init_module,
#ifdef CONFIG_MODULE_UNLOAD
	.exit = cleanup_module,
#endif
	.arch = MODULE_ARCH_INIT,
};



static const struct modversion_info ____versions[]
__used __section("__versions") = {
	{ 0x9479a1e8, "strnlen" },
	{ 0xd70733be, "sized_strscpy" },
	{ 0xe54e0a6b, "__fortify_panic" },
	{ 0x2f2b21e7, "video_unregister_device" },
	{ 0x2b9f6dad, "vb2_queue_release" },
	{ 0xe423e854, "v4l2_device_unregister" },
	{ 0xf1de9e85, "vfree" },
	{ 0xcb8b6ec6, "kfree" },
	{ 0xde2123bc, "vb2_plane_vaddr" },
	{ 0x27683a56, "memset" },
	{ 0x97acb853, "ktime_get" },
	{ 0xbf59dce8, "vb2_buffer_done" },
	{ 0x4f1e5fd0, "__list_del_entry_valid_or_report" },
	{ 0xe4de56b4, "__ubsan_handle_load_invalid_value" },
	{ 0xbd03ed67, "random_kmalloc_seed" },
	{ 0x88f79fc5, "kmalloc_caches" },
	{ 0x58fe484a, "__kmalloc_cache_noprof" },
	{ 0x9aa6980d, "mutex_init_generic" },
	{ 0x02f9bbf0, "timer_init_key" },
	{ 0xd7a59a65, "vzalloc_noprof" },
	{ 0x1d4cc622, "v4l2_device_register" },
	{ 0xa183d4d5, "vb2_vmalloc_memops" },
	{ 0xab9887e1, "vb2_queue_init" },
	{ 0x2f2b21e7, "video_device_release_empty" },
	{ 0x72e1e040, "__video_register_device" },
	{ 0x2352b148, "timer_delete_sync" },
	{ 0xa7444e19, "vb2_fop_read" },
	{ 0xf2155be2, "vb2_fop_poll" },
	{ 0xeea65a64, "video_ioctl2" },
	{ 0xd3b2c090, "vb2_fop_mmap" },
	{ 0x1e6a278f, "v4l2_fh_open" },
	{ 0x67fb077e, "vb2_fop_release" },
	{ 0xaabb068c, "vb2_ioctl_reqbufs" },
	{ 0x74661e7b, "vb2_ioctl_querybuf" },
	{ 0x74661e7b, "vb2_ioctl_qbuf" },
	{ 0x74661e7b, "vb2_ioctl_dqbuf" },
	{ 0xa743e8cd, "vb2_ioctl_streamon" },
	{ 0xa743e8cd, "vb2_ioctl_streamoff" },
	{ 0x19ec9a71, "param_ops_charp" },
	{ 0x19ec9a71, "param_ops_uint" },
	{ 0x19ec9a71, "param_ops_int" },
	{ 0xd272d446, "__fentry__" },
	{ 0xd272d446, "__x86_return_thunk" },
	{ 0x75178bdc, "video_devdata" },
	{ 0xe8213e80, "_printk" },
	{ 0xa8ca1b76, "__kvmalloc_node_noprof" },
	{ 0x5cb46e6d, "validate_usercopy_range" },
	{ 0xa61fd7aa, "__check_object_size" },
	{ 0x092a35a2, "_copy_from_user" },
	{ 0x11f4259a, "_raw_spin_lock_irqsave" },
	{ 0xa53f4e29, "memcpy" },
	{ 0x444885a7, "_raw_spin_unlock_irqrestore" },
	{ 0xf1de9e85, "kvfree" },
	{ 0xdc352a3b, "__list_add_valid_or_report" },
	{ 0x058c185a, "jiffies" },
	{ 0x32feeafc, "mod_timer" },
	{ 0x64cdbc79, "module_layout" },
};

static const u32 ____version_ext_crcs[]
__used __section("__version_ext_crcs") = {
	0x9479a1e8,
	0xd70733be,
	0xe54e0a6b,
	0x2f2b21e7,
	0x2b9f6dad,
	0xe423e854,
	0xf1de9e85,
	0xcb8b6ec6,
	0xde2123bc,
	0x27683a56,
	0x97acb853,
	0xbf59dce8,
	0x4f1e5fd0,
	0xe4de56b4,
	0xbd03ed67,
	0x88f79fc5,
	0x58fe484a,
	0x9aa6980d,
	0x02f9bbf0,
	0xd7a59a65,
	0x1d4cc622,
	0xa183d4d5,
	0xab9887e1,
	0x2f2b21e7,
	0x72e1e040,
	0x2352b148,
	0xa7444e19,
	0xf2155be2,
	0xeea65a64,
	0xd3b2c090,
	0x1e6a278f,
	0x67fb077e,
	0xaabb068c,
	0x74661e7b,
	0x74661e7b,
	0x74661e7b,
	0xa743e8cd,
	0xa743e8cd,
	0x19ec9a71,
	0x19ec9a71,
	0x19ec9a71,
	0xd272d446,
	0xd272d446,
	0x75178bdc,
	0xe8213e80,
	0xa8ca1b76,
	0x5cb46e6d,
	0xa61fd7aa,
	0x092a35a2,
	0x11f4259a,
	0xa53f4e29,
	0x444885a7,
	0xf1de9e85,
	0xdc352a3b,
	0x058c185a,
	0x32feeafc,
	0x64cdbc79,
};
static const char ____version_ext_names[]
__used __section("__version_ext_names") =
	"strnlen\0"
	"sized_strscpy\0"
	"__fortify_panic\0"
	"video_unregister_device\0"
	"vb2_queue_release\0"
	"v4l2_device_unregister\0"
	"vfree\0"
	"kfree\0"
	"vb2_plane_vaddr\0"
	"memset\0"
	"ktime_get\0"
	"vb2_buffer_done\0"
	"__list_del_entry_valid_or_report\0"
	"__ubsan_handle_load_invalid_value\0"
	"random_kmalloc_seed\0"
	"kmalloc_caches\0"
	"__kmalloc_cache_noprof\0"
	"mutex_init_generic\0"
	"timer_init_key\0"
	"vzalloc_noprof\0"
	"v4l2_device_register\0"
	"vb2_vmalloc_memops\0"
	"vb2_queue_init\0"
	"video_device_release_empty\0"
	"__video_register_device\0"
	"timer_delete_sync\0"
	"vb2_fop_read\0"
	"vb2_fop_poll\0"
	"video_ioctl2\0"
	"vb2_fop_mmap\0"
	"v4l2_fh_open\0"
	"vb2_fop_release\0"
	"vb2_ioctl_reqbufs\0"
	"vb2_ioctl_querybuf\0"
	"vb2_ioctl_qbuf\0"
	"vb2_ioctl_dqbuf\0"
	"vb2_ioctl_streamon\0"
	"vb2_ioctl_streamoff\0"
	"param_ops_charp\0"
	"param_ops_uint\0"
	"param_ops_int\0"
	"__fentry__\0"
	"__x86_return_thunk\0"
	"video_devdata\0"
	"_printk\0"
	"__kvmalloc_node_noprof\0"
	"validate_usercopy_range\0"
	"__check_object_size\0"
	"_copy_from_user\0"
	"_raw_spin_lock_irqsave\0"
	"memcpy\0"
	"_raw_spin_unlock_irqrestore\0"
	"kvfree\0"
	"__list_add_valid_or_report\0"
	"jiffies\0"
	"mod_timer\0"
	"module_layout\0"
;

MODULE_INFO(depends, "videodev,videobuf2-v4l2,videobuf2-common,videobuf2-vmalloc");


MODULE_INFO(srcversion, "75A360111FE05C195FF13F8");
