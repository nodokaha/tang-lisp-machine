// TangLisp v2+SD -- TangLisp v2 with an SD/FAT32 boot stage.
// At boot, after the environment is built, the firmware mounts a FAT32
// card over the SoC SPI master, lists the root directory, restores the
// heap image from HEAPIMG.BIN if a valid one exists (Stage 3c), and
// otherwise evaluates AUTOEXEC.LSP if present. The (save) primitive
// writes the current heap back to HEAPIMG.BIN. The (load NAME)
// primitive evaluates any root-directory file on the card, e.g.
// (load LIB.LSP); nested loads are not supported. Byte arrays
// (make-bytes / bytes-ref / bytes-set! / bytes-length / bytes?) live
// in a small static arena as the foundation for writing drivers in
// Lisp. peek/poke and spi-cs/spi-fast/spi-byte expose the hardware
// to Lisp itself (with ash/logand/logior for bit work), and
// SDREAD.LSP is a working SD driver written in TangLisp on top of
// them. Without a card the firmware falls through to the REPL.
// v2 adds set! and proper tail calls: eval is a trampoline loop, so a
// call in tail position (if branches, last body form, let/begin tail)
// reuses the same C frame instead of growing the stack.
// No libc, no division/modulo operators (RV32I has no div; libgcc avoided).
#define UART_DATA (*(volatile unsigned int *)0x02000000u)
#define UART_STAT (*(volatile unsigned int *)0x02000004u)
#define SPI_DATA  (*(volatile unsigned int *)0x03000000u)
#define SPI_STAT  (*(volatile unsigned int *)0x03000004u)
#define SPI_CTRL  (*(volatile unsigned int *)0x03000008u)

// PROG44: layout_id.h is generated at build time by gen_layout_id.py
// from the linked pass-1 binary (see build_fw.sh); it carries the
// layout fingerprint that world files are stamped with. The build
// fails if the header is missing, so a stale or absent fingerprint
// can never ship silently.
#include "layout_id.h"

// ---------- minimal runtime helpers (in case gcc emits calls) ----------
// volatile pointers: without them (and without -fno-builtin) gcc's
// loop-idiom recognizer turns the loop in memset into a call to
// memset itself -> infinite recursion. That bug cost two builds.
void *memset(void *d, int c, unsigned n)
{
    volatile unsigned char *p = (volatile unsigned char *)d;
    while (n--) *p++ = (unsigned char)c;
    return d;
}
void *memcpy(void *d, const void *s, unsigned n)
{
    volatile unsigned char *p = (volatile unsigned char *)d;
    const unsigned char *q = (const unsigned char *)s;
    while (n--) *p++ = *q++;
    return d;
}

// PicoRV32 is built without the M extension, so gcc's * needs this.
int __mulsi3(int a, int b)
{
    int r = 0;
    unsigned ua = (unsigned)a, ub = (unsigned)b;
    while (ub) {
        if (ub & 1u) r += (int)ua;
        ua <<= 1;
        ub >>= 1;
    }
    return r;
}

// ---------- UART ----------
static void putc_(char c)
{
    while (UART_STAT & 2u) { }
    UART_DATA = (unsigned int)(unsigned char)c;
}
static void puts_(const char *s) { while (*s) putc_(*s++); }
static int getc_(void)
{
    while (!(UART_STAT & 1u)) { }
    return (int)(UART_DATA & 0xFFu);
}

// Launcher key wait: poll the UART for about 5 seconds (50 MHz,
// roughly 8 cycles per poll). Returns the key byte, or -1 on timeout.
static int boot_key_wait(int sec)
{
    long i, n = (long)sec * 6000000L;
    for (i = 0; i < n; i++) {
        if (UART_STAT & 1u) return (int)(UART_DATA & 0xFFu);
    }
    return -1;
}

// divide by 10 without the / operator (binary long division)
static unsigned udiv10(unsigned n)
{
    unsigned q = 0, r = 0;
    int i;
    for (i = 31; i >= 0; i--) {
        r = (r << 1) | ((n >> i) & 1u);
        if (r >= 10u) { r -= 10u; q |= (1u << i); }
    }
    return q;
}
static void putnum(int n)
{
    char buf[12];
    int i = 0;
    unsigned u;
    if (n < 0) { putc_('-'); u = (unsigned)(-n); }
    else u = (unsigned)n;
    if (u == 0) { putc_('0'); return; }
    while (u) {
        unsigned q = udiv10(u);
        buf[i++] = (char)('0' + (int)(u - q * 10u));
        u = q;
    }
    while (i) putc_(buf[--i]);
}


// ---------- SD card (SPI mode) + FAT32 reader/writer ----------
// The low-level part between SDLOW_BEGIN/SDLOW_END is the only piece
// that touches the SPI hardware; the host test build swaps it for a
// disk-image-backed version. Everything FAT uses just sd_init(),
// sd_read_block() and sd_write_block(). Stage 3c wrote by
// overwriting a pre-allocated HEAPIMG.BIN; Stage 3d adds FAT cluster
// allocation and directory creation (see fat_create below).
static void puthex8(unsigned v)
{
    static const char hexd[] = "0123456789ABCDEF";
    putc_(hexd[(v >> 4) & 0xFu]);
    putc_(hexd[v & 0xFu]);
}
static void puthex32(unsigned v)
{
    int i;
    for (i = 7; i >= 0; i--) {
        static const char hexd[] = "0123456789ABCDEF";
        putc_(hexd[(v >> (i * 4)) & 0xFu]);
    }
}
static void sd_delay(unsigned n)
{
    volatile unsigned i;
    for (i = 0; i < n; i++) { }
}

/*SDLOW_BEGIN*/
static unsigned spi_ctrl_shadow = 0;
static void sd_cs(int assert_)
{
    if (assert_) spi_ctrl_shadow |= 1u;
    else         spi_ctrl_shadow &= ~1u;
    SPI_CTRL = spi_ctrl_shadow;
}
static void spi_set_fast(int fast)
{
    if (fast) spi_ctrl_shadow |= 2u;
    else      spi_ctrl_shadow &= ~2u;
    SPI_CTRL = spi_ctrl_shadow;
}
static unsigned char spi_xfer(unsigned char b)
{
    while (SPI_STAT & 1u) { }
    SPI_DATA = (unsigned int)b;
    while (SPI_STAT & 1u) { }
    return (unsigned char)(SPI_DATA & 0xFFu);
}
// Lisp-facing glue (inside SDLOW so the host build can swap in an
// emulated SD card at the SPI byte level).
static int lisp_peek(unsigned addr) { return (int)*(volatile unsigned *)addr; }
static void lisp_poke(unsigned addr, unsigned v) { *(volatile unsigned *)addr = v; }
static void lisp_spi_cs(int a) { sd_cs(a); }
static void lisp_spi_fast(int f) { spi_set_fast(f); }
static int lisp_spi_byte(int b) { return (int)spi_xfer((unsigned char)b); }
static int lisp_keybits(void) { return 0; }  // no keypad on this board
static int lisp_encpos(void) { return 0; }   // no encoder on this board
static unsigned char sd_send_cmd(unsigned idx, unsigned arg, unsigned crc)
{
    unsigned char r = 0xFF;
    unsigned n = 0;
    spi_xfer(0xFF);
    spi_xfer((unsigned char)(0x40u | idx));
    spi_xfer((unsigned char)(arg >> 24));
    spi_xfer((unsigned char)(arg >> 16));
    spi_xfer((unsigned char)(arg >> 8));
    spi_xfer((unsigned char)arg);
    spi_xfer((unsigned char)crc);
    do {
        r = spi_xfer(0xFF);
        n++;
    } while ((r & 0x80u) && n < 200u);
    return r;
}
static int sd_ccs = 0;
// 0 = ok. Prints progress like the standalone SD test firmware.
static int sd_init(void)
{
    unsigned char r = 0xFF;
    unsigned char r7[4];
    unsigned char ocr[4];
    int v2 = 0;
    int i;
    sd_delay(200000);
    sd_cs(0);
    spi_set_fast(0);
    for (i = 0; i < 10; i++) spi_xfer(0xFF);
    for (i = 0; i < 100 && r != 0x01; i++) {
        sd_cs(1);
        r = sd_send_cmd(0, 0, 0x95);
        sd_cs(0);
        spi_xfer(0xFF);
        sd_delay(10000);
    }
    if (r != 0x01) { puts_("SD: CMD0 fail R1=0x"); puthex8(r); putc_('\n'); return -1; }
    puts_("SD: CMD0 ok\n");
    sd_cs(1);
    r = sd_send_cmd(8, 0x000001AAu, 0x87);
    if (r == 0x01) {
        for (i = 0; i < 4; i++) r7[i] = spi_xfer(0xFF);
        sd_cs(0);
        if (r7[3] != 0xAA || r7[2] != 0x01) { puts_("SD: CMD8 bad R7\n"); return -1; }
        v2 = 1;
        puts_("SD: SDv2\n");
    } else if (r == 0x05) {
        sd_cs(0);
        v2 = 0;
        puts_("SD: SDv1 (no HCS)\n");
    } else {
        sd_cs(0);
        puts_("SD: CMD8 fail R1=0x"); puthex8(r); putc_('\n');
        return -1;
    }
    r = 0xFF;
    for (i = 0; i < 1000; i++) {
        sd_cs(1);
        r = sd_send_cmd(55, 0, 0xFF);
        sd_cs(0);
        if (r != 0x00 && r != 0x01) break;
        sd_cs(1);
        r = sd_send_cmd(41, v2 ? 0x40000000u : 0u, 0xFF);
        sd_cs(0);
        if (r == 0x00) break;
        if (r != 0x01) break;
        sd_delay(50000);
    }
    if (r != 0x00) { puts_("SD: ACMD41 fail R1=0x"); puthex8(r); putc_('\n'); return -1; }
    puts_("SD: ready\n");
    spi_set_fast(1);
    sd_cs(1);
    r = sd_send_cmd(58, 0, 0xFF);
    if (r != 0x00) { sd_cs(0); puts_("SD: CMD58 fail\n"); return -1; }
    for (i = 0; i < 4; i++) ocr[i] = spi_xfer(0xFF);
    sd_cs(0);
    sd_ccs = (ocr[0] & 0x40u) != 0;
    puts_("SD: OCR 0x"); puthex32(((unsigned)ocr[0] << 24) | ((unsigned)ocr[1] << 16) |
                                  ((unsigned)ocr[2] << 8) | (unsigned)ocr[3]);
    puts_(sd_ccs ? " CCS=1\n" : " CCS=0\n");
    return 0;
}
// 0 = ok, buf receives 512 bytes.
static int sd_read_block(unsigned lba, unsigned char *buf)
{
    unsigned char r, tok = 0xFF;
    unsigned n = 0;
    int i;
    sd_cs(1);
    r = sd_send_cmd(17, sd_ccs ? lba : (lba << 9), 0xFF);
    if (r != 0x00) { sd_cs(0); return -1; }
    do {
        tok = spi_xfer(0xFF);
        n++;
    } while (tok == 0xFF && n < 100000u);
    if (tok != 0xFE) { sd_cs(0); return -1; }
    for (i = 0; i < 512; i++) buf[i] = spi_xfer(0xFF);
    spi_xfer(0xFF);
    spi_xfer(0xFF);
    sd_cs(0);
    spi_xfer(0xFF);
    return 0;
}
// 0 = ok. CMD24 single-block write: data token 0xFE, 512 bytes,
// dummy CRC, then the data-response token (low 5 bits must be
// 00101 = accepted) and a busy wait while the card programs the
// block (MISO reads 0x00). Bounded polling throughout.
static int sd_write_block(unsigned lba, const unsigned char *buf)
{
    unsigned char r, resp;
    unsigned n = 0;
    int i;
    sd_cs(1);
    r = sd_send_cmd(24, sd_ccs ? lba : (lba << 9), 0xFF);
    if (r != 0x00) { sd_cs(0); return -1; }
    spi_xfer(0xFF);
    spi_xfer(0xFE);
    for (i = 0; i < 512; i++) spi_xfer(buf[i]);
    spi_xfer(0xFF);
    spi_xfer(0xFF);
    resp = spi_xfer(0xFF);
    if ((resp & 0x1Fu) != 0x05u) { sd_cs(0); spi_xfer(0xFF); return -1; }
    while (spi_xfer(0xFF) == 0x00) {
        if (++n > 1000000u) { sd_cs(0); spi_xfer(0xFF); return -1; }
    }
    sd_cs(0);
    spi_xfer(0xFF);
    return 0;
}
/*SDLOW_END*/

