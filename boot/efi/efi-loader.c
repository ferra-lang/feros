/* efi-loader.c — FerOS UEFI loader (Group 4, real hardware).
 *
 * A freestanding x86-64 EFI application (BOOTX64.EFI, the
 * removable-media fallback path). It:
 *   1. opens \EFI\FEROS\KERNEL.ELF on its own boot volume
 *      (Simple File System via the Loaded Image protocol),
 *   2. loads the kernel ELF PT_LOAD segments at their linked
 *      physical addresses (AllocatePages/AllocateAddress),
 *   3. picks a GOP mode no larger than 1280x800 (the display
 *      server's framebuffer window), preferring BGRX8888,
 *   4. synthesises a Multiboot2-shaped boot-info block
 *      (command line, framebuffer, ACPI RSDP copy, memory map
 *      converted from the UEFI map) so the kernel's existing
 *      boot-info parser works unchanged,
 *   5. calls ExitBootServices and jumps to the kernel's
 *      64-bit efi_entry (kernel/boot.s) with RBX = boot info,
 *      the same register contract as Multiboot2/PVH.
 *
 * No libc, no gnu-efi: the handful of EFI structures used are
 * declared here. Build: scripts/build-efi.sh (clang + lld).
 * Limits: x86-64 only; no Secure Boot signing (the image is
 * unsigned; OVMF with Secure Boot enforced will refuse it);
 * the kernel file path is fixed; load options are ignored.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef unsigned long long usize;
typedef u64 efi_status;
typedef void *efi_handle;

#define EFI_SUCCESS 0
#define NULL ((void *)0)

typedef struct {
    u32 data1;
    u16 data2;
    u16 data3;
    u8 data4[8];
} efi_guid;

static const efi_guid GUID_LOADED_IMAGE = {
    0x5b1b31a1, 0x9562, 0x11d2, {0x8e, 0x3f, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const efi_guid GUID_SIMPLE_FS = {
    0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const efi_guid GUID_FILE_INFO = {
    0x09576e92, 0x6d3f, 0x11d2, {0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const efi_guid GUID_GOP = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
static const efi_guid GUID_ACPI20 = {
    0x8868e871, 0xe4f1, 0x11d3, {0xbc, 0x22, 0x00, 0x80, 0x5f, 0x43, 0xc8, 0x88}};
static const efi_guid GUID_ACPI10 = {
    0xeb9d2d30, 0x2d88, 0x11d3, {0x9a, 0x16, 0x00, 0x90, 0x27, 0x3f, 0xc1, 0x4d}};

/* EFI_BOOT_SERVICES, fields in spec order (only the used ones
 * are typed; the rest are placeholders keeping offsets exact). */
typedef struct {
    u8 hdr[24];
    void *raise_tpl;        /* 24 */
    void *restore_tpl;      /* 32 */
    efi_status (*allocate_pages)(u32 type, u32 mem_type, usize pages,
                                 u64 *addr); /* 40 */
    void *free_pages;       /* 48 */
    efi_status (*get_memory_map)(usize *size, void *map, usize *key,
                                 usize *desc_size, u32 *desc_ver); /* 56 */
    efi_status (*allocate_pool)(u32 mem_type, usize size, void **ptr); /* 64 */
    void *free_pool;        /* 72 */
    void *create_event;     /* 80 */
    void *set_timer;        /* 88 */
    void *wait_for_event;   /* 96 */
    void *signal_event;     /* 104 */
    void *close_event;      /* 112 */
    void *check_event;      /* 120 */
    void *install_protocol; /* 128 */
    void *reinstall_protocol; /* 136 */
    void *uninstall_protocol; /* 144 */
    efi_status (*handle_protocol)(efi_handle h, const efi_guid *guid,
                                  void **iface); /* 152 */
    void *reserved;         /* 160 */
    void *register_notify;  /* 168 */
    void *locate_handle;    /* 176 */
    void *locate_device_path; /* 184 */
    void *install_config_table; /* 192 */
    void *load_image;       /* 200 */
    void *start_image;      /* 208 */
    void *exit;             /* 216 */
    void *unload_image;     /* 224 */
    efi_status (*exit_boot_services)(efi_handle image, usize key); /* 232 */
    void *get_next_mono;    /* 240 */
    efi_status (*stall)(usize usec); /* 248 */
    efi_status (*set_watchdog)(usize timeout, u64 code, usize data_size,
                               u16 *data); /* 256 */
    void *connect_controller;    /* 264 */
    void *disconnect_controller; /* 272 */
    void *open_protocol;         /* 280 */
    void *close_protocol;        /* 288 */
    void *open_protocol_info;    /* 296 */
    void *protocols_per_handle;  /* 304 */
    void *locate_handle_buffer;  /* 312 */
    efi_status (*locate_protocol)(const efi_guid *guid, void *reg,
                                  void **iface); /* 320 */
} boot_services;

