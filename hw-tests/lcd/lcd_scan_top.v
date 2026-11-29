// lcd_scan_top.v -- LCD ピン配置スキャナ v3
//
// 清涼の裏面写真 (2026-11-29) で両基板のシルクが読めた:
//   モジュールの LCD コネクタは Dock の中段コネクタ (J5) に挿さる。
//   モジュール側 (2 列 x 6 段, 段 5=GND, 段 6=3V3):
//     片列 = CS, MOSI, NC, CLK / もう片列 = NC, NC, RS, NC
//   Dock J5 側: 片列 = A11, E11, K11, L5 / もう片列 = A10, E10, L11, K5
// シルクの列対応の読みが 2 通りあるため両方を候補に入れる。
// J6 (下段) の β 読みも保険で 1 つ入れる。
//
// 候補 (約 5.5 秒ごとに切替、全面を候補色で塗る):
//   0: J5-α  CS=A11 MOSI=E11 CLK=L5  DC=L11 -> 赤
//   1: J5-β  CS=A10 MOSI=E10 CLK=K5  DC=K11 -> 緑
//   2: J6-β  CS=G5  MOSI=G8  CLK=J5  DC=H7  -> 青
//   3: J5-α' CS=A11 MOSI=E11 CLK=L5  DC=K11 -> 黄 (DC だけ列違い)
//   4: J5-β' CS=A10 MOSI=E10 CLK=K5  DC=L11 -> 紫 (DC だけ列違い)
//
`default_nettype none

module top #(
    parameter integer STEP_CYCLES   = 275_000_000,  // 候補 1 つの保持サイクル
    parameter integer CYCLES_PER_MS = 50000,
    parameter integer POR_CYCLES    = 500_000,
    parameter integer RST_PULSE     = 50_000
) (
    input  wire clk,        // 50 MHz (E2)
    output reg  b_a11,
    output reg  b_e11,
    output reg  b_l5,
    output reg  b_l11,
    output reg  b_a10,
    output reg  b_e10,
    output reg  b_k5,
    output reg  b_k11,
    output reg  b_g5,
    output reg  b_g8,
    output reg  b_j5,
    output reg  b_h7
);
    // 候補セレクタ: STEP_CYCLES ごとに進む (既定 5.5s @50MHz)
    // 注意: 275,000,000 は 2^28 (268,435,456) を超えるので 29bit 必須
    reg [28:0] step_cnt = 29'd0;
    reg [2:0]  sel      = 3'd0;

    always @(posedge clk) begin
        if (step_cnt >= STEP_CYCLES - 1) begin
            step_cnt <= 29'd0;
            sel      <= (sel == 3'd4) ? 3'd0 : sel + 3'd1;
        end else begin
            step_cnt <= step_cnt + 28'd1;
        end
    end

    // 候補切替時にコアへリセットパルスを入れて初期化からやり直す
    reg [19:0] rst_cnt = 20'd0;
    reg [2:0]  sel_d   = 3'd0;
    always @(posedge clk) begin
        sel_d <= sel;
        if (sel != sel_d)
            rst_cnt <= RST_PULSE[19:0];
        else if (rst_cnt != 20'd0)
            rst_cnt <= rst_cnt - 20'd1;
    end
    // コンフィグ直後も少し待ってから開始する
    reg [19:0] por_cnt = 20'd0;
    reg        por_done = 1'b0;
    always @(posedge clk) begin
        if (!por_done) begin
            if (por_cnt >= POR_CYCLES[19:0]) por_done <= 1'b1;
            else por_cnt <= por_cnt + 20'd1;
        end
    end
    wire core_rst_n = por_done & (rst_cnt == 20'd0);

    // 候補ごとの塗り色
    reg [15:0] fill_color;
    always @* begin
        case (sel)
            3'd0:    fill_color = 16'hF800;  // 赤
            3'd1:    fill_color = 16'h07E0;  // 緑
            3'd2:    fill_color = 16'h001F;  // 青
            3'd3:    fill_color = 16'hFFE0;  // 黄
            default: fill_color = 16'hF81F;  // 紫
        endcase
    end

    wire cs_n, mosi, dc, sclk;
    ili9341 #(.CYCLES_PER_MS(CYCLES_PER_MS)) u_lcd (
        .clk       (clk),
        .rst_n     (core_rst_n),
        .spi_cs_n  (cs_n),
        .spi_clk   (sclk),
        .spi_mosi  (mosi),
        .spi_dc    (dc),
        .uniform   (1'b1),
        .fill_color(fill_color)
    );

    // 出力デマルチプレクサ: 選択中の候補のボールだけを駆動し、
    // それ以外は CS=1, CLK=0, MOSI=0, DC=0 のアイドルに保つ
    always @* begin
        b_a11 = 1'b1; b_e11 = 1'b0; b_l5 = 1'b0; b_l11 = 1'b0;
        b_a10 = 1'b1; b_e10 = 1'b0; b_k5 = 1'b0; b_k11 = 1'b0;
        b_g5 = 1'b1; b_g8 = 1'b0; b_j5 = 1'b0; b_h7 = 1'b0;
        case (sel)
            3'd0: begin b_a11 = cs_n; b_e11 = mosi; b_l5 = sclk; b_l11 = dc; end
            3'd1: begin b_a10 = cs_n; b_e10 = mosi; b_k5 = sclk; b_k11 = dc; end
            3'd2: begin b_g5 = cs_n; b_g8 = mosi; b_j5 = sclk; b_h7 = dc; end
            3'd3: begin b_a11 = cs_n; b_e11 = mosi; b_l5 = sclk; b_k11 = dc; end
            default: begin b_a10 = cs_n; b_e10 = mosi; b_k5 = sclk; b_l11 = dc; end
        endcase
    end
endmodule

`default_nettype wire
