// sim_top.v — simulation wrapper: DUT (reduced test size) + the
// behavioral SDRAM module model. Not synthesized.

`default_nettype none

module sim_top #(
    parameter INJECT = 0    // 1: model flips read data at chip0 word 5
)(
    input  wire        clk,
    output wire        uart_tx,
    output wire [31:0] model_errors,
    output wire [31:0] model_refs
);
    wire        sdram_clk, sdram_cs, sdram_ras_n, sdram_cas_n, sdram_we_n;
    wire [1:0]  sdram_ba, sdram_dqm;
    wire [12:0] sdram_a;
    wire [15:0] sdram_dq;

    sdram_top #(.FULL(0), .REPEAT_CYCLES(32'd5000)) dut(
        .clk(clk), .uart_rx(1'b1), .uart_tx(uart_tx),
        .sdram_clk(sdram_clk), .sdram_cs(sdram_cs),
        .sdram_ras_n(sdram_ras_n), .sdram_cas_n(sdram_cas_n),
        .sdram_we_n(sdram_we_n), .sdram_ba(sdram_ba),
        .sdram_a(sdram_a), .sdram_dqm(sdram_dqm), .sdram_dq(sdram_dq)
    );

    sdram_module_model #(.FLIP_ADDR(INJECT ? 24'd5 : 24'hFFFFFF),
                         .FLIP_MASK(INJECT ? 16'hFFFF : 16'd0)) mem(
        .sdram_clk(sdram_clk), .cs_bit(sdram_cs),
        .ras_n(sdram_ras_n), .cas_n(sdram_cas_n), .we_n(sdram_we_n),
        .ba(sdram_ba), .a(sdram_a), .dqm(sdram_dqm), .dq(sdram_dq),
        .errors(model_errors), .ref_count(model_refs)
    );
endmodule

`default_nettype wire
