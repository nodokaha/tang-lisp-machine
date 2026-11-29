// sdram_model.v — behavioral model of the TANG_SDRAM module for
// simulation only (not synthesized). Models the module-level wiring
// from the official schematic: two W9825G6KH-6 chips sharing all
// signals except CS#; chip0's CS# is the header CS line, chip1's CS#
// is its inverse (74LVC1G04 on the module). CKE is tied high.
//
// Each chip model honors the command timings the controller relies
// on: CAS latency from the mode register (BL must be 1), read data
// driven CL cycles after READ for 2 cycles (the second cycle models
// tOH so the controller's falling-edge capture is race-free), write
// data sampled at the WRITE edge, auto-precharge closes the bank a
// few cycles after the access. Protocol violations (read/write to a
// closed bank, ACT to an open bank, REF with a bank open, tRCD < 1
// cycle) increment the shared error counter and print a message.
// Refresh retention (charge decay) is NOT modeled.

`default_nettype none

module sdram_chip_model #(
    parameter [23:0] FLIP_ADDR = 24'hFFFFFF,   // read-data fault injection
    parameter [15:0] FLIP_MASK = 16'd0         // (both off by default)
)(
    input  wire        clk,
    input  wire        cs_n,
    input  wire        ras_n,
    input  wire        cas_n,
    input  wire        we_n,
    input  wire [1:0]  ba,
    input  wire [12:0] a,
    input  wire [1:0]  dqm,
    input  wire [15:0] dq_in,
    output reg  [15:0] dq_out,
    output reg         dq_oe,
    input  wire [7:0]  chip_id,
    output reg  [31:0] errors,
    output reg  [31:0] ref_count
);
    reg [15:0] mem [0:16777215];   // 16M words x 16 bit
    reg        row_open [0:3];
    reg [12:0] open_row [0:3];
    integer    act_cycle [0:3];
    integer    close_at [0:3];     // pending auto-precharge cycle, -1 = none
    integer    cycle;
    reg [2:0]  cas_latency;
    // read drive pipeline
    integer    rd_timer;
    integer    rd_hold;
    reg [15:0] rd_val;

    wire [2:0] cmd = {ras_n, cas_n, we_n};
    wire selected = (cs_n == 1'b0);
    wire [23:0] word_idx = {open_row[ba], ba, a[8:0]};

    integer i;
    initial begin
        cycle = 0;
        cas_latency = 3'd3;
        rd_timer = 0;
        rd_hold = 0;
        dq_oe = 1'b0;
        dq_out = 16'd0;
        errors = 32'd0;
        ref_count = 32'd0;
        for (i = 0; i < 4; i = i + 1) begin
            row_open[i] = 1'b0;
            open_row[i] = 13'd0;
            act_cycle[i] = 0;
            close_at[i] = -1;
        end
    end

    task proto_err(input [8*24-1:0] what);
        begin
            errors = errors + 32'd1;
            $display("MODEL ERROR chip%0d cycle%0d: %0s", chip_id, cycle, what);
        end
    endtask

    always @(posedge clk) begin
        cycle <= cycle + 1;
        // pending auto-precharge closes
        for (i = 0; i < 4; i = i + 1) begin
            if (close_at[i] == cycle) begin
                row_open[i] <= 1'b0;
                close_at[i] <= -1;
            end
        end
        // read data drive pipeline
        if (rd_timer > 0) begin
            rd_timer <= rd_timer - 1;
            if (rd_timer == 1) begin
                dq_oe   <= 1'b1;
                dq_out  <= rd_val;
                rd_hold <= 2;
            end
        end else if (rd_hold > 0) begin
            rd_hold <= rd_hold - 1;
            if (rd_hold == 1) dq_oe <= 1'b0;
        end
        // command decode
        if (selected) begin
            case (cmd)
            3'b011: begin  // ACTIVE
                if (row_open[ba]) proto_err("ACT to open bank");
                row_open[ba]  <= 1'b1;
                open_row[ba]  <= a;
                act_cycle[ba] <= cycle;
                close_at[ba]  <= -1;
            end
            3'b101: begin  // READ
                if (!row_open[ba]) proto_err("READ to closed bank");
                else if (cycle - act_cycle[ba] < 1) proto_err("tRCD violated");
                else begin
                    rd_val   <= mem[word_idx] ^
                                ((word_idx == FLIP_ADDR) ? FLIP_MASK : 16'd0);
                    rd_timer <= cas_latency;
                    if (a[10]) close_at[ba] <= cycle + cas_latency + 2;
                end
            end
            3'b100: begin  // WRITE
                if (!row_open[ba]) proto_err("WRITE to closed bank");
                else if (cycle - act_cycle[ba] < 1) proto_err("tRCD violated");
                else begin
                    if (!dqm[0]) mem[word_idx][7:0]  <= dq_in[7:0];
                    if (!dqm[1]) mem[word_idx][15:8] <= dq_in[15:8];
                    if (a[10]) close_at[ba] <= cycle + 3;
                end
            end
            3'b010: begin  // PRECHARGE
                if (a[10]) begin
                    for (i = 0; i < 4; i = i + 1) begin
                        row_open[i] <= 1'b0;
                        close_at[i] <= -1;
                    end
                end else begin
                    row_open[ba] <= 1'b0;
                    close_at[ba] <= -1;
                end
            end
            3'b001: begin  // AUTO REFRESH
                if (row_open[0] || row_open[1] || row_open[2] || row_open[3])
                    proto_err("REF with bank open");
                ref_count <= ref_count + 32'd1;
            end
            3'b000: begin  // LOAD MODE REGISTER
                if (a[2:0] != 3'b000) proto_err("burst length not 1");
                cas_latency <= a[6:4];
            end
            default: ;     // NOP / others: nothing
            endcase
        end
    end
endmodule

module sdram_module_model #(
    parameter [23:0] FLIP_ADDR = 24'hFFFFFF,
    parameter [15:0] FLIP_MASK = 16'd0
)(
    input  wire        sdram_clk,
    input  wire        cs_bit,
    input  wire        ras_n,
    input  wire        cas_n,
    input  wire        we_n,
    input  wire [1:0]  ba,
    input  wire [12:0] a,
    input  wire [1:0]  dqm,
    inout  wire [15:0] dq,
    output wire [31:0] errors,
    output wire [31:0] ref_count
);
    wire [15:0] c0_out, c1_out;
    wire        c0_oe, c1_oe;
    wire [31:0] e0, e1, r0, r1;
    reg         contention_err;

    assign dq = c0_oe ? c0_out : (c1_oe ? c1_out : 16'hzzzz);
    assign errors = e0 + e1 + (contention_err ? 32'd1 : 32'd0);
    assign ref_count = r0 + r1;

    always @(posedge sdram_clk) begin
        if (c0_oe && c1_oe && !contention_err) begin
            contention_err <= 1'b1;
            $display("MODEL ERROR: both chips drive DQ at once");
        end
    end
    initial contention_err = 1'b0;

    sdram_chip_model #(.FLIP_ADDR(FLIP_ADDR), .FLIP_MASK(FLIP_MASK)) chip0(
        .clk(sdram_clk), .cs_n(cs_bit),
        .ras_n(ras_n), .cas_n(cas_n), .we_n(we_n),
        .ba(ba), .a(a), .dqm(dqm), .dq_in(dq),
        .dq_out(c0_out), .dq_oe(c0_oe), .chip_id(8'd0),
        .errors(e0), .ref_count(r0)
    );
    sdram_chip_model chip1(
        .clk(sdram_clk), .cs_n(~cs_bit),
        .ras_n(ras_n), .cas_n(cas_n), .we_n(we_n),
        .ba(ba), .a(a), .dqm(dqm), .dq_in(dq),
        .dq_out(c1_out), .dq_oe(c1_oe), .chip_id(8'd1),
        .errors(e1), .ref_count(r1)
    );
endmodule

`default_nettype wire
