// tb_soc.cpp — secd_top の UART 越し end-to-end テストベンチ。
// 使い方: soc_tb <image.bin> <out.txt>
// M2 以降は電源投入時にまず SD 起動を試す。ここでは SD カード
// 無し（sd_miso はプルアップ相当で 1 固定）を模し、ブート失敗
// →UART 転送待ち（tstate=1）へのフォールバックを確認してから
// .bin を 115200 8N1 の波形で uart_rx に流し、uart_tx の
// バイト列を out.txt に書く。壊れたイメージでは '!' が返るはず。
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
#include <vector>

static const long BIT = 434;  // 50MHz / 115200

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 4) {
        fprintf(stderr, "usage: %s image.bin input.txt out.txt\n",
                argv[0]);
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
    std::vector<unsigned char> inp;
    {
        FILE* g = fopen(argv[2], "rb");
        if (!g) {
            fprintf(stderr, "cannot open %s\n", argv[2]);
            return 2;
        }
        int c2;
        while ((c2 = fgetc(g)) != EOF) inp.push_back((unsigned char)c2);
        fclose(g);
    }

    Vtb_top* top = new Vtb_top;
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
    while (top->tb_top->dut->tstate != 1 && waited < 80000000L) {
        tick();
        waited++;
    }
    if (top->tb_top->dut->tstate != 1) {
        fprintf(stderr, "top never reached UART wait (tstate=%u)\n",
                top->tb_top->dut->tstate);
        return 1;
    }
    printf("FELL BACK TO UART AFTER %ld CYCLES\n", waited);

    // TX デコーダ：立ち下がりを検出して 8 ビット取り込む
    std::vector<unsigned char> rxout;
    int prev_tx = 1;
    long tx_timer = -1;
    int tx_bits = 0;
    unsigned tx_shift = 0;
    std::vector<unsigned char> latched;
    int prev_rv = 0;
    auto drive = [&](int level, long cycles) {
        for (long i = 0; i < cycles; i++) {
            top->uart_rx = level;
            tick();
            int rv = top->tb_top->dut->__PVT__u_uart__DOT__rx_valid;
            if (rv && !prev_rv)
                latched.push_back(
                    top->tb_top->dut->__PVT__u_uart__DOT__rx_data);
            prev_rv = rv;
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
    // CPU が起動して GETCHAR で待つまで少し置き、入力バイト列を
    // 同じ波形で流す（C3b のエコーテスト用）。
    drive(1, 300000);
    // 入力バイト間ギャップ（任意、第4引数）。受信は1バイト
    // 保持で FIFO が無いので、読み手が遅いプログラムでは
    // 送信側がペーシングする前提を TB でも模す。
    long gap = (argc > 4) ? atol(argv[4]) : 0;
    // 入力中の 0x01 は「応答待ちマーカー」：送信せず、REPL が
    // 1 式分の応答（末尾の改行）を返すまで待つ。対話型の
    // ペーシング（応答を見てから次の式を送る）を模す。
    auto nl_count = [&]() {
        long n = 0;
        for (unsigned char c : rxout) if (c == '\n') n++;
        return n;
    };
    for (unsigned char b : inp) {
        if (b == 0x01) {
            long before = nl_count();
            long w = 0;
            while (nl_count() == before && w < 80000000L) {
                drive(1, 1000);
                w += 1000;
            }
            // 応答の改行は、前式の末尾空白が読み捨てられる前に
            // 出ることがある。リーダが次の式の頭に戻るまで少し
            // 待ってから送る（1 バイト保持の UART で先頭バイトを
            // 落とさないため。人間の手打ちでは自然に起きる間）。
            drive(1, 300000);
            continue;
        }
        drive(0, BIT);
        for (int i = 0; i < 8; i++)
            drive((b >> i) & 1, BIT);
        drive(1, BIT);
        if (gap) drive(1, gap);
    }
    // 実行と PRINT 返送を待つ
    // 最終キャプチャ長（任意、第5引数）。解釈系 REPL の
    // ように1式の評価が長いプログラムでは窓を広げる。
    long tail = (argc > 5) ? atol(argv[5]) : 3000000;
    drive(1, tail);

    fprintf(stderr, "LATCHED %zu: ", latched.size());
    for (unsigned char b : latched)
        fprintf(stderr, "%c", (b >= 32 && b < 127) ? b : '.');
    fprintf(stderr, "\n");
    FILE* o = fopen(argv[3], "wb");
    for (unsigned char b : rxout) fputc(b, o);
    fclose(o);
    printf("TXBYTES %zu\n", rxout.size());
    delete top;
    return 0;
}
