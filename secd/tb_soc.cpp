// tb_soc.cpp — secd_top の UART 越し end-to-end テストベンチ。
// 使い方: soc_tb <image.bin> <out.txt>
// M2 以降は電源投入時にまず SD 起動を試す。ここでは SD カード
// 無し（sd_miso はプルアップ相当で 1 固定）を模し、ブート失敗
// →UART 転送待ち（tstate=1）へのフォールバックを確認してから
// .bin を 115200 8N1 の波形で uart_rx に流し、uart_tx の
// バイト列を out.txt に書く。壊れたイメージでは '!' が返るはず。
#include "Vtop.h"
#include "Vtop_top.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <vector>

static const long BIT = 434;  // 50MHz / 115200

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 3) {
        fprintf(stderr, "usage: %s image.bin out.txt\n", argv[0]);
        return 2;
    }
    FILE* f = fopen(argv[1], "rb");
    if (!f) {
        fprintf(stderr, "cannot open %s\n", argv[1]);
        return 2;
    }
    std::vector<unsigned char> img;
    int ch;
    while ((ch = fgetc(f)) != EOF) img.push_back((unsigned char)ch);
    fclose(f);

    Vtop* top = new Vtop;
    top->uart_rx = 1;
    top->sd_miso = 1;   // カード無し：B11 はプルアップで 1
    auto tick = [&]() {
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
    };
    // 電源投入リセット（2^16 サイクル）の完了を待つ
    for (long i = 0; i < 100000; i++) tick();
    // SD ブート失敗→UART 狩り（tstate=1）に入るまで待つ
    long waited = 0;
    while (top->top->tstate != 1 && waited < 80000000L) {
        tick();
        waited++;
    }
    if (top->top->tstate != 1) {
        fprintf(stderr, "top never reached UART wait (tstate=%u)\n",
                top->top->tstate);
        return 1;
    }
    printf("FELL BACK TO UART AFTER %ld CYCLES\n", waited);

    // TX デコーダ：立ち下がりを検出して 8 ビット取り込む
    std::vector<unsigned char> rxout;
    int prev_tx = 1;
    long tx_timer = -1;
    int tx_bits = 0;
    unsigned tx_shift = 0;
    auto drive = [&](int level, long cycles) {
        for (long i = 0; i < cycles; i++) {
            top->uart_rx = level;
            tick();
            int tx = top->uart_tx;
            if (tx_timer < 0) {
                if (prev_tx == 1 && tx == 0) {
                    tx_timer = BIT / 2 + BIT;  // 中央＋1 ビット目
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
        }
    };

    for (unsigned char b : img) {
        drive(0, BIT);                          // スタート
        for (int i = 0; i < 8; i++)
            drive((b >> i) & 1, BIT);           // データ LSB first
        drive(1, BIT);                          // ストップ
    }
    // 実行と PRINT 返送を待つ
    drive(1, 3000000);

    FILE* o = fopen(argv[2], "wb");
    for (unsigned char b : rxout) fputc(b, o);
    fclose(o);
    printf("TXBYTES %zu\n", rxout.size());
    delete top;
    return 0;
}
