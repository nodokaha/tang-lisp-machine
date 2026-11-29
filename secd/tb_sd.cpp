// tb_sd.cpp — secd_top の M2（SD 起動）テストベンチ。
// 使い方: sd_tb <fat.img|NONE> <uart.bin|NONE> <out.txt>
//
// SD カードを SPI バイトレベルで模す（CS/SCK/MOSI を見て
// コマンドを組み立て、MISO にビット列で応答を返す）。
// 対応コマンドは CMD0/8/55/41/58/17。ACMD41 は 3 回目で
// ready を返す。OCR は CCS=1（ブロックアドレス）。
// fat.img が NONE のときはカード無し（MISO=1 固定）。
//
// uart.bin が NONE のとき：SD 起動→実行→STOP で UART 待ちに
// 戻るまで回し、TX を out.txt に書く。
// uart.bin があるとき：UART 狩り（tstate=1）に入るのを待って
// からイメージを UART 波形で流し、実行を待って TX を書く。
// 末尾に TRANS（遷移カウンタ）を標準出力へ出す。
#include "Vtb_top.h"
#include "Vtb_top_tb_top.h"
// top のパラメータで dut のクラス名が変わる（__P0 付き／なし）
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

// ---------------- SD カードモデル ----------------
// MISO のビット提示：立ち下がりで「次のビット」に進む。応答
// バイト列はコマンド受信完了（立ち上がり）でキューに入るが、
// 提示が始まるのは次の立ち下がりで先頭バイトをロードして
// から。これで応答がバイト境界に合う（実カードの NCR と同じ）。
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

// ---------------- メイン ----------------
int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 4) {
        fprintf(stderr, "usage: %s fat.img|NONE uart.bin|NONE out.txt\n",
                argv[0]);
        return 2;
    }
    SDCard card;
    if (strcmp(argv[1], "NONE") != 0) {
        FILE* f = fopen(argv[1], "rb");
        if (!f) { fprintf(stderr, "cannot open %s\n", argv[1]); return 2; }
        int ch;
        while ((ch = fgetc(f)) != EOF) card.img.push_back((unsigned char)ch);
        fclose(f);
        card.present = true;
    }
    std::vector<unsigned char> uartimg;
    bool use_uart = strcmp(argv[2], "NONE") != 0;
    if (use_uart) {
        FILE* f = fopen(argv[2], "rb");
        if (!f) { fprintf(stderr, "cannot open %s\n", argv[2]); return 2; }
        int ch;
        while ((ch = fgetc(f)) != EOF) uartimg.push_back((unsigned char)ch);
        fclose(f);
    }

    Vtb_top* top = new Vtb_top;
    // パラメータで生成クラス名が変わるので型は推論させる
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

    // 電源投入リセット
    for (long i = 0; i < 100000; i++) tick();

    if (!use_uart) {
        // SD 起動→実行（tstate=4）→停止して UART 待ち（1）へ
        bool saw_run = false;
        long cap = 300000000L, n = 0;
        while (n++ < cap) {
            tick();
            unsigned st = dut->tstate;
            if (st == 4) saw_run = true;
            if (saw_run && st == 1) break;
        }
        // 最後の PRINT 文字のフレーム送信完了まで待つ
        for (long i = 0; i < 30000; i++) tick();
        printf("SAW_RUN %d CYCLES %ld\n", saw_run ? 1 : 0, n);
    } else {
        // フォールバック（tstate=1）を待つ
        long cap = 200000000L, n = 0;
        while (dut->tstate != 1 && n++ < cap) tick();
        if (dut->tstate != 1) {
            fprintf(stderr, "never fell back to UART (tstate=%u)\n",
                    dut->tstate);
            return 1;
        }
        printf("FELL BACK AFTER %ld CYCLES\n", n);
        auto drive = [&](int level, long cycles) {
            for (long i = 0; i < cycles; i++) {
                top->uart_rx = level;
                tick();
            }
        };
        for (unsigned char b : uartimg) {
            drive(0, BIT);
            for (int i = 0; i < 8; i++) drive((b >> i) & 1, BIT);
            drive(1, BIT);
        }
        drive(1, BIT * 12);
        // 実行が終わって UART 待ち（tstate=1）に戻るまで待つ。
        // M4 ではページ充填でサイクル数が大きく伸びるため、
        // 固定待ちでなく状態ポーリングにする。
        {
            long cap2 = 8000000000L, n2 = 0;
            while (dut->tstate != 1 && n2++ < cap2) tick();
            printf("UART RUN DONE AFTER %ld CYCLES (tstate=%u)\n",
                   n2, dut->tstate);
        }
        // 最後の PRINT 文字のフレーム送信完了まで待つ
        for (long i = 0; i < 30000; i++) tick();
    }

    printf("TRANS %u\n", dut->cpu_trans);
    FILE* o = fopen(argv[3], "wb");
    for (unsigned char b : rxout) fputc(b, o);
    fclose(o);
    printf("TXBYTES %zu\n", rxout.size());
    delete top;
    return 0;
}
