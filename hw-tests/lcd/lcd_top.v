// lcd_top.v -- PMOD-TFTLCD (ILI9341) 点灯テスト用トップモジュール
//
// ピン配置は 2026-11-29 の実機スキャンで確定 (スキャナ候補 1 = 緑で点灯):
//   モジュールの LCD コネクタは Dock の中段コネクタ J5 に挿さる。
//   CS=A10, MOSI=E10, SCLK=K5, DC(RS)=K11
//   (Dock 回路図 60033 の J5: 行 B = K5,L11,E10,A10 がモジュールの
//    CS/MOSI/RS/CLK 列と対応する。裏面シルクの読みは β 側が正解だった)
//
// リセットはボタン (H11) に依存しない純 POR のみ。H11 は PULL_MODE=NONE
// だと浮いて 1 を読み、ボタン併用版がリセットに張り付く実績があるため
// (2026-11-29、スキャナ=純 POR は動作し、ボタン併用版だけ無反応だった)。
// コンフィグ完了だけで自動的に初期化と描画が始まる。
`default_nettype none

module top #(
    parameter integer CYCLES_PER_MS = 50000   // 50 MHz クロック前提
) (
    input  wire clk,       // 50 MHz (E2)
    output wire cs,        // A10
    output wire mosi,      // E10
    output wire dc,        // K11
    output wire sclk       // K5
);

    // POR: コンフィグ直後 POR_MS ミリ秒は内部リセットを保持する
    localparam integer POR_MS = 10;
    reg [31:0] por_cnt  = 32'd0;
    reg        por_done = 1'b0;

    always @(posedge clk) begin
        if (!por_done) begin
            if (por_cnt >= POR_MS * CYCLES_PER_MS - 1) begin
                por_done <= 1'b1;
            end else begin
                por_cnt <= por_cnt + 32'd1;
            end
        end
    end

    wire sys_rst_n = por_done;

    ili9341 #(
        .CYCLES_PER_MS(CYCLES_PER_MS)
    ) u_lcd (
        .clk      (clk),
        .rst_n    (sys_rst_n),
        .spi_cs_n (cs),
        .spi_clk  (sclk),
        .spi_mosi (mosi),
        .spi_dc   (dc),
        .uniform  (1'b0),
        .fill_color(16'd0)
    );
endmodule

`default_nettype wire
