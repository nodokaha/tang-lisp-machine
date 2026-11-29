// tb_main.cpp — secd_cpu の Verilator テストベンチ（M4 対応）。
// 使い方: secd_tb <image.hex>
// 出力: TRANS / SVAL / PRINT / CYCLES / ERR / HALTED / GC_COUNT /
//       GC_FREED / FAULTS / EVICT / WB / LOAD_OVF の各行。
//
// SDRAM はワードレベルのビヘイビアモデル（64MB の配列＋固定
// レイテンシ）で模す。ロードはページャの load_busy ハンドシェイク
// に従う（1 セル書くたびに busy が落ちるまで待つ）。
#include "Vsecd_cpu.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

static std::vector<unsigned short> sdram;   // 32M ワード = 64MB

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 2) {
        fprintf(stderr, "usage: %s image.hex\n", argv[0]);
        return 2;
    }
    FILE* f = fopen(argv[1], "r");
    if (!f) {
        fprintf(stderr, "cannot open %s\n", argv[1]);
        return 2;
    }
    unsigned S, E, C, D, HP, USED;
    if (fscanf(f, "%x %x %x %x %x %x", &S, &E, &C, &D, &HP, &USED) != 6) {
        fprintf(stderr, "bad image header\n");
        return 2;
    }

    sdram.assign(1u << 25, 0);
    Vsecd_cpu* top = new Vsecd_cpu;

    // ---- SDRAM ワードモデル（tick の前に呼ぶ） ----
    int sd_cnt = 0;                 // >0: 完了までの残りサイクル
    bool sd_wr = false;
    unsigned sd_addr = 0;
    unsigned short sd_wd = 0;
    auto sd_step = [&]() {
        top->sd_cmd_accept = 0;
        top->sd_cmd_done = 0;
        if (sd_cnt == 0) {
            if (top->sd_cmd_valid) {
                sd_wr = top->sd_cmd_wr;
                sd_addr = top->sd_cmd_addr;
                sd_wd = (unsigned short)top->sd_cmd_wdata;
                sd_cnt = sd_wr ? 6 : 8;
                top->sd_cmd_accept = 1;
            }
        } else if (--sd_cnt == 0) {
            if (sd_wr) sdram[sd_addr] = sd_wd;
            else top->sd_rd_data = sdram[sd_addr];
            top->sd_cmd_done = 1;
        }
    };
    auto tick = [&]() {
        sd_step();
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
    };

    top->rst = 1;
    top->pg_reset = 1;
    top->load_we = 0; top->start = 0; top->print_ready = 1;
    top->sd_init_done = 1;
    top->sd_cmd_accept = 0; top->sd_cmd_done = 0; top->sd_rd_data = 0;
    for (int i = 0; i < 4; i++) tick();
    top->rst = 0;
    for (int i = 0; i < 2; i++) tick();
    top->pg_reset = 0;
    // ページ表クリア（4096 サイクル）の完了を待つ
    {
        long guard = 0;
        while (top->load_busy && guard++ < 1000000) tick();
        if (top->load_busy) { fprintf(stderr, "load_busy stuck\n"); return 1; }
    }
    for (unsigned i = 0; i < USED; i++) {
        unsigned car, cdr;
        if (fscanf(f, "%x %x", &car, &cdr) != 2) {
            fprintf(stderr, "bad image cell %u\n", i);
            return 2;
        }
        top->load_idx = i;
        top->load_car = car;
        top->load_cdr = cdr;
        top->load_we = 1;
        tick();
        top->load_we = 0;
        long guard = 0;
        while (top->load_busy && guard++ < 1000000) tick();
        if (top->load_busy) { fprintf(stderr, "load_busy stuck at %u\n", i); return 1; }
    }
    fclose(f);

    top->in_S = S; top->in_E = E; top->in_C = C; top->in_D = D;
    top->in_HP = HP;
    top->start = 1;
    tick();
    top->start = 0;

    std::string printed;
    long long cycles = 0;
    const long long CAP = 30000000000LL;   // M4：大規模テストは数十億サイクル級
    top->dbg_idx = 0;
    while (!top->halted && cycles < CAP) {
        tick();
        cycles++;
        if (top->print_valid && top->print_ready)
            printed += static_cast<char>(top->print_char);
    }
    // 結果は S の先頭（car(S)）。デバッグ読みで取る（ページャの
    // 解決を待つため多めに回す）。
    unsigned result_val = 0;
    if (top->reg_S != 0) {
        top->dbg_idx = top->reg_S >> 3;
        // ページャの解決（最悪でページ充填 ~2,200 サイクル）を待つ
        for (int i = 0; i < 3000; i++) tick();
        result_val = top->dbg_car;
    }
    printf("TRANS %u\n", top->trans_count);
    printf("SVAL %08x\n", result_val);
    printf("PRINT %s\n", printed.c_str());
    printf("CYCLES %lld\n", cycles);
    printf("ERR %u\n", top->err ? 1u : 0u);
    printf("HALTED %u\n", top->halted ? 1u : 0u);
    printf("GC_COUNT %u\n", top->gc_count);
    printf("GC_FREED %u\n", top->gc_freed);
    printf("FAULTS %u\n", top->fault_count);
    printf("EVICT %u\n", top->evict_count);
    printf("WB %u\n", top->wb_count);
    printf("LOAD_OVF %u\n", top->load_overflow ? 1u : 0u);
    delete top;
    return 0;
}