typedef struct {
    efi_guid vendor_guid;
    void *vendor_table;
} config_table;

typedef struct {
    u8 hdr[24];
    u16 *firmware_vendor;   /* 24 */
    u32 firmware_revision;  /* 32 */
    u32 pad0;
    efi_handle con_in_handle;  /* 40 */
    void *con_in;              /* 48 */
    efi_handle con_out_handle; /* 56 */
    void *con_out;             /* 64 */
    efi_handle std_err_handle; /* 72 */
    void *std_err;             /* 80 */
    void *runtime_services;    /* 88 */
    boot_services *bs;         /* 96 */
    usize num_table_entries;   /* 104 */
    config_table *config_table; /* 112 */
} system_table;

typedef struct {
    u32 revision;
    u32 pad;
    efi_handle parent;
    system_table *st;
    efi_handle device_handle;
    void *file_path;
    void *reserved;
    u32 load_options_size;
    u32 pad2;
    void *load_options;
    void *image_base;
    u64 image_size;
} loaded_image;

typedef struct file_proto file_proto;
struct file_proto {
    u64 revision;
    efi_status (*open)(file_proto *self, file_proto **out, const u16 *name,
                       u64 mode, u64 attrs);
    efi_status (*close)(file_proto *self);
    void *delete_;
    efi_status (*read)(file_proto *self, usize *size, void *buf);
    void *write;
    void *get_pos;
    void *set_pos;
    efi_status (*get_info)(file_proto *self, const efi_guid *guid,
                           usize *size, void *buf);
};

typedef struct {
    u64 revision;
    efi_status (*open_volume)(void *self, file_proto **root);
} simple_fs;

typedef struct {
    u32 version;
    u32 width;
    u32 height;
    u32 pixel_format; /* 0 RGBX, 1 BGRX, 2 bitmask, 3 blt-only */
    u32 mask[4];
    u32 pixels_per_scanline;
} gop_mode_info;

typedef struct {
    u32 max_mode;
    u32 mode;
    gop_mode_info *info;
    usize size_of_info;
    u64 frame_buffer_base;
    usize frame_buffer_size;
} gop_mode;

typedef struct {
    efi_status (*query_mode)(void *self, u32 mode, usize *size,
                             gop_mode_info **info);
    efi_status (*set_mode)(void *self, u32 mode);
    void *blt;
    gop_mode *mode;
} gop_proto;

typedef struct {
    u32 type;
    u32 pad;
    u64 phys_start;
    u64 virt_start;
    u64 num_pages;
    u64 attribute;
} mem_desc;

/* ---- tiny helpers ---- */
static system_table *g_st;

