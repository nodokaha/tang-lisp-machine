// tb_text.cpp -- lcd_text_top の Verilator テストベンチ
//
// 検証内容:
//   1. 初期化バイト列が ../lcd/ili9341.v の実績列と一致すること
//      (唯一の意図的差分: MADCTL データ 0x08 → 0x28)。
//   2. 起動スプラッシュの RAMWR ペイロード (153,600B) が
//      golden_splash.bin (gen_assets.py の Python ゴールデン) と一致。
//   3. UART で SCREEN-PROTOCOL フレーム (frame.txt) を送った後の
//      クリーンな 1 フレームが golden_frame.bin と一致。
//   4. 各描画の CASET/RASET ウィンドウ (0..319 / 0..239) を確認。
//
// 遅延短縮: CYCLES_PER_MS=2, UART_DIV=20 でビルドする (run_sim.sh)。

#include "Vtop.h"
#include "verilated.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <string>
#include <utility>
#include <vector>

static const int UART_DIV_TB = 20;
static const size_t PAYLOAD_LEN = 153600;

static std::vector<uint8_t> read_file(const char* path) {
    FILE* f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "cannot open %s\n", path); exit(2); }
    std::vector<uint8_t> v;
    uint8_t buf[8192];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) > 0) v.insert(v.end(), buf, buf + n);
    fclose(f);
    return v;
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    Vtop* t = new Vtop;

    // ---------------- 期待する初期化列 ----------------
    std::vector<std::pair<int,int>> exp_init;
    auto C = [&](int b){ exp_init.push_back({0,b}); };
    auto D = [&](int b){ exp_init.push_back({1,b}); };
    C(0x01);
    C(0xEF); D(0x03); D(0x80); D(0x02);
    C(0xCF); D(0x00); D(0xC1); D(0x30);
    C(0xED); D(0x64); D(0x03); D(0x12); D(0x81);
    C(0xE8); D(0x85); D(0x00); D(0x78);
    C(0xCB); D(0x39); D(0x2C); D(0x00); D(0x34); D(0x02);
    C(0xF7); D(0x20);
    C(0xEA); D(0x00); D(0x00);
    C(0xC0); D(0x23);
    C(0xC1); D(0x10);
    C(0xC5); D(0x3E); D(0x28);
    C(0xC7); D(0x86);
    C(0x36); D(0x28);                       // MADCTL: MV|BGR (実績版は 0x08)
    C(0x3A); D(0x55);
    C(0xB1); D(0x00); D(0x18);
    C(0xB6); D(0x08); D(0x82); D(0x27);
    C(0xF2); D(0x00);
    C(0x26); D(0x01);
    C(0xE0); D(0x0F); D(0x31); D(0x2B); D(0x0C); D(0x0E); D(0x08); D(0x4E);
             D(0xF1); D(0x37); D(0x07); D(0x10); D(0x03); D(0x0E); D(0x09);
             D(0x00);
    C(0xE1); D(0x00); D(0x0E); D(0x14); D(0x03); D(0x11); D(0x07); D(0x31);
             D(0xC1); D(0x48); D(0x08); D(0x0F); D(0x0C); D(0x31); D(0x36);
             D(0x0F);
    C(0x11);
    C(0x29);

    std::vector<uint8_t> golden_splash = read_file("golden_splash.bin");
    std::vector<uint8_t> golden_frame  = read_file("golden_frame.bin");
    std::vector<uint8_t> frame         = read_file("frame.txt");
    if (golden_splash.size() != PAYLOAD_LEN || golden_frame.size() != PAYLOAD_LEN) {
        printf("FAIL: golden size mismatch\n");
        return 1;
    }

    // ---------------- DUT 駆動と SPI デコード ----------------
    long cycles = 0;
    int prev_sclk = 0, bitcnt = 0, curdc = 0;
    uint8_t cur = 0;

    bool ok = true;
    size_t init_idx = 0;
    bool init_done = false;
    bool window_err = false;

    // 描画セグメントの状態機械
    enum Seg { SEG_INIT, SEG_CASET, SEG_CASET_D, SEG_RASET, SEG_RASET_D,
               SEG_RAMWR, SEG_PAYLOAD } seg = SEG_INIT;
    int seg_data_left = 0;
    const uint8_t caset_exp[4] = {0x00, 0x00, 0x01, 0x3F};
    const uint8_t raset_exp[4] = {0x00, 0x00, 0x00, 0xEF};
    int seg_data_idx = 0;

    std::vector<uint8_t> payload;
    long payload_start = -1;     // RAMWR がデコードされたサイクル
    long frame_sent_cycle = -1;  // UART フレーム送信完了サイクル

    bool splash_checked = false, frame_checked = false;
    int payload_count = 0;

    auto compare_payload = [&](const std::vector<uint8_t>& got,
                               const std::vector<uint8_t>& want,
                               const char* name) {
        if (got.size() != want.size()) {
            printf("FAIL: %s payload size %zu != %zu\n", name, got.size(), want.size());
            ok = false; return;
        }
        for (size_t i = 0; i < want.size(); i++) {
            if (got[i] != want[i]) {
                size_t px = i / 2;
                printf("FAIL: %s first mismatch at byte %zu (pixel %zu: x=%zu y=%zu, %s byte): got %02X want %02X\n",
                       name, i, px, px % 320, px / 320, (i % 2 == 0) ? "hi" : "lo",
                       got[i], want[i]);
                ok = false; return;
            }
        }
        printf("OK: %s payload matches golden (%zu bytes)\n", name, want.size());
    };

    std::function<void(int,int)> on_byte = [&](int dc, int b) {
        switch (seg) {
        case SEG_INIT:
            if (dc == 0 && b == 0x2A) {
                if (init_idx != exp_init.size()) {
                    printf("FAIL: init sequence ended early at %zu/%zu bytes\n",
                           init_idx, exp_init.size());
                    ok = false;
                } else {
                    printf("OK: init sequence matches proven ili9341.v (MADCTL=0x28)\n");
                }
                init_done = true;
                seg = SEG_CASET_D; seg_data_idx = 0;
            } else {
                if (init_idx >= exp_init.size() ||
                    exp_init[init_idx].first != dc || exp_init[init_idx].second != b) {
                    printf("FAIL: init mismatch at %zu: got (dc=%d,%02X)\n",
                           init_idx, dc, b);
                    ok = false;
                    seg = SEG_CASET;  // 以後の判定を続けるため進める
                } else {
                    init_idx++;
                }
            }
            break;
        case SEG_CASET:
            if (dc == 0 && b == 0x2A) { seg = SEG_CASET_D; seg_data_idx = 0; }
            break;
        case SEG_CASET_D:
            if (dc != 1 || b != caset_exp[seg_data_idx]) window_err = true;
            if (++seg_data_idx == 4) seg = SEG_RASET;
            break;
        case SEG_RASET:
            if (dc == 0 && b == 0x2B) { seg = SEG_RASET_D; seg_data_idx = 0; }
            else window_err = true;
            break;
        case SEG_RASET_D:
            if (dc != 1 || b != raset_exp[seg_data_idx]) window_err = true;
            if (++seg_data_idx == 4) seg = SEG_RAMWR;
            break;
        case SEG_RAMWR:
            if (dc == 0 && b == 0x2C) {
                seg = SEG_PAYLOAD;
                payload.clear();
                payload_start = cycles;
            } else window_err = true;
            break;
        case SEG_PAYLOAD:
            if (dc != 1) { window_err = true; break; }
            payload.push_back((uint8_t)b);
            if (payload.size() == PAYLOAD_LEN) {
                payload_count++;
                if (!splash_checked) {
                    compare_payload(payload, golden_splash, "splash");
                    splash_checked = true;
                } else if (frame_sent_cycle >= 0 && payload_start > frame_sent_cycle
                           && !frame_checked) {
                    compare_payload(payload, golden_frame, "frame");
                    frame_checked = true;
                }
                seg = SEG_CASET;
            }
            break;
        }
    };

    t->uart_rx = 1;
    t->clk = 0;
    auto tick = [&]() {
        t->clk = 0; t->eval();
        t->clk = 1; t->eval();
        cycles++;
        int sclk = t->sclk;
        if (!t->cs && sclk && !prev_sclk) {
            if (bitcnt == 0) curdc = t->dc;
            cur = (uint8_t)((cur << 1) | (t->mosi & 1));
            if (++bitcnt == 8) {
                on_byte(curdc, cur);
                bitcnt = 0; cur = 0;
            }
        }
        prev_sclk = sclk;
    };

    auto send_byte = [&](uint8_t b) {
        t->uart_rx = 0;
        for (int i = 0; i < UART_DIV_TB; i++) tick();
        for (int i = 0; i < 8; i++) {
            t->uart_rx = (b >> i) & 1;
            for (int k = 0; k < UART_DIV_TB; k++) tick();
        }
        t->uart_rx = 1;
        for (int i = 0; i < UART_DIV_TB; i++) tick();
    };

    const long MAXC = 40000000;
    // フェーズ 1: スプラッシュ描画の完了を待つ
    while (cycles < MAXC && !splash_checked) tick();
    if (!splash_checked) { printf("FAIL: splash render never completed\n"); ok = false; }
    // フェーズ 2: フレーム送信
    if (ok) {
        for (uint8_t b : frame) send_byte(b);
        frame_sent_cycle = cycles;
        printf("frame sent at cycle %ld (%zu bytes)\n", cycles, frame.size());
        // フェーズ 3: クリーンなフレーム描画を待つ
        while (cycles < MAXC && !frame_checked) tick();
        if (!frame_checked) { printf("FAIL: frame render never completed\n"); ok = false; }
    }

    printf("cycles simulated : %ld\n", cycles);
    printf("payloads seen    : %d\n", payload_count);
    if (!init_done)  { printf("FAIL: init never finished\n"); ok = false; }
    if (window_err)  { printf("FAIL: CASET/RASET window mismatch\n"); ok = false; }
    printf("%s\n", ok ? "TB PASS" : "TB FAIL");
    delete t;
    return ok ? 0 : 1;
}
