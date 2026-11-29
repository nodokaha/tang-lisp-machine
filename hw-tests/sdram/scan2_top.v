// scan2_top.v — SDRAM fault characterizer (follow-up to scan_top.v).
//
// Part 1 (values): for each of 12 test values V and each of 4 target
//   addresses A: write A5A5 to A (background), write V to A last, read A,
//   print "V<idx> A<addr-dec> G<got-hex>".
//   Sequence per case: WR A<-A5A5, WR A<-V, RD A. The read value shows
//   exactly which bits survive a write/read round trip per address.
// Part 2 (pattern): write pat(a)=a[15:0]^a[23:8] over words 0..8191,
//   read back, print the first 24 mismatches as
//   "E<addr> X<exp> G<got>", then "PERR <count>".
// Whole report repeats every ~2.7s. Uses production sdram.cst.
`default_nettype none

module scan2_top(
    input  wire        clk,
    input  wire        uart_rx,
    output wire        uart_tx,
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

    reg [15:0] por;
    initial por = 16'd0;
    always @(posedge clk) if (por != 16'hFFFF) por <= por + 16'd1;
    wire rst_n = (por == 16'hFFFF);

    assign sdram_clk = ~clk;

    wire [7:0] p_tx_data;
    wire       p_tx_send;
    wire       uart_tx_busy;

    uart u_uart(
        .clk(clk), .rst(~rst_n),
        .rx_pin(uart_rx), .tx_pin(uart_tx),
        .rx_data(), .rx_valid(),
        .rx_read(1'b0),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

    reg        print_req;
    reg  [3:0] print_id;
    reg  [31:0] pr_dec, pr_dec2;
    reg  [15:0] pr_hex, pr_hex2;
    wire       print_busy;

    printer_scan2 u_printer(
        .clk(clk), .rst_n(rst_n),
        .print_req(print_req), .msg_id(print_id),
        .p_dec(pr_dec), .p_dec2(pr_dec2), .p_hex(pr_hex), .p_hex2(pr_hex2),
        .print_busy(print_busy),
        .tx_data(p_tx_data), .tx_send(p_tx_send), .tx_busy(uart_tx_busy)
    );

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

    // ---------------- test tables ----------------
    function [15:0] tval(input [3:0] i);
        case (i)
            4'd0:  tval = 16'h0000;
            4'd1:  tval = 16'hFFFF;
            4'd2:  tval = 16'hA5A5;
            4'd3:  tval = 16'h5A5A;
            4'd4:  tval = 16'h1000;
            4'd5:  tval = 16'hEFFF;
            4'd6:  tval = 16'h0FFF;
            4'd7:  tval = 16'hF000;
            4'd8:  tval = 16'h1234;
            4'd9:  tval = 16'hEDCB;
            4'd10: tval = 16'h8000;
            4'd11: tval = 16'h0001;
            default: tval = 16'h0000;
        endcase
    endfunction

    function [24:0] taddr(input [1:0] i);
        case (i)
            2'd0: taddr = 25'd0;
            2'd1: taddr = 25'h001000;
            2'd2: taddr = 25'h100000;
            2'd3: taddr = 25'h1000000;
        endcase
    endfunction

    function [15:0] pat(input [24:0] a);
        pat = a[15:0] ^ a[23:8];
    endfunction

    // ---------------- FSM ----------------
    localparam [3:0] S_WAIT_INIT = 4'd0,
                     S_PRT_REQ   = 4'd1,
                     S_PRT_ACK   = 4'd2,
                     S_PRT_WAIT  = 4'd3,
                     S_ISSUE     = 4'd4,
                     S_ACCEPT    = 4'd5,
                     S_DONE      = 4'd6,
                     S_NEXT      = 4'd7,
                     S_HOLD      = 4'd8;

    reg [3:0]  state, ret_state;
    reg [1:0]  part;           // 0 = values, 1 = pattern write, 2 = pattern read
    reg [3:0]  vidx;           // 0..11
    reg [1:0]  aidx;           // 0..3
    reg [1:0]  vstep;          // 0=WR bg, 1=WR V, 2=RD
    reg [12:0] wcnt;           // 0..8191 pattern word counter
    reg        rd_phase;       // pattern: 0=writing, 1=reading
    reg [31:0] err_cnt;
    reg [4:0]  err_shown;
    reg [31:0] hold_cnt;

    wire [24:0] cur_taddr = taddr(aidx);
    wire [15:0] cur_tval  = tval(vidx);

    always @(posedge clk) begin
        if (!rst_n) begin
            state     <= S_WAIT_INIT;
            ret_state <= S_WAIT_INIT;
            print_req <= 1'b0;
            print_id  <= 4'd0;
            pr_dec    <= 32'd0;
            pr_dec2   <= 32'd0;
            pr_hex    <= 16'd0;
            pr_hex2   <= 16'd0;
            cmd_valid <= 1'b0;
            cmd_wr    <= 1'b0;
            cmd_addr  <= 25'd0;
            cmd_wdata <= 16'd0;
            part      <= 2'd0;
            vidx      <= 4'd0;
            aidx      <= 2'd0;
            vstep     <= 2'd0;
            wcnt      <= 13'd0;
            rd_phase  <= 1'b0;
            err_cnt   <= 32'd0;
            err_shown <= 5'd0;
            hold_cnt  <= 32'd0;
        end else begin
            case (state)
                S_WAIT_INIT: begin
                    if (init_done) begin
                        print_id  <= 4'd3;   // "SCAN2 START"
                        print_req <= 1'b1;
                        ret_state <= S_NEXT;
                        state     <= S_PRT_REQ;
                    end
                end
                S_PRT_REQ: begin
                    print_req <= 1'b0;
                    state     <= S_PRT_ACK;
                end
                S_PRT_ACK: begin
                    if (print_busy) state <= S_PRT_WAIT;
                end
                S_PRT_WAIT: begin
                    if (!print_busy) state <= ret_state;
                end
                S_ISSUE: begin
                    if (part == 2'd0) begin
                        // values: step 0 WR bg A5A5, 1 WR V, 2 RD — all at cur_taddr
                        cmd_addr  <= cur_taddr;
                        cmd_wr    <= (vstep != 2'd2);
                        cmd_wdata <= (vstep == 2'd0) ? 16'hA5A5 : cur_tval;
                    end else begin
                        cmd_addr  <= {12'd0, wcnt};
                        cmd_wr    <= !rd_phase;
                        cmd_wdata <= pat({12'd0, wcnt});
                    end
                    cmd_valid <= 1'b1;
                    state     <= S_ACCEPT;
                end
                S_ACCEPT: begin
                    if (cmd_accept) begin
                        cmd_valid <= 1'b0;
                        state     <= S_DONE;
                    end
                end
                S_DONE: begin
                    if (cmd_done) begin
                        if (part == 2'd0) begin
                            if (vstep == 2'd2) begin
                                pr_dec  <= {28'd0, vidx};
                                pr_dec2 <= cur_taddr;
                                pr_hex  <= ctl_rd_data;
                                print_id  <= 4'd4;   // "V.. A.. G...."
                                print_req <= 1'b1;
                                ret_state <= S_NEXT;
                                state     <= S_PRT_REQ;
                            end else begin
                                vstep <= vstep + 2'd1;
                                state <= S_ISSUE;
                            end
                        end else if (!rd_phase) begin
                            if (wcnt == 13'd8191) begin
                                wcnt     <= 13'd0;
                                rd_phase <= 1'b1;
                            end else begin
                                wcnt <= wcnt + 13'd1;
                            end
                            state <= S_ISSUE;
                        end else begin
                            // pattern read: compare
                            if (ctl_rd_data != pat({12'd0, wcnt})) begin
                                err_cnt <= err_cnt + 32'd1;
                                if (err_shown < 5'd24) begin
                                    err_shown <= err_shown + 5'd1;
                                    pr_dec  <= {19'd0, wcnt};
                                    pr_hex  <= pat({12'd0, wcnt});
                                    pr_hex2 <= ctl_rd_data;
                                    print_id  <= 4'd5;   // "E.. X.... G...."
                                    print_req <= 1'b1;
                                    ret_state <= S_NEXT;
                                    state     <= S_PRT_REQ;
                                end else begin
                                    state <= S_NEXT;
                                end
                            end else begin
                                state <= S_NEXT;
                            end
                        end
                    end
                end
                S_NEXT: begin
                    if (print_id == 4'd3) begin
                        // SCAN2 START printed -> begin values
                        part  <= 2'd0;
                        vidx  <= 4'd0;
                        aidx  <= 2'd0;
                        vstep <= 2'd0;
                        state <= S_ISSUE;
                    end else if (part == 2'd0) begin
                        // a value case just printed
                        vstep <= 2'd0;
                        if (aidx != 2'd3) begin
                            aidx  <= aidx + 2'd1;
                            state <= S_ISSUE;
                        end else if (vidx != 4'd11) begin
                            aidx  <= 2'd0;
                            vidx  <= vidx + 4'd1;
                            state <= S_ISSUE;
                        end else begin
                            // values done -> pattern write
                            part     <= 2'd1;
                            wcnt     <= 13'd0;
                            rd_phase <= 1'b0;
                            err_cnt  <= 32'd0;
                            err_shown <= 5'd0;
                            state    <= S_ISSUE;
                        end
                    end else begin
                        // pattern read step (printed an error or not)
                        if (wcnt == 13'd8191) begin
                            pr_dec    <= err_cnt;
                            print_id  <= 4'd6;   // "PERR .."
                            print_req <= 1'b1;
                            ret_state <= S_HOLD;
                            state     <= S_PRT_REQ;
                        end else begin
                            wcnt  <= wcnt + 13'd1;
                            state <= S_ISSUE;
                        end
                    end
                end
                S_HOLD: begin
                    if (print_id == 4'd6) begin
                        print_id <= 4'd0;
                        hold_cnt <= 32'd0;
                    end
                    if (hold_cnt >= 32'd134000000) begin
                        print_id  <= 4'd3;
                        print_req <= 1'b1;
                        ret_state <= S_NEXT;
                        state     <= S_PRT_REQ;
                    end else begin
                        hold_cnt <= hold_cnt + 32'd1;
                        state    <= S_HOLD;
                    end
                end
                default: state <= S_WAIT_INIT;
            endcase
        end
    end
endmodule

`default_nettype wire