// ---------- FAT32 (read + Stage 3d file creation) ----------
static unsigned char blk[512];
static unsigned fat_part_lba, fat_begin, fat_data_begin;
static unsigned fat_spc, fat_root_cluster;
static unsigned fat_nfats, fat_fatsz, fat_nclusters, fat_clog;
static unsigned auto_cluster, auto_size;
static unsigned heap_cluster, heap_size;
static unsigned config_cluster, config_size, sys_cluster, sys_size;
// Boot configuration, read from CONFIG.LSP at boot (F1).
static int cfg_menu_sec = 5;
static char cfg_default83[11];
static int cfg_has_default;
// Boot launcher candidates: root files ending in .BIN (a saved world)
// or .LSP (an app), in root directory order. Chosen at boot by number.
#define BOOT_MAX 8
static char boot_name[BOOT_MAX][11];
static unsigned boot_clu[BOOT_MAX];
static unsigned boot_size[BOOT_MAX];
static int boot_n;
static int sd_mounted = 0;

static unsigned rd16(const unsigned char *p)
{
    return (unsigned)p[0] | ((unsigned)p[1] << 8);
}
static unsigned rd32(const unsigned char *p)
{
    return (unsigned)p[0] | ((unsigned)p[1] << 8) |
           ((unsigned)p[2] << 16) | ((unsigned)p[3] << 24);
}
static unsigned cluster_lba(unsigned c)
{
    return fat_data_begin + (c - 2) * fat_spc;
}
// Next cluster in the chain (0x0FFFFFFF-masked). Byte-wise FAT reads,
// so an entry straddling a sector boundary still works; no division.
static unsigned fat_next(unsigned c)
{
    unsigned base = c << 2;
    unsigned v = 0;
    int i;
    for (i = 0; i < 4; i++) {
        unsigned p = base + (unsigned)i;
        if (sd_read_block(fat_begin + (p >> 9), blk) != 0) return 0x0FFFFFFFu;
        v |= (unsigned)blk[p & 511u] << (i * 8);
    }
    return v & 0x0FFFFFFFu;
}
static int fat_mount(void)
{
    unsigned ptype, plba, bps, reserved, nfats, fatsz;
    int i, exfat = 1;
    static const char exfat_name[] = "EXFAT   ";
    if (sd_init() != 0) return -1;
    if (sd_read_block(0, blk) != 0) { puts_("FAT: block0 read fail\n"); return -1; }
    if (blk[510] != 0x55 || blk[511] != 0xAA) { puts_("FAT: bad boot signature\n"); return -1; }
    fat_part_lba = 0;
    if ((blk[0] == 0xEB || blk[0] == 0xE9) && rd16(blk + 11) == 512 && blk[13] != 0) {
        puts_("FAT: superfloppy (BPB in block 0)\n");
    } else {
        ptype = blk[0x1C2];
        plba = rd32(blk + 0x1C6);
        puts_("FAT: MBR partition type 0x"); puthex8(ptype);
        puts_(" start LBA "); putnum((int)plba); putc_('\n');
        if (ptype == 0 || plba == 0) { puts_("FAT: no partition\n"); return -1; }
        fat_part_lba = plba;
        if (sd_read_block(plba, blk) != 0) { puts_("FAT: BPB read fail\n"); return -1; }
    }
    for (i = 0; i < 8; i++) if (blk[3 + i] != (unsigned char)exfat_name[i]) exfat = 0;
    if (exfat) { puts_("FAT: exFAT detected -- not supported, skipping SD\n"); return -1; }
    bps = rd16(blk + 11);
    if (bps != 512) { puts_("FAT: sector size not 512\n"); return -1; }
    fat_spc = blk[13];
    reserved = rd16(blk + 14);
    nfats = blk[16];
    fatsz = rd32(blk + 36);
    fat_root_cluster = rd32(blk + 44);
    if (fat_spc == 0 || fatsz == 0 || nfats == 0) {
        puts_("FAT: not a FAT32 BPB (FAT12/16?)\n");
        return -1;
    }
    fat_begin = fat_part_lba + reserved;
    fat_data_begin = fat_begin + nfats * fatsz;
    fat_nfats = nfats;
    fat_fatsz = fatsz;
    {
        unsigned totsec = rd32(blk + 32);
        unsigned lg = 0;
        if (totsec == 0) totsec = rd16(blk + 19);
        while ((1u << lg) < fat_spc) lg++;
        fat_clog = 9 + lg; // log2 of bytes per cluster
        fat_nclusters = ((totsec - (reserved + nfats * fatsz)) >> lg) + 2;
    }
    puts_("FAT32: spc="); putnum((int)fat_spc);
    puts_(" fat_begin="); putnum((int)fat_begin);
    puts_(" data_begin="); putnum((int)fat_data_begin);
    puts_(" root_cluster="); putnum((int)fat_root_cluster);
    putc_('\n');
    return 0;
}
static void print_dirent(const unsigned char *e)
{
    int i, end;
    end = 8;
    while (end > 0 && e[end - 1] == ' ') end--;
    for (i = 0; i < end; i++) putc_((char)e[i]);
    if (e[8] != ' ') {
        putc_('.');
        end = 3;
        while (end > 0 && e[8 + end - 1] == ' ') end--;
        for (i = 0; i < end; i++) putc_((char)e[8 + i]);
    }
    if (e[11] & 0x10) puts_(" <DIR>");
    puts_("  ");
    putnum((int)rd32(e + 28));
    puts_(" bytes\n");
}

// Print a stored 8.3 name ("W1      BIN") as "W1.BIN".
static void print_83name(const char *n)
{
    int i, end;
    end = 8;
    while (end > 0 && n[end - 1] == ' ') end--;
    for (i = 0; i < end; i++) putc_(n[i]);
    if (n[8] != ' ') {
        putc_('.');
        end = 3;
        while (end > 0 && n[8 + end - 1] == ' ') end--;
        for (i = 0; i < end; i++) putc_(n[8 + i]);
    }
}
// Lists the root directory; returns AUTOEXEC.LSP's first cluster
// (0 = not found) and sets auto_size.
static unsigned fat_scan_root(void)
{
    unsigned c = fat_root_cluster;
    unsigned found = 0;
    int guard = 0;
    auto_cluster = 0;
    auto_size = 0;
    heap_cluster = 0;
    heap_size = 0;
    config_cluster = 0;
    config_size = 0;
    sys_cluster = 0;
    sys_size = 0;
    boot_n = 0;
    puts_("--- root directory ---\n");
    while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 10000) {
        unsigned s;
        for (s = 0; s < fat_spc; s++) {
            int off, stop = 0;
            if (sd_read_block(cluster_lba(c) + s, blk) != 0) return found;
            for (off = 0; off < 512; off += 32) {
                const unsigned char *e = blk + off;
                int i, match;
                if (e[0] == 0x00) { stop = 1; break; }
                if (e[0] == 0xE5) continue;
                if (e[11] == 0x0F) continue; // LFN entry
                if (e[11] & 0x08) continue;  // volume label
                print_dirent(e);
                if (!(e[11] & 0x10) && rd32(e + 28) > 0 && boot_n < BOOT_MAX) {
                    int is_bin = e[8] == 'B' && e[9] == 'I' && e[10] == 'N';
                    int is_lsp = e[8] == 'L' && e[9] == 'S' && e[10] == 'P';
                    if (is_bin || is_lsp) {
                        int j;
                        for (j = 0; j < 11; j++) boot_name[boot_n][j] = (char)e[j];
                        boot_clu[boot_n] = (rd16(e + 20) << 16) | rd16(e + 26);
                        boot_size[boot_n] = rd32(e + 28);
                        boot_n++;
                    }
                }
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)"AUTOEXECLSP"[i]) match = 0;
                if (match && !(e[11] & 0x10)) {
                    found = (rd16(e + 20) << 16) | rd16(e + 26);
                    auto_size = rd32(e + 28);
                }
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)"HEAPIMG BIN"[i]) match = 0;
                if (match && !(e[11] & 0x10)) {
                    heap_cluster = (rd16(e + 20) << 16) | rd16(e + 26);
                    heap_size = rd32(e + 28);
                }
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)"CONFIG  LSP"[i]) match = 0;
                if (match && !(e[11] & 0x10)) {
                    config_cluster = (rd16(e + 20) << 16) | rd16(e + 26);
                    config_size = rd32(e + 28);
                }
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)"SYS     LSP"[i]) match = 0;
                if (match && !(e[11] & 0x10)) {
                    sys_cluster = (rd16(e + 20) << 16) | rd16(e + 26);
                    sys_size = rd32(e + 28);
                }
            }
            if (stop) return found;
        }
        c = fat_next(c);
    }
    return found;
}
// Find a file in the root directory by its 11-char 8.3 name.
// Returns the first cluster (0 = not found) and sets *size_out.
static unsigned fat_find(const char *name83, unsigned *size_out)
{
    unsigned c = fat_root_cluster;
    int guard = 0;
    while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 10000) {
        unsigned s;
        for (s = 0; s < fat_spc; s++) {
            int off;
            if (sd_read_block(cluster_lba(c) + s, blk) != 0) return 0;
            for (off = 0; off < 512; off += 32) {
                const unsigned char *e = blk + off;
                int i, match;
                if (e[0] == 0x00) return 0;
                if (e[0] == 0xE5) continue;
                if (e[11] == 0x0F) continue;
                if (e[11] & 0x18) continue; // label or directory
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)name83[i]) match = 0;
                if (match) {
                    *size_out = rd32(e + 28);
                    return (rd16(e + 20) << 16) | rd16(e + 26);
                }
            }
        }
        c = fat_next(c);
    }
    return 0;
}

// ---------- Stage 3d: FAT write support (create / replace files) ----------
// Until now (save) could only overwrite a pre-allocated HEAPIMG.BIN.
// These helpers allocate fresh cluster chains, free old ones, and
// write directory entries, so the firmware can create files itself.
// All of them use blk[] as scratch, one block at a time.
static void wr32(unsigned char *p, unsigned v); // defined with the heap image code

// Write one FAT entry in every FAT copy (top nibble preserved).
static int fat_set(unsigned c, unsigned v)
{
    unsigned sec = (c * 4u) >> 9;
    unsigned sofs = (c * 4u) & 511u;
    unsigned f;
    for (f = 0; f < fat_nfats; f++) {
        unsigned lba = fat_begin + f * fat_fatsz + sec;
        unsigned cur;
        if (sd_read_block(lba, blk) != 0) return -1;
        cur = rd32(blk + sofs);
        wr32(blk + sofs, (cur & 0xF0000000u) | (v & 0x0FFFFFFFu));
        if (sd_write_block(lba, blk) != 0) return -1;
    }
    return 0;
}

static void fat_free_chain(unsigned first)
{
    unsigned c = first;
    int guard = 0;
    while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 100000) {
        unsigned nx = fat_next(c);
        fat_set(c, 0);
        c = nx;
    }
}

// Allocate a chain of n clusters (linked, EOC-terminated).
// Returns the first cluster, or 0 (nothing allocated) on failure.
static unsigned fat_alloc_chain(unsigned n)
{
    unsigned first = 0, prev = 0, c = 2, got = 0;
    while (got < n && c < fat_nclusters) {
        if (fat_next(c) == 0) {
            if (fat_set(c, 0x0FFFFFFFu) != 0) goto fail;
            if (prev) { if (fat_set(prev, c) != 0) goto fail; }
            else first = c;
            prev = c;
            got++;
        }
        c++;
    }
    if (got < n) goto fail;
    return first;
fail:
    fat_free_chain(first);
    return 0;
}

