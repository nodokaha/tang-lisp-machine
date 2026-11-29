// tb_lcd.cpp -- lcd_top の Verilator テストベンチ
//
// スロット A の SPI 波形をデコードし、(D/C, バイト) の列が
//   初期化コマンド列 → CASET → RASET → RAMWR → 153,600 バイトの
//   カラーバーパターン
// と完全一致することを確認する。あわせてスロット A/B のピンが
// 全サイクル同一であることも確認する。
// 遅延は CYCLES_PER_MS=10 で短縮してある（バイト列には影響しない）。

#include "Vtop.h"
#include "verilated.h"

#include <cstdint>
#include <cstdio>
#include <utility>
#include <vector>

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    Vtop* t = new Vtop;

    // ---------------- 期待バイト列の構築 ----------------
    std::vector<std::pair<int, int>> exp;
    auto C = [&](int b) { exp.push_back({0, b}); };  // コマンド
    auto D = [&](int b) { exp.push_back({1, b}); };  // データ
    C(0x01);                                          // SWRESET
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
    C(0x36); D(0x48);                                 // MADCTL
    C(0x3A); D(0x55);                                 // COLMOD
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
    C(0x11);                                          // SLPOUT
    C(0x29);                                          // DISPON
    C(0x2A); D(0x00); D(0x00); D(0x00); D(0xEF);      // CASET 0..239
    C(0x2B); D(0x00); D(0x00); D(0x01); D(0x3F);      // RASET 0..319
    C(0x2C);                                          // RAMWR
    const uint16_t lut[8] = {0xFFFF, 0xFFE0, 0x07FF, 0x07E0,
                             0xF81F, 0xF800, 0x001F, 0x0000};
    const size_t ramwr_pos = exp.size() - 1;          // RAMWR の位置
    for (int p = 0; p < 240 * 320; p++) {
        int x = p % 240;
        uint16_t c = lut[x / 30];
        D((c >> 8) & 0xFF);
        D(c & 0xFF);
    }

    // ---------------- DUT 駆動 ----------------
    std::vector<std::pair<int, int>> rx;
    long ab_mismatch = 0;
    int prev_sclk = 0;
    int bitcnt = 0;
    int curdc = 0;
    uint8_t cur = 0;

    t->rst = 1;   // top 内で resetn = ~rst なので、これがリセット assertion
    t->clk = 0;
    auto tick = [&]() {
        t->clk = 0; t->eval();
        t->clk = 1; t->eval();
    };
    for (int i = 0; i < 10; i++) tick();
    t->rst = 0;

    const long MAXC = 20000000;
    long cycles = 0;
    while (cycles < MAXC && rx.size() < exp.size()) {
        tick();
        cycles++;
        if (t->cs_a != t->cs_b || t->mosi_a != t->mosi_b ||
            t->dc_a != t->dc_b || t->clk_a != t->clk_b) {
            ab_mismatch++;
        }
        int sclk = t->clk_a;
        if (!t->cs_a && sclk && !prev_sclk) {
            if (bitcnt == 0) curdc = t->dc_a;
            cur = (uint8_t)((cur << 1) | (t->mosi_a & 1));
            if (++bitcnt == 8) {
                rx.push_back({curdc, cur});
                bitcnt = 0;
                cur = 0;
            }
        }
        prev_sclk = sclk;
    }

    // ---------------- 判定 ----------------
    printf("cycles simulated : %ld\n", cycles);
    printf("expected bytes   : %zu\n", exp.size());
    printf("received bytes   : %zu\n", rx.size());
    printf("A/B pin mismatch : %ld cycles\n", ab_mismatch);

    bool ok = true;
    if (rx.size() != exp.size()) {
        printf("FAIL: byte count mismatch (FSM deadlock or truncation)\n");
        ok = false;
    } else {
        for (size_t i = 0; i < exp.size(); i++) {
            if (rx[i] != exp[i]) {
                printf("FAIL: first mismatch at byte %zu: got (dc=%d, %02X), "
                       "expected (dc=%d, %02X)\n",
                       i, rx[i].first, rx[i].second, exp[i].first,
                       exp[i].second);
                ok = false;
                break;
            }
        }
    }
    // RAMWR 以後のデータバイト数の明示チェック
    if (rx.size() > ramwr_pos) {
        size_t data_bytes = rx.size() - ramwr_pos - 1;
        printf("RAMWR data bytes : %zu (expect 153600)\n", data_bytes);
        if (data_bytes != 153600) ok = false;
    } else {
        printf("FAIL: RAMWR never reached\n");
        ok = false;
    }

    printf("%s\n", ok ? "TB PASS" : "TB FAIL");
    delete t;
    return ok ? 0 : 1;
}
