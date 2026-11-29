// tb_top.v — シミュレーション専用ラッパー（合成しない）。
// secd_top（module top、instance 名 dut）に SDRAM のプロトコル
// チェック付きビヘイビアモデル（sdram_model.v）を接続する。
// トップレベル inout を C++ から触らずに済ませるための殻。
// パラメータは dut へそのまま渡す。

`default_nettype none

module tb_top #(
    parameter PRINT_STATS = 1,
    parameter NFRAMES = 128,
    parameter HCELLS = 262144
)(
    input clk, output uart_tx, input uart_rx, output led,
    output sd_sck, output sd_mosi, input sd_miso, output sd_cs
);
    wire        sdram_clk, sdram_cs, sdram_ras_n, sdram_cas_n, sdram_we_n;
    wire [1:0]  sdram_ba, sdram_dqm;
    wire [12:0] sdram_a;
    wire [15:0] sdram_dq;
    wire [31:0] sdram_errors;

    top #(.PRINT_STATS(PRINT_STATS), .NFRAMES(NFRAMES),
          .HCELLS(HCELLS)) dut(
        .clk(clk), .uart_tx(uart_tx), .uart_rx(uart_rx), .led(led),
        .sd_sck(sd_sck), .sd_mosi(sd_mosi), .sd_miso(sd_miso),
        .sd_cs(sd_cs),
        .sdram_clk(sdram_clk), .sdram_cs(sdram_cs),
        .sdram_ras_n(sdram_ras_n), .sdram_cas_n(sdram_cas_n),
        .sdram_we_n(sdram_we_n), .sdram_ba(sdram_ba), .sdram_a(sdram_a),
        .sdram_dqm(sdram_dqm), .sdram_dq(sdram_dq)
    );

    sdram_module_model u_sdram(
        .sdram_clk(sdram_clk), .cs_bit(sdram_cs),
        .ras_n(sdram_ras_n), .cas_n(sdram_cas_n), .we_n(sdram_we_n),
        .ba(sdram_ba), .a(sdram_a), .dqm(sdram_dqm), .dq(sdram_dq),
        .errors(sdram_errors), .ref_count()
    );
endmodule