// One pass over the root directory: locate the entry for name83
// (slot LBA/offset, cluster, size) and the first free slot.
struct DirHit {
    int found; unsigned cluster; unsigned size; unsigned lba; int off;
    int has_free; unsigned free_lba; int free_off;
};
static void fat_scan_create(const char *name83, struct DirHit *h)
{
    unsigned c = fat_root_cluster;
    int guard = 0;
    h->found = 0; h->has_free = 0;
    h->cluster = 0; h->size = 0; h->lba = 0; h->off = 0;
    h->free_lba = 0; h->free_off = 0;
    while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 10000) {
        unsigned s;
        for (s = 0; s < fat_spc; s++) {
            int off;
            if (sd_read_block(cluster_lba(c) + s, blk) != 0) return;
            for (off = 0; off < 512; off += 32) {
                const unsigned char *e = blk + off;
                int i, match;
                if (e[0] == 0x00 || e[0] == 0xE5) {
                    if (!h->has_free) {
                        h->has_free = 1;
                        h->free_lba = cluster_lba(c) + s;
                        h->free_off = off;
                    }
                    if (e[0] == 0x00) return; // end of directory
                    continue;
                }
                if (e[11] == 0x0F) continue;
                if (e[11] & 0x18) continue;
                match = 1;
                for (i = 0; i < 11; i++)
                    if (e[i] != (unsigned char)name83[i]) match = 0;
                if (match) {
                    h->found = 1;
                    h->cluster = (rd16(e + 20) << 16) | rd16(e + 26);
                    h->size = rd32(e + 28);
                    h->lba = cluster_lba(c) + s;
                    h->off = off;
                    return;
                }
            }
        }
        c = fat_next(c);
    }
}

// Create a root file with the given 8.3 name and size, replacing any
// existing file of the same name. Returns the first cluster or 0.
static unsigned fat_create(const char *name83, unsigned size)
{
    struct DirHit h;
    unsigned ncl, first, lba;
    int off, i;
    fat_scan_create(name83, &h);
    ncl = (size + ((1u << fat_clog) - 1u)) >> fat_clog;
    if (ncl == 0) ncl = 1;
    first = fat_alloc_chain(ncl);
    if (!first) { puts_("fat: no free clusters\n"); return 0; }
    if (h.found) { fat_free_chain(h.cluster); lba = h.lba; off = h.off; }
    else if (h.has_free) { lba = h.free_lba; off = h.free_off; }
    else { fat_free_chain(first); puts_("fat: root directory full\n"); return 0; }
    if (sd_read_block(lba, blk) != 0) { fat_free_chain(first); return 0; }
    for (i = 0; i < 32; i++) blk[off + i] = 0;
    for (i = 0; i < 11; i++) blk[off + i] = (unsigned char)name83[i];
    blk[off + 11] = 0x20; // archive
    blk[off + 20] = (unsigned char)(first >> 16);
    blk[off + 21] = (unsigned char)(first >> 24);
    blk[off + 26] = (unsigned char)first;
    blk[off + 27] = (unsigned char)(first >> 8);
    wr32(blk + off + 28, size);
    if (sd_write_block(lba, blk) != 0) { fat_free_chain(first); return 0; }
    return first;
}

// Delete a root file: mark its directory entry 0xE5 and free the
// cluster chain. Returns 0 on success, -1 when not found.
static int fat_delete(const char *name83)
{
    struct DirHit h;
    fat_scan_create(name83, &h);
    if (!h.found) return -1;
    if (sd_read_block(h.lba, blk) != 0) return -1;
    blk[h.off] = 0xE5;
    if (sd_write_block(h.lba, blk) != 0) return -1;
    if (h.cluster) fat_free_chain(h.cluster);
    return 0;
}

// Sequential block walker over a file's cluster chain (Stage 3c).
// img_walk_next() returns the LBA of the current block and advances.
// Note it may call fat_next(), which reuses blk[] as scratch -- so
// callers must fetch the LBA before filling/reading blk[].
struct ImgWalk { unsigned cluster; unsigned sec; };
static void img_walk_init(struct ImgWalk *w, unsigned first)
{
    w->cluster = first;
    w->sec = 0;
}
static unsigned img_walk_next(struct ImgWalk *w)
{
    unsigned lba = cluster_lba(w->cluster) + w->sec;
    w->sec++;
    if (w->sec >= fat_spc) {
        w->sec = 0;
        w->cluster = fat_next(w->cluster);
    }
    return lba;
}

// ---------- values ----------
// odd            -> fixnum (v >> 1)
// 0              -> nil
// (v & 7) == 0   -> cons cell pointer
// (v & 7) == 2   -> symbol (symtab entry pointer | 2)
// (v & 7) == 6   -> primitive (index << 3 | 6)
typedef int val;
#define NIL 0
static int is_cons(val v) { return v != 0 && (v & 7) == 0; }
static int is_sym(val v)  { return (v & 7) == 2; }
static int is_prim(val v) { return (v & 7) == 6; }
static int is_int(val v)  { return v & 1; }
static val mk_int(int n)  { return (n << 1) | 1; }
static int int_val(val v) { return v >> 1; }

struct Cell { val car, cdr; };
// NCELLS was 950 until Stage 3d; trimmed to fit the FAT write code
// in the 32K RAM budget (named worlds on SD make up the difference).
#define NCELLS 2560
static struct Cell cells[NCELLS] __attribute__((aligned(8), section(".heap.cells"))); // tagged pointers require 8-alignment; PROG44: pinned by link.ld
static val car(val v) { return ((struct Cell *)v)->car; }
static val cdr(val v) { return ((struct Cell *)v)->cdr; }

// ---------- errors ----------
static int lisp_err = 0;
static void error_(const char *msg)
{
    if (!lisp_err) { puts_("ERR: "); puts_(msg); putc_('\n'); }
    lisp_err = 1;
}

// ---------- GC: mark-sweep. Roots: genv + an explicit root stack.
// eval/apply/parse push every value that is alive only in a C local,
// so cons() may run gc() when the heap runs dry, even mid-eval. ----
#define NWORDS ((NCELLS + 31) / 32)
#define NROOTS 1024 // 512 until Stage 3d; measured ~3.7 roots per eval level
static val roots[NROOTS] __attribute__((section(".heap.roots")));
static int nroots = 0;
// Overflow must be loud, never silent: a dropped root lets the GC
// sweep a live value, and eval() also writes roots[base] directly.
// (Found by the SYS.LSP tests: non-tail recursion past depth ~64
// silently corrupted the heap at NROOTS 256.)
static void push_root(val v)
{
    if (nroots < NROOTS) roots[nroots++] = v;
    else error_("root stack full");
}
static unsigned markbits[NWORDS] __attribute__((section(".heap.markbits")));
static unsigned usedbits[NWORDS] __attribute__((section(".heap.usedbits")));
static val freelist = NIL;
static val genv = NIL; // global environment (root)

static void mark(val v)
{
    while (is_cons(v)) {
        // PROG44: never follow a pointer outside the cell array.
        // A corrupt world must not send marking into arbitrary
        // memory (that was the W1.BIN hang); out-of-range simply
        // stops the walk, and heap_validate() rejects such worlds
        // before gc() runs on them.
        unsigned off = (unsigned)v - (unsigned)cells;
        int i;
        if (off >= (unsigned)sizeof(cells)) return;
        i = (int)(off >> 3);
        if (markbits[i >> 5] & (1u << (i & 31))) return;
        markbits[i >> 5] |= (1u << (i & 31));
        mark(car(v));
        v = cdr(v);
    }
}
static void gc(void)
{
    int i;
    for (i = 0; i < NWORDS; i++) markbits[i] = 0;
    mark(genv);
    for (i = 0; i < nroots; i++) mark(roots[i]);
    freelist = NIL;
    for (i = NCELLS - 1; i >= 0; i--) {
        int used = (int)((usedbits[i >> 5] >> (i & 31)) & 1u);
        int marked = (int)((markbits[i >> 5] >> (i & 31)) & 1u);
        if (!used || !marked) {
            usedbits[i >> 5] &= ~(1u << (i & 31));
            cells[i].cdr = freelist;
            freelist = (val)&cells[i];
        }
    }
}
static val cons(val a, val d)
{
    val v;
    int i;
    if (freelist == NIL) gc();
    if (freelist == NIL) { error_("heap full"); return NIL; }
    v = freelist;
    freelist = cdr(freelist);
    i = (int)(((unsigned)v - (unsigned)cells) >> 3);
    usedbits[i >> 5] |= (1u << (i & 31));
    ((struct Cell *)v)->car = a;
    ((struct Cell *)v)->cdr = d;
    return v;
}
static void gc_init(void)
{
    int i;
    for (i = 0; i < NWORDS; i++) { markbits[i] = 0; usedbits[i] = 0; }
    freelist = NIL;
    for (i = NCELLS - 1; i >= 0; i--) {
        cells[i].cdr = freelist;
        freelist = (val)&cells[i];
    }
}

// ---------- symbols ----------
struct Sym { char name[16]; };
#define NSYMS 192
static struct Sym symtab[NSYMS] __attribute__((aligned(8), section(".heap.symtab")));
static int nsyms = 0;
static val sym_t, sym_quote, sym_if, sym_lambda, sym_define, sym_let,
           sym_begin, sym_closure, sym_set, sym_load, sym_save, sym_restore;

static int streq(const char *a, const char *b)
{
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}
static val intern(const char *name)
{
    int i, j;
    for (i = 0; i < nsyms; i++)
        if (streq(symtab[i].name, name)) return (val)&symtab[i] | 2;
    if (nsyms >= NSYMS) { error_("too many symbols"); return NIL; }
    for (j = 0; j < 15 && name[j]; j++) symtab[nsyms].name[j] = name[j];
    symtab[nsyms].name[j] = 0;
    return (val)&symtab[nsyms++] | 2;
}
static const char *sym_name(val v) { return ((struct Sym *)(v & ~7))->name; }

// ---------- byte arrays ----------
// (v & 7) == 4 -> byte array: pointer to a header { int len; } followed
// by len bytes, bump-allocated from a static arena. The arena is never
// reclaimed (v1) and is NOT part of the heap image, so byte arrays do
// not survive (save)/restore. 512 bytes hold one SD block -- the shape
// future SPI-driver work in Lisp needs.
static int is_bytes(val v) { return v != 0 && (v & 7) == 4; }
#define BYTES_ARENA_SIZE 2032 // bump arena: SD block (512) + screen grid (600) + LCD font (760) coexist
static unsigned char bytes_arena[BYTES_ARENA_SIZE] __attribute__((aligned(8), section(".heap.bytes")));
static int bytes_used = 0;
static int bytes_len(val v) { return *(int *)(v & ~7); }
static unsigned char *bytes_data(val v) { return (unsigned char *)(v & ~7) + 4; }