static void mem_set(void *dst, u8 v, usize n) {
    u8 *d = (u8 *)dst;
    for (usize i = 0; i < n; i++) d[i] = v;
}
static void mem_copy(void *dst, const void *src, usize n) {
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    for (usize i = 0; i < n; i++) d[i] = s[i];
}
static int str_eq(const char *a, const char *b) {
    usize i = 0;
    while (a[i] && b[i]) {
        if (a[i] != b[i]) return 0;
        i++;
    }
    return a[i] == b[i];
}
static int guid_eq(const efi_guid *a, const efi_guid *b) {
    const u8 *x = (const u8 *)a;
    const u8 *y = (const u8 *)b;
    for (int i = 0; i < 16; i++)
        if (x[i] != y[i]) return 0;
    return 1;
}

/* Log to COM1 (the kernel's serial console; QEMU gates read it)
 * and to the firmware console. */
static void log_char(char c) {
    __asm__ volatile("outb %0, %1" ::"a"((u8)c), "Nd"((u16)0x3f8));
}
static void log_str(const char *s) {
    u16 buf[128];
    usize n = 0;
    for (usize i = 0; s[i]; i++) {
        log_char(s[i]);
        if (s[i] == '\n') log_char('\r');
        if (n < 126) buf[n++] = (u16)(u8)s[i];
    }
    buf[n] = 0;
    if (g_st && g_st->con_out) {
        typedef efi_status (*out_fn)(void *, const u16 *);
        out_fn fn = *(out_fn *)((u8 *)g_st->con_out + 8);
        fn(g_st->con_out, buf);
    }
}
static void log_dec(u64 v) {
    char tmp[24];
    int i = 0;
    if (v == 0) tmp[i++] = '0';
    char rev[24];
    int r = 0;
    while (v) {
        rev[r++] = (char)('0' + (v % 10));
        v /= 10;
    }
    while (r) tmp[i++] = rev[--r];
    tmp[i] = 0;
    log_str(tmp);
}
static efi_status fail(const char *msg) {
    log_str("FerOS EFI loader: ERROR ");
    log_str(msg);
    log_str("\n");
    if (g_st && g_st->bs) g_st->bs->stall(3000000);
    return 1;
}

/* ---- ELF64 (kernel image) ---- */
static u16 rd16(const u8 *p) { return (u16)(p[0] | (p[1] << 8)); }
static u32 rd32(const u8 *p) {
    return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) |
           ((u32)p[3] << 24);
}
static u64 rd64(const u8 *p) {
    return (u64)rd32(p) | ((u64)rd32(p + 4) << 32);
}

/* Find a symbol value in the ELF symtab (efi_entry). */
static u64 elf_symbol(const u8 *elf, usize len, const char *name) {
    if (len < 64) return 0;
    u64 shoff = rd64(elf + 40);
    u16 shentsize = rd16(elf + 58);
    u16 shnum = rd16(elf + 60);
    for (u16 i = 0; i < shnum; i++) {
        const u8 *sh = elf + shoff + (usize)i * shentsize;
        if (sh + 64 > elf + len) break;
        if (rd32(sh + 4) != 2) continue; /* SHT_SYMTAB */
        u64 symoff = rd64(sh + 24);
        u64 symsize = rd64(sh + 32);
        u32 link = rd32(sh + 40);
        u64 entsize = rd64(sh + 56);
        const u8 *strsh = elf + shoff + (usize)link * shentsize;
        u64 stroff = rd64(strsh + 24);
        if (entsize == 0) continue;
        for (u64 s = 0; s + entsize <= symsize; s += entsize) {
            const u8 *sym = elf + symoff + s;
            u32 noff = rd32(sym);
            if (str_eq((const char *)(elf + stroff + noff), name))
                return rd64(sym + 8);
        }
    }
    return 0;
}

