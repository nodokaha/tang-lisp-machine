// tb_chain.cpp — C3c-2 の全経路テストベンチ。
// 使い方: chain_tb <chain.bin> <input.txt> <fat.img> <out.txt>
//                 <imgout.bin> [gap_cycles] [cap_cycles]
//
// 流れ: (1) SD 起動（カードモデル上の旧 SECDIMG.BIN = fib が
// 走って 55 を出す）→ UART 狩りへ戻る。(2) chain.bin を UART
// 波形で流す。(3) input.txt（プログラム本文＋ *eof* センチネル）
// を gap 間隔で送る。(4) 実行が終わって UART 待ちに戻るまで
// 回し、TX を out.txt へ、カードの最終イメージを imgout.bin
// へ書く。
//
// SD カードモデルは tb_sd.cpp のものを CMD24（書き込み）
// 対応に拡張したコピー。
#include "Vtb_top.h"
#include "Vtb_top_tb_top.h"
#if __has_include("Vtb_top_top__P0.h")
#include "Vtb_top_top__P0.h"
#elif __has_include("Vtb_top_top.h")
#include "Vtb_top_top.h"
#endif
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <vector>

static const long BIT = 434;  // 50MHz / 115200

// ---------------- SD カードモデル（CMD24 拡張） ----------------
struct SDCard {
    std::vector<unsigned char> img;
    bool present = false;
    int miso = 1;
    int prev_sck = 0, prev_cs = 1;
    int bitcnt = 0;
    unsigned inshift = 0;
    bool hunting = true;
    unsigned char cmdbuf[6];
    int cmdlen = 0;
    std::deque<unsigned char> outq;
    unsigned char cur_byte = 0xFF;
    int bitpos = 8;
    int acmd41_count = 0;
    bool ready = false;
    // 書き込み状態: 1=トークン待ち 2=データ受信中
    int wr_state = 0;
    unsigned wr_block = 0;
    std::vector<unsigned char> wr_buf;

    void queue_byte(unsigned char b) { outq.push_back(b); }
    void queue_r1(unsigned char r1) {
        queue_byte(0xFF);
        queue_byte(r1);
    }
    void process_cmd() {
        int idx = cmdbuf[0] & 0x3F;
        unsigned arg = ((unsigned)cmdbuf[1] << 24) |
                       ((unsigned)cmdbuf[2] << 16) |
                       ((unsigned)cmdbuf[3] << 8) | cmdbuf[4];
        switch (idx) {
        case 0:
            ready = false; acmd41_count = 0;
            queue_r1(0x01);
            break;
        case 8:
            queue_r1(0x01);
            queue_byte(0x00); queue_byte(0x00);
            queue_byte(0x01); queue_byte(0xAA);
            break;
        case 55:
            queue_r1(ready ? 0x00 : 0x01);
            break;
        case 41:
            acmd41_count++;
            if (acmd41_count >= 3) {
                ready = true;
                queue_r1(0x00);
            } else {
                queue_r1(0x01);
            }
            break;
        case 58:
            queue_r1(0x00);
            queue_byte(0xC0); queue_byte(0xFF);
            queue_byte(0x80); queue_byte(0x00);
            break;
        case 17: {
            queue_r1(0x00);
            queue_byte(0xFF);
            queue_byte(0xFE);
            size_t base = (size_t)arg * 512;
            for (int i = 0; i < 512; i++)
                queue_byte(base + i < img.size() ? img[base + i] : 0);
            queue_byte(0xFF); queue_byte(0xFF);
            break;
        }
        case 24:
            queue_r1(0x00);
            wr_state = 1;
            wr_block = arg;
            wr_buf.clear();
            break;
        default:
            queue_r1(0x05);
            break;
        }
    }
    void feed_byte(unsigned char b) {
        if (wr_state == 1) {
            if (b == 0xFE) wr_state = 2;
            return;
        }
        if (wr_state == 2) {
            wr_buf.push_back(b);
            if (wr_buf.size() == 514) {   // 512 data + 2 CRC
                size_t base = (size_t)wr_block * 512;
                if (img.size() < base + 512)
                    img.resize(base + 512, 0);
                for (int i = 0; i < 512; i++)
                    img[base + i] = wr_buf[i];
                queue_byte(0xE5);          // data response: accepted
                queue_byte(0x00);          // busy
                queue_byte(0x00);
                wr_state = 0;
            }
            return;
        }
        if (hunting) {
            if ((b & 0xC0) == 0x40) {
                cmdbuf[0] = b; cmdlen = 1; hunting = false;
            }
        } else {
            cmdbuf[cmdlen++] = b;
            if (cmdlen == 6) {
                process_cmd();
                hunting = true;
            }
        }
    }
    void step(int cs, int sck, int mosi) {
        if (!present) { miso = 1; prev_sck = sck; prev_cs = cs; return; }
        if (cs == 1) {
            bitcnt = 0; inshift = 0; hunting = true; cmdlen = 0;
            outq.clear(); bitpos = 8;
            wr_state = 0;
            miso = 1;
        } else {
            if (prev_sck == 1 && sck == 0) {
                if (bitpos < 7) {
                    bitpos++;
                } else if (!outq.empty()) {
                    cur_byte = outq.front(); outq.pop_front();
                    bitpos = 0;
                } else {
                    bitpos = 8;
                }
            }
            miso = (bitpos <= 7) ? ((cur_byte >> (7 - bitpos)) & 1) : 1;
            if (prev_sck == 0 && sck == 1) {
                inshift = (inshift << 1) | (unsigned)mosi;
                if (++bitcnt == 8) {
                    feed_byte((unsigned char)(inshift & 0xFF));
                    bitcnt = 0; inshift = 0;
                }
            }
        }
        prev_sck = sck; prev_cs = cs;
    }
};

