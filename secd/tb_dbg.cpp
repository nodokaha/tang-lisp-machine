// tb_dbg.cpp — sd_boot の状態遷移トレース用（SD モデルは tb_sd.cpp と同じ）
#include "Vtop.h"
#include "Vtop_top.h"
#include "Vtop_sd_boot.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <vector>

struct SDCard {
    std::vector<unsigned char> img;
    bool present = false;
    int miso = 1;
    int prev_sck = 0, prev_cs = 1;
    // 受信側
    int bitcnt = 0;
    unsigned inshift = 0;
    bool hunting = true;
    unsigned char cmdbuf[6];
    int cmdlen = 0;
    // 送信側（バイトキュー＋提示中バイトのビット位置）
    std::deque<unsigned char> outq;
    unsigned char cur_byte = 0xFF;
    int bitpos = 8;               // 8 = 提示中バイトなし
    int acmd41_count = 0;
    bool ready = false;

    void queue_byte(unsigned char b) { outq.push_back(b); }
    void queue_r1(unsigned char r1) {
        queue_byte(0xFF);   // NCR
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
        default:
            queue_r1(0x05);
            break;
        }
    }
    void feed_byte(unsigned char b) {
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
    // 毎サイクル、DUT のピンを見て 1 歩進める
    void step(int cs, int sck, int mosi) {
        if (!present) { miso = 1; prev_sck = sck; prev_cs = cs; return; }
        if (cs == 1) {
            bitcnt = 0; inshift = 0; hunting = true; cmdlen = 0;
            outq.clear(); bitpos = 8;
            miso = 1;
        } else {
            if (prev_sck == 1 && sck == 0) {
                // 立ち下がり：次のビットへ進む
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
                // 立ち上がり：MOSI を取り込む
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

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    SDCard card;
    FILE* f = fopen(argv[1], "rb");
    int ch;
    while ((ch = fgetc(f)) != EOF) card.img.push_back((unsigned char)ch);
    fclose(f);
    card.present = true;
    long cap = argc > 2 ? atol(argv[2]) : 20000000L;

    Vtop* top = new Vtop;
    top->uart_rx = 1;
    top->sd_miso = 1;
    auto tick = [&]() {
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
        card.step(top->sd_cs, top->sd_sck, top->sd_mosi);
        top->sd_miso = card.miso;
    };
    int last_bs = -1, last_ts = -1;
    for (long i = 0; i < cap; i++) {
        tick();
        int bs = top->top->u_boot->state;
        int ts = top->top->tstate;
        if (bs != last_bs || ts != last_ts) {
            printf("cyc %ld tstate %d boot %d\n", i, ts, bs);
            last_bs = bs; last_ts = ts;
        }
        if (ts == 4) { printf("RUNNING at %ld\n", i); break; }
    }
    printf("final tstate %d boot %d trans %u\n",
           top->top->tstate, top->top->u_boot->state, top->top->cpu_trans);
    delete top;
    return 0;
}
