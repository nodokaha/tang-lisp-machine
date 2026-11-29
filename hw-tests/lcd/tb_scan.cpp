// tb_scan.cpp -- lcd_scan_top の候補切替とデマルチプレクサの検証
// 各候補ウィンドウで「その候補の CS ボールだけが Low になり、
// CLK ボールがトグルする」ことを確認する。
#include "Vtop.h"
#include "verilated.h"
#include <cstdio>
#include <cstring>

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    Vtop* t = new Vtop;

    // ポート参照テーブル: [名前, 現在値ポインタ]
    struct P { const char* name; const vluint8_t* v; };
    // CS 候補ボール (候補順) と CLK 候補ボール
    // 候補: 0:J5a CS=A11 CLK=L5 / 1:J5b CS=A10 CLK=K5 / 2:J6b CS=G5 CLK=J5
    //       3:J5a' CS=A11 CLK=L5 / 4:J5b' CS=A10 CLK=K5
    auto get = [&](const char* n) -> const vluint8_t* {
        if (!strcmp(n, "b_a11")) return &t->b_a11;
        if (!strcmp(n, "b_e11")) return &t->b_e11;
        if (!strcmp(n, "b_l5"))  return &t->b_l5;
        if (!strcmp(n, "b_l11")) return &t->b_l11;
        if (!strcmp(n, "b_a10")) return &t->b_a10;
        if (!strcmp(n, "b_e10")) return &t->b_e10;
        if (!strcmp(n, "b_k5"))  return &t->b_k5;
        if (!strcmp(n, "b_k11")) return &t->b_k11;
        if (!strcmp(n, "b_g5"))  return &t->b_g5;
        if (!strcmp(n, "b_g8"))  return &t->b_g8;
        if (!strcmp(n, "b_j5"))  return &t->b_j5;
        return &t->b_h7;
    };
    const char* cs_names[5]  = {"b_a11", "b_a10", "b_g5", "b_a11", "b_a10"};
    const char* clk_names[5] = {"b_l5",  "b_k5",  "b_j5", "b_l5",  "b_k5"};
    const char* all_cs[3]    = {"b_a11", "b_a10", "b_g5"};

    const int STEP = 40000;             // build 時に与えた STEP_CYCLES と一致
    const int TOTAL = STEP * 5;         // ちょうど 5 候補分 (余分に回すと候補 0 に巻き戻って誤検出する)
    int cs_low[5] = {0, 0, 0, 0, 0};    // 候補ウィンドウ内で自 CS が Low になった回数
    int clk_tgl[5] = {0, 0, 0, 0, 0};   // 自 CLK のトグル回数
    int foreign[5] = {0, 0, 0, 0, 0};   // 他候補の CS が Low になった回数
    vluint8_t prev_clk[5] = {0, 0, 0, 0, 0};

    t->clk = 0;
    for (int cyc = 0; cyc < TOTAL * 2; cyc++) {
        t->clk = !t->clk;
        t->eval();
        if (!t->clk) continue;
        int step_idx = (cyc / 2) / STEP;
        if (step_idx > 4) step_idx = 4;
        // 自候補の CS / CLK
        if (*get(cs_names[step_idx]) == 0) cs_low[step_idx]++;
        vluint8_t cv = *get(clk_names[step_idx]);
        if (cv != prev_clk[step_idx]) { clk_tgl[step_idx]++; prev_clk[step_idx] = cv; }
        // 他候補の CS が落ちていないか
        for (int j = 0; j < 3; j++) {
            if (strcmp(all_cs[j], cs_names[step_idx]) != 0 && *get(all_cs[j]) == 0)
                foreign[step_idx]++;
        }
    }

    int fails = 0;
    for (int k = 0; k < 5; k++) {
        bool ok = (cs_low[k] > 100) && (clk_tgl[k] > 100) && (foreign[k] == 0);
        printf("candidate %d: cs_low=%d clk_tgl=%d foreign_cs_low=%d -> %s\n",
               k, cs_low[k], clk_tgl[k], foreign[k], ok ? "OK" : "NG");
        if (!ok) fails++;
    }
    printf(fails == 0 ? "TB_SCAN PASS\n" : "TB_SCAN FAIL (%d)\n", fails);
    delete t;
    return fails == 0 ? 0 : 1;
}