efi_status efi_main(efi_handle image, system_table *st) {
    g_st = st;
    boot_services *bs = st->bs;
    bs->set_watchdog(0, 0, 0, NULL);
    log_str("FerOS EFI loader: starting\n");

    /* 1. Open \EFI\FEROS\KERNEL.ELF on the boot volume. */
    loaded_image *li = NULL;
    if (bs->handle_protocol(image, &GUID_LOADED_IMAGE, (void **)&li) !=
            EFI_SUCCESS ||
        !li || !li->device_handle)
        return fail("no Loaded Image protocol");
    simple_fs *fs = NULL;
    if (bs->handle_protocol(li->device_handle, &GUID_SIMPLE_FS,
                            (void **)&fs) != EFI_SUCCESS ||
        !fs)
        return fail("no Simple File System on boot device");
    file_proto *root = NULL;
    if (fs->open_volume(fs, &root) != EFI_SUCCESS || !root)
        return fail("cannot open boot volume");
    static const u16 kernel_path[] = {'\\', 'E', 'F', 'I', '\\', 'F', 'E',
                                      'R', 'O', 'S', '\\', 'K', 'E', 'R',
                                      'N', 'E', 'L', '.', 'E', 'L', 'F', 0};
    file_proto *kf = NULL;
    if (root->open(root, &kf, kernel_path, 1 /* READ */, 0) != EFI_SUCCESS ||
        !kf)
        return fail("KERNEL.ELF not found on ESP");
    u8 info_buf[256];
    usize info_size = sizeof(info_buf);
    if (kf->get_info(kf, &GUID_FILE_INFO, &info_size, info_buf) !=
        EFI_SUCCESS)
        return fail("cannot stat KERNEL.ELF");
    u64 file_size = rd64(info_buf + 8);
    u8 *elf = NULL;
    if (bs->allocate_pool(2 /* LoaderData */, (usize)file_size,
                          (void **)&elf) != EFI_SUCCESS ||
        !elf)
        return fail("out of memory for kernel file");
    usize read_size = (usize)file_size;
    if (kf->read(kf, &read_size, elf) != EFI_SUCCESS ||
        read_size != file_size)
        return fail("cannot read KERNEL.ELF");
    kf->close(kf);
    if (file_size < 64 || elf[0] != 0x7f || elf[1] != 'E' || elf[2] != 'L' ||
        elf[3] != 'F' || elf[4] != 2)
        return fail("KERNEL.ELF is not ELF64");
    u64 entry = elf_symbol(elf, (usize)file_size, "efi_entry");
    if (!entry) return fail("kernel has no efi_entry symbol");

    /* 2. Load PT_LOAD segments at their physical addresses. */
    u64 phoff = rd64(elf + 32);
    u16 phentsize = rd16(elf + 54);
    u16 phnum = rd16(elf + 56);
    u64 load_lo = ~0ULL, load_hi = 0;
    for (u16 i = 0; i < phnum; i++) {
        const u8 *ph = elf + phoff + (usize)i * phentsize;
        if (rd32(ph) != 1) continue; /* PT_LOAD */
        u64 paddr = rd64(ph + 24);
        u64 memsz = rd64(ph + 40);
        if (paddr < load_lo) load_lo = paddr;
        if (paddr + memsz > load_hi) load_hi = paddr + memsz;
    }
    if (load_lo == ~0ULL || load_hi <= load_lo)
        return fail("kernel has no PT_LOAD segments");
    u64 alloc_addr = load_lo & ~0xfffULL;
    usize alloc_pages =
        (usize)((load_hi - alloc_addr + 0xfff) / 0x1000);
    if (bs->allocate_pages(2 /* AllocateAddress */, 2 /* LoaderData */,
                           alloc_pages, &alloc_addr) != EFI_SUCCESS)
        return fail("cannot allocate kernel load address");
    mem_set((void *)(usize)alloc_addr, 0, alloc_pages * 0x1000);
    for (u16 i = 0; i < phnum; i++) {
        const u8 *ph = elf + phoff + (usize)i * phentsize;
        if (rd32(ph) != 1) continue;
        u64 off = rd64(ph + 8);
        u64 paddr = rd64(ph + 24);
        u64 filesz = rd64(ph + 32);
        mem_copy((void *)(usize)paddr, elf + off, (usize)filesz);
    }
    log_str("FerOS EFI loader: kernel loaded at ");
    log_dec(load_lo);
    log_str(" bytes ");
    log_dec(file_size);
    log_str("\n");

    /* 3. GOP: largest mode <= 1280x800, BGRX preferred. */
    u64 fb_base = 0;
    u32 fb_w = 0, fb_h = 0, fb_ppsl = 0, fb_fmt = 3;
    gop_proto *gop = NULL;
    if (bs->locate_protocol(&GUID_GOP, NULL, (void **)&gop) ==
            EFI_SUCCESS &&
        gop && gop->mode) {
        u32 best = 0xffffffffu;
        u64 best_score = 0;
        for (u32 m = 0; m < gop->mode->max_mode; m++) {
            usize sz = 0;
            gop_mode_info *mi = NULL;
            if (gop->query_mode(gop, m, &sz, &mi) != EFI_SUCCESS || !mi)
                continue;
            if (mi->width > 1280 || mi->height > 800 || mi->width < 640 ||
                mi->height < 480)
                continue;
            if (mi->pixel_format > 1) continue; /* direct framebuffer only */
            u64 score = (u64)mi->width * mi->height +
                        (mi->pixel_format == 1 ? (1ULL << 40) : 0);
            if (score > best_score) {
                best_score = score;
                best = m;
            }
        }
        if (best != 0xffffffffu) gop->set_mode(gop, best);
        gop_mode_info *mi = gop->mode->info;
        if (mi && mi->pixel_format <= 1) {
            fb_base = gop->mode->frame_buffer_base;
            fb_w = mi->width;
            fb_h = mi->height;
            fb_ppsl = mi->pixels_per_scanline;
            fb_fmt = mi->pixel_format;
        }
    }
    log_str("FerOS EFI loader: GOP ");
    log_dec(fb_w);
    log_str("x");
    log_dec(fb_h);
    log_str(" fmt ");
    log_dec(fb_fmt);
    log_str("\n");

    /* ACPI RSDP from the configuration table (2.0 preferred). */
    void *rsdp = NULL;
    int rsdp_rev2 = 0;
    for (usize i = 0; i < st->num_table_entries; i++) {
        if (guid_eq(&st->config_table[i].vendor_guid, &GUID_ACPI20)) {
            rsdp = st->config_table[i].vendor_table;
            rsdp_rev2 = 1;
        } else if (!rsdp &&
                   guid_eq(&st->config_table[i].vendor_guid, &GUID_ACPI10)) {
            rsdp = st->config_table[i].vendor_table;
        }
    }
    log_str(rsdp ? "FerOS EFI loader: ACPI RSDP found\n"
                 : "FerOS EFI loader: no ACPI RSDP\n");

    /* 4. Boot-info block + memory-map buffer (allocated before
     * the final GetMemoryMap so the map is stable). */
    u64 bootinfo = 0;
    if (bs->allocate_pages(0 /* AllocateAnyPages */, 2 /* LoaderData */,
                           16, &bootinfo) != EFI_SUCCESS)
        return fail("cannot allocate boot info");
    u8 *map_buf = NULL;
    if (bs->allocate_pool(2, 65536, (void **)&map_buf) != EFI_SUCCESS)
        return fail("cannot allocate memory map buffer");

    log_str("FerOS EFI loader: ExitBootServices, jumping to kernel\n");
    for (int attempt = 0; attempt < 8; attempt++) {
        usize map_size = 65536;
        usize map_key = 0;
        usize desc_size = 0;
        u32 desc_ver = 0;
        if (bs->get_memory_map(&map_size, map_buf, &map_key, &desc_size,
                               &desc_ver) != EFI_SUCCESS)
            return fail("GetMemoryMap failed");
        /* Build the Multiboot2-shaped info block. */
        u8 *bi = (u8 *)(usize)bootinfo;
        mem_set(bi, 0, 16 * 0x1000);
        usize off = 8;
        /* Tag 1: command line. */
        {
            const char *cmd = "feros.uefi=1";
            usize len = 0;
            while (cmd[len]) len++;
            u32 size = (u32)(8 + len + 1);
            *(u32 *)(bi + off) = 1;
            *(u32 *)(bi + off + 4) = size;
            mem_copy(bi + off + 8, cmd, len + 1);
            off += (size + 7) & ~(usize)7;
        }
        /* Tag 8: framebuffer (+ FerOS extension words at +32:
         * pixel format, pixels per scanline). */
        if (fb_base) {
            *(u32 *)(bi + off) = 8;
            *(u32 *)(bi + off + 4) = 40;
            *(u64 *)(bi + off + 8) = fb_base;
            *(u32 *)(bi + off + 16) = fb_ppsl * 4; /* pitch bytes */
            *(u32 *)(bi + off + 20) = fb_w;
            *(u32 *)(bi + off + 24) = fb_h;
            bi[off + 28] = 32; /* bpp */
            bi[off + 29] = 1;  /* RGB type */
            *(u32 *)(bi + off + 32) = fb_fmt;
            *(u32 *)(bi + off + 36) = fb_ppsl;
            off += 40;
        }
        /* Tag 14/15: ACPI RSDP copy. */
        if (rsdp) {
            u32 rlen = 20;
            if (rsdp_rev2) {
                rlen = rd32((const u8 *)rsdp + 20);
                if (rlen < 20 || rlen > 4096) rlen = 36;
            }
            u32 size = 8 + rlen;
            *(u32 *)(bi + off) = rsdp_rev2 ? 15 : 14;
            *(u32 *)(bi + off + 4) = size;
            mem_copy(bi + off + 8, rsdp, rlen);
            off += (size + 7) & ~(usize)7;
        }
        /* Tag 6: memory map, UEFI types converted to
         * Multiboot2 types. Only ConventionalMemory is usable
         * RAM (1); ACPI reclaim/NVS keep their types (3/4) so
         * the PMM never hands those pages out; everything else
         * (loader/kernel/boot-info pages included) is
         * reserved (2). */
        {
            usize entries = map_size / desc_size;
            u32 size = (u32)(16 + entries * 24);
            *(u32 *)(bi + off) = 6;
            *(u32 *)(bi + off + 4) = size;
            *(u32 *)(bi + off + 8) = 24; /* entry size */
            *(u32 *)(bi + off + 12) = 0; /* entry version */
            for (usize i = 0; i < entries; i++) {
                const mem_desc *d =
                    (const mem_desc *)(map_buf + i * desc_size);
                u8 *e = bi + off + 16 + i * 24;
                *(u64 *)(e + 0) = d->phys_start;
                *(u64 *)(e + 8) = d->num_pages * 0x1000ULL;
                u32 t = 2;
                if (d->type == 7) t = 1;       /* Conventional */
                else if (d->type == 9) t = 3;  /* ACPI reclaim */
                else if (d->type == 10) t = 4; /* ACPI NVS */
                else if (d->type == 8) t = 5;  /* Unusable */
                *(u32 *)(e + 16) = t;
                *(u32 *)(e + 20) = 0;
            }
            off += (size + 7) & ~(usize)7;
        }
        /* End tag. */
        *(u32 *)(bi + off) = 0;
        *(u32 *)(bi + off + 4) = 8;
        off += 8;
        *(u32 *)(bi + 0) = (u32)off;
        *(u32 *)(bi + 4) = 0;

        /* No logging here: ConOut may allocate and change
         * the memory map key between GetMemoryMap and
         * ExitBootServices. */
        if (bs->exit_boot_services(image, map_key) == EFI_SUCCESS) {
            __asm__ volatile("cli\n\t"
                             "mov %0, %%rbx\n\t"
                             "jmp *%1\n\t"
                             :
                             : "r"(bootinfo), "r"(entry)
                             : "memory");
            __builtin_unreachable();
        }
        /* Map changed under us: retry with a fresh map. */
    }
    return fail("ExitBootServices failed");
}
