// tb_bridge.cpp — SD ブリッジ（sd_bridge.v）のテストベンチ。
// SD カードモデルは tb_sd.cpp から流用し CMD24 を足したもの。
#include "Vtop.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <vector>

static const long BIT = 434;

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
    unsigned wr_lba = 0;
    int wr_state = 0;  // 1=FE待ち 2=データ 3=CRC
    int wr_cnt = 0;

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
        case 24: {
            queue_r1(0x00);
            wr_lba = arg; wr_state = 1; wr_cnt = 0;
            break;
        }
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
        if (wr_state == 1) {
            if (b == 0xFE) { wr_state = 2; wr_cnt = 0; }
            return;
        }
        if (wr_state == 2) {
            size_t base = (size_t)wr_lba * 512;
            if (base + wr_cnt < img.size()) img[base + wr_cnt] = b;
            if (++wr_cnt == 512) { wr_state = 3; wr_cnt = 0; }
            return;
        }
        if (wr_state == 3) {
            if (++wr_cnt == 2) {
                wr_state = 0;
                queue_byte(0x05);
                queue_byte(0x00); queue_byte(0x00);
                queue_byte(0xFF);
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


// ---------------- メイン ----------------
// bridge_tb <img> : 'P' 'I' 'R' sector5 'W' sector5 pattern 'R' sector5
// を UART 波形で流し、応答を検証して PASS/FAIL を出す。
int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    SDCard card;
    card.img.assign(512 * 64, 0);
    for (int i = 0; i < 512; i++) card.img[5 * 512 + i] = (unsigned char)(i * 3 + 1);
    card.present = true;
    Vtop* top = new Vtop;
    top->uart_rx = 1; top->sd_miso = 1;
    std::vector<unsigned char> rxout;
    int prev_tx = 1; long tx_timer = -1; int tx_bits = 0; unsigned tx_shift = 0;
    auto tick = [&]() {
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
        card.step(top->sd_cs, top->sd_sck, top->sd_mosi);
        top->sd_miso = card.miso;
        int tx = top->uart_tx;
        if (tx_timer < 0) {
            if (prev_tx == 1 && tx == 0) { tx_timer = BIT / 2 + BIT; tx_bits = 0; tx_shift = 0; }
        } else if (--tx_timer == 0) {
            if (tx_bits < 8) { tx_shift |= (tx << tx_bits); tx_bits++; tx_timer = BIT; }
            else { rxout.push_back((unsigned char)tx_shift); tx_timer = -1; }
        }
        prev_tx = tx;
    };
    for (long i = 0; i < 100000; i++) tick();
    auto send = [&](unsigned char b) {
        auto drive = [&](int level) {
            for (long i = 0; i < BIT; i++) { top->uart_rx = level; tick(); }
        };
        drive(0);
        for (int i = 0; i < 8; i++) drive((b >> i) & 1);
        drive(1);
    };
    auto wait_rx = [&](size_t n) {
        long cap = 200000000L;
        while (rxout.size() < n && cap-- > 0) tick();
        return rxout.size() >= n;
    };
    bool ok = true;
    send('P');
    ok &= wait_rx(1) && rxout[0] == 'p';
    printf("ping: %c\n", rxout.size() ? rxout[0] : '?');
    rxout.clear();
    send('I');
    ok &= wait_rx(1) && rxout[0] == 'K';
    printf("init: %c\n", rxout.size() ? rxout[0] : '?');
    rxout.clear();
    send('R'); send(0); send(0); send(0); send(5);
    ok &= wait_rx(513) && rxout[512] == 'K';
    for (int i = 0; i < 512 && ok; i++)
        if (rxout[i] != (unsigned char)(i * 3 + 1)) ok = false;
    printf("read5: %s\n", ok ? "ok" : "NG");
    rxout.clear();
    send('W'); send(0); send(0); send(0); send(5);
    for (int i = 0; i < 512; i++) send((unsigned char)(i * 7 + 2));
    ok &= wait_rx(1) && rxout[0] == 'K';
    printf("write5: %c\n", rxout.size() ? rxout[0] : '?');
    rxout.clear();
    send('R'); send(0); send(0); send(0); send(5);
    ok &= wait_rx(513) && rxout[512] == 'K';
    for (int i = 0; i < 512 && ok; i++)
        if (rxout[i] != (unsigned char)(i * 7 + 2)) ok = false;
    printf("readback: %s\n", ok ? "ok" : "NG");
    printf("BRIDGE: %s\n", ok ? "ALL PASS" : "FAIL");
    return ok ? 0 : 1;
}