// ---------- LCD flush (F3 speed: the scr-flush pixel loop in C) ----------
// LCD.LSP's Lisp renderer emits this exact byte stream through
// peek/poke at ~2.5 ms per byte (full grid: 6m23s). Here the same
// stream is produced by walking the grid and font bytes objects
// directly; the soc.v SPI engine moves a byte in 32 clocks, so
// the C loop is bounded by the engine (~0.1 s per full frame).
// Mirrors (lwin)/(lr2): CASET 0..319, RASET 0..239, RAMWR, then
// 15x40 glyphs, each glyph row doubled (8 -> 16 pixel rows),
// pixels LSB-first, bit == attr -> bg else fg.
#define LCD_DAT 0x04000000u
#define LCD_STA 0x04000004u
#define LCD_CTL 0x04000008u
static void lcd_poke_byte(int b)
{
    while (lisp_peek((unsigned)LCD_STA) & 1) { }
    lisp_poke((unsigned)LCD_DAT, (unsigned)(b & 0xFF));
}
static void lcd_cmd_group(int cmd, const unsigned char *data, int n)
{
    int i;
    lisp_poke((unsigned)LCD_CTL, 1u);   // CS on, DC=command
    lcd_poke_byte(cmd);
    lisp_poke((unsigned)LCD_CTL, 3u);   // CS on, DC=data
    for (i = 0; i < n; i++) lcd_poke_byte(data[i]);
    lisp_poke((unsigned)LCD_CTL, 0u);   // CS off
}
static void lcd_flush(val gb_v, val ft_v, int fg, int bg)
{
    static const unsigned char caset[4] = {0, 0, 1, 63};
    static const unsigned char raset[4] = {0, 0, 0, 239};
    const unsigned char *gb = bytes_data(gb_v);
    const unsigned char *ft = bytes_data(ft_v);
    int ty, py, x, n;
    lcd_cmd_group(42, caset, 4);
    lcd_cmd_group(43, raset, 4);
    lisp_poke((unsigned)LCD_CTL, 1u);
    lcd_poke_byte(44);                  // RAMWR
    lisp_poke((unsigned)LCD_CTL, 3u);
    for (ty = 0; ty < 15; ty++) {
        for (py = 0; py < 16; py++) {
            int fr = py >> 1;
            for (x = 0; x < 40; x++) {
                int v = gb[ty * 40 + x];
                int code = v & 127;
                int attr = (v >> 7) & 1;
                int bits = ft[(code - 32) * 8 + fr];
                for (n = 0; n < 8; n++) {
                    int col = (((bits >> n) & 1) == attr) ? bg : fg;
                    lcd_poke_byte(col >> 8);
                    lcd_poke_byte(col);
                }
            }
        }
    }
    lisp_poke((unsigned)LCD_CTL, 0u);
}

static val make_bytes_obj(int n, int fill)
{
    int need, i;
    unsigned char *p;
    if (n < 0) { error_("make-bytes: negative size"); return NIL; }
    need = (4 + n + 7) & ~7; // 8-aligned: the tag lives in the low 3 bits
    if (bytes_used + need > BYTES_ARENA_SIZE) {
        error_("make-bytes: arena full");
        return NIL;
    }
    p = bytes_arena + bytes_used;
    bytes_used += need;
    *(int *)p = n;
    for (i = 0; i < n; i++) p[4 + i] = (unsigned char)fill;
    return (val)p | 4;
}

// ---------- printer ----------
static void print_val(val v)
{
    if (lisp_err) return;
    if (v == NIL) { puts_("()"); return; }
    if (is_int(v)) { putnum(int_val(v)); return; }
    if (is_sym(v)) { puts_(sym_name(v)); return; }
    if (is_prim(v)) { puts_("#<prim>"); return; }
    if (is_bytes(v)) {
        puts_("#<bytes ");
        putnum(bytes_len(v));
        putc_('>');
        return;
    }
    if (is_cons(v)) {
        if (car(v) == sym_closure) { puts_("#<closure>"); return; }
        putc_('(');
        for (;;) {
            print_val(car(v));
            v = cdr(v);
            if (v == NIL) break;
            if (!is_cons(v)) { puts_(" . "); print_val(v); break; }
            putc_(' ');
        }
        putc_(')');
        return;
    }
    puts_("#<?>");
}

// ---------- streaming file reader (PROG42) ----------
// The parser reads through rp as always, but rp can now be backed
// by an SD file stream: a sliding window over the file's cluster
// chain, topped up by rs_refill() whenever the parser gets near
// the end of the valid bytes.  This removes the old whole-file
// buffer cap (1,279 bytes) from (load) and the boot scripts; the
// only remaining limit is that RD_WIN-1 bytes around the parse
// point stay resident, which any single token stream satisfies
// in practice because refill runs per character in the loops.
// Two streams exist so AUTOEXEC (boot stream) can call (load)
// (load stream) without clobbering its own remaining text; the
// parser state (rp, rs_cur) is saved/restored around a switch.
#define RD_WIN 1280
#define RD_MARGIN 32
struct rstream {
    unsigned char win[RD_WIN];
    unsigned char sblk[512];
    unsigned cluster; // cluster of the next sector to read
    unsigned sector;  // next sector index within the cluster
    unsigned left;    // file bytes not yet read into sblk
    unsigned spos;    // consumed bytes in sblk
    unsigned slen;    // valid bytes in sblk
    const char *end;  // end of valid data in win
    int eof;
    int err;
};
static struct rstream rs_boot, rs_load;
static struct rstream *rs_cur = 0;
static const char *rp;
static void rs_refill(void)
{
    struct rstream *s = rs_cur;
    unsigned keep, i, space;
    if (!s || s->eof) return;
    keep = (unsigned)(s->end - rp);
    for (i = 0; i < keep; i++) s->win[i] = (unsigned char)rp[i];
    space = RD_WIN - 1 - keep;
    while (space > 0) {
        if (s->spos >= s->slen) {
            if (s->left == 0) break;
            if (s->sector >= fat_spc) {
                s->cluster = fat_next(s->cluster);
                s->sector = 0;
                if (s->cluster < 2 || s->cluster >= 0x0FFFFFF8u) {
                    s->left = 0;
                    break;
                }
            }
            if (sd_read_block(cluster_lba(s->cluster) + s->sector,
                              s->sblk) != 0) {
                s->err = 1;
                s->left = 0;
                break;
            }
            s->sector++;
            s->slen = s->left < 512 ? s->left : 512;
            s->spos = 0;
        }
        {
            unsigned n = s->slen - s->spos;
            if (n > space) n = space;
            for (i = 0; i < n; i++) s->win[keep + i] = s->sblk[s->spos + i];
            s->spos += n;
            s->left -= n;
            keep += n;
            space -= n;
        }
    }
    s->win[keep] = 0;
    s->end = (const char *)s->win + keep;
    rp = (const char *)s->win;
    if (s->left == 0 && s->spos >= s->slen) s->eof = 1;
}
// Parser hook: after this call, either at least RD_MARGIN bytes
// are valid from rp, or the stream is at EOF (sentinel NUL).
static void rs_fill_check(void)
{
    if (rs_cur && !rs_cur->eof && rp + RD_MARGIN >= rs_cur->end)
        rs_refill();
}
static void rs_open(struct rstream *s, unsigned cluster, unsigned size)
{
    s->cluster = cluster;
    s->sector = 0;
    s->left = size;
    s->spos = 0;
    s->slen = 0;
    s->eof = 0;
    s->err = 0;
    s->win[0] = 0;
    s->end = (const char *)s->win;
}

// ---------- reader ----------
static void skip_ws(void)
{
    for (;;) {
        char c;
        rs_fill_check();
        c = *rp;
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') { rp++; continue; }
        if (c == ';') {
            while (*rp && *rp != '\n') { rp++; rs_fill_check(); }
            continue;
        }
        return;
    }
}
static int is_delim(char c)
{
    return c == 0 || c == ' ' || c == '\t' || c == '\r' || c == '\n' ||
           c == '(' || c == ')' || c == '\'' || c == ';';
}
static val parse_val(void);
static val parse_list(void)
{
    val head, tail;
    skip_ws();
    if (*rp == ')') { rp++; return NIL; }
    if (*rp == '.' && is_delim(rp[1])) {
        rp++;
        tail = parse_val();
        skip_ws();
        if (*rp == ')') rp++;
        return tail;
    }
    head = parse_val();
    if (lisp_err) return NIL;
    push_root(head);
    tail = parse_list();
    if (lisp_err) { nroots--; return NIL; }
    push_root(tail);
    head = cons(head, tail);
    nroots -= 2;
    return head;
}
static val parse_val(void)
{
    char c;
    skip_ws();
    c = *rp;
    if (c == 0) { error_("unexpected end of input"); return NIL; }
    if (c == '(') { rp++; return parse_list(); }
    if (c == '\'') {
        val x;
        int slot;
        rp++;
        x = parse_val();
        if (lisp_err) return NIL;
        slot = nroots;
        push_root(x);
        x = cons(x, NIL);
        roots[slot] = x;
        if (!lisp_err) x = cons(sym_quote, x);
        nroots = slot;
        return x;
    }
    if ((c >= '0' && c <= '9') || (c == '-' && rp[1] >= '0' && rp[1] <= '9')) {
        int neg = 0, n = 0;
        if (c == '-') { neg = 1; rp++; }
        while (*rp >= '0' && *rp <= '9') {
            n = n * 10 + (*rp - '0');
            rp++;
            rs_fill_check();
        }
        return mk_int(neg ? -n : n);
    }
    {
        char tok[16];
        int i = 0;
        while (!is_delim(*rp)) {
            if (i < 15) tok[i++] = *rp;
            rp++;
            rs_fill_check();
        }
        tok[i] = 0;
        if (i == 0) { error_("bad token"); return NIL; }
        return intern(tok);
    }
}

// ---------- evaluator ----------
static val eval(val e, val env);
static val eval_seq(val body, val env)
{
    val r = NIL;
    while (is_cons(body) && !lisp_err) {
        r = eval(car(body), env);
        body = cdr(body);
    }
    return r;
}
static val lookup(val sym, val env)
{
    while (is_cons(env)) {
        val bind = car(env);
        if (is_cons(bind) && car(bind) == sym) return cdr(bind);
        env = cdr(env);
    }
    error_("unbound variable");
    return NIL;
}
static void set_var(val sym, val v, val env)
{
    while (is_cons(env)) {
        val bind = car(env);
        if (is_cons(bind) && car(bind) == sym) {
            ((struct Cell *)bind)->cdr = v;
            return;
        }
        env = cdr(env);
    }
    error_("set! on unbound variable");
}
static val eval_list(val exprs, val env)
{
    val head = NIL, *tailp = &head;
    int hslot = nroots;
    push_root(NIL);
    while (is_cons(exprs) && !lisp_err) {
        val a = eval(car(exprs), env);
        val node;
        if (lisp_err) break;
        push_root(a);
        node = cons(a, NIL);
        nroots--;
        if (lisp_err) break;
        *tailp = node;
        roots[hslot] = head;
        tailp = &((struct Cell *)node)->cdr;
        exprs = cdr(exprs);
    }
    nroots = hslot;
    return head;
}

#define PRIM_ADD 0
#define PRIM_SUB 1
#define PRIM_MUL 2
#define PRIM_EQ  3
#define PRIM_LT  4
#define PRIM_GT  5
#define PRIM_CONS 6
#define PRIM_CAR 7
#define PRIM_CDR 8
#define PRIM_NULLP 9
#define PRIM_PAIRP 10
#define PRIM_EQP 11
#define PRIM_NOT 12
#define PRIM_LIST 13
#define PRIM_PRINT 14
#define PRIM_SAVE 15
#define PRIM_LOAD 16
#define PRIM_MAKE_BYTES 17
#define PRIM_BYTES_REF 18
#define PRIM_BYTES_SET 19
#define PRIM_BYTES_LEN 20
#define PRIM_BYTES_P 21
#define PRIM_PEEK 22
#define PRIM_POKE 23
#define PRIM_SPI_CS 24
#define PRIM_SPI_FAST 25
#define PRIM_SPI_BYTE 26
#define PRIM_ASH 27
#define PRIM_LOGAND 28
#define PRIM_LOGIOR 29
#define PRIM_KEYS 30
#define PRIM_ENC 31
#define PRIM_RESTORE 32
#define PRIM_DIR 33
#define PRIM_DELETE_FILE 34
#define PRIM_DUMP 35
#define PRIM_NAME83 36
#define PRIM_LCD_FLUSH 37
static val prim_load(const char *name);
static val prim_dir(void);
static int file_delete(const char *name);

static int heap_save(void); // defined below, with the SD boot stage
static int heap_restore(void); // likewise
static int heap_dump_uart(void); // likewise
static int world_name83(const char *name, char *n83); // defined below

// (delete-file NAME): remove a root file and free its clusters.
// Cached boot files (HEAPIMG/AUTOEXEC) are forgotten when deleted.
static int file_delete(const char *name)
{
    char n83[12];
    int i, same;
    if (!sd_mounted) { puts_("delete-file: SD unavailable\n"); return -1; }
    if (world_name83(name, n83) != 0) { puts_("delete-file: bad name\n"); return -1; }
    if (fat_delete(n83) != 0) { puts_("delete-file: not found\n"); return -1; }
    same = 1;
    for (i = 0; i < 11; i++) if (n83[i] != "HEAPIMG BIN"[i]) same = 0;
    if (same) heap_cluster = 0;
    same = 1;
    for (i = 0; i < 11; i++) if (n83[i] != "AUTOEXECLSP"[i]) same = 0;
    if (same) auto_cluster = 0;
    return 0;
}


