// sdram_top.v — standalone SDRAM memory test for Tang Primer 25K
// with the TANG_SDRAM module (2x W9825G6KH-6, 64MB) on the dock's
// 2x20 header. See README.md for pin sources.
//
// Test plan (word = 16 bit; address layout in sdram_ctrl.v):
//   phase 0: write f(a) = a[15:0]^a[23:8] over the whole space, read back
//   phase 1: write ~f(a) over the whole space, read back
//   phase 2: write 0xAAAA over a subset (start of each chip), read back
//   phase 3: write 0x5555 over the same subset, read back
//   phase 4: write (1 << a[3:0]) over 16 words at each chip base, read back
//   phase 5: write ~(1 << a[3:0]) over the same, read back
// Errors are counted; the first error's address/expected/got are kept.
// Progress (every 4MB) and the verdict are printed on the dock UART
// at 115200 baud; the verdict repeats every ~2.7s forever so a late
// listener still sees it. The SDRAM controller refreshes autonomously
// whenever it is idle, including while the FSM is busy printing.
//
// Parameter FULL=1 is the real 64MB test. FULL=0 shrinks the sweeps
// to segments at both ends of both chips for Verilator simulation.

`default_nettype none

module sdram_top #(
    parameter FULL = 1,
    parameter [31:0] REPEAT_CYCLES = 32'd134000000  // ~2.68s at 50MHz
)(
    input  wire        clk,        // 50MHz, ball E2
    input  wire        uart_rx,    // ball B3
    output wire        uart_tx,    // ball C3
    // SDRAM (dock 2x20 header; balls in sdram.cst)
    output wire        sdram_clk,
    output wire        sdram_cs,
    output wire        sdram_ras_n,
    output wire        sdram_cas_n,
    output wire        sdram_we_n,
    output wire [1:0]  sdram_ba,
    output wire [12:0] sdram_a,
    output wire [1:0]  sdram_dqm,
    inout  wire [15:0] sdram_dq
);

    // ---------------- power-on reset ----------------
    reg [15:0] por;
    initial por = 16'd0;
    always @(posedge clk) if (por != 16'hFFFF) por <= por + 16'd1;
    wire rst_n = (por == 16'hFFFF);

    // SDRAM clock: inverted system clock (see sdram_ctrl.v header)
    assign sdram_clk = ~clk;

    // ---------------- UART ----------------
    wire [7:0] uart_rx_data;
    wire       uart_rx_valid;
    wire [7:0] p_tx_data;
    wire       p_tx_send;
    wire       uart_tx_busy;

    uart u_uart(
        .clk(clk), .rst(~rst_n),
        .rx_pin(uart_rx), .tx_pin(uart_tx),
        .rx_data(uart_rx_data), .rx_valid(uart_rx_valid),
        .rx_read(1'b0),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

    // ---------------- printer ----------------
    reg        print_req;
    reg  [3:0] print_id;
    reg  [31:0] pr_dec, pr_dec2;
    reg  [15:0] pr_hex, pr_hex2;
    wire       print_busy;

    printer u_printer(
        .clk(clk), .rst_n(rst_n),
        .print_req(print_req), .msg_id(print_id),
        .p_dec(pr_dec), .p_dec2(pr_dec2), .p_hex(pr_hex), .p_hex2(pr_hex2),
        .print_busy(print_busy),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

    // ---------------- SDRAM controller ----------------
    reg         cmd_valid, cmd_wr;
    reg  [24:0] cmd_addr;
    reg  [15:0] cmd_wdata;
    wire        cmd_accept, cmd_done, init_done;
    wire [15:0] ctl_rd_data;

    sdram_ctrl u_ctrl(
        .clk(clk), .rst_n(rst_n),
        .cmd_valid(cmd_valid), .cmd_wr(cmd_wr), .cmd_addr(cmd_addr),
        .cmd_wdata(cmd_wdata), .cmd_accept(cmd_accept),
        .cmd_done(cmd_done), .rd_data(ctl_rd_data), .init_done(init_done),
        .sdram_cs(sdram_cs), .sdram_ras_n(sdram_ras_n),
        .sdram_cas_n(sdram_cas_n), .sdram_we_n(sdram_we_n),
        .sdram_ba(sdram_ba), .sdram_a(sdram_a),
        .sdram_dqm(sdram_dqm), .sdram_dq(sdram_dq)
    );

    // ---------------- patterns & segments ----------------
    function [15:0] pat(input [2:0] ph, input [24:0] a);
        case (ph)
            3'd0: pat = a[15:0] ^ a[23:8];
            3'd1: pat = ~(a[15:0] ^ a[23:8]);
            3'd2: pat = 16'hAAAA;
            3'd3: pat = 16'h5555;
            3'd4: pat = (16'd1 << a[3:0]);
            default: pat = ~(16'd1 << a[3:0]);
        endcase
    endfunction

    // segment table: returns {base[24:0], len[25:0]} for (group, idx)
    // group A (phases 0,1), B (phases 2,3), C (phases 4,5)
    function [50:0] seg(input [1:0] grp, input [1:0] idx);
        begin
            seg = {25'd0, 26'd0};
            if (FULL) begin
                case (grp)
                2'd0: seg = {25'd0, 26'd33554432};                    // all 64MB
                2'd1: case (idx)
                      0: seg = {25'd0, 26'd1048576};                  // chip0 first 2MB
                      1: seg = {25'd16777216, 26'd1048576};           // chip1 first 2MB
                      default: seg = {25'd0, 26'd0}; endcase
                default: case (idx)                                   // group C
                      0: seg = {25'd0, 26'd16};
                      1: seg = {25'd16777216, 26'd16};
                      default: seg = {25'd0, 26'd0}; endcase
                endcase
            end else begin
                case (grp)
                2'd0: case (idx)
                      0: seg = {25'd0, 26'd8192};
                      1: seg = {25'd16769024, 26'd8192};              // chip0 tail
                      2: seg = {25'd16777216, 26'd8192};              // chip1 head
                      3: seg = {25'd33546240, 26'd8192};              // chip1 tail
                      default: seg = {25'd0, 26'd0}; endcase
                2'd1: case (idx)
                      0: seg = {25'd0, 26'd4096};
                      1: seg = {25'd16777216, 26'd4096};
                      default: seg = {25'd0, 26'd0}; endcase
                default: case (idx)
                      0: seg = {25'd0, 26'd16};
                      1: seg = {25'd16777216, 26'd16};
                      default: seg = {25'd0, 26'd0}; endcase
                endcase
            end
        end
    endfunction

    function [2:0] seg_count(input [1:0] grp);
        if (FULL) begin
            seg_count = (grp == 2'd0) ? 3'd1 : 3'd2;
        end else begin
            seg_count = (grp == 2'd0) ? 3'd4 : 3'd2;
        end
    endfunction

    function [1:0] phase_group(input [2:0] ph);
        phase_group = (ph < 3'd2) ? 2'd0 : (ph < 3'd4) ? 2'd1 : 2'd2;
    endfunction

    localparam [31:0] TOTAL_BYTES = FULL ? 32'd67108864 : 32'd65536;

    // ---------------- test FSM ----------------
    localparam [3:0] T_START = 4'd0,
                     T_WAIT_INIT = 4'd1,
                     T_PHASE = 4'd2,
                     T_ISSUE = 4'd3,
                     T_WAITDONE = 4'd4,
                     T_NEXT = 4'd5,
                     T_VERDICT = 4'd6,
                     T_VERDICT2 = 4'd7,
                     T_HOLD = 4'd8,
                     T_PRINT_ACK = 4'd9,
                     T_PRINT_WAIT = 4'd10;

    reg [3:0]  tstate;
    reg [3:0]  ret_state;
    reg [2:0]  phase;
    reg [1:0]  seg_idx;
    reg        sweep_wr;          // 1 = write sweep, 0 = read sweep
    reg [25:0] off;               // offset within segment
    reg [31:0] errors;
    reg        have_first;
    reg [24:0] first_addr;
    reg [15:0] first_exp, first_got;
    reg [24:0] next_mark;         // next progress mark (words in this sweep)
    reg [31:0] hold_cnt;

    wire [50:0] cur_seg = seg(phase_group(phase), seg_idx);
    wire [24:0] seg_base = cur_seg[50:26];
    wire [25:0] seg_len  = cur_seg[25:0];
    wire [24:0] cur_addr = seg_base + off[24:0];
    wire [15:0] cur_pat  = pat(phase, cur_addr);

    always @(posedge clk) begin
        if (!rst_n) begin
            tstate     <= T_START;
            ret_state  <= T_START;
            phase      <= 3'd0;
            seg_idx    <= 2'd0;
            sweep_wr   <= 1'b1;
            off        <= 26'd0;
            errors     <= 32'd0;
            have_first <= 1'b0;
            first_addr <= 25'd0;
            first_exp  <= 16'd0;
            first_got  <= 16'd0;
            next_mark  <= 25'd2097152;   // every 2^21 words = 4MB
            hold_cnt   <= 32'd0;
            print_req  <= 1'b0;
            print_id   <= 4'd0;
            pr_dec <= 32'd0; pr_dec2 <= 32'd0; pr_hex <= 16'd0; pr_hex2 <= 16'd0;
            cmd_valid  <= 1'b0;
            cmd_wr     <= 1'b0;
            cmd_addr   <= 25'd0;
            cmd_wdata  <= 16'd0;
        end else begin
            print_req <= 1'b0;
            case (tstate)
            T_START: begin
                if (!print_busy) begin
                    print_id  <= 4'd0;             // "SDRAM TEST START"
                    print_req <= 1'b1;
                    ret_state <= T_WAIT_INIT;
                    tstate    <= T_PRINT_ACK;
                end
            end
            T_PRINT_ACK: begin
                if (print_busy) tstate <= T_PRINT_WAIT;
            end
            T_PRINT_WAIT: begin
                if (!print_busy) tstate <= ret_state;
            end
            T_WAIT_INIT: begin
                if (init_done && !print_busy) begin
                    print_id  <= 4'd1;             // "INIT DONE"
                    print_req <= 1'b1;
                    ret_state <= T_PHASE;
                    tstate    <= T_PRINT_ACK;
                end
            end
            T_PHASE: begin
                // set up a phase: banner for walk/bit phases
                seg_idx   <= 2'd0;
                sweep_wr  <= 1'b1;
                off       <= 26'd0;
                next_mark <= 25'd2097152;
                if (phase == 3'd2) begin
                    print_id  <= 4'd4;             // "WALK AAAA/5555"
                    print_req <= 1'b1;
                    ret_state <= T_ISSUE;
                    tstate    <= T_PRINT_ACK;
                end else if (phase == 3'd4) begin
                    print_id  <= 4'd5;             // "BITS"
                    print_req <= 1'b1;
                    ret_state <= T_ISSUE;
                    tstate    <= T_PRINT_ACK;
                end else begin
                    tstate <= T_ISSUE;
                end
            end
            T_ISSUE: begin
                cmd_wr    <= sweep_wr;
                cmd_addr  <= cur_addr;
                cmd_wdata <= cur_pat;
                cmd_valid <= 1'b1;
                if (cmd_accept) begin
                    cmd_valid <= 1'b0;
                    tstate    <= T_WAITDONE;
                end
            end
            T_WAITDONE: begin
                if (cmd_done) begin
                    if (!sweep_wr && ctl_rd_data != cur_pat) begin
                        errors <= errors + 32'd1;
                        if (!have_first) begin
                            have_first <= 1'b1;
                            first_addr <= cur_addr;
                            first_exp  <= cur_pat;
                            first_got  <= ctl_rd_data;
                        end
                    end
                    tstate <= T_NEXT;
                end
            end
            T_NEXT: begin
                if (off + 26'd1 >= seg_len) begin
                    // segment finished
                    if ({1'b0, seg_idx} + 3'd1 < seg_count(phase_group(phase))) begin
                        seg_idx <= seg_idx + 2'd1;
                        off     <= 26'd0;
                        tstate  <= T_ISSUE;
                    end else if (sweep_wr) begin
                        sweep_wr  <= 1'b0;
                        seg_idx   <= 2'd0;
                        off       <= 26'd0;
                        next_mark <= 25'd2097152;
                        tstate    <= T_ISSUE;
                    end else if (phase == 3'd5) begin
                        tstate <= T_VERDICT;
                    end else begin
                        phase  <= phase + 3'd1;
                        tstate <= T_PHASE;
                    end
                end else begin
                    off <= off + 26'd1;
                    // progress marks during the full-range phases
                    if (phase_group(phase) == 2'd0 &&
                        (seg_base + off + 25'd1) == next_mark) begin
                        pr_dec    <= {7'd0, next_mark} >> 19;  // words -> MB
                        next_mark <= next_mark + 25'd2097152;
                        print_id  <= sweep_wr ? 4'd2 : 4'd3;
                        print_req <= 1'b1;
                        ret_state <= T_ISSUE;
                        tstate    <= T_PRINT_ACK;
                    end else begin
                        tstate <= T_ISSUE;
                    end
                end
            end
            T_VERDICT: begin
                if (!print_busy) begin
                    if (errors == 32'd0) begin
                        pr_dec    <= TOTAL_BYTES;
                        print_id  <= 4'd6;         // PASS
                        print_req <= 1'b1;
                        hold_cnt  <= 32'd0;
                        ret_state <= T_HOLD;
                        tstate    <= T_PRINT_ACK;
                    end else begin
                        pr_dec    <= errors;
                        print_id  <= 4'd7;         // FAIL + count
                        print_req <= 1'b1;
                        ret_state <= T_VERDICT2;
                        tstate    <= T_PRINT_ACK;
                    end
                end
            end
            T_VERDICT2: begin
                if (!print_busy) begin
                    pr_dec    <= {7'd0, first_addr};
                    pr_hex    <= first_exp;
                    pr_hex2   <= first_got;
                    print_id  <= 4'd8;             // FIRST word=...
                    print_req <= 1'b1;
                    hold_cnt  <= 32'd0;
                    ret_state <= T_HOLD;
                    tstate    <= T_PRINT_ACK;
                end
            end
            T_HOLD: begin
                if (hold_cnt == REPEAT_CYCLES) begin
                    hold_cnt <= 32'd0;
                    tstate   <= T_VERDICT;         // re-print forever
                end else begin
                    hold_cnt <= hold_cnt + 32'd1;
                end
            end
            default: tstate <= T_START;
            endcase
        end
    end

endmodule

`default_nettype wire
