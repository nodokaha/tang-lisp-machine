// tb_monitor.cpp — OS段O3 モニタのRTLテストベンチ。
// 使い方: monitor_tb <monitor.bin> <input.txt> <fat.img>
//                 <out.txt> <imgout.bin> [gap_cycles] [cap_cycles]
//
// tb_chain.cpp のコピーで、入力送信だけを変更したもの:
// input.txt を行単位に分け、各行を送る前に TX 上の
// プロンプト "mon> " を待つ（実機ホストスクリプトの
// 同期方式と同じ）。固定ペーシングだと、コマンド実行中
// （(run fib) のインタプリタ実行など）に届いた次行の
// バイトが UART の1バイト保持レジスタから溢れて消える。
//
// 流れ: (1) SD 起動（SECDIMG.BIN = fib が 55 を出す）→
// UART 狩りへ戻る。(2) monitor.bin を UART 波形で流す。
// (3) プロンプト同期で行を送る。(4) 実行終了（UART 待ち
// 復帰）まで回し、TX とカード最終イメージを書く。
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
    if (argc < 6) {
        fprintf(stderr, "usage: %s chain.bin input.txt fat.img "
                        "out.txt imgout.bin [gap] [cap]\n", argv[0]);
        return 2;
    }
    long gap = argc > 6 ? atol(argv[6]) : 100000;
    long cap = argc > 7 ? atol(argv[7]) : 8000000000L;
    std::vector<unsigned char> chainimg = slurp(argv[1]);
    std::vector<unsigned char> input = slurp(argv[2]);

    SDCard card;
    card.img = slurp(argv[3]);
    card.present = true;

    Vtb_top* top = new Vtb_top;
    auto* dut = top->tb_top->dut;
    top->uart_rx = 1;
    top->sd_miso = 1;

    std::vector<unsigned char> rxout;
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
                rxout.push_back((unsigned char)tx_shift);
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

    auto dump_tx = [&]() {
        FILE* o = fopen(argv[4], "wb");
        for (unsigned char b : rxout) fputc(b, o);
        fclose(o);
    };

    for (long i = 0; i < 100000; i++) tick();

    // (1) SD 起動→実行→UART 狩り (tstate==1) を待つ
    {
        long n = 0;
        while (dut->tstate != 1 && n++ < 400000000L) tick();
        printf("BOOT PHASE DONE AFTER %ld CYCLES (tstate=%u)\n",
               n, dut->tstate);
        if (dut->tstate != 1) return 1;
    }
    // (2) チェーンイメージを UART で流す
    for (unsigned char b : chainimg) send_byte(b);
    printf("IMAGE SENT, TXBYTES SO FAR %zu\n", rxout.size());
    fflush(stdout);
    drive(1, BIT * 12);
    // (3) コマンド行をプロンプト同期で送る
    drive(1, 300000);
    {
        size_t scan = 0;
        auto wait_prompt = [&]() -> bool {
            long n = 0;
            while (n++ < cap) {
                if (n % 100000000L == 0) {
                    printf("WAIT PROMPT %ldM CYCLES, TX %zu BYTES, "
                           "TSTATE %u\n",
                           n / 1000000, rxout.size(), dut->tstate);
                    fflush(stdout);
                }
                if (rxout.size() >= scan + 5) {
                    if (rxout[scan] == 'm' && rxout[scan + 1] == 'o' &&
                        rxout[scan + 2] == 'n' && rxout[scan + 3] == '>' &&
                        rxout[scan + 4] == ' ') {
                        scan += 5;
                        return true;
                    }
                    scan++;
                } else {
                    tick();
                }
            }
            return false;
        };
        size_t pos = 0;
        while (pos < input.size()) {
            if (!wait_prompt()) {
                printf("PROMPT TIMEOUT\n");
                return 1;
            }
            printf("PROMPT FOUND, TX %zu BYTES\n", rxout.size());
            fflush(stdout);
            dump_tx();
            // Settle: the prompt is printed before the reader
            // consumes the previous line's trailing newline;
            // the UART holds one byte, so sending immediately
            // drops the first character (C3b-3 lesson).
            drive(1, 2000000);
            while (pos < input.size()) {
                unsigned char b = input[pos++];
                send_byte(b);
                drive(1, gap);
                if (b == '\n') break;
            }
        }
    }
    // (4) 実行終了（UART 待ちへ復帰）まで回す
    {
        long n = 0;
        while (dut->tstate != 1 && n++ < cap) {
            tick();
            if (n % 100000000L == 0) {
                printf("FINAL WAIT %ldM CYCLES, TX %zu BYTES, "
                       "TSTATE %u TRANS %u\n",
                       n / 1000000, rxout.size(), dut->tstate,
                       dut->cpu_trans);
                fflush(stdout);
                dump_tx();
            }
        }
        printf("CHAIN RUN DONE AFTER %ld CYCLES (tstate=%u)\n",
               n, dut->tstate);
        if (dut->tstate != 1) return 1;
    }
    for (long i = 0; i < 30000; i++) tick();

    printf("TRANS %u\n", dut->cpu_trans);
    FILE* o = fopen(argv[4], "wb");
    for (unsigned char b : rxout) fputc(b, o);
    fclose(o);
    printf("TXBYTES %zu\n", rxout.size());
    FILE* g = fopen(argv[5], "wb");
    for (unsigned char b : card.img) fputc(b, g);
    fclose(g);
    delete top;
    return 0;
}