// ---------------- メイン ----------------
static std::vector<unsigned char> slurp(const char* path) {
    std::vector<unsigned char> v;
    FILE* f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "cannot open %s\n", path); exit(2); }
    int ch;
    while ((ch = fgetc(f)) != EOF) v.push_back((unsigned char)ch);
    fclose(f);
    return v;
}


int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 5) {
        fprintf(stderr, "usage: %s sd|uart fat.img img.bin out.bin\n",
                argv[0]);
        return 2;
    }
    bool uart_mode = strcmp(argv[1], "uart") == 0;
    std::vector<unsigned char> img = slurp(argv[3]);

    SDCard card;
    card.img = slurp(argv[2]);
    card.present = true;

    Vtb_top* top = new Vtb_top;
    auto* dut = top->tb_top->dut;
    top->uart_rx = 1;
    top->sd_miso = 1;

    std::vector<unsigned char> cap;
    long drops = 0;
    long ld_total = 0, ld_lost = 0, ld_first = -1;
    const long BIT = 434;
    int prev_tx = 1;
    long tx_timer = -1;
    int tx_bits = 0;
    unsigned tx_shift = 0;
    auto decode_tx = [&]() {
        int tx = top->uart_tx;
        if (tx_timer < 0) {
            if (prev_tx == 1 && tx == 0) {
                tx_timer = BIT / 2 + BIT;
                tx_bits = 0; tx_shift = 0;
            }
        } else if (--tx_timer == 0) {
            if (tx_bits < 8) {
                tx_shift |= (tx << tx_bits);
                tx_bits++;
                tx_timer = BIT;
            } else {
                tx_timer = -1;
            }
        }
        prev_tx = tx;
    };
    auto tick = [&]() {
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
        card.step(top->sd_cs, top->sd_sck, top->sd_mosi);
        top->sd_miso = card.miso;
        decode_tx();
        if (dut->__PVT__u_sink__DOT__load_we &&
            dut->__PVT__u_cpu__DOT__u_pager__DOT__load_phase) {
            ld_total++;
            unsigned c = dut->__PVT__u_cpu__DOT__u_pager__DOT__lf_cnt;
            if ((long)c > ld_first) ld_first = (long)c;
        }
        if (dut->__PVT__sink_byte_valid) {
            cap.push_back((unsigned char)dut->__PVT__sink_byte_data);
            if (dut->__PVT__u_sink__DOT__state == 3) {
                drops++;
                if (drops <= 5)
                    printf("DROP at stream byte %zu data=%u\n",
                           cap.size() - 1,
                           (unsigned)dut->__PVT__sink_byte_data);
            }
        }
    };
    auto drive = [&](int level, long cycles) {
        for (long i = 0; i < cycles; i++) {
            top->uart_rx = level;
            tick();
        }
    };
    auto send_byte = [&](unsigned char b) {
        drive(0, BIT);
        for (int i = 0; i < 8; i++) drive((b >> i) & 1, BIT);
        drive(1, BIT);
    };

    for (long i = 0; i < 100000; i++) tick();

    if (!uart_mode) {
        long n = 0;
        while (dut->tstate != 4 && n++ < 400000000L) tick();
        printf("SD: tstate=%u after %ld, cap=%zu\n",
               dut->tstate, n, cap.size());
    } else {
        long n = 0;
        while (dut->tstate != 1 && n++ < 400000000L) tick();
        printf("UART: boot phase tstate=%u after %ld\n",
               dut->tstate, n);
        if (dut->tstate != 1) return 1;
        cap.clear();
        for (unsigned char b : img) send_byte(b);
        drive(1, BIT * 12);
        n = 0;
        while (dut->tstate != 4 && n++ < 200000000L) tick();
        printf("UART: tstate=%u after %ld, cap=%zu\n",
               dut->tstate, n, cap.size());
    }

        printf("HDR used=%u S=%u E=%u C=%u D=%u\n",
               dut->__PVT__u_sink__DOT__hdr_used, dut->__PVT__u_sink__DOT__hdr_S,
               dut->__PVT__u_sink__DOT__hdr_E, dut->__PVT__u_sink__DOT__hdr_C,
               dut->__PVT__u_sink__DOT__hdr_D);
    FILE* o = fopen(argv[4], "wb");
    for (unsigned char b : cap) fputc(b, o);
    fclose(o);
    printf("CAP BYTES %zu DROPS %ld LOADCELLS %ld MAXFIFO %ld OVF %u\n",
           cap.size(), drops, ld_total, ld_first,
           (unsigned)dut->__PVT__u_cpu__DOT__u_pager__DOT__load_overflow);
    return 0;
}