#define DIR_MAX 16
static char dir_names[DIR_MAX][11];

// (dir): a list of the root directory's file names as symbols, in
// directory order. Names are collected first (blk[] is scratch), then
// the list is built with the head rooted across cons calls.
static val prim_dir(void)
{
    unsigned c;
    int guard = 0, n = 0, i;
    val head = NIL;
    int hslot;
    if (!sd_mounted) return NIL;
    c = fat_root_cluster;
    while (c >= 2 && c < 0x0FFFFFF8u && guard++ < 10000) {
        unsigned s;
        int stop = 0;
        for (s = 0; s < fat_spc; s++) {
            int off;
            if (n >= DIR_MAX) break;
            if (sd_read_block(cluster_lba(c) + s, blk) != 0) return NIL;
            for (off = 0; off < 512; off += 32) {
                const unsigned char *e = blk + off;
                int j;
                if (e[0] == 0x00) { stop = 1; break; }
                if (e[0] == 0xE5) continue;
                if (e[11] == 0x0F) continue;
                if (e[11] & 0x18) continue;
                if (n < DIR_MAX) {
                    for (j = 0; j < 11; j++) dir_names[n][j] = (char)e[j];
                    n++;
                }
            }
            if (stop) break;
        }
        if (stop || n >= DIR_MAX) break;
        c = fat_next(c);
    }
    hslot = nroots;
    push_root(NIL);
    for (i = n - 1; i >= 0; i--) {
        char dotted[16];
        int end = 8, eend = 3, k = 0, j;
        while (end > 0 && dir_names[i][end - 1] == ' ') end--;
        for (j = 0; j < end; j++) dotted[k++] = dir_names[i][j];
        if (dir_names[i][8] != ' ') {
            dotted[k++] = '.';
            while (eend > 0 && dir_names[i][8 + eend - 1] == ' ') eend--;
            for (j = 0; j < eend; j++) dotted[k++] = dir_names[i][8 + j];
        }
        dotted[k] = 0;
        head = cons(intern(dotted), head);
        roots[hslot] = head;
        if (lisp_err) break;
    }
    nroots = hslot;
    return head;
}

static int world_save(const char *name);   // (save NAME.BIN), Stage 3d
static int world_restore(const char *name); // (restore NAME.BIN), Stage 3d

static val apply_prim(int idx, val args)
{
    val a, b;
    switch (idx) {
    case PRIM_ADD: {
        int s = 0;
        while (is_cons(args)) { s += int_val(car(args)); args = cdr(args); }
        return mk_int(s);
    }
    case PRIM_SUB: {
        int r;
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        r = int_val(car(args));
        args = cdr(args);
        if (!is_cons(args)) return mk_int(-r);
        while (is_cons(args)) { r -= int_val(car(args)); args = cdr(args); }
        return mk_int(r);
    }
    case PRIM_MUL: {
        int s = 1;
        while (is_cons(args)) { s *= int_val(car(args)); args = cdr(args); }
        return mk_int(s);
    }
    case PRIM_EQ:
    case PRIM_LT:
    case PRIM_GT: {
        int x, y;
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        x = int_val(car(args));
        y = int_val(car(cdr(args)));
        if (idx == PRIM_EQ) return x == y ? sym_t : NIL;
        if (idx == PRIM_LT) return x < y ? sym_t : NIL;
        return x > y ? sym_t : NIL;
    }
    case PRIM_CONS:
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        return cons(car(args), car(cdr(args)));
    case PRIM_CAR:
        a = is_cons(args) ? car(args) : NIL;
        if (a == NIL) return NIL;
        if (!is_cons(a)) { error_("car of non-pair"); return NIL; }
        return car(a);
    case PRIM_CDR:
        a = is_cons(args) ? car(args) : NIL;
        if (a == NIL) return NIL;
        if (!is_cons(a)) { error_("cdr of non-pair"); return NIL; }
        return cdr(a);
    case PRIM_NULLP:
        return (is_cons(args) && car(args) == NIL) ? sym_t : NIL;
    case PRIM_PAIRP:
        return (is_cons(args) && is_cons(car(args))) ? sym_t : NIL;
    case PRIM_EQP:
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        return car(args) == car(cdr(args)) ? sym_t : NIL;
    case PRIM_NOT:
        return (is_cons(args) && car(args) == NIL) ? sym_t : NIL;
    case PRIM_LIST:
        return args;
    case PRIM_PRINT:
        a = is_cons(args) ? car(args) : NIL;
        print_val(a);
        putc_('\n');
        return a;
    case PRIM_SAVE:
        a = is_cons(args) ? car(args) : NIL;
        if (a == NIL) return heap_save() == 0 ? sym_t : NIL;
        if (!is_sym(a)) { error_("save: need a file name symbol"); return NIL; }
        return world_save(sym_name(a)) == 0 ? sym_t : NIL;
    case PRIM_RESTORE:
        a = is_cons(args) ? car(args) : NIL;
        if (a == NIL) return heap_restore() == 0 ? sym_t : NIL;
        if (!is_sym(a)) { error_("restore: need a file name symbol"); return NIL; }
        return world_restore(sym_name(a)) == 0 ? sym_t : NIL;
    case PRIM_LOAD:
        a = is_cons(args) ? car(args) : NIL;
        if (!is_sym(a)) { error_("load: need a file name symbol"); return NIL; }
        return prim_load(sym_name(a));
    case PRIM_DIR:
        return prim_dir();
    case PRIM_DELETE_FILE:
        a = is_cons(args) ? car(args) : NIL;
        if (!is_sym(a)) { error_("delete-file: need a file name symbol"); return NIL; }
        return file_delete(sym_name(a)) == 0 ? sym_t : NIL;
    case PRIM_DUMP:
        return mk_int(heap_dump_uart());
    case PRIM_NAME83: {
        // (name83 'SYS.LSP) -> (83 89 83 32 32 32 32 76 83 80):
        // the padded 11-byte FAT name as a list of byte values,
        // the form the Lisp-side SD driver (dscan & friends)
        // works with.  Lets Lisp code take file names as symbols.
        char n83[12];
        val r = NIL;
        int hslot, i;
        a = is_cons(args) ? car(args) : NIL;
        if (!is_sym(a)) { error_("name83: need a file name symbol"); return NIL; }
        if (world_name83(sym_name(a), n83) != 0) {
            error_("name83: bad name");
            return NIL;
        }
        hslot = nroots;
        push_root(NIL);
        for (i = 10; i >= 0; i--) {
            r = cons(mk_int((unsigned char)n83[i]), r);
            roots[hslot] = r;
            if (lisp_err) break;
        }
        nroots = hslot;
        return r;
    }
    case PRIM_MAKE_BYTES: {
        int n, fill = 0;
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        n = int_val(car(args));
        if (is_cons(cdr(args))) fill = int_val(car(cdr(args)));
        return make_bytes_obj(n, fill);
    }
    case PRIM_BYTES_REF: {
        int i;
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        a = car(args);
        if (!is_bytes(a)) { error_("bytes-ref: not bytes"); return NIL; }
        i = int_val(car(cdr(args)));
        if (i < 0 || i >= bytes_len(a)) { error_("bytes-ref: out of range"); return NIL; }
        return mk_int(bytes_data(a)[i]);
    }
    case PRIM_BYTES_SET: {
        int i, x;
        if (!is_cons(args) || !is_cons(cdr(args)) || !is_cons(cdr(cdr(args)))) {
            error_("bad args"); return NIL;
        }
        a = car(args);
        if (!is_bytes(a)) { error_("bytes-set!: not bytes"); return NIL; }
        i = int_val(car(cdr(args)));
        x = int_val(car(cdr(cdr(args))));
        if (i < 0 || i >= bytes_len(a)) { error_("bytes-set!: out of range"); return NIL; }
        bytes_data(a)[i] = (unsigned char)x;
        return mk_int(x & 0xFF);
    }
    case PRIM_BYTES_LEN:
        a = is_cons(args) ? car(args) : NIL;
        if (!is_bytes(a)) { error_("bytes-length: not bytes"); return NIL; }
        return mk_int(bytes_len(a));
    case PRIM_BYTES_P:
        return (is_cons(args) && is_bytes(car(args))) ? sym_t : NIL;
    case PRIM_PEEK:
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        return mk_int(lisp_peek((unsigned)int_val(car(args))));
    case PRIM_POKE:
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        lisp_poke((unsigned)int_val(car(args)), (unsigned)int_val(car(cdr(args))));
        return car(cdr(args));
    case PRIM_SPI_CS:
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        lisp_spi_cs(int_val(car(args)) != 0);
        return sym_t;
    case PRIM_SPI_FAST:
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        lisp_spi_fast(int_val(car(args)) != 0);
        return sym_t;
    case PRIM_SPI_BYTE:
        if (!is_cons(args)) { error_("bad args"); return NIL; }
        return mk_int(lisp_spi_byte(int_val(car(args))));
    case PRIM_LCD_FLUSH: {
        val gb, ft;
        if (!is_cons(args) || !is_cons(cdr(args)) ||
            !is_cons(cdr(cdr(args))) ||
            !is_cons(cdr(cdr(cdr(args))))) {
            error_("lcd-flush: bad args"); return NIL;
        }
        gb = car(args);
        ft = car(cdr(args));
        if (!is_bytes(gb) || !is_bytes(ft)) {
            error_("lcd-flush: not bytes"); return NIL;
        }
        lcd_flush(gb, ft,
                  int_val(car(cdr(cdr(args)))),
                  int_val(car(cdr(cdr(cdr(args))))));
        return sym_t;
    }
    case PRIM_ASH: {
        int n, k;
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        n = int_val(car(args));
        k = int_val(car(cdr(args)));
        if (k > 31 || k < -31) { error_("ash: shift too large"); return NIL; }
        return mk_int(k >= 0 ? (n << k) : (n >> -k));
    }
    case PRIM_LOGAND:
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        return mk_int(int_val(car(args)) & int_val(car(cdr(args))));
    case PRIM_LOGIOR:
        if (!is_cons(args) || !is_cons(cdr(args))) { error_("bad args"); return NIL; }
        return mk_int(int_val(car(args)) | int_val(car(cdr(args))));
    case PRIM_KEYS:
        return mk_int(lisp_keybits());
    case PRIM_ENC:
        return mk_int(lisp_encpos());
    }
    error_("bad primitive");
    return NIL;
}

// Build (tag params body env) with the partial chain rooted, so a
// gc triggered by any of these conses cannot sweep it mid-build.
static val make_closure(val params, val body, val env)
{
    val r = cons(env, NIL);
    int slot;
    if (lisp_err) return NIL;
    slot = nroots;
    push_root(r);
    r = cons(body, r);
    roots[slot] = r;
    if (!lisp_err) {
        r = cons(params, r);
        roots[slot] = r;
    }
    if (!lisp_err) r = cons(sym_closure, r);
    nroots = slot;
    return r;
}

// Bind params to args on top of the closure env. Returns the new env
// (NIL on error, with lisp_err set). f and args stay rooted by caller.
static val bind_params(val f, val args)
{
    val params, newenv, p, a;
    int nslot;
    params = car(cdr(f));
    newenv = car(cdr(cdr(cdr(f))));
    nslot = nroots;
    push_root(newenv);
    p = params;
    a = args;
    while (is_cons(p) && is_cons(a)) {
        val bind = cons(car(p), car(a));
        if (lisp_err) break;
        push_root(bind);
        newenv = cons(bind, newenv);
        roots[nslot] = newenv;
        nroots--;
        if (lisp_err) break;
        p = cdr(p);
        a = cdr(a);
    }
    if (!lisp_err && (p != NIL || a != NIL)) error_("arity mismatch");
    nroots = nslot;
    return lisp_err ? NIL : newenv;
}

static val apply(val f, val args)
{
    val newenv;
    if (lisp_err) return NIL;
    if (is_prim(f)) return apply_prim(f >> 3, args);
    if (!is_cons(f) || car(f) != sym_closure) {
        error_("not a function");
        return NIL;
    }
    newenv = bind_params(f, args);
    if (lisp_err) return NIL;
    return eval_seq(car(cdr(cdr(f))), newenv);
}

// Helper for the trampoline: evaluate every form in body except the
// last one (in env), return the last form. NIL body -> NIL flag via
// *empty. body is part of an already-rooted structure, so walking it
// across eval() calls (which may gc) is safe.
static val seq_last(val body, val env, int *empty)
{
    *empty = 0;
    if (!is_cons(body)) { *empty = 1; return NIL; }
    while (is_cons(cdr(body)) && !lisp_err) {
        eval(car(body), env);
        body = cdr(body);
    }
    if (lisp_err) return NIL;
    return car(body);
}

// eval() is a trampoline: tail positions never recurse in C.
// The loop state is (e, env); roots[base] / roots[base+1] always hold
// the current pair, so a gc triggered by any cons can mark them, and
// they are refreshed at the top of every iteration.
// Tail positions handled by looping: if branches, the last form of a
// begin / let body / closure body, and a closure call in tail position
// (bind params, then loop over its body). Everything else (operator,
// operands, if condition, let init forms, set! value, non-last body
// forms) goes through a nested eval() call, whose own trampoline keeps
// its depth at one frame per non-tail nesting level.
int eval_depth_max_seen = 0; // probe instrumentation (read via nm/JTAG)
static int eval_depth = 0;
// Non-tail recursion grows the C stack by one eval frame per level;
// the root-stack guard alone cannot protect it. The limit keeps the
// worst case inside the RAM slack (calibrated on hardware, PROG41).
#define EVAL_DEPTH_MAX 64
static val eval(val e, val env)
{
    int base = nroots;
    if (base + 2 > NROOTS) { error_("eval too deep"); return NIL; }
    eval_depth++;
    if (eval_depth > EVAL_DEPTH_MAX) {
        eval_depth--;
        error_("eval too deep");
        return NIL;
    }
    if (eval_depth > eval_depth_max_seen) eval_depth_max_seen = eval_depth;
    push_root(e);
    push_root(env);
    for (;;) {
        val head;
        roots[base] = e;
        roots[base + 1] = env;
        if (lisp_err) break;
        if (e == NIL || is_int(e) || is_prim(e)) break;
        if (is_sym(e)) { e = lookup(e, env); break; }
        if (!is_cons(e)) break;
        head = car(e);
        if (head == sym_quote) { e = car(cdr(e)); break; }
        if (head == sym_if) {
            val cond = eval(car(cdr(e)), env);
            if (lisp_err) break;
            if (cond != NIL) e = car(cdr(cdr(e)));
            else if (is_cons(cdr(cdr(cdr(e))))) e = car(cdr(cdr(cdr(e))));
            else { e = NIL; break; }
            continue;
        }
        if (head == sym_lambda) {
            e = make_closure(car(cdr(e)), cdr(cdr(e)), env);
            break;
        }
        if (head == sym_define) {
            val target = car(cdr(e));
            if (is_cons(target)) {
                // (define (name . params) body...) -- bind first so the
                // closure's env includes its own binding (recursion).
                val bind = cons(car(target), NIL);
                val clo;
                int bslot;
                if (lisp_err) break;
                bslot = nroots;
                push_root(bind);
                genv = cons(bind, genv);
                clo = lisp_err ? NIL
                               : make_closure(cdr(target), cdr(cdr(e)), genv);
                if (!lisp_err) ((struct Cell *)bind)->cdr = clo;
                nroots = bslot;
                e = lisp_err ? NIL : clo;
                break;
            }
            {
                val bind = cons(target, NIL);
                val v;
                int bslot;
                if (lisp_err) break;
                bslot = nroots;
                push_root(bind);
                genv = cons(bind, genv);
                v = lisp_err ? NIL : eval(car(cdr(cdr(e))), genv);
                if (!lisp_err) ((struct Cell *)bind)->cdr = v;
                nroots = bslot;
                e = lisp_err ? NIL : v;
                break;
            }
        }
        if (head == sym_set) {
            // (set! name value) -- value is not a tail position.
            val target = car(cdr(e));
            val v;
            if (!is_sym(target) || !is_cons(cdr(cdr(e)))) {
                error_("bad set!");
                break;
            }
            v = eval(car(cdr(cdr(e))), env);
            if (lisp_err) break;
            set_var(target, v, env);
            e = v;
            break;
        }
        if (head == sym_load) {
            // (load NAME) -- NAME is a literal symbol (a file name such
            // as LIB.LSP), not evaluated. The primitive of the same name
            // also accepts a quoted symbol: (load 'LIB.LSP).
            val target = car(cdr(e));
            if (!is_sym(target)) { error_("load: need a file name"); break; }
            e = prim_load(sym_name(target));
            break;
        }
        if (head == sym_save) {
            // (save) writes HEAPIMG.BIN; (save NAME.BIN) creates a
            // named world file. NAME is a literal symbol, not
            // evaluated (same convention as load).
            val target = is_cons(cdr(e)) ? car(cdr(e)) : NIL;
            if (target == NIL) { e = heap_save() == 0 ? sym_t : NIL; break; }
            if (!is_sym(target)) { error_("save: need a file name"); break; }
            e = world_save(sym_name(target)) == 0 ? sym_t : NIL;
            break;
        }
        if (head == sym_restore) {
            // (restore) reads HEAPIMG.BIN; (restore NAME.BIN) switches
            // to a named world. The restored world's sym_t is what the
            // form returns, so read it only after the switch.
            val target = is_cons(cdr(e)) ? car(cdr(e)) : NIL;
            int ok;
            if (target == NIL) ok = heap_restore() == 0;
            else if (!is_sym(target)) { error_("restore: need a file name"); break; }
            else ok = world_restore(sym_name(target)) == 0;
            e = ok ? sym_t : NIL;
            break;
        }
        if (head == sym_let) {
            val binds = car(cdr(e));
            val newenv = env;
            int nslot = nroots;
            int empty = 0;
            val last;
            push_root(newenv);
            while (is_cons(binds) && !lisp_err) {
                val b = car(binds);
                val v = eval(car(cdr(b)), env);
                val bind;
                if (lisp_err) break;
                push_root(v);
                bind = cons(car(b), v);
                nroots--;
                if (lisp_err) break;
                push_root(bind);
                newenv = cons(bind, newenv);
                roots[nslot] = newenv;
                nroots--;
                binds = cdr(binds);
            }
            if (lisp_err) { nroots = nslot; break; }
            last = seq_last(cdr(cdr(e)), newenv, &empty);
            nroots = nslot;
            if (lisp_err) break;
            if (empty) { e = NIL; break; }
            e = last;
            env = newenv;
            continue;
        }
        if (head == sym_begin) {
            int empty = 0;
            val last = seq_last(cdr(e), env, &empty);
            if (lisp_err) break;
            if (empty) { e = NIL; break; }
            e = last;
            continue;
        }
        {
            // Function call. Operator and operands are not tail
            // positions; the call itself is, if this eval is.
            val f = eval(head, env);
            val args;
            int fslot;
            if (lisp_err) break;
            fslot = nroots;
            push_root(f);
            args = eval_list(cdr(e), env);
            if (lisp_err) { nroots = fslot; break; }
            push_root(args);
            if (is_prim(f)) {
                e = apply_prim(f >> 3, args);
                nroots = fslot;
                break;
            }
            if (!is_cons(f) || car(f) != sym_closure) {
                error_("not a function");
                nroots = fslot;
                break;
            }
            {
                val newenv = bind_params(f, args);
                int empty = 0;
                val last;
                if (lisp_err) { nroots = fslot; break; }
                push_root(newenv);
                last = seq_last(car(cdr(cdr(f))), newenv, &empty);
                if (lisp_err) { nroots = fslot; break; }
                if (empty) { nroots = fslot; e = NIL; break; }
                // Tail call: reuse this frame. f/args/newenv roots are
                // dropped; the loop roots take over with (last, newenv).
                nroots = base + 2;
                e = last;
                env = newenv;
                continue;
            }
        }
    }
    {
        val r = lisp_err ? NIL : e;
        nroots = base;
        eval_depth--;
        return r;
    }
}


// ---------- Stage 3c: heap image save / restore ----------
// HEAPIMG.BIN layout (512-byte blocks, all integers little-endian):
//   block 0     header: "TLHP", version(1), used-cell count, nsyms,
//               genv, payload checksum (plain byte sum), payload size
//   block 1..   payload: raw bytes of cells[], symtab[], usedbits[]
//               concatenated and zero-padded to a block boundary.
// Cells and symbols contain raw pointers, so an image is only valid
// for the exact same firmware binary and memory layout. (save) with
// no argument overwrites the pre-allocated HEAPIMG.BIN; (save NAME)
// creates or replaces a named file via fat_create (Stage 3d).
#define IMG_PAYLOAD_BYTES ((unsigned)sizeof(cells) + (unsigned)sizeof(symtab) + \
                           (unsigned)sizeof(usedbits))
#define IMG_TOTAL_BLOCKS (1u + ((IMG_PAYLOAD_BYTES + 511u) >> 9))
#define IMG_FILE_BYTES (IMG_TOTAL_BLOCKS << 9)
#define IMG_VERSION 13u // format generation only (PROG44 rule): bumped when the header structure or payload composition changes, NOT when code size or layout moves -- layout identity is the LAYOUT_ID fingerprint stamped at header offset 28. (2: (load), 3: SPI prims, 4: NCELLS 800 / worlds, 5: NCELLS 600 / boot launcher, 6: NCELLS 384 / F1 firmware services, 7: NCELLS 320 / stack margin, 8: NCELLS 288 / (dump) prim, 9: NCELLS 352 / NROOTS 96, 10: 64K RAM, NCELLS 2048 / NSYMS 128, 11: NSYMS 192, 12: NCELLS 2560 / eval depth limit, 13: PROG44 layout fingerprint at offset 28 + pinned heap regions)

static void wr32(unsigned char *p, unsigned v)
{
    p[0] = (unsigned char)v;
    p[1] = (unsigned char)(v >> 8);
    p[2] = (unsigned char)(v >> 16);
    p[3] = (unsigned char)(v >> 24);
}

// Byte-stream cursor over the three payload regions, used both as
// the source on save and as the destination on restore.
static unsigned char *img_reg[3];
static unsigned img_reg_len[3];
static unsigned cur_reg, cur_off;
static void img_cursor_init(void)
{
    img_reg[0] = (unsigned char *)cells;   img_reg_len[0] = (unsigned)sizeof(cells);
    img_reg[1] = (unsigned char *)symtab;  img_reg_len[1] = (unsigned)sizeof(symtab);
    img_reg[2] = (unsigned char *)usedbits; img_reg_len[2] = (unsigned)sizeof(usedbits);
    cur_reg = 0;
    cur_off = 0;
}
static int img_src_byte(void)
{
    int b;
    if (cur_reg >= 3) return 0;
    b = img_reg[cur_reg][cur_off++];
    if (cur_off >= img_reg_len[cur_reg]) { cur_reg++; cur_off = 0; }
    return b;
}
static void img_dst_byte(unsigned char b)
{
    if (cur_reg >= 3) return;
    img_reg[cur_reg][cur_off++] = b;
    if (cur_off >= img_reg_len[cur_reg]) { cur_reg++; cur_off = 0; }
}
static int heap_file_ok(void)
{
    if (!heap_cluster) return 0;
    if (((heap_size + 511u) >> 9) < IMG_TOTAL_BLOCKS) return 0;
    return 1;
}

// Shared by heap_save_to() and heap_dump_uart(): the used-cell count
// and the payload checksum, and the header block that carries them.
// img_stats() also resets the payload cursor for the block loops.
static void img_stats(unsigned *used_out, unsigned *cksum_out)
{
    unsigned cksum = 0, used = 0, b, i;
    img_cursor_init();
    for (b = 0; b < 3; b++)
        for (i = 0; i < img_reg_len[b]; i++)
            cksum += img_reg[b][i];
    for (i = 0; i < (unsigned)NWORDS; i++) {
        unsigned x = usedbits[i];
        while (x) { used += x & 1u; x >>= 1; }
    }
    *used_out = used;
    *cksum_out = cksum;
}

static void img_header(unsigned used, unsigned cksum)
{
    unsigned i;
    for (i = 0; i < 512; i++) blk[i] = 0;
    blk[0] = 'T'; blk[1] = 'L'; blk[2] = 'H'; blk[3] = 'P';
    wr32(blk + 4, IMG_VERSION);
    wr32(blk + 8, used);
    wr32(blk + 12, (unsigned)nsyms);
    wr32(blk + 16, (unsigned)genv);
    wr32(blk + 20, cksum);
    wr32(blk + 24, IMG_PAYLOAD_BYTES);
    wr32(blk + 28, LAYOUT_ID); // PROG44 layout fingerprint
}

// Fill blk[] with image block b (header for b == 0, payload after).
static void img_fill_block(unsigned b, unsigned used, unsigned cksum,
                           unsigned *produced)
{
    unsigned i;
    if (b == 0) {
        img_header(used, cksum);
        return;
    }
    for (i = 0; i < 512; i++) {
        blk[i] = (unsigned char)(*produced < IMG_PAYLOAD_BYTES
                                 ? img_src_byte() : 0);
        if (*produced < IMG_PAYLOAD_BYTES) (*produced)++;
    }
}

static int heap_save_to(unsigned cluster)
{
    struct ImgWalk w;
    unsigned cksum = 0, used = 0, produced;
    unsigned b, i;
    img_stats(&used, &cksum);
    img_walk_init(&w, cluster);
    produced = 0;
    for (b = 0; b < IMG_TOTAL_BLOCKS; b++) {
        unsigned lba = img_walk_next(&w); // before touching blk[]
        img_fill_block(b, used, cksum, &produced);
        if (sd_write_block(lba, blk) != 0) {
            puts_("save: block write failed\n");
            return -1;
        }
    }
    puts_("save: heap image written\n");
    return 0;
}

// (dump): stream the heap image to the UART in the exact (save) byte
// format, preceded by a marker line, for the companion app's world
// viewer: "WORLD-BEGIN <total bytes>\n" then IMG_FILE_BYTES raw
// bytes. Returns the used-cell count. No allocation happens inside,
// so the snapshot is consistent.
static int heap_dump_uart(void)
{
    unsigned cksum = 0, used = 0, produced;
    unsigned b, i;
    img_stats(&used, &cksum);
    puts_("WORLD-BEGIN ");
    putnum((int)IMG_FILE_BYTES);
    putc_('\n');
    produced = 0;
    for (b = 0; b < IMG_TOTAL_BLOCKS; b++) {
        img_fill_block(b, used, cksum, &produced);
        for (i = 0; i < 512; i++) putc_((char)blk[i]);
    }
    return (int)used;
}

static int heap_save(void)
{
    if (!heap_cluster) { puts_("save: HEAPIMG.BIN not found\n"); return -1; }
    if (!heap_file_ok()) { puts_("save: HEAPIMG.BIN too small\n"); return -1; }
    return heap_save_to(heap_cluster);
}

// ---------- PROG44 restore safety net ----------
// Defined with prim_names[] further down; used here for the
// restore-time prim table check.
static int n_prims(void);
static const char *prim_name_at(int i);
// Rebuilds the boot environment; defined next to main(). Used to
// leave a sane fresh world behind when a restored image fails
// validation after its bytes were already copied in.
static void init_env(void);

// A stored value is plausible only if it points where its tag
// claims: conses into cells[], symbols into symtab[], byte arrays
// into the arena, prims at a live table index. Integers and nil
// are always fine.
static int val_ok(val v)
{
    unsigned off;
    if (v == NIL || is_int(v)) return 1;
    if (is_cons(v)) {
        off = (unsigned)v - (unsigned)cells;
        return off < (unsigned)sizeof(cells) && (off & 7u) == 0;
    }
    if (is_sym(v)) {
        off = (unsigned)(v & ~7) - (unsigned)symtab;
        return off < (unsigned)sizeof(symtab) && (off & 15u) == 0;
    }
    if (is_bytes(v)) {
        off = (unsigned)(v & ~7) - (unsigned)bytes_arena;
        return off < (unsigned)BYTES_ARENA_SIZE && (off & 7u) == 0;
    }
    if (is_prim(v)) return (v >> 3) >= 0 && (v >> 3) < n_prims();
    return 0;
}

// Walk the restored heap once, linearly (always terminates):
// the saved genv and every pointer stored in a used cell must be
// plausible. Cycles are harmless here because nothing is followed
// recursively -- usedbits[] drives the walk.
static int heap_validate(void)
{
    int i;
    if (!val_ok(genv)) return -1;
    for (i = 0; i < NCELLS; i++) {
        if ((usedbits[i >> 5] >> (i & 31)) & 1u) {
            if (!val_ok(cells[i].car) || !val_ok(cells[i].cdr))
                return -1;
        }
    }
    return 0;
}

// The prim table is not part of the fingerprint; it is checked by
// name instead. For every genv binding whose value is a prim, the
// binding's symbol must be the name this firmware gives that prim
// index. Appending prims keeps old worlds valid; reordering or
// removing one is caught here. Runs after heap_validate(), so the
// genv chain is known to stay inside cells[]; the step bound also
// guards against a cyclic chain.
static int prim_table_check(void)
{
    val g;
    int steps = 0;
    for (g = genv; is_cons(g); g = cdr(g)) {
        val pair;
        if (++steps > NCELLS) return -1;
        pair = car(g);
        if (!is_cons(pair)) return -1;
        if (is_prim(cdr(pair))) {
            int idx = (int)(cdr(pair) >> 3);
            if (!is_sym(car(pair))) return -1;
            if (idx < 0 || idx >= n_prims()) return -1;
            if (!streq(sym_name(car(pair)), prim_name_at(idx)))
                return -1;
        }
    }
    return 0;
}

// 0 = image restored (cells/symtab/usedbits/nsyms/genv overwritten,
// freelist rebuilt by one gc). -1 = no valid image; header and
// checksum failures happen before anything is modified, while a
// world that fails validation after the copy leaves a fresh boot
// environment behind (init_env) -- either way the caller falls
// back to the AUTOEXEC path with a sane heap.
static int heap_restore_from(unsigned cluster, unsigned size)
{
    struct ImgWalk w;
    unsigned saved_nsyms, saved_genv, saved_cksum, payload;
    unsigned cksum, remaining, consumed;
    unsigned b, i, lba;
    if (((size + 511u) >> 9) < IMG_TOTAL_BLOCKS) return -1;
    img_walk_init(&w, cluster);
    lba = img_walk_next(&w);
    if (sd_read_block(lba, blk) != 0) return -1;
    if (blk[0] != 'T' || blk[1] != 'L' || blk[2] != 'H' || blk[3] != 'P')
        return -1;
    if (rd32(blk + 4) != IMG_VERSION) {
        // Named like the layout/checksum rejects below, so an old
        // world at the REPL does not fail silently.
        puts_("HEAPIMG: version mismatch -- ignoring image\n");
        return -1;
    }
    if (rd32(blk + 28) != LAYOUT_ID) {
        // A world from another layout (or a pre-PROG44 world, whose
        // offset 28 is zero) is rejected by name, never restored
        // into a hang. Convert old worlds with relocate.py.
        puts_("HEAPIMG: layout mismatch -- ignoring image\n");
        return -1;
    }
    payload = rd32(blk + 24);
    if (payload != IMG_PAYLOAD_BYTES) return -1;
    saved_nsyms = rd32(blk + 12);
    if (saved_nsyms > (unsigned)NSYMS) return -1;
    saved_genv = rd32(blk + 16);
    saved_cksum = rd32(blk + 20);
    // Pass 1: verify the checksum over the stored payload.
    cksum = 0;
    remaining = payload;
    for (b = 1; b < IMG_TOTAL_BLOCKS; b++) {
        lba = img_walk_next(&w);
        if (sd_read_block(lba, blk) != 0) return -1;
        for (i = 0; i < 512 && remaining; i++, remaining--)
            cksum += blk[i];
    }
    if (cksum != saved_cksum) {
        puts_("HEAPIMG: checksum mismatch -- ignoring image\n");
        return -1;
    }
    // Pass 2: copy the payload into place.
    img_cursor_init();
    img_walk_init(&w, cluster);
    img_walk_next(&w); // skip header
    consumed = 0;
    for (b = 1; b < IMG_TOTAL_BLOCKS; b++) {
        lba = img_walk_next(&w);
        if (sd_read_block(lba, blk) != 0) return -1;
        for (i = 0; i < 512 && consumed < payload; i++, consumed++)
            img_dst_byte(blk[i]);
    }
    nsyms = (int)saved_nsyms;
    genv = (val)saved_genv;
    // PROG44: validate before gc() ever follows these pointers.
    // On failure the copied bytes are abandoned wholesale and the
    // session restarts from a fresh boot environment.
    if (heap_validate() != 0 || prim_table_check() != 0) {
        puts_("HEAPIMG: invalid world -- starting fresh\n");
        init_env();
        return -1;
    }
    gc(); // rebuild freelist from restored usedbits + reachability
    return 0;
}

static int heap_restore(void)
{
    if (!heap_file_ok()) return -1;
    return heap_restore_from(heap_cluster, heap_size);
}

// ---------- Stage 3d: named heap worlds ----------
// (save W1.BIN) creates (or replaces) a file on the card and writes
// the heap image into it; (restore W1.BIN) reads it back, replacing
// the whole live world. Any number of worlds can live on the card.
// Note: restore replaces genv/symtab/cells wholesale, so it is meant
// as a top-level REPL command -- the value of the (restore ...) form
// itself is the only thing carried across the switch.
static int world_name83(const char *name, char *n83)
{
    int i, dot = -1, ni = 0;
    for (i = 0; i < 11; i++) n83[i] = ' ';
    n83[11] = 0;
    for (i = 0; name[i]; i++) {
        char c = name[i];
        if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
        if (c == '.') {
            if (dot >= 0) return -1;
            dot = i;
            continue;
        }
        if (dot < 0) {
            if (ni >= 8) return -1;
            n83[ni++] = c;
        } else {
            int ei = i - dot - 1;
            if (ei >= 3) return -1;
            n83[8 + ei] = c;
        }
    }
    return ni == 0 ? -1 : 0;
}

static int world_save(const char *name)
{
    char n83[12];
    unsigned cluster;
    if (!sd_mounted) { puts_("save: SD unavailable\n"); return -1; }
    if (world_name83(name, n83) != 0) { puts_("save: bad name\n"); return -1; }
    cluster = fat_create(n83, IMG_FILE_BYTES);
    if (!cluster) { puts_("save: cannot create file\n"); return -1; }
    return heap_save_to(cluster);
}

static int world_restore(const char *name)
{
    char n83[12];
    unsigned cluster, size;
    if (!sd_mounted) { puts_("restore: SD unavailable\n"); return -1; }
    if (world_name83(name, n83) != 0) { puts_("restore: bad name\n"); return -1; }
    cluster = fat_find(n83, &size);
    if (!cluster) { puts_("restore: file not found\n"); return -1; }
    if (heap_restore_from(cluster, size) != 0) {
        puts_("restore: not a valid heap image\n");
        return -1;
    }
    puts_("restore: world restored\n");
    return 0;
}

// ---------- (load NAME): evaluate a file from the SD root ----------
// The name is a symbol such as LIB.LSP (case-insensitive, 8.3). The
// file is streamed through the load stream's sliding window (see
// the reader section), parsed and evaluated form by form in the
// global environment, and the last value is returned; there is no
// file-size cap. A load already in progress rejects nested loads,
// because the load stream would be clobbered.
static int load_active = 0;
static val prim_load(const char *name)
{
    char n83[12];
    unsigned cluster, size;
    int i, dot = -1, ni = 0;
    const char *saved_rp;
    struct rstream *saved_rs;
    val last = NIL;
    for (i = 0; i < 11; i++) n83[i] = ' ';
    n83[11] = 0;
    for (i = 0; name[i]; i++) {
        char c = name[i];
        if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
        if (c == '.') {
            if (dot >= 0) { error_("load: bad name"); return NIL; }
            dot = i;
            continue;
        }
        if (dot < 0) {
            if (ni >= 8) { error_("load: name too long"); return NIL; }
            n83[ni++] = c;
        } else {
            int ei = i - dot - 1;
            if (ei >= 3) { error_("load: ext too long"); return NIL; }
            n83[8 + ei] = c;
        }
    }
    if (ni == 0) { error_("load: bad name"); return NIL; }
    if (!sd_mounted) { error_("load: SD unavailable"); return NIL; }
    if (load_active) { error_("load: nested load not supported"); return NIL; }
    cluster = fat_find(n83, &size);
    if (!cluster) { error_("load: file not found"); return NIL; }
    if (size == 0) { error_("load: read failed"); return NIL; }
    load_active = 1;
    saved_rp = rp;
    saved_rs = rs_cur;
    rs_open(&rs_load, cluster, size);
    rs_cur = &rs_load;
    rp = (const char *)rs_load.win;
    rs_refill();
    for (;;) {
        val e, r;
        skip_ws();
        if (*rp == 0) break;
        e = parse_val();
        if (lisp_err) break;
        r = eval(e, genv);
        if (lisp_err) break;
        last = r;
    }
    if (rs_load.err && !lisp_err) error_("load: read failed");
    rp = saved_rp;
    rs_cur = saved_rs;
    load_active = 0;
    return lisp_err ? NIL : last;
}

// ---------- SD boot stage: mount, list root, restore or AUTOEXEC ----------
// Run a .LSP file from the card as the boot script (AUTOEXEC semantics:
// evaluate each top-level form in order, printing values).
static void run_boot_lsp(unsigned clu, unsigned size)
{
    const char *saved_rp = rp;
    struct rstream *saved_rs = rs_cur;
    rs_open(&rs_boot, clu, size);
    rs_cur = &rs_boot;
    rp = (const char *)rs_boot.win;
    rs_refill();
    if (size == 0 || rs_boot.err) {
        puts_("boot: load failed\n");
        rp = saved_rp;
        rs_cur = saved_rs;
        return;
    }
    for (;;) {
        val e, r;
        skip_ws();
        if (*rp == 0) break;
        lisp_err = 0;
        e = parse_val();
        if (lisp_err) { puts_("AUTOEXEC: parse error\n"); break; }
        r = eval(e, genv);
        if (lisp_err) { puts_("AUTOEXEC: eval error\n"); break; }
        puts_("AUTOEXEC> ");
        print_val(r);
        putc_('\n');
        gc();
    }
    rp = saved_rp;
    rs_cur = saved_rs;
    lisp_err = 0;
    puts_("AUTOEXEC done\n");
}

// Look up a symbol's value in the global environment (CONFIG reading).
static val env_lookup(val sym)
{
    val e = genv;
    while (is_cons(e)) {
        val pair = car(e);
        if (is_cons(pair) && car(pair) == sym) return cdr(pair);
        e = cdr(e);
    }
    return NIL;
}

// Evaluate a .LSP file without printing values (CONFIG.LSP / SYS.LSP).
static void run_silent_lsp(unsigned clu, unsigned size, const char *tag)
{
    const char *saved_rp = rp;
    struct rstream *saved_rs = rs_cur;
    rs_open(&rs_boot, clu, size);
    rs_cur = &rs_boot;
    rp = (const char *)rs_boot.win;
    rs_refill();
    if (size == 0 || rs_boot.err) {
        puts_(tag);
        puts_(": load failed\n");
        rp = saved_rp;
        rs_cur = saved_rs;
        return;
    }
    for (;;) {
        val e;
        skip_ws();
        if (*rp == 0) break;
        lisp_err = 0;
        e = parse_val();
        if (lisp_err) { puts_(tag); puts_(": parse error\n"); break; }
        (void)eval(e, genv);
        if (lisp_err) { puts_(tag); puts_(": eval error\n"); break; }
        gc();
    }
    rp = saved_rp;
    rs_cur = saved_rs;
    lisp_err = 0;
}

// Pull the boot settings out of the environment CONFIG.LSP populated:
// MENU-TMO (fixnum seconds, 0..30) and BOOT-DEFAULT (a file symbol).
static void read_config(void)
{
    val v;
    cfg_menu_sec = 5;
    cfg_has_default = 0;
    v = env_lookup(intern("MENU-TMO"));
    if (is_int(v)) {
        int s = int_val(v);
        if (s < 0) s = 0;
        if (s > 30) s = 30;
        cfg_menu_sec = s;
    }
    v = env_lookup(intern("BOOT-DEFAULT"));
    if (is_sym(v)) {
        char n83[12];
        if (world_name83(sym_name(v), n83) == 0) {
            int i;
            for (i = 0; i < 11; i++) cfg_default83[i] = n83[i];
            cfg_has_default = 1;
        }
    }
}

// Boot one launcher candidate. Returns 1 when boot is complete (a
// world was restored or an app ran), 0 when a .BIN was not a valid
// world and the caller should fall back to the default path.
static int boot_dispatch(int sel)
{
    puts_("boot: ");
    print_83name(boot_name[sel]);
    putc_('\n');
    if (boot_name[sel][8] == 'B') {  // .BIN: a saved world
        if (heap_restore_from(boot_clu[sel], boot_size[sel]) == 0) {
            puts_("boot: world restored\n");
            return 1;
        }
        puts_("boot: not a valid world, using default\n");
        return 0;
    }
    run_boot_lsp(boot_clu[sel], boot_size[sel]);  // .LSP: an app
    return 1;
}

static void sd_boot(void)
{
    unsigned fc;
    if (fat_mount() != 0) {
        puts_("SD: unavailable -- starting REPL only\n");
        return;
    }
    sd_mounted = 1;
    fc = fat_scan_root();
    // Firmware services first: CONFIG.LSP sets boot options, then
    // SYS.LSP loads the system library (both silent, values hidden).
    if (config_cluster) {
        run_silent_lsp(config_cluster, config_size, "CONFIG");
        read_config();
    }
    if (sys_cluster) run_silent_lsp(sys_cluster, sys_size, "SYS");
    // Launcher: offer the .BIN worlds and .LSP apps found in the root.
    // A digit selects one; any other key, or the timeout, takes the
    // default path (BOOT-DEFAULT if configured, else the HEAPIMG
    // world if valid, else AUTOEXEC.LSP).
    if (boot_n > 0) {
        int k, key = -1;
        if (cfg_menu_sec > 0) {
            puts_("--- boot menu: press a number (");
            putnum(cfg_menu_sec);
            puts_("s) ---\n");
            for (k = 0; k < boot_n; k++) {
                putnum(k + 1);
                puts_(") ");
                print_83name(boot_name[k]);
                putc_('\n');
            }
            puts_("0) default\n");
            key = boot_key_wait(cfg_menu_sec);
        }
        if (key >= '1' && key < '1' + boot_n) {
            if (boot_dispatch(key - '1')) return;
        }
    }
    if (cfg_has_default) {
        int k;
        for (k = 0; k < boot_n; k++) {
            int i, same = 1;
            for (i = 0; i < 11; i++)
                if (boot_name[k][i] != cfg_default83[i]) same = 0;
            if (same) {
                if (boot_dispatch(k)) return;
                break;
            }
        }
    }
    if (heap_cluster && heap_restore() == 0) {
        puts_("HEAPIMG restored\n");
        return;
    }
    if (!fc) {
        puts_("AUTOEXEC.LSP not found\n");
        return;
    }
    auto_cluster = fc;
    puts_("AUTOEXEC.LSP found, ");
    putnum((int)auto_size);
    puts_(" bytes\n");
    run_boot_lsp(fc, auto_size);
}

// ---------- REPL ----------
static void read_line(char *buf, int max)
{
    int n = 0;
    for (;;) {
        int c = getc_();
        if (c == '\r' || c == '\n') {
            putc_('\r'); putc_('\n');
            buf[n] = 0;
            return;
        }
        if ((c == 8 || c == 127) && n > 0) {
            n--;
            putc_('\b'); putc_(' '); putc_('\b');
            continue;
        }
        if (c >= 32 && c < 127 && n < max - 1) {
            buf[n++] = (char)c;
            putc_((char)c);
        }
    }
}
static int paren_balance(const char *s)
{
    int bal = 0;
    while (*s) {
        if (*s == '(') bal++;
        else if (*s == ')') bal--;
        s++;
    }
    return bal;
}

static const char *prim_names[] = {
    "+", "-", "*", "=", "<", ">", "cons", "car", "cdr",
    "null?", "pair?", "eq?", "not", "list", "print", "save", "load",
    "make-bytes", "bytes-ref", "bytes-set!", "bytes-length", "bytes?",
    "peek", "poke", "spi-cs", "spi-fast", "spi-byte", "ash",
    "logand", "logior", "keys", "enc", "restore", "dir", "delete-file",
    "dump", "name83", "lcd-flush", 0
};

static int n_prims(void)
{
    int i = 0;
    while (prim_names[i]) i++;
    return i;
}
static const char *prim_name_at(int i) { return prim_names[i]; }

// Build the boot environment: empty heap, the special-form symbols
// and the prim bindings, always in the same intern order (symbol
// indices are part of every saved world). Also used to recover a
// sane fresh world when a restored image fails validation.
static void init_env(void)
{
    int i;
    gc_init();
    nsyms = 0;
    nroots = 0;
    bytes_used = 0;
    sym_t = intern("t");
    sym_quote = intern("quote");
    sym_if = intern("if");
    sym_lambda = intern("lambda");
    sym_define = intern("define");
    sym_let = intern("let");
    sym_begin = intern("begin");
    sym_set = intern("set!");
    sym_load = intern("load");
    sym_save = intern("save");
    sym_restore = intern("restore");
    sym_closure = intern("*closure*");
    genv = cons(cons(sym_t, sym_t), NIL);
    for (i = 0; prim_names[i]; i++) {
        val s = intern(prim_names[i]);
        genv = cons(cons(s, (val)((i << 3) | 6)), genv);
    }
}

int main(void)
{
    static char line[256];
    static char expr[384];

#ifdef STACK_PAINT
    // Probe build only: paint the stack region below the live frames
    // so a JTAG readback after a deep-recursion run shows the exact
    // high-water mark. _stack_top comes from link.ld (64K = 0x10000).
    {
        extern char _stack_top;
        volatile unsigned *p = (volatile unsigned *)((char *)&_stack_top - 24576);
        volatile unsigned *end = (volatile unsigned *)((char *)&_stack_top - 1024);
        while (p < end) *p++ = 0xA5A5A5A5u;
    }
#endif
    puts_("\nTangLisp v2+SD -- a tiny Lisp on PicoRV32 / Tang Primer 25K\n");
    init_env();

    sd_boot();

    for (;;) {
        int elen = 0;
        expr[0] = 0;
        for (;;) {
            int j, bal;
            puts_(elen == 0 ? "> " : "... ");
            read_line(line, (int)sizeof(line));
            for (j = 0; line[j] && elen < (int)sizeof(expr) - 2; j++)
                expr[elen++] = line[j];
            expr[elen++] = '\n';
            expr[elen] = 0;
            bal = paren_balance(expr);
            if (bal < 0) { puts_("ERR: unbalanced parens\n"); elen = -1; }
            if (bal <= 0) break;
        }
        if (elen <= 0) { gc(); continue; }
        rp = expr;
        lisp_err = 0;
        {
            val e = parse_val();
            if (!lisp_err) {
                val r = eval(e, genv);
                if (!lisp_err) {
                    print_val(r);
                    putc_('\n');
                }
            }
        }
        lisp_err = 0;
        gc();
    }
}
